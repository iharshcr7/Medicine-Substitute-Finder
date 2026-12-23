"""Conservative release-type enrichment for catalogue medicines.

This pipeline is review-only: it never writes to the database. No trustworthy
machine-readable source with Indian medicine-level identifiers is currently
available, so every enrichment decision stays in a review report until an
approved source and conflict-resolution process exist.

Rules:
- Only explicitly documented release terminology is classified. Unknown terms
  stay 'unspecified' and the original term is preserved in the report.
- A source record matches a medicine only when normalized brand name,
  manufacturer, dosage form and the complete ingredient composition with
  strengths all match exactly. A name-only or fuzzy match never qualifies.
- Multiple exact medicine matches are ambiguous and go to manual review.
- Sources that disagree about one medicine are reported as conflicts.
- Existing stated release types are never overwritten.
"""

from __future__ import annotations

import csv
import hashlib
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.audit_revooda import parse_ingredients  # noqa: E402
from scripts.strength_normalizer import normalize_strength  # noqa: E402

from app.models import DosageForm, Manufacturer, Medicine  # noqa: E402
from app.services.substitute_matching_service import (  # noqa: E402
    CompositionEntry,
    build_composition_signature,
    composition_entries,
    normalize_ingredient_name,
    normalize_unit,
    release_type_stated,
)

SUPPORTED_RELEASE_TYPES = (
    "immediate_release",
    "extended_release",
    "delayed_release",
    "modified_release",
    "unspecified",
)

# Explicit terminology only. Values not listed here stay unspecified.
_RELEASE_TERM_MAP = {
    "immediate release": "immediate_release",
    "ir": "immediate_release",
    "extended release": "extended_release",
    "er": "extended_release",
    "xr": "extended_release",
    "xl": "extended_release",
    "prolonged release": "extended_release",
    "delayed release": "delayed_release",
    "dr": "delayed_release",
    "modified release": "modified_release",
    "mr": "modified_release",
    "sustained release": "modified_release",
    "sr": "modified_release",
    "controlled release": "modified_release",
    "cr": "modified_release",
    "unspecified": "unspecified",
    "unknown": "unspecified",
}

SOURCE_COLUMNS = frozenset({
    "source_record_id", "brand_name", "manufacturer", "dosage_form",
    "active_ingredients", "release_term", "source_name", "source_url", "evidence",
})
CANDIDATE_LIMIT = 50

VERIFIED = "verified_candidates"
ALREADY_VERIFIED = "already_verified"
CONFLICT_EXISTING = "conflicts_with_existing"
CONFLICT_SOURCES = "conflicting_sources"
AMBIGUOUS = "ambiguous_matches"
NO_RELEASE = "no_release_information"
UNMATCHED = "unmatched_source_records"
INVALID = "invalid_source_records"

REPORT_SECTIONS = (
    VERIFIED, ALREADY_VERIFIED, CONFLICT_EXISTING, CONFLICT_SOURCES,
    AMBIGUOUS, NO_RELEASE, UNMATCHED, INVALID,
)


class SourceFormatError(ValueError):
    """Raised when the external release-type source file is malformed."""


@dataclass(frozen=True)
class SourceRecord:
    source_record_id: str
    brand_name: str
    manufacturer: str
    dosage_form: str
    active_ingredients: str
    release_term: str
    source_name: str
    source_url: str
    evidence: str


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _collapse(value: str) -> str:
    return " ".join(str(value or "").split())


def normalize_release_term(term: str) -> str:
    return _collapse(
        str(term or "").replace("-", " ").replace("_", " ")
    ).lower()


def classify_release_term(term: str) -> tuple[str, str]:
    """Map explicit source terminology to a canonical value.

    Returns (canonical value, original term). The original term is always
    preserved; unknown terminology maps to 'unspecified', never to a guess.
    """
    original = str(term or "").strip()
    return _RELEASE_TERM_MAP.get(normalize_release_term(original), "unspecified"), original


