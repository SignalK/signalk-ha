import json
from types import SimpleNamespace

import pytest
from homeassistant.components.diagnostics import REDACTED
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.signalk_ha.auth import SignalKAuthManager
from custom_components.signalk_ha.const import (
    CONF_SERVER_ID,
    CONF_SERVER_VERSION,
    DOMAIN,
)
from custom_components.signalk_ha.diagnostics import (
    _redact_text,
    async_get_config_entry_diagnostics,
)
from custom_components.signalk_ha.runtime import SignalKRuntimeData


async def test_diagnostics_redacts_urls(hass) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERVER_ID: "signalk-server-node", CONF_SERVER_VERSION: "2.19.0"},
    )
    entry.add_to_hass(hass)

    cfg = SimpleNamespace(
        base_url="http://sk.local:3000/signalk/v1/api/",
        ws_url="ws://sk.local:3000/signalk/v1/stream?subscribe=none",
        vessel_id="mmsi:261006533",
        vessel_name="ONA",
    )
    coordinator = SimpleNamespace(
        config=cfg,
        connection_state="connected",
        last_error=None,
        counters={"messages": 0, "parse_errors": 0, "reconnects": 0},
        reconnect_count=0,
        last_message=None,
        last_update_by_path={},
        last_fix_by_path={},
        last_backoff=0.0,
        subscribed_paths=[],
        notification_count=0,
        last_notification=None,
    )
    discovery = SimpleNamespace(conflicts=[], last_refresh=None)
    auth = SignalKAuthManager("token123")
    auth.mark_success()
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=discovery,
        auth=auth,
    )

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["config"]["rest_url"] == REDACTED
    assert diagnostics["config"]["ws_url"] == REDACTED
    assert diagnostics["config"]["vessel_id"] == REDACTED
    assert diagnostics["config"]["vessel_name"] == REDACTED
    assert diagnostics["auth"]["token_present"] is True
    assert diagnostics["last_update_by_path"] == {}
    assert diagnostics["notifications"]["count"] == 0
    assert diagnostics["notifications"]["last"] is None
    assert diagnostics["config"]["server_id"] == "signalk-server-node"
    assert diagnostics["config"]["server_version"] == "2.19.0"


async def test_diagnostics_no_runtime_data(hass) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERVER_ID: "signalk-server-node", CONF_SERVER_VERSION: "2.19.0"},
    )
    entry.add_to_hass(hass)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["error"] == "no_runtime_data"


async def test_diagnostics_handles_none_timestamps(hass) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERVER_ID: "signalk-server-node", CONF_SERVER_VERSION: "2.19.0"},
    )
    entry.add_to_hass(hass)

    cfg = SimpleNamespace(
        base_url="http://sk.local:3000/signalk/v1/api/",
        ws_url="ws://sk.local:3000/signalk/v1/stream?subscribe=none",
        vessel_id="mmsi:261006533",
        vessel_name="ONA",
    )
    coordinator = SimpleNamespace(
        config=cfg,
        connection_state="connected",
        last_error=None,
        counters={"messages": 0, "parse_errors": 0, "reconnects": 0},
        reconnect_count=0,
        last_message=None,
        last_update_by_path={"navigation.speedOverGround": None},
        last_fix_by_path={"navigation.position": dt_util.utc_from_timestamp(0)},
        last_backoff=0.0,
        subscribed_paths=[],
        notification_count=0,
        last_notification=None,
    )
    discovery = SimpleNamespace(conflicts=[], last_refresh=None)
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=discovery,
        auth=SignalKAuthManager(None),
    )

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["last_update_by_path"]["navigation.speedOverGround"] is None
    assert diagnostics["last_fix_by_path"] == {"navigation.position": "1970-01-01T00:00:00+00:00"}


def _coordinator(**overrides) -> SimpleNamespace:
    cfg = SimpleNamespace(
        host="sk.local",
        base_url="http://sk.local:3000/signalk/v1/api/",
        ws_url="ws://sk.local:3000/signalk/v1/stream?subscribe=none",
        vessel_id="mmsi:261006533",
        vessel_name="Windsong",
    )
    attributes = {
        "config": cfg,
        "connection_state": "connected",
        "last_error": None,
        "counters": {"messages": 0, "parse_errors": 0, "reconnects": 0},
        "reconnect_count": 0,
        "last_message": None,
        "last_update_by_path": {},
        "last_fix_by_path": {},
        "last_backoff": 0.0,
        "subscribed_paths": [],
        "notification_count": 0,
        "last_notification": None,
    }
    return SimpleNamespace(**{**attributes, **overrides})


async def _diagnostics(hass, coordinator: SimpleNamespace, auth: SignalKAuthManager) -> dict:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=SimpleNamespace(conflicts=[], last_refresh=None),
        auth=auth,
    )
    return await async_get_config_entry_diagnostics(hass, entry)


