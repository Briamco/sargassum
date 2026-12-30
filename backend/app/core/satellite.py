"""Sentinel-2 L2A STAC multi-tile ingestor and FAI hysteresis sargassum detector."""

from __future__ import annotations

import gc
import logging
import math
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
import planetary_computer
import pyproj
import rasterio
import shapely
from affine import Affine
from pyproj import Transformer
from pystac_client import Client
from rasterio.enums import Resampling
from rasterio.features import rasterize, shapes
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds
from scipy.ndimage import binary_dilation, find_objects, label
from shapely.geometry import Polygon, box, shape
from shapely.ops import unary_union

from app.config import (
    BUFFER_COSTA_M,
    CRS_WGS84,
    DILATACION_NUBES_PX,
    LAMBDA_NIR08_NM,
    LAMBDA_NIR_NM,
    LAMBDA_RED_NM,
    LAMBDA_SWIR_NM,
    MAX_BALSAS_SIMULAR,
    MAX_BLUE_REFL,
    MAX_FAI_PARALLAX_DIFF,
    MAX_SWIR22_EXCESS,
    MAX_SWIR22_REFL,
    MAX_SWIR_REFL,
    MIN_CLUSTER_PIXELS,
    MIN_FAI_08_PICO_BALSA,
    MIN_FAI_PICO_BALSA,
    MIN_NIR_GREEN_RATIO,
    MIN_NIR_PARALLAX_RATIO,
    MIN_NIR_RED_PICO_BALSA,
    MIN_NIR_RED_REL,
    MIN_NIR_SWIR16_DIFF,
    MIN_REDEDGE_JUMP,
    UMBRAL_FAI_08_REL,
    UMBRAL_FAI_REL,
    settings,
)
from app.core.geo import get_utm_to_wgs84, get_wgs84_to_utm, utm_epsg_for_lon_lat
from app.core.simulator import BalsaDetectada
from app.schemas.prediction import DateRange

logger = logging.getLogger(__name__)

_WATER_SCL_VALUE = 6
_INVALID_SCL_VALUES = (0, 1, 2, 3, 7, 8, 9, 10)
_STRUCTURE_8 = np.ones((3, 3), dtype=np.int8)

# Asset key aliases across AWS Earth Search and Microsoft Planetary Computer
# Note: in Earth Search, "nir08" is B8A (20 m, 865 nm) and "nir" is B08 (10 m, 842 nm).
_ASSET_ALIASES: dict[str, tuple[str, ...]] = {
    "blue": ("blue", "B02"),
    "green": ("green", "B03"),
    "red": ("red", "B04"),
    "rededge1": ("rededge1", "B05"),
    "rededge2": ("rededge2", "B06"),
    "rededge3": ("rededge3", "B07"),
    "nir_08": ("nir", "B08"),
    "nir_8a": ("nir08", "B8A"),
    "swir16": ("swir16", "B11"),
    "swir22": ("swir22", "B12"),
    "scl": ("scl", "SCL"),
}


@dataclass(frozen=True)
class SatelliteDetectionResult:
    """Output of a multi-tile Sentinel-2 detection run."""

    scene_date_utc: datetime
    tiles_used: list[str]
    catalog_used: str
    balsas: list[BalsaDetectada]


def calcular_fai(
    red: np.ndarray,
    nir: np.ndarray,
    swir: np.ndarray,
    lambda_nir_nm: float = LAMBDA_NIR_NM,
) -> np.ndarray:
    """Compute Floating Algae Index (FAI) using Sentinel-2 nominal wavelengths."""
    r = np.asarray(red, dtype=np.float32)
    n = np.asarray(nir, dtype=np.float32)
    s = np.asarray(swir, dtype=np.float32)
    ratio = (float(lambda_nir_nm) - LAMBDA_RED_NM) / (LAMBDA_SWIR_NM - LAMBDA_RED_NM)
    baseline = r + (s - r) * ratio
    return n - baseline


