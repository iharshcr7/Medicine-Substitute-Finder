"""Deterministic cleaning and validation of the Revooda dataset.

Reads the raw dataset (never writes to it) and classifies every product as
valid, valid_with_warnings, manual_review or rejected. Reuses the strength
normalizer for ingredient strengths and the audit helpers for parsing.

Classification rules (also recorded in the JSON report):
- rejected: invalid product_id, missing brand name, ingredient array empty /
  unparseable / not a list, no usable ingredient entries, non-numeric or
  negative price.
- manual_review: duplicate product_id, missing manufacturer or dosage form,
  invalid/missing declared ingredient count, declared vs parsed count
  mismatch, duplicate ingredient names, or any ingredient with a missing,
  ambiguous or unsupported strength (records are never rejected for that).
- valid_with_warnings: zero price, extreme price outlier, missing/invalid
  pack size or unit, unmapped dosage form label, invalid discontinued flag.
- valid: none of the above.

Run:
    python scripts/clean_revooda.py
"""

from __future__ import annotations

import csv
import json
import math
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.audit_revooda import (  # noqa: E402
    has_duplicate_names,
    parse_ingredients,
    parse_price,
    pct,
    sha256,
)
from scripts.strength_normalizer import normalize_ingredient  # noqa: E402

CSV_PATH = PROJECT_ROOT / "datasets" / "raw" / "indian_pharmaceutical_products_clean.csv"
PROCESSED_DIR = PROJECT_ROOT / "datasets" / "processed"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"

VALID = "valid"
WARN = "valid_with_warnings"
REVIEW = "manual_review"
REJECTED = "rejected"
_STATUS_RANK = {VALID: 0, WARN: 1, REVIEW: 2, REJECTED: 3}

REASON_STATUS = {
    # rejected
    "invalid_product_id": REJECTED,
    "missing_brand_name": REJECTED,
    "ingredients_empty": REJECTED,
    "ingredients_unparseable": REJECTED,
    "ingredients_not_a_list": REJECTED,
    "no_usable_ingredients": REJECTED,
    "price_non_numeric": REJECTED,
    "price_negative": REJECTED,
    "ingredient_entry_not_object": REJECTED,
    # manual review
    "duplicate_product_id": REVIEW,
    "missing_manufacturer": REVIEW,
    "missing_dosage_form": REVIEW,
    "declared_count_missing": REVIEW,
    "declared_count_mismatch": REVIEW,
    "duplicate_ingredient_name": REVIEW,
    "ingredient_requires_review": REVIEW,
    "missing_ingredient_name": REVIEW,
    "strength_missing": REVIEW,
    "strength_ambiguous": REVIEW,
    "strength_unsupported": REVIEW,
    # warnings
    "price_zero": WARN,
    "price_extreme_outlier": WARN,
    "pack_missing": WARN,
    "pack_missing_size": WARN,
    "pack_missing_unit": WARN,
    "pack_invalid_size": WARN,
    "pack_unknown_unit": WARN,
    "dosage_form_unmapped": WARN,
    "discontinued_flag_invalid": WARN,
}
REASON_ORDER = {reason: index for index, reason in enumerate(REASON_STATUS)}

CANONICAL_DOSAGE_FORMS = {
    "tablet", "capsule", "injection", "syrup", "suspension", "drops", "cream",
    "other", "solution", "gel", "ointment", "powder", "spray", "inhaler", "respules",
}
_DOSAGE_FORM_ALIASES = {
    "tab": "tablet", "tabs": "tablet", "tablets": "tablet",
    "cap": "capsule", "caps": "capsule", "capsules": "capsule",
    "inj": "injection", "injections": "injection", "injectable": "injection",
    "syr": "syrup", "syrups": "syrup",
    "susp": "suspension", "suspensions": "suspension",
    "drop": "drops", "eye drops": "drops", "ear drops": "drops",
    "sol": "solution", "soln": "solution", "solutions": "solution",
    "gels": "gel", "creams": "cream", "ointments": "ointment",
    "powders": "powder", "sprays": "spray", "inhalers": "inhaler",
    "respule": "respules",
}
KNOWN_PACK_UNITS = {"strip", "bottle", "ml", "tube", "units", "gm"}

