"""Unit tests for dynamic UTM helper and global coastline provider."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from shapely.geometry import Point

from app.config import settings
from app.core.coastline_provider import (
    GlobalCoastlineProvider,
    NaturalEarthCoastlineProvider,
    polygonize_osm_ways,
)
from app.core.geo import haversine_distance_m, utm_epsg_for_lon_lat


@pytest.mark.parametrize(
    ("lon", "lat", "expected_epsg"),
    [
        (-68.395, 18.468, "EPSG:32619"),  # Cap Cana, DR
        (-86.80, 21.10, "EPSG:32616"),    # Cancun, Mexico
        (-80.13, 25.79, "EPSG:32617"),    # Miami, USA
        (-4.42, 36.72, "EPSG:32630"),     # Malaga, Spain
        (-34.87, -8.05, "EPSG:32725"),    # Recife, Brazil (Southern Hemisphere)
        (139.77, 35.65, "EPSG:32654"),    # Tokyo, Japan
        (10.0, 84.0, "EPSG:3413"),        # Arctic polar fallback
        (10.0, -84.0, "EPSG:3031"),       # Antarctic polar fallback
    ],
)
def test_utm_epsg_for_lon_lat_global(lon: float, lat: float, expected_epsg: str) -> None:
    assert utm_epsg_for_lon_lat(lon, lat) == expected_epsg


def test_haversine_distance_m_accuracy() -> None:
    # ~1 degree latitude is ~111.195 km
    assert haversine_distance_m(18.0, -68.0, 19.0, -68.0) == pytest.approx(111_195.0, rel=0.005)
    assert haversine_distance_m(18.468, -68.395, 18.468, -68.395) == 0.0


def test_polygonize_east_facing_and_west_facing_mainland() -> None:
    bbox = (-1.0, -1.0, 1.0, 1.0)
    # OSM rule: LAND is to the LEFT of directed way.
    # Going SOUTH->NORTH along x=0 puts WEST (-0.5) on the LEFT (land on west, sea on east).
    east_facing = [{"id": 1, "coords": [[0.0, -1.2], [0.0, 1.2]]}]
    shores_e, land_e = polygonize_osm_ways(bbox, east_facing)
    assert len(shores_e) == 1
    assert land_e is not None
    assert land_e.contains(Point(-0.5, 0.0))
    assert not land_e.contains(Point(0.5, 0.0))

    # Going NORTH->SOUTH along x=0 puts EAST (+0.5) on the LEFT (land on east, sea on west).
    west_facing = [{"id": 2, "coords": [[0.0, 1.2], [0.0, -1.2]]}]
    shores_w, land_w = polygonize_osm_ways(bbox, west_facing)
    assert len(shores_w) == 1
    assert land_w is not None
    assert land_w.contains(Point(0.5, 0.0))
    assert not land_w.contains(Point(-0.5, 0.0))


def test_polygonize_isolated_island_and_nested_lagoon() -> None:
    bbox = (-1.0, -1.0, 1.0, 1.0)
    # CCW outer ring = island (land inside); CW inner ring = lagoon (water inside island!).
    island_ccw = [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5], [-0.5, -0.5]]
    lagoon_cw = [[-0.2, -0.2], [-0.2, 0.2], [0.2, 0.2], [0.2, -0.2], [-0.2, -0.2]]
    shores, land = polygonize_osm_ways(
        bbox,
        [{"id": 10, "coords": island_ccw}, {"id": 11, "coords": lagoon_cw}],
    )
    assert len(shores) == 2
    assert land is not None
    assert land.contains(Point(0.35, 0.0))     # On island ring
    assert not land.contains(Point(0.0, 0.0))  # Inside coastal lagoon (water)
    assert not land.contains(Point(0.8, 0.0))  # Outside in open sea


def test_polygonize_broken_way_falls_back_to_left_buffer() -> None:
    bbox = (-1.0, -1.0, 1.0, 1.0)
    # Open stub that does NOT touch the clip boundary so polygonize produces only 1 outer face.
    stub = [{"id": 99, "coords": [[0.0, -0.2], [0.0, 0.2]]}]
    shores, land = polygonize_osm_ways(bbox, stub, utm_epsg="EPSG:32630")
    assert len(shores) == 1
    assert land is not None and not land.is_empty
    # Left side of northbound stub is negative X (-0.002 deg ~ -220 m).
    assert land.contains(Point(-0.002, 0.0))
    assert not land.contains(Point(0.002, 0.0))


def test_global_provider_caches_in_sqlite_and_fails_over(tmp_path: Path) -> None:
    db_path = tmp_path / "coast_cache.db"
    provider = GlobalCoastlineProvider(
        cache_db_path=db_path,
        natural_earth_path=settings.natural_earth_land_path,
        local_fallback_path=tmp_path / "missing.geojson",
        overpass_urls=["https://mirror1.test/api", "https://mirror2.test/api"],
    )

    resp_429 = MagicMock()
    resp_429.status_code = 429

    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.raise_for_status.return_value = None
    resp_ok.json.return_value = {
        "elements": [
            {
                "type": "way",
                "id": 777,
                "geometry": [
                    {"lon": -86.76, "lat": 20.90},
                    {"lon": -86.76, "lat": 21.30},
                ],
            }
        ]
    }

    with patch("app.core.coastline_provider.httpx.post", side_effect=[resp_429, resp_ok]) as mock_post:
        region1 = provider.fetch_region((-86.90, 21.00, -86.65, 21.20))
        assert region1.source == "osm-overpass-live"
        assert region1.land_wgs84 is not None
        assert region1.land_wgs84.contains(Point(-86.82, 21.10))
        assert not region1.land_wgs84.contains(Point(-86.70, 21.10))
        # mirror1 returned 429, mirror2 succeeded -> exactly 2 calls on first fetch.
        assert mock_post.call_count == 2

        # Second call over same cell must hit SQLite cache with ZERO HTTP calls.
        region2 = provider.fetch_region((-86.88, 21.02, -86.68, 21.18))
        assert region2.source == "osm-overpass-cache"
        assert mock_post.call_count == 2


def test_global_provider_falls_back_to_natural_earth_when_overpass_fails(tmp_path: Path) -> None:
    provider = GlobalCoastlineProvider(
        cache_db_path=tmp_path / "coast_cache.db",
        natural_earth_path=settings.natural_earth_land_path,
        local_fallback_path=tmp_path / "missing.geojson",
        overpass_urls=["https://down.test/api"],
    )

    with patch(
        "app.core.coastline_provider.httpx.post",
        side_effect=httpx.ConnectError("network down"),
    ):
        region = provider.fetch_region((-4.60, 36.55, -4.20, 36.85))  # Malaga, Spain
        assert region.source == "natural-earth-10m-fallback"
        assert len(region.shorelines_wgs84) >= 1
        assert region.land_wgs84 is not None
        assert region.land_wgs84.contains(Point(-4.42, 36.75))
        assert not region.land_wgs84.contains(Point(-4.42, 36.60))


@pytest.mark.parametrize(
    ("name", "bbox", "land_pt", "sea_pt"),
    [
        ("Cancun", (-87.05, 20.90, -86.60, 21.30), (-86.88, 21.12), (-86.65, 21.12)),
        ("Malaga", (-4.60, 36.55, -4.20, 36.85), (-4.42, 36.75), (-4.42, 36.60)),
        ("Recife", (-35.05, -8.25, -34.70, -7.85), (-34.95, -8.05), (-34.75, -8.05)),
    ],
)
def test_natural_earth_provider_worldwide_no_fake_clip_edges(
    name: str,
    bbox: tuple[float, float, float, float],
    land_pt: tuple[float, float],
    sea_pt: tuple[float, float],
) -> None:
    ne = NaturalEarthCoastlineProvider(settings.natural_earth_land_path)
    region = ne.fetch_region(bbox)
    assert region.shorelines_wgs84, f"Expected shorelines for {name}"
    assert region.land_wgs84 is not None
    assert region.land_wgs84.contains(Point(*land_pt)), f"Expected land point inside land for {name}"
    assert not region.land_wgs84.contains(Point(*sea_pt)), f"Expected sea point outside land for {name}"

    min_lon, min_lat, max_lon, max_lat = bbox
    for ls in region.shorelines_wgs84:
        coords = list(ls.coords)
        # No shoreline segment should run along the artificial clip-box border.
        on_border = all(
            abs(x - min_lon) < 1e-6 or abs(x - max_lon) < 1e-6 or abs(y - min_lat) < 1e-6 or abs(y - max_lat) < 1e-6
            for x, y in coords
        )
        assert not on_border, f"Clip-box edge leaked into shoreline for {name}"
