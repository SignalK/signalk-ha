"""REST helpers for the Signal K v2 History API and anchor data.

The bundled track card reads these through Home Assistant websocket commands
instead of calling Signal K from the browser. That keeps the integration's
access token server side and works wherever the Home Assistant frontend works
(remote access, companion app), independent of Signal K's TLS and CORS setup.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

import async_timeout
from aiohttp import ClientSession

from .auth import AuthRequired, build_auth_headers, build_ssl_param

HISTORY_VALUES_PATH = "/signalk/v2/api/history/values"
ANCHOR_PATH = "/signalk/v1/api/vessels/self/navigation/anchor"

# Multi-year queries are aggregated by the history provider on request, which can
# take far longer than the snappy discovery calls.
HISTORY_TIMEOUT_SECONDS = 60
ANCHOR_TIMEOUT_SECONDS = 10

# Upper bound for a buffered history response. The whole voyage at 15-minute
# resolution is about 1.4 MB; a dense high-resolution query can be hundreds of MB,
# which Home Assistant would otherwise hold in memory and forward to the browser.
MAX_HISTORY_BYTES = 32 * 1024 * 1024

# Signal K answers 404 when no history provider is registered; 501 means the API is
# not implemented. 503 is left out on purpose: it is what a restarting server or a
# proxy returns, and must not tell the user to install a history plugin.
_HISTORY_UNAVAILABLE_STATUSES = (404, 501)


class HistoryUnavailable(Exception):
    """The Signal K server has no History API provider (e.g. signalk-parquet)."""


class HistoryTooLarge(Exception):
    """The history response exceeds MAX_HISTORY_BYTES."""


def build_history_url(
    base_url: str,
    paths: list[str],
    start: datetime,
    end: datetime,
    resolution: int | None,
) -> str:
    """Build the v2 History API values URL on the configured server origin.

    Example:
        base_url:  "http://sk.local:3000/signalk/v1/api/"
        paths:     ["navigation.position"], start 2024-01-01, end 2024-01-02, resolution 900
        result:    "http://sk.local:3000/signalk/v2/api/history/values"
                   "?paths=navigation.position&from=2024-01-01T00%3A00%3A00Z"
                   "&to=2024-01-02T00%3A00%3A00Z&resolution=900"
    """
    query: dict[str, str] = {
        "paths": ",".join(paths),
        "from": _format_utc(start),
        "to": _format_utc(end),
    }
    if resolution is not None:
        query["resolution"] = str(resolution)
    return _with_path(base_url, HISTORY_VALUES_PATH, urlencode(query))


def build_anchor_url(base_url: str) -> str:
    return _with_path(base_url, ANCHOR_PATH, "")


async def async_fetch_history(
    session: ClientSession,
    base_url: str,
    verify_ssl: bool,
    token: str | None,
    paths: list[str],
    start: datetime,
    end: datetime,
    resolution: int | None,
) -> dict[str, Any]:
    url = build_history_url(base_url, paths, start, end, resolution)
    async with async_timeout.timeout(HISTORY_TIMEOUT_SECONDS):
        async with session.get(
            url, ssl=build_ssl_param(verify_ssl), headers=build_auth_headers(token)
        ) as resp:
            if resp.status in (401, 403):
                raise AuthRequired("Authentication required")
            if resp.status in _HISTORY_UNAVAILABLE_STATUSES:
                raise HistoryUnavailable(f"History API answered HTTP {resp.status}")
            resp.raise_for_status()
            data = json.loads(await _read_limited(resp, MAX_HISTORY_BYTES))
            if not isinstance(data, dict):
                raise ValueError("History API did not return an object")
            return data


async def async_fetch_anchor(
    session: ClientSession, base_url: str, verify_ssl: bool, token: str | None
) -> dict[str, Any]:
    """Return the navigation.anchor subtree, or an empty dict when none is published."""
    url = build_anchor_url(base_url)
    async with async_timeout.timeout(ANCHOR_TIMEOUT_SECONDS):
        async with session.get(
            url, ssl=build_ssl_param(verify_ssl), headers=build_auth_headers(token)
        ) as resp:
            if resp.status in (401, 403):
                raise AuthRequired("Authentication required")
            # No anchor alarm plugin, or anchor never set: nothing to draw.
            if resp.status == 404:
                return {}
            resp.raise_for_status()
            data = await resp.json()
            if not isinstance(data, dict):
                raise ValueError("navigation.anchor did not return an object")
            return data


async def _read_limited(resp, limit: int) -> bytes:
    # Stop reading as soon as the body passes the limit instead of buffering it all.
    declared = resp.headers.get("Content-Length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise HistoryTooLarge(f"History response is {declared} bytes")
    body = bytearray()
    async for chunk in resp.content.iter_chunked(64 * 1024):
        body.extend(chunk)
        if len(body) > limit:
            raise HistoryTooLarge(f"History response exceeds {limit} bytes")
    return bytes(body)


def _format_utc(value: datetime) -> str:
    # Naive datetimes are treated as UTC, matching how Signal K timestamps are handled.
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _with_path(base_url: str, path: str, query: str) -> str:
    # Keep the configured scheme/host/port and replace the path, matching how the
    # vessels/self fetch derives its URL from the stored REST base.
    return urlunsplit(urlsplit(base_url)._replace(path=path, query=query, fragment=""))
