"""Pydantic schemas for the OCR processing and review workflow."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.rag_review_schema import ReviewActionRequest


class OcrProcessRequest(ReviewActionRequest):
    page_ids: list[UUID] | None = None
    force: bool = False


class OcrReprocessRequest(ReviewActionRequest):
    pass


class OcrReviewRequest(ReviewActionRequest):
    decision: Literal["approve", "reject", "correct"]
    corrected_text: str | None = None
    notes: str | None = Field(default=None, max_length=2000)


class OcrProcessResponse(BaseModel):
    document_id: UUID
    engine: str | None = None
    engine_version: str | None = None
    pages_targeted: int
    pages_processed: int
    pages_failed: int
    pages_low_confidence: int
    pages_remaining: int
    chunks_invalidated: int
    pages: list[dict] = Field(default_factory=list)
    failures: list[dict] = Field(default_factory=list)


class OcrEngineInfo(BaseModel):
    name: str
    version: str | None = None
    available: bool
    error: str | None = None


class OcrThresholds(BaseModel):
    high_confidence: float
    medium_confidence: float


class OcrPageSummary(BaseModel):
    page_id: UUID
    page_number: int
    ocr_status: str
    ocr_review_status: str
    confidence: float | None = None
    confidence_tier: str | None = None
    engine: str | None = None
    engine_version: str | None = None
    language: str | None = None
    processed_at: str | None = None
    ocr_version: int
    warnings: int
    critical_warnings: int
    usable: bool


class OcrStatusResponse(BaseModel):
    document_id: UUID
    ocr_required_pages: int
    page: int
    page_size: int
    total_pages: int
    engine: OcrEngineInfo
    thresholds: OcrThresholds
    status_counts: dict[str, int]
    review_counts: dict[str, int]
    pages: list[OcrPageSummary]


class OcrPageDetailResponse(BaseModel):
    document_id: str
    page_id: str
    page_number: int
    ocr_required: bool
    native_extraction_status: str
    native_extraction_method: str | None = None
    native_extracted_text: str | None = None
    ocr_status: str
    ocr_review_status: str
    ocr_engine: str | None = None
    ocr_engine_version: str | None = None
    ocr_confidence: float | None = None
    ocr_language: str | None = None
    ocr_processed_at: str | None = None
    ocr_version: int
    ocr_text: str | None = None
    corrected_text: str | None = None
    effective_text: str
    usable: bool
    preprocessing: list[str] = Field(default_factory=list)
    validation_warnings: list[dict] = Field(default_factory=list)
    last_failure: dict | None = None
    review: dict
    previous_runs: list[dict] = Field(default_factory=list)
    corrections: list[dict] = Field(default_factory=list)
    normalization: dict
