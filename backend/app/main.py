"""FastAPI application entrypoint with strict NaN-free JSON serialization."""

import json
import math
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router as v1_router
from app.config import settings
from app.services.jobs import PredictionOrchestrator


def _sanitize_json_value(value: Any) -> Any:
    """Replace non-finite floats and exceptions recursively for strict JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, Exception):
        return str(value)
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_json_value(v) for v in value]
    return value


class StrictJSONResponse(JSONResponse):
    """JSONResponse that strictly forbids NaN/Infinity tokens."""

    def render(self, content: Any) -> bytes:
        return json.dumps(
            content,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")


def create_app(orchestrator: PredictionOrchestrator | None = None) -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        default_response_class=StrictJSONResponse,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> StrictJSONResponse:
        safe_errors = jsonable_encoder(_sanitize_json_value(list(exc.errors())))
        return StrictJSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": safe_errors},
        )

    app.state.orchestrator = (
        orchestrator if orchestrator is not None else PredictionOrchestrator()
    )

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(v1_router, prefix=settings.api_prefix)
    return app


app = create_app()
