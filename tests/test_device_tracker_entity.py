import json
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from homeassistant.const import STATE_NOT_HOME, STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.signalk_ha import device_tracker
from custom_components.signalk_ha.const import (
    CONF_ENABLE_NOTIFICATIONS,
    CONF_ENTITY_ID_PREFIX,
    CONF_HOST,
    CONF_PATH_POLICIES,
    CONF_PORT,
    CONF_SSL,
    CONF_VERIFY_SSL,
    CONF_VESSEL_NAME,
    DEFAULT_PERIOD_MS,
    DEFAULT_STALE_SECONDS,
    DOMAIN,
    SK_PATH_POSITION,
)
from custom_components.signalk_ha.coordinator import ConnectionState, SignalKDiscoveryCoordinator
from custom_components.signalk_ha.discovery import apply_entry_policies, discover_entities

FIX_AT = datetime(2026, 1, 1, tzinfo=UTC)
POSITION = {"latitude": 1.0, "longitude": 2.0}
TRACKER_ID = "device_tracker.example_vessel_position"


def _discovery(entry, has_position=True):
    vessel = {"navigation": {"position": {"value": POSITION}}} if has_position else {}
    return apply_entry_policies(discover_entities(vessel, scopes=["navigation"]), entry)


@pytest.fixture
def tracker_clock(monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(device_tracker, "monotonic", clock)
    return clock


@pytest.fixture
def pending_write(monkeypatch):
    cancellations = []

    def _schedule(*_):
        cancel = Mock()
        cancellations.append(cancel)
        return cancel

    timer = Mock(side_effect=_schedule)
    monkeypatch.setattr(device_tracker, "async_call_later", timer)
    return timer, cancellations


@pytest.fixture
def setup_tracker(hass, enable_custom_integrations, monkeypatch):
    async def _setup(*, has_position=True, retained=False, prefix="", interval=None):
        options = {CONF_ENABLE_NOTIFICATIONS: False}
        if interval is not None:
            options[CONF_PATH_POLICIES] = {
                SK_PATH_POSITION: {"min_update_seconds": interval, "period_ms": 1000}
            }
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                CONF_HOST: "signalk.example",
                CONF_PORT: 3000,
                CONF_SSL: False,
                CONF_VERIFY_SSL: True,
                CONF_VESSEL_NAME: "Example Vessel",
                CONF_ENTITY_ID_PREFIX: prefix,
            },
            options=options,
        )
        entry.add_to_hass(hass)
        if retained:
            er.async_get(hass).async_get_or_create(
                "device_tracker",
                DOMAIN,
                f"signalk:{entry.entry_id}:{SK_PATH_POSITION}",
                suggested_object_id="retained_position",
                config_entry=entry,
            )

        async def _async_discover(_self):
            return _discovery(entry, has_position)

        monkeypatch.setattr(SignalKDiscoveryCoordinator, "_async_update_data", _async_discover)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup


def _send_position(entry, timestamp, position=POSITION, *, source=None, flush=True):
    coordinator = entry.runtime_data.coordinator
    update = {"values": [{"path": SK_PATH_POSITION, "value": position}]}
    if timestamp is not None:
        update["timestamp"] = timestamp.isoformat()
    if source is not None:
        update["$source"] = source
    coordinator._handle_message(
        json.dumps({"context": "vessels.self", "updates": [update]}), coordinator.config
    )
    if flush:
        coordinator._schedule_flush(immediate=True)


