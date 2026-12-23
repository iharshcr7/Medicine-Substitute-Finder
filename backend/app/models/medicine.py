from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.dosage_form import DosageForm
    from app.models.ingredient import Ingredient
    from app.models.manufacturer import Manufacturer
    from app.models.price_history import PriceHistory


class Medicine(Base):
    __tablename__ = "medicines"
    # Brand + manufacturer + pack is not unique: source variants share it.
    __table_args__ = (
        Index("uq_medicines_source_product_id", "source_product_id", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Source-scoped product ID for idempotent imports and traceability.
    source_product_id: Mapped[str | None] = mapped_column(String(100))
    brand_name: Mapped[str] = mapped_column(String(255), index=True)
    generic_name: Mapped[str] = mapped_column(String(255), index=True)
    manufacturer_id: Mapped[int] = mapped_column(ForeignKey("manufacturers.id"))
    dosage_form_id: Mapped[int] = mapped_column(ForeignKey("dosage_forms.id"))
    release_type: Mapped[str] = mapped_column(String(50))
    prescription_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    pack_size: Mapped[str] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    manufacturer: Mapped[Manufacturer] = relationship(back_populates="medicines")
    dosage_form: Mapped[DosageForm] = relationship(back_populates="medicines")
    ingredients: Mapped[list[Ingredient]] = relationship(
        back_populates="medicine",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    price_history: Mapped[list[PriceHistory]] = relationship(
        back_populates="medicine",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
