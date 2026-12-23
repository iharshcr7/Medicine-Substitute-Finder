"""Deterministic strength parsing, normalization and recovery for Revooda.

Also runs the strength pipeline when executed:
    python scripts/strength_normalizer.py

Rules: Decimal only, never eval(), never infer a strength that is not written,
and never convert a percentage whose basis is unknown.
"""

import ast
import csv
import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = PROJECT_ROOT / "datasets" / "raw" / "indian_pharmaceutical_products_clean.csv"
PROCESSED_DIR = PROJECT_ROOT / "datasets" / "processed"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"

_UNIT_ALIASES = {
    "mg": "mg", "milligram": "mg",
    "mcg": "mcg", "ug": "mcg", "\u00b5g": "mcg", "microgram": "mcg",
    "g": "g", "gm": "g", "gram": "g",
    "ml": "ml", "millilitre": "ml", "milliliter": "ml",
    "iu": "iu",
    "unit": "unit", "units": "unit",
    "%": "%",
}

_STRENGTH_RE = re.compile(
    r"^(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>micrograms?|milligrams?|grams?|millilit(?:re|er)s?|mcg|mg|gm|g|ml|iu|units?|%)"
    r"(?:\s*(?P<basis>w/w|w/v|v/v))?"
    r"(?:\s*/\s*(?P<den_value>\d+(?:\.\d+)?)?\s*(?P<den_unit>ml|g|mg|dose|actuation))?$",
    re.IGNORECASE,
)

# A candidate must start at a number boundary and end at a non-letter,
# so ".5mg" and "2.5mlmg" never yield the misleading "5mg" / "2.5ml".
_CANDIDATE_RE = re.compile(
    r"(?<![\d.])\d+(?:\.\d+)?\s*(?:mcg|mg|gm|g|ml|iu|units?|%)"
    r"(?:\s*(?:w/w|w/v|v/v))?"
    r"(?:\s*/\s*\d*(?:\.\d+)?\s*(?:ml|g|mg|dose|actuation))?"
    r"(?![a-zA-Z])",
    re.IGNORECASE,
)

STATUSES = ("normalized", "recovered", "missing", "ambiguous", "unsupported")


@dataclass(frozen=True)
class NormalizedStrength:
    """One ingredient entry's strength, original value preserved.

    strength_unit holds "% w/w" / "% w/v" / "% v/v" when a percentage basis
    is stated, plain "%" when it is not.
    """

    strength_value: Decimal | None
    strength_unit: str | None
    denominator_value: Decimal | None
    denominator_unit: str | None
    original_strength: str
    extraction_source: str  # strength_field | full_description | none
    normalization_status: str  # normalized | recovered | missing | ambiguous | unsupported
    note: str = ""


def _empty(original: str, source: str, status: str, note: str = "") -> NormalizedStrength:
    return NormalizedStrength(None, None, None, None, original, source, status, note)


def _canonical_unit(unit: str, basis: str | None) -> str:
    canonical = _UNIT_ALIASES.get(unit.lower(), unit.lower())
    if canonical == "%" and basis:
        return f"% {basis.lower()}"
    return canonical


def normalize_strength(text: str, source: str = "strength_field") -> NormalizedStrength:
    """Parse one strength string without guessing.

    Returns 'normalized' when fully understood, 'ambiguous' when the value is
    readable but its meaning is not (a percentage with no basis), 'unsupported'
    for malformed formats, and 'missing' for an empty value.
    """
    original = (text or "").strip()
    if not original:
        return _empty(original, "none", "missing")

    match = _STRENGTH_RE.fullmatch(original)
    if not match:
        return _empty(original, source, "unsupported", "unrecognized strength format")

    value = Decimal(match["value"])
    unit = _canonical_unit(match["unit"], match["basis"])
    denominator_value = None
    denominator_unit = None
    if match["den_unit"]:
        denominator_value = Decimal(match["den_value"]) if match["den_value"] else Decimal(1)
        denominator_unit = match["den_unit"].lower()

    if unit == "%" and not match["basis"]:
        return NormalizedStrength(
            value, unit, denominator_value, denominator_unit, original, source, "ambiguous",
            "percentage basis not stated; value preserved, not converted",
        )
    return NormalizedStrength(
        value, unit, denominator_value, denominator_unit, original, source, "normalized"
    )


