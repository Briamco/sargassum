"""Global coastline provider using OSM Overpass API, SQLite cell cache, and offline fallbacks."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import httpx
import numpy as np
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box, mapping, shape
from shapely.ops import linemerge, polygonize, unary_union
from shapely.strtree import STRtree

from app.config import (
    COASTLINE_CACHE_CELL_DEG,
    COASTLINE_CACHE_TTL_DAYS,
    GLOBAL_MAX_LAT,
    GLOBAL_MAX_LON,
    GLOBAL_MIN_LAT,
    GLOBAL_MIN_LON,
    settings,
)
from app.core.geo import get_utm_to_wgs84, get_wgs84_to_utm, transform_geom, utm_epsg_for_lon_lat

logger = logging.getLogger(__name__)

_OVERPASS_HEADERS = {
    "User-Agent": "SargazoPredictor/1.0 (https://github.com/sargazo-predictor)",
    "Accept": "application/json",
}
_BROKEN_WAY_BUFFER_M = 500.0


@dataclass(frozen=True)
class CoastalRegionData:
    """Resolved shorelines and land polygon for a WGS84 bounding box."""

    bbox_wgs84: tuple[float, float, float, float]
    shorelines_wgs84: list[LineString]
    land_wgs84: Polygon | MultiPolygon | None
    source: str


class CoastlineProvider(Protocol):
    """Interface for resolving coastlines and land masks for an arbitrary bbox."""

    def fetch_region(self, bbox_wgs84: tuple[float, float, float, float]) -> CoastalRegionData: ...


def _to_polygonal(geom: Any) -> Polygon | MultiPolygon | None:
    """Extract only valid non-empty Polygon/MultiPolygon parts from any Shapely geometry."""
    if geom is None or geom.is_empty:
        return None
    cleaned = geom if geom.is_valid else geom.buffer(0)
    if cleaned.is_empty:
        return None
    if isinstance(cleaned, (Polygon, MultiPolygon)):
        return cleaned
    polys: list[Polygon] = []
    for part in getattr(cleaned, "geoms", []):
        if isinstance(part, Polygon) and not part.is_empty:
            polys.append(part)
        elif isinstance(part, MultiPolygon):
            polys.extend(p for p in part.geoms if not p.is_empty)
    if not polys:
        return None
    merged = unary_union(polys)
    if isinstance(merged, (Polygon, MultiPolygon)) and not merged.is_empty:
        return merged if merged.is_valid else merged.buffer(0)
    return None


def _extract_linestrings(geom: Any) -> list[LineString]:
    """Flatten LineString components from a Shapely geometry."""
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 0.0 else []
    out: list[LineString] = []
    for part in getattr(geom, "geoms", []):
        out.extend(_extract_linestrings(part))
    return out


def _merge_shorelines(lines: list[LineString]) -> list[LineString]:
    """Merge connected LineString segments and sort longest first."""
    valid = [ln for ln in lines if isinstance(ln, LineString) and len(ln.coords) >= 2 and ln.length > 0.0]
    if not valid:
        return []
    merged = linemerge(valid)
    parts = _extract_linestrings(merged)
    parts.sort(key=lambda ls: ls.length, reverse=True)
    return parts


def _extract_all_shorelines_from_land(land_geom: Polygon | MultiPolygon) -> list[LineString]:
    """Extract mainland shoreline (dropping artificial west cut border) plus closed island rings."""
    polys = (
        sorted(land_geom.geoms, key=lambda p: p.area, reverse=True)
        if isinstance(land_geom, MultiPolygon)
        else [land_geom]
    )
    mainland = polys[0]
    coords = list(mainland.exterior.coords)
    min_lon = min(c[0] for c in coords)
    segments: list[LineString] = []
    cur: list[tuple[float, ...]] = []
    for c in coords:
        if abs(c[0] - min_lon) < 1e-4:
            if len(cur) >= 2:
                segments.append(LineString(cur))
            cur = []
        else:
            cur.append(c)
    if len(cur) >= 2:
        segments.append(LineString(cur))

    shorelines = _merge_shorelines(segments) if segments else [LineString(coords)]
    for island in polys[1:]:
        ring = LineString(island.exterior.coords)
        if ring.length > 0.0:
            shorelines.append(ring)
    return shorelines


def polygonize_osm_ways(
    bbox_wgs84: tuple[float, float, float, float],
    raw_ways: list[dict[str, Any]],
    utm_epsg: str | None = None,
) -> tuple[list[LineString], Polygon | MultiPolygon | None]:
    """Convert directed OSM natural=coastline ways (land on LEFT) into shorelines + land polygon."""
    min_lon, min_lat, max_lon, max_lat = bbox_wgs84
    clip = box(min_lon, min_lat, max_lon, max_lat)

    # Deduplicate ways by OSM id (fallback to rounded geometry signature).
    deduped: dict[str, list[tuple[float, float]]] = {}
    for way in raw_ways:
        coords_raw = way.get("coords") or []
        if len(coords_raw) < 2:
            continue
        coords = [(float(pt[0]), float(pt[1])) for pt in coords_raw]
        way_id = way.get("id")
        if way_id is not None:
            key = str(way_id)
        else:
            key = f"{round(coords[0][0], 6)}_{round(coords[0][1], 6)}_{round(coords[-1][0], 6)}_{round(coords[-1][1], 6)}_{len(coords)}"
        deduped[key] = coords

    if not deduped:
        return [], None

    clipped_lines: list[LineString] = []
    directed_edges: list[tuple[float, float, float, float]] = []
    for coords in deduped.values():
        line = LineString(coords)
        if line.length <= 0.0:
            continue
        inter = line.intersection(clip)
        clipped_lines.extend(_extract_linestrings(inter))
        for i in range(len(coords) - 1):
            x0, y0 = coords[i]
            x1, y1 = coords[i + 1]
            mx = (x0 + x1) * 0.5
            my = (y0 + y1) * 0.5
            if min_lon < mx < max_lon and min_lat < my < max_lat:
                directed_edges.append((x0, y0, x1, y1))

    if not clipped_lines:
        return [], None

    shorelines = _merge_shorelines(clipped_lines)

    # Polygonize clipped shorelines with clip boundary, resolving nested islands/lagoons cleanly.
    noded = unary_union([clip.boundary, *clipped_lines])
    faces = [f for f in polygonize(noded) if f.area > 0.0]

    land_geom: Polygon | MultiPolygon | None = None
    if faces:
        faces.sort(key=lambda p: p.area)
        faces_tree = STRtree(faces)
        disjoint_faces: list[Polygon | MultiPolygon] = []
        for i, f in enumerate(faces):
            rep_candidates = faces_tree.query(f, predicate="intersects")
            holes = [
                faces[int(j)]
                for j in rep_candidates
                if int(j) < i and f.contains(faces[int(j)].representative_point())
            ]
            if holes:
                cleaned = _to_polygonal(f.difference(unary_union(holes)))
                if cleaned is not None:
                    disjoint_faces.append(cleaned)
            else:
                disjoint_faces.append(f)

        if disjoint_faces:
            tree = STRtree(disjoint_faces)
            land_votes = np.zeros(len(disjoint_faces), dtype=np.int64)
            water_votes = np.zeros(len(disjoint_faces), dtype=np.int64)

            for x0, y0, x1, y1 in directed_edges:
                dx = x1 - x0
                dy = y1 - y0
                seg_len = math.hypot(dx, dy)
                if seg_len < 1e-10:
                    continue
                eps = min(seg_len * 0.2, 2e-5)
                # OSM convention: LAND is strictly on the LEFT of directed way p0 -> p1.
                nx = -dy / seg_len
                ny = dx / seg_len
                mx = (x0 + x1) * 0.5
                my = (y0 + y1) * 0.5

                p_land = Point(mx + nx * eps, my + ny * eps)
                p_water = Point(mx - nx * eps, my - ny * eps)

                for idx in tree.query(p_land, predicate="within"):
                    land_votes[int(idx)] += 1
                for idx in tree.query(p_water, predicate="within"):
                    water_votes[int(idx)] += 1

            land_faces = [
                face for i, face in enumerate(disjoint_faces) if land_votes[i] > water_votes[i]
            ]
            if land_faces:
                land_geom = _to_polygonal(unary_union(land_faces))

    # Graceful fallback for broken/open OSM coastline topology: left-sided unilateral buffer in UTM.
    if land_geom is None:
        epsg = utm_epsg or utm_epsg_for_lon_lat((min_lon + max_lon) * 0.5, (min_lat + max_lat) * 0.5)
        to_utm = get_wgs84_to_utm(epsg)
        to_wgs84 = get_utm_to_wgs84(epsg)
        buffered_parts = []
        for line in clipped_lines:
            line_utm = transform_geom(line, to_utm)
            if line_utm.length > 0.0:
                buf_utm = line_utm.buffer(_BROKEN_WAY_BUFFER_M, single_sided=True)
                if not buf_utm.is_empty:
                    buffered_parts.append(transform_geom(buf_utm, to_wgs84))
        if buffered_parts:
            land_geom = _to_polygonal(unary_union(buffered_parts).intersection(clip))

    return shorelines, land_geom


@lru_cache(maxsize=8)
def _load_json_cached(path_str: str) -> dict[str, Any]:
    with Path(path_str).open("r", encoding="utf-8") as fh:
        return json.load(fh)


class LocalGeoJSONCoastlineProvider:
    """Offline coastline provider backed by a local GeoJSON file (e.g. costa_este_rd.geojson)."""

    def __init__(self, geojson_path: Path) -> None:
        self.geojson_path = geojson_path
        fc = _load_json_cached(str(geojson_path.resolve()))
        self._feature_collection = fc

        coast_geom = None
        land_geom = None
        for feat in fc.get("features", []):
            props = feat.get("properties") or {}
            role = props.get("role")
            geom = shape(feat["geometry"])
            if role == "coastline":
                coast_geom = geom
            elif role == "land":
                land_geom = geom
            elif land_geom is None and geom.geom_type in ("Polygon", "MultiPolygon"):
                land_geom = geom

        land_poly = _to_polygonal(land_geom)
        if land_poly is None:
            raise ValueError("Coastline GeoJSON must include a Polygon/MultiPolygon land feature")

        self.land_wgs84: Polygon | MultiPolygon = land_poly
        if coast_geom is None:
            self.shorelines_wgs84: list[LineString] = _extract_all_shorelines_from_land(self.land_wgs84)
        elif isinstance(coast_geom, LineString):
            self.shorelines_wgs84 = [coast_geom]
        elif isinstance(coast_geom, MultiLineString):
            self.shorelines_wgs84 = list(coast_geom.geoms)
        else:
            raise ValueError("Coastline geometry must resolve to a LineString or MultiLineString")

        self.all_coastlines_wgs84: MultiLineString = MultiLineString(self.shorelines_wgs84)
        self._display_geojson: dict[str, Any] = {
            "type": "FeatureCollection",
            "name": geojson_path.stem,
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "role": "coastline",
                        "source": "OpenStreetMap",
                        "components": len(self.shorelines_wgs84),
                    },
                    "geometry": {
                        "type": "MultiLineString",
                        "coordinates": [list(ls.coords) for ls in self.shorelines_wgs84],
                    },
                },
                {
                    "type": "Feature",
                    "properties": {"role": "land", "source": "OpenStreetMap"},
                    "geometry": mapping(self.land_wgs84),
                },
            ],
        }

    def get_display_geojson(self) -> dict[str, Any]:
        return self._display_geojson

    def covers_bbox(self, bbox_wgs84: tuple[float, float, float, float]) -> bool:
        """Return True only if bbox stays strictly inside this local dataset's valid coverage."""
        min_lon, min_lat, max_lon, max_lat = bbox_wgs84
        l_min_lon, l_min_lat, l_max_lon, l_max_lat = self.land_wgs84.bounds
        return (
            min_lon >= l_min_lon + 0.02
            and min_lat >= l_min_lat - 0.25
            and max_lon <= l_max_lon + 0.35
            and max_lat <= l_max_lat + 0.25
        )

    def fetch_region(self, bbox_wgs84: tuple[float, float, float, float]) -> CoastalRegionData:
        clip = box(*bbox_wgs84)
        # Keep intersecting shorelines unclipped so closed island rings preserve shortest-arc wrap-around.
        shorelines = [ls for ls in self.shorelines_wgs84 if ls.intersects(clip)]
        if not shorelines:
            shorelines = list(self.shorelines_wgs84) if self.covers_bbox(bbox_wgs84) else []
        land_clip = _to_polygonal(self.land_wgs84.intersection(clip))
        return CoastalRegionData(
            bbox_wgs84=bbox_wgs84,
            shorelines_wgs84=shorelines,
            land_wgs84=land_clip,
            source="local-geojson",
        )


