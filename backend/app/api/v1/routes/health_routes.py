"""Health endpoint for the medicine API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.schemas.medicine_schema import HealthCounts, HealthResponse
from app.services import medicine_search_service as service

router = APIRouter(prefix="/api/v1/medicines", tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
)
def health(response: Response, db: Session = Depends(get_db)) -> HealthResponse:
    try:
        counts = service.database_counts(db)
    except Exception:
        # Never leak connection details or credentials in the response.
        response.status_code = 503
        return HealthResponse(
            status="degraded", database="unavailable", counts=HealthCounts()
        )
    return HealthResponse(
        status="ok", database="connected", counts=HealthCounts(**counts)
    )
