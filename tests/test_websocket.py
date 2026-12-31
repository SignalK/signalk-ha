"""Tests for the websocket commands that proxy Signal K data to the track card."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import aiohttp
import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.signalk_ha import history
from custom_components.signalk_ha.const import (
    CONF_BASE_URL,
    CONF_VERIFY_SSL,
    DOMAIN,
    SK_PATH_POSITION,
)
from custom_components.signalk_ha.websocket import (
    async_register_websocket_commands,
    ws_anchor,
    ws_history_values,
)

HISTORY_URL = "http://sk.local:3000/signalk/v2/api/history/values"
ANCHOR_URL = "http://sk.local:3000/signalk/v1/api/vessels/self/navigation/anchor"
HISTORY_PAYLOAD = {
    "context": "vessels.urn:mrn:imo:mmsi:261006533",
    "values": [{"path": "navigation.position", "method": "first"}],
    "data": [["2026-11-30T00:00:00Z", [-76.06032, 36.64464]]],
}


def _add_entry(
    hass, *, host: str = "sk.local", token: str | None = "tok", state=ConfigEntryState.LOADED
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_BASE_URL: f"http://{host}:3000/signalk/v1/api/", CONF_VERIFY_SSL: True},
        state=state,
    )
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(auth=SimpleNamespace(token=token))
    return entry


_HANDLERS = {
    "signalk_ha/history/values": ws_history_values,
    "signalk_ha/anchor": ws_anchor,
}


class _MockerSession:
    """Routes ``session.get`` to aioclient_mock without building a real ClientSession.

    A real ClientSession creates an aiodns resolver, which does not run on the
    Windows selector event loop the suite uses.
    """

    def __init__(self, mocker) -> None:
        self._mocker = mocker

    def get(self, url, **kwargs):
        return _RequestContext(self._mocker.match_request("get", url, **kwargs))


class _RequestContext:
    def __init__(self, request) -> None:
        self._request = request

    async def __aenter__(self):
        return await self._request

    async def __aexit__(self, exc_type, exc, tb):
        return None


@pytest.fixture
def ws_client(hass, aioclient_mock):
    """Dispatch commands like the websocket API: validate, run, collect the reply.

    The websocket test client needs a real HTTP server (and aiodns), so the
    handlers are invoked directly with a recording connection instead.
    """
    with patch(
        "custom_components.signalk_ha.websocket.async_get_clientsession",
        return_value=_MockerSession(aioclient_mock),
    ):
        yield hass


async def _call(hass, **msg):
    handler = _HANDLERS[msg["type"]]
    validated = handler._ws_schema({"id": 1, **msg})
    connection = Mock()
    handler(hass, connection, validated)
    await hass.async_block_till_done(wait_background_tasks=True)
    connection.async_handle_exception.assert_not_called()
    if connection.send_result.called:
        msg_id, result = connection.send_result.call_args.args
        return {"id": msg_id, "success": True, "result": result}
    msg_id, code, message = connection.send_error.call_args.args
    return {"id": msg_id, "success": False, "error": {"code": code, "message": message}}


async def test_commands_register(hass) -> None:
    hass.data.setdefault("websocket_api", {})
    async_register_websocket_commands(hass)
    assert {"signalk_ha/history/values", "signalk_ha/anchor"} <= set(hass.data["websocket_api"])


async def test_history_proxies_query_with_token(hass, ws_client, aioclient_mock) -> None:
    # Track card loading the whole voyage of the only configured boat.
    _add_entry(hass)
    aioclient_mock.get(HISTORY_URL, json=HISTORY_PAYLOAD)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z", "to": "2024-06-01T00:00:00Z"},
        resolution=900,
    )

    assert resp["success"] is True
    assert resp["result"] == HISTORY_PAYLOAD
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert url.query["paths"] == "navigation.position"
    assert url.query["from"] == "2024-01-01T00:00:00Z"
    assert url.query["to"] == "2024-06-01T00:00:00Z"
    assert url.query["resolution"] == "900"
    assert headers == {"Authorization": "Bearer tok"}


async def test_history_defaults_to_now(hass, ws_client, aioclient_mock) -> None:
    _add_entry(hass, token=None)
    aioclient_mock.get(HISTORY_URL, json=HISTORY_PAYLOAD)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths="navigation.position",
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is True
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert url.query["to"].endswith("Z")
    assert "resolution" not in url.query
    assert headers is None


async def test_history_targets_entry_by_entity_id(hass, ws_client, aioclient_mock) -> None:
    # Two boats: the card's position entity picks the right server.
    _add_entry(hass, host="other.local")
    entry = _add_entry(hass)
    er.async_get(hass).async_get_or_create(
        "geo_location",
        DOMAIN,
        f"signalk:{entry.entry_id}:{SK_PATH_POSITION}",
        suggested_object_id="ona_position",
        config_entry=entry,
    )
    aioclient_mock.get(HISTORY_URL, json=HISTORY_PAYLOAD)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        entity_id="geo_location.ona_position",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is True
    assert str(aioclient_mock.mock_calls[0][1]).startswith(HISTORY_URL)


async def test_history_targets_entry_by_entry_id(hass, ws_client, aioclient_mock) -> None:
    _add_entry(hass, host="other.local")
    entry = _add_entry(hass)
    aioclient_mock.get(HISTORY_URL, json=HISTORY_PAYLOAD)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        entry_id=entry.entry_id,
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is True


async def test_history_requires_target_with_multiple_entries(hass, ws_client) -> None:
    _add_entry(hass)
    _add_entry(hass, host="other.local")

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "invalid_format"


async def test_history_requires_a_loaded_entry(hass, ws_client) -> None:
    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "invalid_format"


async def test_history_unknown_entry_id(hass, ws_client) -> None:
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)

    for entry_id in ("missing", other.entry_id):
        resp = await _call(
            ws_client,
            type="signalk_ha/history/values",
            entry_id=entry_id,
            paths=["navigation.position"],
            **{"from": "2024-01-01T00:00:00Z"},
        )
        assert resp["success"] is False
        assert resp["error"]["code"] == "not_found"


async def test_history_entry_not_loaded(hass, ws_client) -> None:
    entry = _add_entry(hass, state=ConfigEntryState.SETUP_RETRY)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        entry_id=entry.entry_id,
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "connection_error"


async def test_history_rejects_foreign_entity(hass, ws_client) -> None:
    _add_entry(hass)
    er.async_get(hass).async_get_or_create(
        "sensor", "other", "x", suggested_object_id="not_signalk"
    )

    for entity_id in ("sensor.not_signalk", "sensor.does_not_exist"):
        resp = await _call(
            ws_client,
            type="signalk_ha/history/values",
            entity_id=entity_id,
            paths=["navigation.position"],
            **{"from": "2024-01-01T00:00:00Z"},
        )
        assert resp["success"] is False
        assert resp["error"]["code"] == "not_found"


async def test_history_accepts_hyphenated_paths(hass, ws_client, aioclient_mock) -> None:
    # Battery bank names like "house-bank" are common in Signal K paths.
    _add_entry(hass)
    aioclient_mock.get(HISTORY_URL, json=HISTORY_PAYLOAD)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["electrical.batteries.house-bank.voltage:average"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is True
    assert aioclient_mock.mock_calls[0][1].query["paths"] == (
        "electrical.batteries.house-bank.voltage:average"
    )


@pytest.mark.parametrize("to", ["2024-01-01T00:00:00Z", "2023-12-31T00:00:00Z"])
async def test_history_rejects_empty_or_reversed_range(hass, ws_client, aioclient_mock, to) -> None:
    _add_entry(hass)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z", "to": to},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "invalid_format"
    assert aioclient_mock.call_count == 0


async def test_history_too_large(hass, ws_client, aioclient_mock, monkeypatch) -> None:
    _add_entry(hass)
    monkeypatch.setattr(history, "MAX_HISTORY_BYTES", 10)
    aioclient_mock.get(HISTORY_URL, json=HISTORY_PAYLOAD)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "too_large"


@pytest.mark.parametrize(
    "extra",
    [
        {"paths": []},
        {"paths": ["navigation.position&from=x"]},
        {"paths": ["../admin"]},
        {"paths": ["communication.phoneNumber"]},
        {"paths": ["communication.phoneNumber\n"]},
        {"paths": ["communication.phone-Number"]},
        {"paths": ["communication.phone_Number"]},
        {"paths": ["navigation.position", "communication.email:first"]},
        {"paths": ["navigation.position"], "resolution": 0},
        {"paths": ["navigation.position"], "entry_id": "a", "entity_id": "sensor.a"},
    ],
)
async def test_history_rejects_invalid_input(hass, ws_client, extra) -> None:
    _add_entry(hass)

    with pytest.raises(vol.Invalid):
        await _call(
            ws_client,
            type="signalk_ha/history/values",
            **{"from": "2024-01-01T00:00:00Z"},
            **extra,
        )


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (404, "history_unavailable"),
        (401, "auth_required"),
        (500, "connection_error"),
        (503, "connection_error"),
    ],
)
async def test_history_maps_server_errors(hass, ws_client, aioclient_mock, status, code) -> None:
    # 404: no signalk-parquet (or other history provider) installed.
    _add_entry(hass)
    aioclient_mock.get(HISTORY_URL, status=status)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == code
    # The internal Signal K address stays in the log, not in the browser.
    assert "sk.local" not in resp["error"]["message"]


@pytest.mark.parametrize(
    ("exc", "message"),
    [
        (aiohttp.ClientConnectionError("Cannot connect to host sk.local:3000"), "unreachable"),
        (TimeoutError(), "did not answer in time"),
    ],
)
async def test_history_maps_network_failures(hass, ws_client, aioclient_mock, exc, message) -> None:
    _add_entry(hass)
    aioclient_mock.get(HISTORY_URL, exc=exc)

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "connection_error"
    assert message in resp["error"]["message"]
    assert "sk.local" not in resp["error"]["message"]


async def test_history_invalid_body(hass, ws_client, aioclient_mock) -> None:
    # A reverse proxy answering with an HTML error page.
    _add_entry(hass)
    aioclient_mock.get(HISTORY_URL, text="<html>Bad gateway</html>")

    resp = await _call(
        ws_client,
        type="signalk_ha/history/values",
        paths=["navigation.position"],
        **{"from": "2024-01-01T00:00:00Z"},
    )

    assert resp["success"] is False
    assert resp["error"]["code"] == "connection_error"
    assert "invalid response" in resp["error"]["message"]


async def test_anchor_proxies_with_token(hass, ws_client, aioclient_mock) -> None:
    _add_entry(hass)
    payload = {"position": {"value": {"latitude": 36.6, "longitude": -76.0}}}
    aioclient_mock.get(ANCHOR_URL, json=payload)

    resp = await _call(ws_client, type="signalk_ha/anchor")

    assert resp["success"] is True
    assert resp["result"] == payload
    assert aioclient_mock.mock_calls[0][3] == {"Authorization": "Bearer tok"}


async def test_anchor_without_alarm_returns_empty(hass, ws_client, aioclient_mock) -> None:
    _add_entry(hass)
    aioclient_mock.get(ANCHOR_URL, status=404)

    resp = await _call(ws_client, type="signalk_ha/anchor")

    assert resp["success"] is True
    assert resp["result"] == {}


async def test_anchor_auth_error(hass, ws_client, aioclient_mock) -> None:
    _add_entry(hass)
    aioclient_mock.get(ANCHOR_URL, status=403)

    resp = await _call(ws_client, type="signalk_ha/anchor")

    assert resp["success"] is False
    assert resp["error"]["code"] == "auth_required"
