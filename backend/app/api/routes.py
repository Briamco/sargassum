"""REST API v1 routes for SargazoRD Coastline Predictor."""

from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status

from app.core.coastline import CoastlineDistanceError, InvalidSegmentLengthError
from app.schemas.prediction import (
    PredictionCreatedResponse,
    PredictionRequest,
    PredictionResponse,
)
from app.services.jobs import PredictionOrchestrator

router = APIRouter(tags=["predictions"])


def _get_orchestrator(request: Request) -> PredictionOrchestrator:
    return request.app.state.orchestrator


@router.get("/coastline", status_code=status.HTTP_200_OK)
def get_coastline(
    request: Request,
    min_lon: float | None = None,
    min_lat: float | None = None,
    max_lon: float | None = None,
    max_lat: float | None = None,
) -> dict[str, Any]:
    """Return coastline GeoJSON for an optional bbox (or legacy local fallback when omitted)."""
    params = (min_lon, min_lat, max_lon, max_lat)
    if any(p is not None for p in params):
        if any(p is None for p in params):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="All four bbox parameters (min_lon, min_lat, max_lon, max_lat) are required together",
            )
        if min_lon >= max_lon or min_lat >= max_lat:  # type: ignore[operator]
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="min_lon/min_lat must be strictly less than max_lon/max_lat",
            )
        bbox = (float(min_lon), float(min_lat), float(max_lon), float(max_lat))  # type: ignore[arg-type]
        return _get_orchestrator(request).get_coastline_geojson(bbox=bbox)
    return _get_orchestrator(request).get_coastline_geojson()


@router.post(
    "/predictions",
    response_model=PredictionCreatedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_prediction(
    payload: PredictionRequest,
    background_tasks: BackgroundTasks,
    request: Request,
) -> PredictionCreatedResponse:
    orchestrator = _get_orchestrator(request)
    try:
        record, corridor = orchestrator.prepare_job(payload)
    except (CoastlineDistanceError, InvalidSegmentLengthError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    background_tasks.add_task(orchestrator.run_job, record.job_id, payload, corridor)

    return PredictionCreatedResponse(
        job_id=record.job_id,
        status=record.status,
        created_at=record.created_at,
    )


@router.get(
    "/predictions/{job_id}",
    response_model=PredictionResponse,
    status_code=status.HTTP_200_OK,
)
def get_prediction(job_id: str, request: Request) -> PredictionResponse:
    job = _get_orchestrator(request).get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Prediction job '{job_id}' not found",
        )
    return job
