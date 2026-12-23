"""Pydantic schemas for the RAG document registry."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class RagDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_hash: str
    original_filename: str
    file_type: str
    file_size_bytes: int
    source_id: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    source_category: str | None = None
    document_title: str | None = None
    country: str | None = None
    jurisdiction: str | None = None
    manufacturer: str | None = None
    brand_name: str | None = None
    active_ingredients: list[str | dict] | None = None
    strength: str | None = None
    dosage_form: str | None = None
    document_type: str | None = None
    language: str | None = None
    publication_date: date | None = None
    revision_date: date | None = None
    retrieval_date: datetime
    licence_information: str | None = None
    licence_status: str
    licence_evidence: dict | None = None
    licence_expires_at: date | None = None
    verification_status: str
    source_verification_status: str
    source_evidence: dict | None = None
    description: str | None = None
    link_status: str
    linked_medicine_ids: list[int] | None = None
    extraction_status: str
    extraction_method: str | None = None
    ocr_required: bool
    page_count: int | None = None
    created_at: datetime
    updated_at: datetime


class ExtractionSummary(BaseModel):
    pages_extracted: int = 0
    pages_ocr_required: int = 0
    pages_failed: int = 0


class RagDocumentDetailOut(RagDocumentOut):
    error_message: str | None = None
    extraction_summary: ExtractionSummary


class RagDocumentUploadResponse(BaseModel):
    duplicate: bool
    document: RagDocumentOut
    extraction_summary: ExtractionSummary


class RagDocumentListResponse(BaseModel):
    items: list[RagDocumentOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class RagDocumentStatsResponse(BaseModel):
    documents: int
    pending_review: int
    approved: int
    rejected: int
    permission_required: int
    ocr_required: int
    eligible: int
    ineligible: int = 0
    with_chunks_generated: int
    extracted: int = 0
    awaiting_source_verification: int = 0
    awaiting_licence_approval: int = 0
    awaiting_chunk_generation: int = 0
    licence_approved: int = 0
    licence_expiring_30: int = 0
    licence_expiring_7: int = 0
    licence_expired: int = 0
    blocked_due_to_licensing: int = 0


class RagDocumentPageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    page_number: int
    extraction_method: str | None = None
    character_count: int
    word_count: int
    is_scanned: bool
    ocr_required: bool
    extraction_status: str
    extraction_warning: str | None = None
    extracted_text: str | None = None


class RagDocumentPageListResponse(BaseModel):
    items: list[RagDocumentPageOut]
    total: int
    page: int
    page_size: int
    total_pages: int