MEDICINE_DERIVED_FIELDS = [
    "source_row_number", "price_value", "price_issue",
    "is_discontinued_standardized", "is_discontinued_valid",
    "dosage_form_standardized", "dosage_form_mapped",
    "pack_size_value", "pack_validation",
    "declared_count", "parsed_count", "count_match",
    "ingredient_names", "duplicate_ingredient_names", "manual_review_ingredient_entries",
    "duplicate_product_id", "exact_duplicate_record",
    "validation_status", "validation_reasons",
]
INGREDIENT_FIELDS = [
    "product_id", "brand_name", "ingredient_index", "declared_count", "parsed_count",
    "count_match", "ingredient_name", "original_strength", "full_description",
    "strength_value", "strength_unit", "denominator_value", "denominator_unit",
    "percentage_basis_stated", "extraction_source", "normalization_status",
    "normalization_note", "duplicate_ingredient_name",
    "ingredient_validation_status", "ingredient_validation_reasons",
    "medicine_validation_status", "source_row_number",
]


# --------------------------------------------------------------------------- helpers


def _product_sort_key(product_id: str) -> tuple:
    try:
        return (0, int(product_id), "")
    except (TypeError, ValueError):
        return (1, 0, str(product_id))


def classify(reasons: list[str]) -> str:
    status = VALID
    for reason in reasons:
        candidate = REASON_STATUS.get(reason, REVIEW)
        if _STATUS_RANK[candidate] > _STATUS_RANK[status]:
            status = candidate
    return status


def _ordered(reasons) -> list[str]:
    return sorted(set(reasons), key=lambda r: REASON_ORDER.get(r, len(REASON_ORDER)))


def standardize_dosage_form(raw: str) -> tuple[str, bool]:
    """Map a dosage-form label to the canonical set without changing meaning."""
    text = " ".join((raw or "").lower().split())
    if not text:
        return "", False
    if text in CANONICAL_DOSAGE_FORMS:
        return text, True
    if text in _DOSAGE_FORM_ALIASES:
        return _DOSAGE_FORM_ALIASES[text], True
    return raw.strip(), False


def validate_pack(pack_size: str, pack_unit: str) -> tuple[Decimal | None, list[str]]:
    size_text, unit_text = (pack_size or "").strip(), (pack_unit or "").strip().lower()
    issues: list[str] = []
    value = None
    if not size_text and not unit_text:
        return None, ["pack_missing"]
    if not size_text:
        issues.append("pack_missing_size")
    else:
        try:
            value = Decimal(size_text)
            if value <= 0:
                issues.append("pack_invalid_size")
        except InvalidOperation:
            issues.append("pack_invalid_size")
    if not unit_text:
        issues.append("pack_missing_unit")
    elif unit_text not in KNOWN_PACK_UNITS:
        issues.append("pack_unknown_unit")
    return value, issues


def validate_discontinued(raw: str) -> tuple[str, bool]:
    text = (raw or "").strip().lower()
    if text == "true":
        return "True", True
    if text == "false":
        return "False", True
    return "", False


def price_outlier_bounds(prices: list[float | None]) -> tuple[float, float] | tuple[None, None]:
    """Same 3x IQR on log1p(price) rule as scripts/audit_revooda.py."""
    positive = [price for price in prices if price is not None and price > 0]
    if not positive:
        return None, None
    logs = np.log1p(positive)
    q1, q3 = (float(value) for value in np.quantile(logs, [0.25, 0.75]))
    iqr = q3 - q1
    return max(0.0, q1 - 3 * iqr), q3 + 3 * iqr


def _declared_count(raw: str) -> int | None:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _strength_signature(row: dict) -> str:
    items, error = parse_ingredients(row["active_ingredients"])
    if items is None:
        return f"<{error}>"
    parts = [
        f"{str(item.get('name') or '').strip()}:{str(item.get('strength') or '').strip()}"
        for item in items if isinstance(item, dict)
    ]
    return " + ".join(parts) if parts else "<empty>"


def _pack_signature(row: dict) -> str:
    return f"{(row['pack_size'] or '').strip()}|{(row['pack_unit'] or '').strip()}"


