"""One-off cleanup of long-term statistics that no longer match how a sensor records.

Headings, courses and wind angles used to be recorded with an arithmetic mean under units
such as "° T". They now use MEASUREMENT_ANGLE, whose circular mean Home Assistant will not
merge with the old rows: it pauses statistics for the entity and raises a repair issue
until someone deletes them by hand. The old means were wrong for a quantity that wraps at
360°, so nothing worth keeping is lost by clearing them here instead.

The check runs on every setup and is idempotent: once cleared, the recorder recreates the
metadata with a circular mean and the entity is skipped from then on.
"""

from __future__ import annotations

import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.components.sensor import SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from sqlalchemy.exc import SQLAlchemyError

from .entity_utils import path_from_unique_id
from .mapping import lookup_mapping

_LOGGER = logging.getLogger(__name__)


def circular_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Sensors of this entry whose mapping records a circular mean."""
    registry = er.async_get(hass)
    entity_ids: set[str] = set()
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registry_entry.domain != "sensor":
            continue
        path = path_from_unique_id(registry_entry.unique_id)
        mapping = lookup_mapping(path) if path else None
        if mapping and mapping.state_class == SensorStateClass.MEASUREMENT_ANGLE:
            entity_ids.add(registry_entry.entity_id)
    return entity_ids


async def async_clear_arithmetic_angle_statistics(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear statistics of circular sensors that were recorded with an arithmetic mean."""
    if "recorder" not in hass.config.components:
        return
    entity_ids = circular_entity_ids(hass, entry)
    if not entity_ids:
        return
    instance = get_instance(hass)
    try:
        metadata = await instance.async_add_executor_job(
            lambda: get_metadata(hass, statistic_ids=entity_ids)
        )
    except SQLAlchemyError as ex:
        # Best effort: sensors must still come up. Home Assistant raises its own repair
        # issue for the stale statistics, and the next setup tries again.
        _LOGGER.warning("Could not read statistics metadata for angle sensors: %s", ex)
        return
    stale = sorted(
        statistic_id
        for statistic_id, (_, meta) in metadata.items()
        if meta.get("mean_type") == StatisticMeanType.ARITHMETIC
    )
    if not stale:
        return
    _LOGGER.info(
        "Clearing long-term statistics recorded with an arithmetic mean for angle sensors: %s",
        ", ".join(stale),
    )
    instance.async_clear_statistics(stale)
