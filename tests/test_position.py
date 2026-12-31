"""Which positions the vessel tracker follows, by source timestamp."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.signalk_ha.position import OLDER_SOURCE_DELAY, PositionFixTracker

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
DELAY = int(OLDER_SOURCE_DELAY.total_seconds())


def _at(seconds: float) -> datetime:
    return NOW + timedelta(seconds=seconds)


def _position(latitude: float) -> dict[str, float]:
    return {"latitude": latitude, "longitude": 2.0}


@pytest.fixture
def tracker() -> PositionFixTracker:
    tracker = PositionFixTracker()
    tracker.update(_position(1.0), NOW, NOW)
    return tracker


@pytest.mark.parametrize(
    "lag",
    [timedelta(seconds=40), timedelta(minutes=50), timedelta(weeks=1024)],
    ids=["other-receiver", "clock-corrected", "gps-week-rollover"],
)
def test_follows_an_older_source_after_the_delay(tracker, lag) -> None:
    for second in range(1, DELAY + 1):
        tracker.update(_position(10.0 + second), _at(second) - lag, _at(second))
        assert tracker.fix.latitude == 1.0

    for second in range(DELAY + 1, DELAY + 4):
        tracker.update(_position(10.0 + second), _at(second) - lag, _at(second))
        assert tracker.fix.latitude == 10.0 + second
        assert tracker.fix.fix_at == _at(second) - lag


def test_two_older_sources_do_not_block_each_other(tracker) -> None:
    for second in range(1, DELAY + 2):
        for lag in (100, 200):
            position = _position(float(lag) / 10)
            tracker.update(position, _at(second - lag), _at(second), f"gps.{lag}")
    assert tracker.fix.latitude == 10.0


def test_never_follows_a_repeated_older_position(tracker) -> None:
    for second in range(1, DELAY * 3):
        tracker.update(_position(5.0), _at(-3600), _at(second))
    assert tracker.fix.latitude == 1.0


def test_never_follows_cached_positions_of_several_sources(tracker) -> None:
    # Every reconnect resends the last position of each source, in a fixed order.
    for second in range(60, 600, 60):
        for source, age in (("gps.a", 3600), ("gps.b", 3000)):
            tracker.update(_position(5.0), _at(-age), _at(second), source)
    assert tracker.fix.latitude == 1.0


def test_follows_an_older_source_after_home_assistant_clock_is_set_back(tracker) -> None:
    tracker.update(_position(5.0), _at(-7200), _at(3600))
    for second in range(1, DELAY + 2):
        tracker.update(_position(5.0), _at(second - 7200), _at(second))
    assert tracker.fix.latitude == 5.0


def test_does_not_follow_an_older_source_while_newer_fixes_arrive(tracker) -> None:
    for second in range(1, DELAY * 3):
        tracker.update(_position(5.0), _at(second - 3600), _at(second))
        if second % 10 == 0:
            tracker.update(_position(1.0), _at(second), _at(second))
        assert tracker.fix.latitude == 1.0


def test_resending_the_current_fix_does_not_delay_recovery(tracker) -> None:
    for second in range(1, DELAY + 1):
        tracker.update(_position(5.0), _at(second - 3600), _at(second))
        tracker.update(_position(1.0), NOW, _at(second))
        assert tracker.fix.latitude == 1.0
    tracker.update(_position(5.0), _at(DELAY + 1 - 3600), _at(DELAY + 1))
    assert tracker.fix.latitude == 5.0


def test_older_empty_position_does_not_clear_a_newer_fix(tracker) -> None:
    tracker.update(None, _at(-1), _at(1))
    assert tracker.fix.latitude == 1.0


@pytest.mark.parametrize("fix_at", [None, NOW, _at(1)])
def test_current_empty_position_clears_the_fix(tracker, fix_at) -> None:
    tracker.update(None, fix_at, _at(1))
    assert tracker.fix is None


def test_lost_fix_from_an_older_source_clears_the_fix_after_the_delay(tracker) -> None:
    for second in range(1, DELAY + 1):
        tracker.update(None, _at(second - 3600), _at(second))
        assert tracker.fix is not None
    tracker.update(None, _at(DELAY + 1 - 3600), _at(DELAY + 1))
    assert tracker.fix is None

    tracker.update(_position(5.0), _at(DELAY + 2 - 3600), _at(DELAY + 2))
    assert tracker.fix.latitude == 5.0


def test_older_source_is_followed_while_the_newer_one_has_no_position(tracker) -> None:
    for second in range(1, DELAY + 2):
        tracker.update(None, _at(second), _at(second))
        tracker.update(_position(5.0), _at(second - 3600), _at(second))
    assert tracker.fix.latitude == 5.0
