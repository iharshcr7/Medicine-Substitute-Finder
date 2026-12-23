from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.medicine import Medicine


class Ingredient(Base):
    __tablename__ = "ingredients"
    __table_args__ = (
        UniqueConstraint("medicine_id", "name", name="uq_ingredients_medicine_name"),
        CheckConstraint("strength_value > 0", name="ck_ingredients_strength_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    medicine_id: Mapped[int] = mapped_column(
        ForeignKey("medicines.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    strength_value: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    strength_unit: Mapped[str] = mapped_column(String(20))
    denominator_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    denominator_unit: Mapped[str | None] = mapped_column(String(30))

    medicine: Mapped[Medicine] = relationship(back_populates="ingredients")
