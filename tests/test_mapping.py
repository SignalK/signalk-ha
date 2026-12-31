import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.components.sensor.const import DEVICE_CLASS_STATE_CLASSES, DEVICE_CLASS_UNITS
from homeassistant.const import PERCENTAGE, UnitOfLength, UnitOfPressure, UnitOfTemperature

from custom_components.signalk_ha.mapping import (
    _EXACT_MAPPING,
    _PATTERN_MAPPING,
    Conversion,
    apply_conversion,
    expected_units,
    lookup_mapping,
)


def test_apply_conversion_variants() -> None:
    assert apply_conversion(1.0, Conversion.RAD_TO_DEG) == 57.29577951308232
    assert apply_conversion(1.0, Conversion.MS_TO_KNOTS) == 1.9438444924406
    assert apply_conversion(300.0, Conversion.K_TO_C) == 26.850000000000023
    assert apply_conversion(100.0, Conversion.PA_TO_HPA) == 1.0
    assert apply_conversion(0.5, Conversion.RATIO_TO_PERCENT) == 50.0
    assert apply_conversion(1852.0, Conversion.M_TO_NM) == pytest.approx(1.0, rel=1e-4)
    assert apply_conversion(10.0, None) == 10.0


def test_lookup_mapping_expected_units() -> None:
    mapping = lookup_mapping("navigation.speedOverGround")
    assert mapping is not None
    assert "m/s" in expected_units(mapping)

    assert lookup_mapping("navigation.unknown.path") is None


def test_display_names() -> None:
    sog = lookup_mapping("navigation.speedOverGround")
    assert sog is not None
    assert sog.display_name == "SOG"

    gwd = lookup_mapping("environment.wind.directionTrue")
    assert gwd is not None
    assert gwd.display_name == "GWD"


def test_navigation_log_mapping() -> None:
    log = lookup_mapping("navigation.log")
    assert log is not None
    assert log.display_name == "Log"
    assert log.conversion == Conversion.M_TO_NM
    assert log.state_class == SensorStateClass.TOTAL_INCREASING
    assert log.device_class == SensorDeviceClass.DISTANCE
    assert "m" in log.expected_units

    trip = lookup_mapping("navigation.trip.log")
    assert trip is not None
    assert trip.display_name == "Trip Log"
    assert trip.conversion == Conversion.M_TO_NM
    assert trip.state_class == SensorStateClass.TOTAL_INCREASING


_DISTANCE = (UnitOfLength.METERS, SensorDeviceClass.DISTANCE)
_TEMPERATURE = (
    UnitOfTemperature.CELSIUS,
    SensorDeviceClass.TEMPERATURE,
    SensorStateClass.MEASUREMENT,
    Conversion.K_TO_C,
    0.2,
)
_PRESSURE = (
    UnitOfPressure.HPA,
    SensorDeviceClass.ATMOSPHERIC_PRESSURE,
    SensorStateClass.MEASUREMENT,
    Conversion.PA_TO_HPA,
    0.5,
)
_HUMIDITY = (
    PERCENTAGE,
    SensorDeviceClass.HUMIDITY,
    SensorStateClass.MEASUREMENT,
    Conversion.RATIO_TO_PERCENT,
    0.5,
)


@pytest.mark.parametrize(
    ("path", "display_name", "expected"),
    [
        (
            "environment.depth.belowTransducer",
            "DBT",
            (*_DISTANCE, SensorStateClass.MEASUREMENT, None, 0.09),
        ),
        (
            "environment.depth.belowSurface",
            "DBS",
            (*_DISTANCE, SensorStateClass.MEASUREMENT, None, 0.09),
        ),
        (
            "environment.depth.belowKeel",
            "DBK",
            (*_DISTANCE, SensorStateClass.MEASUREMENT, None, 0.09),
        ),
        ("environment.depth.surfaceToTransducer", None, (*_DISTANCE, None, None, None)),
        ("environment.depth.transducerToKeel", None, (*_DISTANCE, None, None, None)),
        ("environment.water.temperature", None, _TEMPERATURE),
        ("environment.outside.temperature", None, _TEMPERATURE),
        ("environment.outside.pressure", None, _PRESSURE),
        ("environment.outside.humidity", None, _HUMIDITY),
        ("environment.outside.relativeHumidity", None, _HUMIDITY),
        ("environment.inside.temperature", None, _TEMPERATURE),
        ("environment.inside.dewPoint", None, _TEMPERATURE),
        ("environment.inside.pressure", None, _PRESSURE),
        ("environment.inside.relativeHumidity", None, _HUMIDITY),
        ("environment.inside.engineRoom.temperature", None, _TEMPERATURE),
        ("environment.inside.engineRoom.dewPointTemperature", None, _TEMPERATURE),
        ("environment.inside.engineRoom.heatIndexTemperature", None, _TEMPERATURE),
        ("environment.inside.engineRoom.pressure", None, _PRESSURE),
        ("environment.inside.engineRoom.relativeHumidity", None, _HUMIDITY),
    ],
)
def test_depth_and_environment_mappings(
    path: str, display_name: str | None, expected: tuple
) -> None:
    mapping = lookup_mapping(path)
    assert mapping is not None
    assert mapping.display_name == display_name
    assert (
        mapping.unit,
        mapping.device_class,
        mapping.state_class,
        mapping.conversion,
        mapping.tolerance,
    ) == expected


def test_mapped_device_classes_accept_their_unit_and_state_class() -> None:
    # Home Assistant only logs a warning for an invalid combination, so catch it here.
    patterns = ((pattern.pattern, mapping) for pattern, mapping in _PATTERN_MAPPING)
    for path, mapping in (*_EXACT_MAPPING.items(), *patterns):
        device_class = mapping.device_class
        if device_class is None:
            continue
        assert mapping.unit in DEVICE_CLASS_UNITS[device_class], path
        if mapping.state_class is not None:
            assert mapping.state_class in DEVICE_CLASS_STATE_CLASSES[device_class], path


@pytest.mark.parametrize(
    "path",
    [
        "environment.inside.fridge.shelf.temperature",
        "environment.inside.airDensity",
        "environment.inside.temperature.warnUpper",
    ],
)
def test_other_inside_paths_are_not_mapped(path: str) -> None:
    assert lookup_mapping(path) is None
