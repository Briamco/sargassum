"""Pydantic schemas for SargazoRD REST API v1."""

from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.config import DEFAULT_GENERAL_FORECAST_HOURS, settings

JobStatus = Literal["queued", "running", "completed", "failed"]
JobStage = Literal["queued", "satellite", "detecting", "ocean_field", "simulating", "completed", "failed"]
AlertLevel = Literal["LIMPIO", "BAJO", "MEDIO", "ALTO"]
DisplayMode = Literal["corridor_impact", "viewport_drift"]


class GeoPoint(BaseModel):
    """Geographic coordinate in WGS84 degrees (strictly finite)."""

    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)


class DateRange(BaseModel):
    """Optional inclusive date range in ISO format (YYYY-MM-DD, interpreted as UTC)."""

    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_order(self) -> "DateRange":
        if self.start_date > self.end_date:
            raise ValueError("start_date must be less than or equal to end_date")
        return self


class DateWindowInfo(BaseModel):
    """Resolved UTC date window recorded on a prediction job."""

    start_date: date
    end_date: date


class ViewportBBox(BaseModel):
    """Visible map viewport bounding box in WGS84 degrees."""

    min_lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    min_lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    max_lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    max_lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_bounds(self) -> "ViewportBBox":
        if self.min_lon >= self.max_lon:
            raise ValueError("min_lon must be strictly less than max_lon")
        if self.min_lat >= self.max_lat:
            raise ValueError("min_lat must be strictly less than max_lat")
        return self


class PredictionRequest(BaseModel):
    """Request body for POST /api/v1/predictions."""

    point_a: GeoPoint
    point_b: GeoPoint
    forecast_hours: int = Field(default=DEFAULT_GENERAL_FORECAST_HOURS, ge=6, le=120)
    date_range: DateRange | None = None
    viewport_bbox: ViewportBBox | None = None

    def resolve_date_window(self, now_utc: datetime | None = None) -> tuple[date, date]:
        """Resolve the UTC search window; defaults to [today - 7 days, today]."""
        if self.date_range is not None:
            return (self.date_range.start_date, self.date_range.end_date)
        ref = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
        end_d = ref.date()
        start_d = end_d - timedelta(days=settings.default_realtime_days)
        return (start_d, end_d)


class PredictionCreatedResponse(BaseModel):
    """Response body for 202 Accepted on POST /api/v1/predictions."""

    job_id: str
    status: JobStatus
    created_at: datetime


class PredictionMetadata(BaseModel):
    """Provenance metadata for a completed prediction."""

    scene_date_utc: str
    tiles_used: list[str]
    forecast_hours: int
    physics_source: str
    scan_bbox_wgs84: list[float] | None = None


class PredictionSummary(BaseModel):
    """Operational summary for hotels and coastal managers."""

    alert_level: AlertLevel
    threatening_rafts: int = Field(..., ge=0)
    expected_area_m2: float = Field(..., ge=0.0, allow_inf_nan=False)
    expected_tons: float = Field(..., ge=0.0, allow_inf_nan=False)
    earliest_eta_hours: float | None = Field(default=None, allow_inf_nan=False)
    earliest_eta_ast: str | None = None
    earliest_eta_utc: str | None = None
    median_eta_hours: float | None = Field(default=None, allow_inf_nan=False)
    median_eta_ast: str | None = None
    median_eta_utc: str | None = None
    segment_length_km: float = Field(..., ge=0.0, allow_inf_nan=False)
    display_mode: DisplayMode = "viewport_drift"
    viewport_rafts_count: int = Field(default=0, ge=0)
    viewport_total_area_m2: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    viewport_total_tons: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    nearest_raft_id: str | None = None
    nearest_raft_distance_km: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    nearest_raft_impacts_corridor: bool = False


class PredictionResponse(BaseModel):
    """Response body for GET /api/v1/predictions/{job_id}."""

    job_id: str
    status: JobStatus
    stage: JobStage = "queued"
    created_at: datetime
    date_window: DateWindowInfo | None = None
    metadata: PredictionMetadata | None = None
    summary: PredictionSummary | None = None
    geojson: dict[str, Any] | None = None
    error: str | None = None