@lru_cache(maxsize=4)
def _load_natural_earth_index(path_str: str) -> tuple[list[Polygon], STRtree]:
    data = json.loads(Path(path_str).read_text(encoding="utf-8"))
    polys: list[Polygon] = []
    for feat in data.get("features", []):
        geom = _to_polygonal(shape(feat["geometry"]))
        if geom is None:
            continue
        if isinstance(geom, Polygon):
            polys.append(geom)
        else:
            polys.extend(p for p in geom.geoms if not p.is_empty)
    return polys, STRtree(polys)


class NaturalEarthCoastlineProvider:
    """Offline global 1:10m fallback coastline provider indexed in memory with STRtree."""

    def __init__(self, geojson_path: Path | None = None) -> None:
        self.geojson_path = geojson_path or settings.natural_earth_land_path

    def fetch_region(self, bbox_wgs84: tuple[float, float, float, float]) -> CoastalRegionData:
        polys, tree = _load_natural_earth_index(str(self.geojson_path.resolve()))
        clip = box(*bbox_wgs84)
        idxs = tree.query(clip, predicate="intersects")
        if len(idxs) == 0:
            return CoastalRegionData(
                bbox_wgs84=bbox_wgs84,
                shorelines_wgs84=[],
                land_wgs84=None,
                source="natural-earth-10m-fallback",
            )

        clipped_parts = []
        for idx in idxs:
            inter = polys[int(idx)].intersection(clip)
            poly_part = _to_polygonal(inter)
            if poly_part is not None:
                clipped_parts.append(poly_part)

        if not clipped_parts:
            return CoastalRegionData(
                bbox_wgs84=bbox_wgs84,
                shorelines_wgs84=[],
                land_wgs84=None,
                source="natural-earth-10m-fallback",
            )

        land_geom = _to_polygonal(unary_union(clipped_parts))
        if land_geom is None:
            return CoastalRegionData(
                bbox_wgs84=bbox_wgs84,
                shorelines_wgs84=[],
                land_wgs84=None,
                source="natural-earth-10m-fallback",
            )

        # Remove artificial clip-box border segments so only real shorelines remain.
        pure_boundary = land_geom.boundary.difference(clip.boundary.buffer(1e-6))
        shorelines = _merge_shorelines(_extract_linestrings(pure_boundary))
        return CoastalRegionData(
            bbox_wgs84=bbox_wgs84,
            shorelines_wgs84=shorelines,
            land_wgs84=land_geom,
            source="natural-earth-10m-fallback",
        )


