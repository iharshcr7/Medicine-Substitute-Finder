"""Versioned, section-aware chunks with full source provenance.

Every generation inserts a new `chunk_version`; older rows stay in the table
with `is_active = false`. Only one active row may exist per chunk index.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.rag_document import RagDocument
    from app.models.rag_document_page import RagDocumentPage


class RagDocumentChunk(Base):
    __tablename__ = "rag_document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "chunk_index", "chunk_version",
            name="uq_rag_document_chunks_document_chunk_version",
        ),
        Index("ix_rag_document_chunks_document_active", "document_id", "is_active"),
        # Hard guarantee: a chunk index can never have two active versions.
        Index(
            "uq_rag_document_chunks_active_index",
            "document_id", "chunk_index",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_documents.id", ondelete="CASCADE"), index=True
    )
    # Anchor page (the first page the chunk covers). page_references lists all.
    page_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_document_pages.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    chunk_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    chunk_text: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int | None] = mapped_column(Integer)
    char_count: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(255))
    section_type: Mapped[str | None] = mapped_column(String(100))
    section_hierarchy: Mapped[list | None] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    page_number: Mapped[int] = mapped_column(Integer)
    page_references: Mapped[list | None] = mapped_column(JSONB)
    source_pdf_hash: Mapped[str | None] = mapped_column(String(64))
    extraction_version: Mapped[str | None] = mapped_column(String(50))
    normalization_version: Mapped[str | None] = mapped_column(String(50))
    chunking_algorithm_version: Mapped[str | None] = mapped_column(String(50))
    generation_fingerprint: Mapped[str | None] = mapped_column(String(64))
    medicine_metadata: Mapped[dict | None] = mapped_column(JSONB)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    document: Mapped[RagDocument] = relationship(back_populates="chunks")
    page: Mapped[RagDocumentPage] = relationship(back_populates="chunks")