def extract_strengths(description: str) -> list[str]:
    """Distinct explicit strength tokens in a description, in order of appearance."""
    found: list[str] = []
    for match in _CANDIDATE_RE.finditer(description or ""):
        token = match.group(0).strip()
        if token not in found:
            found.append(token)
    return found


def normalize_ingredient(name: str, strength: str, full_description: str) -> NormalizedStrength:
    """Normalize one ingredient, recovering only from explicit description text."""
    base = normalize_strength(strength, "strength_field")
    if base.normalization_status in {"normalized", "ambiguous"}:
        return base
    if base.normalization_status == "unsupported":
        # The description usually repeats the same broken value, so recovering
        # from it could silently change .5mg into 5mg. Manual review only.
        return replace(base, note="malformed original; not recovered from description")

    description = full_description or ""
    candidates = extract_strengths(description)
    if not candidates:
        return replace(base, note="no explicit strength in full_description")
    if len(candidates) > 1:
        return replace(base, normalization_status="ambiguous",
                       note=f"multiple candidate strengths: {', '.join(candidates)}")
    if name and name.lower() not in description.lower():
        return replace(base, normalization_status="ambiguous",
                       note="ingredient name not present in full_description")

    candidate = normalize_strength(candidates[0], "full_description")
    if candidate.normalization_status == "normalized":
        return replace(candidate, normalization_status="recovered",
                       note=f"recovered from full_description: {candidates[0]}")
    return candidate


def normalize_composition(items: list[dict]) -> list[NormalizedStrength]:
    """Normalize every ingredient of one product independently, preserving order."""
    return [
        normalize_ingredient(
            str(item.get("name") or ""),
            str(item.get("strength") or ""),
            str(item.get("full_description") or ""),
        )
        for item in items
        if isinstance(item, dict)
    ]


# --------------------------------------------------------------------------- pipeline

NORMALIZED_FIELDS = [
    "product_id", "brand_name", "ingredient_index", "ingredient_name",
    "original_strength", "full_description", "strength_value", "strength_unit",
    "denominator_value", "denominator_unit", "extraction_source",
    "normalization_status", "note",
]


def _strength_row(product_id, brand_name, index, name, full_description, result):
    row = {
        "product_id": product_id,
        "brand_name": brand_name,
        "ingredient_index": index,
        "ingredient_name": name,
        "full_description": full_description,
        **asdict(result),
    }
    return {field: row[field] for field in NORMALIZED_FIELDS}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pct(part: int, whole: int) -> float:
    return round(100 * part / whole, 4) if whole else 0.0