# --------------------------------------------------------------------------- duplicates


def duplicate_context(rows: list[dict]) -> dict:
    id_counts = Counter(row["product_id"] for row in rows)
    exact_keys = [
        tuple(row[column] for column in rows[0].keys()) if rows else ()
        for row in rows
    ]
    exact_counts = Counter(exact_keys)

    grouped = defaultdict(list)
    for row in rows:
        brand, manufacturer = row["brand_name"].strip(), row["manufacturer"].strip()
        if brand and manufacturer:
            grouped[(brand, manufacturer)].append(row)

    analysis = []
    stats = Counter()
    by_id = defaultdict(list)
    for row in rows:
        by_id[row["product_id"]].append(row)
    for product_id, count in id_counts.items():
        if count > 1:
            stats["duplicate_product_id_groups"] += 1
            stats["duplicate_product_id_records"] += count
            analysis.append({
                "duplicate_type": "product_id", "key": product_id,
                "count": count, "distinct_values": "",
                "product_ids": ";".join(row["product_id"] for row in by_id[product_id]),
            })
    seen_exact = set()
    for index, key in enumerate(exact_keys):
        if exact_counts[key] > 1 and key not in seen_exact:
            seen_exact.add(key)
            stats["exact_duplicate_record_groups"] += 1
            stats["exact_duplicate_record_rows"] += exact_counts[key]
            analysis.append({
                "duplicate_type": "exact_duplicate_record",
                "key": f"record_{index + 1}", "count": exact_counts[key],
                "distinct_values": "",
                "product_ids": ";".join(dict.fromkeys(
                    row["product_id"] for row, row_key in zip(rows, exact_keys)
                    if row_key == key)),
            })

    for (brand, manufacturer), group in sorted(grouped.items()):
        if len(group) < 2:
            continue
        variants = [
            ("brand_manufacturer_different_strength", _strength_signature),
            ("brand_manufacturer_different_dosage_form",
             lambda row: standardize_dosage_form(row["dosage_form"])[0] or "<missing>"),
            ("brand_manufacturer_different_pack", _pack_signature),
        ]
        for duplicate_type, signature in variants:
            values = {signature(row) for row in group}
            if len(values) < 2:
                continue
            stats[f"{duplicate_type}_groups"] += 1
            stats[f"{duplicate_type}_records"] += len(group)
            analysis.append({
                "duplicate_type": duplicate_type,
                "key": f"{brand} | {manufacturer}",
                "count": len(group),
                "distinct_values": " || ".join(sorted(values)),
                "product_ids": ";".join(row["product_id"] for row in group),
            })

    analysis.sort(key=lambda item: (item["duplicate_type"], item["key"]))
    context = {
        "id_counts": id_counts,
        "exact_key_counts": exact_counts,
        "exact_keys": exact_keys,
        "analysis": analysis,
        "stats": stats,
    }
    return context


# --------------------------------------------------------------------------- cleaning


