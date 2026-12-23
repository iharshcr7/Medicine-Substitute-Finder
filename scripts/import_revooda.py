"""Import eligible Revooda records from the cleaned CSVs into PostgreSQL.

Never imports manual_review or rejected products.

Examples:
    python scripts/import_revooda.py --limit 50 --batch-size 25
    python scripts/import_revooda.py --batch-size 500   # full import, after review
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
for path in (str(PROJECT_ROOT), str(BACKEND_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.database.connection import SessionLocal  # noqa: E402
from app.ingestion import RevoodaImporter, load_dataset  # noqa: E402
from app.ingestion.report import write_import_report  # noqa: E402

PROCESSED_DIR = PROJECT_ROOT / "datasets" / "processed"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit", type=int, default=None,
        help="import at most N eligible records (use for controlled imports)",
    )
    parser.add_argument(
        "--batch-size", type=int, default=500,
        help="records per committed batch (default: 500)",
    )
    parser.add_argument(
        "--medicines", type=Path,
        default=PROCESSED_DIR / "revooda_medicines_clean.csv",
    )
    parser.add_argument(
        "--ingredients", type=Path,
        default=PROCESSED_DIR / "revooda_ingredients_clean.csv",
    )
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument(
        "--report-name", default="revooda_import_report",
        help="base name for the JSON report and failures CSV",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be zero or positive")
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )

    bundle = load_dataset(args.medicines, args.ingredients)
    print(f"Eligible records: {len(bundle.records):,}")
    print(f"Excluded records: {bundle.excluded}")
    print(f"Validation-skipped records: {len(bundle.skipped):,}")

    importer = RevoodaImporter(SessionLocal, batch_size=args.batch_size)
    started = time.perf_counter()
    stats = importer.run(bundle, limit=args.limit)
    duration = time.perf_counter() - started

    json_path, failures_path = write_import_report(
        stats,
        reports_dir=args.reports_dir,
        medicines_path=args.medicines,
        ingredients_path=args.ingredients,
        limit=args.limit,
        batch_size=args.batch_size,
        duration_seconds=duration,
        data_source_id=importer.data_source_id,
        today=importer.today,
        report_name=args.report_name,
    )

    print(f"Imported medicines: {stats.imported_medicines:,}")
    print(f"Imported ingredients: {stats.imported_ingredients:,}")
    print(f"Imported prices: {stats.imported_prices:,}")
    print(f"Duplicate medicines skipped: {stats.duplicate_medicines_skipped:,}")
    print(f"Failed records: {len(stats.failed_records):,}")
    print(f"Batches: {stats.batches_committed} committed, "
          f"{stats.batches_rolled_back} rolled back")
    print(f"Report: {json_path}")
    print(f"Failures: {failures_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
