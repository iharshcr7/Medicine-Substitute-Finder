"""Extract and classify products sharing the legacy medicine identity.

Legacy identity is the database constraint
(brand_name, manufacturer_id, pack_size), i.e. in the cleaned CSV
(brand_name, manufacturer, "pack_size pack_unit").

Reads the cleaned CSVs only (never writes to them) and writes:
- datasets/reports/revooda_identity_conflicts.csv
- datasets/reports/revooda_identity_conflict_summary.json

Records are only classified, never merged or modified.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROCESSED_DIR = PROJECT_ROOT / "datasets" / "processed"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"
MEDICINES_PATH = PROCESSED_DIR / "revooda_medicines_clean.csv"
INGREDIENTS_PATH = PROCESSED_DIR / "revooda_ingredients_clean.csv"

ELIGIBLE_STATUSES = frozenset({"valid", "valid_with_warnings"})
LEGITIMATE = "legitimate_variants"
EXACT = "exact_duplicate_representations"
MANUAL = "manual_review_required"

_RELEASE_RE = re.compile(
    r"\b(?:SR|XR|ER|CR|MR|PR|DR|TR|XL|LA)\b|extended release|sustained release|"
    r"prolonged release|modified release|retard",
    re.IGNORECASE,
)

CSV_FIELDS = [
    "conflict_group_id", "group_classification", "legacy_key", "source_product_id",
    "brand_name", "manufacturer", "pack_size", "pack_unit", "pack_label",
    "dosage_form", "active_ingredients", "ingredient_count",
    "composition_signature", "same_composition_source_ids", "release_info",
    "packaging_raw", "price_inr", "is_discontinued", "validation_status",
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pack_label(medicine: dict) -> str:
    label = " ".join(part for part in (
        medicine["pack_size"].strip(), medicine["pack_unit"].strip()
    ) if part)
    return label or "unspecified"


def legacy_key(medicine: dict) -> tuple[str, str, str]:
    return medicine["brand_name"], medicine["manufacturer"], pack_label(medicine)


def ingredient_label(ingredient: dict) -> str:
    strength = f"{ingredient['strength_value']} {ingredient['strength_unit']}".strip()
    if ingredient["denominator_value"] or ingredient["denominator_unit"]:
        denominator = " ".join(part for part in (
            ingredient["denominator_value"], ingredient["denominator_unit"]
        ) if part)
        strength = f"{strength}/{denominator}"
    return f"{ingredient['ingredient_name']} {strength}".strip()


def composition_signature(medicine: dict, ingredients: list[dict]) -> tuple:
    """Canonical (dosage form, composition, strengths) identity of one product."""
    if not ingredients:
        return ()
    parts = tuple(sorted(
        (
            ingredient["ingredient_name"].strip().lower(),
            ingredient["strength_value"],
            ingredient["strength_unit"],
            ingredient["denominator_value"],
            ingredient["denominator_unit"],
        )
        for ingredient in ingredients
    ))
    return (medicine["dosage_form_standardized"].strip().lower(), *parts)


def signature_label(signature: tuple) -> str:
    if not signature:
        return "<no composition>"
    dosage_form, *parts = signature
    ingredients = " | ".join(
        f"{name}:{value} {unit}".strip()
        + (f"/{denominator_value} {denominator_unit}".strip()
           if denominator_value or denominator_unit else "")
        for name, value, unit, denominator_value, denominator_unit in parts
    )
    return f"{dosage_form}::{ingredients}"


def release_info(medicine: dict) -> str:
    """Explicit release markers found in the source text, never inferred."""
    text = f"{medicine['brand_name']} {medicine['packaging_raw']}"
    return " | ".join(dict.fromkeys(
        match.group(0) for match in _RELEASE_RE.finditer(text)
    ))


def classify_group(products: list[dict]) -> str:
    """Classify one legacy-identity group from its composition signatures."""
    signatures = [product["signature"] for product in products]
    if not all(signatures):
        return MANUAL
    counts = Counter(signatures)
    shared = {signature: count for signature, count in counts.items() if count > 1}
    if not shared:
        return LEGITIMATE
    for signature in shared:
        members = [p for p in products if p["signature"] == signature]
        if len({(p["price_inr"], p["is_discontinued"]) for p in members}) > 1:
            return MANUAL
    if len(counts) > 1:
        # A group mixing exact duplicates with distinct variants is ambiguous.
        return MANUAL
    return EXACT


def load() -> tuple[list[dict], dict[str, list[dict]]]:
    with MEDICINES_PATH.open(newline="", encoding="utf-8") as handle:
        medicines = [
            row for row in csv.DictReader(handle)
            if row["validation_status"] in ELIGIBLE_STATUSES
        ]
    ingredients: dict[str, list[dict]] = defaultdict(list)
    with INGREDIENTS_PATH.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            ingredients[row["product_id"]].append(row)
    return medicines, ingredients


def build_outputs() -> tuple[list[dict], dict]:
    medicines, ingredients = load()
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for medicine in medicines:
        groups[legacy_key(medicine)].append(medicine)

    rows, classification, records_by_class = [], Counter(), Counter()
    for key, products in sorted(
        groups.items(), key=lambda item: (_numeric(item[0][2]), item[0])
    ):
        if len(products) < 2:
            continue
        group_id = "g" + hashlib.sha1(" | ".join(key).encode("utf-8")).hexdigest()[:12]
        prepared = []
        for medicine in products:
            entries = ingredients.get(medicine["product_id"], [])
            signature = composition_signature(medicine, entries)
            prepared.append({
                "medicine": medicine,
                "ingredients": entries,
                "signature": signature,
                "price_inr": medicine["price_inr"],
                "is_discontinued": medicine["is_discontinued"],
            })
        group_class = classify_group(prepared)
        classification[group_class] += 1
        records_by_class[group_class] += len(prepared)

        for product in prepared:
            medicine = product["medicine"]
            peers = [
                other["medicine"]["product_id"] for other in prepared
                if other is not product and other["signature"] == product["signature"]
            ]
            rows.append({
                "conflict_group_id": group_id,
                "group_classification": group_class,
                "legacy_key": " | ".join(key),
                "source_product_id": medicine["product_id"],
                "brand_name": medicine["brand_name"],
                "manufacturer": medicine["manufacturer"],
                "pack_size": medicine["pack_size"],
                "pack_unit": medicine["pack_unit"],
                "pack_label": pack_label(medicine),
                "dosage_form": medicine["dosage_form_standardized"],
                "active_ingredients": " + ".join(
                    ingredient_label(entry) for entry in product["ingredients"]
                ),
                "ingredient_count": len(product["ingredients"]),
                "composition_signature": signature_label(product["signature"]),
                "same_composition_source_ids": ";".join(peers),
                "release_info": release_info(medicine),
                "packaging_raw": medicine["packaging_raw"],
                "price_inr": medicine["price_inr"],
                "is_discontinued": medicine["is_discontinued"],
                "validation_status": medicine["validation_status"],
            })

    rows.sort(key=lambda row: (row["legacy_key"], _numeric(row["source_product_id"])))
    sizes = Counter(
        len(products) for products in groups.values() if len(products) > 1
    )
    summary = {
        "source": {
            "medicines": {"path": MEDICINES_PATH.relative_to(PROJECT_ROOT).as_posix(),
                          "sha256": sha256(MEDICINES_PATH)},
            "ingredients": {"path": INGREDIENTS_PATH.relative_to(PROJECT_ROOT).as_posix(),
                            "sha256": sha256(INGREDIENTS_PATH)},
        },
        "legacy_identity": ["brand_name", "manufacturer_id", "pack_size"],
        "eligible_records": len(medicines),
        "conflict_groups": sum(classification.values()),
        "records_in_conflict_groups": sum(records_by_class.values()),
        "records_blocked_if_constraint_kept": (
            sum(records_by_class.values()) - sum(classification.values())
        ),
        "group_size_distribution": {
            str(size): count for size, count in sorted(sizes.items())
        },
        "classification": {
            LEGITIMATE: classification[LEGITIMATE],
            EXACT: classification[EXACT],
            MANUAL: classification[MANUAL],
        },
        "records_by_classification": {
            LEGITIMATE: records_by_class[LEGITIMATE],
            EXACT: records_by_class[EXACT],
            MANUAL: records_by_class[MANUAL],
        },
        "classification_rules": {
            LEGITIMATE: "every product in the group has a distinct "
                        "(dosage form, ingredient composition, strengths) signature",
            EXACT: "all products share one signature and identical package price "
                   "and discontinued status",
            MANUAL: "a shared signature has conflicting price or discontinued "
                    "status, a group mixes duplicates with distinct variants, or "
                    "the composition is missing",
        },
        "release_information": "explicit markers (SR, XR, ER, ...) found in brand "
                               "or packaging text; never inferred",
        "policy": "No record is merged, modified or removed; classification only.",
    }
    return rows, summary


def _numeric(value: str) -> tuple:
    try:
        return (0, int(value), "")
    except (TypeError, ValueError):
        return (1, 0, str(value))


def main() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    rows, summary = build_outputs()
    with (REPORTS_DIR / "revooda_identity_conflicts.csv").open(
        "w", newline="", encoding="utf-8"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (REPORTS_DIR / "revooda_identity_conflict_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(f"Conflict groups: {summary['conflict_groups']} "
          f"({summary['records_in_conflict_groups']} records)")
    print(f"Classification: {summary['classification']}")
    print(f"Records blocked if the constraint is kept: "
          f"{summary['records_blocked_if_constraint_kept']}")


if __name__ == "__main__":
    main()