@pytest.mark.parametrize(
    ("prefix", "object_id"),
    [("", "example_vessel_position"), ("vessel", "vessel_navigation_position")],
)
async def test_tracker_shares_device_and_subscribes_without_geo_location(
    hass, setup_tracker, prefix, object_id
) -> None:
    entry = await setup_tracker(prefix=prefix)
    registry = er.async_get(hass)
    unique_id = f"signalk:{entry.entry_id}:{SK_PATH_POSITION}"
    tracker_id = registry.async_get_entity_id("device_tracker", DOMAIN, unique_id)
    assert tracker_id == f"device_tracker.{object_id}"
    tracker = registry.async_get(tracker_id)
    geo = registry.async_get(registry.async_get_entity_id("geo_location", DOMAIN, unique_id))
    assert tracker is not None and not tracker.disabled
    assert geo is not None and geo.disabled
    assert tracker.device_id == geo.device_id
    coordinator = entry.runtime_data.coordinator
    assert [path for path in coordinator.subscribed_paths if path.startswith(SK_PATH_POSITION)] == [
        SK_PATH_POSITION
    ]
    assert coordinator._periods[SK_PATH_POSITION] == DEFAULT_PERIOD_MS
    assert hass.states.get(tracker_id).state == STATE_UNAVAILABLE

    coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT, {"latitude": 0, "longitude": 0})
    state = hass.states.get(tracker_id)
    assert state.state == STATE_NOT_HOME
    assert state.attributes["source_type"] == "gps"
    assert state.attributes["latitude"] == state.attributes["longitude"] == 0
    assert state.attributes["gps_accuracy"] == 0
    assert state.attributes["last_fix_at"] == FIX_AT.isoformat()
    assert not {"course", "speed", "heading"}.intersection(state.attributes)


@pytest.mark.parametrize("retained", [False, True])
async def test_tracker_late_discovery_or_registry_retention(hass, setup_tracker, retained) -> None:
    entry = await setup_tracker(has_position=False, retained=retained)
    unique_id = f"signalk:{entry.entry_id}:{SK_PATH_POSITION}"
    registry = er.async_get(hass)
    tracker_id = "device_tracker.retained_position" if retained else TRACKER_ID
    before = registry.async_get_entity_id("device_tracker", DOMAIN, unique_id)
    assert before == (tracker_id if retained else None)
    assert (hass.states.get(tracker_id) is not None) is retained

    for _ in range(2):
        entry.runtime_data.discovery.async_set_updated_data(_discovery(entry))
        await hass.async_block_till_done()

    assert registry.async_get_entity_id("device_tracker", DOMAIN, unique_id) == tracker_id
    assert SK_PATH_POSITION in entry.runtime_data.coordinator.subscribed_paths
    assert len(hass.states.async_entity_ids("device_tracker")) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_tracker_availability_follows_position_and_receipt(hass, setup_tracker) -> None:
    entry = await setup_tracker()
    coordinator = entry.runtime_data.coordinator
    coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT)
    assert hass.states.get(TRACKER_ID).state == STATE_NOT_HOME

    coordinator._last_update_by_path[SK_PATH_POSITION] = dt_util.utcnow() - timedelta(
        seconds=DEFAULT_STALE_SECONDS + 1
    )
    coordinator._schedule_flush(immediate=True)
    assert hass.states.get(TRACKER_ID).state == STATE_UNAVAILABLE

    _send_position(entry, FIX_AT, {"latitude": "invalid", "longitude": 2.0})
    assert hass.states.get(TRACKER_ID).state == STATE_UNAVAILABLE
    _send_position(entry, FIX_AT + timedelta(seconds=1))
    assert hass.states.get(TRACKER_ID).state == STATE_NOT_HOME

    entry.runtime_data.discovery.async_set_updated_data(_discovery(entry, has_position=False))
    coordinator._schedule_flush(immediate=True)
    assert hass.states.get(TRACKER_ID).state == STATE_UNAVAILABLE


@pytest.mark.parametrize("interval", [None, 8])
async def test_tracker_publishes_stationary_and_trailing_fixes(
    hass, setup_tracker, tracker_clock, pending_write, interval
) -> None:
    entry = await setup_tracker(interval=interval)
    timer, cancellations = pending_write
    interval = interval or 5
    coordinator = entry.runtime_data.coordinator
    coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT)
    tracker_clock.return_value += interval
    stationary_fix = FIX_AT + timedelta(seconds=1)
    _send_position(entry, stationary_fix)
    assert hass.states.get(TRACKER_ID).attributes["last_fix_at"] == stationary_fix.isoformat()

    tracker_clock.return_value += 1
    _send_position(entry, stationary_fix + timedelta(seconds=1))
    timer.assert_called_once()
    _, delay, flush = timer.call_args.args
    assert delay == interval - 1
    assert hass.states.get(TRACKER_ID).attributes["last_fix_at"] == stationary_fix.isoformat()

    tracker_clock.return_value += delay
    latest_fix = stationary_fix + timedelta(seconds=2)
    moved_position = {"latitude": 1.00001, "longitude": 2.0}
    _send_position(entry, latest_fix, moved_position, flush=False)
    flush(dt_util.utcnow())
    state = hass.states.get(TRACKER_ID)
    assert state.attributes["last_fix_at"] == latest_fix.isoformat()
    assert state.attributes["latitude"] == moved_position["latitude"]

    tracker_clock.return_value += 1
    _send_position(entry, latest_fix + timedelta(seconds=1))
    assert len(cancellations) == 2
    cancellations[-1].assert_not_called()
    assert await hass.config_entries.async_unload(entry.entry_id)
    cancellations[-1].assert_called_once_with()


