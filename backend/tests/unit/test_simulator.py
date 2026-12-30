"""Unit tests for RK2 Lagrangian drift simulator (Ticket 3)."""

import json
import re
from datetime import datetime, timezone

import pytest
from shapely.geometry import Point, Polygon

from app.core.ocean_field import CampoOceanico2D
from app.core.simulator import (
    BalsaDetectada,
    format_eta_ast,
    simular_deriva_regional,
)


def _make_raft(lon: float, lat: float, area_m2: float = 10_000.0, raft_id: str = "raft_1") -> BalsaDetectada:
    poly = Point(lon, lat).buffer(0.0005)
    return BalsaDetectada(
        raft_id=raft_id,
        polygon_wgs84=poly,
        centroid_lat=lat,
        centroid_lon=lon,
        area_m2=area_m2,
        fai_max=0.11,
        nir_red_max=0.08,
        pixel_count=25,
    )


def test_particle_stops_on_coastline_and_records_eta() -> None:
    # Target corridor centered at lon=-68.400, width ~0.006 deg (~630 m), lat 18.45..18.55
    corridor = Polygon(
        [
            (-68.403, 18.45),
            (-68.397, 18.45),
            (-68.397, 18.55),
            (-68.403, 18.55),
            (-68.403, 18.45),
        ]
    )
    # 1.8 km east of the corridor eastern edge (-68.397) at lat=18.50:
    # 1 deg lon ~ 105,600 m -> 1800 m ~ 0.01704 deg
    raft = _make_raft(lon=-68.397 + 0.01704, lat=18.50, area_m2=10_000.0)
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.50, 18.40, -68.20, 18.60),
        forecast_hours=24,
        u_curr=-0.5,
        v_curr=0.0,
    )
    scene_utc = datetime(2026, 7, 18, 15, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=24,
        dt_seconds=1800.0,
        n_particles=20,
        k_difusion=0.0,
    )

    assert len(sim.resultados) == 1
    res = sim.resultados[0]
    assert res.prob_varamiento_pct == pytest.approx(100.0)
    assert res.eta_earliest_hours is not None
    assert 0.8 <= res.eta_earliest_hours <= 1.2
    assert sim.summary["alert_level"] == "MEDIO"
    assert sim.summary["threatening_rafts"] == 1
    # Strict JSON check
    json.dumps(sim.geojson, allow_nan=False)


def test_particle_exiting_domain_freezes_without_nan() -> None:
    corridor = Polygon(
        [
            (-68.405, 18.48),
            (-68.400, 18.48),
            (-68.400, 18.52),
            (-68.405, 18.52),
            (-68.405, 18.48),
        ]
    )
    # Place raft near the southern boundary and push southward outside the domain
    raft = _make_raft(lon=-68.30, lat=18.41, area_m2=5_000.0)
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.50, 18.40, -68.20, 18.60),
        forecast_hours=24,
        u_curr=0.0,
        v_curr=-1.5,
    )
    scene_utc = datetime(2026, 7, 18, 15, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=24,
        dt_seconds=1800.0,
        n_particles=15,
        k_difusion=5.0,
    )

    res = sim.resultados[0]
    assert res.fuera_dominio is True
    assert res.prob_varamiento_pct == 0.0
    assert sim.summary["alert_level"] == "LIMPIO"
    assert sim.summary["earliest_eta_hours"] is None
    serialized = json.dumps(sim.geojson, allow_nan=False)
    assert "NaN" not in serialized and "Infinity" not in serialized


def test_fast_particle_does_not_tunnel_through_narrow_corridor() -> None:
    # Corridor width ~800 m (0.0076 deg) at lon -68.4076..-68.400
    corridor = Polygon(
        [
            (-68.4076, 18.45),
            (-68.4000, 18.45),
            (-68.4000, 18.55),
            (-68.4076, 18.55),
            (-68.4076, 18.45),
        ]
    )
    # At u = -2.0 m/s, dt = 1800 s advances 3.6 km (> 800 m corridor width!)
    raft = _make_raft(lon=-68.4000 + 0.01704, lat=18.50, area_m2=8_000.0)
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.60, 18.40, -68.20, 18.60),
        forecast_hours=12,
        u_curr=-2.0,
        v_curr=0.0,
    )
    scene_utc = datetime(2026, 7, 18, 15, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=12,
        dt_seconds=1800.0,
        n_particles=10,
        k_difusion=0.0,
    )

    res = sim.resultados[0]
    assert res.prob_varamiento_pct == pytest.approx(100.0)
    # 1.8 km at 2.0 m/s = 900 s = 0.25 h
    assert res.eta_earliest_hours is not None
    assert 0.15 <= res.eta_earliest_hours <= 0.35