def _clamp_bbox_global(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    min_lon, min_lat, max_lon, max_lat = bbox
    return (
        max(GLOBAL_MIN_LON, min(GLOBAL_MAX_LON, min_lon)),
        max(GLOBAL_MIN_LAT, min(GLOBAL_MAX_LAT, min_lat)),
        max(GLOBAL_MIN_LON, min(GLOBAL_MAX_LON, max_lon)),
        max(GLOBAL_MIN_LAT, min(GLOBAL_MAX_LAT, max_lat)),
    )


class GlobalCoastlineProvider:
    """Worldwide OSM Overpass coastline provider with SQLite 0.5° cell cache and offline fallbacks."""

    def __init__(
        self,
        cache_db_path: Path | None = None,
        natural_earth_path: Path | None = None,
        local_fallback_path: Path | None = None,
        overpass_urls: list[str] | None = None,
        overpass_timeout_s: float | None = None,
        cell_deg: float = COASTLINE_CACHE_CELL_DEG,
        ttl_days: int = COASTLINE_CACHE_TTL_DAYS,
    ) -> None:
        self.cache_db_path = Path(cache_db_path) if cache_db_path is not None else settings.coastline_cache_db_path
        self.cell_deg = float(cell_deg)
        self.ttl_days = int(ttl_days)
        self.overpass_urls = list(overpass_urls) if overpass_urls is not None else list(settings.overpass_urls)
        self.overpass_timeout_s = float(
            overpass_timeout_s if overpass_timeout_s is not None else settings.overpass_timeout_s
        )

        self._lock = threading.Lock()
        self.cache_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.cache_db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

        ne_path = natural_earth_path if natural_earth_path is not None else settings.natural_earth_land_path
        self._natural_earth = (
            NaturalEarthCoastlineProvider(ne_path) if ne_path is not None and Path(ne_path).exists() else None
        )
        local_path = local_fallback_path if local_fallback_path is not None else settings.coastline_geojson_path
        self._local_fallback = (
            LocalGeoJSONCoastlineProvider(local_path)
            if local_path is not None and Path(local_path).exists()
            else None
        )

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS osm_coastline_cells (
                    cell_key TEXT PRIMARY KEY,
                    min_lon REAL NOT NULL,
                    min_lat REAL NOT NULL,
                    max_lon REAL NOT NULL,
                    max_lat REAL NOT NULL,
                    ways_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def _cells_for_bbox(
        self, bbox_wgs84: tuple[float, float, float, float]
    ) -> list[tuple[str, float, float, float, float]]:
        min_lon, min_lat, max_lon, max_lat = _clamp_bbox_global(bbox_wgs84)
        ix0 = math.floor(min_lon / self.cell_deg)
        ix1 = math.floor((max_lon - 1e-9) / self.cell_deg)
        iy0 = math.floor(min_lat / self.cell_deg)
        iy1 = math.floor((max_lat - 1e-9) / self.cell_deg)

        cells: list[tuple[str, float, float, float, float]] = []
        for ix in range(ix0, ix1 + 1):
            c_min_lon = round(ix * self.cell_deg, 4)
            c_max_lon = round((ix + 1) * self.cell_deg, 4)
            for iy in range(iy0, iy1 + 1):
                c_min_lat = round(iy * self.cell_deg, 4)
                c_max_lat = round((iy + 1) * self.cell_deg, 4)
                key = f"{ix}:{iy}:{self.cell_deg}"
                cells.append((key, c_min_lon, c_min_lat, c_max_lon, c_max_lat))
        return cells

    def _load_cached_cells(
        self, cells: list[tuple[str, float, float, float, float]]
    ) -> tuple[list[dict[str, Any]], list[tuple[str, float, float, float, float]]]:
        keys = [c[0] for c in cells]
        placeholders = ",".join("?" for _ in keys)
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.ttl_days)

        with self._lock:
            rows = self._conn.execute(
                f"SELECT cell_key, ways_json, fetched_at FROM osm_coastline_cells WHERE cell_key IN ({placeholders})",
                keys,
            ).fetchall()

        hit_map: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            try:
                fetched_dt = datetime.fromisoformat(row["fetched_at"])
                if fetched_dt.tzinfo is None:
                    fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
                if fetched_dt >= cutoff:
                    hit_map[row["cell_key"]] = json.loads(row["ways_json"])
            except Exception:
                continue

        cached_ways: list[dict[str, Any]] = []
        missing: list[tuple[str, float, float, float, float]] = []
        for cell in cells:
            if cell[0] in hit_map:
                cached_ways.extend(hit_map[cell[0]])
            else:
                missing.append(cell)
        return cached_ways, missing

    def _query_overpass(self, bbox_wgs84: tuple[float, float, float, float]) -> list[dict[str, Any]]:
        min_lon, min_lat, max_lon, max_lat = _clamp_bbox_global(bbox_wgs84)
        query = (
            f"[out:json][timeout:{int(self.overpass_timeout_s)}];"
            f'(way["natural"="coastline"]({min_lat},{min_lon},{max_lat},{max_lon}););'
            f"out geom;"
        )

        last_err: Exception | None = None
        for url in self.overpass_urls:
            try:
                resp = httpx.post(
                    url,
                    data={"data": query},
                    headers=_OVERPASS_HEADERS,
                    timeout=self.overpass_timeout_s + 5.0,
                )
                if resp.status_code in (429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"Overpass mirror {url} returned HTTP {resp.status_code}")
                    logger.warning("%s", last_err)
                    continue
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict) or "elements" not in payload:
                    last_err = RuntimeError(f"Overpass mirror {url} returned unexpected payload")
                    logger.warning("%s", last_err)
                    continue
                remark = str(payload.get("remark") or "").lower()
                if "runtime error" in remark or "timed out" in remark:
                    last_err = RuntimeError(f"Overpass mirror {url} error remark: {remark}")
                    logger.warning("%s", last_err)
                    continue

                ways: list[dict[str, Any]] = []
                for elem in payload.get("elements", []):
                    if elem.get("type") != "way":
                        continue
                    geom = elem.get("geometry") or []
                    if len(geom) < 2:
                        continue
                    ways.append(
                        {
                            "id": elem.get("id"),
                            "coords": [[float(pt["lon"]), float(pt["lat"])] for pt in geom],
                        }
                    )
                return ways
            except Exception as exc:
                last_err = exc
                logger.warning("Overpass mirror %s failed: %s", url, exc)

        raise RuntimeError(f"All Overpass API mirrors failed: {last_err}")

    def _store_cells(
        self,
        missing_cells: list[tuple[str, float, float, float, float]],
        ways: list[dict[str, Any]],
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        way_bboxes: list[tuple[dict[str, Any], float, float, float, float]] = []
        for w in ways:
            coords = w.get("coords") or []
            if len(coords) < 2:
                continue
            lons = [c[0] for c in coords]
            lats = [c[1] for c in coords]
            way_bboxes.append((w, min(lons), min(lats), max(lons), max(lats)))

        rows_to_write = []
        for key, c_min_lon, c_min_lat, c_max_lon, c_max_lat in missing_cells:
            cell_ways = [
                w
                for w, w_min_lon, w_min_lat, w_max_lon, w_max_lat in way_bboxes
                if w_max_lon >= c_min_lon
                and w_min_lon <= c_max_lon
                and w_max_lat >= c_min_lat
                and w_min_lat <= c_max_lat
            ]
            rows_to_write.append(
                (key, c_min_lon, c_min_lat, c_max_lon, c_max_lat, json.dumps(cell_ways, allow_nan=False), now_iso)
            )

        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO osm_coastline_cells
                (cell_key, min_lon, min_lat, max_lon, max_lat, ways_json, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_write,
            )
            self._conn.commit()

    def fetch_region(self, bbox_wgs84: tuple[float, float, float, float]) -> CoastalRegionData:
        clamped = _clamp_bbox_global(bbox_wgs84)
        cells = self._cells_for_bbox(clamped)
        cached_ways, missing_cells = self._load_cached_cells(cells)

        if not missing_cells:
            shorelines, land_geom = polygonize_osm_ways(clamped, cached_ways)
            return CoastalRegionData(
                bbox_wgs84=clamped,
                shorelines_wgs84=shorelines,
                land_wgs84=land_geom,
                source="osm-overpass-cache",
            )

        union_bbox = _clamp_bbox_global(
            (
                min(c[1] for c in missing_cells) - 0.01,
                min(c[2] for c in missing_cells) - 0.01,
                max(c[3] for c in missing_cells) + 0.01,
                max(c[4] for c in missing_cells) + 0.01,
            )
        )
        try:
            fetched_ways = self._query_overpass(union_bbox)
            self._store_cells(missing_cells, fetched_ways)
            all_ways = [*cached_ways, *fetched_ways]
            shorelines, land_geom = polygonize_osm_ways(clamped, all_ways)
            return CoastalRegionData(
                bbox_wgs84=clamped,
                shorelines_wgs84=shorelines,
                land_wgs84=land_geom,
                source="osm-overpass-live",
            )
        except Exception as exc:
            logger.warning("Falling back to offline coastline dataset after Overpass failure: %s", exc)
            if self._local_fallback is not None and self._local_fallback.covers_bbox(clamped):
                return self._local_fallback.fetch_region(clamped)
            if self._natural_earth is not None:
                return self._natural_earth.fetch_region(clamped)
            raise RuntimeError(f"Unable to resolve coastlines for {clamped}: {exc}") from exc