def load_source_records(path: Path) -> tuple[list[SourceRecord], list[dict], int]:
    """Read and validate the source CSV; exact duplicates are removed."""
    if not path.is_file():
        raise SourceFormatError(f"Missing source file: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = sorted(SOURCE_COLUMNS - set(reader.fieldnames or []))
        if missing:
            raise SourceFormatError(f"{path.name}: missing columns {missing}")
        rows = list(reader)

    records: list[SourceRecord] = []
    duplicates: list[dict] = []
    seen: dict[tuple, int] = {}
    for row in rows:
        record = SourceRecord(**{column: (row[column] or "").strip()
                                 for column in SOURCE_COLUMNS})
        key = tuple(getattr(record, column) for column in sorted(SOURCE_COLUMNS))
        if key in seen:
            duplicates.append({
                "source_record_id": record.source_record_id,
                "duplicate_of_row": seen[key],
            })
            continue
        seen[key] = len(records) + 2  # 1-based CSV line including the header
        records.append(record)
    return records, duplicates, len(rows)


def _source_entries(raw: str) -> list[CompositionEntry] | None:
    items, error = parse_ingredients(raw)
    if items is None:
        return None
    entries = []
    for item in items:
        if not isinstance(item, dict):
            return None
        parsed = normalize_strength(str(item.get("strength") or ""))
        if parsed.strength_value is None or not parsed.strength_unit:
            return None
        entries.append(CompositionEntry(
            name=normalize_ingredient_name(str(item.get("name") or "")),
            strength_value=parsed.strength_value,
            strength_unit=normalize_unit(parsed.strength_unit),
            denominator_value=parsed.denominator_value,
            denominator_unit=(normalize_unit(parsed.denominator_unit)
                              if parsed.denominator_unit else None),
        ))
    return entries


def _sql_candidates(session: Session, record: SourceRecord) -> list[Medicine]:
    def normalized(column):
        return func.lower(func.regexp_replace(func.trim(column), r"\s+", " ", "g"))

    return list(session.scalars(
        select(Medicine)
        .options(
            joinedload(Medicine.manufacturer),
            joinedload(Medicine.dosage_form),
            selectinload(Medicine.ingredients),
        )
        .join(Manufacturer, Medicine.manufacturer_id == Manufacturer.id)
        .join(DosageForm, Medicine.dosage_form_id == DosageForm.id)
        .where(
            normalized(Medicine.brand_name) == _collapse(record.brand_name).lower(),
            normalized(Manufacturer.company_name) == _collapse(record.manufacturer).lower(),
            normalized(DosageForm.name) == _collapse(record.dosage_form).lower(),
        )
        .order_by(Medicine.id)
        .limit(CANDIDATE_LIMIT)
    ))


def _entry(record: SourceRecord, canonical: str) -> dict:
    return {
        "source_record_id": record.source_record_id,
        "source_name": record.source_name,
        "source_url": record.source_url,
        "brand_name": record.brand_name,
        "manufacturer": record.manufacturer,
        "dosage_form": record.dosage_form,
        "release_term_original": record.release_term,
        "release_type_canonical": canonical,
        "evidence": record.evidence,
    }


def _medicine_entry(record: SourceRecord, canonical: str, medicine: Medicine) -> dict:
    return {
        **_entry(record, canonical),
        "matched_medicine": {
            "id": medicine.id,
            "source_product_id": medicine.source_product_id,
            "brand_name": medicine.brand_name,
            "manufacturer": medicine.manufacturer.company_name,
            "dosage_form": medicine.dosage_form.name,
            "existing_release_type": medicine.release_type,
        },
    }


def run_enrichment(session: Session, records: list[SourceRecord],
                   duplicates: list[dict] | None = None,
                   source_path: str = "", source_rows: int = 0,
                   source_hash: str = "") -> dict:
    """Classify source records against the catalogue without writing anything."""
    sections: dict[str, list[dict]] = {name: [] for name in REPORT_SECTIONS}
    term_counts: Counter[tuple[str, str]] = Counter()

    for record in sorted(records, key=lambda r: (r.source_name, r.source_record_id)):
        canonical, original = classify_release_term(record.release_term)
        term_counts[(original, canonical)] += 1

        entries = _source_entries(record.active_ingredients)
        if not entries:
            sections[INVALID].append({
                **_entry(record, canonical),
                "detail": "ingredient list is missing, unparseable or has no usable strengths",
            })
            continue

        source_signature = build_composition_signature(entries)
        exact = [
            medicine for medicine in _sql_candidates(session, record)
            if build_composition_signature(composition_entries(medicine))
            == source_signature
        ]

        if not exact:
            sections[UNMATCHED].append({
                **_entry(record, canonical),
                "detail": "no medicine matches brand, manufacturer, dosage form and "
                           "complete composition with strengths",
            })
        elif len(exact) > 1:
            sections[AMBIGUOUS].append({
                **_entry(record, canonical),
                "candidate_medicine_ids": [medicine.id for medicine in exact],
                "detail": "multiple medicines have the same identity fields",
            })
        elif canonical == "unspecified":
            sections[NO_RELEASE].append({
                **_entry(record, canonical),
                "matched_medicine": {
                    "id": exact[0].id,
                    "source_product_id": exact[0].source_product_id,
                    "brand_name": exact[0].brand_name,
                },
                "detail": f"release term {original!r} is not explicitly documented",
            })
        else:
            medicine = exact[0]
            existing_canonical, existing_original = classify_release_term(medicine.release_type)
            if release_type_stated(medicine.release_type):
                if existing_canonical == canonical:
                    sections[ALREADY_VERIFIED].append(
                        _medicine_entry(record, canonical, medicine))
                else:
                    sections[CONFLICT_EXISTING].append({
                        **_medicine_entry(record, canonical, medicine),
                        "detail": f"existing {existing_original!r} differs from "
                                   f"source {original!r}",
                    })
            else:
                sections[VERIFIED].append(_medicine_entry(record, canonical, medicine))

    # Sources disagreeing about one medicine are conflicts, not candidates.
    by_medicine: dict[int, list[dict]] = defaultdict(list)
    for item in sections[VERIFIED]:
        by_medicine[item["matched_medicine"]["id"]].append(item)
    for medicine_id, items in by_medicine.items():
        canonicals = {item["release_type_canonical"] for item in items}
        if len(canonicals) > 1:
            for item in items:
                sections[VERIFIED].remove(item)
                sections[CONFLICT_SOURCES].append({
                    **item,
                    "detail": "source records disagree: "
                              + ", ".join(sorted(canonicals)),
                })

    counts = {name: len(sections[name]) for name in REPORT_SECTIONS}
    return {
        "source": {
            "path": source_path,
            "sha256": source_hash,
            "records": source_rows,
            "records_after_deduplication": len(records),
            "duplicates_removed": len(duplicates or []),
        },
        "duplicates": duplicates or [],
        "release_terms": {
            original: {"canonical": canonical, "count": count}
            for (original, canonical), count in sorted(term_counts.items())
        },
        "counts": counts,
        "policy": {
            "database_updates": "none; review-only until an approved source and a "
                                 "conflict-resolution process exist",
            "matching": "exact normalized brand, manufacturer, dosage form and "
                        "complete composition with strengths",
            "fuzzy_matching_used": False,
            "llm_used": False,
            "existing_values": "never overwritten",
            "ambiguous_records": "never updated automatically",
        },
        **sections,
    }
