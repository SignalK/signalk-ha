"""Mappings for battery paths, whose instance id is free text."""

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.signalk_ha.const import DOMAIN
from custom_components.signalk_ha.discovery import convert_value, discover_entities
from custom_components.signalk_ha.mapping import Conversion, lookup_mapping
from custom_components.signalk_ha.sensor import _registry_sensor_specs

LEVELS = (
    ("stateOfCharge", SensorDeviceClass.BATTERY),
    ("stateOfHealth", None),
)


@pytest.mark.parametrize(("leaf", "device_class"), LEVELS)
@pytest.mark.parametrize("battery_id", ["0", "House", "house-bank_2"])
@pytest.mark.parametrize("meta", [{}, {"units": "ratio"}])
@pytest.mark.parametrize("value", [0.57, None])
def test_discovery_reports_percent(leaf, device_class, battery_id, meta, value) -> None:
    data = {"electrical": {"batteries": {battery_id: {"capacity": {leaf: {"value": value}}}}}}
    data["electrical"]["batteries"][battery_id]["capacity"][leaf]["meta"] = meta

    result = discover_entities(data, scopes=("electrical",))

    assert not result.conflicts
    (spec,) = result.entities
    assert spec.unit == "%"
    assert spec.device_class is device_class
    assert spec.state_class is SensorStateClass.MEASUREMENT
    assert spec.suggested_display_precision == 1
    assert spec.tolerance == 0.5
    assert convert_value(0.57, spec.conversion) == pytest.approx(57.0)


@pytest.mark.parametrize(("leaf", "device_class"), LEVELS)
@pytest.mark.parametrize("registry_unit", ["ratio", "%"])
async def test_registry_restore_reports_percent(hass, leaf, device_class, registry_unit) -> None:
    """Entities stored as `ratio` by earlier releases are upgraded before discovery runs."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"signalk:{entry.entry_id}:electrical.batteries.House.capacity.{leaf}",
        config_entry=entry,
        unit_of_measurement=registry_unit,
        original_icon="mdi:battery",
    )

    (spec,) = _registry_sensor_specs(hass, entry)

    assert spec.unit == "%"
    assert spec.device_class is device_class
    assert spec.state_class is SensorStateClass.MEASUREMENT
    assert spec.conversion is Conversion.RATIO_TO_PERCENT
    assert spec.suggested_display_precision == 1
    assert spec.tolerance == 0.5
    # The battery device class brings its own level-dependent icon.
    assert spec.icon == (None if device_class else "mdi:battery")


@pytest.mark.parametrize(
    "path",
    [
        "electrical.batteries.house.capacity.stateOfChargeLimit",
        "electrical.batteries.a.b.capacity.stateOfCharge",
        "electrical.batteries.house.temperature.warnUpper",
        "vendor.electrical.batteries.house.capacity.stateOfCharge",
    ],
)
def test_other_paths_are_not_mapped(path) -> None:
    assert lookup_mapping(path) is None


@pytest.mark.parametrize(
    ("path", "device_class", "state_class", "native_unit", "shown_unit", "conversion"),
    [
        (
            "electrical.batteries.House.temperature",
            SensorDeviceClass.TEMPERATURE,
            SensorStateClass.MEASUREMENT,
            "°C",
            "°F",
            Conversion.K_TO_C,
        ),
        (
            "electrical.batteries.House.capacity.timeRemaining",
            SensorDeviceClass.DURATION,
            None,
            "s",
            "h",
            None,
        ),
    ],
)
async def test_temperature_and_time_remaining_can_be_converted(
    hass, path, device_class, state_class, native_unit, shown_unit, conversion
) -> None:
    """Discovery and restore agree, even if the user switched to another unit."""
    segments = path.split(".")
    data: dict = {"value": 295.6, "meta": {"units": "K" if native_unit == "°C" else "s"}}
    for segment in reversed(segments):
        data = {segment: data}
    result = discover_entities(data, scopes=("electrical",))
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"signalk:{entry.entry_id}:{path}",
        config_entry=entry,
        unit_of_measurement=shown_unit,
    )

    assert not result.conflicts
    for spec in (*result.entities, *_registry_sensor_specs(hass, entry)):
        assert spec.path == path
        assert spec.unit == native_unit
        assert spec.device_class is device_class
        assert spec.state_class is state_class
        assert spec.conversion is conversion


def test_time_remaining_shows_whole_seconds_when_null_at_discovery() -> None:
    data = {"electrical": {"batteries": {"0": {"capacity": {"timeRemaining": {"value": None}}}}}}

    (spec,) = discover_entities(data, scopes=("electrical",)).entities

    assert spec.suggested_display_precision == 0