@pytest.mark.parametrize("coalesced", [False, True])
async def test_replay_does_not_replace_pending_position(
    hass, setup_tracker, tracker_clock, pending_write, coalesced
) -> None:
    entry = await setup_tracker()
    coordinator = entry.runtime_data.coordinator
    coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT)
    tracker_clock.return_value += 1
    newer = FIX_AT + timedelta(seconds=1)
    moved = {"latitude": 1.001, "longitude": 2.001}
    _send_position(entry, newer, moved, flush=not coalesced)
    _send_position(entry, FIX_AT)

    timer, cancellations = pending_write
    timer.assert_called_once()
    cancellations[0].assert_not_called()
    assert hass.states.get(TRACKER_ID).attributes["latitude"] == POSITION["latitude"]
    # Other platforms still see the last delta, not the tracker's pending fix.
    assert coordinator.data[SK_PATH_POSITION] == POSITION
    tracker_clock.return_value += 4
    timer.call_args.args[2](dt_util.utcnow())
    attributes = hass.states.get(TRACKER_ID).attributes
    assert attributes["last_fix_at"] == newer.isoformat()
    assert attributes["latitude"] == moved["latitude"]
    assert attributes["longitude"] == moved["longitude"]


async def test_replay_does_not_cancel_pending_position_without_timestamp(
    hass, setup_tracker, tracker_clock, pending_write
) -> None:
    entry = await setup_tracker()
    entry.runtime_data.coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT)
    tracker_clock.return_value += 1
    moved = {"latitude": 1.001, "longitude": 2.001}
    _send_position(entry, None, moved)
    _send_position(entry, FIX_AT)

    timer, cancellations = pending_write
    cancellations[0].assert_not_called()
    tracker_clock.return_value += 4
    timer.call_args.args[2](dt_util.utcnow())
    attributes = hass.states.get(TRACKER_ID).attributes
    assert attributes["latitude"] == moved["latitude"]
    assert "last_fix_at" not in attributes


async def test_replay_after_empty_position_stays_unavailable(hass, setup_tracker) -> None:
    entry = await setup_tracker()
    entry.runtime_data.coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT)
    _send_position(entry, FIX_AT + timedelta(seconds=1), None)
    _send_position(entry, FIX_AT - timedelta(hours=1))
    assert hass.states.get(TRACKER_ID).state == STATE_UNAVAILABLE

    newer = FIX_AT + timedelta(seconds=2)
    _send_position(entry, newer)
    assert hass.states.get(TRACKER_ID).attributes["last_fix_at"] == newer.isoformat()


async def test_tracker_tolerates_slow_home_assistant_clock(
    hass, setup_tracker, tracker_clock, monkeypatch
) -> None:
    entry = await setup_tracker()
    entry.runtime_data.coordinator._set_state(ConnectionState.CONNECTED)
    now = dt_util.utcnow()
    monkeypatch.setattr(dt_util, "utcnow", lambda: now)
    ahead = now + timedelta(seconds=45)
    _send_position(entry, ahead)
    published = hass.states.get(TRACKER_ID)
    assert published.attributes["last_fix_at"] == ahead.isoformat()

    tracker_clock.return_value += 5
    _send_position(entry, now - timedelta(hours=1), {"latitude": 1.5, "longitude": 2.5})
    assert hass.states.get(TRACKER_ID) is published


