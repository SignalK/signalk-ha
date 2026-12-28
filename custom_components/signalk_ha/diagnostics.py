"""Diagnostics payload for support and troubleshooting.

The file is meant to be attached to public issues, so it must not identify the vessel
or reveal where its server is.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import CONF_SERVER_ID, CONF_SERVER_VERSION
from .schema import SCHEMA_VERSION

# "value" and "message" are those of the last notification; alarms such as anchor or
# man overboard put positions there.
TO_REDACT = {"rest_url", "ws_url", "vessel_id", "vessel_name", "value", "message"}

# A run of characters that can form a URL or host; quotes, brackets and commas end it.
_TOKEN = r"[^\s'\"()\[\],<>]+"
# aiohttp: "Cannot connect to host other-boat.lan:3000 ssl:default" -> "other-boat.lan:3000"
# Anchored on "to host", so that "Host is down" stays readable.
_AFTER_HOST_WORD = re.compile(rf"(\bto host\s+){_TOKEN}", re.IGNORECASE)
# "192.168.1.5:3000" -> ":3000"
_PORT_SUFFIX = re.compile(r":\d+$")
# Collision alarms name the other vessel in the notification path, and a boat close by gives
# away the position: "notifications.navigation.closestApproach.urn:mrn:imo:mmsi:244813000"
_VESSEL_ID = re.compile(r"urn:mrn:[^.]+|(?<!\d)\d{9}(?!\d)")


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    # Redact by key over the whole payload: the last notification repeats the vessel
    # id and name, and a nested copy must not be missed.
    return async_redact_data(_collect(entry), TO_REDACT)


def _known_hosts(cfg: Any) -> set[str]:
    """Host names this entry talks to: the configured host and the discovered REST/WS hosts."""
    hosts = {
        getattr(cfg, "host", None),
        urlsplit(cfg.base_url).hostname,
        urlsplit(cfg.ws_url).hostname,
    }
    return {host for host in hosts if host}


def _redact_token(match: re.Match[str]) -> str:
    token = match.group()
    if "://" in token:
        return REDACTED
    # "peer=10.0.0.2:3000:" -> prefix "peer=", stem "10.0.0.2:3000", trailing ":"
    label, equals, address = token.rpartition("=")
    stem = address.rstrip(".:")
    redacted = f"{label}{equals}{REDACTED}{address[len(stem) :]}"
    host = _PORT_SUFFIX.sub("", stem)
    if host.lower().endswith((".local", ".local.")):
        return redacted
    # A bare IPv6 address can end in ":<digits>" or "::", so try the longer forms first.
    for candidate in (address, stem, host):
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            continue
        return redacted
    return token


def _redact_text(text: str | None, hosts: Iterable[str]) -> str | None:
    """Remove server addresses from a transport error, keeping class and reason readable."""
    if not text:
        return text
    # Longest first, so a short name cannot split a longer one. The boundaries keep a host
    # called "pi" from matching inside "pipe".
    for host in sorted(hosts, key=len, reverse=True):
        text = re.sub(
            rf"(?<![\w.-]){re.escape(host)}(?![\w-])", REDACTED, text, flags=re.IGNORECASE
        )
    text = _AFTER_HOST_WORD.sub(rf"\1{REDACTED}", text)
    return re.sub(_TOKEN, _redact_token, text)


def _collect(entry: ConfigEntry) -> dict:
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return {"error": "no_runtime_data"}
    coordinator = runtime.coordinator
    discovery = runtime.discovery
    auth = runtime.auth
    cfg = coordinator.config
    hosts = _known_hosts(cfg)

    last_message = coordinator.last_message
    last_message_iso = dt_util.as_utc(last_message).isoformat() if last_message else None

    updates: dict[str, str | None] = {}
    for path, timestamp in coordinator.last_update_by_path.items():
        updates[path] = dt_util.as_utc(timestamp).isoformat() if timestamp else None

    # Compared with the receive times above, these reveal missing timestamps and clock drift.
    fixes = {
        path: dt_util.as_utc(timestamp).isoformat()
        for path, timestamp in coordinator.last_fix_by_path.items()
    }

    last_refresh = discovery.last_refresh
    last_refresh_iso = dt_util.as_utc(last_refresh).isoformat() if last_refresh else None

    auth_last_success = auth.last_success if auth else None
    auth_last_success_iso = (
        dt_util.as_utc(auth_last_success).isoformat() if auth_last_success else None
    )
    last_notification = coordinator.last_notification
    if last_notification and last_notification.get("received_at"):
        received_at = last_notification["received_at"]
        last_notification = {
            **last_notification,
            "received_at": dt_util.as_utc(received_at).isoformat(),
        }
    if last_notification and last_notification.get("path"):
        last_notification = {
            **last_notification,
            "path": _VESSEL_ID.sub(REDACTED, last_notification["path"]),
        }

    return {
        "config": {
            "rest_url": cfg.base_url,
            "ws_url": cfg.ws_url,
            "vessel_id": cfg.vessel_id,
            "vessel_name": cfg.vessel_name,
            "schema_version": SCHEMA_VERSION,
            "server_id": entry.data.get(CONF_SERVER_ID),
            "server_version": entry.data.get(CONF_SERVER_VERSION),
        },
        "auth": {
            "state": auth.state.value if auth else None,
            "access_request_active": auth.access_request_active if auth else None,
            "token_present": auth.token_present if auth else None,
            "last_error": _redact_text(auth.last_error, hosts) if auth else None,
            "last_success": auth_last_success_iso,
        },
        "connection_state": coordinator.connection_state,
        "last_error": _redact_text(coordinator.last_error, hosts),
        "counters": coordinator.counters,
        "reconnect_count": coordinator.reconnect_count,
        "last_backoff_seconds": coordinator.last_backoff,
        "last_message": last_message_iso,
        "last_rest_refresh": last_refresh_iso,
        "subscribed_path_count": len(coordinator.subscribed_paths),
        "notifications": {
            "count": coordinator.notification_count,
            "last": last_notification,
        },
        "metadata_conflicts": [
            {
                "path": conflict.path,
                "meta_units": conflict.meta_units,
                "expected": conflict.expected_units,
            }
            for conflict in discovery.conflicts
        ],
        "last_update_by_path": updates,
        "last_fix_by_path": fixes,
    }