def _a_reflectancia(dn: np.ndarray, asset: Any, item: Any) -> np.ndarray:
    """Convert Sentinel-2 L2A DN values to float32 surface reflectance handling PB 04.00+ offsets."""
    arr = np.asarray(dn, dtype=np.float32).copy()
    arr[dn == 0] = np.nan

    extra = getattr(asset, "extra_fields", None) or {}
    rb = extra.get("raster:bands")
    if rb and isinstance(rb, list) and isinstance(rb[0], dict) and "scale" in rb[0]:
        scale = float(rb[0].get("scale", 0.0001))
        offset = float(rb[0].get("offset", 0.0))
        return (arr + offset) * scale if abs(offset) > 1.0 else (arr * scale + offset)

    props = getattr(item, "properties", None) or {}
    baseline = float(props.get("s2:processing_baseline", 0.0) or 0.0)
    offset_dn = -1000.0 if baseline >= 4.0 else 0.0
    return (arr + offset_dn) / 10000.0


def _normalize_reflectance(arr: np.ndarray) -> np.ndarray:
    """Convert raw DN reflectance (0..10000) to float32 [0..1] if needed (synthetic/direct helper)."""
    out = np.asarray(arr, dtype=np.float32)
    finite = out[np.isfinite(out)]
    if finite.size > 0 and float(np.nanmedian(finite)) > 2.0:
        out = out / 10000.0
    return out


def _transform_geom(geom: Any, transformer: Transformer) -> Any:
    def _fn(coords: np.ndarray) -> np.ndarray:
        if len(coords) == 0:
            return coords
        x, y = transformer.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geom, _fn)


