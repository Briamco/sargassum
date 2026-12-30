"""Unit tests for Sentinel-2 L2A STAC search and FAI hysteresis detector (Ticket 4)."""

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from rasterio.transform import from_origin

from app.config import (
    LAMBDA_NIR_NM,
    LAMBDA_RED_NM,
    LAMBDA_SWIR_NM,
)
from app.core.satellite import (
    SatelliteIngestor,
    calcular_fai,
    detectar_balsas_fai,
)

_RATIO = (LAMBDA_NIR_NM - LAMBDA_RED_NM) / (LAMBDA_SWIR_NM - LAMBDA_RED_NM)
_TRANSFORM = from_origin(560000.0, 2050000.0, 20.0, 20.0)
_CRS = "EPSG:32619"


def _make_clean_ocean(h: int = 30, w: int = 30) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Create uniform clean ocean bands where baseline FAI == 0 and NIR - Red == 0."""
    red = np.full((h, w), 0.02, dtype=np.float32)
    nir = np.full((h, w), 0.02, dtype=np.float32)
    swir = np.full((h, w), 0.02, dtype=np.float32)
    scl = np.full((h, w), 6, dtype=np.uint8)  # 6 = Water in Sentinel-2 SCL
    return red, nir, swir, scl


def _set_fai_and_nir_red(
    red: np.ndarray,
    nir: np.ndarray,
    swir: np.ndarray,
    slc: tuple[slice | int, slice | int],
    target_fai: float,
    target_nir_red: float,
) -> None:
    """Set Red, NIR, SWIR so exact FAI and (NIR - Red) match targets."""
    # Choose red = 0.02, nir = 0.02 + target_nir_red.
    # FAI = (nir - red) - (swir - red) * _RATIO  =>  swir = red + ((nir - red) - target_fai) / _RATIO
    r_val = 0.02
    n_val = r_val + target_nir_red
    s_val = r_val + (target_nir_red - target_fai) / _RATIO
    red[slc] = r_val
    nir[slc] = n_val
    swir[slc] = s_val


def test_fai_hysteresis_rejects_flat_cloud_halo() -> None:
    red, nir, swir, scl = _make_clean_ocean()
    # 10-pixel flat patch with FAI_rel = 0.045 (above 0.035 edge threshold, below 0.065 peak!)
    _set_fai_and_nir_red(red, nir, swir, (slice(5, 7), slice(5, 10)), target_fai=0.045, target_nir_red=0.040)

    balsas = detectar_balsas_fai(red, nir, swir, scl, transform=_TRANSFORM, crs=_CRS)
    assert len(balsas) == 0


def test_fai_hysteresis_keeps_real_raft_with_edges() -> None:
    red, nir, swir, scl = _make_clean_ocean()
    # Outer edge ring (4x4 = 16 px = 6,400 m² at 20m resolution) with FAI=0.040, NIR-Red=0.025
    _set_fai_and_nir_red(red, nir, swir, (slice(10, 14), slice(10, 14)), target_fai=0.040, target_nir_red=0.025)
    # Inner core (2x2 = 4 px) with strong peak FAI=0.12, NIR-Red=0.09
    _set_fai_and_nir_red(red, nir, swir, (slice(11, 13), slice(11, 13)), target_fai=0.120, target_nir_red=0.090)

    balsas = detectar_balsas_fai(red, nir, swir, scl, transform=_TRANSFORM, crs=_CRS)
    assert len(balsas) == 1
    balsa = balsas[0]
    assert balsa.pixel_count == 16
    assert balsa.area_m2 == pytest.approx(16 * 400.0, rel=0.05)
    assert balsa.fai_max >= 0.065
    assert balsa.nir_red_max >= 0.055
    assert balsa.polygon_wgs84.is_valid


def test_fai_hysteresis_rejects_tiny_cluster_under_4_pixels() -> None:
    red, nir, swir, scl = _make_clean_ocean()
    # Only 3 pixels even with very high FAI must be rejected
    _set_fai_and_nir_red(red, nir, swir, (slice(5, 6), slice(5, 8)), target_fai=0.15, target_nir_red=0.12)

    balsas = detectar_balsas_fai(red, nir, swir, scl, transform=_TRANSFORM, crs=_CRS)
    assert len(balsas) == 0


def test_all_cloud_tile_produces_zero_rafts_without_nan() -> None:
    red, nir, swir, scl = _make_clean_ocean()
    scl[:, :] = 9  # 9 = Cloud high probability
    red[2, 2] = np.nan
    nir[3, 3] = np.nan

    fai = calcular_fai(red, nir, swir)
    assert fai.shape == red.shape

    balsas = detectar_balsas_fai(red, nir, swir, scl, transform=_TRANSFORM, crs=_CRS)
    assert balsas == []


def test_stac_default_window_is_7_days_utc_and_fallback_to_planetary_computer() -> None:
    ingestor = SatelliteIngestor()
    ref_utc = datetime(2026, 7, 20, 14, 0, tzinfo=timezone.utc)
    start_d, end_d = ingestor.resolve_date_window(None, now_utc=ref_utc)
    assert (start_d, end_d) == (date(2026, 7, 13), date(2026, 7, 20))

    fake_item = MagicMock()
    fake_item.id = "S2B_19QEA_20260718_0_L2A"
    fake_item.datetime = datetime(2026, 7, 18, 15, 17, 50, tzinfo=timezone.utc)
    fake_item.properties = {"eo:cloud_cover": 12.5, "s2:mgrs_tile": "19QEA"}

    earth_client = MagicMock()
    earth_client.search.side_effect = RuntimeError("Earth Search timeout")

    pc_search = MagicMock()
    pc_search.items.return_value = [fake_item]
    pc_client = MagicMock()
    pc_client.search.return_value = pc_search

    def fake_open(url: str, modifier=None):
        if "earth-search" in url:
            return earth_client
        assert modifier is not None  # Planetary Computer must pass sign_inplace modifier
        return pc_client

    with patch("app.core.satellite.Client.open", side_effect=fake_open):
        items, catalog_used = ingestor.search_scenes(
            bbox=(-68.5, 18.3, -68.0, 18.7),
            date_range=None,
            now_utc=ref_utc,
        )

    assert catalog_used == "planetary-computer"
    assert len(items) == 1
    assert items[0].id == "S2B_19QEA_20260718_0_L2A"
    kwargs = pc_client.search.call_args.kwargs
    assert kwargs["datetime"] == "2026-07-13T00:00:00Z/2026-07-20T23:59:59Z"


def test_reflectance_baseline_04_offset_and_zero_nodata() -> None:
    from app.core.satellite import _a_reflectancia

    dn = np.array([[0, 1500, 3000]], dtype=np.uint16)

    # Fallback to processing_baseline >= 4.0 (-1000 DN offset)
    asset_no_rb = MagicMock()
    asset_no_rb.extra_fields = {}
    item_pb4 = MagicMock()
    item_pb4.properties = {"s2:processing_baseline": "04.00"}

    refl = _a_reflectancia(dn, asset_no_rb, item_pb4)
    assert np.isnan(refl[0, 0])
    assert refl[0, 1] == pytest.approx(0.05, abs=1e-5)
    assert refl[0, 2] == pytest.approx(0.20, abs=1e-5)

    # Explicit raster:bands scale & offset (Earth Search format: offset = -0.1, scale = 0.0001)
    asset_rb = MagicMock()
    asset_rb.extra_fields = {"raster:bands": [{"scale": 0.0001, "offset": -0.1}]}
    refl_rb = _a_reflectancia(dn, asset_rb, item_pb4)
    assert np.isnan(refl_rb[0, 0])
    assert refl_rb[0, 1] == pytest.approx(0.05, abs=1e-5)
    assert refl_rb[0, 2] == pytest.approx(0.20, abs=1e-5)


def test_spectral_filters_reject_high_blue_swir_and_non_chlorophyll() -> None:
    red, nir, swir, scl = _make_clean_ocean(h=60, w=60)
    blue = np.full((60, 60), 0.03, dtype=np.float32)
    green = np.full((60, 60), 0.03, dtype=np.float32)

    # Raft 1 (10..14, 10..14): valid strong raft, low blue/swir, nir > 0.85 * green
    _set_fai_and_nir_red(red, nir, swir, (slice(10, 14), slice(10, 14)), target_fai=0.040, target_nir_red=0.035)
    _set_fai_and_nir_red(red, nir, swir, (slice(11, 13), slice(11, 13)), target_fai=0.100, target_nir_red=0.080)
    swir[10:14, 10:14] = np.clip(swir[10:14, 10:14], 0.01, 0.06)

    # Raft 2 (35..39, 10..14): high blue (> 0.085) glint -> rejected (gap > 10 px from Raft 1)
    _set_fai_and_nir_red(red, nir, swir, (slice(35, 39), slice(10, 14)), target_fai=0.040, target_nir_red=0.035)
    _set_fai_and_nir_red(red, nir, swir, (slice(36, 38), slice(11, 13)), target_fai=0.100, target_nir_red=0.080)
    blue[35:39, 10:14] = 0.15

    # Raft 3 (10..14, 35..39): non-chlorophyll (nir <= 0.85 * green) -> rejected
    _set_fai_and_nir_red(red, nir, swir, (slice(10, 14), slice(35, 39)), target_fai=0.040, target_nir_red=0.035)
    _set_fai_and_nir_red(red, nir, swir, (slice(11, 13), slice(36, 38)), target_fai=0.100, target_nir_red=0.080)
    green[10:14, 35:39] = 0.15

    # Raft 4 (42..46, 35..39): adjacent to a cloud patch within 10 px -> rejected by 200 m cloud dilation
    _set_fai_and_nir_red(red, nir, swir, (slice(42, 46), slice(35, 39)), target_fai=0.040, target_nir_red=0.035)
    _set_fai_and_nir_red(red, nir, swir, (slice(43, 45), slice(36, 38)), target_fai=0.100, target_nir_red=0.080)
    scl[48:50, 35:39] = 9  # Cloud bank 2 px south of raft 4 (< 10 px dilation)

    balsas = detectar_balsas_fai(
        red, nir, swir, scl,
        transform=_TRANSFORM, crs=_CRS,
        blue=blue, green=green,
    )
    assert len(balsas) == 1
    assert balsas[0].lons_px is not None and len(balsas[0].lons_px) == balsas[0].pixel_count


def test_coastal_land_buffer_excludes_nearshore_false_positives() -> None:
    from shapely.geometry import box as sbox
    from pyproj import Transformer

    red, nir, swir, scl = _make_clean_ocean(h=100, w=100)
    # Nearshore raft at row 5..9, col 5..9 (~100 m east of land edge)
    _set_fai_and_nir_red(red, nir, swir, (slice(5, 9), slice(5, 9)), target_fai=0.100, target_nir_red=0.080)
    # Offshore raft at row 5..9, col 70..74 (~1400 m east of land edge)
    _set_fai_and_nir_red(red, nir, swir, (slice(5, 9), slice(70, 74)), target_fai=0.100, target_nir_red=0.080)

    # Land polygon covering west side up to col 0 (x=560000) in WGS84
    to_wgs = Transformer.from_crs(_CRS, "EPSG:4326", always_xy=True)
    x0, y0 = to_wgs.transform(559000.0, 2048000.0)
    x1, y1 = to_wgs.transform(560000.0, 2050000.0)
    land_wgs = sbox(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    balsas = detectar_balsas_fai(
        red, nir, swir, scl,
        transform=_TRANSFORM, crs=_CRS,
        land_wgs84=land_wgs,
    )
    assert len(balsas) == 1
    assert balsas[0].centroid_lon > x1  # Only offshore raft survives 600 m buffer


def test_deduplicar_balsas_entre_tiles_removes_mgrs_overlap() -> None:
    from shapely.geometry import Point
    from app.core.satellite import deduplicar_balsas_entre_tiles
    from app.core.simulator import BalsaDetectada

    big = BalsaDetectada(
        raft_id="t1_1", polygon_wgs84=Point(-68.30, 18.50).buffer(0.001),
        centroid_lat=18.50, centroid_lon=-68.30, area_m2=10_000.0,
        fai_max=0.11, nir_red_max=0.08, pixel_count=25,
    )
    dup_small = BalsaDetectada(
        raft_id="t2_1", polygon_wgs84=Point(-68.3002, 18.5001).buffer(0.0007),
        centroid_lat=18.5001, centroid_lon=-68.3002, area_m2=6_000.0,
        fai_max=0.10, nir_red_max=0.07, pixel_count=15,
    )
    far = BalsaDetectada(
        raft_id="t2_2", polygon_wgs84=Point(-68.10, 18.70).buffer(0.0007),
        centroid_lat=18.70, centroid_lon=-68.10, area_m2=4_000.0,
        fai_max=0.09, nir_red_max=0.06, pixel_count=10,
    )

    out = deduplicar_balsas_entre_tiles([dup_small, far, big])
    assert len(out) == 2
    assert out[0].area_m2 == 10_000.0
    assert out[1].area_m2 == 4_000.0
    assert out[0].raft_id == "balsa_01"
    assert out[1].raft_id == "balsa_02"


def test_search_selects_highest_aoi_coverage_date_not_just_latest() -> None:
    from shapely.geometry import box as sbox, mapping

    aoi = (-68.5, 18.3, -68.0, 18.7)

    # Newer date (2026-07-20) only covers 15% of AOI
    item_new_partial = MagicMock()
    item_new_partial.id = "S2B_19QEA_20260720_0_L2A"
    item_new_partial.datetime = datetime(2026, 7, 20, 15, 17, tzinfo=timezone.utc)
    item_new_partial.properties = {"eo:cloud_cover": 5.0, "grid:code": "MGRS-19QEA"}
    item_new_partial.geometry = mapping(sbox(-68.5, 18.3, -68.42, 18.7))

    # Earlier date (2026-07-18) covers 100% of AOI
    item_full = MagicMock()
    item_full.id = "S2B_19QEA_20260718_0_L2A"
    item_full.datetime = datetime(2026, 7, 18, 15, 17, tzinfo=timezone.utc)
    item_full.properties = {"eo:cloud_cover": 15.0, "grid:code": "MGRS-19QEA"}
    item_full.geometry = mapping(sbox(-68.55, 18.25, -67.95, 18.75))

    ingestor = SatelliteIngestor()
    selected, dt_selected = ingestor.select_best_pass([item_new_partial, item_full], aoi)
    assert dt_selected.date() == date(2026, 7, 18)
    assert len(selected) == 1
    assert selected[0].id == "S2B_19QEA_20260718_0_L2A"


def test_detectar_balsas_fai_preserves_native_projected_crs_outside_utm19n() -> None:
    # Malaga, Spain native Sentinel-2 UTM zone 30N (EPSG:32630)
    red, nir, swir, scl = _make_clean_ocean(h=30, w=30)
    _set_fai_and_nir_red(red, nir, swir, (slice(10, 14), slice(10, 14)), target_fai=0.040, target_nir_red=0.025)
    _set_fai_and_nir_red(red, nir, swir, (slice(11, 13), slice(11, 13)), target_fai=0.120, target_nir_red=0.090)
    spain_transform = from_origin(373000.0, 4065000.0, 20.0, 20.0)

    balsas = detectar_balsas_fai(red, nir, swir, scl, transform=spain_transform, crs="EPSG:32630")
    assert len(balsas) == 1
    # 16 pixels at 20 m x 20 m = exactly 6,400 m² in native UTM 30N (would be badly distorted in UTM 19N!)
    assert balsas[0].area_m2 == pytest.approx(16 * 400.0, rel=0.01)
    assert -5.0 < balsas[0].centroid_lon < -4.0
    assert 36.0 < balsas[0].centroid_lat < 37.5


def _make_11band_clean_ocean(h: int = 50, w: int = 50) -> dict[str, np.ndarray]:
    """Create a uniform clean 11-band Sentinel-2 L2A ocean tile."""
    return {
        "blue": np.full((h, w), 0.030, dtype=np.float32),
        "green": np.full((h, w), 0.025, dtype=np.float32),
        "red": np.full((h, w), 0.020, dtype=np.float32),
        "rededge1": np.full((h, w), 0.020, dtype=np.float32),
        "rededge2": np.full((h, w), 0.020, dtype=np.float32),
        "rededge3": np.full((h, w), 0.020, dtype=np.float32),
        "nir_08": np.full((h, w), 0.020, dtype=np.float32),
        "nir_8a": np.full((h, w), 0.020, dtype=np.float32),
        "swir16": np.full((h, w), 0.020, dtype=np.float32),
        "swir22": np.full((h, w), 0.018, dtype=np.float32),
        "scl": np.full((h, w), 6, dtype=np.uint8),
    }


def _paint_valid_11band_raft(bands: dict[str, np.ndarray], row0: int, col0: int) -> None:
    """Paint a 4x4 valid sargassum raft passing all 11-band double-FAI + Red-Edge + SWIR checks."""
    outer = (slice(row0, row0 + 4), slice(col0, col0 + 4))
    core = (slice(row0 + 1, row0 + 3), slice(col0 + 1, col0 + 3))
    bands["blue"][outer] = 0.045
    bands["green"][outer] = 0.055
    bands["red"][outer] = 0.030
    bands["rededge1"][outer] = 0.040
    bands["rededge2"][outer] = 0.065
    bands["rededge3"][outer] = 0.075
    bands["nir_08"][outer] = 0.075
    bands["nir_8a"][outer] = 0.078
    bands["swir16"][outer] = 0.030
    bands["swir22"][outer] = 0.026

    bands["rededge2"][core] = 0.095
    bands["rededge3"][core] = 0.110
    bands["nir_08"][core] = 0.110
    bands["nir_8a"][core] = 0.115


def _detect_11band(bands: dict[str, np.ndarray]) -> list:
    return detectar_balsas_fai(
        red=bands["red"],
        nir=bands["nir_8a"],
        swir=bands["swir16"],
        scl=bands["scl"],
        transform=_TRANSFORM,
        crs=_CRS,
        blue=bands["blue"],
        green=bands["green"],
        nir_08=bands["nir_08"],
        rededge1=bands["rededge1"],
        rededge2=bands["rededge2"],
        rededge3=bands["rededge3"],
        swir22=bands["swir22"],
    )


def test_stac_asset_aliases_resolve_all_11_bands_both_catalogs() -> None:
    from app.core.satellite import _find_asset

    earth_search_assets = {
        "blue": "es-b02",
        "green": "es-b03",
        "red": "es-b04",
        "rededge1": "es-b05",
        "rededge2": "es-b06",
        "rededge3": "es-b07",
        "nir": "es-b08",
        "nir08": "es-b8a",
        "swir16": "es-b11",
        "swir22": "es-b12",
        "scl": "es-scl",
    }
    pc_assets = {
        "B02": "pc-b02",
        "B03": "pc-b03",
        "B04": "pc-b04",
        "B05": "pc-b05",
        "B06": "pc-b06",
        "B07": "pc-b07",
        "B08": "pc-b08",
        "B8A": "pc-b8a",
        "B11": "pc-b11",
        "B12": "pc-b12",
        "SCL": "pc-scl",
    }

    assert _find_asset(earth_search_assets, "nir_08") == "es-b08"
    assert _find_asset(earth_search_assets, "nir_8a") == "es-b8a"
    assert _find_asset(pc_assets, "nir_08") == "pc-b08"
    assert _find_asset(pc_assets, "nir_8a") == "pc-b8a"

    for logical in (
        "blue", "green", "red", "rededge1", "rededge2", "rededge3",
        "nir_08", "nir_8a", "swir16", "swir22", "scl",
    ):
        assert _find_asset(earth_search_assets, logical) is not None
        assert _find_asset(pc_assets, logical) is not None


def test_parallax_cloud_edge_rejected() -> None:
    # (a) High B8A with lagging/shifted B08 -> fails double-FAI parallax & ratio locks
    bands_b08 = _make_11band_clean_ocean()
    _paint_valid_11band_raft(bands_b08, 20, 20)
    bands_b08["nir_08"][20:24, 20:24] = 0.035
    assert _detect_11band(bands_b08) == []

    # (b) Aligned B8A+B08+Red-Edge but elevated/shifted B12 (swir22 > swir16 + 0.008, still <= 0.055)
    bands_b12_shift = _make_11band_clean_ocean()
    _paint_valid_11band_raft(bands_b12_shift, 20, 20)
    bands_b12_shift["swir22"][20:24, 20:24] = 0.045  # swir16=0.030 -> excess=0.015 > 0.008
    assert _detect_11band(bands_b12_shift) == []

    # (c) Bright B12 (> 0.055) triggers cloud mask + 10-px dilation knocking out neighboring patch
    bands_b12_cloud = _make_11band_clean_ocean()
    _paint_valid_11band_raft(bands_b12_cloud, 20, 20)
    bands_b12_cloud["swir22"][28:30, 20:24] = 0.065  # 5 px south (< 10 px dilation)
    assert _detect_11band(bands_b12_cloud) == []


def test_veil_without_red_edge_jump_rejected() -> None:
    # (a) Flat rededge2 - red <= 0.008
    bands_re2 = _make_11band_clean_ocean()
    _paint_valid_11band_raft(bands_re2, 20, 20)
    bands_re2["rededge2"][20:24, 20:24] = 0.036  # 0.036 - 0.030 = 0.006 <= 0.008
    assert _detect_11band(bands_re2) == []

    # (b) Flat rededge3 - rededge1 <= 0.008
    bands_re3 = _make_11band_clean_ocean()
    _paint_valid_11band_raft(bands_re3, 20, 20)
    bands_re3["rededge3"][20:24, 20:24] = 0.046  # 0.046 - 0.040 = 0.006 <= 0.008
    assert _detect_11band(bands_re3) == []


def test_thin_sargassum_filament_over_sunglint_passes() -> None:
    h, w = 50, 50
    bands = {
        "blue": np.full((h, w), 0.065, dtype=np.float32),
        "green": np.full((h, w), 0.060, dtype=np.float32),
        "red": np.full((h, w), 0.055, dtype=np.float32),
        "rededge1": np.full((h, w), 0.052, dtype=np.float32),
        "rededge2": np.full((h, w), 0.050, dtype=np.float32),
        "rededge3": np.full((h, w), 0.049, dtype=np.float32),
        "nir_08": np.full((h, w), 0.048, dtype=np.float32),
        "nir_8a": np.full((h, w), 0.047, dtype=np.float32),
        "swir16": np.full((h, w), 0.046, dtype=np.float32),
        "swir22": np.full((h, w), 0.042, dtype=np.float32),
        "scl": np.full((h, w), 6, dtype=np.uint8),
    }

    # Thin 2x4 = 8 px filament sitting over moderate sunglint:
    # edge pixels have nir_8a (0.088) < green (0.095), yet > 0.85 * green (0.08075).
    fil = (slice(20, 22), slice(20, 24))
    core = (slice(20, 22), slice(21, 23))
    bands["blue"][fil] = 0.072  # <= 0.085
    bands["green"][fil] = 0.095
    bands["red"][fil] = 0.062
    bands["rededge1"][fil] = 0.068
    bands["rededge2"][fil] = 0.082
    bands["rededge3"][fil] = 0.088
    bands["nir_08"][fil] = 0.084
    bands["nir_8a"][fil] = 0.088
    bands["swir16"][fil] = 0.055
    bands["swir22"][fil] = 0.046

    bands["green"][core] = 0.115
    bands["rededge1"][core] = 0.072
    bands["rededge2"][core] = 0.105
    bands["rededge3"][core] = 0.115
    bands["nir_08"][core] = 0.118
    bands["nir_8a"][core] = 0.125
    bands["swir22"][core] = 0.048

    balsas = _detect_11band(bands)
    assert len(balsas) == 1
    assert balsas[0].pixel_count == 8
    assert balsas[0].fai_max >= 0.065
    assert balsas[0].nir_red_max >= 0.050
