"""GPS device tracker for the Signal K vessel's own position."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from time import monotonic

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SK_PATH_POSITION
from .coordinator import SignalKCoordinator, SignalKDiscoveryCoordinator
from .device_info import build_device_info
from .entity_utils import build_object_id, entity_id_prefix_for_entry
from .policy import default_policy_from_entry, path_policies_from_entry
from .position import position_is_stale, position_path_available, position_policy, position_spec

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime = entry.runtime_data
    if runtime is None:
        return
    discovery = runtime.discovery
    unique_id = f"signalk:{entry.entry_id}:{SK_PATH_POSITION}"
    registry = er.async_get(hass)
    if position_spec(discovery) is not None or registry.async_get_entity_id(
        "device_tracker", DOMAIN, unique_id
    ):
        async_add_entities([SignalKPositionTracker(runtime.coordinator, discovery, entry)])
        return

    @callback
    def _async_discover_position() -> None:
        if position_spec(discovery) is not None:
            unsubscribe()
            async_add_entities([SignalKPositionTracker(runtime.coordinator, discovery, entry)])

    unsubscribe = discovery.async_add_listener(_async_discover_position)
    entry.async_on_unload(unsubscribe)


class SignalKPositionTracker(CoordinatorEntity[SignalKCoordinator], TrackerEntity):
    _attr_has_entity_name = True
    _attr_name = "Position"
    _attr_entity_category = None
    _attr_source_type = SourceType.GPS

    def __init__(
        self,
        coordinator: SignalKCoordinator,
        discovery: SignalKDiscoveryCoordinator,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._discovery = discovery
        self._attr_device_info = build_device_info(entry)
        self._attr_unique_id = f"signalk:{entry.entry_id}:{SK_PATH_POSITION}"
        # Keep the vessel's display name out of the generated entity ID.
        object_id = build_object_id(SK_PATH_POSITION, prefix=entity_id_prefix_for_entry(entry))
        self.entity_id = f"device_tracker.{object_id}"

        policy = path_policies_from_entry(entry).get(SK_PATH_POSITION)
        self._default_min_update_seconds = (
            policy.min_update_seconds if policy else default_policy_from_entry(entry)[1]
        )
        self._last_write: float | None = None
        self._last_available: bool | None = None
        self._last_received_at: datetime | None = None
        self._newest_fix_at: datetime | None = None
        self._cancel_pending_write: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._async_cancel_pending_write)
        # Home Assistant publishes the initial state after this hook returns.
        self._record_write(
            monotonic(),
            self.available,
            self.coordinator.last_update_by_path.get(SK_PATH_POSITION),
            self.coordinator.last_fix_by_path.get(SK_PATH_POSITION),
        )

    @property
    def available(self) -> bool:
        return (
            self.coordinator.is_connected
            and position_path_available(self._discovery)
            and self.latitude is not None
            and self.longitude is not None
            and not position_is_stale(self.coordinator)
        )

    @property
    def latitude(self) -> float | None:
        return self._coordinate("latitude", 90)

    @property
    def longitude(self) -> float | None:
        return self._coordinate("longitude", 180)

    def _coordinate(self, key: str, limit: int) -> float | None:
        raw = self.coordinator.latest_value(SK_PATH_POSITION)
        if not isinstance(raw, dict):
            return None
        value = raw.get(key)
        if not isinstance(value, (float, int)) or isinstance(value, bool):
            return None
        return float(value) if -limit <= value <= limit else None

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        fix_at = self.coordinator.last_fix_by_path.get(SK_PATH_POSITION)
        return {"last_fix_at": fix_at.isoformat()} if fix_at is not None else {}

    @callback
    def _handle_coordinator_update(self) -> None:
        available = self.available
        received_at = self.coordinator.last_update_by_path.get(SK_PATH_POSITION)
        fix_at = self.coordinator.last_fix_by_path.get(SK_PATH_POSITION)
        now = monotonic()

        if self._last_write is not None and available == self._last_available:
            if fix_at is None:
                # Receipt time can schedule a write but cannot establish GPS freshness.
                is_new = received_at is not None and received_at != self._last_received_at
            else:
                is_new = self._newest_fix_at is None or fix_at > self._newest_fix_at
            if not available or not is_new:
                self._async_cancel_pending_write()
                return

            _, interval, _ = position_policy(
                self._discovery, default_min_update_seconds=self._default_min_update_seconds
            )
            remaining = self._last_write + interval - now
            if remaining > 0:
                if self._cancel_pending_write is None:
                    self._cancel_pending_write = async_call_later(
                        self.hass, remaining, self._async_flush_pending_write
                    )
                return

        self._async_cancel_pending_write()
        self._record_write(now, available, received_at, fix_at)
        self.async_write_ha_state()

    def _record_write(
        self, now: float, available: bool, received_at: datetime | None, fix_at: datetime | None
    ) -> None:
        self._last_write = now
        self._last_available = available
        self._last_received_at = received_at
        if (
            available
            and fix_at is not None
            and (self._newest_fix_at is None or fix_at > self._newest_fix_at)
        ):
            self._newest_fix_at = fix_at

    @callback
    def _async_flush_pending_write(self, _now: datetime) -> None:
        self._cancel_pending_write = None
        self._handle_coordinator_update()

    @callback
    def _async_cancel_pending_write(self) -> None:
        if self._cancel_pending_write is not None:
            self._cancel_pending_write()
            self._cancel_pending_write = None
