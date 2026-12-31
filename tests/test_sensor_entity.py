from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockEntityPlatform

from custom_components.signalk_ha.auth import SignalKAuthManager
from custom_components.signalk_ha.const import (
    CONF_BASE_URL,
    CONF_ENTITY_ID_PREFIX,
    CONF_HOST,
    CONF_PORT,
    CONF_SSL,
    CONF_VERIFY_SSL,
    CONF_VESSEL_ID,
    CONF_VESSEL_NAME,
    CONF_WS_URL,
    DOMAIN,
)
from custom_components.signalk_ha.coordinator import ConnectionState, SignalKCoordinator
from custom_components.signalk_ha.discovery import (
    DiscoveredEntity,
    DiscoveryResult,
    discover_entities,
)
from custom_components.signalk_ha.runtime import SignalKRuntimeData
from custom_components.signalk_ha.sensor import (
    SignalKHealthSensor,
    SignalKSensor,
    _registry_sensor_specs,
    async_setup_entry,
)


def _find_health(entities: list[SignalKSensor | SignalKHealthSensor], name: str):
    for entity in entities:
        if isinstance(entity, SignalKHealthSensor) and entity.name == name:
            return entity
    return None


def _make_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOST: "sk.local",
            CONF_PORT: 3000,
            CONF_SSL: False,
            CONF_VERIFY_SSL: True,
            CONF_BASE_URL: "http://sk.local:3000/signalk/v1/api/",
            CONF_WS_URL: "ws://sk.local:3000/signalk/v1/stream?subscribe=none",
            CONF_VESSEL_ID: "mmsi:261006533",
            CONF_VESSEL_NAME: "ONA",
        },
    )


async def test_coordinator_updates_sensor_state(hass, enable_custom_integrations) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit="kn",
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
        description="Speed over ground",
        spec_known=True,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {"navigation.speedOverGround": 5.5}
    coordinator._last_update_by_path["navigation.speedOverGround"] = dt_util.utcnow()
    coordinator._last_source_by_path["navigation.speedOverGround"] = "src1"

    sensor = SignalKSensor(coordinator, discovery, entry, spec)

    assert sensor.native_value == 5.5
    assert sensor.available is True
    attrs = sensor.extra_state_attributes
    assert attrs["description"] == "Speed over ground"
    assert attrs["source"] == "src1"
    assert attrs["spec_known"] is True


def test_sensor_uses_spec_icon() -> None:
    entry = _make_entry()
    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit="kn",
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
        icon="mdi:speedometer",
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(Mock(), entry, Mock(), Mock(), SignalKAuthManager(None))

    sensor = SignalKSensor(coordinator, discovery, entry, spec)

    assert sensor.icon == "mdi:speedometer"


def test_sensor_uses_suggested_display_precision_from_spec() -> None:
    entry = _make_entry()
    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit="kn",
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
        suggested_display_precision=1,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(Mock(), entry, Mock(), Mock(), SignalKAuthManager(None))

    sensor = SignalKSensor(coordinator, discovery, entry, spec)

    assert sensor.suggested_display_precision == 1


def test_sensor_suggested_object_id_uses_configured_prefix() -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOST: "sk.local",
            CONF_PORT: 3000,
            CONF_SSL: False,
            CONF_VERIFY_SSL: True,
            CONF_BASE_URL: "http://sk.local:3000/signalk/v1/api/",
            CONF_WS_URL: "ws://sk.local:3000/signalk/v1/stream?subscribe=none",
            CONF_VESSEL_ID: "mmsi:261006533",
            CONF_VESSEL_NAME: "ONA",
            CONF_ENTITY_ID_PREFIX: "signalk_",
        },
    )
    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit="kn",
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(Mock(), entry, Mock(), Mock(), SignalKAuthManager(None))

    sensor = SignalKSensor(coordinator, discovery, entry, spec)

    assert sensor.suggested_object_id == "signalk_navigation_speedoverground"


def test_sensor_suggested_object_id_uses_default_when_prefix_empty() -> None:
    entry = _make_entry()
    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit="kn",
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(Mock(), entry, Mock(), Mock(), SignalKAuthManager(None))

    sensor = SignalKSensor(coordinator, discovery, entry, spec)

    assert sensor.suggested_object_id == "Speed Over Ground"


async def test_sensor_unavailable_when_disconnected(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.DISCONNECTED
    coordinator.data = {"navigation.speedOverGround": 5.5}

    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    assert sensor.available is False


async def test_sensor_unavailable_when_path_missing(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[], conflicts=[]))
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {"navigation.speedOverGround": 5.5}

    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    assert sensor.available is False


