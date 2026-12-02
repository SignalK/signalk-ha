"""Headings, courses and wind angles record a circular mean, and old arithmetic statistics go."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    get_metadata,
)
from homeassistant.components.sensor import STATE_CLASS_UNITS, SensorStateClass
from homeassistant.const import DEGREE
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from sqlalchemy.exc import OperationalError

from custom_components.signalk_ha.auth import SignalKAuthManager
from custom_components.signalk_ha.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SSL,
    CONF_VESSEL_ID,
    CONF_VESSEL_NAME,
    DOMAIN,
)
from custom_components.signalk_ha.coordinator import ConnectionState, SignalKCoordinator
from custom_components.signalk_ha.discovery import DiscoveryResult, discover_entities
from custom_components.signalk_ha.mapping import _EXACT_MAPPING, Conversion, lookup_mapping
from custom_components.signalk_ha.sensor import SignalKSensor, _registry_sensor_specs
from custom_components.signalk_ha.statistics_migration import (
    async_clear_arithmetic_angle_statistics,
    circular_entity_ids,
)

CIRCULAR_PATHS = (
    "navigation.headingTrue",
    "navigation.headingMagnetic",
    "navigation.courseOverGroundTrue",
    "navigation.courseOverGroundMagnetic",
    "environment.wind.angleApparent",
    "environment.wind.angleTrueWater",
    "environment.wind.angleTrueGround",
    "environment.wind.directionTrue",
    "environment.wind.directionMagnetic",
)


@pytest.mark.parametrize("path", CIRCULAR_PATHS)
def test_mapped_wrapping_angles_record_a_circular_mean(path: str) -> None:
    mapping = lookup_mapping(path)

    assert mapping is not None
    assert mapping.state_class == SensorStateClass.MEASUREMENT_ANGLE
    assert mapping.unit == DEGREE


def test_every_mapping_uses_a_unit_its_state_class_accepts() -> None:
    # Home Assistant raises on every state write when the unit does not match a state
    # class that restricts units, so a mismatch here would break the sensor outright.
    for path, mapping in _EXACT_MAPPING.items():
        allowed = STATE_CLASS_UNITS.get(mapping.state_class)
        if allowed is not None:
            assert mapping.unit in allowed, path


def test_every_converted_angle_reports_plain_degrees() -> None:
    for path, mapping in _EXACT_MAPPING.items():
        if mapping.conversion == Conversion.RAD_TO_DEG:
            assert mapping.unit == DEGREE, path


def test_unmapped_bearing_reports_plain_degrees_without_state_class() -> None:
    # A bearing the mapping does not know about: Signal K uses rad for wrapping and
    # non-wrapping angles alike, so it gets no state class rather than a guess.
    data = {
        "navigation": {
            "course": {"calcValues": {"bearingTrue": {"value": 1.0, "meta": {"units": "rad"}}}},
            "headingCompass": {"value": 1.0, "meta": {"units": "rad"}},
        }
    }

    result = discover_entities(data, scopes=("navigation",))
    specs = {spec.path: spec for spec in result.entities}

    for path in ("navigation.course.calcValues.bearingTrue", "navigation.headingCompass"):
        assert specs[path].unit == DEGREE
        assert specs[path].state_class is None


def _make_entry() -> MockConfigEntry:
    return MockConfigEntry(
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


async def test_circular_sensor_state_passes_home_assistant_validation(hass) -> None:
    # Port tack close-hauled: Signal K reports apparent wind angle as a negative radian.
    entry = _make_entry()
    entry.add_to_hass(hass)
    data = {"environment": {"wind": {"angleApparent": {"value": -0.61, "meta": {"units": "rad"}}}}}
    spec = discover_entities(data, scopes=("environment",)).entities[0]
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {spec.path: -0.61}
    coordinator._last_update_by_path[spec.path] = dt_util.utcnow()
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    sensor.hass = hass
    sensor.entity_id = "sensor.awa"

    assert sensor.state_class == SensorStateClass.MEASUREMENT_ANGLE
    assert sensor.state == pytest.approx(-34.95, abs=0.01)


def _register(hass, entry: MockConfigEntry, path: str, object_id: str) -> str:
    registry = er.async_get(hass)
    return registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"signalk:{entry.entry_id}:{path}",
        suggested_object_id=object_id,
        config_entry=entry,
    ).entity_id


def _import(hass, entity_id: str, mean_type: StatisticMeanType, unit: str) -> None:
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
    async_import_statistics(
        hass,
        {
            "mean_type": mean_type,
            "has_sum": False,
            "name": None,
            "source": "recorder",
            "statistic_id": entity_id,
            "unit_class": None,
            "unit_of_measurement": unit,
        },
        [{"start": start, "mean": 180.0, "min": 1.0, "max": 359.0}],
    )


async def _metadata_ids(hass, entity_ids: set[str]) -> set[str]:
    from homeassistant.components.recorder import get_instance

    metadata = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids=entity_ids)
    )
    return set(metadata)


async def test_migration_clears_only_arithmetic_statistics_of_circular_sensors(
    recorder_mock, hass
) -> None:
    # An install upgraded from a release that recorded heading with an arithmetic mean
    # under "° T", next to an angle already migrated and a speed that never was circular.
    entry = _make_entry()
    entry.add_to_hass(hass)
    hdt = _register(hass, entry, "navigation.headingTrue", "hdt")
    cog = _register(hass, entry, "navigation.courseOverGroundTrue", "cog")
    sog = _register(hass, entry, "navigation.speedOverGround", "sog")
    _register(hass, entry, "environment.wind.directionTrue", "gwd")
    _import(hass, hdt, StatisticMeanType.ARITHMETIC, "° T")
    _import(hass, cog, StatisticMeanType.CIRCULAR, DEGREE)
    _import(hass, sog, StatisticMeanType.ARITHMETIC, "kn")
    await async_wait_recording_done(hass)

    await async_clear_arithmetic_angle_statistics(hass, entry)
    await async_wait_recording_done(hass)

    assert await _metadata_ids(hass, {hdt, cog, sog}) == {cog, sog}


async def test_migration_is_a_noop_once_statistics_are_circular(recorder_mock, hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)
    cog = _register(hass, entry, "navigation.courseOverGroundTrue", "cog")
    _import(hass, cog, StatisticMeanType.CIRCULAR, DEGREE)
    await async_wait_recording_done(hass)

    await async_clear_arithmetic_angle_statistics(hass, entry)
    await async_wait_recording_done(hass)

    assert await _metadata_ids(hass, {cog}) == {cog}


async def test_migration_skips_entries_without_circular_sensors(recorder_mock, hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)
    sog = _register(hass, entry, "navigation.speedOverGround", "sog")
    _import(hass, sog, StatisticMeanType.ARITHMETIC, "kn")
    await async_wait_recording_done(hass)

    await async_clear_arithmetic_angle_statistics(hass, entry)
    await async_wait_recording_done(hass)

    assert await _metadata_ids(hass, {sog}) == {sog}


async def test_migration_needs_no_recorder(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)
    _register(hass, entry, "navigation.headingTrue", "hdt")

    await async_clear_arithmetic_angle_statistics(hass, entry)


def test_circular_entity_ids_ignore_other_domains_and_foreign_unique_ids(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    hdt = _register(hass, entry, "navigation.headingTrue", "hdt")
    registry.async_get_or_create(
        "event",
        DOMAIN,
        f"signalk:{entry.entry_id}:navigation.headingMagnetic",
        config_entry=entry,
    )
    registry.async_get_or_create("sensor", DOMAIN, "health:connection", config_entry=entry)

    assert circular_entity_ids(hass, entry) == {hdt}


async def test_migration_failure_does_not_block_setup(recorder_mock, hass) -> None:
    # A locked or still-migrating database must not cost the entry its sensors.
    entry = _make_entry()
    entry.add_to_hass(hass)
    _register(hass, entry, "navigation.headingTrue", "hdt")

    with patch(
        "custom_components.signalk_ha.statistics_migration.get_metadata",
        side_effect=OperationalError("SELECT", {}, Exception("database is locked")),
    ):
        await async_clear_arithmetic_angle_statistics(hass, entry)


@pytest.mark.parametrize(
    ("path", "registry_unit"),
    [
        # Schema-described compass heading restored before the first discovery.
        ("navigation.headingCompass", "° C"),
        # Path the schema does not know: "° C" must not be read as Celsius.
        ("propulsion.port.compassHeading", "° C"),
        ("navigation.course.calcValues.bearingTrue", "° T"),
    ],
)
async def test_restore_drops_old_angle_suffix(hass, path: str, registry_unit: str) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"signalk:{entry.entry_id}:{path}",
        config_entry=entry,
        unit_of_measurement=registry_unit,
    )

    spec = _registry_sensor_specs(hass, entry)[0]

    assert spec.conversion == Conversion.RAD_TO_DEG
    assert spec.unit == DEGREE
    assert spec.state_class is None
