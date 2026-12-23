"""Pydantic schemas for embedding administration and evidence retrieval."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.rag_review_schema import ReviewActionRequest

EvidenceScope = Literal[
    "general", "product_specific", "composition_group", "ingredient_level",
]


# --------------------------------------------------------------------- retrieval


class RetrievalRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    document_id: UUID | None = None
    medicine_id: int | None = None
    ingredient_id: int | None = None
    manufacturer: str | None = Field(default=None, max_length=255)
    dosage_form: str | None = Field(default=None, max_length=100)
    document_type: str | None = Field(default=None, max_length=100)
    jurisdiction: str | None = Field(default=None, max_length=100)
    evidence_scope: EvidenceScope | None = None
    document_status: str | None = Field(default=None, max_length=30)
    top_k: int = Field(default=5, ge=1, le=50)
    keyword_candidates: int | None = Field(default=None, ge=0, le=100)
    vector_candidates: int | None = Field(default=None, ge=0, le=100)
    rrf_k: int | None = Field(default=None, ge=1, le=1000)


class RetrievalResultOut(BaseModel):
    rank: int
    chunk_id: str
    document_id: str
    document_title: str
    source_name: str | None = None
    jurisdiction: str | None = None
    document_type: str | None = None
    page_references: list[dict]
    page_numbers: list[int]
    section: str | None = None
    section_type: str | None = None
    section_hierarchy: list[str] = Field(default_factory=list)
    chunk_version: int
    chunk_text: str
    evidence_scopes: list[str]
    medicine_associations: list[dict]
    retrieval_method: str
    keyword_rank: int | None = None
    keyword_score: float | None = None
    vector_rank: int | None = None
    vector_similarity: float | None = None
    hybrid_score: float
    eligibility: dict


class RetrievalResponse(BaseModel):
    query: str
    filters: dict
    results: list[RetrievalResultOut]
    counts: dict
    config: dict
    vector_backend: str
    model_name: str | None = None
    model_version: str | None = None
    warnings: list[str] = Field(default_factory=list)
    retrieval_timestamp: str


# --------------------------------------------------------------------- embeddings


class EmbeddingGenerateRequest(ReviewActionRequest):
    force: bool = False


class EmbeddingGenerateResponse(BaseModel):
    job_id: UUID
    document_id: UUID
    model_name: str
    model_version: str
    dimension: int
    chunks_total: int
    chunks_embedded: int
    chunks_skipped: int
    chunks_failed: int


class EmbeddingJobOut(BaseModel):
    id: str
    status: str
    model_name: str | None = None
    model_version: str | None = None
    dimension: int | None = None
    chunks_total: int
    chunks_embedded: int
    chunks_skipped: int
    chunks_failed: int
    error: str | None = None
    actor_identifier: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class EmbeddingModelOut(BaseModel):
    enabled: bool
    provider: str | None = None
    model_name: str | None = None
    model_version: str | None = None
    dimension: int | None = None
    batch_size: int | None = None
    device: str | None = None
    available: bool
    error: str | None = None


class EmbeddingStatusResponse(BaseModel):
    document_id: str
    readiness_state: str | None = None
    retrieval_ready: bool
    blocking_reasons: list[str]
    warnings: list[str]
    eligible_chunks: int
    embedded_chunks: int
    pending_embeddings: int
    failed_embeddings: int
    obsolete_embeddings: int
    inactive_embeddings: int
    active_embeddings_all_models: int
    model: EmbeddingModelOut
    last_generation: str | None = None
    last_job: EmbeddingJobOut | None = None


class EmbeddingValidateRequest(ReviewActionRequest):
    pass


class EmbeddingInvalidItemOut(BaseModel):
    embedding_id: str
    chunk_id: str
    reasons: list[str]


class EmbeddingValidateResponse(BaseModel):
    document_id: str
    valid: bool
    checked: int
    invalidated: int
    details: list[EmbeddingInvalidItemOut]
    model_name: str | None = None
    model_version: str | None = None
    dimension: int | None = None


class EmbeddingModelCountOut(BaseModel):
    model_name: str
    model_version: str
    dimension: int
    is_active: bool
    count: int


class EmbeddingStatsResponse(BaseModel):
    documents_with_embeddings: int
    eligible_documents: int
    eligible_chunks: int
    active_embeddings: int
    current_model_embeddings: int
    pending_embeddings: int
    inactive_embeddings: int
    obsolete_embeddings: int
    failed_jobs: int
    model: EmbeddingModelOut
    by_model: list[EmbeddingModelCountOut]
    last_job: EmbeddingJobOut | None = None


class EmbeddingReprocessRequest(ReviewActionRequest):
    limit: int = Field(default=10, ge=1, le=20)


class EmbeddingReprocessResponse(BaseModel):
    documents_attempted: int
    succeeded: int
    failed: int
    results: list[dict]
