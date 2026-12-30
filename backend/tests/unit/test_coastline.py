"""Unit tests for global coastline snapping, corridor generation, and dynamic AOI."""

from unittest.mock import MagicMock

import pytest
from shapely.geometry import Polygon

from app.config import MAX_VIEWPORT_SCAN_KM, settings
from app.core.coastline import (
    CoastlineCorridorBuilder,
    CoastlineDistanceError,
    InvalidSegmentLengthError,
)
from app.core.coastline_provider import NaturalEarthCoastlineProvider
from app.core.geo import haversine_distance_m


@pytest.fixture
def builder() -> CoastlineCorridorBuilder:
    return CoastlineCorridorBuilder(coastline_path=settings.coastline_geojson_path)


def test_snap_points_to_coastline_valid(builder: CoastlineCorridorBuilder) -> None:
    corridor = builder.build_corridor(
        point_a=(18.468, -68.395),
        point_b=(18.504, -68.375),
        forecast_hours=72,
    )
    assert isinstance(corridor.corridor_wgs84, Polygon)
    assert corridor.corridor_wgs84.is_valid
    assert corridor.corridor_utm.area > 0
    assert corridor.utm_epsg == "EPSG:32619"
    assert 3.0 <= corridor.segment_length_km <= 8.0
    assert corridor.segment_wgs84.length > 0
    assert len(builder.coast_wgs84.coords) > 1000


def test_reject_points_too_far_from_coast(builder: CoastlineCorridorBuilder) -> None:
    with pytest.raises(CoastlineDistanceError):
        builder.build_corridor(
            point_a=(18.500, -68.200),
            point_b=(18.504, -68.375),
            forecast_hours=72,
        )


def test_reject_segment_too_short_or_too_long(builder: CoastlineCorridorBuilder) -> None:
    # Too short (~100 m)
    with pytest.raises(InvalidSegmentLengthError):
        builder.build_corridor(
            point_a=(18.4680, -68.3950),
            point_b=(18.4688, -68.3945),
            forecast_hours=72,
        )

    # Too long (Miches -> Bayahibe > 60 km along shoreline)
    with pytest.raises(InvalidSegmentLengthError):
        builder.build_corridor(
            point_a=(18.9850, -69.0460),
            point_b=(18.3720, -68.8420),
            forecast_hours=72,
        )


def test_dynamic_aoi_scales_with_forecast_hours(builder: CoastlineCorridorBuilder) -> None:
    short = builder.build_corridor((18.468, -68.395), (18.504, -68.375), forecast_hours=24)
    long = builder.build_corridor((18.468, -68.395), (18.504, -68.375), forecast_hours=120)

    def bbox_area(bbox: tuple[float, float, float, float]) -> float:
        min_lon, min_lat, max_lon, max_lat = bbox
        return (max_lon - min_lon) * (max_lat - min_lat)

    assert long.scan_distance_km > short.scan_distance_km
    assert bbox_area(long.aoi_bbox_wgs84) > bbox_area(short.aoi_bbox_wgs84)


def test_reversed_point_order_produces_same_corridor(builder: CoastlineCorridorBuilder) -> None:
    ab = builder.build_corridor((18.468, -68.395), (18.504, -68.375), forecast_hours=72)
    ba = builder.build_corridor((18.504, -68.375), (18.468, -68.395), forecast_hours=72)

    assert ab.segment_length_km == pytest.approx(ba.segment_length_km, abs=1e-6)
    assert ab.corridor_utm.area == pytest.approx(ba.corridor_utm.area, rel=1e-6)
    assert ab.aoi_bbox_wgs84 == pytest.approx(ba.aoi_bbox_wgs84, abs=1e-6)


def test_coastline_geojson_includes_all_islands(builder: CoastlineCorridorBuilder) -> None:
    fc = builder.get_geojson()
    coast_feat = [f for f in fc["features"] if f["properties"]["role"] == "coastline"][0]
    assert coast_feat["geometry"]["type"] == "MultiLineString"
    assert len(coast_feat["geometry"]["coordinates"]) == 10


