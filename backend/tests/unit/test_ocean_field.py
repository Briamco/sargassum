"""Unit tests for 2D ocean field, Stokes drift, and strict clamping (Ticket 3)."""

import math

import numpy as np
import pytest

from app.config import ALPHA_VIENTO, MAX_OCEAN_SPEED_MS, MAX_STOKES_SPEED_MS
from app.core.ocean_field import CampoOceanico2D, calcular_deriva_stokes


def test_stokes_drift_physical_bounds() -> None:
    # Extreme wave height & short period must be capped at 0.35 m/s
    u, v = calcular_deriva_stokes(hs_m=10.0, tp_s=3.0, wave_dir_from_deg=90.0)
    speed = math.hypot(u, v)
    assert math.isfinite(u) and math.isfinite(v)
    assert speed <= MAX_STOKES_SPEED_MS + 1e-9
    assert speed == pytest.approx(MAX_STOKES_SPEED_MS, rel=1e-6)
    # Wave coming from East (90 deg) propagates West (u < 0, v ~ 0)
    assert u < 0.0
    assert abs(v) < 1e-6

    # Zero wave height or period < 1.5s returns (0.0, 0.0)
    assert calcular_deriva_stokes(hs_m=0.0, tp_s=8.0, wave_dir_from_deg=90.0) == (0.0, 0.0)
    assert calcular_deriva_stokes(hs_m=2.0, tp_s=1.0, wave_dir_from_deg=90.0) == (0.0, 0.0)
    assert calcular_deriva_stokes(hs_m=float("nan"), tp_s=8.0, wave_dir_from_deg=90.0) == (0.0, 0.0)


def test_no_extrapolation_overflow_outside_grid() -> None:
    times = np.array([0.0, 12.0, 24.0])
    lats = np.array([18.3, 18.6, 18.9])
    lons = np.array([-68.6, -68.3, -68.0])
    # Strong spatial gradient that would blow up if linearly extrapolated
    lat_grid, lon_grid = np.meshgrid(lats, lons, indexing="ij")
    base_u = -0.3 + 0.5 * (lon_grid + 68.3)
    base_v = 0.2 + 0.5 * (lat_grid - 18.6)
    u_curr = np.repeat(base_u[None, :, :], len(times), axis=0)
    v_curr = np.repeat(base_v[None, :, :], len(times), axis=0)

    campo = CampoOceanico2D(times_hours=times, lats=lats, lons=lons, u_curr=u_curr, v_curr=v_curr)

    for test_t, test_lat, test_lon in [
        (0.0, 10.0, -75.0),
        (999.0, 25.0, -60.0),
        (-50.0, 18.6, -68.3),
    ]:
        u, v = campo.velocidad(test_t, test_lat, test_lon)
        assert math.isfinite(u) and math.isfinite(v)
        assert -MAX_OCEAN_SPEED_MS <= u <= MAX_OCEAN_SPEED_MS
        assert -MAX_OCEAN_SPEED_MS <= v <= MAX_OCEAN_SPEED_MS

    assert not bool(campo.en_dominio(np.array([10.0]), np.array([-75.0]))[0])
    assert bool(campo.en_dominio(np.array([18.6]), np.array([-68.3]))[0])


def test_net_velocity_combines_current_wind_stokes() -> None:
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.6, 18.3, -68.0, 18.9),
        forecast_hours=24,
        u_curr=-0.20,
        v_curr=0.05,
        u_wind=-10.0,
        v_wind=0.0,
        hs_m=1.5,
        tp_s=8.0,
        wave_dir_from_deg=90.0,
    )
    u_stokes, v_stokes = calcular_deriva_stokes(1.5, 8.0, 90.0)
    u, v = campo.velocidad(6.0, 18.5, -68.3)
    assert u == pytest.approx(-0.20 + ALPHA_VIENTO * (-10.0) + u_stokes, abs=1e-6)
    assert v == pytest.approx(0.05 + ALPHA_VIENTO * 0.0 + v_stokes, abs=1e-6)


def test_spatial_nan_fill_uses_nearest_valid_sea_node() -> None:
    from app.core.ocean_field import _rellenar_nans_espaciales

    arr = np.array(
        [
            [[np.nan, -0.4, -0.2], [np.nan, -0.5, -0.3]],
            [[np.nan, np.nan, np.nan], [np.nan, np.nan, np.nan]],
        ],
        dtype=np.float32,
    )
    filled = _rellenar_nans_espaciales(arr)
    assert np.all(np.isfinite(filled))
    # Land nodes on left copy nearest ocean neighbor
    assert filled[0, 0, 0] == pytest.approx(-0.4)
    assert filled[0, 1, 0] == pytest.approx(-0.5)
    # All-NaN time slice safely fills with 0.0
    assert np.all(filled[1] == 0.0)
