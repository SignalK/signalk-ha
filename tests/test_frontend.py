"""Tests for serving the bundled track card."""

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

from custom_components.signalk_ha import websocket
from custom_components.signalk_ha.frontend import CARD_PATH, CARD_URL, async_register_frontend


def test_card_is_shipped_with_the_integration() -> None:
    assert CARD_PATH.is_file()
    assert "customElements.define('signalk-track-card'" in CARD_PATH.read_text(encoding="utf-8")


def test_card_error_codes_match_websocket_commands() -> None:
    # The card branches on these codes; a rename on either side would silently
    # turn precise notices into the generic error.
    card = CARD_PATH.read_text(encoding="utf-8")
    codes = dict(re.findall(r"const (ERR_\w+) = '(\w+)';", card))
    assert codes == {
        "ERR_HISTORY_UNAVAILABLE": websocket.ERR_HISTORY_UNAVAILABLE,
        "ERR_AUTH_REQUIRED": websocket.ERR_AUTH_REQUIRED,
        "ERR_TOO_LARGE": websocket.ERR_TOO_LARGE,
    }


async def test_registers_static_path_and_versioned_module(hass) -> None:
    hass.config.components.add("frontend")
    hass.data[DATA_EXTRA_MODULE_URL] = set()
    http = SimpleNamespace(async_register_static_paths=AsyncMock())

    with (
        patch.object(hass, "http", http, create=True),
        patch(
            "custom_components.signalk_ha.frontend.async_get_integration",
            AsyncMock(return_value=SimpleNamespace(version="9.9.9")),
        ),
    ):
        await async_register_frontend(hass)

    (configs,) = http.async_register_static_paths.await_args.args
    assert [(c.url_path, c.path, c.cache_headers) for c in configs] == [
        (CARD_URL, str(CARD_PATH), True)
    ]
    # The version query makes browsers reload the card after an upgrade.
    assert hass.data[DATA_EXTRA_MODULE_URL] == {f"{CARD_URL}?v=9.9.9"}


async def test_skips_registration_without_frontend(hass) -> None:
    http = SimpleNamespace(async_register_static_paths=AsyncMock())

    with patch.object(hass, "http", http, create=True):
        await async_register_frontend(hass)

    http.async_register_static_paths.assert_not_awaited()