def run_pipeline() -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    paths = {
        "normalized": PROCESSED_DIR / "revooda_strength_normalized.csv",
        "recovered": PROCESSED_DIR / "revooda_strength_recovered.csv",
        "unresolved": PROCESSED_DIR / "revooda_strength_unresolved.csv",
        "validation": PROCESSED_DIR / "revooda_ingredient_validation.csv",
    }
    handles = {
        key: path.open("w", newline="", encoding="utf-8")
        for key, path in paths.items()
        if key != "validation"
    }
    writers = {
        key: csv.DictWriter(handle, fieldnames=NORMALIZED_FIELDS)
        for key, handle in handles.items()
    }
    for writer in writers.values():
        writer.writeheader()

    status_counts, source_counts, unit_counts = Counter(), Counter(), Counter()
    denominator_counts, unsupported, products = Counter(), Counter(), {}
    total_entries = 0

    with CSV_PATH.open(newline="", encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            product_id, brand = row["product_id"], row["brand_name"]
            try:
                ingredients = ast.literal_eval(row["active_ingredients"])
                if not isinstance(ingredients, list):
                    ingredients = []
            except (ValueError, SyntaxError):
                ingredients = []
            declared = int(row["num_active_ingredients"] or 0)

            names, unresolved = [], 0
            for index, item in enumerate(ingredients):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                description = str(item.get("full_description") or "")
                result = normalize_ingredient(name, str(item.get("strength") or ""), description)

                total_entries += 1
                names.append(name.lower())
                status_counts[result.normalization_status] += 1
                source_counts[result.extraction_source] += 1
                if result.strength_unit:
                    unit_counts[result.strength_unit] += 1
                if result.denominator_unit:
                    denominator_counts[result.denominator_unit] += 1
                if result.normalization_status == "unsupported":
                    unsupported[result.original_strength] += 1
                if result.normalization_status != "normalized":
                    unresolved += 1

                entry = _strength_row(product_id, brand, index, name, description, result)
                writers["normalized"].writerow(entry)
                if result.extraction_source == "full_description" and result.normalization_status == "recovered":
                    writers["recovered"].writerow(entry)
                if result.normalization_status in {"missing", "ambiguous", "unsupported"}:
                    writers["unresolved"].writerow(entry)

            duplicates = sorted({n for n in names if n and names.count(n) > 1})
            products[product_id] = {
                "product_id": product_id,
                "brand_name": brand,
                "declared_count": declared,
                "parsed_count": len(ingredients),
                "count_match": declared == len(ingredients),
                "ingredient_names": " | ".join(names),
                "duplicate_ingredient_names": " | ".join(duplicates),
                "unresolved_entries": unresolved,
                "all_strengths_present": unresolved == 0,
            }

    for handle in handles.values():
        handle.close()

    validation_fields = (
        [*next(iter(products.values())).keys(), "validation_status"] if products else ["validation_status"]
    )
    count_mismatches = sum(not p["count_match"] for p in products.values())
    duplicate_products = sum(bool(p["duplicate_ingredient_names"]) for p in products.values())
    products_with_unresolved = sum(p["unresolved_entries"] > 0 for p in products.values())
    with paths["validation"].open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=validation_fields)
        writer.writeheader()
        for product in products.values():
            product["validation_status"] = (
                "ok" if product["count_match"] and not product["duplicate_ingredient_names"]
                else "failed"
            )
            writer.writerow(product)

    recovered = status_counts["recovered"]
    remaining_missing = status_counts["missing"]
    manual_review = status_counts["ambiguous"] + status_counts["unsupported"]
    report = {
        "dataset": {
            "path": CSV_PATH.relative_to(PROJECT_ROOT).as_posix(),
            "sha256": _sha256(CSV_PATH),
        },
        "totals": {
            "products": len(products),
            "ingredient_entries": total_entries,
            "products_with_unresolved": products_with_unresolved,
        },
        "status_counts": dict(status_counts),
        "extraction_source_counts": dict(source_counts),
        "strength_unit_counts": dict(unit_counts),
        "denominator_unit_counts": dict(denominator_counts),
        "unsupported_formats": dict(unsupported),
        "strengths_recovered_from_description": recovered,
        "remaining_missing_strengths": remaining_missing,
        "manual_review_required": manual_review,
        "validation": {
            "products_checked": len(products),
            "declared_count_mismatches": count_mismatches,
            "products_with_duplicate_ingredient_names": duplicate_products,
            "products_with_all_strengths_present": len(products) - products_with_unresolved,
        },
        "notes": [
            "Deterministic parsing only; no LLM or inferred values.",
            "Percentage strengths without a stated basis stay ambiguous and unconverted.",
            "Automated normalization is not clinical validation.",
        ],
    }
    (REPORTS_DIR / "strength_normalization_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )

    summary_rows = []
    for category, counter, basis in [
        ("normalization_status", status_counts, "entries"),
        ("extraction_source", source_counts, "entries"),
        ("strength_unit", unit_counts, "entries"),
        ("denominator_unit", denominator_counts, "entries"),
        ("unsupported_format", unsupported, "entries"),
        ("validation_count_mismatch", Counter({"products": count_mismatches}), "products"),
        ("validation_duplicate_ingredients", Counter({"products": duplicate_products}), "products"),
        ("validation_unresolved_strengths", Counter({"products": products_with_unresolved}), "products"),
    ]:
        whole = total_entries if basis == "entries" else len(products)
        for value, count in counter.most_common():
            summary_rows.append({"category": category, "value": value, "count": count,
                                 "basis": basis, "pct": _pct(count, whole)})

    with (REPORTS_DIR / "strength_normalization_summary.csv").open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=["category", "value", "count", "basis", "pct"])
        writer.writeheader()
        writer.writerows(summary_rows)

    print(f"Entries: {total_entries:,} across {len(products):,} products")
    print(f"Status: {dict(status_counts)}")
    print(f"Recovered: {recovered:,} | missing: {remaining_missing:,} | manual review: {manual_review:,}")
    print(f"Count mismatches: {count_mismatches} | duplicate ingredients: {duplicate_products}")
    print("Automated normalization only; this is not clinical validation.")


if __name__ == "__main__":
    run_pipeline()