def test_summary_formats_ast_timezone_and_biomass() -> None:
    scene_utc = datetime(2026, 7, 18, 15, 17, tzinfo=timezone.utc)
    # 15:17 UTC + 5.25 h = 20:32 UTC = 16:32 AST (04:32 PM AST)
    formatted = format_eta_ast(scene_utc, 5.25)
    assert formatted == "2026-07-18 04:32 PM AST"
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2} (AM|PM) AST$", formatted)

    corridor = Polygon(
        [
            (-68.405, 18.45),
            (-68.395, 18.45),
            (-68.395, 18.55),
            (-68.405, 18.55),
            (-68.405, 18.45),
        ]
    )
    raft = _make_raft(lon=-68.385, lat=18.50, area_m2=14_890.0)
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.50, 18.40, -68.20, 18.60),
        forecast_hours=24,
        u_curr=-0.5,
        v_curr=0.0,
    )
    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=24,
        k_difusion=0.0,
    )
    assert sim.summary["expected_area_m2"] == pytest.approx(14_890.0, abs=1.0)
    assert sim.summary["expected_tons"] == pytest.approx(29.8, abs=0.1)
    assert sim.summary["earliest_eta_ast"].endswith("AST")


def test_hora_inicio_offsets_time_lookup_in_ocean_field() -> None:
    import numpy as np

    corridor = Polygon(
        [
            (-68.403, 18.45),
            (-68.397, 18.45),
            (-68.397, 18.55),
            (-68.403, 18.55),
            (-68.403, 18.45),
        ]
    )
    raft = _make_raft(lon=-68.397 + 0.01704, lat=18.50, area_m2=10_000.0)

    times = np.array([0.0, 11.9, 12.0, 30.0])
    lats = np.array([18.40, 18.60])
    lons = np.array([-68.50, -68.20])
    u_curr = np.zeros((4, 2, 2), dtype=np.float64)
    u_curr[2:, :, :] = -0.5  # Flow starts ONLY at UTC hour 12
    v_curr = np.zeros((4, 2, 2), dtype=np.float64)
    campo = CampoOceanico2D(times_hours=times, lats=lats, lons=lons, u_curr=u_curr, v_curr=v_curr)
    scene_utc = datetime(2026, 7, 18, 15, 0, tzinfo=timezone.utc)

    sim_utc = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=3,
        k_difusion=0.0,
        hora_inicio=15.0,
    )
    sim_zero = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=3,
        k_difusion=0.0,
        hora_inicio=0.0,
    )
    assert sim_utc.resultados[0].prob_varamiento_pct == pytest.approx(100.0)
    assert sim_zero.resultados[0].prob_varamiento_pct == 0.0


def test_alert_thresholds_match_calibrated_tonnage() -> None:
    from app.core.simulator import classify_alert_level

    assert classify_alert_level(0, 0.0) == "LIMPIO"
    assert classify_alert_level(1, 0.0) == "LIMPIO"
    assert classify_alert_level(1, 2_500.0) == "BAJO"     # 5.0 t
    assert classify_alert_level(1, 6_000.0) == "MEDIO"    # 12.0 t
    assert classify_alert_level(1, 14_890.0) == "MEDIO"   # 29.8 t
    assert classify_alert_level(1, 20_000.0) == "ALTO"    # 40.0 t


