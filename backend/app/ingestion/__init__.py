"""Revooda cleaned-dataset ingestion into PostgreSQL.

Modules:
- reader: validate and load the cleaned CSV files
- mapping: source-to-database value mapping rules
- importer: transactional, idempotent import
- report: import reporting
"""

from app.ingestion.importer import ImportStats, RevoodaImporter
from app.ingestion.reader import (
    DatasetBundle,
    DatasetFormatError,
    MedicineRecord,
    SkippedRecord,
    load_dataset,
)

__all__ = [
    "DatasetBundle",
    "DatasetFormatError",
    "ImportStats",
    "MedicineRecord",
    "RevoodaImporter",
    "SkippedRecord",
    "load_dataset",
]
