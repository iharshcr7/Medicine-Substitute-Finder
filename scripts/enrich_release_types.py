"""Generate a release-type enrichment review report from an external source.

Review-only: this command never updates the database.

Example:
    python scripts/enrich_release_types.py --source path/to/release_source.csv
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
for path in (str(PROJECT_ROOT), str(BACKEND_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.database.connection import SessionLocal  # noqa: E402
from app.services.release_type_enrichment_service import (  # noqa: E402
    SourceFormatError,
    load_source_records,
    run_enrichment,
    sha256,
)

REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True,
                        help="external release-type source CSV")
    parser.add_argument(
        "--report", type=Path,
        default=REPORTS_DIR / "release_type_enrichment_report.json",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        records, duplicates, total = load_source_records(args.source)
    except SourceFormatError as exc:
        print(f"Source error: {exc}")
        return 1

    with SessionLocal() as session:
        report = run_enrichment(
            session,
            records,
            duplicates,
            source_path=str(args.source),
            source_rows=total,
            source_hash=sha256(args.source),
        )

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(f"Source records: {total:,} ({report['source']['duplicates_removed']} duplicates removed)")
    for name, count in report["counts"].items():
        print(f"  {name}: {count:,}")
    print("Review-only: the database was not modified.")
    print(f"Report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
