"""Pydantic schemas for evidence-grounded RAG answers."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class RagAnswerRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    document_id: UUID | None = None
    medicine_id: int | None = None
    ingredient_id: int | None = None
    manufacturer: str | None = Field(default=None, max_length=255)
    dosage_form: str | None = Field(default=None, max_length=100)
    document_type: str | None = Field(default=None, max_length=100)
    jurisdiction: str | None = Field(default=None, max_length=100)
    evidence_scope: Literal[
        "general", "product_specific", "composition_group", "ingredient_level",
    ] | None = None
    document_status: str | None = Field(default=None, max_length=30)
    top_k: int = Field(default=5, ge=1, le=50)


class RagAnswerResponse(BaseModel):
    request_id: str
    query: str
    status: str
    confidence: str | None = None
    answer: str
    claims: list[dict] = Field(default_factory=list)
    citations: list[dict] = Field(default_factory=list)
    source_document_titles: list[str] = Field(default_factory=list)
    page_references: list[dict] = Field(default_factory=list)
    evidence_scopes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    insufficient_evidence: bool
    conflicts: list[dict] = Field(default_factory=list)
    rejected_claims: list[dict] = Field(default_factory=list)
    evidence: list[dict] = Field(default_factory=list)
    retrieval: dict = Field(default_factory=dict)
    generation: dict = Field(default_factory=dict)
    retrieval_timestamp: str | None = None
    answer_timestamp: str
