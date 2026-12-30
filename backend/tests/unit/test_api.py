"""Unit & contract tests for REST API v1 and async orchestrator (Tickets 1 & 5)."""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Point

from app.config import settings
from app.core.coastline import CoastlineCorridorBuilder
from app.core.coastline_provider import NaturalEarthCoastlineProvider
from app.core.ocean_field import CampoOceanico2D
from app.core.satellite import SatelliteDetectionResult
from app.core.simulator import BalsaDetectada
from app.main import create_app
from app.services.jobs import JobStore, PredictionOrchestrator

VALID_POINTS = {
    "point_a": {"lat": 18.468, "lon": -68.395},
    "point_b": {"lat": 18.504, "lon": -68.375},
}


def _make_mock_orchestrator(
    tmp_path: Path,
    balsas: list[BalsaDetectada] | None = None,
    fail_with: Exception | None = None,
) -> PredictionOrchestrator:
    store = JobStore(db_path=tmp_path / "jobs.db", geojson_dir=tmp_path / "geojson")

    ingestor = MagicMock()
    if fail_with is not None:
        ingestor.detect_sargassum.side_effect = fail_with
    else:
        ingestor.detect_sargassum.return_value = SatelliteDetectionResult(
            scene_date_utc=datetime(2026, 7, 18, 15, 17, 50, tzinfo=timezone.utc),
            tiles_used=["S2B_19QEA_20260718_0_L2A"],
            catalog_used="earth-search",
            balsas=balsas if balsas is not None else [],
        )

    ocean_client = MagicMock()
    ocean_client.fetch_field.return_value = CampoOceanico2D.from_uniform(
        bbox=(-68.80, 18.20, -67.98, 18.80),
        forecast_hours=120,
        u_curr=-0.5,
        v_curr=0.0,
        source_label="Mock Ocean Field 2D",
    )

    return PredictionOrchestrator(
        store=store,
        coastline_builder=CoastlineCorridorBuilder(coastline_path=settings.coastline_geojson_path),
        satellite_ingestor=ingestor,
        ocean_client=ocean_client,
    )


def _sample_raft() -> BalsaDetectada:
    lon, lat = -68.370, 18.490
    return BalsaDetectada(
        raft_id="raft_test_1",
        polygon_wgs84=Point(lon, lat).buffer(0.0006),
        centroid_lat=lat,
        centroid_lon=lon,
        area_m2=14_890.0,
        fai_max=0.115,
        nir_red_max=0.088,
        pixel_count=37,
    )


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    orch = _make_mock_orchestrator(tmp_path, balsas=[_sample_raft()])
    app = create_app(orchestrator=orch)
    return TestClient(app)


def test_post_prediction_without_date_range_uses_realtime_default(client: TestClient) -> None:
    payload = {**VALID_POINTS, "forecast_hours": 72}
    response = client.post("/api/v1/predictions", json=payload)
    assert response.status_code == 202
    data = response.json()
    assert data["status"] == "queued"
    assert data["job_id"].startswith("pred_")
    assert "created_at" in data

    job_resp = client.get(f"/api/v1/predictions/{data['job_id']}")
    assert job_resp.status_code == 200
    today_utc = datetime.now(timezone.utc).date()
    job = job_resp.json()
    assert job["date_window"]["start_date"] == (today_utc - timedelta(days=7)).isoformat()
    assert job["date_window"]["end_date"] == today_utc.isoformat()
    assert job["status"] == "completed"
    assert job["summary"]["alert_level"] == "MEDIO"
    assert job["summary"]["threatening_rafts"] == 1
    assert job["summary"]["expected_tons"] == pytest.approx(29.8, abs=0.1)
    assert job["metadata"]["tiles_used"] == ["S2B_19QEA_20260718_0_L2A"]
    json.dumps(job["geojson"], allow_nan=False)


def test_post_prediction_with_valid_date_range(client: TestClient) -> None:
    payload = {
        **VALID_POINTS,
        "forecast_hours": 48,
        "date_range": {"start_date": "2026-07-17", "end_date": "2026-07-20"},
    }
    response = client.post("/api/v1/predictions", json=payload)
    assert response.status_code == 202
    data = response.json()
    assert data["status"] == "queued"

    job = client.get(f"/api/v1/predictions/{data['job_id']}").json()
    assert job["date_window"] == {"start_date": "2026-07-17", "end_date": "2026-07-20"}
    assert job["status"] == "completed"