async def test_tracker_recovers_after_clock_is_set_back(
    hass, setup_tracker, tracker_clock, monkeypatch
) -> None:
    entry = await setup_tracker()
    receipt_clock = Mock(return_value=dt_util.utcnow())
    monkeypatch.setattr(dt_util, "utcnow", receipt_clock)
    entry.runtime_data.coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, receipt_clock.return_value)

    receipt_clock.return_value -= timedelta(hours=2)
    tracker_clock.return_value += 5
    corrected = receipt_clock.return_value
    _send_position(entry, corrected, {"latitude": 1.5, "longitude": 2.5})
    attributes = hass.states.get(TRACKER_ID).attributes
    assert attributes["last_fix_at"] == corrected.isoformat()
    assert attributes["latitude"] == 1.5


async def test_tracker_recovers_after_future_dated_fix(
    hass, setup_tracker, tracker_clock, monkeypatch, caplog
) -> None:
    entry = await setup_tracker()
    coordinator = entry.runtime_data.coordinator
    coordinator._set_state(ConnectionState.CONNECTED)
    now = dt_util.utcnow()
    monkeypatch.setattr(dt_util, "utcnow", lambda: now)
    coordinator._log_times["future_position_timestamp"] = time.monotonic() - 100.0
    for _ in range(2):
        _send_position(entry, now + timedelta(days=90))
    assert "last_fix_at" not in hass.states.get(TRACKER_ID).attributes
    assert caplog.text.count("Ignoring the Signal K position timestamp") == 1

    tracker_clock.return_value += 5
    corrected = now + timedelta(seconds=5)
    _send_position(entry, corrected, {"latitude": 1.5, "longitude": 2.5})
    attributes = hass.states.get(TRACKER_ID).attributes
    assert attributes["last_fix_at"] == corrected.isoformat()
    assert attributes["latitude"] == 1.5


async def test_tracker_missing_fix_and_replay_do_not_advance_last_fix(
    hass, setup_tracker, tracker_clock, monkeypatch
) -> None:
    entry = await setup_tracker()
    receipt_clock = Mock(return_value=dt_util.utcnow())
    monkeypatch.setattr(dt_util, "utcnow", receipt_clock)
    coordinator = entry.runtime_data.coordinator
    coordinator._set_state(ConnectionState.CONNECTED)
    _send_position(entry, FIX_AT)
    before_replay = hass.states.get(TRACKER_ID)

    for replay in (FIX_AT, FIX_AT - timedelta(seconds=1)):
        receipt_clock.return_value += timedelta(seconds=6)
        tracker_clock.return_value += 6
        _send_position(entry, replay)
        assert hass.states.get(TRACKER_ID) is before_replay

    receipt_clock.return_value += timedelta(seconds=6)
    tracker_clock.return_value += 6
    _send_position(entry, None)
    unknown = hass.states.get(TRACKER_ID)
    assert "last_fix_at" not in unknown.attributes

    receipt_clock.return_value += timedelta(seconds=6)
    tracker_clock.return_value += 6
    _send_position(entry, FIX_AT)
    assert hass.states.get(TRACKER_ID) is unknown

    coordinator._set_state(ConnectionState.RECONNECTING)
    assert hass.states.get(TRACKER_ID).state == STATE_UNAVAILABLE
    coordinator._set_state(ConnectionState.CONNECTED)
    assert "last_fix_at" not in hass.states.get(TRACKER_ID).attributes


async def test_reconnects_do_not_publish_cached_positions_of_other_sources(
    hass, setup_tracker, tracker_clock, monkeypatch
) -> None:
    entry = await setup_tracker()
    receipt_clock = Mock(return_value=dt_util.utcnow())
    monkeypatch.setattr(dt_util, "utcnow", receipt_clock)
    entry.runtime_data.coordinator._set_state(ConnectionState.CONNECTED)
    newest = receipt_clock.return_value
    _send_position(entry, newest, source="gps.c")
    published = hass.states.get(TRACKER_ID)

    for _ in range(3):
        receipt_clock.return_value += timedelta(seconds=60)
        tracker_clock.return_value += 60
        for source, age in (("gps.a", 60), ("gps.b", 50)):
            cached = {"latitude": 1.5, "longitude": 2.5}
            _send_position(entry, newest - timedelta(minutes=age), cached, source=source)
        assert hass.states.get(TRACKER_ID) is published
