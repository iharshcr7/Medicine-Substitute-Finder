"""Pydantic schemas for the RAG review, linking and chunking workflow."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.medicine_schema import MedicineSearchItem
from app.schemas.rag_document_schema import RagDocumentOut

LicenceDecision = Literal[
    "approved", "restricted", "rejected", "permission_required", "expired", "revoked",
]
SourceClassification = Literal["product_specific", "general_safety"]
LinkType = Literal["product_level", "composition_group", "ingredient_level"]


class ReviewActionRequest(BaseModel):
    reason: str = Field(min_length=1)


class ApproveRequest(ReviewActionRequest):
    extraction_limitations_acknowledged: bool = False


class LicensingReviewRequest(ReviewActionRequest):
    licence_status: LicenceDecision
    evidence_reference: str = Field(min_length=1)
    source_url: str | None = None


class SourceVerificationRequest(ReviewActionRequest):
    source_authentic: bool
    source_category: str = Field(min_length=1, max_length=50)
    country: str = Field(min_length=1, max_length=100)
    jurisdiction: str = Field(min_length=1, max_length=100)
    classification: SourceClassification


class MetadataUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1)
    source_id: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    source_category: str | None = None
    document_title: str | None = None
    country: str | None = None
    jurisdiction: str | None = None
    manufacturer: str | None = None
    brand_name: str | None = None
    active_ingredients: list[Any] | None = None
    strength: str | None = None
    dosage_form: str | None = None
    document_type: str | None = None
    language: str | None = None
    publication_date: date | None = None
    revision_date: date | None = None
    description: str | None = None


class SourceEvidenceRequest(ReviewActionRequest):
    official_source_url: str = Field(min_length=1)
    publisher: str = Field(min_length=1, max_length=255)
    source_document_reference: str | None = None
    publication_information: str | None = None
    evidence_notes: str | None = None


class PermissionScope(BaseModel):
    storage: bool | None = None
    extraction: bool | None = None
    normalization: bool | None = None
    chunking: bool | None = None
    indexing: bool | None = None
    retrieval: bool | None = None
    intended_use: bool | None = None
    # Claimed external (LLM) processing permission. A claim alone never
    # authorizes processing; it additionally requires an explicit reviewer
    # decision via ExternalProcessingReviewRequest.
    external_processing: bool | None = None


class LicenceEvidenceRequest(ReviewActionRequest):
    licence_name: str = Field(min_length=1, max_length=255)
    permission_granted_by: str = Field(min_length=1, max_length=255)
    permitted_usage: str = Field(min_length=1)
    permission_scopes: PermissionScope = Field(default_factory=PermissionScope)
    jurisdiction: str | None = None
    permitted_user_groups: str | None = None
    permission_start_date: date | None = None
    licence_url: str | None = None
    permission_document_reference: str | None = None
    permission_date: date | None = None
    commercial_restrictions: str | None = None
    expiration_date: date | None = None
    reviewer_notes: str | None = None


class ExternalProcessingReviewRequest(ReviewActionRequest):
    decision: Literal["approved", "rejected", "revoked"]


class ReviewOut(BaseModel):
    id: UUID
    reviewer_identifier: str
    actor_user_id: int | None = None
    actor_role: str | None = None
    review_action: str
    previous_status: str | None = None
    new_status: str
    review_reason: str
    reviewed_at: datetime
    metadata: dict | None = None


class ReviewStateResponse(BaseModel):
    document: RagDocumentOut
    verification_status: str
    licence_status: str
    source_verification_status: str
    link_status: str
    reviews: list[ReviewOut]


class MedicineLinkCreateRequest(BaseModel):
    medicine_id: int
    link_type: LinkType
    reason: str = Field(min_length=1)


class MedicineLinkActionRequest(BaseModel):
    reason: str = Field(min_length=1)


class LinkedIngredientOut(BaseModel):
    name: str
    strength_value: Decimal
    strength_unit: str
    denominator_value: Decimal | None = None
    denominator_unit: str | None = None


class LinkedMedicineOut(BaseModel):
    id: int
    source_product_id: str | None = None
    brand_name: str
    generic_name: str | None = None
    manufacturer: str
    dosage_form: str
    pack_size: str | None = None
    ingredients: list[LinkedIngredientOut] = Field(default_factory=list)


class MedicineLinkOut(BaseModel):
    id: UUID
    document_id: UUID
    medicine: LinkedMedicineOut
    link_type: str
    match_basis: dict
    link_status: str
    reviewed_by: str
    review_reason: str
    created_at: datetime
    updated_at: datetime


class MedicineLinkListResponse(BaseModel):
    document_id: UUID
    link_status: str
    items: list[MedicineLinkOut]


class MedicineCandidateListResponse(BaseModel):
    items: list[MedicineSearchItem]
    total: int
    page: int
    page_size: int
    total_pages: int
    note: str = (
        "Candidate discovery only. Link creation validates brand, manufacturer, "
        "dosage form, composition and strengths strictly; no fuzzy linking."
    )


class ChunkGenerateRequest(ReviewActionRequest):
    target_tokens: int = Field(600, ge=100, le=2000)
    overlap_tokens: int = Field(75, ge=0, le=500)


class ChunkGenerateResponse(BaseModel):
    document_id: UUID
    chunk_version: int
    chunks_created: int
    chunks_rejected: int = 0
    chunks_deactivated: int
    pages_used: int
    pages_excluded: int
    normalization_version: str | None = None
    chunking_algorithm_version: str | None = None
    generation_fingerprint: str | None = None
    evidence_scopes: list[str] = Field(default_factory=list)


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID | None = None
    page_id: UUID | None = None
    chunk_index: int
    chunk_version: int
    is_active: bool
    page_number: int
    section: str | None = None
    section_type: str | None = None
    section_hierarchy: list[str] | None = None
    page_references: list[dict] | None = None
    token_count: int | None = None
    char_count: int | None = None
    content_hash: str
    source_pdf_hash: str | None = None
    extraction_version: str | None = None
    normalization_version: str | None = None
    chunking_algorithm_version: str | None = None
    generation_fingerprint: str | None = None
    medicine_metadata: dict | None = None
    superseded_at: datetime | None = None
    chunk_text: str


class ChunkListResponse(BaseModel):
    items: list[ChunkOut]
    total: int
    page: int
    page_size: int
    total_pages: int


class ChunkVersionOut(BaseModel):
    chunk_version: int
    total_chunks: int
    active_chunks: int
    created_at: datetime | None = None
    superseded_at: datetime | None = None
    generation_fingerprint: str | None = None
    chunking_algorithm_version: str | None = None
    normalization_version: str | None = None
    is_current: bool


class ChunkVersionListResponse(BaseModel):
    document_id: UUID
    current_version: int | None = None
    items: list[ChunkVersionOut]


class ChunkValidationRequest(ReviewActionRequest):
    pass


class ChunkValidationItemOut(BaseModel):
    chunk_id: str
    chunk_version: int
    valid: bool
    blocking_reasons: list[str]
    warnings: list[str]


class ChunkIntegrityOut(BaseModel):
    valid: bool
    blocking_reasons: list[str]


class ChunkValidationOut(BaseModel):
    valid: bool
    document_id: str
    chunk_id: str | None = None
    chunk_version: int | None = None
    blocking_reasons: list[str]
    warnings: list[str]
    validation_timestamp: str
    validation_version: str
    chunks: list[ChunkValidationItemOut]
    chunk_integrity: ChunkIntegrityOut
    medicine_metadata: dict
    generation_fingerprint: str
    normalization_version: str
    chunking_algorithm_version: str
    retrieval_state: str | None = None


class RetrievalReadinessOut(BaseModel):
    document_id: str
    state: str
    retrieval_ready: bool
    chunk_version: int | None = None
    blocking_reasons: list[str]
    warnings: list[str]
    validation_timestamp: str
    chunk_validation: ChunkValidationOut


class EligibilityResponse(BaseModel):
    document_id: str
    eligible: bool
    reasons: list[str]
    evidence_scopes: list[str]
    approved_link_types: list[str]
    chunks: dict


class SourceUrlCheckRequest(ReviewActionRequest):
    url: str | None = None


class SourceUrlCheckOut(BaseModel):
    document_id: UUID
    source_verification_status: str
    url_check: dict


class ReadinessSectionOut(BaseModel):
    passed: bool
    blocking_reasons: list[str]
    warnings: list[str]


class DocumentReadinessOut(BaseModel):
    document_id: str
    document_status: dict
    eligible: bool
    blocking_reasons: list[str]
    warnings: list[str]
    validation_timestamp: str
    sections: dict[str, ReadinessSectionOut]
    evidence_scopes: list[str]


class LicenceExpiryItemOut(BaseModel):
    document_id: UUID
    original_filename: str
    document_title: str | None = None
    licence_status: str
    licence_expires_at: date
    days_remaining: int
    bucket: str


class LicenceMonitorListResponse(BaseModel):
    items: list[LicenceExpiryItemOut]
    last_run: dict | None = None


class LicenceMonitorSummaryOut(BaseModel):
    scanned: int
    expiring: int
    expired: int
    updated: int
    failed: int
    warnings: int
    already_processed: int
    trigger: str
    run_at: str
    documents: list[dict]
    errors: list[dict]
