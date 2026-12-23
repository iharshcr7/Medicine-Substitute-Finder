from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.data_source import DataSource
    from app.models.medicine import Medicine


class PriceHistory(Base):
    __tablename__ = "price_history"
    __table_args__ = (
        UniqueConstraint(
            "medicine_id",
            "data_source_id",
            "effective_date",
            name="uq_price_history_medicine_source_date",
        ),
        CheckConstraint("mrp >= 0", name="ck_price_history_mrp_non_negative"),
        CheckConstraint(
            "price_per_unit >= 0", name="ck_price_history_unit_price_non_negative"
        ),
        Index("ix_price_history_medicine_effective_date", "medicine_id", "effective_date"),
        Index("uq_price_history_source_price_id", "source_price_id", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    medicine_id: Mapped[int] = mapped_column(
        ForeignKey("medicines.id", ondelete="CASCADE"), index=True
    )
    mrp: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    # NULL when pack information is not validated enough to derive a unit price.
    price_per_unit: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    currency: Mapped[str] = mapped_column(String(3))
    effective_date: Mapped[date] = mapped_column(Date)
    # "source" when the date comes from the source, "ingestion_date" when the
    # source had no trustworthy date and the import date is used as a proxy.
    effective_date_basis: Mapped[str] = mapped_column(
        String(30), default="source", server_default="source"
    )
    # Stable key of the source price record; prevents duplicate prices on reruns.
    source_price_id: Mapped[str | None] = mapped_column(String(255))
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    medicine: Mapped[Medicine] = relationship(back_populates="price_history")
    data_source: Mapped[DataSource] = relationship(back_populates="price_history")