def test_post_prediction_clean_day_returns_limpio(tmp_path: Path) -> None:
    orch = _make_mock_orchestrator(tmp_path, balsas=[])
    app = create_app(orchestrator=orch)
    c = TestClient(app)

    resp = c.post("/api/v1/predictions", json={**VALID_POINTS, "forecast_hours": 48})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    job = c.get(f"/api/v1/predictions/{job_id}").json()
    assert job["status"] == "completed"
    assert job["summary"]["alert_level"] == "LIMPIO"
    assert job["summary"]["threatening_rafts"] == 0
    assert job["summary"]["earliest_eta_hours"] is None
    assert job["summary"]["earliest_eta_ast"] is None
    roles = {feat["properties"]["role"] for feat in job["geojson"]["features"]}
    assert {"corridor", "segment"}.issubset(roles)


def test_post_prediction_offshore_or_invalid_segment_returns_422(client: TestClient) -> None:
    # Point too far offshore (> 5 km)
    offshore = {
        "point_a": {"lat": 18.500, "lon": -68.200},
        "point_b": {"lat": 18.504, "lon": -68.375},
        "forecast_hours": 72,
    }
    assert client.post("/api/v1/predictions", json=offshore).status_code == 422

    # Segment too short (< 0.5 km)
    too_short = {
        "point_a": {"lat": 18.4680, "lon": -68.3950},
        "point_b": {"lat": 18.4688, "lon": -68.3945},
        "forecast_hours": 72,
    }
    assert client.post("/api/v1/predictions", json=too_short).status_code == 422

    # Segment too long (> 60 km)
    too_long = {
        "point_a": {"lat": 18.9850, "lon": -69.0460},
        "point_b": {"lat": 18.3720, "lon": -68.8420},
        "forecast_hours": 72,
    }
    assert client.post("/api/v1/predictions", json=too_long).status_code == 422


def test_worker_failure_transitions_job_to_failed(tmp_path: Path) -> None:
    orch = _make_mock_orchestrator(tmp_path, fail_with=RuntimeError("STAC unavailable"))
    app = create_app(orchestrator=orch)
    c = TestClient(app)

    resp = c.post("/api/v1/predictions", json={**VALID_POINTS, "forecast_hours": 48})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    job = c.get(f"/api/v1/predictions/{job_id}").json()
    assert job["status"] == "failed"
    assert job["stage"] == "failed"
    assert "STAC unavailable" in (job["error"] or "")


def test_get_coastline_endpoint(client: TestClient) -> None:
    resp = client.get("/api/v1/coastline")
    assert resp.status_code == 200
    fc = resp.json()
    assert fc["type"] == "FeatureCollection"
    roles = {f["properties"]["role"] for f in fc["features"]}
    assert "coastline" in roles


def test_post_prediction_invalid_date_range_returns_422(client: TestClient) -> None:
    payload = {
        **VALID_POINTS,
        "forecast_hours": 72,
        "date_range": {"start_date": "2026-07-25", "end_date": "2026-07-17"},
    }
    response = client.post("/api/v1/predictions", json=payload)
    assert response.status_code == 422


@pytest.mark.parametrize("hours", [0, 5, 121, 200, -10])
def test_post_prediction_invalid_forecast_hours_returns_422(
    client: TestClient, hours: int
) -> None:
    payload = {**VALID_POINTS, "forecast_hours": hours}
    response = client.post("/api/v1/predictions", json=payload)
    assert response.status_code == 422


def test_get_unknown_job_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/predictions/pred_does_not_exist")
    assert response.status_code == 404


def test_post_nan_coordinate_returns_422(client: TestClient) -> None:
    raw_body = (
        '{"point_a":{"lat":NaN,"lon":-68.395},'
        '"point_b":{"lat":18.504,"lon":-68.375},'
        '"forecast_hours":72}'
    )
    response = client.post(
        "/api/v1/predictions",
        content=raw_body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422


def test_prediction_request_resolve_date_window_explicit_utc() -> None:
    from app.schemas.prediction import DateRange, GeoPoint, PredictionRequest

    req = PredictionRequest(
        point_a=GeoPoint(lat=18.468, lon=-68.395),
        point_b=GeoPoint(lat=18.504, lon=-68.375),
    )
    ref = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)
    assert req.resolve_date_window(ref) == (date(2026, 7, 13), date(2026, 7, 20))

    req_hist = req.model_copy(
        update={"date_range": DateRange(start_date=date(2026, 7, 17), end_date=date(2026, 7, 19))}
    )
    assert req_hist.resolve_date_window(ref) == (date(2026, 7, 17), date(2026, 7, 19))


