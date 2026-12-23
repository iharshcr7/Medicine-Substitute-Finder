"""Registered medicine-information documents for the RAG pipeline."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.rag_document_chunk import RagDocumentChunk
    from app.models.rag_document_medicine_link import RagDocumentMedicineLink
    from app.models.rag_document_page import RagDocumentPage
    from app.models.rag_document_review import RagDocumentReview

# Allowed string values (kept here so routes, services and tests share them).
REVIEW_STATUSES = (
    "pending_review", "approved", "rejected", "changes_requested", "revoked",
)
LICENCE_STATUSES = (
    "unreviewed", "permission_required", "evidence_submitted", "approved",
    "restricted", "rejected", "expired", "revoked",
)
SOURCE_VERIFICATION_STATUSES = (
    "unreviewed", "evidence_submitted", "verified", "rejected",
)
# A licence must explicitly permit every stage of the intended RAG workflow.
REQUIRED_PERMISSION_SCOPES = (
    "storage", "extraction", "normalization", "chunking", "indexing",
    "retrieval", "intended_use",
)
LINK_STATUSES = (
    "unlinked", "ingredient_level", "composition_group", "product_level", "manual_review",
)
EXTRACTION_STATUSES = ("pending", "processing", "completed", "partial", "failed")


class RagDocument(Base):
    __tablename__ = "rag_documents"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    original_filename: Mapped[str] = mapped_column(String(500))
    storage_path: Mapped[str] = mapped_column(Text)
    file_type: Mapped[str] = mapped_column(String(30))
    file_size_bytes: Mapped[int] = mapped_column(BigInteger)

    source_id: Mapped[str | None] = mapped_column(String(100))
    source_name: Mapped[str | None] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(Text)
    source_category: Mapped[str | None] = mapped_column(String(50))
    document_title: Mapped[str | None] = mapped_column(String(500))
    country: Mapped[str | None] = mapped_column(String(100))
    jurisdiction: Mapped[str | None] = mapped_column(String(100))
    manufacturer: Mapped[str | None] = mapped_column(String(255))
    brand_name: Mapped[str | None] = mapped_column(String(255))
    active_ingredients: Mapped[list | None] = mapped_column(JSONB)
    strength: Mapped[str | None] = mapped_column(String(255))
    dosage_form: Mapped[str | None] = mapped_column(String(100))
    document_type: Mapped[str | None] = mapped_column(String(100))
    language: Mapped[str | None] = mapped_column(String(50))
    publication_date: Mapped[date | None] = mapped_column(Date)
    revision_date: Mapped[date | None] = mapped_column(Date)
    retrieval_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    licence_information: Mapped[str | None] = mapped_column(Text)
    licence_status: Mapped[str] = mapped_column(
        String(30), default="unreviewed", server_default="unreviewed"
    )
    licence_evidence: Mapped[dict | None] = mapped_column(JSONB)
    licence_expires_at: Mapped[date | None] = mapped_column(Date)
    verification_status: Mapped[str] = mapped_column(
        String(30), default="pending_review", server_default="pending_review"
    )
    source_verification_status: Mapped[str] = mapped_column(
        String(30), default="unreviewed", server_default="unreviewed"
    )
    source_evidence: Mapped[dict | None] = mapped_column(JSONB)
    description: Mapped[str | None] = mapped_column(Text)
    link_status: Mapped[str] = mapped_column(
        String(30), default="unlinked", server_default="unlinked"
    )
    linked_medicine_ids: Mapped[list | None] = mapped_column(JSONB)

    extraction_status: Mapped[str] = mapped_column(
        String(30), default="pending", server_default="pending"
    )
    extraction_method: Mapped[str | None] = mapped_column(String(50))
    ocr_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    page_count: Mapped[int | None] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    pages: Mapped[list[RagDocumentPage]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    chunks: Mapped[list[RagDocumentChunk]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    reviews: Mapped[list[RagDocumentReview]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RagDocumentReview.reviewed_at",
    )
    medicine_links: Mapped[list[RagDocumentMedicineLink]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