def _ingredient_rows(row: dict, items: list, declared: int | None, parsed: int,
                     count_match: bool | None, medicine_status: str,
                     source_row_number: int) -> list[dict]:
    names = [
        str(item.get("name") or "").strip().lower()
        for item in items if isinstance(item, dict)
    ]
    duplicate_names = sorted({name for name in names if name and names.count(name) > 1})
    output = []
    for index, item in enumerate(items):
        base = {
            "product_id": row["product_id"],
            "brand_name": row["brand_name"],
            "ingredient_index": index,
            "declared_count": declared,
            "parsed_count": parsed,
            "count_match": count_match,
            "source_row_number": source_row_number,
            "medicine_validation_status": medicine_status,
        }
        if not isinstance(item, dict):
            output.append({
                **base, "ingredient_name": "", "original_strength": str(item),
                "full_description": "", "strength_value": None, "strength_unit": None,
                "denominator_value": None, "denominator_unit": None,
                "percentage_basis_stated": None, "extraction_source": "none",
                "normalization_status": "unsupported",
                "normalization_note": "ingredient entry is not an object",
                "duplicate_ingredient_name": False,
                "ingredient_validation_status": REJECTED,
                "ingredient_validation_reasons": "ingredient_entry_not_object",
            })
            continue

        name = str(item.get("name") or "").strip()
        strength = str(item.get("strength") or "")
        description = str(item.get("full_description") or "")
        normalized = normalize_ingredient(name, strength, description)

        reasons = []
        if not name:
            reasons.append("missing_ingredient_name")
        if normalized.normalization_status in {"missing", "ambiguous", "unsupported"}:
            reasons.append(f"strength_{normalized.normalization_status}")
        if name.lower() in duplicate_names:
            reasons.append("duplicate_ingredient_name")
        reasons = _ordered(reasons)

        percentage_basis = None
        if normalized.strength_unit and normalized.strength_unit.startswith("%"):
            percentage_basis = normalized.strength_unit != "%"

        output.append({
            **base,
            "ingredient_name": name,
            "original_strength": normalized.original_strength,
            "full_description": description,
            "strength_value": normalized.strength_value,
            "strength_unit": normalized.strength_unit,
            "denominator_value": normalized.denominator_value,
            "denominator_unit": normalized.denominator_unit,
            "percentage_basis_stated": percentage_basis,
            "extraction_source": normalized.extraction_source,
            "normalization_status": normalized.normalization_status,
            "normalization_note": normalized.note,
            "duplicate_ingredient_name": name.lower() in duplicate_names,
            "ingredient_validation_status": classify(reasons),
            "ingredient_validation_reasons": ";".join(reasons),
        })
    return output


def clean_rows(rows: list[dict], context: dict) -> tuple[list[dict], list[dict]]:
    bounds_lower, bounds_upper = price_outlier_bounds(
        [parse_price(row["price_inr"]) for row in rows]
    )
    medicines, ingredients = [], []
    for source_row_number, row in enumerate(rows, start=1):
        reasons = []

        product_id = row["product_id"].strip()
        try:
            valid_id = int(product_id) > 0
        except ValueError:
            valid_id = False
        if not valid_id:
            reasons.append("invalid_product_id")
        if not row["brand_name"].strip():
            reasons.append("missing_brand_name")
        if not row["manufacturer"].strip():
            reasons.append("missing_manufacturer")
        if context["id_counts"][row["product_id"]] > 1:
            reasons.append("duplicate_product_id")

        items, parse_error = parse_ingredients(row["active_ingredients"])
        if items is None:
            reasons.append(f"ingredients_{parse_error}")
            items = []
            usable = False
        else:
            usable = any(isinstance(item, dict) for item in items)
            if not usable:
                reasons.append("no_usable_ingredients")

        parsed = len(items)
        declared = _declared_count(row["num_active_ingredients"])
        if declared is None:
            reasons.append("declared_count_missing")
            count_match = None
        else:
            count_match = declared == parsed
            if not count_match:
                reasons.append("declared_count_mismatch")

        price_raw = row["price_inr"]
        price = parse_price(price_raw)
        price_issue = ""
        if price is None:
            price_issue = "non_numeric"
            reasons.append("price_non_numeric")
        elif price < 0:
            price_issue = "negative"
            reasons.append("price_negative")
        elif price == 0:
            price_issue = "zero"
            reasons.append("price_zero")
        elif (bounds_lower is not None
              and not bounds_lower <= math.log1p(price) <= bounds_upper):
            price_issue = "extreme_outlier"
            reasons.append("price_extreme_outlier")

        dosage_form_raw = row["dosage_form"]
        dosage_form, mapped = standardize_dosage_form(dosage_form_raw)
        if not dosage_form_raw.strip():
            reasons.append("missing_dosage_form")
        elif not mapped:
            reasons.append("dosage_form_unmapped")

        pack_value, pack_issues = validate_pack(row["pack_size"], row["pack_unit"])
        reasons.extend(pack_issues)

        discontinued, discontinued_valid = validate_discontinued(row["is_discontinued"])
        if not discontinued_valid:
            reasons.append("discontinued_flag_invalid")

        if has_duplicate_names([
            str(item.get("name") or "").strip()
            for item in items if isinstance(item, dict)
        ]):
            reasons.append("duplicate_ingredient_name")

        # Ingredients are cleaned once the product-level identity is known.
        medicine_status = classify(reasons)
        entry_rows = _ingredient_rows(
            row, items, declared, parsed, count_match, medicine_status, source_row_number
        ) if usable or items else []
        review_entries = sum(
            entry["ingredient_validation_status"] in {REVIEW, REJECTED}
            for entry in entry_rows
        )

        # A review-level ingredient moves the product to manual review, never
        # to rejected: unresolved strengths are retained, not discarded.
        final_reasons = list(reasons)
        if review_entries:
            final_reasons.append("ingredient_requires_review")
        final_reasons = _ordered(final_reasons)
        medicine_status = classify(final_reasons)
        for entry in entry_rows:
            entry["medicine_validation_status"] = medicine_status

        names = [
            str(item.get("name") or "").strip()
            for item in items if isinstance(item, dict)
        ]
        duplicate_names = sorted({
            name for name in names if name and names.count(name) > 1
        }, key=str.lower)
        pack_validation = ";".join(_ordered(pack_issues)) if pack_issues else "ok"
        medicine = {
            **row,
            "source_row_number": source_row_number,
            "price_value": price,
            "price_issue": price_issue,
            "is_discontinued_standardized": discontinued,
            "is_discontinued_valid": discontinued_valid,
            "dosage_form_standardized": dosage_form,
            "dosage_form_mapped": mapped,
            "pack_size_value": pack_value,
            "pack_validation": pack_validation,
            "declared_count": declared,
            "parsed_count": parsed,
            "count_match": count_match,
            "ingredient_names": " | ".join(names),
            "duplicate_ingredient_names": " | ".join(duplicate_names),
            "manual_review_ingredient_entries": review_entries,
            "duplicate_product_id": context["id_counts"][row["product_id"]] > 1,
            "exact_duplicate_record":
                context["exact_key_counts"][context["exact_keys"][source_row_number - 1]] > 1,
            "validation_status": medicine_status,
            "validation_reasons": ";".join(final_reasons),
        }
        medicines.append(medicine)
        ingredients.extend(entry_rows)
    return medicines, ingredients


