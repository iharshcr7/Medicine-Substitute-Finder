"""Page-level extraction results for registered RAG documents."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.rag_document import RagDocument
    from app.models.rag_document_chunk import RagDocumentChunk

PAGE_EXTRACTION_STATUSES = ("completed", "ocr_required", "failed")
# OCR lifecycle is separate from the native extraction result.
OCR_STATUSES = (
    "not_required", "pending", "processing", "completed", "low_confidence", "failed",
)
OCR_REVIEW_STATUSES = (
    "not_required", "pending_review", "review_required", "approved", "rejected",
)


class RagDocumentPage(Base):
    __tablename__ = "rag_document_pages"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "page_number", name="uq_rag_document_pages_document_page"
        ),
        Index(
            "ix_rag_document_pages_document_ocr_status",
            "document_id", "ocr_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_documents.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer)
    # extracted_text is the immutable original extraction; normalized_text is
    # the derived, separately versioned copy used for chunking.
    extracted_text: Mapped[str | None] = mapped_column(Text)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    normalization_version: Mapped[str | None] = mapped_column(String(50))
    normalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    normalization_metadata: Mapped[dict | None] = mapped_column(JSONB)
    extraction_method: Mapped[str | None] = mapped_column(String(50))
    character_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    word_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    is_scanned: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    ocr_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    # OCR evidence is stored beside the native extraction, never in it.
    ocr_status: Mapped[str] = mapped_column(
        String(30), default="not_required", server_default="not_required"
    )
    ocr_engine: Mapped[str | None] = mapped_column(String(50))
    ocr_engine_version: Mapped[str | None] = mapped_column(String(50))
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    ocr_language: Mapped[str | None] = mapped_column(String(20))
    ocr_processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ocr_metadata: Mapped[dict | None] = mapped_column(JSONB)
    ocr_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ocr_review_status: Mapped[str] = mapped_column(
        String(30), default="not_required", server_default="not_required"
    )
    ocr_reviewed_by: Mapped[str | None] = mapped_column(String(255))
    ocr_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ocr_review_notes: Mapped[str | None] = mapped_column(Text)
    corrected_text: Mapped[str | None] = mapped_column(Text)
    extraction_status: Mapped[str] = mapped_column(String(30), index=True)
    extraction_warning: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    document: Mapped[RagDocument] = relationship(back_populates="pages")
    chunks: Mapped[list[RagDocumentChunk]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
