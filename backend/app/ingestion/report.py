"""Write import reports under datasets/reports/."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from app.ingestion.importer import ImportStats
from app.ingestion.mapping import CURRENCY


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_import_report(
    stats: ImportStats,
    *,
    reports_dir: Path,
    medicines_path: Path,
    ingredients_path: Path,
    limit: int | None,
    batch_size: int,
    duration_seconds: float,
    data_source_id: int | None,
    today,
    report_name: str = "revooda_import_report",
) -> tuple[Path, Path]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / f"{report_name}.json"
    failures_path = reports_dir / f"{report_name}_failures.csv"

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "limited" if limit is not None else "full",
        "limit": limit,
        "batch_size": batch_size,
        "duration_seconds": round(duration_seconds, 3),
        "ingestion_date": today.isoformat(),
        "inputs": {
            "medicines": {"path": str(medicines_path), "sha256": _sha256(medicines_path)},
            "ingredients": {"path": str(ingredients_path), "sha256": _sha256(ingredients_path)},
        },
        "policy": {
            "included_statuses": ["valid", "valid_with_warnings"],
            "excluded_statuses": ["manual_review", "rejected"],
            "excluded_records": stats.excluded,
            "manual_review_products_imported": 0,
            "no_merging": "different strengths, dosage forms or release types are "
                          "never merged; the existing medicine identity constraint "
                          "is respected",
            "source_gaps": {
                "release_type": "not provided by the source; stored as 'unspecified'",
                "prescription_required": "not provided by the source; schema "
                                         "default false",
                "price_per_unit": "not derivable from validated pack information; NULL",
                "price_effective_date": "not provided; ingestion date proxy, labelled",
            },
        },
        "totals": {
            "eligible_records": stats.eligible_records,
            "selected_records": stats.selected_records,
        },
        "imported": {
            "medicines": stats.imported_medicines,
            "ingredients": stats.imported_ingredients,
            "prices": stats.imported_prices,
        },
        "skipped": {
            "validation": stats.validation_skipped,
            "duplicate_medicines": stats.duplicate_medicines_skipped,
            "duplicate_prices": stats.duplicate_prices_skipped,
        },
        "duplicate_prevention": {
            "medicine_key": "medicines.source_product_id (unique index)",
            "price_key": "price_history.source_price_id (unique index)",
            "duplicate_medicines_skipped": stats.duplicate_medicines_skipped,
            "duplicate_prices_skipped": stats.duplicate_prices_skipped,
        },
        "batches": {
            "total": stats.batches_total,
            "committed": stats.batches_committed,
            "rolled_back": stats.batches_rolled_back,
        },
        "data_source_id": data_source_id,
        "failed_records": stats.failed_records,
        "skipped_records": stats.skipped_records,
        "price_policy": {
            "mrp": "price_inr is stored as the published package price",
            "price_per_unit": "always NULL: pack information does not validate a "
                              "per-unit price",
            "currency": CURRENCY,
            "effective_date": "ingestion date is used as a documented proxy because "
                              "the source has no trustworthy price date; it is "
                              "labelled by effective_date_basis",
            "effective_date_basis": "ingestion_date",
            "history": "price rows are only inserted, never updated or overwritten",
        },
    }
    json_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
    )

    with failures_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["product_id", "reason"], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(stats.failed_records)
    return json_path, failures_path