async def test_sensor_unavailable_when_raw_none(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {"navigation.speedOverGround": None}

    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    assert sensor.available is False


async def test_sensor_extra_attributes_minimal(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=0.1,
        min_update_seconds=None,
        description=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {"navigation.speedOverGround": 5.5}
    coordinator._last_update_by_path["navigation.speedOverGround"] = dt_util.utcnow()

    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    attrs = sensor.extra_state_attributes
    assert attrs["path"] == "navigation.speedOverGround"
    assert "description" not in attrs
    assert attrs["spec_known"] is False


async def test_sensor_handle_update_writes_state(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {"navigation.speedOverGround": 5.5}
    coordinator._last_update_by_path["navigation.speedOverGround"] = dt_util.utcnow()

    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    sensor.async_write_ha_state = Mock()
    sensor._handle_coordinator_update()

    sensor.async_write_ha_state.assert_called_once()


async def test_sensor_setup_entry_adds_entities(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(
        data=DiscoveryResult(entities=[spec], conflicts=[]),
        async_add_listener=Mock(return_value=lambda: None),
    )
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=discovery,
        auth=SignalKAuthManager(None),
    )

    added = []

    await async_setup_entry(hass, entry, added.extend)

    assert any(isinstance(entity, SignalKSensor) for entity in added)
    assert any(isinstance(entity, SignalKHealthSensor) for entity in added)


async def test_health_sensor_defaults_for_diagnostics(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(
        data=DiscoveryResult(entities=[spec], conflicts=[]),
        async_add_listener=Mock(return_value=lambda: None),
    )
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=discovery,
        auth=SignalKAuthManager(None),
    )

    added = []
    await async_setup_entry(hass, entry, added.extend)

    health = [entity for entity in added if isinstance(entity, SignalKHealthSensor)]
    disabled = {entity.name for entity in health if not entity.entity_registry_enabled_default}
    assert "Message Count" in disabled
    assert "Messages per Hour" in disabled
    assert "Notifications per Hour" in disabled


async def test_message_count_updates_with_coordinator(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit=None,
        device_class=None,
        state_class=None,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    discovery = SimpleNamespace(
        data=DiscoveryResult(entities=[spec], conflicts=[]),
        async_add_listener=Mock(return_value=lambda: None),
    )
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=discovery,
        auth=SignalKAuthManager(None),
    )

    added = []
    await async_setup_entry(hass, entry, added.extend)
    message_sensor = _find_health(added, "Message Count")
    assert message_sensor is not None

    coordinator._stats.messages = 5
    assert message_sensor.native_value == 5


async def test_sensor_setup_entry_without_runtime(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)
    entry.runtime_data = None

    added = []

    await async_setup_entry(hass, entry, added.extend)
    assert not added


async def test_sensor_setup_entry_uses_registry_when_no_specs(hass) -> None:
    entry = _make_entry()
    entry.add_to_hass(hass)

    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"signalk:{entry.entry_id}:navigation.depth",
        suggested_object_id="depth",
        config_entry=entry,
    )

    discovery = SimpleNamespace(
        data=DiscoveryResult(entities=[], conflicts=[]),
        async_add_listener=Mock(return_value=lambda: None),
    )
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    entry.runtime_data = SignalKRuntimeData(
        coordinator=coordinator,
        discovery=discovery,
        auth=SignalKAuthManager(None),
    )

    added = []

    await async_setup_entry(hass, entry, added.extend)

    assert any(
        isinstance(entity, SignalKSensor) and entity._spec.path == "navigation.depth"
        for entity in added
    )


def test_sensor_sets_device_class_and_state_class() -> None:
    entry = _make_entry()
    spec = DiscoveredEntity(
        path="navigation.speedOverGround",
        name="Speed Over Ground",
        kind="sensor",
        unit="kn",
        device_class=SensorDeviceClass.SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        conversion=None,
        tolerance=None,
        min_update_seconds=None,
    )
    coordinator = SignalKCoordinator(Mock(), entry, Mock(), Mock(), SignalKAuthManager(None))
    discovery = SimpleNamespace(data=DiscoveryResult(entities=[spec], conflicts=[]))
    sensor = SignalKSensor(coordinator, discovery, entry, spec)
    assert sensor.device_class == SensorDeviceClass.SPEED
    assert sensor.state_class == SensorStateClass.MEASUREMENT


@pytest.mark.parametrize(
    ("registered_units", "expected"),
    [
        pytest.param(
            {},
            {
                "environment.depth.belowKeel": ("ft", 6.365),
                "environment.water.temperature": ("°F", 68.0),
                "environment.outside.pressure": ("inHg", 29.92),
            },
            id="new",
        ),
        # Registered before these paths had a device class: an upgrade must not switch
        # the unit under existing dashboards and automations.
        pytest.param(
            {
                "environment.depth.belowKeel": "m",
                "environment.water.temperature": "°C",
                "environment.outside.pressure": "hPa",
            },
            {
                "environment.depth.belowKeel": ("m", 1.94),
                "environment.water.temperature": ("°C", 20.0),
                "environment.outside.pressure": ("hPa", 1013.25),
            },
            id="existing",
        ),
    ],
)
async def test_us_units_apply_to_new_sensors_only(
    hass, enable_custom_integrations, registered_units, expected
) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = _make_entry()
    entry.add_to_hass(hass)
    for path, unit in registered_units.items():
        er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            f"signalk:{entry.entry_id}:{path}",
            config_entry=entry,
            unit_of_measurement=unit,
        )
    data = {
        "environment": {
            "depth": {"belowKeel": {"value": 1.94, "meta": {"units": "m"}}},
            "water": {"temperature": {"value": 293.15, "meta": {"units": "K"}}},
            "outside": {"pressure": {"value": 101325, "meta": {"units": "Pa"}}},
        }
    }
    result = discover_entities(data, scopes=("environment",))
    discovery = SimpleNamespace(data=result)
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {
        "environment.depth.belowKeel": 1.94,
        "environment.water.temperature": 293.15,
        "environment.outside.pressure": 101325,
    }
    now = dt_util.utcnow()
    coordinator._last_update_by_path.update(dict.fromkeys(coordinator.data, now))
    sensors = {
        spec.path: SignalKSensor(coordinator, discovery, entry, spec) for spec in result.entities
    }

    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry
    with patch.object(SignalKSensor, "_attr_entity_registry_enabled_default", True):
        await platform.async_add_entities(sensors.values())
    await hass.async_block_till_done()

    for path, (unit, value) in expected.items():
        state = hass.states.get(sensors[path].entity_id)
        assert state.attributes["unit_of_measurement"] == unit
        assert float(state.state) == pytest.approx(value, abs=0.01)


async def test_engine_temperature_in_fahrenheit_survives_an_offline_restart(
    hass, enable_custom_integrations
) -> None:
    """The path is not in the schema, so the restore has only the registry to go by."""
    path = "propulsion.port.temperature"
    entry = _make_entry()
    entry.add_to_hass(hass)
    data = {"propulsion": {"port": {"temperature": {"value": 353.15, "meta": {"units": "K"}}}}}
    discovered = discover_entities(data, scopes=("propulsion",)).entities
    coordinator = SignalKCoordinator(hass, entry, Mock(), Mock(), SignalKAuthManager(None))
    coordinator._state = ConnectionState.CONNECTED
    coordinator.data = {path: 353.15}
    coordinator._last_update_by_path[path] = dt_util.utcnow()
    platform = MockEntityPlatform(hass, domain="sensor", platform_name=DOMAIN)
    platform.config_entry = entry

    async def shown_after_start(specs: list[DiscoveredEntity]) -> tuple[float, str]:
        await platform.async_reset()
        (spec,) = specs
        sensor = SignalKSensor(coordinator, SimpleNamespace(data=None), entry, spec)
        with patch.object(SignalKSensor, "_attr_entity_registry_enabled_default", True):
            await platform.async_add_entities([sensor])
        await hass.async_block_till_done()
        state = hass.states.get(sensor.entity_id)
        return round(float(state.state), 1), state.attributes["unit_of_measurement"]

    assert await shown_after_start(discovered) == (80.0, "°C")
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"signalk:{entry.entry_id}:{path}")
    registry.async_update_entity_options(entity_id, "sensor", {"unit_of_measurement": "°F"})

    assert await shown_after_start(discovered) == (176.0, "°F")
    # Twice, because the first offline start also writes back to the registry.
    assert await shown_after_start(_registry_sensor_specs(hass, entry)) == (176.0, "°F")
    assert await shown_after_start(_registry_sensor_specs(hass, entry)) == (176.0, "°F")
    assert await shown_after_start(discovered) == (176.0, "°F")
