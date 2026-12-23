"""HTTP routes for running and viewing deterministic RAG evaluations.

Execution is admin-only. Reads follow the existing read-role rules. Reports are
file-based and never change document, licence or medicine state.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import admin_access, read_access
from app.database.connection import get_db
from app.models.user import User
from app.schemas.rag_evaluation_schema import (
    RagEvaluationHistoryResponse,
    RagEvaluationReportResponse,
    RagEvaluationRunRequest,
)
from app.services import rag_evaluation_service

router = APIRouter(prefix="/api/v1/rag/admin/evaluations", tags=["rag-evaluation"])


def _run(operation):
    try:
        return operation()
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/run", response_model=RagEvaluationReportResponse)
def run_evaluation(payload: RagEvaluationRunRequest,
                   db: Session = Depends(get_db),
                   user: User = Depends(admin_access)) -> RagEvaluationReportResponse:
    report = _run(lambda: rag_evaluation_service.run_offline_evaluation(
        db, actor=user, reason=payload.reason,
    ))
    return RagEvaluationReportResponse(report=report)


@router.get("/latest", response_model=RagEvaluationReportResponse)
def get_latest_report(db: Session = Depends(get_db),
                      user: User = Depends(read_access)) -> RagEvaluationReportResponse:
    report = rag_evaluation_service.latest_report()
    if report is None:
        raise HTTPException(status_code=404, detail="No evaluation report exists yet")
    return RagEvaluationReportResponse(report=report)


@router.get("/history", response_model=RagEvaluationHistoryResponse)
def get_history(db: Session = Depends(get_db),
                user: User = Depends(read_access)) -> RagEvaluationHistoryResponse:
    return RagEvaluationHistoryResponse(
        items=rag_evaluation_service.list_reports()
    )
