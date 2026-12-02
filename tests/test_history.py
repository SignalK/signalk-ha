"""Tests for the Signal K History API and anchor REST helpers."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import aiohttp
import pytest

from custom_components.signalk_ha import history
from custom_components.signalk_ha.auth import AuthRequired
from custom_components.signalk_ha.history import (
    HistoryTooLarge,
    HistoryUnavailable,
    async_fetch_anchor,
    async_fetch_history,
    build_anchor_url,
    build_history_url,
)

BASE_URL = "http://sk.local:3000/signalk/v1/api/"
START = datetime(2024, 1, 1, tzinfo=timezone.utc)
END = datetime(2024, 1, 2, tzinfo=timezone.utc)


class _MockStream:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def iter_chunked(self, size: int):
        for i in range(0, len(self._body), size):
            yield self._body[i : i + size]


class _MockResponse:
    def __init__(self, status: int, payload, content_length: int | None = None) -> None:
        self.status = status
        self._payload = payload
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.content = _MockStream(body)
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(Mock(), (), status=self.status)

    async def json(self):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None


def _session(status: int, payload, content_length: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(get=Mock(return_value=_MockResponse(status, payload, content_length)))


def test_build_history_url_uses_server_origin_and_utc_z() -> None:
    url = build_history_url(BASE_URL, ["navigation.position"], START, END, 900)
    assert url == (
        "http://sk.local:3000/signalk/v2/api/history/values"
        "?paths=navigation.position&from=2024-01-01T00%3A00%3A00Z"
        "&to=2024-01-02T00%3A00%3A00Z&resolution=900"
    )


def test_build_history_url_joins_paths_and_omits_resolution() -> None:
    url = build_history_url(
        "https://boat.example:443/signalk/v1/api/",
        ["navigation.position", "navigation.speedOverGround:average"],
        START,
        END,
        None,
    )
    assert url.startswith("https://boat.example:443/signalk/v2/api/history/values?")
    assert "paths=navigation.position%2Cnavigation.speedOverGround%3Aaverage" in url
    assert "resolution" not in url


def test_build_history_url_converts_offsets_and_naive_times_to_utc() -> None:
    zurich = timezone(timedelta(hours=1))
    url = build_history_url(
        BASE_URL,
        ["navigation.position"],
        datetime(2024, 1, 1, 1, 0, tzinfo=zurich),
        datetime(2024, 1, 2),
        1,
    )
    assert "from=2024-01-01T00%3A00%3A00Z" in url
    assert "to=2024-01-02T00%3A00%3A00Z" in url


def test_build_anchor_url() -> None:
    assert (
        build_anchor_url(BASE_URL)
        == "http://sk.local:3000/signalk/v1/api/vessels/self/navigation/anchor"
    )


async def test_fetch_history_returns_payload_and_sends_token() -> None:
    payload = {"data": [["2024-01-01T00:00:00Z", [10.1, 54.3]]]}
    session = _session(200, payload)

    result = await async_fetch_history(
        session, BASE_URL, False, "tok", ["navigation.position"], START, END, 900
    )

    assert result == payload
    kwargs = session.get.call_args.kwargs
    assert kwargs["headers"] == {"Authorization": "Bearer tok"}
    assert kwargs["ssl"] is False


@pytest.mark.parametrize("status", [404, 501])
async def test_fetch_history_unavailable(status: int) -> None:
    with pytest.raises(HistoryUnavailable):
        await async_fetch_history(
            _session(status, {}), BASE_URL, True, None, ["navigation.position"], START, END, 900
        )


@pytest.mark.parametrize("status", [401, 403])
async def test_fetch_history_auth_required(status: int) -> None:
    with pytest.raises(AuthRequired):
        await async_fetch_history(
            _session(status, {}), BASE_URL, True, None, ["navigation.position"], START, END, 900
        )


@pytest.mark.parametrize("status", [500, 503])
async def test_fetch_history_server_error_raises(status: int) -> None:
    # 503: Signal K restarting or a proxy without a backend; transient, not "no provider".
    with pytest.raises(aiohttp.ClientResponseError):
        await async_fetch_history(
            _session(status, {}), BASE_URL, True, None, ["navigation.position"], START, END, 900
        )


async def test_fetch_history_invalid_json_raises() -> None:
    with pytest.raises(ValueError):
        await async_fetch_history(
            _session(200, b"<html>proxy error</html>"),
            BASE_URL,
            True,
            None,
            ["navigation.position"],
            START,
            END,
            900,
        )


async def test_fetch_history_rejects_large_declared_body() -> None:
    with pytest.raises(HistoryTooLarge):
        await async_fetch_history(
            _session(200, {}, content_length=history.MAX_HISTORY_BYTES + 1),
            BASE_URL,
            True,
            None,
            ["navigation.position"],
            START,
            END,
            1,
        )


async def test_fetch_history_stops_reading_past_the_limit(monkeypatch) -> None:
    # Chunked responses carry no Content-Length; the limit applies while streaming.
    monkeypatch.setattr(history, "MAX_HISTORY_BYTES", 100)
    payload = {"data": [["2024-01-01T00:00:00Z", [10.1, 54.3]]] * 20}
    with pytest.raises(HistoryTooLarge):
        await async_fetch_history(
            _session(200, payload), BASE_URL, True, None, ["navigation.position"], START, END, 1
        )


async def test_fetch_history_body_at_the_limit_is_accepted(monkeypatch) -> None:
    payload = {"data": []}
    monkeypatch.setattr(history, "MAX_HISTORY_BYTES", len(json.dumps(payload)))
    result = await async_fetch_history(
        _session(200, payload), BASE_URL, True, None, ["navigation.position"], START, END, 1
    )
    assert result == payload


async def test_fetch_history_non_object_raises() -> None:
    with pytest.raises(ValueError):
        await async_fetch_history(
            _session(200, []), BASE_URL, True, None, ["navigation.position"], START, END, 900
        )


async def test_fetch_anchor_returns_payload() -> None:
    # Anchor alarm plugin with an armed anchor.
    payload = {
        "position": {"value": {"latitude": 36.64, "longitude": -76.06}},
        "maxRadius": {"value": 50},
    }
    session = _session(200, payload)

    assert await async_fetch_anchor(session, BASE_URL, True, "tok") == payload
    assert session.get.call_args.kwargs["headers"] == {"Authorization": "Bearer tok"}


async def test_fetch_anchor_missing_is_empty() -> None:
    assert await async_fetch_anchor(_session(404, {}), BASE_URL, True, None) == {}


@pytest.mark.parametrize("status", [401, 403])
async def test_fetch_anchor_auth_required(status: int) -> None:
    with pytest.raises(AuthRequired):
        await async_fetch_anchor(_session(status, {}), BASE_URL, True, None)


async def test_fetch_anchor_server_error_raises() -> None:
    with pytest.raises(aiohttp.ClientResponseError):
        await async_fetch_anchor(_session(500, {}), BASE_URL, True, None)


async def test_fetch_anchor_non_object_raises() -> None:
    with pytest.raises(ValueError):
        await async_fetch_anchor(_session(200, "x"), BASE_URL, True, None)
