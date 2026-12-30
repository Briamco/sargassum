"""2D oceanographic surface drift field (current + wind + Stokes) with strict domain clamping."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import distance_transform_edt

from app.config import (
    ALPHA_VIENTO,
    GRAVITY_MS2,
    MAX_OCEAN_SPEED_MS,
    MAX_STOKES_SPEED_MS,
    MIN_WAVE_PERIOD_S,
    settings,
)


def calcular_deriva_stokes(
    hs_m: float,
    tp_s: float,
    wave_dir_from_deg: float = 90.0,
) -> tuple[float, float]:
    """Compute deep-water Stokes surface drift vector (u, v) in m/s.

    Returns (0.0, 0.0) for non-finite inputs, hs_m <= 0, or tp_s < MIN_WAVE_PERIOD_S.
    """
    if (
        not math.isfinite(hs_m)
        or not math.isfinite(tp_s)
        or not math.isfinite(wave_dir_from_deg)
        or hs_m <= 0.0
        or tp_s < MIN_WAVE_PERIOD_S
    ):
        return (0.0, 0.0)

    raw_speed = (math.pi**3 * (hs_m**2)) / (GRAVITY_MS2 * (tp_s**3))
    speed = min(MAX_STOKES_SPEED_MS, max(0.0, raw_speed))

    # Meteorological wave direction is where waves come FROM; drift goes TO (+180 deg).
    dir_to_rad = math.radians((wave_dir_from_deg + 180.0) % 360.0)
    u = speed * math.sin(dir_to_rad)
    v = speed * math.cos(dir_to_rad)
    return (float(u), float(v))


def _wind_speed_dir_to_uv(speed_ms: float, dir_from_deg: float) -> tuple[float, float]:
    if not math.isfinite(speed_ms) or not math.isfinite(dir_from_deg):
        return (0.0, 0.0)
    dir_to_rad = math.radians((dir_from_deg + 180.0) % 360.0)
    return (float(speed_ms * math.sin(dir_to_rad)), float(speed_ms * math.cos(dir_to_rad)))


class CampoOceanico2D:
    """Spatio-temporal 2D surface velocity field using non-extrapolating trilinear interpolation."""

    def __init__(
        self,
        times_hours: np.ndarray,
        lats: np.ndarray,
        lons: np.ndarray,
        u_curr: np.ndarray,
        v_curr: np.ndarray,
        u_wind: np.ndarray | None = None,
        v_wind: np.ndarray | None = None,
        u_stokes: np.ndarray | None = None,
        v_stokes: np.ndarray | None = None,
        source_label: str = "Malla 2D Open-Meteo (Corriente + Viento + Stokes)",
    ) -> None:
        self.times_hours = np.asarray(times_hours, dtype=np.float64)
        self.lats = np.asarray(lats, dtype=np.float64)
        self.lons = np.asarray(lons, dtype=np.float64)
        self.source_label = source_label

        # Ensure strictly ascending axes for RegularGridInterpolator.
        if self.times_hours.size < 2 or self.lats.size < 2 or self.lons.size < 2:
            raise ValueError("Grid axes (times_hours, lats, lons) must each have at least 2 entries")

        u_c = np.nan_to_num(np.asarray(u_curr, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
        v_c = np.nan_to_num(np.asarray(v_curr, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
        u_w = (
            np.nan_to_num(np.asarray(u_wind, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
            if u_wind is not None
            else np.zeros_like(u_c)
        )
        v_w = (
            np.nan_to_num(np.asarray(v_wind, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
            if v_wind is not None
            else np.zeros_like(v_c)
        )
        u_s = (
            np.nan_to_num(np.asarray(u_stokes, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
            if u_stokes is not None
            else np.zeros_like(u_c)
        )
        v_s = (
            np.nan_to_num(np.asarray(v_stokes, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
            if v_stokes is not None
            else np.zeros_like(v_c)
        )

        self.u_net = np.clip(u_c + ALPHA_VIENTO * u_w + u_s, -MAX_OCEAN_SPEED_MS, MAX_OCEAN_SPEED_MS)
        self.v_net = np.clip(v_c + ALPHA_VIENTO * v_w + v_s, -MAX_OCEAN_SPEED_MS, MAX_OCEAN_SPEED_MS)

        self._t_min, self._t_max = float(self.times_hours[0]), float(self.times_hours[-1])
        self._lat_min, self._lat_max = float(self.lats[0]), float(self.lats[-1])
        self._lon_min, self._lon_max = float(self.lons[0]), float(self.lons[-1])

        self._interp_u = RegularGridInterpolator(
            (self.times_hours, self.lats, self.lons),
            self.u_net,
            method="linear",
            bounds_error=False,
            fill_value=0.0,
        )
        self._interp_v = RegularGridInterpolator(
            (self.times_hours, self.lats, self.lons),
            self.v_net,
            method="linear",
            bounds_error=False,
            fill_value=0.0,
        )

    def en_dominio(self, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
        """Return boolean mask indicating coordinates strictly within the ocean grid."""
        lat_arr = np.asarray(lats, dtype=np.float64)
        lon_arr = np.asarray(lons, dtype=np.float64)
        return (
            np.isfinite(lat_arr)
            & np.isfinite(lon_arr)
            & (lat_arr >= self._lat_min)
            & (lat_arr <= self._lat_max)
            & (lon_arr >= self._lon_min)
            & (lon_arr <= self._lon_max)
        )

    def velocidad(self, t_hours: float, lat: float, lon: float) -> tuple[float, float]:
        """Interpolate clamped net surface velocity (u, v) in m/s at a single point."""
        u_arr, v_arr = self.velocidades(t_hours, np.array([lat]), np.array([lon]))
        return (float(u_arr[0]), float(v_arr[0]))

    def velocidades(
        self,
        t_hours: float,
        lats: np.ndarray,
        lons: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Vectorized interpolation with strict np.clip to the grid domain (zero extrapolation)."""
        lat_arr = np.nan_to_num(
            np.asarray(lats, dtype=np.float64), nan=self._lat_min, posinf=self._lat_max, neginf=self._lat_min
        )
        lon_arr = np.nan_to_num(
            np.asarray(lons, dtype=np.float64), nan=self._lon_min, posinf=self._lon_max, neginf=self._lon_min
        )
        t_clipped = float(np.clip(t_hours if math.isfinite(t_hours) else self._t_min, self._t_min, self._t_max))
        lat_clipped = np.clip(lat_arr, self._lat_min, self._lat_max)
        lon_clipped = np.clip(lon_arr, self._lon_min, self._lon_max)

        pts = np.column_stack([np.full(lat_clipped.shape, t_clipped), lat_clipped, lon_clipped])
        u = np.nan_to_num(self._interp_u(pts), nan=0.0, posinf=0.0, neginf=0.0)
        v = np.nan_to_num(self._interp_v(pts), nan=0.0, posinf=0.0, neginf=0.0)
        return (
            np.clip(u, -MAX_OCEAN_SPEED_MS, MAX_OCEAN_SPEED_MS),
            np.clip(v, -MAX_OCEAN_SPEED_MS, MAX_OCEAN_SPEED_MS),
        )

    @classmethod
    def from_uniform(
        cls,
        bbox: tuple[float, float, float, float],
        forecast_hours: int = 72,
        u_curr: float = -0.3,
        v_curr: float = 0.0,
        u_wind: float = 0.0,
        v_wind: float = 0.0,
        hs_m: float = 0.0,
        tp_s: float = 0.0,
        wave_dir_from_deg: float = 90.0,
        source_label: str = "Campo 2D Uniforme (Sintético)",
    ) -> "CampoOceanico2D":
        """Convenience factory for synthetic tests and offline demos."""
        min_lon, min_lat, max_lon, max_lat = bbox
        times = np.array([0.0, float(max(1, forecast_hours))], dtype=np.float64)
        lats = np.array([min_lat, max_lat], dtype=np.float64)
        lons = np.array([min_lon, max_lon], dtype=np.float64)
        shape = (len(times), len(lats), len(lons))
        u_s, v_s = calcular_deriva_stokes(hs_m, tp_s, wave_dir_from_deg)
        return cls(
            times_hours=times,
            lats=lats,
            lons=lons,
            u_curr=np.full(shape, u_curr, dtype=np.float64),
            v_curr=np.full(shape, v_curr, dtype=np.float64),
            u_wind=np.full(shape, u_wind, dtype=np.float64),
            v_wind=np.full(shape, v_wind, dtype=np.float64),
            u_stokes=np.full(shape, u_s, dtype=np.float64),
            v_stokes=np.full(shape, v_s, dtype=np.float64),
            source_label=source_label,
        )