def test_snap_points_on_isla_saona_and_catalina_valid(builder: CoastlineCorridorBuilder) -> None:
    saona = builder.build_corridor((18.1152, -68.6919), (18.1425, -68.7542), forecast_hours=48)
    assert isinstance(saona.corridor_wgs84, Polygon)
    assert saona.corridor_wgs84.is_valid
    assert saona.corridor_utm.area > 0
    assert 5.0 <= saona.segment_length_km <= 20.0

    catalina = builder.build_corridor((18.3566, -69.0244), (18.3783, -69.0128), forecast_hours=48)
    assert isinstance(catalina.corridor_wgs84, Polygon)
    assert catalina.corridor_wgs84.is_valid
    assert catalina.corridor_utm.area > 0
    assert 1.5 <= catalina.segment_length_km <= 8.0

    saona_rev = builder.build_corridor((18.1425, -68.7542), (18.1152, -68.6919), forecast_hours=48)
    assert saona.segment_length_km == pytest.approx(saona_rev.segment_length_km, abs=1e-6)


def test_reject_points_on_different_islands_or_mainland(builder: CoastlineCorridorBuilder) -> None:
    with pytest.raises(InvalidSegmentLengthError, match="same coastline or island"):
        builder.build_corridor((18.468, -68.395), (18.1425, -68.7542), forecast_hours=48)


def test_resolve_scan_aoi_clamps_relative_to_corridor_globally() -> None:
    ne_builder = CoastlineCorridorBuilder(
        provider=NaturalEarthCoastlineProvider(settings.natural_earth_land_path)
    )
    corridor = ne_builder.build_corridor((36.71, -4.41), (36.72, -4.35), forecast_hours=120)
    assert corridor.utm_epsg == "EPSG:32630"

    # Huge continental viewport must be clamped to ±MAX_VIEWPORT_SCAN_KM around corridor
    clamped = ne_builder.resolve_scan_aoi(corridor, (-20.0, 20.0, 20.0, 55.0))
    c_lon, c_lat = corridor.corridor_wgs84.centroid.x, corridor.corridor_wgs84.centroid.y
    west_dist_km = haversine_distance_m(c_lat, c_lon, c_lat, clamped[0]) / 1000.0
    east_dist_km = haversine_distance_m(c_lat, c_lon, c_lat, clamped[2]) / 1000.0
    north_dist_km = haversine_distance_m(c_lat, c_lon, clamped[3], c_lon) / 1000.0
    south_dist_km = haversine_distance_m(c_lat, c_lon, clamped[1], c_lon) / 1000.0
    assert west_dist_km <= MAX_VIEWPORT_SCAN_KM + 6.0
    assert east_dist_km <= MAX_VIEWPORT_SCAN_KM + 6.0
    assert north_dist_km <= MAX_VIEWPORT_SCAN_KM + 6.0
    assert south_dist_km <= MAX_VIEWPORT_SCAN_KM + 6.0

    # Local viewport preserved
    local = ne_builder.resolve_scan_aoi(corridor, (-4.55, 36.55, -4.20, 36.85))
    assert local[0] <= -4.55
    assert local[2] >= -4.20

    # Omitting viewport falls back to omnidirectional corridor AOI
    assert ne_builder.resolve_scan_aoi(corridor, None) == corridor.aoi_bbox_wgs84


def test_reject_cross_ocean_points_without_calling_provider() -> None:
    mock_provider = MagicMock()
    b = CoastlineCorridorBuilder(provider=mock_provider)
    with pytest.raises(InvalidSegmentLengthError, match="70 km"):
        b.build_corridor((18.468, -68.395), (36.71, -4.41))
    mock_provider.fetch_region.assert_not_called()


@pytest.mark.parametrize(
    ("name", "point_a", "point_b", "expected_epsg"),
    [
        ("Cancun MX", (21.08, -86.77), (21.13, -86.75), "EPSG:32616"),
        ("Malaga ES", (36.71, -4.41), (36.72, -4.35), "EPSG:32630"),
        ("Recife BR", (-8.12, -34.89), (-8.04, -34.87), "EPSG:32725"),
    ],
)
def test_build_corridor_worldwide_with_natural_earth(
    name: str,
    point_a: tuple[float, float],
    point_b: tuple[float, float],
    expected_epsg: str,
) -> None:
    ne_builder = CoastlineCorridorBuilder(
        provider=NaturalEarthCoastlineProvider(settings.natural_earth_land_path)
    )
    corridor = ne_builder.build_corridor(point_a, point_b, forecast_hours=120)
    assert corridor.utm_epsg == expected_epsg, f"Wrong UTM EPSG for {name}"
    assert corridor.corridor_wgs84.is_valid
    assert corridor.segment_length_km >= 0.5
    assert corridor.coastline_source == "natural-earth-10m-fallback"
