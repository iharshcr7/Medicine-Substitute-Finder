"""Versioned chunk embeddings.

The deployment's PostgreSQL has no pgvector extension, so vectors are stored as
JSONB and compared with an exact cosine scan in the retrieval service. The
table is deliberately model/version-scoped so a vector index (pgvector) can be
added later without changing the embedding or chunk relationships.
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.rag_document import RagDocument
    from app.models.rag_document_chunk import RagDocumentChunk


class RagChunkEmbedding(Base):
    __tablename__ = "rag_chunk_embeddings"
    __table_args__ = (
        Index(
            "ix_rag_chunk_embeddings_document_active",
            "document_id", "is_active",
        ),
        # One active embedding per chunk and model version.
        Index(
            "uq_rag_chunk_embeddings_active",
            "chunk_id", "model_name", "model_version",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_document_chunks.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_documents.id", ondelete="CASCADE"), index=True
    )
    model_name: Mapped[str] = mapped_column(String(255))
    model_version: Mapped[str] = mapped_column(String(100))
    dimension: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list] = mapped_column(JSONB)
    # Hash of the chunk content + fingerprint + model identity: skip unchanged.
    input_hash: Mapped[str] = mapped_column(String(64))
    chunk_version: Mapped[int] = mapped_column(Integer)
    generation_fingerprint: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    chunk: Mapped[RagDocumentChunk] = relationship()
    document: Mapped[RagDocument] = relationship()