def test_simulator_prioritizes_nearest_rafts_and_sets_corridor_impact_mode() -> None:
    corridor = Polygon(
        [
            (-68.403, 18.45),
            (-68.397, 18.45),
            (-68.397, 18.55),
            (-68.403, 18.55),
            (-68.403, 18.45),
        ]
    )
    # 1 small raft VERY close to corridor (will impact!) + 120 giant rafts far away that miss
    near_raft = _make_raft(lon=-68.385, lat=18.50, area_m2=8_000.0, raft_id="near_impact")
    far_rafts = [
        _make_raft(lon=-68.10, lat=18.75 + i * 0.0002, area_m2=50_000.0, raft_id=f"far_{i}")
        for i in range(120)
    ]
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.60, 18.30, -67.98, 19.00),
        forecast_hours=120,
        u_curr=-0.5,
        v_curr=0.0,
    )
    scene_utc = datetime(2026, 7, 18, 15, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[*far_rafts, near_raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=24,
        n_particles=10,
        k_difusion=0.0,
    )

    assert sim.summary["display_mode"] == "corridor_impact"
    assert sim.summary["nearest_raft_id"] == "near_impact"
    assert sim.summary["nearest_raft_impacts_corridor"] is True
    assert sim.summary["nearest_raft_distance_km"] is not None
    assert sim.summary["nearest_raft_distance_km"] < 2.5
    assert sim.summary["threatening_rafts"] == 1
    assert sim.summary["viewport_rafts_count"] == 121

    raft_feats = [f for f in sim.geojson["features"] if f["properties"]["role"] == "raft"]
    near_feat = [f for f in raft_feats if f["properties"]["raft_id"] == "near_impact"][0]
    assert near_feat["properties"]["impacts_corridor"] is True
    assert near_feat["properties"]["is_nearest"] is True
    assert near_feat["properties"]["distance_to_corridor_km"] < 2.5


def test_simulator_viewport_drift_mode_returns_all_screen_rafts_and_nearest_distance() -> None:
    corridor = Polygon(
        [
            (-68.403, 18.45),
            (-68.397, 18.45),
            (-68.397, 18.55),
            (-68.403, 18.55),
            (-68.403, 18.45),
        ]
    )
    # Two offshore rafts drifting EAST (away from corridor -> no impact!)
    r_near = _make_raft(lon=-68.35, lat=18.50, area_m2=6_000.0, raft_id="screen_near")
    r_far = _make_raft(lon=-68.18, lat=18.60, area_m2=12_000.0, raft_id="screen_far")
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.60, 18.30, -67.98, 19.00),
        forecast_hours=48,
        u_curr=0.35,
        v_curr=0.05,
    )
    scene_utc = datetime(2026, 7, 18, 15, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[r_far, r_near],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=48,
        n_particles=10,
        k_difusion=0.0,
    )

    assert sim.summary["display_mode"] == "viewport_drift"
    assert sim.summary["alert_level"] == "LIMPIO"
    assert sim.summary["threatening_rafts"] == 0
    assert sim.summary["viewport_rafts_count"] == 2
    assert sim.summary["viewport_total_area_m2"] == pytest.approx(18_000.0)
    assert sim.summary["viewport_total_tons"] == pytest.approx(36.0)
    assert sim.summary["nearest_raft_id"] == "screen_near"
    assert sim.summary["nearest_raft_impacts_corridor"] is False
    assert sim.summary["nearest_raft_distance_km"] is not None
    assert 3.0 <= sim.summary["nearest_raft_distance_km"] <= 8.0

    # Both viewport rafts AND their predicted drift trajectories must be in GeoJSON!
    raft_ids = {f["properties"]["raft_id"] for f in sim.geojson["features"] if f["properties"]["role"] == "raft"}
    traj_ids = {f["properties"]["raft_id"] for f in sim.geojson["features"] if f["properties"]["role"] == "trajectory"}
    assert raft_ids == {"screen_near", "screen_far"}
    assert traj_ids == {"screen_near", "screen_far"}
    json.dumps(sim.geojson, allow_nan=False)


