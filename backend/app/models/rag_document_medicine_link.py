"""Explicit document-to-medicine links with review state."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.medicine import Medicine
    from app.models.rag_document import RagDocument

LINK_TYPES = ("product_level", "composition_group", "ingredient_level")
LINK_REVIEW_STATUSES = ("pending_review", "approved", "rejected", "revoked")


class RagDocumentMedicineLink(Base):
    __tablename__ = "rag_document_medicine_links"
    __table_args__ = (
        # One active link per document/medicine; rejected and revoked history remains.
        Index(
            "uq_rag_document_medicine_links_active",
            "document_id",
            "medicine_id",
            unique=True,
            postgresql_where=text(
                "link_status IN ('pending_review', 'approved')"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rag_documents.id", ondelete="CASCADE"), index=True
    )
    medicine_id: Mapped[int] = mapped_column(
        ForeignKey("medicines.id", ondelete="CASCADE"), index=True
    )
    link_type: Mapped[str] = mapped_column(String(50))
    match_basis: Mapped[dict] = mapped_column(JSONB)
    link_status: Mapped[str] = mapped_column(
        String(30), default="pending_review", server_default="pending_review"
    )
    reviewed_by: Mapped[str] = mapped_column(String(255))
    review_reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    document: Mapped[RagDocument] = relationship(back_populates="medicine_links")
    medicine: Mapped[Medicine] = relationship()
