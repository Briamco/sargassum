"""Coastline snapping, target corridor builder, and dynamic oceanic AOI."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, mapping
from shapely.ops import linemerge, substring, unary_union

from app.config import (
    AOI_MAX_SCAN_KM,
    AOI_MAX_SPEED_KMH,
    AOI_MIN_SCAN_KM,
    CORRIDOR_BUFFER_M,
    CRS_UTM19N,
    DEFAULT_GENERAL_FORECAST_HOURS,
    GLOBAL_MAX_LAT,
    GLOBAL_MAX_LON,
    GLOBAL_MIN_LAT,
    GLOBAL_MIN_LON,
    LAND_INWARD_TOLERANCE_M,
    MAX_COAST_DISTANCE_M,
    MAX_POINT_SEPARATION_KM,
    MAX_SEGMENT_LENGTH_M,
    MAX_VIEWPORT_SCAN_KM,
    MIN_SEGMENT_LENGTH_M,
    settings,
)
from app.core.coastline_provider import (
    CoastlineProvider,
    GlobalCoastlineProvider,
    LocalGeoJSONCoastlineProvider,
)
from app.core.geo import (
    get_utm_to_wgs84,
    get_wgs84_to_utm,
    haversine_distance_m,
    transform_geom,
    utm_epsg_for_lon_lat,
)


class CoastlineDistanceError(ValueError):
    """Raised when a user-selected point is farther than MAX_COAST_DISTANCE_M from the shoreline."""


class InvalidSegmentLengthError(ValueError):
    """Raised when the snapped shoreline segment is shorter than 0.5 km or longer than 60 km."""


@dataclass(frozen=True)
class CoastlineCorridor:
    """Computed shoreline segment, target corridor polygon, and dynamic AOI."""

    snapped_a: tuple[float, float]  # (lat, lon)
    snapped_b: tuple[float, float]  # (lat, lon)
    segment_wgs84: LineString
    segment_utm: LineString
    segment_length_km: float
    corridor_wgs84: Polygon
    corridor_utm: Polygon
    land_wgs84: Polygon | MultiPolygon
    land_utm: Polygon | MultiPolygon
    aoi_bbox_wgs84: tuple[float, float, float, float]  # (min_lon, min_lat, max_lon, max_lat)
    scan_distance_km: float
    utm_epsg: str = CRS_UTM19N
    coastline_source: str = "local"


def _extract_primary_polygon(geom: Any) -> Polygon:
    if isinstance(geom, Polygon):
        return geom if geom.is_valid else geom.buffer(0)
    if isinstance(geom, MultiPolygon):
        largest = max(geom.geoms, key=lambda p: p.area)
        return largest if largest.is_valid else largest.buffer(0)
    cleaned = unary_union(geom)
    if isinstance(cleaned, Polygon):
        return cleaned
    if isinstance(cleaned, MultiPolygon):
        return max(cleaned.geoms, key=lambda p: p.area)
    polys = [g for g in getattr(cleaned, "geoms", []) if isinstance(g, (Polygon, MultiPolygon))]
    if not polys:
        raise ValueError("Unable to construct a valid corridor polygon")
    return _extract_primary_polygon(unary_union(polys))


def _ensure_valid_land(geom: Any) -> Polygon | MultiPolygon:
    if geom is None or geom.is_empty:
        return MultiPolygon()
    cleaned = geom if geom.is_valid else geom.buffer(0)
    if isinstance(cleaned, (Polygon, MultiPolygon)):
        return cleaned
    return _extract_primary_polygon(cleaned)


def _clamp_global(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    min_lon, min_lat, max_lon, max_lat = bbox
    return (
        max(GLOBAL_MIN_LON, min(GLOBAL_MAX_LON, min_lon)),
        max(GLOBAL_MIN_LAT, min(GLOBAL_MAX_LAT, min_lat)),
        max(GLOBAL_MIN_LON, min(GLOBAL_MAX_LON, max_lon)),
        max(GLOBAL_MIN_LAT, min(GLOBAL_MAX_LAT, max_lat)),
    )


@lru_cache(maxsize=8)
def load_coastline_geojson(path_str: str) -> dict[str, Any]:
    """Load and cache coastline GeoJSON FeatureCollection from disk."""
    path = Path(path_str)
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def fetch_and_cache_osm_coastline(
    output_path: Path | None = None,
    bbox: tuple[float, float, float, float] = (18.25, -69.10, 19.05, -68.25),
    timeout_s: float = 30.0,
) -> Path:
    """Optional helper to download a coastline region from Overpass API and cache GeoJSON."""
    target = output_path or settings.coastline_geojson_path
    south, west, north, east = bbox
    query = (
        f"[out:json][timeout:25];"
        f'(way["natural"="coastline"]({south},{west},{north},{east}););'
        f"out geom;"
    )
    resp = httpx.post(
        "https://overpass-api.de/api/interpreter",
        data={"data": query},
        headers={
            "User-Agent": "SargazoPredictor/1.0 (https://github.com/sargazo-predictor)",
            "Accept": "application/json",
        },
        timeout=timeout_s,
    )
    resp.raise_for_status()
    data = resp.json()

    lines = [
        LineString([(pt["lon"], pt["lat"]) for pt in elem.get("geometry", [])])
        for elem in data.get("elements", [])
        if elem.get("type") == "way" and len(elem.get("geometry", [])) >= 2
    ]
    if not lines:
        raise ValueError("Overpass API returned no coastline ways for requested bbox")

    merged = linemerge(lines)
    if merged.geom_type == "MultiLineString":
        coast_line = max(merged.geoms, key=lambda ls: ls.length)
    else:
        coast_line = merged

    coords = list(coast_line.coords)
    west_lon = min(c[0] for c in coords) - 0.15
    land_poly = Polygon(
        coords + [(west_lon, coords[-1][1]), (west_lon, coords[0][1]), coords[0]]
    )

    fc = {
        "type": "FeatureCollection",
        "name": target.stem,
        "features": [
            {
                "type": "Feature",
                "properties": {"role": "coastline", "source": "OpenStreetMap Overpass API"},
                "geometry": mapping(coast_line),
            },
            {
                "type": "Feature",
                "properties": {"role": "land", "source": "OpenStreetMap Overpass API"},
                "geometry": mapping(land_poly),
            },
        ],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as fh:
        json.dump(fc, fh, allow_nan=False, indent=2)
    load_coastline_geojson.cache_clear()
    return target


class CoastlineCorridorBuilder:
    """Projects points A and B onto the nearest global shoreline and builds the target corridor."""

    def __init__(
        self,
        coastline_path: Path | None = None,
        provider: CoastlineProvider | None = None,
    ) -> None:
        self.coastline_path = coastline_path or settings.coastline_geojson_path

        if provider is not None:
            self.provider: CoastlineProvider = provider
            self._local_provider: LocalGeoJSONCoastlineProvider | None = (
                provider if isinstance(provider, LocalGeoJSONCoastlineProvider) else None
            )
        elif coastline_path is not None:
            local_p = LocalGeoJSONCoastlineProvider(coastline_path)
            self.provider = local_p
            self._local_provider = local_p
        else:
            self.provider = GlobalCoastlineProvider(
                cache_db_path=settings.coastline_cache_db_path,
                natural_earth_path=settings.natural_earth_land_path,
                local_fallback_path=settings.coastline_geojson_path,
            )
            self._local_provider = (
                LocalGeoJSONCoastlineProvider(self.coastline_path)
                if self.coastline_path.exists()
                else None
            )

        # Backwards-compatible attributes when backed by a local GeoJSON file.
        if self._local_provider is not None:
            self.shorelines_wgs84 = self._local_provider.shorelines_wgs84
            self.coast_wgs84 = self._local_provider.shorelines_wgs84[0]
            self.land_wgs84 = self._local_provider.land_wgs84
        else:
            self.shorelines_wgs84 = []
            self.coast_wgs84 = LineString()
            self.land_wgs84 = MultiPolygon()

    def get_geojson(
        self,
        bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Return a normalized coastline FeatureCollection for an optional bbox or local fallback."""
        if bbox is not None:
            region = self.provider.fetch_region(_clamp_global(bbox))
            features: list[dict[str, Any]] = []
            if region.shorelines_wgs84:
                features.append(
                    {
                        "type": "Feature",
                        "properties": {
                            "role": "coastline",
                            "source": region.source,
                            "components": len(region.shorelines_wgs84),
                        },
                        "geometry": {
                            "type": "MultiLineString",
                            "coordinates": [list(ls.coords) for ls in region.shorelines_wgs84],
                        },
                    }
                )
            if region.land_wgs84 is not None and not region.land_wgs84.is_empty:
                features.append(
                    {
                        "type": "Feature",
                        "properties": {"role": "land", "source": region.source},
                        "geometry": mapping(region.land_wgs84),
                    }
                )
            return {"type": "FeatureCollection", "name": "coastline", "features": features}

        if self._local_provider is not None:
            return self._local_provider.get_display_geojson()
        return {"type": "FeatureCollection", "name": "coastline", "features": []}

    def build_corridor(
        self,
        point_a: tuple[float, float],  # (lat, lon)
        point_b: tuple[float, float],  # (lat, lon)
        forecast_hours: int = DEFAULT_GENERAL_FORECAST_HOURS,
    ) -> CoastlineCorridor:
        """Snap (lat, lon) A & B to nearest global shoreline, validate constraints, and build corridor."""
        lat_a, lon_a = point_a
        lat_b, lon_b = point_b

        straight_m = haversine_distance_m(lat_a, lon_a, lat_b, lon_b)
        if straight_m > MAX_POINT_SEPARATION_KM * 1000.0:
            raise InvalidSegmentLengthError(
                f"Selected points are {straight_m / 1000:.1f} km apart "
                f"(max {MAX_POINT_SEPARATION_KM:.0f} km)"
            )

        mid_lon = (lon_a + lon_b) * 0.5
        mid_lat = (lat_a + lat_b) * 0.5
        utm_epsg = utm_epsg_for_lon_lat(mid_lon, mid_lat)
        to_utm = get_wgs84_to_utm(utm_epsg)
        to_wgs84 = get_utm_to_wgs84(utm_epsg)

        query_bbox = _clamp_global(
            (
                min(lon_a, lon_b) - 0.12,
                min(lat_a, lat_b) - 0.12,
                max(lon_a, lon_b) + 0.12,
                max(lat_a, lat_b) + 0.12,
            )
        )
        region = self.provider.fetch_region(query_bbox)
        if not region.shorelines_wgs84:
            raise CoastlineDistanceError(
                f"No coastline found within {MAX_COAST_DISTANCE_M / 1000:.1f} km of selected points"
            )

        shorelines_utm: list[LineString] = [transform_geom(ls, to_utm) for ls in region.shorelines_wgs84]
        pt_a_utm: Point = transform_geom(Point(lon_a, lat_a), to_utm)
        pt_b_utm: Point = transform_geom(Point(lon_b, lat_b), to_utm)

        idx_a, dist_a = min(
            ((i, ls.distance(pt_a_utm)) for i, ls in enumerate(shorelines_utm)),
            key=lambda pair: pair[1],
        )
        idx_b, dist_b = min(
            ((i, ls.distance(pt_b_utm)) for i, ls in enumerate(shorelines_utm)),
            key=lambda pair: pair[1],
        )

        if dist_a > MAX_COAST_DISTANCE_M:
            raise CoastlineDistanceError(
                f"Point A is {dist_a / 1000:.2f} km from coastline (max {MAX_COAST_DISTANCE_M / 1000:.1f} km)"
            )
        if dist_b > MAX_COAST_DISTANCE_M:
            raise CoastlineDistanceError(
                f"Point B is {dist_b / 1000:.2f} km from coastline (max {MAX_COAST_DISTANCE_M / 1000:.1f} km)"
            )

        if idx_a != idx_b:
            raise InvalidSegmentLengthError(
                "Point A and Point B must lie on the same coastline or island"
            )

        target_line = shorelines_utm[idx_a]
        proj_a = target_line.project(pt_a_utm)
        proj_b = target_line.project(pt_b_utm)
        start_d, end_d = (min(proj_a, proj_b), max(proj_a, proj_b))
        direct_len_m = end_d - start_d
        total_len_m = target_line.length

        if target_line.is_ring and (total_len_m - direct_len_m) < direct_len_m:
            segment_len_m = total_len_m - direct_len_m
            part1 = substring(target_line, end_d, total_len_m)
            part2 = substring(target_line, 0.0, start_d)
            coords_1 = list(part1.coords) if isinstance(part1, LineString) else [(part1.x, part1.y)]
            coords_2 = list(part2.coords) if isinstance(part2, LineString) else [(part2.x, part2.y)]
            stitched = coords_1 + coords_2[1:] if len(coords_2) > 1 else coords_1
            segment_utm = LineString(stitched) if len(stitched) >= 2 else None
        else:
            segment_len_m = direct_len_m
            sub = substring(target_line, start_d, end_d)
            segment_utm = sub if isinstance(sub, LineString) else None

        if segment_len_m < MIN_SEGMENT_LENGTH_M or segment_len_m > MAX_SEGMENT_LENGTH_M:
            raise InvalidSegmentLengthError(
                f"Segment length is {segment_len_m / 1000:.2f} km "
                f"(allowed: {MIN_SEGMENT_LENGTH_M / 1000:.1f}–{MAX_SEGMENT_LENGTH_M / 1000:.0f} km)"
            )

        if not isinstance(segment_utm, LineString):
            raise InvalidSegmentLengthError("Snapped points resolved to a degenerate point")

        land_wgs84 = _ensure_valid_land(region.land_wgs84)
        land_utm = _ensure_valid_land(transform_geom(land_wgs84, to_utm)) if not land_wgs84.is_empty else MultiPolygon()

        raw_buffer = segment_utm.buffer(CORRIDOR_BUFFER_M, quad_segs=16)
        if not land_utm.is_empty:
            eroded_land_utm = land_utm.buffer(-LAND_INWARD_TOLERANCE_M)
            diff = raw_buffer.difference(eroded_land_utm) if not eroded_land_utm.is_empty else raw_buffer
            corridor_utm = _extract_primary_polygon(diff if not diff.is_empty else raw_buffer)
        else:
            corridor_utm = _extract_primary_polygon(raw_buffer)

        snapped_a_utm = target_line.interpolate(proj_a)
        snapped_b_utm = target_line.interpolate(proj_b)
        snapped_a_wgs: Point = transform_geom(snapped_a_utm, to_wgs84)
        snapped_b_wgs: Point = transform_geom(snapped_b_utm, to_wgs84)

        segment_wgs84: LineString = transform_geom(segment_utm, to_wgs84)
        corridor_wgs84: Polygon = _extract_primary_polygon(transform_geom(corridor_utm, to_wgs84))

        # Omnidirectional dynamic oceanic scan AOI proportional to forecast horizon.
        d_scan_km = min(AOI_MAX_SCAN_KM, max(AOI_MIN_SCAN_KM, forecast_hours * AOI_MAX_SPEED_KMH))
        pad_m = d_scan_km * 750.0
        min_x, min_y, max_x, max_y = segment_utm.bounds
        aoi_utm = Polygon(
            [
                (min_x - pad_m, min_y - pad_m),
                (max_x + pad_m, min_y - pad_m),
                (max_x + pad_m, max_y + pad_m),
                (min_x - pad_m, max_y + pad_m),
            ]
        )
        aoi_bbox = _clamp_global(transform_geom(aoi_utm, to_wgs84).bounds)

        return CoastlineCorridor(
            snapped_a=(snapped_a_wgs.y, snapped_a_wgs.x),
            snapped_b=(snapped_b_wgs.y, snapped_b_wgs.x),
            segment_wgs84=segment_wgs84,
            segment_utm=segment_utm,
            segment_length_km=round(segment_len_m / 1000.0, 3),
            corridor_wgs84=corridor_wgs84,
            corridor_utm=corridor_utm,
            land_wgs84=land_wgs84,
            land_utm=land_utm,
            aoi_bbox_wgs84=aoi_bbox,
            scan_distance_km=round(d_scan_km, 2),
            utm_epsg=utm_epsg,
            coastline_source=region.source,
        )

    def resolve_scan_aoi(
        self,
        corridor: CoastlineCorridor,
        viewport_bbox: tuple[float, float, float, float] | None,
    ) -> tuple[float, float, float, float]:
        """Union visible viewport bbox with corridor bounds, clamped to ±MAX_VIEWPORT_SCAN_KM around corridor."""
        if viewport_bbox is None:
            return corridor.aoi_bbox_wgs84

        to_wgs84 = get_utm_to_wgs84(corridor.utm_epsg)
        c_min_x, c_min_y, c_max_x, c_max_y = corridor.corridor_utm.bounds
        max_pad_m = MAX_VIEWPORT_SCAN_KM * 1000.0
        env_utm = Polygon(
            [
                (c_min_x - max_pad_m, c_min_y - max_pad_m),
                (c_max_x + max_pad_m, c_min_y - max_pad_m),
                (c_max_x + max_pad_m, c_max_y + max_pad_m),
                (c_min_x - max_pad_m, c_max_y + max_pad_m),
            ]
        )
        env_min_lon, env_min_lat, env_max_lon, env_max_lat = _clamp_global(
            transform_geom(env_utm, to_wgs84).bounds
        )

        vp_min_lon, vp_min_lat, vp_max_lon, vp_max_lat = viewport_bbox
        c_min_lon, c_min_lat, c_max_lon, c_max_lat = corridor.corridor_wgs84.bounds

        min_lon = max(env_min_lon, min(vp_min_lon, c_min_lon - 0.02))
        min_lat = max(env_min_lat, min(vp_min_lat, c_min_lat - 0.02))
        max_lon = min(env_max_lon, max(vp_max_lon, c_max_lon + 0.02))
        max_lat = min(env_max_lat, max(vp_max_lat, c_max_lat + 0.02))

        if min_lon >= max_lon or min_lat >= max_lat:
            return corridor.aoi_bbox_wgs84

        return (min_lon, min_lat, max_lon, max_lat)

    def resolve_ocean_bbox(
        self,
        scan_aoi: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        """Pad scan_aoi by ±0.15° clamped strictly to global bounds."""
        min_lon, min_lat, max_lon, max_lat = scan_aoi
        return _clamp_global((min_lon - 0.15, min_lat - 0.15, max_lon + 0.15, max_lat + 0.15))

    def resolve_land_mask(
        self,
        scan_aoi: tuple[float, float, float, float],
    ) -> Polygon | MultiPolygon | None:
        """Resolve land mask covering the full scan AOI (including neighboring islands)."""
        region = self.provider.fetch_region(_clamp_global(scan_aoi))
        if region.land_wgs84 is None or region.land_wgs84.is_empty:
            return None
        return _ensure_valid_land(region.land_wgs84)
