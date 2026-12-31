"""Recorder footprint: what the entities store in the Home Assistant database."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import StateAttributes, States, StatesMeta
from homeassistant.components.recorder.util import session_scope
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SSL
from homeassistant.util import dt as dt_util
from homeassistant.util.json import json_loads
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockEntityPlatform
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.signalk_ha.auth import SignalKAuthManager
from custom_components.signalk_ha.const import (
    CONF_VESSEL_ID,
    CONF_VESSEL_NAME,
    DOMAIN,
    SK_PATH_POSITION,
)
from custom_components.signalk_ha.coordinator import ConnectionState, SignalKCoordinator
from custom_components.signalk_ha.device_tracker import SignalKPositionTracker
from custom_components.signalk_ha.discovery import DiscoveredEntity, DiscoveryResult
from custom_components.signalk_ha.geo_location import SignalKPositionGeolocation
from custom_components.signalk_ha.sensor import SignalKSensor

SOG = "navigation.speedOverGround"


def _spec(path: str, kind: str) -> DiscoveredEntity:
    return DiscoveredEntity(
        path=path,
        name=path,
        kind=kind,
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )


def _coordinator(hass, entry: MockConfigEntry) -> SignalKCoordinator:
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {}
    return coordinator


def _receive(
    coordinator: SignalKCoordinator, path: str, value, source: str, seen: datetime
) -> None:
    coordinator.data = {path: value}
    coordinator._last_update_by_path[path] = seen
    coordinator._last_source_by_path[path] = source


async def _recorded_attributes(hass, entity_id: str) -> list[tuple[int, dict]]:
    """Return (attributes row id, attributes) for every recorded state, oldest first."""

    def _query() -> list[tuple[int, dict]]:
        with session_scope(hass=hass, read_only=True) as session:
            rows = (
                session.query(StateAttributes.attributes_id, StateAttributes.shared_attrs)
                .join(States, States.attributes_id == StateAttributes.attributes_id)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .filter(StatesMeta.entity_id == entity_id)
                .order_by(States.state_id)
                .all()
            )
            return [(attributes_id, json_loads(attrs)) for attributes_id, attrs in rows]

    return await get_instance(hass).async_add_executor_job(_query)


@pytest.fixture
def entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="entry1",
        data={
            CONF_HOST: "sk.local",
            CONF_PORT: 3000,
            CONF_SSL: False,
            CONF_VESSEL_ID: "mmsi:261006533",
            CONF_VESSEL_NAME: "ONA",
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_sensor_updates_share_attribute_rows(recorder_mock, hass, entry) -> None:
    # Two GPS receivers feed SOG alternately, so the source flips on every update.
    spec = _spec(SOG, "sensor")
    coordinator = _coordinator(hass, entry)
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    sensor.entity_id = "sensor.sog"
    sensor._attr_entity_registry_enabled_default = True
    start = dt_util.utcnow()
    _receive(coordinator, SOG, 5.0, "gps.1", start)
    await MockEntityPlatform(hass, platform_name=DOMAIN).async_add_entities([sensor])

    for step in range(1, 6):
        seen = start + timedelta(seconds=step)
        _receive(coordinator, SOG, 5.0 + step, f"gps.{step % 2 + 1}", seen)
        sensor.async_write_ha_state()
        # The live state keeps the timestamp for dashboards and automations.
        assert hass.states.get(sensor.entity_id).attributes["last_seen"] == seen.isoformat()
    await async_wait_recording_done(hass)

    recorded = await _recorded_attributes(hass, sensor.entity_id)
    assert len(recorded) == 6
    assert all("last_seen" not in attrs for _, attrs in recorded)
    assert {attrs["source"] for _, attrs in recorded} == {"gps.1", "gps.2"}
    # One row per distinct source, however many states are written.
    assert len({attributes_id for attributes_id, _ in recorded}) == 2


async def test_position_refresh_at_anchor_shares_one_attribute_row(
    recorder_mock, hass, entry
) -> None:
    # At anchor the position is rewritten periodically with unchanged coordinates.
    spec = _spec(SK_PATH_POSITION, "geo_location")
    position = {"latitude": 47.5, "longitude": 8.6}
    coordinator = _coordinator(hass, entry)
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    geo = SignalKPositionGeolocation(coordinator, discovery, entry)
    geo.entity_id = "geo_location.position"
    geo._attr_entity_registry_enabled_default = True
    start = dt_util.utcnow()
    _receive(coordinator, SK_PATH_POSITION, position, "gps.1", start)
    await MockEntityPlatform(hass, domain="geo_location", platform_name=DOMAIN).async_add_entities(
        [geo]
    )

    for step in range(1, 4):
        seen = start + timedelta(minutes=step)
        _receive(coordinator, SK_PATH_POSITION, position, "gps.1", seen)
        geo.async_write_ha_state()
        assert hass.states.get(geo.entity_id).attributes["last_seen"] == seen.isoformat()
    await async_wait_recording_done(hass)

    recorded = await _recorded_attributes(hass, geo.entity_id)
    assert len(recorded) == 4
    assert all("last_seen" not in attrs for _, attrs in recorded)
    assert all(attrs["latitude"] == 47.5 for _, attrs in recorded)
    assert len({attributes_id for attributes_id, _ in recorded}) == 1


async def test_tracker_at_anchor_shares_one_attribute_row(recorder_mock, hass, entry) -> None:
    # The tracker publishes every new fix, also when the vessel does not move.
    spec = _spec(SK_PATH_POSITION, "geo_location")
    position = {"latitude": 47.5, "longitude": 8.6}
    coordinator = _coordinator(hass, entry)
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    tracker = SignalKPositionTracker(coordinator, discovery, entry)
    tracker.entity_id = "device_tracker.position"
    start = dt_util.utcnow()
    coordinator._position_fixes.update(position, start, start)
    _receive(coordinator, SK_PATH_POSITION, position, "gps.1", start)
    await MockEntityPlatform(
        hass, domain="device_tracker", platform_name=DOMAIN
    ).async_add_entities([tracker])

    for step in range(1, 4):
        fix_at = start + timedelta(seconds=step)
        coordinator._position_fixes.update(position, fix_at, fix_at)
        tracker.async_write_ha_state()
        assert hass.states.get(tracker.entity_id).attributes["last_fix_at"] == fix_at.isoformat()
    await async_wait_recording_done(hass)

    recorded = await _recorded_attributes(hass, tracker.entity_id)
    assert len(recorded) == 4
    assert all("last_fix_at" not in attrs for _, attrs in recorded)
    assert all(attrs["latitude"] == 47.5 for _, attrs in recorded)
    assert len({attributes_id for attributes_id, _ in recorded}) == 1