def _rellenar_nans_espaciales(arr_3d: np.ndarray) -> np.ndarray:
    """Fill land NaN cells from the nearest valid ocean node using Euclidean distance transform."""
    out = np.asarray(arr_3d, dtype=np.float32).copy()
    for t in range(out.shape[0]):
        slice_2d = out[t]
        invalid = ~np.isfinite(slice_2d)
        if np.all(invalid):
            out[t] = 0.0
        elif np.any(invalid):
            _, indices = distance_transform_edt(invalid, return_indices=True)
            out[t] = slice_2d[tuple(indices)]
    return out


class OpenMeteoOceanClient:
    """Fetches 2D surface current, wind, and wave grids from Open-Meteo (with optional CMEMS hook)."""

    def __init__(self, timeout_s: float = 30.0) -> None:
        self.timeout_s = timeout_s

    def _try_fetch_cmems(
        self,
        aoi_bbox: tuple[float, float, float, float],
        start_utc: datetime,
        forecast_hours: int,
        lats: np.ndarray,
        lons: np.ndarray,
        n_times: int,
    ) -> tuple[np.ndarray, np.ndarray, str] | None:
        """Optional CMEMS integration hook when credentials and copernicusmarine are available."""
        if not (settings.cmems_username and settings.cmems_password):
            return None
        try:
            import copernicusmarine  # type: ignore[import-not-found]

            fecha_ini = start_utc.strftime("%Y-%m-%d")
            fecha_fin = (start_utc + timedelta(hours=forecast_hours + 24)).strftime("%Y-%m-%d")
            ds = copernicusmarine.open_dataset(
                dataset_id="cmems_mod_glo_phy-cur_anfc_0.083deg_PT6H-i",
                username=settings.cmems_username,
                password=settings.cmems_password,
                variables=["uo", "vo"],
                minimum_longitude=float(lons[0]),
                maximum_longitude=float(lons[-1]),
                minimum_latitude=float(lats[0]),
                maximum_latitude=float(lats[-1]),
                start_datetime=fecha_ini,
                end_datetime=fecha_fin,
                minimum_depth=0.49,
                maximum_depth=1.0,
            )
            base_day = start_utc.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
            ds_interp = ds.isel(depth=0).interp(
                latitude=lats,
                longitude=lons,
                time=[np.datetime64(base_day + timedelta(hours=h)) for h in range(n_times)],
                method="linear",
            )
            u_cmems = _rellenar_nans_espaciales(ds_interp["uo"].values.astype(np.float32))
            v_cmems = _rellenar_nans_espaciales(ds_interp["vo"].values.astype(np.float32))
            return u_cmems, v_cmems, "Copernicus Marine CMEMS 2D + Viento/Stokes"
        except Exception:
            return None

    def fetch_field(
        self,
        aoi_bbox: tuple[float, float, float, float],
        start_utc: datetime,
        forecast_hours: int = 72,
        grid_lat: int = 4,
        grid_lon: int = 5,
    ) -> CampoOceanico2D:
        """Fetch a 2D surface drift field in UTC covering aoi_bbox and forecast_hours (aligned to 00:00 UTC)."""
        ref_utc = start_utc.astimezone(timezone.utc)
        extra_days = max(2, int(math.ceil((forecast_hours + 24) / 24.0)))
        start_date_str = ref_utc.date().isoformat()
        end_date_str = (ref_utc.date() + timedelta(days=extra_days)).isoformat()

        min_lon, min_lat, max_lon, max_lat = aoi_bbox
        lats = np.linspace(min_lat, max_lat, max(2, grid_lat))
        lons = np.linspace(min_lon, max_lon, max(2, grid_lon))

        lat_list = [f"{lat:.3f}" for lat in lats for _ in lons]
        lon_list = [f"{lon:.3f}" for _ in lats for lon in lons]
        lat_param = ",".join(lat_list)
        lon_param = ",".join(lon_list)

        now_utc = datetime.now(timezone.utc)
        is_historical = (now_utc - ref_utc).days > 5
        wind_url = settings.open_meteo_archive_url if is_historical else settings.open_meteo_forecast_url

        with httpx.Client(timeout=self.timeout_s) as client:
            marine_resp = client.get(
                settings.open_meteo_marine_url,
                params={
                    "latitude": lat_param,
                    "longitude": lon_param,
                    "hourly": "ocean_current_velocity,ocean_current_direction,wave_height,wave_period,wave_direction",
                    "start_date": start_date_str,
                    "end_date": end_date_str,
                    "cell_selection": "sea",
                    "timezone": "UTC",
                },
            )
            marine_resp.raise_for_status()
            marine_payload = marine_resp.json()

            wind_resp = client.get(
                wind_url,
                params={
                    "latitude": lat_param,
                    "longitude": lon_param,
                    "hourly": "wind_speed_10m,wind_direction_10m",
                    "start_date": start_date_str,
                    "end_date": end_date_str,
                    "cell_selection": "sea",
                    "timezone": "UTC",
                    "wind_speed_unit": "ms",
                },
            )
            wind_resp.raise_for_status()
            wind_payload = wind_resp.json()

        marine_items = marine_payload if isinstance(marine_payload, list) else [marine_payload]
        wind_items = wind_payload if isinstance(wind_payload, list) else [wind_payload]

        n_times = min(
            len(marine_items[0].get("hourly", {}).get("ocean_current_velocity", [])),
            len(wind_items[0].get("hourly", {}).get("wind_speed_10m", [])),
        )
        if n_times < 2:
            return CampoOceanico2D.from_uniform(aoi_bbox, forecast_hours=forecast_hours)

        unidad_corr = marine_items[0].get("hourly_units", {}).get("ocean_current_velocity", "km/h")
        times_hours = np.arange(n_times, dtype=np.float64)
        ny, nx = len(lats), len(lons)
        u_curr = np.full((n_times, ny, nx), np.nan, dtype=np.float32)
        v_curr = np.full((n_times, ny, nx), np.nan, dtype=np.float32)
        u_wind = np.full((n_times, ny, nx), np.nan, dtype=np.float32)
        v_wind = np.full((n_times, ny, nx), np.nan, dtype=np.float32)
        u_stokes = np.full((n_times, ny, nx), np.nan, dtype=np.float32)
        v_stokes = np.full((n_times, ny, nx), np.nan, dtype=np.float32)

        for idx in range(ny * nx):
            iy, ix = divmod(idx, nx)
            m_hourly = marine_items[idx].get("hourly", {}) if idx < len(marine_items) else {}
            w_hourly = wind_items[idx].get("hourly", {}) if idx < len(wind_items) else {}

            c_spd = m_hourly.get("ocean_current_velocity", [])
            c_dir = m_hourly.get("ocean_current_direction", [])
            hs_arr = m_hourly.get("wave_height", [])
            tp_arr = m_hourly.get("wave_period", [])
            wdir_arr = m_hourly.get("wave_direction", [])
            ws_arr = w_hourly.get("wind_speed_10m", [])
            wd_arr = w_hourly.get("wind_direction_10m", [])

            for it in range(n_times):
                if it < len(c_spd) and it < len(c_dir) and c_spd[it] is not None and c_dir[it] is not None:
                    cs = float(c_spd[it])
                    cs_ms = cs / 3.6 if unidad_corr == "km/h" else cs
                    cd_rad = math.radians(float(c_dir[it]))
                    u_curr[it, iy, ix] = cs_ms * math.sin(cd_rad)
                    v_curr[it, iy, ix] = cs_ms * math.cos(cd_rad)

                if (
                    it < len(hs_arr)
                    and it < len(tp_arr)
                    and it < len(wdir_arr)
                    and hs_arr[it] is not None
                    and tp_arr[it] is not None
                    and wdir_arr[it] is not None
                ):
                    us, vs = calcular_deriva_stokes(float(hs_arr[it]), float(tp_arr[it]), float(wdir_arr[it]))
                    u_stokes[it, iy, ix] = us
                    v_stokes[it, iy, ix] = vs

                if it < len(ws_arr) and it < len(wd_arr) and ws_arr[it] is not None and wd_arr[it] is not None:
                    uw, vw = _wind_speed_dir_to_uv(float(ws_arr[it]), float(wd_arr[it]))
                    u_wind[it, iy, ix] = uw
                    v_wind[it, iy, ix] = vw

        u_curr = _rellenar_nans_espaciales(u_curr)
        v_curr = _rellenar_nans_espaciales(v_curr)
        u_wind = _rellenar_nans_espaciales(u_wind)
        v_wind = _rellenar_nans_espaciales(v_wind)
        u_stokes = _rellenar_nans_espaciales(u_stokes)
        v_stokes = _rellenar_nans_espaciales(v_stokes)

        source_label = "Malla 2D Open-Meteo (Corriente + Viento + Stokes)"
        cmems = self._try_fetch_cmems(aoi_bbox, ref_utc, forecast_hours, lats, lons, n_times)
        if cmems is not None:
            u_curr, v_curr, source_label = cmems

        return CampoOceanico2D(
            times_hours=times_hours,
            lats=lats,
            lons=lons,
            u_curr=u_curr,
            v_curr=v_curr,
            u_wind=u_wind,
            v_wind=v_wind,
            u_stokes=u_stokes,
            v_stokes=v_stokes,
            source_label=source_label,
        )
