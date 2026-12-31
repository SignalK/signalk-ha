"""Signal K paths that hold personal contact details.

Entity states are recorded and visible to every Home Assistant user, so these paths
never become entities, are never subscribed and are not served through the history
command. Call signs are not listed: they identify the vessel like its name does.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .entity_utils import path_from_unique_id

_LOGGER = logging.getLogger(__name__)

_PRIVATE_PATHS = frozenset(
    {
        "communication.phoneNumber",
        "communication.satPhoneNumber",
        "communication.email",
        "communication.emailHf",
        "communication.skipperName",
        "communication.crewNames",
    }
)
# A server can publish any tree, so whatever it nests below a private path is private too.
_PRIVATE_SUBTREES = tuple(f"{path}." for path in _PRIVATE_PATHS)


def is_private_path(path: str) -> bool:
    return path in _PRIVATE_PATHS or path.startswith(_PRIVATE_SUBTREES)


@callback
def async_remove_private_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove registry entries that earlier releases created for private paths."""
    registry = er.async_get(hass)
    removed = 0
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        path = path_from_unique_id(registry_entry.unique_id)
        if path and is_private_path(path):
            registry.async_remove(registry_entry.entity_id)
            removed += 1
    if removed:
        _LOGGER.info("Removed %d entities that exposed personal contact details", removed)