def detectar_balsas_fai(
    red: np.ndarray,
    nir: np.ndarray,
    swir: np.ndarray,
    scl: np.ndarray,
    transform: Any,
    crs: Any,
    water_mask: np.ndarray | None = None,
    id_prefix: str = "raft",
    blue: np.ndarray | None = None,
    green: np.ndarray | None = None,
    land_wgs84: Any = None,
    nir_08: np.ndarray | None = None,
    rededge1: np.ndarray | None = None,
    rededge2: np.ndarray | None = None,
    rededge3: np.ndarray | None = None,
    swir22: np.ndarray | None = None,
) -> list[BalsaDetectada]:
    """Detect sargassum rafts using 11-band double-FAI + Red-Edge + anti-parallax filters."""
    r = _normalize_reflectance(red)
    n8a = _normalize_reflectance(nir)
    s16 = _normalize_reflectance(swir)
    b = _normalize_reflectance(blue) if blue is not None else None
    g = _normalize_reflectance(green) if green is not None else None
    n08 = _normalize_reflectance(nir_08) if nir_08 is not None else None
    re1 = _normalize_reflectance(rededge1) if rededge1 is not None else None
    re2 = _normalize_reflectance(rededge2) if rededge2 is not None else None
    re3 = _normalize_reflectance(rededge3) if rededge3 is not None else None
    s22 = _normalize_reflectance(swir22) if swir22 is not None else None
    scl_arr = np.asarray(scl)

    # Cloud, shadow, cirrus, and optical glint mask (dilated 10 px = 200 m at 20 m/px)
    mask_nubes = np.isin(scl_arr, _INVALID_SCL_VALUES) | (s16 > MAX_SWIR_REFL)
    if b is not None:
        mask_nubes = mask_nubes | (b > MAX_BLUE_REFL)
    if s22 is not None:
        mask_nubes = mask_nubes | (s22 > MAX_SWIR22_REFL)
    if np.any(mask_nubes):
        mask_nubes = binary_dilation(mask_nubes, iterations=DILATACION_NUBES_PX)

    valid_water = (
        (scl_arr == _WATER_SCL_VALUE)
        & (~mask_nubes)
        & np.isfinite(r)
        & np.isfinite(n8a)
        & np.isfinite(s16)
        & ((r != 0.0) | (n8a != 0.0) | (s16 != 0.0))
    )
    for opt_band in (b, g, n08, re1, re2, re3, s22):
        if opt_band is not None:
            valid_water = valid_water & np.isfinite(opt_band)

    raster_crs = pyproj.CRS.from_user_input(crs)
    crs_str = str(crs)
    is_projected = bool(raster_crs.is_projected)

    if is_projected:
        to_wgs = Transformer.from_crs(raster_crs, CRS_WGS84, always_xy=True)
        to_utm: Transformer | None = None
        wgs_to_raster = Transformer.from_crs(CRS_WGS84, raster_crs, always_xy=True)
        local_utm_epsg: str | None = None
    else:
        cx_px, cy_px = r.shape[1] * 0.5, r.shape[0] * 0.5
        lon_c, lat_c = transform * (cx_px, cy_px)
        local_utm_epsg = utm_epsg_for_lon_lat(lon_c, lat_c)
        to_wgs = None if crs_str == CRS_WGS84 else Transformer.from_crs(raster_crs, CRS_WGS84, always_xy=True)
        to_utm = get_wgs84_to_utm(local_utm_epsg)
        wgs_to_raster = None if crs_str == CRS_WGS84 else Transformer.from_crs(CRS_WGS84, raster_crs, always_xy=True)

    # Exclude land + 600 m nearshore buffer in metric CRS to prevent reef/surf/dock false positives
    if land_wgs84 is not None and not land_wgs84.is_empty:
        if is_projected:
            land_raster = _transform_geom(land_wgs84, wgs_to_raster) if wgs_to_raster is not None else land_wgs84
            land_buffered = land_raster.buffer(BUFFER_COSTA_M)
        else:
            assert local_utm_epsg is not None
            land_local_utm = _transform_geom(land_wgs84, get_wgs84_to_utm(local_utm_epsg))
            land_buf_utm = land_local_utm.buffer(BUFFER_COSTA_M)
            land_buf_wgs = _transform_geom(land_buf_utm, get_utm_to_wgs84(local_utm_epsg))
            land_buffered = _transform_geom(land_buf_wgs, wgs_to_raster) if wgs_to_raster is not None else land_buf_wgs
        mask_tierra = rasterize(
            [(land_buffered, 1)],
            out_shape=r.shape,
            transform=transform,
            fill=0,
            dtype=np.uint8,
        ).astype(bool)
        valid_water = valid_water & (~mask_tierra)

    if water_mask is not None:
        valid_water = valid_water & np.asarray(water_mask, dtype=bool)

    if not np.any(valid_water):
        return []

    fai_8a = calcular_fai(r, n8a, s16, lambda_nir_nm=LAMBDA_NIR_NM)
    nir_8a_red = n8a - r

    fai_8a_water = fai_8a[valid_water]
    fai_8a_water = fai_8a_water[np.isfinite(fai_8a_water)]
    if fai_8a_water.size == 0:
        return []

    fai_8a_bg = float(np.median(fai_8a_water))
    if not np.isfinite(fai_8a_bg):
        return []

    fai_8a_rel = fai_8a - fai_8a_bg
    candidates = (
        valid_water
        & np.isfinite(fai_8a_rel)
        & np.isfinite(nir_8a_red)
        & (fai_8a_rel > UMBRAL_FAI_REL)
        & (nir_8a_red > MIN_NIR_RED_REL)
        & ((n8a - s16) > MIN_NIR_SWIR16_DIFF)
    )
    if g is not None:
        candidates = candidates & (n8a > MIN_NIR_GREEN_RATIO * g)

    fai_08_rel: np.ndarray | None = None
    if n08 is not None:
        fai_08 = calcular_fai(r, n08, s16, lambda_nir_nm=LAMBDA_NIR08_NM)
        fai_08_water = fai_08[valid_water]
        fai_08_water = fai_08_water[np.isfinite(fai_08_water)]
        if fai_08_water.size == 0:
            return []
        fai_08_bg = float(np.median(fai_08_water))
        if not np.isfinite(fai_08_bg):
            return []
        fai_08_rel = fai_08 - fai_08_bg
        nir_08_red = n08 - r
        candidates = (
            candidates
            & np.isfinite(fai_08_rel)
            & (fai_08_rel > UMBRAL_FAI_08_REL)
            & (np.abs(fai_8a_rel - fai_08_rel) < MAX_FAI_PARALLAX_DIFF)
            & (n08 > MIN_NIR_PARALLAX_RATIO * n8a)
            & (n8a > MIN_NIR_PARALLAX_RATIO * n08)
            & (nir_08_red > MIN_NIR_RED_REL)
        )

    if re2 is not None:
        candidates = candidates & ((re2 - r) > MIN_REDEDGE_JUMP)
    if re3 is not None and re1 is not None:
        candidates = candidates & ((re3 - re1) > MIN_REDEDGE_JUMP)
    if s22 is not None:
        candidates = candidates & (s22 <= (s16 + MAX_SWIR22_EXCESS))

    if not np.any(candidates):
        return []

    labeled, num_features = label(candidates, structure=_STRUCTURE_8)
    if num_features == 0:
        return []

    balsas: list[BalsaDetectada] = []
    raft_idx = 0
    slices = find_objects(labeled)

    for comp_id, slc in enumerate(slices, start=1):
        if slc is None:
            continue
        sub_mask = labeled[slc] == comp_id
        px_count = int(np.sum(sub_mask))
        if px_count < MIN_CLUSTER_PIXELS:
            continue

        comp_fai_max = float(np.nanmax(fai_8a_rel[slc][sub_mask]))
        comp_nir_red_max = float(np.nanmax(nir_8a_red[slc][sub_mask]))
        if not (np.isfinite(comp_fai_max) and np.isfinite(comp_nir_red_max)):
            continue
        if comp_fai_max < MIN_FAI_PICO_BALSA or comp_nir_red_max < MIN_NIR_RED_PICO_BALSA:
            continue
        if fai_08_rel is not None:
            comp_fai_08_max = float(np.nanmax(fai_08_rel[slc][sub_mask]))
            if not np.isfinite(comp_fai_08_max) or comp_fai_08_max < MIN_FAI_08_PICO_BALSA:
                continue

        sub_transform = transform @ Affine.translation(slc[1].start, slc[0].start)
        geom_parts = [
            shape(geom_dict)
            for geom_dict, val in shapes(sub_mask.astype(np.uint8), mask=sub_mask, transform=sub_transform)
            if val == 1
        ]
        if not geom_parts:
            continue

        merged_geom = unary_union(geom_parts)
        if not merged_geom.is_valid:
            merged_geom = merged_geom.buffer(0)

        geom_utm = _transform_geom(merged_geom, to_utm) if to_utm is not None else merged_geom
        geom_wgs = _transform_geom(merged_geom, to_wgs) if to_wgs is not None else merged_geom

        if geom_wgs.geom_type == "MultiPolygon":
            poly_wgs = max(geom_wgs.geoms, key=lambda p: p.area)
        elif isinstance(geom_wgs, Polygon):
            poly_wgs = geom_wgs
        else:
            continue

        area_m2 = float(geom_utm.area)
        if not np.isfinite(area_m2) or area_m2 <= 0.0:
            continue

        centroid = poly_wgs.centroid
        if not (np.isfinite(centroid.y) and np.isfinite(centroid.x)):
            continue

        # Capture real pixel coordinates for Lagrangian particle sampling
        sub_rows, sub_cols = np.where(sub_mask)
        xs_u, ys_u = rasterio.transform.xy(transform, sub_rows + slc[0].start, sub_cols + slc[1].start)
        if to_wgs is not None:
            lons_px, lats_px = to_wgs.transform(np.asarray(xs_u), np.asarray(ys_u))
        else:
            lons_px, lats_px = np.asarray(xs_u), np.asarray(ys_u)

        raft_idx += 1
        balsas.append(
            BalsaDetectada(
                raft_id=f"{id_prefix}_{raft_idx}",
                polygon_wgs84=poly_wgs,
                centroid_lat=float(centroid.y),
                centroid_lon=float(centroid.x),
                area_m2=round(area_m2, 1),
                fai_max=round(comp_fai_max, 5),
                nir_red_max=round(comp_nir_red_max, 5),
                pixel_count=px_count,
                lons_px=tuple(float(x) for x in lons_px[:200]),
                lats_px=tuple(float(y) for y in lats_px[:200]),
            )
        )

    balsas.sort(key=lambda item: item.area_m2, reverse=True)
    return balsas[:150]


