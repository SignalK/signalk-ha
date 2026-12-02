"""Serve the bundled Lovelace track card so users need no manual resource entry.

The card is registered as an extra frontend module, which every Home Assistant
frontend loads on startup. The integration version is appended as a query
string so browsers fetch the new card after an upgrade despite cache headers.
"""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

CARD_FILENAME = "signalk-track-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILENAME}"
CARD_PATH = Path(__file__).parent / "www" / CARD_FILENAME


async def async_register_frontend(hass: HomeAssistant) -> None:
    # Headless setups (no frontend configured) have nothing to serve the card to.
    if "frontend" not in hass.config.components:
        return
    integration = await async_get_integration(hass, DOMAIN)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_PATH), cache_headers=True)]
    )
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
