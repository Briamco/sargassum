"""RK2 Lagrangian Monte Carlo drift simulator against a target coastal corridor."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from shapely.geometry import LineString, MultiPoint, MultiPolygon, Point, Polygon, mapping
from shapely.ops import nearest_points
from shapely.prepared import prep

from app.config import (
    ALERT_HIGH_MIN_TONS,
    ALERT_MEDIUM_MIN_TONS,
    BIOMASS_KG_PER_M2,
    DT_SECONDS,
    K_DIFUSION,
    LOCAL_TIMEZONE,
    MAX_BALSAS_SIMULAR,
    MIN_THREAT_PROB_PCT,
    NEAREST_RAFTS_PRIORITY_COUNT,
)
from app.core.geo import get_wgs84_to_utm, transform_geom, utm_epsg_for_lon_lat
from app.core.ocean_field import CampoOceanico2D

_METERS_PER_DEG_LAT = 110_574.0
_METERS_PER_DEG_LON_EQ = 111_320.0
_AST_TZ = ZoneInfo(LOCAL_TIMEZONE)


@dataclass(frozen=True)
class BalsaDetectada:
    """Detected sargassum raft polygon and spectral metrics."""

    raft_id: str
    polygon_wgs84: Polygon
    centroid_lat: float
    centroid_lon: float
    area_m2: float
    fai_max: float
    nir_red_max: float
    pixel_count: int
    lons_px: tuple[float, ...] | None = None
    lats_px: tuple[float, ...] | None = None


@dataclass(frozen=True)
class ResultadoBalsa:
    """Simulation outcome for a single detected raft."""

    balsa: BalsaDetectada
    prob_varamiento_pct: float
    eta_earliest_hours: float | None
    eta_median_hours: float | None
    fuera_dominio: bool
    trajectory_coords: list[tuple[float, float]]  # (lon, lat)
    impact_point: tuple[float, float] | None  # (lon, lat)
    distance_to_corridor_km: float = 0.0


@dataclass(frozen=True)
class ResultadoSimulacion:
    """Aggregated regional simulation output, operational summary, and strict GeoJSON."""

    resultados: list[ResultadoBalsa]
    summary: dict[str, Any]
    geojson: dict[str, Any]


def classify_alert_level(threatening_rafts: int, expected_area_m2: float) -> str:
    """Map expected arriving sargassum tonnage to calibrated operational traffic-light level."""
    tons = round(expected_area_m2 * BIOMASS_KG_PER_M2 / 1000.0, 1)
    if threatening_rafts <= 0 or tons <= 0.0:
        return "LIMPIO"
    if tons >= ALERT_HIGH_MIN_TONS:
        return "ALTO"
    if tons >= ALERT_MEDIUM_MIN_TONS:
        return "MEDIO"
    return "BAJO"


def format_eta_ast(scene_date_utc: datetime, eta_hours: float) -> str:
    """Convert UTC scene time + ETA hours into AST (America/Santo_Domingo, UTC-4) string."""
    utc_dt = scene_date_utc.astimezone(timezone.utc) + timedelta(hours=eta_hours)
    ast_dt = utc_dt.astimezone(_AST_TZ)
    return ast_dt.strftime("%Y-%m-%d %I:%M %p AST")


def format_eta_utc(scene_date_utc: datetime, eta_hours: float) -> str:
    """Convert UTC scene time + ETA hours into ISO-8601 UTC timestamp."""
    utc_dt = scene_date_utc.astimezone(timezone.utc) + timedelta(hours=eta_hours)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _meters_per_deg_lon(lat_deg: float) -> float:
    return max(1e-3, _METERS_PER_DEG_LON_EQ * math.cos(math.radians(lat_deg)))


def _first_intersection_point(
    step_line: LineString,
    target_geom: Polygon | MultiPolygon,
) -> tuple[float, float, float] | None:
    """Return (lon, lat, fraction_along_step) where step_line first enters target_geom."""
    if not step_line.intersects(target_geom):
        return None
    inter = step_line.intersection(target_geom)
    if inter.is_empty:
        return None
    start_pt = Point(step_line.coords[0])
    length = step_line.length
    if length <= 0.0:
        return (start_pt.x, start_pt.y, 0.0)

    candidates: list[Point] = []

    def _collect(g: Any) -> None:
        if g.is_empty:
            return
        if g.geom_type == "Point":
            candidates.append(g)
        elif g.geom_type == "LineString":
            candidates.append(Point(g.coords[0]))
            candidates.append(Point(g.coords[-1]))
        elif g.geom_type in {"MultiPoint", "MultiLineString", "GeometryCollection"}:
            for part in g.geoms:
                _collect(part)
        else:
            candidates.append(g.representative_point())

    _collect(inter)
    if not candidates:
        return None

    best_pt = min(candidates, key=lambda p: start_pt.distance(p))
    frac = min(1.0, max(0.0, step_line.project(best_pt) / length))
    return (float(best_pt.x), float(best_pt.y), float(frac))


def _snap_outside_land(
    prev_pt: tuple[float, float],
    hit_lon: float,
    hit_lat: float,
    land_prep: Any,
) -> tuple[float, float]:
    """Round shoreline contact point to 6 decimals, stepping slightly back to water if needed."""
    cand = (round(hit_lon, 6), round(hit_lat, 6))
    if not land_prep.contains(Point(cand)):
        return cand

    dx = prev_pt[0] - hit_lon
    dy = prev_pt[1] - hit_lat
    dist = math.hypot(dx, dy)
    if dist <= 1e-12:
        return prev_pt

    ux, uy = dx / dist, dy / dist
    for backoff in (1e-6, 2e-6, 5e-6, 1e-5, 2e-5, 5e-5, dist):
        step = min(backoff, dist)
        rx = round(hit_lon + ux * step, 6)
        ry = round(hit_lat + uy * step, 6)
        if not land_prep.contains(Point(rx, ry)):
            return (rx, ry)
    return prev_pt


def _sanitize_float(val: float | None) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return float(val)


def simular_deriva_regional(
    balsas: list[BalsaDetectada],
    campo: CampoOceanico2D,
    corredor_wgs84: Polygon,
    scene_date_utc: datetime,
    segment_wgs84: LineString | None = None,
    land_wgs84: Polygon | MultiPolygon | None = None,
    segment_length_km: float = 0.0,
    forecast_hours: int = 72,
    dt_seconds: float = DT_SECONDS,
    n_particles: int = 40,
    k_difusion: float = K_DIFUSION,
    seed: int = 42,
    hora_inicio: float = 0.0,
) -> ResultadoSimulacion:
    """Run RK2 Monte Carlo drift simulation for detected sargassum rafts."""
    rng = np.random.default_rng(seed)
    n_steps = max(1, int(math.ceil((forecast_hours * 3600.0) / dt_seconds)))
    sigma_m = math.sqrt(2.0 * max(0.0, k_difusion) * dt_seconds) if k_difusion > 0.0 else 0.0
    has_land = land_wgs84 is not None and not land_wgs84.is_empty
    land_prep = prep(land_wgs84) if has_land else None
    land_boundary = land_wgs84.boundary if has_land else None

    # Compute real metric distance (km) from every detected raft to the target corridor in local UTM.
    corridor_centroid = corredor_wgs84.centroid
    local_utm_epsg = utm_epsg_for_lon_lat(corridor_centroid.x, corridor_centroid.y)
    to_utm = get_wgs84_to_utm(local_utm_epsg)
    corridor_utm = transform_geom(corredor_wgs84, to_utm)
    dist_map_km: dict[str, float] = {}
    for b in balsas:
        raft_utm = transform_geom(b.polygon_wgs84, to_utm)
        dist_m = float(corridor_utm.distance(raft_utm))
        dist_map_km[b.raft_id] = round(dist_m / 1000.0, 2) if math.isfinite(dist_m) else 0.0

    viewport_rafts_count = len(balsas)
    viewport_total_area_m2 = round(float(sum(b.area_m2 for b in balsas)), 1)
    viewport_total_tons = round(viewport_total_area_m2 * BIOMASS_KG_PER_M2 / 1000.0, 1)

    # Priority selection: always simulate the 40 closest rafts to A-B, then fill up to MAX_BALSAS_SIMULAR with largest.
    by_nearest = sorted(balsas, key=lambda b: dist_map_km[b.raft_id])
    selected_nearest = by_nearest[:NEAREST_RAFTS_PRIORITY_COUNT]
    nearest_ids = {b.raft_id for b in selected_nearest}
    remaining_slots = max(0, MAX_BALSAS_SIMULAR - len(selected_nearest))
    largest_rest = sorted(
        (b for b in balsas if b.raft_id not in nearest_ids),
        key=lambda b: b.area_m2,
        reverse=True,
    )[:remaining_slots]
    balsas_sim = [*selected_nearest, *largest_rest]

    resultados: list[ResultadoBalsa] = []
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "properties": {
                "role": "corridor",
                "segment_length_km": round(float(segment_length_km), 3),
            },
            "geometry": mapping(corredor_wgs84),
        }
    ]
    if segment_wgs84 is not None:
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "role": "segment",
                    "segment_length_km": round(float(segment_length_km), 3),
                },
                "geometry": mapping(segment_wgs84),
            }
        )

    all_etas: list[float] = []
    expected_area_m2 = 0.0
    threatening_rafts = 0

    for balsa in balsas_sim:
        if balsa.lons_px and balsa.lats_px and len(balsa.lons_px) == len(balsa.lats_px) and sigma_m > 0.0:
            px_lons = np.asarray(balsa.lons_px, dtype=np.float64)
            px_lats = np.asarray(balsa.lats_px, dtype=np.float64)
            idx_px = rng.choice(len(px_lons), size=n_particles, replace=True)
            lons = px_lons[idx_px] + rng.normal(0.0, 0.00015, size=n_particles)
            lats = px_lats[idx_px] + rng.normal(0.0, 0.00015, size=n_particles)
        else:
            lats = np.full(n_particles, balsa.centroid_lat, dtype=np.float64)
            lons = np.full(n_particles, balsa.centroid_lon, dtype=np.float64)
            if sigma_m > 0.0:
                init_sigma = min(40.0, sigma_m * 0.15)
                lats += rng.normal(0.0, init_sigma / _METERS_PER_DEG_LAT, size=n_particles)
                lons += rng.normal(0.0, init_sigma / _meters_per_deg_lon(balsa.centroid_lat), size=n_particles)

        active = np.ones(n_particles, dtype=bool)
        stranded = np.zeros(n_particles, dtype=bool)
        exited = np.zeros(n_particles, dtype=bool)
        etas = np.full(n_particles, np.nan, dtype=np.float64)
        impact_lons = np.full(n_particles, np.nan, dtype=np.float64)
        impact_lats = np.full(n_particles, np.nan, dtype=np.float64)

        traj_coords: list[tuple[float, float]] = [(float(balsa.centroid_lon), float(balsa.centroid_lat))]
        centroid_in_land = bool(land_prep is not None and land_prep.contains(Point(traj_coords[0])))
        traj_stopped = centroid_in_land

        # Guard initial jittered particles against starting strictly inside land.
        if land_prep is not None:
            for i in range(n_particles):
                if land_prep.contains(Point(lons[i], lats[i])):
                    if not centroid_in_land:
                        lons[i] = balsa.centroid_lon
                        lats[i] = balsa.centroid_lat
                    else:
                        active[i] = False

        # Check particles starting already inside the target corridor.
        for i in range(n_particles):
            if corredor_wgs84.contains(Point(lons[i], lats[i])):
                active[i] = False
                stranded[i] = True
                etas[i] = 0.0
                impact_lons[i] = lons[i]
                impact_lats[i] = lats[i]

        for step in range(n_steps):
            if not np.any(active):
                break
            t_h = hora_inicio + (step * dt_seconds) / 3600.0
            dt_h = dt_seconds / 3600.0

            idx = np.where(active)[0]
            prev_lats = lats[idx].copy()
            prev_lons = lons[idx].copy()

            # RK2 midpoint velocity evaluation
            u1, v1 = campo.velocidades(t_h, prev_lats, prev_lons)
            m_lon1 = np.array([_meters_per_deg_lon(la) for la in prev_lats], dtype=np.float64)
            mid_lats = prev_lats + (v1 * dt_seconds * 0.5) / _METERS_PER_DEG_LAT
            mid_lons = prev_lons + (u1 * dt_seconds * 0.5) / m_lon1

            u2, v2 = campo.velocidades(t_h + 0.5 * dt_h, mid_lats, mid_lons)
            m_lon2 = np.array([_meters_per_deg_lon(la) for la in mid_lats], dtype=np.float64)
            next_lats = prev_lats + (v2 * dt_seconds) / _METERS_PER_DEG_LAT
            next_lons = prev_lons + (u2 * dt_seconds) / m_lon2

            if sigma_m > 0.0:
                next_lats += rng.normal(0.0, sigma_m / _METERS_PER_DEG_LAT, size=idx.size)
                next_lons += rng.normal(0.0, sigma_m / m_lon2, size=idx.size)

            in_dom = campo.en_dominio(next_lats, next_lons)

            for local_i, p_idx in enumerate(idx):
                p_lon, p_lat = float(prev_lons[local_i]), float(prev_lats[local_i])
                n_lon, n_lat = float(next_lons[local_i]), float(next_lats[local_i])

                if not (math.isfinite(n_lon) and math.isfinite(n_lat)):
                    active[p_idx] = False
                    exited[p_idx] = True
                    continue

                step_line = LineString([(p_lon, p_lat), (n_lon, n_lat)])
                hit = _first_intersection_point(step_line, corredor_wgs84)
                if hit is not None:
                    h_lon, h_lat, frac = hit
                    lons[p_idx] = h_lon
                    lats[p_idx] = h_lat
                    active[p_idx] = False
                    stranded[p_idx] = True
                    etas[p_idx] = ((step + frac) * dt_seconds) / 3600.0
                    impact_lons[p_idx] = h_lon
                    impact_lats[p_idx] = h_lat
                    continue

                if land_prep is not None and land_prep.intersects(step_line):
                    if land_boundary is not None:
                        cruce = step_line.intersection(land_boundary)
                        if not cruce.is_empty:
                            p_orilla = nearest_points(Point(p_lon, p_lat), cruce)[1]
                            lons[p_idx], lats[p_idx] = float(p_orilla.x), float(p_orilla.y)
                        else:
                            lons[p_idx], lats[p_idx] = p_lon, p_lat
                    else:
                        lons[p_idx], lats[p_idx] = p_lon, p_lat
                    active[p_idx] = False
                    continue

                if not bool(in_dom[local_i]):
                    lons[p_idx] = p_lon
                    lats[p_idx] = p_lat
                    active[p_idx] = False
                    exited[p_idx] = True
                    continue

                lons[p_idx] = n_lon
                lats[p_idx] = n_lat

            if not traj_stopped:
                mean_lon = float(np.mean(lons))
                mean_lat = float(np.mean(lats))
                if math.isfinite(mean_lon) and math.isfinite(mean_lat):
                    next_pt = (round(mean_lon, 6), round(mean_lat, 6))
                    prev_pt = traj_coords[-1]
                    if next_pt != prev_pt:
                        traj_step = LineString([prev_pt, (mean_lon, mean_lat)])
                        if land_prep is not None and land_wgs84 is not None and land_prep.intersects(traj_step):
                            land_hit = _first_intersection_point(traj_step, land_wgs84)
                            if land_hit is not None:
                                stop_pt = _snap_outside_land(prev_pt, land_hit[0], land_hit[1], land_prep)
                                if stop_pt != prev_pt:
                                    traj_coords.append(stop_pt)
                            traj_stopped = True
                        else:
                            traj_coords.append(next_pt)

        prob_pct = round(100.0 * float(np.sum(stranded)) / float(n_particles), 1)
        valid_etas = etas[np.isfinite(etas)]
        eta_earliest = round(float(np.min(valid_etas)), 2) if valid_etas.size > 0 else None
        eta_median = round(float(np.median(valid_etas)), 2) if valid_etas.size > 0 else None

        impact_pt: tuple[float, float] | None = None
        valid_imp = np.isfinite(impact_lons) & np.isfinite(impact_lats)
        if np.any(valid_imp):
            impact_pt = (
                round(float(np.median(impact_lons[valid_imp])), 6),
                round(float(np.median(impact_lats[valid_imp])), 6),
            )

        fuera_dom = bool(np.any(exited))
        dist_km = dist_map_km[balsa.raft_id]

        res = ResultadoBalsa(
            balsa=balsa,
            prob_varamiento_pct=prob_pct,
            eta_earliest_hours=eta_earliest,
            eta_median_hours=eta_median,
            fuera_dominio=fuera_dom,
            trajectory_coords=traj_coords,
            impact_point=impact_pt,
            distance_to_corridor_km=dist_km,
        )
        resultados.append(res)

        if prob_pct >= MIN_THREAT_PROB_PCT:
            threatening_rafts += 1
            expected_area_m2 += balsa.area_m2 * (prob_pct / 100.0)
            if valid_etas.size > 0:
                all_etas.extend([float(x) for x in valid_etas])

    # Determine operational display mode and nearest reference raft.
    impacting = [r for r in resultados if r.prob_varamiento_pct >= MIN_THREAT_PROB_PCT]
    if impacting:
        display_mode = "corridor_impact"
        nearest_target = min(impacting, key=lambda r: r.distance_to_corridor_km)
        nearest_impacts = True
    else:
        display_mode = "viewport_drift"
        nearest_target = min(resultados, key=lambda r: r.distance_to_corridor_km) if resultados else None
        nearest_impacts = False

    nearest_raft_id = nearest_target.balsa.raft_id if nearest_target is not None else None
    nearest_raft_distance_km = nearest_target.distance_to_corridor_km if nearest_target is not None else None

    for res in resultados:
        balsa = res.balsa
        prob_pct = res.prob_varamiento_pct
        eta_earliest = res.eta_earliest_hours
        traj_coords = res.trajectory_coords
        impact_pt = res.impact_point
        fuera_dom = res.fuera_dominio
        impacts_corridor = bool(prob_pct >= MIN_THREAT_PROB_PCT)
        is_nearest = bool(nearest_raft_id is not None and balsa.raft_id == nearest_raft_id)

        features.append(
            {
                "type": "Feature",
                "properties": {
                    "role": "raft",
                    "raft_id": balsa.raft_id,
                    "area_m2": round(float(balsa.area_m2), 1),
                    "estimated_tons": round(float(balsa.area_m2 * BIOMASS_KG_PER_M2 / 1000.0), 2),
                    "fai_max": round(float(balsa.fai_max), 4),
                    "nir_red_max": round(float(balsa.nir_red_max), 4),
                    "prob_varamiento_pct": prob_pct,
                    "eta_earliest_hours": _sanitize_float(eta_earliest),
                    "eta_earliest_ast": (
                        format_eta_ast(scene_date_utc, eta_earliest) if eta_earliest is not None else None
                    ),
                    "eta_earliest_utc": (
                        format_eta_utc(scene_date_utc, eta_earliest) if eta_earliest is not None else None
                    ),
                    "fuera_dominio": fuera_dom,
                    "distance_to_corridor_km": res.distance_to_corridor_km,
                    "impacts_corridor": impacts_corridor,
                    "is_nearest": is_nearest,
                },
                "geometry": mapping(balsa.polygon_wgs84),
            }
        )

        if len(traj_coords) >= 2:
            if prob_pct >= 70.0:
                color_ruta = "#ef4444"
            elif prob_pct >= 30.0:
                color_ruta = "#f59e0b"
            else:
                color_ruta = "#2563eb"
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "role": "trajectory",
                        "raft_id": balsa.raft_id,
                        "prob_varamiento_pct": prob_pct,
                        "stroke": color_ruta,
                        "distance_to_corridor_km": res.distance_to_corridor_km,
                        "impacts_corridor": impacts_corridor,
                        "is_nearest": is_nearest,
                    },
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[c[0], c[1]] for c in traj_coords],
                    },
                }
            )

        if impact_pt is not None and impacts_corridor:
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "role": "impact_point",
                        "raft_id": balsa.raft_id,
                        "prob_varamiento_pct": prob_pct,
                        "eta_earliest_hours": _sanitize_float(eta_earliest),
                        "eta_earliest_ast": (
                            format_eta_ast(scene_date_utc, eta_earliest) if eta_earliest is not None else None
                        ),
                        "eta_earliest_utc": (
                            format_eta_utc(scene_date_utc, eta_earliest) if eta_earliest is not None else None
                        ),
                        "distance_to_corridor_km": res.distance_to_corridor_km,
                        "impacts_corridor": True,
                        "is_nearest": is_nearest,
                    },
                    "geometry": {
                        "type": "Point",
                        "coordinates": [impact_pt[0], impact_pt[1]],
                    },
                }
            )

    expected_area_rounded = round(float(expected_area_m2), 1)
    expected_tons = round(expected_area_m2 * BIOMASS_KG_PER_M2 / 1000.0, 1)
    earliest_eta_h = round(min(all_etas), 2) if all_etas else None
    median_eta_h = round(float(np.median(all_etas)), 2) if all_etas else None

    summary: dict[str, Any] = {
        "alert_level": classify_alert_level(threatening_rafts, expected_area_rounded),
        "threatening_rafts": threatening_rafts,
        "expected_area_m2": expected_area_rounded,
        "expected_tons": expected_tons,
        "earliest_eta_hours": earliest_eta_h,
        "earliest_eta_ast": (
            format_eta_ast(scene_date_utc, earliest_eta_h) if earliest_eta_h is not None else None
        ),
        "earliest_eta_utc": (
            format_eta_utc(scene_date_utc, earliest_eta_h) if earliest_eta_h is not None else None
        ),
        "median_eta_hours": median_eta_h,
        "median_eta_ast": (
            format_eta_ast(scene_date_utc, median_eta_h) if median_eta_h is not None else None
        ),
        "median_eta_utc": (
            format_eta_utc(scene_date_utc, median_eta_h) if median_eta_h is not None else None
        ),
        "segment_length_km": round(float(segment_length_km), 2),
        "display_mode": display_mode,
        "viewport_rafts_count": viewport_rafts_count,
        "viewport_total_area_m2": viewport_total_area_m2,
        "viewport_total_tons": viewport_total_tons,
        "nearest_raft_id": nearest_raft_id,
        "nearest_raft_distance_km": nearest_raft_distance_km,
        "nearest_raft_impacts_corridor": nearest_impacts,
    }

    geojson: dict[str, Any] = {
        "type": "FeatureCollection",
        "features": features,
    }
    # Guardrail: fail immediately if any NaN/Infinity ever leaked into GeoJSON.
    json.dumps(geojson, allow_nan=False)
    json.dumps(summary, allow_nan=False)

    return ResultadoSimulacion(resultados=resultados, summary=summary, geojson=geojson)
