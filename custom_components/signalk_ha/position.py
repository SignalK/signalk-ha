"""Shared discovery, availability and update policy for vessel position."""

from __future__ import annotations

import math

from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_MIN_UPDATE_SECONDS,
    DEFAULT_PERIOD_MS,
    DEFAULT_POSITION_TOLERANCE_M,
    DEFAULT_STALE_SECONDS,
    SK_PATH_POSITION,
)
from .coordinator import SignalKCoordinator, SignalKDiscoveryCoordinator
from .discovery import DiscoveredEntity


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
