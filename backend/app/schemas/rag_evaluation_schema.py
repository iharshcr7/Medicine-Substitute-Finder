"""Pydantic schemas for the RAG evaluation report API."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.rag_review_schema import ReviewActionRequest


class RagEvaluationRunRequest(ReviewActionRequest):
    pass


class RagEvaluationReportResponse(BaseModel):
    report: dict


class RagEvaluationHistoryItem(BaseModel):
    file: str
    generated_at: str | None = None
    status: str | None = None
    cases_total: int | None = None
    cases_failed: int | None = None
    provider: str | None = None


class RagEvaluationHistoryResponse(BaseModel):
    items: list[RagEvaluationHistoryItem] = Field(default_factory=list)