# --------------------------------------------------------------------------- artifacts


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _summary_rows(medicines, ingredients, duplicates) -> list[dict]:
    products, entries = len(medicines), len(ingredients)
    rows = []

    def add(category, counter, basis, whole):
        for value, count in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0]))):
            rows.append({"category": category, "value": value, "count": count,
                         "basis": basis, "pct": pct(count, whole)})

    add("validation_status", Counter(m["validation_status"] for m in medicines),
        "products", products)
    reason_counter = Counter(
        reason for m in medicines for reason in m["validation_reasons"].split(";") if reason
    )
    add("validation_reason", reason_counter, "products", products)
    add("ingredient_validation_status",
        Counter(i["ingredient_validation_status"] for i in ingredients), "entries", entries)
    add("normalization_status",
        Counter(i["normalization_status"] for i in ingredients), "entries", entries)
    add("extraction_source",
        Counter(i["extraction_source"] for i in ingredients), "entries", entries)
    add("strength_unit",
        Counter(i["strength_unit"] for i in ingredients if i["strength_unit"]),
        "entries", entries)
    add("denominator_unit",
        Counter(i["denominator_unit"] for i in ingredients if i["denominator_unit"]),
        "entries", entries)
    add("price_issue",
        Counter(m["price_issue"] or "none" for m in medicines), "products", products)
    add("pack_validation",
        Counter(m["pack_validation"] for m in medicines), "products", products)
    add("dosage_form_standardized",
        Counter(m["dosage_form_standardized"] or "(missing)" for m in medicines),
        "products", products)
    add("duplicate_group", Counter(item["duplicate_type"] for item in duplicates),
        "groups", len(duplicates))
    return rows