async def test_diagnostics_redacts_last_notification(hass) -> None:
    received_at = dt_util.utcnow()
    coordinator = _coordinator(
        notification_count=2,
        last_notification={
            "vessel_id": "mmsi:261006533",
            "vessel_name": "Windsong",
            "path": "notifications.navigation.anchor",
            "value": {
                "state": "alarm",
                "message": "Windsong is dragging",
                "position": {"latitude": 54.33, "longitude": 10.17},
            },
            "message": "Windsong is dragging",
            "state": "alarm",
            "method": ["visual", "sound"],
            "received_at": received_at,
        },
    )

    diagnostics = await _diagnostics(hass, coordinator, SignalKAuthManager(None))

    assert diagnostics["notifications"] == {
        "count": 2,
        "last": {
            "vessel_id": REDACTED,
            "vessel_name": REDACTED,
            "path": "notifications.navigation.anchor",
            "value": REDACTED,
            "message": REDACTED,
            "state": "alarm",
            "method": ["visual", "sound"],
            "received_at": received_at.isoformat(),
        },
    }
    dumped = json.dumps(diagnostics, default=str)
    assert "261006533" not in dumped
    assert "Windsong" not in dumped


async def test_diagnostics_scrubs_errors(hass) -> None:
    coordinator = _coordinator(last_error="Cannot connect to host sk.local:3000 ssl:default")
    auth = SignalKAuthManager("token123")
    auth.mark_failure("403 for ws://sk.local:3000/signalk/v1/stream")

    diagnostics = await _diagnostics(hass, coordinator, auth)

    assert diagnostics["last_error"] == f"Cannot connect to host {REDACTED} ssl:default"
    assert diagnostics["auth"]["last_error"] == f"403 for {REDACTED}"


@pytest.mark.parametrize("vessel", ["urn:mrn:imo:mmsi:244813000", "244813000"])
async def test_diagnostics_redacts_other_vessel_in_notification_path(hass, vessel) -> None:
    prefix = "notifications.navigation.closestApproach"
    coordinator = _coordinator(last_notification={"path": f"{prefix}.{vessel}", "state": "alarm"})

    diagnostics = await _diagnostics(hass, coordinator, SignalKAuthManager(None))

    assert diagnostics["notifications"]["last"]["path"] == f"{prefix}.{REDACTED}"


_R = REDACTED


@pytest.mark.parametrize(
    ("hosts", "text", "expected"),
    [
        (
            {"sk.local"},
            "ClientConnectorError: Cannot connect to host sk.local:3000 ssl:default "
            "[Connect call failed ('192.168.1.5', 3000)]",
            f"ClientConnectorError: Cannot connect to host {_R} ssl:default "
            f"[Connect call failed ('{_R}', 3000)]",
        ),
        (
            {"boat.example.com"},
            "WebSocket error: 403, message='Invalid response status', "
            "url='wss://boat.example.com/signalk/v1/stream?subscribe=none'",
            f"WebSocket error: 403, message='Invalid response status', url='{_R}'",
        ),
        (
            {"boat.example.com"},
            "ClientConnectorCertificateError: certificate is not valid for 'Boat.Example.com'",
            f"ClientConnectorCertificateError: certificate is not valid for '{_R}'",
        ),
        (
            set(),
            "OSError: connect to [fe80::1%eth0]:3000 failed",
            f"OSError: connect to [{_R}]:3000 failed",
        ),
        (set(), "OSError: no route to fd00::12", f"OSError: no route to {_R}"),
        (set(), "OSError: refused by 10.0.0.2:3000", f"OSError: refused by {_R}"),
        (
            set(),
            "ClientConnectorDNSError: Cannot connect to host other-boat.lan:3000 ssl:default "
            "[Name or service not known]",
            f"ClientConnectorDNSError: Cannot connect to host {_R} ssl:default "
            "[Name or service not known]",
        ),
        (set(), "resolve myboat.local failed", f"resolve {_R} failed"),
        (set(), "myboat.local: timed out", f"{_R}: timed out"),
        (set(), "192.168.1.5: timed out", f"{_R}: timed out"),
        (set(), "refused by peer=10.0.0.2:3000.", f"refused by peer={_R}."),
        (set(), "403 for ws://boat.lan/stream?token=abc", f"403 for {_R}"),
        (set(), "OSError: [Host is down]", "OSError: [Host is down]"),
        (
            {"pi"},
            "BrokenPipeError: pipe to pi:3000 closed",
            f"BrokenPipeError: pipe to {_R}:3000 closed",
        ),
        ({"sk.local"}, "Inactivity timeout", "Inactivity timeout"),
        ({"sk.local"}, "WebSocket auth failed (401)", "WebSocket auth failed (401)"),
        (set(), None, None),
        (set(), "", ""),
        (
            set(),
            "403, url='ws://192.168.1.5:3000/signalk/v1/str",
            f"403, url='{_R}",
        ),
    ],
)
def test_redact_text(hosts, text, expected) -> None:
    assert _redact_text(text, hosts) == expected
