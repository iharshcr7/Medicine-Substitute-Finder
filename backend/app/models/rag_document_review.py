"""Append-only human review audit records for RAG documents."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.rag_document import RagDocument

REVIEW_ACTIONS = (
    "submitted_for_review",
    "approved",
    "rejected",
    "changes_requested",
    "revoked",
    "licensing_verified",
    "licensing_rejected",
    "source_verified",
    "source_rejected",
    "medicine_link_added",
    "medicine_link_removed",
    "medicine_link_rejected",
    "chunks_generated",
    "document_normalized",
    "chunk_generation_started",
    "chunk_generation_completed",
    "chunk_generation_failed",
    "chunk_version_superseded",
    "chunk_validation_completed",
    "chunk_validation_failed",
    "retrieval_readiness_changed",
    "embedding_generation_started",
    "embedding_generation_completed",
    "embedding_generation_failed",
    "embedding_invalidated",
    "metadata_updated",
    "source_evidence_submitted",
    "licence_evidence_submitted",
    "source_url_checked",
    "readiness_validated",
    "licence_expiring",
    "licence_expired",
    "eligibility_changed",
)


class RagDocumentReview(Base):
    """One immutable review event. Never updated or deleted through the API."""

    __tablename__ = "rag_document_reviews"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_documents.id", ondelete="CASCADE"), index=True
    )
    reviewer_identifier: Mapped[str] = mapped_column(String(255))
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_role: Mapped[str | None] = mapped_column(String(30))
    review_action: Mapped[str] = mapped_column(String(50))
    previous_status: Mapped[str | None] = mapped_column(String(50))
    new_status: Mapped[str] = mapped_column(String(50))
    review_reason: Mapped[str] = mapped_column(Text)
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Python attribute renamed because `metadata` is reserved by SQLAlchemy.
    review_metadata: Mapped[dict | None] = mapped_column("metadata", JSONB)

    document: Mapped[RagDocument] = relationship(back_populates="reviews")
