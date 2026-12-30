"""SQLite-backed job persistence and async prediction pipeline orchestrator."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.config import settings
from app.core.coastline import CoastlineCorridor, CoastlineCorridorBuilder
from app.core.ocean_field import OpenMeteoOceanClient
from app.core.satellite import SatelliteIngestor
from app.core.simulator import simular_deriva_regional
from app.schemas.prediction import (
    DateWindowInfo,
    JobStage,
    JobStatus,
    PredictionMetadata,
    PredictionRequest,
    PredictionResponse,
    PredictionSummary,
)

logger = logging.getLogger(__name__)


class JobStore:
    """Thread-safe SQLite job store with strict NaN-free GeoJSON persistence on disk."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        geojson_dir: Path | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.db_path = str(db_path) if db_path is not None else str(settings.jobs_db_path)
        self.geojson_dir = geojson_dir if geojson_dir is not None else settings.geojson_dir

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.geojson_dir.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    date_window_json TEXT,
                    metadata_json TEXT,
                    summary_json TEXT,
                    geojson_path TEXT,
                    error TEXT
                )
                """
            )
            self._conn.commit()

    def create_job(
        self,
        job_id: str,
        created_at: datetime,
        date_window: DateWindowInfo,
    ) -> PredictionResponse:
        window_json = json.dumps(date_window.model_dump(mode="json"), allow_nan=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (job_id, status, stage, created_at, date_window_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, "queued", "queued", created_at.isoformat(), window_json),
            )
            self._conn.commit()

        return PredictionResponse(
            job_id=job_id,
            status="queued",
            stage="queued",
            created_at=created_at,
            date_window=date_window,
        )

    def update_stage(self, job_id: str, status: JobStatus, stage: JobStage) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status = ?, stage = ? WHERE job_id = ?",
                (status, stage, job_id),
            )
            self._conn.commit()

    def complete_job(
        self,
        job_id: str,
        metadata: PredictionMetadata,
        summary: PredictionSummary,
        geojson: dict[str, Any],
    ) -> None:
        meta_json = json.dumps(metadata.model_dump(mode="json"), allow_nan=False)
        summary_json = json.dumps(summary.model_dump(mode="json"), allow_nan=False)

        gj_path = self.geojson_dir / f"{job_id}.geojson"
        with gj_path.open("w", encoding="utf-8") as fh:
            json.dump(geojson, fh, allow_nan=False, ensure_ascii=False)

        with self._lock:
            self._conn.execute(
                """
                UPDATE jobs
                SET status = ?, stage = ?, metadata_json = ?, summary_json = ?, geojson_path = ?, error = NULL
                WHERE job_id = ?
                """,
                ("completed", "completed", meta_json, summary_json, str(gj_path), job_id),
            )
            self._conn.commit()

    def fail_job(self, job_id: str, error_message: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status = ?, stage = ?, error = ? WHERE job_id = ?",
                ("failed", "failed", error_message, job_id),
            )
            self._conn.commit()

    def get_job(self, job_id: str) -> PredictionResponse | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None

        date_window = (
            DateWindowInfo.model_validate_json(row["date_window_json"])
            if row["date_window_json"]
            else None
        )
        metadata = (
            PredictionMetadata.model_validate_json(row["metadata_json"])
            if row["metadata_json"]
            else None
        )
        summary = (
            PredictionSummary.model_validate_json(row["summary_json"])
            if row["summary_json"]
            else None
        )
        geojson: dict[str, Any] | None = None
        if row["geojson_path"]:
            p = Path(row["geojson_path"])
            if p.exists():
                with p.open("r", encoding="utf-8") as fh:
                    geojson = json.load(fh)

        return PredictionResponse(
            job_id=row["job_id"],
            status=row["status"],
            stage=row["stage"],
            created_at=datetime.fromisoformat(row["created_at"]),
            date_window=date_window,
            metadata=metadata,
            summary=summary,
            geojson=geojson,
            error=row["error"],
        )


class PredictionOrchestrator:
    """Coordinates coastline validation, satellite ingestion, ocean physics, and RK2 simulation."""

    def __init__(
        self,
        store: JobStore | None = None,
        coastline_builder: CoastlineCorridorBuilder | None = None,
        satellite_ingestor: SatelliteIngestor | None = None,
        ocean_client: OpenMeteoOceanClient | None = None,
    ) -> None:
        self.store = store if store is not None else JobStore()
        self.coastline_builder = (
            coastline_builder if coastline_builder is not None else CoastlineCorridorBuilder()
        )
        self.satellite_ingestor = (
            satellite_ingestor if satellite_ingestor is not None else SatelliteIngestor()
        )
        self.ocean_client = ocean_client if ocean_client is not None else OpenMeteoOceanClient()

    def get_coastline_geojson(
        self,
        bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        return self.coastline_builder.get_geojson(bbox=bbox)

    def prepare_job(
        self,
        payload: PredictionRequest,
        now_utc: datetime | None = None,
    ) -> tuple[PredictionResponse, CoastlineCorridor]:
        """Synchronously validate coastline constraints (raises ValueError subclasses -> 422) and enqueue job."""
        ref_utc = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
        corridor = self.coastline_builder.build_corridor(
            point_a=(payload.point_a.lat, payload.point_a.lon),
            point_b=(payload.point_b.lat, payload.point_b.lon),
            forecast_hours=payload.forecast_hours,
        )
        start_d, end_d = payload.resolve_date_window(ref_utc)
        job_id = f"pred_{ref_utc.strftime('%Y%m%d')}_{uuid4().hex[:6]}"
        record = self.store.create_job(
            job_id=job_id,
            created_at=ref_utc,
            date_window=DateWindowInfo(start_date=start_d, end_date=end_d),
        )
        return record, corridor

    def run_job(
        self,
        job_id: str,
        payload: PredictionRequest,
        corridor: CoastlineCorridor,
    ) -> None:
        """Execute the scientific pipeline in background and persist final result or failure."""
        try:
            vp = payload.viewport_bbox
            vp_tuple = (vp.min_lon, vp.min_lat, vp.max_lon, vp.max_lat) if vp is not None else None
            scan_aoi = self.coastline_builder.resolve_scan_aoi(corridor, vp_tuple)
            ocean_bbox = self.coastline_builder.resolve_ocean_bbox(scan_aoi)
            land_mask = self.coastline_builder.resolve_land_mask(ocean_bbox) or corridor.land_wgs84

            self.store.update_stage(job_id, "running", "satellite")
            sat_result = self.satellite_ingestor.detect_sargassum(
                aoi_bbox=scan_aoi,
                date_range=payload.date_range,
                land_wgs84=land_mask,
            )

            self.store.update_stage(job_id, "running", "detecting")
            balsas = sat_result.balsas

            self.store.update_stage(job_id, "running", "ocean_field")
            campo = self.ocean_client.fetch_field(
                aoi_bbox=ocean_bbox,
                start_utc=sat_result.scene_date_utc,
                forecast_hours=payload.forecast_hours,
            )

            self.store.update_stage(job_id, "running", "simulating")
            hora_inicio = float(sat_result.scene_date_utc.hour) + float(sat_result.scene_date_utc.minute) / 60.0
            sim_result = simular_deriva_regional(
                balsas=balsas,
                campo=campo,
                corredor_wgs84=corridor.corridor_wgs84,
                scene_date_utc=sat_result.scene_date_utc,
                segment_wgs84=corridor.segment_wgs84,
                land_wgs84=land_mask,
                segment_length_km=corridor.segment_length_km,
                forecast_hours=payload.forecast_hours,
                hora_inicio=hora_inicio,
            )

            metadata = PredictionMetadata(
                scene_date_utc=sat_result.scene_date_utc.astimezone(timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                ),
                tiles_used=sat_result.tiles_used,
                forecast_hours=payload.forecast_hours,
                physics_source=campo.source_label,
                scan_bbox_wgs84=[round(x, 5) for x in scan_aoi],
            )
            summary = PredictionSummary.model_validate(sim_result.summary)
            self.store.complete_job(job_id, metadata, summary, sim_result.geojson)
        except Exception as exc:
            logger.exception("Prediction job %s failed", job_id)
            self.store.fail_job(job_id, str(exc))

    def get_job(self, job_id: str) -> PredictionResponse | None:
        return self.store.get_job(job_id)