def test_simulator_distance_and_utc_eta_accurate_outside_utm19n() -> None:
    # Malaga, Spain (lon ~ -4.40, lat ~ 36.70 -> UTM 30N)
    corridor = Polygon(
        [
            (-4.41, 36.70),
            (-4.39, 36.70),
            (-4.39, 36.71),
            (-4.41, 36.71),
            (-4.41, 36.70),
        ]
    )
    # 0.02 deg south of southern edge 36.70 at lon=-4.40 is ~2.22 km
    raft = _make_raft(lon=-4.40, lat=36.68, area_m2=8_000.0, raft_id="es_raft")
    campo = CampoOceanico2D.from_uniform(
        bbox=(-4.60, 36.50, -4.20, 36.85),
        forecast_hours=24,
        u_curr=0.0,
        v_curr=0.5,
    )
    scene_utc = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        forecast_hours=24,
        n_particles=10,
        k_difusion=0.0,
    )

    assert sim.summary["display_mode"] == "corridor_impact"
    assert 1.9 <= sim.summary["nearest_raft_distance_km"] <= 2.5
    assert sim.summary["earliest_eta_utc"] is not None
    assert sim.summary["earliest_eta_utc"].startswith("2026-07-18T")
    assert sim.summary["earliest_eta_utc"].endswith("Z")
    assert sim.summary["median_eta_utc"] is not None
    assert sim.summary["earliest_eta_ast"].endswith("AST")


def test_trajectory_stops_at_mainland_coast_and_never_crosses_land() -> None:
    from shapely.geometry import LineString

    # Target corridor far to the south (unreachable)
    corridor = Polygon(
        [
            (-68.42, 18.20),
            (-68.41, 18.20),
            (-68.41, 18.25),
            (-68.42, 18.25),
            (-68.42, 18.20),
        ]
    )
    # Convex mainland peninsula sticking eastward to lon=-68.32 at lat=18.50
    land = Polygon(
        [
            (-68.60, 18.30),
            (-68.36, 18.30),
            (-68.32, 18.50),
            (-68.36, 18.70),
            (-68.60, 18.70),
            (-68.60, 18.30),
        ]
    )
    # Raft offshore pushing straight west into the convex cape with diffusion
    raft = _make_raft(lon=-68.25, lat=18.50, area_m2=10_000.0, raft_id="cape_raft")
    campo = CampoOceanico2D.from_uniform(
        bbox=(-68.65, 18.15, -68.10, 18.80),
        forecast_hours=48,
        u_curr=-0.4,
        v_curr=0.0,
    )
    scene_utc = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        land_wgs84=land,
        forecast_hours=48,
        dt_seconds=1800.0,
        n_particles=40,
        k_difusion=12.0,
        seed=7,
    )

    res = sim.resultados[0]
    assert res.prob_varamiento_pct == 0.0
    assert len(res.trajectory_coords) >= 2
    traj_line = LineString(res.trajectory_coords)
    assert traj_line.intersection(land).length == pytest.approx(0.0, abs=1e-5)
    assert all(not land.contains(Point(x, y)) for x, y in res.trajectory_coords)
    assert Point(res.trajectory_coords[-1]).distance(land.boundary) < 0.001


def test_trajectory_never_cuts_across_island_when_particles_split() -> None:
    from shapely.geometry import LineString

    corridor = Polygon(
        [
            (-86.78, 21.05),
            (-86.77, 21.05),
            (-86.77, 21.09),
            (-86.78, 21.09),
            (-86.78, 21.05),
        ]
    )
    # Small narrow island north of the raft (analogous to Isla Mujeres)
    island = Polygon(
        [
            (-86.74, 21.18),
            (-86.73, 21.18),
            (-86.73, 21.24),
            (-86.74, 21.24),
            (-86.74, 21.18),
        ]
    )
    raft = _make_raft(lon=-86.735, lat=21.14, area_m2=8_000.0, raft_id="split_raft")
    campo = CampoOceanico2D.from_uniform(
        bbox=(-86.90, 21.00, -86.60, 21.35),
        forecast_hours=48,
        u_curr=0.0,
        v_curr=0.45,
    )
    scene_utc = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)

    sim = simular_deriva_regional(
        balsas=[raft],
        campo=campo,
        corredor_wgs84=corridor,
        scene_date_utc=scene_utc,
        land_wgs84=island,
        forecast_hours=48,
        dt_seconds=1800.0,
        n_particles=40,
        k_difusion=12.0,
        seed=13,
    )

    res = sim.resultados[0]
    assert len(res.trajectory_coords) >= 2
    traj_line = LineString(res.trajectory_coords)
    assert traj_line.intersection(island).length == pytest.approx(0.0, abs=1e-5)
    assert all(not island.contains(Point(x, y)) for x, y in res.trajectory_coords)
    # Stops on the southern approaching shore (never emerges north of lat 21.18)
    assert res.trajectory_coords[-1][1] <= 21.18 + 1e-4