def deduplicar_balsas_entre_tiles(balsas_raw: list[BalsaDetectada]) -> list[BalsaDetectada]:
    """Remove duplicate detections in overlapping strips between neighboring MGRS tiles."""
    ordered = sorted(balsas_raw, key=lambda item: item.area_m2, reverse=True)
    limpias: list[BalsaDetectada] = []
    for b in ordered:
        solapa = False
        for existente in limpias:
            if (
                abs(b.centroid_lat - existente.centroid_lat) < 0.015
                and abs(b.centroid_lon - existente.centroid_lon) < 0.015
            ):
                if b.polygon_wgs84.buffer(0.001).intersects(existente.polygon_wgs84):
                    solapa = True
                    break
        if not solapa:
            limpias.append(b)

    return [
        replace(b, raft_id=f"balsa_{idx:02d}")
        for idx, b in enumerate(limpias, start=1)
    ]


def _find_asset(assets: dict[str, Any], logical_name: str) -> Any | None:
    for key in _ASSET_ALIASES[logical_name]:
        if key in assets:
            return assets[key]
    return None


_GDAL_ENV_OPTS: dict[str, str] = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.TIF,.jp2",
    "GDAL_HTTP_TIMEOUT": "20",
    "GDAL_HTTP_MAX_RETRY": "2",
    "GDAL_HTTP_RETRY_DELAY": "1",
}


