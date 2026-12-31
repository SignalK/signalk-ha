"""Home Assistant websocket commands that proxy Signal K REST data to the frontend.

The track card calls these with ``hass.callWS`` so the browser never talks to
Signal K directly; requests reuse the config entry's server URL, TLS setting and
access token.

Commands:
    signalk_ha/history/values  Signal K v2 History API values query.
    signalk_ha/anchor          navigation.anchor subtree (anchor alarm position/radii).

Each command targets one config entry, chosen by ``entry_id``, by ``entity_id``
(any entity of that entry, e.g. its position geo_location), or implicitly when
exactly one Signal K entry is loaded.

Access: any authenticated Home Assistant user may call these, like other read
commands, so dashboards work for non-admin crew. That exposes every path the
Signal K history provider records, not only paths with enabled entities, except
the private contact paths.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp
import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .auth import AuthRequired
from .const import CONF_BASE_URL, CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL, DOMAIN
from .history import (
    HistoryTooLarge,
    HistoryUnavailable,
    async_fetch_anchor,
    async_fetch_history,
)
from .privacy import is_private_path

_LOGGER = logging.getLogger(__name__)

WS_TYPE_HISTORY_VALUES = f"{DOMAIN}/history/values"
WS_TYPE_ANCHOR = f"{DOMAIN}/anchor"

# Error codes the card branches on; keep in sync with signalk-track-card.js.
ERR_HISTORY_UNAVAILABLE = "history_unavailable"
ERR_AUTH_REQUIRED = "auth_required"
ERR_CONNECTION = "connection_error"
ERR_TOO_LARGE = "too_large"

# History API path expressions, optionally with an aggregate method.
# Example: "navigation.position", "electrical.batteries.house-bank.voltage:average"
# Ends in \Z because $ also accepts a trailing newline, which the server strips again; the
# private path check below would then miss "communication.phoneNumber\n".
_HISTORY_PATH = vol.Match(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*(:[a-z_]+)?\Z")


def _public_history_path(value: str) -> str:
    # The history provider would return any recorded path; keep contact details out.
    # Older servers drop "-" and "_" before the lookup, so "phone-Number" reads "phoneNumber".
    path = value.partition(":")[0].replace("-", "").replace("_", "")
    if is_private_path(path):
        raise vol.Invalid("path is not available")
    return value


_TARGET_SCHEMA = {
    vol.Exclusive("entry_id", "target"): cv.string,
    vol.Exclusive("entity_id", "target"): cv.entity_id,
}


class _CommandError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_history_values)
    websocket_api.async_register_command(hass, ws_anchor)


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_HISTORY_VALUES,
        **_TARGET_SCHEMA,
        vol.Required("paths"): vol.All(
            cv.ensure_list, vol.Length(min=1), [vol.All(_HISTORY_PATH, _public_history_path)]
        ),
        vol.Required("from"): cv.datetime,
        vol.Optional("to"): cv.datetime,
        vol.Optional("resolution"): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }
)
@websocket_api.async_response
async def ws_history_values(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    start = msg["from"]
    end = msg.get("to") or dt_util.utcnow()

    async def _fetch(entry: ConfigEntry) -> dict[str, Any]:
        if end <= start:
            raise _CommandError(websocket_api.ERR_INVALID_FORMAT, "'to' must be after 'from'")
        return await async_fetch_history(
            async_get_clientsession(hass),
            entry.data[CONF_BASE_URL],
            entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
            entry.runtime_data.auth.token,
            msg["paths"],
            start,
            end,
            msg.get("resolution"),
        )

    await _async_run(hass, connection, msg, _fetch)


@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_TYPE_ANCHOR,
        **_TARGET_SCHEMA,
    }
)
@websocket_api.async_response
async def ws_anchor(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    async def _fetch(entry: ConfigEntry) -> dict[str, Any]:
        return await async_fetch_anchor(
            async_get_clientsession(hass),
            entry.data[CONF_BASE_URL],
            entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
            entry.runtime_data.auth.token,
        )

    await _async_run(hass, connection, msg, _fetch)


async def _async_run(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    fetch: Callable[[ConfigEntry], Awaitable[dict[str, Any]]],
) -> None:
    # Translate the expected Signal K failure modes into stable error codes so the
    # card can show a precise notice; anything else is a bug and propagates.
    try:
        entry = _resolve_entry(hass, msg)
        try:
            result = await fetch(entry)
        except HistoryUnavailable as err:
            raise _CommandError(
                ERR_HISTORY_UNAVAILABLE,
                "Signal K has no History API provider. Install one such as signalk-parquet.",
            ) from err
        except AuthRequired as err:
            raise _CommandError(
                ERR_AUTH_REQUIRED, "Signal K rejected the integration's access token."
            ) from err
        except HistoryTooLarge as err:
            raise _CommandError(
                ERR_TOO_LARGE,
                "Too much history requested; use a later 'from' or a coarser resolution.",
            ) from err
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            # The exception text can contain the internal Signal K URL; keep it in the
            # log and send the browser only what it needs to show.
            _LOGGER.warning(
                "Signal K request for %s (entry %s) failed: %s", msg["type"], entry.entry_id, err
            )
            raise _CommandError(ERR_CONNECTION, _public_error(err)) from err
    except _CommandError as err:
        connection.send_error(msg["id"], err.code, err.message)
        return
    connection.send_result(msg["id"], result)


def _public_error(err: Exception) -> str:
    if isinstance(err, aiohttp.ClientResponseError):
        return f"Signal K answered HTTP {err.status}."
    if isinstance(err, TimeoutError):
        return "Signal K did not answer in time."
    if isinstance(err, ValueError):
        return "Signal K returned an invalid response."
    return "Signal K is unreachable."


def _resolve_entry(hass: HomeAssistant, msg: dict[str, Any]) -> ConfigEntry:
    entry_id: str | None = msg.get("entry_id")
    entity_id: str | None = msg.get("entity_id")

    if entity_id is not None:
        reg_entry = er.async_get(hass).async_get(entity_id)
        if reg_entry is None or reg_entry.platform != DOMAIN or not reg_entry.config_entry_id:
            raise _CommandError(
                websocket_api.ERR_NOT_FOUND, f"{entity_id} is not a Signal K entity"
            )
        entry_id = reg_entry.config_entry_id

    if entry_id is None:
        loaded = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        if len(loaded) != 1:
            raise _CommandError(
                websocket_api.ERR_INVALID_FORMAT,
                f"{len(loaded)} Signal K entries are loaded; pass entry_id or entity_id",
            )
        return loaded[0]

    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise _CommandError(websocket_api.ERR_NOT_FOUND, f"Unknown Signal K entry {entry_id}")
    if entry.state is not ConfigEntryState.LOADED:
        raise _CommandError(ERR_CONNECTION, f"Signal K entry {entry_id} is not loaded")
    return entry