def test_health_endpoint(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_post_prediction_accepts_viewport_bbox_and_defaults_to_120h(client: TestClient) -> None:
    payload = {
        **VALID_POINTS,
        "viewport_bbox": {
            "min_lon": -68.60,
            "min_lat": 18.35,
            "max_lon": -68.10,
            "max_lat": 18.70,
        },
    }
    resp = client.post("/api/v1/predictions", json=payload)
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    job = client.get(f"/api/v1/predictions/{job_id}").json()
    assert job["status"] == "completed"
    assert job["metadata"]["forecast_hours"] == 120
    assert job["metadata"]["scan_bbox_wgs84"] is not None
    s_min_lon, s_min_lat, s_max_lon, s_max_lat = job["metadata"]["scan_bbox_wgs84"]
    assert s_min_lon < s_max_lon and s_min_lat < s_max_lat
    assert job["summary"]["display_mode"] == "corridor_impact"
    assert job["summary"]["viewport_rafts_count"] == 1
    assert job["summary"]["nearest_raft_impacts_corridor"] is True


def test_post_prediction_global_coordinates_and_inland_rejection(tmp_path: Path) -> None:
    store = JobStore(db_path=tmp_path / "jobs_global.db", geojson_dir=tmp_path / "gj_global")
    ingestor = MagicMock()
    ingestor.detect_sargassum.return_value = SatelliteDetectionResult(
        scene_date_utc=datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc),
        tiles_used=["S2B_30SUF_20260718_0_L2A"],
        catalog_used="earth-search",
        balsas=[],
    )
    ocean_client = MagicMock()
    ocean_client.fetch_field.return_value = CampoOceanico2D.from_uniform(
        bbox=(-5.5, 35.8, -3.5, 37.5),
        forecast_hours=120,
        u_curr=-0.2,
        v_curr=0.0,
    )
    orch = PredictionOrchestrator(
        store=store,
        coastline_builder=CoastlineCorridorBuilder(
            provider=NaturalEarthCoastlineProvider(settings.natural_earth_land_path)
        ),
        satellite_ingestor=ingestor,
        ocean_client=ocean_client,
    )
    c = TestClient(create_app(orchestrator=orch))

    # Malaga, Spain (international coastline) -> accepted & completed
    ok_resp = c.post(
        "/api/v1/predictions",
        json={
            "point_a": {"lat": 36.71, "lon": -4.41},
            "point_b": {"lat": 36.72, "lon": -4.35},
        },
    )
    assert ok_resp.status_code == 202
    job = c.get(f"/api/v1/predictions/{ok_resp.json()['job_id']}").json()
    assert job["status"] == "completed"
    assert job["summary"]["alert_level"] == "LIMPIO"

    # Madrid interior -> rejected 422
    inland_resp = c.post(
        "/api/v1/predictions",
        json={
            "point_a": {"lat": 40.41, "lon": -3.70},
            "point_b": {"lat": 40.45, "lon": -3.68},
        },
    )
    assert inland_resp.status_code == 422

    # Cross-ocean pair -> instant 422
    far_resp = c.post(
        "/api/v1/predictions",
        json={
            "point_a": {"lat": 18.468, "lon": -68.395},
            "point_b": {"lat": 36.71, "lon": -4.41},
        },
    )
    assert far_resp.status_code == 422


def test_run_job_resolves_land_mask_over_full_ocean_bbox(tmp_path: Path) -> None:
    from unittest.mock import patch

    orch = _make_mock_orchestrator(tmp_path, balsas=[])
    app = create_app(orchestrator=orch)
    c = TestClient(app)
    vp = {
        "min_lon": -68.60,
        "min_lat": 18.35,
        "max_lon": -68.10,
        "max_lat": 18.70,
    }
    with patch.object(
        orch.coastline_builder,
        "resolve_land_mask",
        wraps=orch.coastline_builder.resolve_land_mask,
    ) as spy_land:
        resp = c.post("/api/v1/predictions", json={**VALID_POINTS, "viewport_bbox": vp})
        assert resp.status_code == 202
        spy_land.assert_called_once()
        bbox_called = spy_land.call_args.args[0]
        # ocean_bbox pads scan_aoi by ±0.15°
        assert bbox_called[0] <= vp["min_lon"] - 0.14
        assert bbox_called[1] <= vp["min_lat"] - 0.14
        assert bbox_called[2] >= vp["max_lon"] + 0.14
        assert bbox_called[3] >= vp["max_lat"] + 0.14


def test_post_prediction_invalid_viewport_bbox_returns_422(client: TestClient) -> None:
    payload = {
        **VALID_POINTS,
        "viewport_bbox": {
            "min_lon": -68.10,
            "min_lat": 18.70,
            "max_lon": -68.60,
            "max_lat": 18.35,
        },
    }
    assert client.post("/api/v1/predictions", json=payload).status_code == 422