def _leer_banda_alineada(
    href: str,
    dst_shape: tuple[int, int],
    dst_transform: Any,
    dst_crs: Any,
    resampling: Resampling,
) -> np.ndarray:
    """Read a COG band window aligned onto the 20 m reference grid, using overviews when CRS matches."""
    with rasterio.Env(**_GDAL_ENV_OPTS):
        with rasterio.open(href) as src:
            west_s, south_s, east_s, north_s = rasterio.transform.array_bounds(
                dst_shape[0], dst_shape[1], dst_transform
            )
            if src.crs == dst_crs:
                win = from_bounds(west_s, south_s, east_s, north_s, src.transform)
                return src.read(
                    1,
                    window=win,
                    out_shape=dst_shape,
                    resampling=resampling,
                    boundless=True,
                    fill_value=0,
                )

            west_s, south_s, east_s, north_s = transform_bounds(
                dst_crs, src.crs, west_s, south_s, east_s, north_s
            )
            win = from_bounds(west_s, south_s, east_s, north_s, src.transform)
            col0 = max(0, math.floor(win.col_off) - 2)
            row0 = max(0, math.floor(win.row_off) - 2)
            col1 = min(src.width, math.ceil(win.col_off + win.width) + 2)
            row1 = min(src.height, math.ceil(win.row_off + win.height) + 2)
            win_pad = Window(col0, row0, max(1, col1 - col0), max(1, row1 - row0))

            src_data = src.read(1, window=win_pad)
            src_transform = src.window_transform(win_pad)

            dst_data = np.zeros(dst_shape, dtype=src_data.dtype)
            reproject(
                source=src_data,
                destination=dst_data,
                src_transform=src_transform,
                src_crs=src.crs,
                dst_transform=dst_transform,
                dst_crs=dst_crs,
                resampling=resampling,
            )
            return dst_data


