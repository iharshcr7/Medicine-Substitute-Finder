"""Reconcile PostgreSQL with the cleaned eligible Revooda dataset.

Stages:
    python scripts/reconcile_revooda_import.py pre
    python scripts/reconcile_revooda_import.py post

Writes:
- datasets/reports/revooda_reconciliation_pre_import.json
- datasets/reports/revooda_full_import_reconciliation.json

Read-only against the database and the datasets.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
for path in (str(PROJECT_ROOT), str(BACKEND_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from sqlalchemy import func, select  # noqa: E402

from app.database.connection import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    DosageForm,
    Ingredient,
    Manufacturer,
    Medicine,
    PriceHistory,
)

PROCESSED_DIR = PROJECT_ROOT / "datasets" / "processed"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"
MEDICINES_PATH = PROCESSED_DIR / "revooda_medicines_clean.csv"
INGREDIENTS_PATH = PROCESSED_DIR / "revooda_ingredients_clean.csv"
PRE_REPORT = REPORTS_DIR / "revooda_reconciliation_pre_import.json"
FINAL_REPORT = REPORTS_DIR / "revooda_full_import_reconciliation.json"
PREVIOUS_IMPORT_REPORT = REPORTS_DIR / "revooda_import_report.json"
NEW_IMPORT_REPORT = REPORTS_DIR / "revooda_import_reconciliation.json"
IDEMPOTENCY_REPORT = REPORTS_DIR / "revooda_import_idempotency_check.json"

ELIGIBLE_STATUSES = frozenset({"valid", "valid_with_warnings"})
CONTROLLED_SOURCE_IDS = [str(value) for value in range(1, 51)]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _numeric(value: str) -> tuple:
    try:
        return (0, int(value), "")
    except (TypeError, ValueError):
        return (1, 0, str(value))


def _decimal(value) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        return ""
    try:
        return format(Decimal(text).normalize(), "f")
    except InvalidOperation:
        return text


def _canon(name, strength_value, strength_unit, denominator_value, denominator_unit) -> str:
    return "|".join([
        (name or "").strip().lower(),
        _decimal(strength_value),
        (strength_unit or "").strip().lower(),
        _decimal(denominator_value),
        (denominator_unit or "").strip().lower(),
    ])


def load_source() -> dict:
    statuses: dict[str, str] = {}
    prices: dict[str, Decimal] = {}
    with MEDICINES_PATH.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            product_id = row["product_id"]
            statuses[product_id] = row["validation_status"]
            if row["validation_status"] in ELIGIBLE_STATUSES:
                try:
                    prices[product_id] = Decimal(row["price_value"])
                except InvalidOperation:
                    prices[product_id] = None

    parts: dict[str, list[str]] = defaultdict(list)
    with INGREDIENTS_PATH.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["product_id"] in prices:
                parts[row["product_id"]].append(_canon(
                    row["ingredient_name"], row["strength_value"], row["strength_unit"],
                    row["denominator_value"], row["denominator_unit"],
                ))
    compositions = {product_id: ";".join(sorted(entries))
                    for product_id, entries in parts.items()}
    for product_id in prices:
        compositions.setdefault(product_id, "")

    excluded = Counter(
        status for status in statuses.values() if status not in ELIGIBLE_STATUSES
    )
    return {
        "statuses": statuses,
        "eligible_ids": set(prices),
        "prices": prices,
        "compositions": compositions,
        "ingredient_entries": sum(len(entries) for entries in parts.values()),
        "excluded": dict(sorted(excluded.items())),
        "source_files": {
            "medicines": {"path": MEDICINES_PATH.relative_to(PROJECT_ROOT).as_posix(),
                          "sha256": sha256(MEDICINES_PATH)},
            "ingredients": {"path": INGREDIENTS_PATH.relative_to(PROJECT_ROOT).as_posix(),
                            "sha256": sha256(INGREDIENTS_PATH)},
        },
    }


def database_counts(session) -> dict:
    return {
        model.__tablename__: session.scalar(select(func.count()).select_from(model))
        for model in (Manufacturer, DosageForm, Medicine, Ingredient, PriceHistory)
    }


def database_source_ids(session) -> tuple[dict[str, int], int]:
    counts = dict(session.execute(
        select(Medicine.source_product_id, func.count()).group_by(Medicine.source_product_id)
    ).all())
    nulls = counts.pop(None, 0)
    return counts, nulls


def database_compositions(session) -> dict[str, str]:
    statement = (
        select(Medicine.source_product_id, Ingredient.name, Ingredient.strength_value,
               Ingredient.strength_unit, Ingredient.denominator_value,
               Ingredient.denominator_unit)
        .join(Medicine, Ingredient.medicine_id == Medicine.id)
        .order_by(Medicine.source_product_id, Ingredient.id)
    )
    compositions: dict[str, str] = {}
    current, parts = None, []
    for product_id, name, value, unit, denominator, denominator_unit in (
        session.execute(statement).yield_per(20000)
    ):
        if product_id != current:
            if current is not None:
                compositions[current] = ";".join(sorted(parts))
            current, parts = product_id, []
        parts.append(_canon(name, value, unit, denominator, denominator_unit))
    if current is not None:
        compositions[current] = ";".join(sorted(parts))
    return compositions


def verify_prices(session, expected: dict[str, Decimal]) -> dict:
    issues: Counter[str] = Counter()
    per_product: Counter[str] = Counter()
    seen: set[str] = set()
    statement = (
        select(Medicine.source_product_id, PriceHistory.mrp, PriceHistory.currency,
               PriceHistory.price_per_unit, PriceHistory.effective_date_basis,
               PriceHistory.effective_date, PriceHistory.source_price_id)
        .join(Medicine, PriceHistory.medicine_id == Medicine.id)
        .order_by(Medicine.source_product_id, PriceHistory.id)
    )
    for product_id, mrp, currency, per_unit, basis, effective_date, source_key in (
        session.execute(statement).yield_per(20000)
    ):
        per_product[product_id] += 1
        seen.add(product_id)
        if per_unit is not None:
            issues["price_per_unit_not_null"] += 1
        if currency != "INR":
            issues["currency_not_inr"] += 1
        if basis != "ingestion_date":
            issues["effective_date_basis_not_ingestion_date"] += 1
        if source_key is None:
            issues["missing_source_price_id"] += 1
        if product_id not in expected:
            issues["unexpected_price_product"] += 1
        elif expected[product_id] is None or Decimal(mrp) != expected[product_id]:
            issues["mrp_mismatch"] += 1
    issues["products_without_price"] = len(set(expected) - seen)
    issues["products_with_multiple_prices"] = sum(
        1 for count in per_product.values() if count > 1
    )
    return dict(sorted(issues.items()))


def snapshot(source: dict) -> dict:
    with SessionLocal() as session:
        counts = database_counts(session)
        id_counts, null_ids = database_source_ids(session)
    database_ids = set(id_counts)
    eligible = source["eligible_ids"]
    missing = sorted(eligible - database_ids, key=_numeric)
    unexpected = sorted(database_ids - eligible, key=_numeric)
    duplicates = sorted(
        (product_id for product_id, count in id_counts.items() if count > 1),
        key=_numeric,
    )
    unexpected_status = Counter(
        source["statuses"].get(product_id, "unknown") for product_id in unexpected
    )
    return {
        "database_counts": counts,
        "source_ids": {
            "total_eligible": len(eligible),
            "existing": len(eligible & database_ids),
            "missing": len(missing),
            "missing_sample": missing[:20],
            "unexpected": len(unexpected),
            "unexpected_by_status": dict(sorted(unexpected_status.items())),
            "unexpected_sample": unexpected[:20],
            "duplicate_source_ids": duplicates,
            "null_source_ids": null_ids,
        },
        "database_ids": database_ids,
    }


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _import_summary(report: dict) -> dict:
    if not report:
        return {}
    return {
        "mode": report.get("mode"),
        "limit": report.get("limit"),
        "batch_size": report.get("batch_size"),
        "duration_seconds": report.get("duration_seconds"),
        "imported": report.get("imported"),
        "skipped": report.get("skipped"),
        "failed_records": len(report.get("failed_records", [])),
        "batches": report.get("batches"),
    }


def run_pre() -> int:
    source = load_source()
    state = snapshot(source)
    ids = state["source_ids"]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "stage": "pre_import",
        "source": {
            **source["source_files"],
            "eligible_records": len(source["eligible_ids"]),
            "excluded_records": source["excluded"],
        },
        "database_counts_before": state["database_counts"],
        "source_ids": {key: value for key, value in ids.items()},
        "consistent": (
            ids["unexpected"] == 0 and not ids["duplicate_source_ids"]
            and ids["null_source_ids"] == 0
        ),
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    PRE_REPORT.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Eligible: {ids['total_eligible']:,} | existing: {ids['existing']:,} | "
          f"missing: {ids['missing']:,} | unexpected: {ids['unexpected']:,} | "
          f"duplicates: {len(ids['duplicate_source_ids'])}")
    print(f"Database counts: {state['database_counts']}")
    print(f"Consistent: {payload['consistent']} -> {PRE_REPORT}")
    return 0 if payload["consistent"] else 1


def run_post() -> int:
    source = load_source()
    state = snapshot(source)
    ids = state["source_ids"]
    eligible = source["eligible_ids"]

    with SessionLocal() as session:
        counts = database_counts(session)
        compositions = database_compositions(session)
        price_issues = verify_prices(session, source["prices"])
        controlled = {
            "source_ids_present": session.scalar(
                select(func.count(func.distinct(Medicine.source_product_id)))
                .where(Medicine.source_product_id.in_(CONTROLLED_SOURCE_IDS))
            ),
            "medicines": session.scalar(
                select(func.count()).select_from(Medicine)
                .where(Medicine.source_product_id.in_(CONTROLLED_SOURCE_IDS))
            ),
            "prices": session.scalar(
                select(func.count()).select_from(PriceHistory)
                .join(Medicine, PriceHistory.medicine_id == Medicine.id)
                .where(Medicine.source_product_id.in_(CONTROLLED_SOURCE_IDS))
            ),
            "ingredients": session.scalar(
                select(func.count()).select_from(Ingredient)
                .join(Medicine, Ingredient.medicine_id == Medicine.id)
                .where(Medicine.source_product_id.in_(CONTROLLED_SOURCE_IDS))
            ),
        }

    mismatched_compositions = sorted(
        (product_id for product_id in eligible
         if compositions.get(product_id) != source["compositions"].get(product_id)),
        key=_numeric,
    )
    unexpected_compositions = sorted(
        (product_id for product_id in compositions if product_id not in eligible),
        key=_numeric,
    )

    pre = _read_json(PRE_REPORT)
    previous = _read_json(PREVIOUS_IMPORT_REPORT)
    new_import = _read_json(NEW_IMPORT_REPORT)
    idempotency = _read_json(IDEMPOTENCY_REPORT)

    expected_counts = {
        "medicines": len(eligible),
        "ingredients": source["ingredient_entries"],
        "price_history": len(eligible),
    }
    idempotency_summary = _import_summary(idempotency)
    idempotency_verified = bool(idempotency) and (
        idempotency_summary["imported"] == {"medicines": 0, "ingredients": 0, "prices": 0}
        and idempotency_summary["skipped"].get("duplicate_medicines") == len(eligible)
        and counts["medicines"] == expected_counts["medicines"]
        and counts["ingredients"] == expected_counts["ingredients"]
        and counts["price_history"] == expected_counts["price_history"]
    )

    exclusions = {
        "manual_review_in_database": sum(
            1 for product_id in state["database_ids"]
            if source["statuses"].get(product_id) == "manual_review"
        ),
        "rejected_in_database": sum(
            1 for product_id in state["database_ids"]
            if source["statuses"].get(product_id) == "rejected"
        ),
        "unknown_in_database": sum(
            1 for product_id in state["database_ids"]
            if product_id not in source["statuses"]
        ),
    }

    source_complete = (
        ids["missing"] == 0 and ids["unexpected"] == 0
        and not ids["duplicate_source_ids"] and ids["null_source_ids"] == 0
    )
    inconsistencies = []
    if not source_complete:
        inconsistencies.append("source ID reconciliation is not complete")
    if any(exclusions.values()):
        inconsistencies.append(f"excluded products present in database: {exclusions}")
    if mismatched_compositions:
        inconsistencies.append(
            f"{len(mismatched_compositions)} medicine compositions mismatch"
        )
    if unexpected_compositions:
        inconsistencies.append(
            f"{len(unexpected_compositions)} ingredient sets without eligible medicine"
        )
    if any(price_issues.get(key, 0) for key in (
        "price_per_unit_not_null", "currency_not_inr",
        "effective_date_basis_not_ingestion_date", "missing_source_price_id",
        "unexpected_price_product", "mrp_mismatch", "products_without_price",
        "products_with_multiple_prices",
    )):
        inconsistencies.append(f"price verification issues: {price_issues}")
    if not idempotency_verified:
        inconsistencies.append("idempotency verification failed")
    if controlled != {"source_ids_present": 50, "medicines": 50,
                      "prices": 50, "ingredients": 70}:
        inconsistencies.append(f"controlled records changed: {controlled}")

    summary = {
        "1_eligible_source_records": len(eligible),
        "2_existing_records_before_import": pre.get("source_ids", {}).get("existing"),
        "3_newly_imported_records": new_import.get("imported", {}).get("medicines"),
        "4_existing_records_skipped": new_import.get("skipped", {}).get("duplicate_medicines"),
        "5_failed_records": len(new_import.get("failed_records", [])),
        "6_final_medicine_count": counts["medicines"],
        "7_final_ingredient_count": counts["ingredients"],
        "8_final_price_history_count": counts["price_history"],
        "9_manual_review_exclusion_count": source["excluded"].get("manual_review", 0),
        "10_rejected_exclusion_count": source["excluded"].get("rejected", 0),
        "11_idempotency_verified": idempotency_verified,
        "12_source_id_completeness": source_complete,
        "13_remaining_inconsistencies": inconsistencies,
    }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "stage": "post_import",
        "source_files": source["source_files"],
        "previous_import_report": {
            "preserved": bool(previous),
            "path": PREVIOUS_IMPORT_REPORT.relative_to(PROJECT_ROOT).as_posix(),
            **_import_summary(previous),
        },
        "new_import_report": {
            "path": NEW_IMPORT_REPORT.relative_to(PROJECT_ROOT).as_posix(),
            **_import_summary(new_import),
        },
        "idempotency_check_report": {
            "path": IDEMPOTENCY_REPORT.relative_to(PROJECT_ROOT).as_posix(),
            **_import_summary(idempotency),
            "verified": idempotency_verified,
            "expected_counts": expected_counts,
            "actual_counts": counts,
        },
        "summary": summary,
        "database_counts_after": counts,
        "source_ids": {key: value for key, value in ids.items()},
        "exclusions": exclusions,
        "ingredient_relationships": {
            "products_checked": len(eligible),
            "products_matching": len(eligible) - len(mismatched_compositions),
            "mismatched_products": mismatched_compositions[:20],
            "mismatched_count": len(mismatched_compositions),
            "unexpected_ingredient_sets": unexpected_compositions[:20],
            "unexpected_count": len(unexpected_compositions),
        },
        "price_records": {
            "products_checked": len(eligible),
            "issues": price_issues,
        },
        "controlled_records": controlled,
    }
    FINAL_REPORT.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Final report: {FINAL_REPORT}")
    return 0 if not inconsistencies else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["pre", "post"])
    args = parser.parse_args(argv)
    return run_pre() if args.stage == "pre" else run_post()


if __name__ == "__main__":
    raise SystemExit(main())
