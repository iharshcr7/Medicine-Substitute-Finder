"""Transactional, idempotent import of eligible Revooda records.

Idempotency keys:
- medicines.source_product_id (unique): one medicine per source product.
- price_history.source_price_id (unique): one price row per source price.

Each record runs in its own savepoint inside a batch transaction. A failed
record is rolled back alone and logged; a failed batch is rolled back whole.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.mapping import (
    CURRENCY,
    EFFECTIVE_DATE_BASIS_INGESTION,
    RELEASE_TYPE_UNSPECIFIED,
    SOURCE_LICENSE,
    SOURCE_NAME,
    SOURCE_TYPE,
    SOURCE_URL,
    generic_name,
    price_source_id,
)
from app.ingestion.reader import DatasetBundle, MedicineRecord
from app.models import (
    DataSource,
    DosageForm,
    Ingredient,
    Manufacturer,
    Medicine,
    PriceHistory,
)

logger = logging.getLogger(__name__)


@dataclass
class RecordOutcome:
    imported_medicines: int = 0
    imported_ingredients: int = 0
    imported_prices: int = 0
    duplicate_medicine: bool = False
    duplicate_price: bool = False


@dataclass
class ImportStats:
    eligible_records: int = 0
    selected_records: int = 0
    imported_medicines: int = 0
    imported_ingredients: int = 0
    imported_prices: int = 0
    duplicate_medicines_skipped: int = 0
    duplicate_prices_skipped: int = 0
    validation_skipped: int = 0
    excluded: dict[str, int] = field(default_factory=dict)
    skipped_records: list[dict] = field(default_factory=list)
    failed_records: list[dict] = field(default_factory=list)
    batches_total: int = 0
    batches_committed: int = 0
    batches_rolled_back: int = 0

    def add_outcome(self, outcome: RecordOutcome) -> None:
        self.imported_medicines += outcome.imported_medicines
        self.imported_ingredients += outcome.imported_ingredients
        self.imported_prices += outcome.imported_prices
        self.duplicate_medicines_skipped += int(outcome.duplicate_medicine)
        self.duplicate_prices_skipped += int(outcome.duplicate_price)

    def absorb(self, other: ImportStats) -> None:
        for name in (
            "imported_medicines", "imported_ingredients", "imported_prices",
            "duplicate_medicines_skipped", "duplicate_prices_skipped",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))


def _reason(exc: Exception) -> str:
    detail = " ".join(str(getattr(exc, "orig", exc)).split())
    return f"{type(exc).__name__}: {detail[:300]}"


class RevoodaImporter:
    def __init__(self, session_factory: sessionmaker, batch_size: int = 500,
                 today: date | None = None):
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        self._session_factory = session_factory
        self._batch_size = batch_size
        self._today = today or date.today()
        self._data_source_id: int | None = None

    @property
    def data_source_id(self) -> int | None:
        return self._data_source_id

    @property
    def today(self) -> date:
        return self._today

    def prepare_data_source(self) -> int:
        with self._session_factory() as session:
            source = session.scalar(
                select(DataSource).where(DataSource.name == SOURCE_NAME)
            )
            if source is None:
                source = DataSource(
                    name=SOURCE_NAME,
                    source_type=SOURCE_TYPE,
                    url=SOURCE_URL,
                    license=SOURCE_LICENSE,
                    verification_date=self._today,
                    update_frequency=None,
                )
                session.add(source)
                try:
                    session.commit()
                except IntegrityError:
                    session.rollback()
                    source = session.scalar(
                        select(DataSource).where(DataSource.name == SOURCE_NAME)
                    )
                    if source is None:
                        raise
            self._data_source_id = source.id
        return self._data_source_id

    def run(self, bundle: DatasetBundle, limit: int | None = None) -> ImportStats:
        stats = ImportStats(
            eligible_records=len(bundle.records), excluded=dict(bundle.excluded)
        )
        stats.validation_skipped = len(bundle.skipped)
        stats.skipped_records.extend(
            {"product_id": skipped.product_id, "reason": f"validation:{skipped.reason}"}
            for skipped in bundle.skipped
        )

        selected = list(bundle.records[:limit] if limit is not None else bundle.records)
        stats.selected_records = len(selected)
        if not selected:
            return stats

        self.prepare_data_source()
        for start in range(0, len(selected), self._batch_size):
            batch = selected[start:start + self._batch_size]
            stats.batches_total += 1
            pending = ImportStats()
            batch_failures: list[dict] = []

            try:
                with self._session_factory() as session:
                    with session.begin():
                        for record in batch:
                            try:
                                with session.begin_nested():
                                    outcome = self._import_record(session, record)
                            except Exception as exc:  # one record must not sink the batch
                                reason = _reason(exc)
                                logger.warning(
                                    "Failed to import product %s: %s",
                                    record.source_product_id, reason,
                                )
                                batch_failures.append(
                                    {"product_id": record.source_product_id,
                                     "reason": reason}
                                )
                                continue
                            pending.add_outcome(outcome)
            except Exception as exc:
                reason = f"batch_rolled_back:{_reason(exc)}"
                logger.error("Batch starting at record %s rolled back: %s", start, reason)
                stats.batches_rolled_back += 1
                stats.failed_records.extend(
                    {"product_id": record.source_product_id, "reason": reason}
                    for record in batch
                )
                continue

            stats.absorb(pending)
            stats.batches_committed += 1
            stats.failed_records.extend(batch_failures)
        return stats

    def _import_record(self, session: Session, record: MedicineRecord) -> RecordOutcome:
        existing = session.scalar(
            select(Medicine.id).where(
                Medicine.source_product_id == record.source_product_id
            )
        )
        if existing is not None:
            return RecordOutcome(duplicate_medicine=True)

        manufacturer = self._get_or_create(
            session, Manufacturer, "company_name", record.manufacturer
        )
        dosage_form = self._get_or_create(
            session, DosageForm, "name", record.dosage_form
        )

        medicine = Medicine(
            source_product_id=record.source_product_id,
            brand_name=record.brand_name,
            generic_name=generic_name(
                record.primary_ingredient,
                [ingredient.name for ingredient in record.ingredients],
            ),
            manufacturer_id=manufacturer.id,
            dosage_form_id=dosage_form.id,
            release_type=RELEASE_TYPE_UNSPECIFIED,
            prescription_required=False,
            pack_size=record.pack_size,
            is_active=not record.is_discontinued,
        )
        medicine.ingredients = [
            Ingredient(
                name=ingredient.name,
                strength_value=ingredient.strength_value,
                strength_unit=ingredient.strength_unit,
                denominator_value=ingredient.denominator_value,
                denominator_unit=ingredient.denominator_unit,
            )
            for ingredient in record.ingredients
        ]
        session.add(medicine)
        session.flush()

        price_key = price_source_id(record.source_product_id, record.price)
        duplicate_price = session.scalar(
            select(PriceHistory.id).where(PriceHistory.source_price_id == price_key)
        ) is not None
        if not duplicate_price:
            session.add(PriceHistory(
                medicine_id=medicine.id,
                mrp=record.price,
                price_per_unit=None,
                currency=CURRENCY,
                effective_date=self._today,
                effective_date_basis=EFFECTIVE_DATE_BASIS_INGESTION,
                source_price_id=price_key,
                data_source_id=self._data_source_id,
            ))
            session.flush()

        return RecordOutcome(
            imported_medicines=1,
            imported_ingredients=len(record.ingredients),
            imported_prices=0 if duplicate_price else 1,
            duplicate_price=duplicate_price,
        )

    @staticmethod
    def _get_or_create(session: Session, model, column_name: str, value: str):
        column = getattr(model, column_name)
        instance = session.scalar(select(model).where(column == value))
        if instance is None:
            instance = model(**{column_name: value})
            session.add(instance)
            session.flush()
        return instance