class SatelliteIngestor:
    """Queries Sentinel-2 L2A STAC catalogs with Earth Search -> Planetary Computer fallback."""

    def resolve_date_window(
        self,
        date_range: DateRange | None,
        now_utc: datetime | None = None,
    ) -> tuple[date, date]:
        """Return inclusive UTC (start_date, end_date); defaults to [today - 7d, today]."""
        if date_range is not None:
            return (date_range.start_date, date_range.end_date)
        ref = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
        end_d = ref.date()
        return (end_d - timedelta(days=settings.default_realtime_days), end_d)

    def search_scenes(
        self,
        bbox: tuple[float, float, float, float],
        date_range: DateRange | None = None,
        now_utc: datetime | None = None,
        max_cloud_cover: float | None = None,
    ) -> tuple[list[Any], str]:
        """Search Sentinel-2 L2A items in UTC across Earth Search, falling back to Planetary Computer."""
        start_d, end_d = self.resolve_date_window(date_range, now_utc=now_utc)
        dt_str = f"{start_d.isoformat()}T00:00:00Z/{end_d.isoformat()}T23:59:59Z"
        cloud_limit = settings.max_cloud_cover_pct if max_cloud_cover is None else max_cloud_cover

        catalogs = [
            ("earth-search", settings.stac_earth_search_url, None),
            ("planetary-computer", settings.stac_planetary_computer_url, planetary_computer.sign_inplace),
        ]

        last_error: Exception | None = None
        for name, url, modifier in catalogs:
            try:
                client = Client.open(url, modifier=modifier) if modifier is not None else Client.open(url)
                search = client.search(
                    collections=[settings.stac_collection],
                    bbox=list(bbox),
                    datetime=dt_str,
                    query={"eo:cloud_cover": {"lt": cloud_limit}},
                )
                items = list(search.items())
                if items:
                    return items, name
            except Exception as exc:  # pragma: no cover - logged fallback path
                logger.warning("STAC catalog '%s' failed: %s", name, exc)
                last_error = exc

        if last_error is not None:
            return [], "none"
        return [], "none"

    def select_best_pass(
        self,
        items: list[Any],
        aoi_bbox: tuple[float, float, float, float],
        ref_utc: datetime | None = None,
    ) -> tuple[list[Any], datetime]:
        """Group tiles by UTC date, deduplicate per MGRS tile, and select best (AOI coverage, -cloud)."""
        fallback_dt = ref_utc.astimezone(timezone.utc) if ref_utc is not None else datetime.now(timezone.utc)
        aoi_poly = box(*aoi_bbox)
        aoi_area = max(aoi_poly.area, 1e-12)

        by_date: dict[date, list[Any]] = defaultdict(list)
        for item in items:
            dt = item.datetime.astimezone(timezone.utc) if item.datetime else fallback_dt
            by_date[dt.date()].append(item)

        best_score: tuple[float, float, date] | None = None
        best_tiles: list[Any] = []
        best_dt: datetime = fallback_dt

        for d_key, group in by_date.items():
            unicos: dict[str, Any] = {}
            for it in group:
                props = getattr(it, "properties", None) or {}
                tile_id = props.get("grid:code") or (it.id.split("_")[1] if "_" in it.id else it.id)
                nubes = float(props.get("eo:cloud_cover", 100.0))
                if tile_id not in unicos or nubes < float((unicos[tile_id].properties or {}).get("eo:cloud_cover", 100.0)):
                    unicos[tile_id] = it
            tiles = list(unicos.values())

            geoms = [shape(t.geometry) for t in tiles if getattr(t, "geometry", None)]
            if geoms:
                cobertura = unary_union(geoms).intersection(aoi_poly).area / aoi_area
            else:
                cobertura = 0.0
            nubes_prom = float(np.mean([float((t.properties or {}).get("eo:cloud_cover", 50.0)) for t in tiles]))
            score = (round(cobertura, 2), -nubes_prom, d_key)
            if best_score is None or score > best_score:
                best_score = score
                best_tiles = sorted(
                    tiles,
                    key=lambda it: float((it.properties or {}).get("eo:cloud_cover", 100.0)),
                )
                best_dt = (
                    best_tiles[0].datetime.astimezone(timezone.utc)
                    if best_tiles[0].datetime
                    else fallback_dt
                )

        return best_tiles, best_dt

    def detect_sargassum(
        self,
        aoi_bbox: tuple[float, float, float, float],
        date_range: DateRange | None = None,
        now_utc: datetime | None = None,
        land_wgs84: Any = None,
    ) -> SatelliteDetectionResult:
        """Select the best multi-tile pass and run full 11-band double-FAI + Red-Edge detection."""
        ref_utc = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
        items, catalog_used = self.search_scenes(aoi_bbox, date_range=date_range, now_utc=ref_utc)
        if not items:
            return SatelliteDetectionResult(
                scene_date_utc=ref_utc,
                tiles_used=[],
                catalog_used=catalog_used,
                balsas=[],
            )

        selected_items, scene_dt = self.select_best_pass(items, aoi_bbox, ref_utc=ref_utc)
        tiles_used: list[str] = []
        balsas_raw: list[BalsaDetectada] = []

        with rasterio.Env(**_GDAL_ENV_OPTS):
            for item in selected_items:
                assets = item.assets
                asset_blue = _find_asset(assets, "blue")
                asset_green = _find_asset(assets, "green")
                asset_red = _find_asset(assets, "red")
                asset_re1 = _find_asset(assets, "rededge1")
                asset_re2 = _find_asset(assets, "rededge2")
                asset_re3 = _find_asset(assets, "rededge3")
                asset_nir_08 = _find_asset(assets, "nir_08")
                asset_nir_8a = _find_asset(assets, "nir_8a")
                asset_swir16 = _find_asset(assets, "swir16")
                asset_swir22 = _find_asset(assets, "swir22")
                asset_scl = _find_asset(assets, "scl")
                if not (asset_red and asset_nir_8a and asset_swir16 and asset_scl):
                    continue

                # Use B8A (nir_8a, 20 m) as the reference grid.
                with rasterio.open(asset_nir_8a.href) as src:
                    crs_utm = src.crs
                    west_u, south_u, east_u, north_u = transform_bounds(CRS_WGS84, crs_utm, *aoi_bbox)
                    win = from_bounds(west_u, south_u, east_u, north_u, src.transform)
                    win = win.intersection(Window(0, 0, src.width, src.height)).round_offsets().round_lengths()
                    if win.width < 20 or win.height < 20:
                        continue
                    b8a_dn = src.read(1, window=win)
                    dst_transform = src.window_transform(win)
                    dst_shape = b8a_dn.shape

                logger.info("Processing tile %s (%dx%d px, %s)", item.id, dst_shape[1], dst_shape[0], crs_utm)

                with ThreadPoolExecutor(max_workers=10) as pool:
                    fut_red = pool.submit(
                        _leer_banda_alineada, asset_red.href, dst_shape, dst_transform, crs_utm, Resampling.average
                    )
                    fut_swir16 = pool.submit(
                        _leer_banda_alineada, asset_swir16.href, dst_shape, dst_transform, crs_utm, Resampling.nearest
                    )
                    fut_scl = pool.submit(
                        _leer_banda_alineada, asset_scl.href, dst_shape, dst_transform, crs_utm, Resampling.nearest
                    )
                    fut_blue = (
                        pool.submit(
                            _leer_banda_alineada, asset_blue.href, dst_shape, dst_transform, crs_utm, Resampling.average
                        )
                        if asset_blue is not None
                        else None
                    )
                    fut_green = (
                        pool.submit(
                            _leer_banda_alineada, asset_green.href, dst_shape, dst_transform, crs_utm, Resampling.average
                        )
                        if asset_green is not None
                        else None
                    )
                    fut_nir_08 = (
                        pool.submit(
                            _leer_banda_alineada, asset_nir_08.href, dst_shape, dst_transform, crs_utm, Resampling.average
                        )
                        if asset_nir_08 is not None
                        else None
                    )
                    fut_re1 = (
                        pool.submit(
                            _leer_banda_alineada, asset_re1.href, dst_shape, dst_transform, crs_utm, Resampling.nearest
                        )
                        if asset_re1 is not None
                        else None
                    )
                    fut_re2 = (
                        pool.submit(
                            _leer_banda_alineada, asset_re2.href, dst_shape, dst_transform, crs_utm, Resampling.nearest
                        )
                        if asset_re2 is not None
                        else None
                    )
                    fut_re3 = (
                        pool.submit(
                            _leer_banda_alineada, asset_re3.href, dst_shape, dst_transform, crs_utm, Resampling.nearest
                        )
                        if asset_re3 is not None
                        else None
                    )
                    fut_swir22 = (
                        pool.submit(
                            _leer_banda_alineada, asset_swir22.href, dst_shape, dst_transform, crs_utm, Resampling.nearest
                        )
                        if asset_swir22 is not None
                        else None
                    )

                    b04_dn = fut_red.result()
                    b11_dn = fut_swir16.result()
                    scl = fut_scl.result()
                    b02_dn = fut_blue.result() if fut_blue is not None else None
                    b03_dn = fut_green.result() if fut_green is not None else None
                    b08_dn = fut_nir_08.result() if fut_nir_08 is not None else None
                    b05_dn = fut_re1.result() if fut_re1 is not None else None
                    b06_dn = fut_re2.result() if fut_re2 is not None else None
                    b07_dn = fut_re3.result() if fut_re3 is not None else None
                    b12_dn = fut_swir22.result() if fut_swir22 is not None else None

                blue = _a_reflectancia(b02_dn, asset_blue, item) if b02_dn is not None else None
                green = _a_reflectancia(b03_dn, asset_green, item) if b03_dn is not None else None
                red = _a_reflectancia(b04_dn, asset_red, item)
                re1 = _a_reflectancia(b05_dn, asset_re1, item) if b05_dn is not None else None
                re2 = _a_reflectancia(b06_dn, asset_re2, item) if b06_dn is not None else None
                re3 = _a_reflectancia(b07_dn, asset_re3, item) if b07_dn is not None else None
                nir_08 = _a_reflectancia(b08_dn, asset_nir_08, item) if b08_dn is not None else None
                nir_8a = _a_reflectancia(b8a_dn, asset_nir_8a, item)
                swir16 = _a_reflectancia(b11_dn, asset_swir16, item)
                swir22 = _a_reflectancia(b12_dn, asset_swir22, item) if b12_dn is not None else None

                tile_balsas = detectar_balsas_fai(
                    red=red,
                    nir=nir_8a,
                    swir=swir16,
                    scl=scl,
                    transform=dst_transform,
                    crs=crs_utm,
                    id_prefix=f"raft_{item.id}",
                    blue=blue,
                    green=green,
                    land_wgs84=land_wgs84,
                    nir_08=nir_08,
                    rededge1=re1,
                    rededge2=re2,
                    rededge3=re3,
                    swir22=swir22,
                )
                tiles_used.append(item.id)
                balsas_raw.extend(tile_balsas)
                del red, nir_8a, nir_08, swir16, swir22, blue, green, re1, re2, re3
                gc.collect()

        balsas = deduplicar_balsas_entre_tiles(balsas_raw)[:MAX_BALSAS_SIMULAR]
        return SatelliteDetectionResult(
            scene_date_utc=scene_dt,
            tiles_used=tiles_used,
            catalog_used=catalog_used,
            balsas=balsas,
        )
