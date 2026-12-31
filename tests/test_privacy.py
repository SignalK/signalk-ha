import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.signalk_ha.const import DOMAIN
from custom_components.signalk_ha.privacy import async_remove_private_entities, is_private_path


@pytest.mark.parametrize(
    ("path", "private"),
    [
        ("communication.phoneNumber", True),
        ("communication.satPhoneNumber", True),
        ("communication.email", True),
        ("communication.emailHf", True),
        ("communication.skipperName", True),
        ("communication.crewNames", True),
        ("communication.phoneNumber.home", True),
        ("communication.emailBackup", False),
        ("communication.callsignVhf", False),
        ("communication", False),
        ("navigation.position", False),
    ],
)
def test_is_private_path(path, private) -> None:
    assert is_private_path(path) is private


async def test_remove_private_entities(hass) -> None:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    other = MockConfigEntry(domain=DOMAIN)
    other.add_to_hass(hass)
    registry = er.async_get(hass)

    def _add(config_entry: MockConfigEntry, suffix: str) -> str:
        return registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"signalk:{config_entry.entry_id}:{suffix}",
            config_entry=config_entry,
        ).entity_id

    phone = _add(entry, "communication.phoneNumber")
    kept = [
        _add(entry, "navigation.depth"),
        _add(entry, "health:connection_state"),
        _add(other, "communication.email"),
    ]

    async_remove_private_entities(hass, entry)

    assert registry.async_get(phone) is None
    assert all(registry.async_get(entity_id) for entity_id in kept)
