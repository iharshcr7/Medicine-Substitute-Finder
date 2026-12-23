"""Load and validate the cleaned Revooda CSV files for ingestion.

The files are only read. Products classified as manual_review or rejected are
excluded from the import bundle and counted, never modified.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.ingestion.mapping import (
    dosage_form_name,
    normalize_manufacturer_name,
    pack_size_label,
)

ELIGIBLE_STATUSES = frozenset({"valid", "valid_with_warnings"})

MEDICINE_REQUIRED_COLUMNS = frozenset({
    "product_id", "brand_name", "manufacturer", "price_inr", "price_value",
    "is_discontinued", "is_discontinued_standardized", "dosage_form",
    "dosage_form_standardized", "pack_size", "pack_unit", "num_active_ingredients",
    "primary_ingredient", "validation_status",
})
INGREDIENT_REQUIRED_COLUMNS = frozenset({
    "product_id", "ingredient_index", "ingredient_name", "original_strength",
    "strength_value", "strength_unit", "denominator_value", "denominator_unit",
    "normalization_status",
})


class DatasetFormatError(ValueError):
    """Raised when a cleaned CSV is missing required columns or is unreadable."""


@dataclass(frozen=True)
class IngredientRecord:
    index: int
    name: str
    strength_value: Decimal
    strength_unit: str
    denominator_value: Decimal | None
    denominator_unit: str | None
    normalization_status: str


@dataclass(frozen=True)
class MedicineRecord:
    source_product_id: str
    brand_name: str
    manufacturer: str
    dosage_form: str
    pack_size: str
    price: Decimal
    is_discontinued: bool
    ingredients: tuple[IngredientRecord, ...]
    validation_status: str
    source_row_number: int
    primary_ingredient: str = ""


@dataclass(frozen=True)
class SkippedRecord:
    product_id: str
    reason: str


@dataclass(frozen=True)
class DatasetBundle:
    records: tuple[MedicineRecord, ...]
    skipped: tuple[SkippedRecord, ...]
    excluded: dict[str, int] = field(default_factory=dict)


def _decimal(raw: str) -> Decimal | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _read_csv(path: Path, required: frozenset[str]) -> list[dict]:
    if not path.is_file():
        raise DatasetFormatError(f"Missing input file: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing = sorted(required - columns)
        if missing:
            raise DatasetFormatError(f"{path.name}: missing columns {missing}")
        return list(reader)


def _ingredient_records(rows: list[dict]) -> tuple[IngredientRecord, ...]:
    ordered = sorted(rows, key=lambda row: int(row["ingredient_index"] or 0))
    return tuple(
        IngredientRecord(
            index=int(row["ingredient_index"] or 0),
            name=row["ingredient_name"].strip(),
            strength_value=_decimal(row["strength_value"]),
            strength_unit=row["strength_unit"].strip(),
            denominator_value=_decimal(row["denominator_value"]),
            denominator_unit=row["denominator_unit"].strip() or None,
            normalization_status=row["normalization_status"],
        )
        for row in ordered
    )


def _validate(record_reasons: list[str], manufacturer: str, dosage_form: str,
              price: Decimal | None, ingredients: tuple[IngredientRecord, ...]) -> None:
    if not manufacturer:
        record_reasons.append("missing_manufacturer")
    if not dosage_form:
        record_reasons.append("missing_dosage_form")
    if price is None or price < 0:
        record_reasons.append("invalid_price")
    if not ingredients:
        record_reasons.append("no_ingredients")
    for ingredient in ingredients:
        if not ingredient.name:
            record_reasons.append("missing_ingredient_name")
        if ingredient.strength_value is None or ingredient.strength_value <= 0:
            record_reasons.append("invalid_strength")
        if not ingredient.strength_unit:
            record_reasons.append("missing_strength_unit")
        if ingredient.denominator_value is None and ingredient.denominator_unit:
            record_reasons.append("denominator_unit_without_value")
        if ingredient.denominator_value is not None and not ingredient.denominator_unit:
            record_reasons.append("denominator_value_without_unit")
    names = [ingredient.name.lower() for ingredient in ingredients]
    if len(names) != len(set(names)):
        record_reasons.append("duplicate_ingredient_name")


def load_dataset(medicines_path: Path, ingredients_path: Path) -> DatasetBundle:
    """Read both cleaned files and return eligible records plus exclusions."""
    medicine_rows = _read_csv(medicines_path, MEDICINE_REQUIRED_COLUMNS)
    ingredient_rows = _read_csv(ingredients_path, INGREDIENT_REQUIRED_COLUMNS)

    ingredients_by_product: dict[str, list[dict]] = defaultdict(list)
    for row in ingredient_rows:
        ingredients_by_product[row["product_id"]].append(row)

    records: list[MedicineRecord] = []
    skipped: list[SkippedRecord] = []
    excluded: Counter[str] = Counter()

    for row in medicine_rows:
        status = row["validation_status"].strip()
        if status not in ELIGIBLE_STATUSES:
            excluded[status] += 1
            continue

        product_id = row["product_id"].strip()
        brand_name = row["brand_name"].strip()
        manufacturer = normalize_manufacturer_name(row["manufacturer"])
        dosage_form = dosage_form_name(row["dosage_form_standardized"])
        price = _decimal(row["price_value"])
        ingredients = _ingredient_records(ingredients_by_product.get(product_id, []))

        reasons: list[str] = []
        if not product_id:
            reasons.append("missing_product_id")
        if not brand_name:
            reasons.append("missing_brand_name")
        _validate(reasons, manufacturer, dosage_form, price, ingredients)
        if reasons:
            skipped.append(SkippedRecord(product_id, ";".join(sorted(set(reasons)))))
            continue

        records.append(MedicineRecord(
            source_product_id=product_id,
            brand_name=brand_name,
            manufacturer=manufacturer,
            dosage_form=dosage_form,
            pack_size=pack_size_label(row["pack_size"], row["pack_unit"]),
            price=price,
            is_discontinued=row["is_discontinued_standardized"].strip() == "True",
            ingredients=ingredients,
            validation_status=status,
            source_row_number=int(row.get("source_row_number") or 0),
            primary_ingredient=row["primary_ingredient"].strip(),
        ))

    return DatasetBundle(
        records=tuple(records),
        skipped=tuple(skipped),
        excluded=dict(sorted(excluded.items())),
    )
