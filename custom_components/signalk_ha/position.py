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

_MAX_CLOCK_SKEW = timedelta(seconds=5)


@dataclass(frozen=True)
class PositionFix:
    latitude: float
    longitude: float
    fix_at: datetime | None
    received_at: datetime


def select_tracker_fix(
    previous: PositionFix | None, raw: object, fix_at: datetime | None, received_at: datetime
) -> PositionFix | None:
    """Keep the newest tracker position together with its own source timestamp."""
    if not isinstance(raw, dict):
        return None
    latitude = raw.get("latitude")
    longitude = raw.get("longitude")
    if not _valid_coordinate(latitude, 90) or not _valid_coordinate(longitude, 180):
        return None
    # A bad GPS clock must not suppress valid fixes after the clock is corrected.
    if fix_at is not None and fix_at - received_at > _MAX_CLOCK_SKEW:
        fix_at = None
    if (
        previous is not None
        and previous.fix_at is not None
        and fix_at is not None
        and fix_at <= previous.fix_at
    ):
        return previous
    return PositionFix(float(latitude), float(longitude), fix_at, received_at)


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
    """Return the shared subscription period, minimum write interval and tolerance."""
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
    # Haversine distance on a sphere, using Earth's mean radius in meters.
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
