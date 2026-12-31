"""Shared discovery, availability and update policy for vessel position."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_MIN_UPDATE_SECONDS,
    DEFAULT_PERIOD_MS,
    DEFAULT_POSITION_TOLERANCE_M,
    DEFAULT_STALE_SECONDS,
    SK_PATH_POSITION,
)

if TYPE_CHECKING:  # pragma: no cover - typing-only imports
    from .coordinator import SignalKCoordinator, SignalKDiscoveryCoordinator
    from .discovery import DiscoveredEntity

# Clocks aboard drift without internet time, so allow a generous difference. A bad
# GPS clock within this limit can hold back later fixes for at most this long.
MAX_CLOCK_SKEW = timedelta(seconds=60)
# How long a source with older timestamps must keep advancing before it is followed.
OLDER_SOURCE_DELAY = timedelta(seconds=30)


@dataclass(frozen=True)
class PositionFix:
    latitude: float
    longitude: float
    fix_at: datetime | None


def is_future_dated(timestamp: datetime, now: datetime) -> bool:
    return timestamp - now > MAX_CLOCK_SKEW


@dataclass
class _OlderSource:
    since: datetime
    last_fix_at: datetime


class PositionFixTracker:
    """Hold the current position and reject replays of older ones.

    The newest source timestamp is kept apart from the current fix, so an empty
    position or one without a timestamp does not disable replay protection.

    Older timestamps are not always replays: the source clock may have been corrected,
    or a receiver with a fast clock may have gone, leaving one with a slower clock. Such
    a source keeps advancing, so it is followed after ``OLDER_SOURCE_DELAY`` without a
    newer fix. Otherwise the tracker would freeze while still being available.

    Sources are judged separately, because the server resends the cached position of
    every source on connect. Together, those could look like one advancing source.
    """

    def __init__(self) -> None:
        self.fix: PositionFix | None = None
        self._newest_fix_at: datetime | None = None
        self._older_sources: dict[str | None, _OlderSource] = {}

    def update(
        self,
        raw: object,
        fix_at: datetime | None,
        received_at: datetime,
        source: str | None = None,
    ) -> None:
        coordinates = _coordinates(raw)
        if self._newest_fix_at is not None and is_future_dated(self._newest_fix_at, received_at):
            # The clock was set back. Waiting for it to catch up would freeze the tracker.
            self._newest_fix_at = None
        if fix_at is not None and self._newest_fix_at is not None:
            if fix_at < self._newest_fix_at:
                if not self._should_follow_older(source, fix_at, received_at):
                    return
                self._newest_fix_at = fix_at
                self._older_sources.clear()
            elif fix_at == self._newest_fix_at and coordinates is not None:
                return
        if coordinates is None:
            self.fix = None
            return
        if fix_at is not None:
            self._newest_fix_at = fix_at
        self._older_sources.clear()
        self.fix = PositionFix(*coordinates, fix_at)

    def _should_follow_older(
        self, source: str | None, fix_at: datetime, received_at: datetime
    ) -> bool:
        older = self._older_sources.get(source)
        # Restart if Home Assistant's clock was set back, or the delay would grow with it.
        if older is None or received_at < older.since:
            self._older_sources[source] = _OlderSource(received_at, fix_at)
            return False
        # A replay repeats its timestamp, a live source advances.
        advancing = fix_at > older.last_fix_at
        older.last_fix_at = fix_at
        return advancing and received_at - older.since >= OLDER_SOURCE_DELAY


def _coordinates(raw: object) -> tuple[float, float] | None:
    if not isinstance(raw, dict):
        return None
    latitude = raw.get("latitude")
    longitude = raw.get("longitude")
    if not _valid_coordinate(latitude, 90) or not _valid_coordinate(longitude, 180):
        return None
    return float(latitude), float(longitude)


def _valid_coordinate(value: object, limit: int) -> bool:
    return (
        isinstance(value, (float, int)) and not isinstance(value, bool) and -limit <= value <= limit
    )


def position_spec(discovery: SignalKDiscoveryCoordinator) -> DiscoveredEntity | None:
    if discovery.data:
        return next(
            (
                spec
                for spec in discovery.data.entities
                if spec.path == SK_PATH_POSITION and spec.kind == "geo_location"
            ),
            None,
        )
    return None


def position_path_available(discovery: SignalKDiscoveryCoordinator) -> bool:
    if not discovery.data:
        return True
    return (SK_PATH_POSITION, "geo_location") in discovery.data.path_kinds


def position_is_stale(coordinator: SignalKCoordinator) -> bool:
    timestamp = coordinator.last_update_by_path.get(SK_PATH_POSITION)
    if not timestamp:
        return True
    age = dt_util.utcnow() - timestamp
    return age.total_seconds() > DEFAULT_STALE_SECONDS


def position_policy(
    discovery: SignalKDiscoveryCoordinator,
    *,
    default_min_update_seconds: float = DEFAULT_MIN_UPDATE_SECONDS,
) -> tuple[int, float, float]:
    """Resolved subscription period, minimum update interval and tolerance.

    Position is created from the discovery spec like a sensor, so a per-path
    policy for navigation.position lands on that spec (see
    ``apply_entry_policies``). Without a spec, the module defaults apply unless
    the caller supplies its own minimum update interval.
    """
    period_ms = DEFAULT_PERIOD_MS
    min_update_seconds = default_min_update_seconds
    tolerance = DEFAULT_POSITION_TOLERANCE_M
    if (spec := position_spec(discovery)) is not None:
        if spec.period_ms:
            period_ms = spec.period_ms
        if spec.min_update_seconds is not None:
            min_update_seconds = spec.min_update_seconds
        if spec.tolerance is not None:
            tolerance = spec.tolerance
    return period_ms, min_update_seconds, tolerance


def coordinate_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    # Haversine distance on a sphere:
    # 1) Convert lat/lon deltas to radians.
    # 2) Compute haversine of the central angle (sin²(Δφ/2) + cosφ1·cosφ2·sin²(Δλ/2)).
    # 3) Convert the central angle back to meters using Earth's mean radius.
    lat1, lon1 = a
    lat2, lon2 = b
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    sin_dlat = math.sin(dlat / 2.0)
    sin_dlon = math.sin(dlon / 2.0)
    hav = (
        sin_dlat * sin_dlat
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * sin_dlon * sin_dlon
    )
    return 2.0 * 6371000.0 * math.asin(math.sqrt(hav))
