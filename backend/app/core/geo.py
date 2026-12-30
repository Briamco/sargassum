"""Dynamic UTM projection and geodesic distance helpers for global coastline support."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import numpy as np
import shapely
from pyproj import Transformer

from app.config import CRS_WGS84

_EARTH_RADIUS_M = 6_371_008.8


def utm_epsg_for_lon_lat(lon: float, lat: float) -> str:
    """Return the local projected EPSG code for any WGS84 coordinate on Earth."""
    lon_wrapped = ((float(lon) + 180.0) % 360.0) - 180.0
    lat_f = float(lat)

    if lat_f > 80.0:
        return "EPSG:3413"
    if lat_f < -80.0:
        return "EPSG:3031"

    zone = int(math.floor((lon_wrapped + 180.0) / 6.0)) % 60 + 1
    return f"EPSG:{32600 + zone}" if lat_f >= 0.0 else f"EPSG:{32700 + zone}"


@lru_cache(maxsize=128)
def get_wgs84_to_utm(epsg: str) -> Transformer:
    """Return cached WGS84 -> projected CRS Transformer (always_xy=True)."""
    return Transformer.from_crs(CRS_WGS84, epsg, always_xy=True)


@lru_cache(maxsize=128)
def get_utm_to_wgs84(epsg: str) -> Transformer:
    """Return cached projected CRS -> WGS84 Transformer (always_xy=True)."""
    return Transformer.from_crs(epsg, CRS_WGS84, always_xy=True)


def transform_geom(geom: Any, transformer: Transformer) -> Any:
    """Transform a Shapely geometry safely, preserving empty geometries."""
    if geom is None or geom.is_empty:
        return geom

    def _fn(coords: np.ndarray) -> np.ndarray:
        if len(coords) == 0:
            return coords
        x, y = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geom, _fn)


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 (lat, lon) points."""
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlam = math.radians(float(lon2) - float(lon1))

    sin_dphi = math.sin(dphi * 0.5)
    sin_dlam = math.sin(dlam * 0.5)
    a = sin_dphi * sin_dphi + math.cos(phi1) * math.cos(phi2) * sin_dlam * sin_dlam
    c = 2.0 * math.atan2(math.sqrt(min(1.0, a)), math.sqrt(max(0.0, 1.0 - a)))
    return float(_EARTH_RADIUS_M * c)