def run_pipeline(raw_path: Path = CSV_PATH, processed_dir: Path = PROCESSED_DIR,
                 reports_dir: Path = REPORTS_DIR) -> None:
    processed_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    with raw_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        original_fields = list(reader.fieldnames or [])
        rows = list(reader)

    context = duplicate_context(rows)
    medicines, ingredients = clean_rows(rows, context)

    medicine_fields = [*original_fields, *MEDICINE_DERIVED_FIELDS]
    review_rows = [m for m in medicines if m["validation_status"] == REVIEW]
    rejected_rows = [m for m in medicines if m["validation_status"] == REJECTED]

    outputs = {
        "revooda_medicines_clean.csv": (processed_dir / "revooda_medicines_clean.csv",
                                        medicine_fields, medicines),
        "revooda_ingredients_clean.csv": (processed_dir / "revooda_ingredients_clean.csv",
                                          INGREDIENT_FIELDS, ingredients),
        "revooda_manual_review.csv": (processed_dir / "revooda_manual_review.csv",
                                      medicine_fields, review_rows),
        "revooda_rejected.csv": (processed_dir / "revooda_rejected.csv",
                                 medicine_fields, rejected_rows),
    }
    for path, fields, output_rows in outputs.values():
        _write_csv(path, fields, output_rows)

    duplicate_fields = ["duplicate_type", "key", "count", "distinct_values", "product_ids"]
    _write_csv(reports_dir / "revooda_duplicate_analysis.csv",
               duplicate_fields, context["analysis"])
    _write_csv(reports_dir / "revooda_cleaning_summary.csv",
               ["category", "value", "count", "basis", "pct"],
               _summary_rows(medicines, ingredients, context["analysis"]))

    status_counts = Counter(m["validation_status"] for m in medicines)
    normalization_counts = Counter(i["normalization_status"] for i in ingredients)
    prices = [m["price_value"] for m in medicines if m["price_value"] is not None]
    positive_prices = [price for price in prices if price > 0]
    medicine_checks = Counter(
        reason for m in medicines for reason in m["validation_reasons"].split(";") if reason
    )
    duplicates = context["stats"]
    report = {
        "dataset": {
            "path": raw_path.relative_to(PROJECT_ROOT).as_posix()
            if raw_path.is_relative_to(PROJECT_ROOT) else str(raw_path),
            "sha256": sha256(raw_path), "rows": len(rows), "columns": len(original_fields),
        },
        "rules": {
            "valid": "No rejection, review or warning reason applies.",
            "valid_with_warnings": "Only warning reasons apply: zero price, extreme "
                                   "price outlier, pack issues, unmapped dosage form, "
                                   "invalid discontinued flag.",
            "manual_review": "Duplicate product_id, missing manufacturer/dosage form, "
                             "declared count problems, duplicate ingredient names, or "
                             "any ingredient with missing/ambiguous/unsupported strength.",
            "rejected": "Invalid product_id, missing brand name, unusable ingredient "
                        "array, or non-numeric/negative price.",
            "precedence": "rejected > manual_review > valid_with_warnings > valid",
            "price_note": "price_inr is the published package price, never a per-unit price.",
        },
        "classifications": {
            status: {"count": status_counts[status], "pct": pct(status_counts[status], len(medicines))}
            for status in (VALID, WARN, REVIEW, REJECTED)
        },
        "medicine_validation": {
            "products": len(medicines),
            "invalid_product_ids": medicine_checks["invalid_product_id"],
            "missing_brand_names": medicine_checks["missing_brand_name"],
            "missing_manufacturers": medicine_checks["missing_manufacturer"],
            "duplicate_product_id_records": medicine_checks["duplicate_product_id"],
            "missing_dosage_forms": medicine_checks["missing_dosage_form"],
            "unmapped_dosage_forms": medicine_checks["dosage_form_unmapped"],
            "dosage_form_labels": dict(Counter(m["dosage_form_standardized"] or "(missing)"
                                               for m in medicines).most_common()),
            "invalid_discontinued_flags": medicine_checks["discontinued_flag_invalid"],
            "declared_count_mismatches": medicine_checks["declared_count_mismatch"],
            "duplicate_ingredient_name_products":
                medicine_checks["duplicate_ingredient_name"],
            "pack_issues": dict(Counter(
                issue for m in medicines for issue in m["pack_validation"].split(";")
                if issue and issue != "ok")),
        },
        "ingredient_validation": {
            "entries": len(ingredients),
            "products_with_ingredients": sum(1 for m in medicines if m["parsed_count"]),
            "normalization_status": dict(normalization_counts),
            "resolved_strengths": normalization_counts["normalized"]
                                  + normalization_counts["recovered"],
            "needs_review_strengths": normalization_counts["missing"]
                                      + normalization_counts["ambiguous"]
                                      + normalization_counts["unsupported"],
            "recovered_from_description": normalization_counts["recovered"],
            "percentage_without_basis": sum(
                1 for i in ingredients
                if i["strength_unit"] == "%" and i["percentage_basis_stated"] is False
            ),
            "percentage_with_basis": sum(
                1 for i in ingredients if i["percentage_basis_stated"] is True
            ),
            "concentration_entries_with_denominator": sum(
                1 for i in ingredients if i["denominator_unit"]
            ),
            "denominator_unit_counts": dict(Counter(
                i["denominator_unit"] for i in ingredients if i["denominator_unit"]
            )),
            "duplicate_name_entries": sum(
                1 for i in ingredients if i["duplicate_ingredient_name"]
            ),
            "declared_count_mismatch_products": medicine_checks["declared_count_mismatch"],
            "ingredient_status_counts": dict(Counter(
                i["ingredient_validation_status"] for i in ingredients
            )),
        },
        "price_validation": {
            "zero": sum(1 for p in prices if p == 0),
            "negative": sum(1 for p in prices if p < 0),
            "non_numeric": len(medicines) - len(prices),
            "extreme_outliers": medicine_checks["price_extreme_outlier"],
            "min": min(positive_prices) if positive_prices else None,
            "max": max(positive_prices) if positive_prices else None,
            "median": float(np.median(positive_prices)) if positive_prices else None,
            "mean": round(float(np.mean(positive_prices)), 4) if positive_prices else None,
            "outlier_method": "3x IQR on log1p(price); flagged only, never removed",
            "note": "price_inr is the published package price, not a per-unit price",
        },
        "duplicates": {
            "duplicate_product_id_groups": duplicates["duplicate_product_id_groups"],
            "duplicate_product_id_records": duplicates["duplicate_product_id_records"],
            "exact_duplicate_record_groups": duplicates["exact_duplicate_record_groups"],
            "exact_duplicate_record_rows": duplicates["exact_duplicate_record_rows"],
            "brand_manufacturer_different_strength_groups":
                duplicates["brand_manufacturer_different_strength_groups"],
            "brand_manufacturer_different_dosage_form_groups":
                duplicates["brand_manufacturer_different_dosage_form_groups"],
            "brand_manufacturer_different_pack_groups":
                duplicates["brand_manufacturer_different_pack_groups"],
            "policy": "No record is merged or removed; groups are reported only.",
        },
        "outputs": {
            name: {"rows": len(output_rows), "sha256": sha256(path)}
            for name, (path, _, output_rows) in outputs.items()
        } | {
            "revooda_duplicate_analysis.csv": {
                "rows": len(context["analysis"]),
                "sha256": sha256(reports_dir / "revooda_duplicate_analysis.csv"),
            },
            "revooda_cleaning_summary.csv": {
                "rows": len(_summary_rows(medicines, ingredients, context["analysis"])),
                "sha256": sha256(reports_dir / "revooda_cleaning_summary.csv"),
            },
        },
        "notes": [
            "Deterministic and rerunnable: same input produces byte-identical outputs.",
            "No source record is deleted or merged; every output carries product_id.",
            "revooda_medicines_clean.csv holds every source record with its "
            "validation_status; revooda_manual_review.csv and revooda_rejected.csv "
            "are the filtered category views.",
            "Strength normalization is reused from scripts/strength_normalizer.py.",
            "Automated validation only; it is not clinical validation.",
            "No database connection is made by this pipeline.",
        ],
    }
    (reports_dir / "revooda_cleaning_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )

    print(f"Products: {len(medicines):,} | ingredients: {len(ingredients):,}")
    print(f"Classification: {dict(status_counts)}")
    print(f"Manual review: {len(review_rows):,} | rejected: {len(rejected_rows):,}")
    print("Automated validation only; this is not clinical validation.")


if __name__ == "__main__":
    run_pipeline()
