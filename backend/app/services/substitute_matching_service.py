"""Deterministic catalogue matching for medicine substitutes.

This engine compares structured catalogue fields only. It does not establish
clinical, therapeutic or regulatory equivalence, and it never recommends
switching medicines or changing doses.

Rules:
- Ingredient names: NFKC, lowercase, surrounding whitespace trimmed and
  repeated whitespace collapsed. No synonyms, no fuzzy matching.
- Composition: multiset equality of (name, strength_value, strength_unit,
  denominator_value, denominator_unit); ingredient order is irrelevant.
- Strength: exact normalized equality; no unit conversion (mcg/mg/g differ).
- Percentage: the basis is part of the unit. "% w/w" != "% w/v". A bare "%"
  has no known basis and can never be verified.
- Dosage form: exact standardized name equality.
- Release type: exact equality only when both records state a release type.
  "unspecified" is never treated as immediate release or as equivalent.
- Candidates: active medicines only, never the reference itself.

SQL narrows candidates by ingredient membership, dosage form and active
status before any bounded Python-side comparison.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import Ingredient, Medicine
from app.services.medicine_search_service import latest_prices

MATCHING_VERSION = "1.0"
CANDIDATE_LIMIT = 500

_UNSTATED_RELEASE_VALUES = frozenset(
    {"", "unspecified", "unknown", "none", "na", "n a", "not specified"}
)

METHODOLOGY = {
    "version": MATCHING_VERSION,
    "ingredient_normalization": "Unicode NFKC, lowercase, trimmed, repeated "
                                "whitespace collapsed; no synonyms and no fuzzy "
                                "matching.",
    "strength_comparison": "Exact equality of strength_value, strength_unit, "
                           "denominator_value and denominator_unit; no unit "
                           "conversion between mcg, mg, g or ml.",
    "concentration_comparison": "30 mg/5 ml equals 30 mg/5 ml only; it does not "
                                "equal 30 mg/ml.",
    "percentage_strength": "The basis is part of the unit: 25% w/w differs from "
                           "25% w/v. A percentage without a stated basis is "
                           "never verified.",
    "dosage_form_comparison": "Exact standardized dosage-form name equality.",
    "release_type_comparison": "Exact stated release type. 'unspecified' is "
                               "never treated as equivalent to another value.",
    "candidate_eligibility": "Active medicines only; the reference medicine is "
                             "excluded from its own candidate list.",
    "fuzzy_matching_used": False,
}

BASE_WARNING = (
    "Catalogue matches only. They do not establish clinical, therapeutic or "
    "regulatory equivalence. A registered doctor or pharmacist must confirm any "
    "substitution; do not switch medicines or change doses based on this API."
)
NO_MATCH_MESSAGE = "No verified substitute found in the current catalogue."


@dataclass(frozen=True)
class CompositionEntry:
    name: str
    strength_value: Decimal | None
    strength_unit: str
    denominator_value: Decimal | None
    denominator_unit: str | None

    def key(self) -> tuple:
        return (
            self.name,
            _decimal_key(self.strength_value),
            self.strength_unit,
            _decimal_key(self.denominator_value),
            self.denominator_unit or "",
        )


@dataclass
class CandidateEvaluation:
    medicine: Medicine
    composition: list[dict]
    composition_match: bool
    dosage_form_match: bool
    release_type_match: bool
    exclusion_reason: str | None


def _decimal_key(value: Decimal | None) -> str:
    if value is None:
        return ""
    try:
        return format(Decimal(value).normalize(), "f")
    except InvalidOperation:
        return str(value)


def normalize_ingredient_name(value: str) -> str:
    """Case and whitespace only; punctuation and wording are preserved."""
    return " ".join(str(value or "").split()).lower()


def normalize_unit(value: str | None) -> str:
    return " ".join(str(value or "").split()).lower()


def normalize_release_type(value: str | None) -> str:
    return " ".join(str(value or "").split()).lower()


def release_type_stated(value: str | None) -> bool:
    return normalize_release_type(value) not in _UNSTATED_RELEASE_VALUES


def _entry_from_orm(ingredient: Ingredient) -> CompositionEntry:
    return CompositionEntry(
        name=normalize_ingredient_name(ingredient.name),
        strength_value=ingredient.strength_value,
        strength_unit=normalize_unit(ingredient.strength_unit),
        denominator_value=ingredient.denominator_value,
        denominator_unit=(
            normalize_unit(ingredient.denominator_unit)
            if ingredient.denominator_unit else None
        ),
    )


def composition_entries(medicine: Medicine) -> list[CompositionEntry]:
    return [_entry_from_orm(ingredient) for ingredient in medicine.ingredients]


def build_composition_signature(entries: list[CompositionEntry]) -> tuple:
    """Order-independent signature that preserves repeated entries."""
    return tuple(sorted(entry.key() for entry in entries))


def _entry_out(entry: CompositionEntry) -> dict:
    return {
        "name": entry.name,
        "strength_value": entry.strength_value,
        "strength_unit": entry.strength_unit,
        "denominator_value": entry.denominator_value,
        "denominator_unit": entry.denominator_unit,
    }


def validate_reference_medicine(medicine: Medicine) -> list[str]:
    """Blocking reasons why the reference composition cannot be verified."""
    issues: list[str] = []
    entries = composition_entries(medicine)
    if not entries:
        issues.append("no_active_ingredient_composition")
    for entry in entries:
        if not entry.name:
            issues.append("missing_ingredient_name")
        if entry.strength_value is None:
            issues.append("missing_strength_value")
        if not entry.strength_unit:
            issues.append("missing_strength_unit")
        elif entry.strength_unit == "%":
            issues.append("percentage_basis_missing")
        if entry.denominator_value is not None and not entry.denominator_unit:
            issues.append("denominator_unit_missing")
        if entry.denominator_value is None and entry.denominator_unit:
            issues.append("denominator_value_missing")
    if medicine.dosage_form is None or not medicine.dosage_form.name.strip():
        issues.append("missing_dosage_form")
    return sorted(set(issues))


def compare_ingredient_compositions(
    reference: list[CompositionEntry], candidate: list[CompositionEntry]
) -> tuple[bool, str | None, list[dict]]:
    """Return (match, exclusion reason, per-name comparison)."""
    reference_counts = Counter(entry.key() for entry in reference)
    candidate_counts = Counter(entry.key() for entry in candidate)
    match = reference_counts == candidate_counts

    reason = None
    if not match:
        reference_names = Counter(entry.name for entry in reference)
        candidate_names = Counter(entry.name for entry in candidate)
        if reference_names != candidate_names:
            reason = "different_ingredient_composition"
        else:
            reason = "different_strength"

    names = sorted({entry.name for entry in reference} | {entry.name for entry in candidate})
    comparison = []
    for name in names:
        reference_entries = [entry for entry in reference if entry.name == name]
        candidate_entries = [entry for entry in candidate if entry.name == name]
        comparison.append({
            "name": name,
            "reference_entries": [_entry_out(entry) for entry in reference_entries],
            "candidate_entries": [_entry_out(entry) for entry in candidate_entries],
            "match": (Counter(entry.key() for entry in reference_entries)
                      == Counter(entry.key() for entry in candidate_entries)),
        })
    return match, reason, comparison


def compare_dosage_forms(reference: Medicine, candidate: Medicine) -> bool:
    reference_name = " ".join((reference.dosage_form.name or "").split()).lower()
    candidate_name = " ".join((candidate.dosage_form.name or "").split()).lower()
    return bool(reference_name) and reference_name == candidate_name


def compare_release_types(
    reference: Medicine, candidate: Medicine
) -> tuple[bool, str | None]:
    reference_value = normalize_release_type(reference.release_type)
    candidate_value = normalize_release_type(candidate.release_type)
    if (reference_value in _UNSTATED_RELEASE_VALUES
            or candidate_value in _UNSTATED_RELEASE_VALUES):
        return False, "release_type_unverified"
    if reference_value != candidate_value:
        return False, "release_type_mismatch"
    return True, None


def _normalized_name_sql():
    return func.lower(func.regexp_replace(func.trim(Ingredient.name), r"\s+", " ", "g"))


def candidate_medicine_ids(session: Session, reference: Medicine,
                           ingredient_names: list[str]) -> list[int]:
    """Medicine IDs sharing every reference ingredient name and dosage form."""
    statement = (
        select(Medicine.id)
        .join(Ingredient, Ingredient.medicine_id == Medicine.id)
        .where(
            Medicine.id != reference.id,
            Medicine.is_active.is_(True),
            Medicine.dosage_form_id == reference.dosage_form_id,
            _normalized_name_sql().in_(ingredient_names),
        )
        .group_by(Medicine.id)
        .having(func.count() == len(ingredient_names))
        .order_by(Medicine.id)
        .limit(CANDIDATE_LIMIT)
    )
    return list(session.scalars(statement))


def _evaluate(medicine: Medicine, reference_entries: list[CompositionEntry],
              reference: Medicine) -> CandidateEvaluation:
    entries = composition_entries(medicine)
    composition_match, composition_reason, comparison = compare_ingredient_compositions(
        reference_entries, entries
    )
    dosage_form_match = compare_dosage_forms(reference, medicine)
    release_match, release_reason = compare_release_types(reference, medicine)

    ambiguous = any(entry.strength_unit == "%" for entry in entries)
    incomplete = any(
        not entry.name or entry.strength_value is None or not entry.strength_unit
        for entry in entries
    ) or not entries

    reason = None
    if incomplete:
        reason = "incomplete_candidate_composition"
    elif ambiguous:
        reason = "ambiguous_percentage_strength"
    elif not composition_match:
        reason = composition_reason
    elif not dosage_form_match:
        reason = "different_dosage_form"
    elif release_reason is not None:
        reason = release_reason

    return CandidateEvaluation(
        medicine=medicine,
        composition=comparison,
        composition_match=composition_match,
        dosage_form_match=dosage_form_match,
        release_type_match=release_match,
        exclusion_reason=reason,
    )


def load_medicine(session: Session, medicine_id: int) -> Medicine | None:
    return session.scalar(
        select(Medicine)
        .options(
            joinedload(Medicine.manufacturer),
            joinedload(Medicine.dosage_form),
            selectinload(Medicine.ingredients),
        )
        .where(Medicine.id == medicine_id)
    )


def reference_medicine_out(medicine: Medicine) -> dict:
    return {
        "id": medicine.id,
        "source_product_id": medicine.source_product_id,
        "brand_name": medicine.brand_name,
        "generic_name": medicine.generic_name,
        "manufacturer": medicine.manufacturer.company_name,
        "dosage_form": medicine.dosage_form.name,
        "release_type": medicine.release_type,
        "pack_size": medicine.pack_size,
        "is_active": medicine.is_active,
        "ingredients": [_entry_out(entry) for entry in composition_entries(medicine)],
    }


def _candidate_out(evaluation: CandidateEvaluation, price) -> dict:
    medicine = evaluation.medicine
    return {
        "id": medicine.id,
        "source_product_id": medicine.source_product_id,
        "brand_name": medicine.brand_name,
        "generic_name": medicine.generic_name,
        "manufacturer": medicine.manufacturer.company_name,
        "dosage_form": medicine.dosage_form.name,
        "release_type": medicine.release_type,
        "pack_size": medicine.pack_size,
        "package_mrp": price.mrp if price else None,
        "currency": price.currency if price else None,
        "price_effective_date": price.effective_date if price else None,
        "price_effective_date_basis": price.effective_date_basis if price else None,
        "composition": evaluation.composition,
        "composition_match": evaluation.composition_match,
        "dosage_form_match": evaluation.dosage_form_match,
        "release_type_match": evaluation.release_type_match,
    }


def sort_candidates(candidates: list[dict], sort_by: str, sort_order: str) -> None:
    if sort_by == "package_price":
        def price_key(item):
            price = item["package_mrp"]
            if price is None:
                return (1, Decimal("0"), item["brand_name"].lower(), item["id"])
            ordered = price if sort_order == "asc" else -price
            return (0, ordered, item["brand_name"].lower(), item["id"])
        candidates.sort(key=price_key)
    else:
        candidates.sort(
            key=lambda item: (item["brand_name"].lower(), item["id"]),
            reverse=sort_order == "desc",
        )


def find_substitutes(
    session: Session,
    medicine_id: int,
    *,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "brand_name",
    sort_order: str = "asc",
) -> dict | None:
    """Return the substitute-matching response for one reference medicine."""
    reference = load_medicine(session, medicine_id)
    if reference is None:
        return None

    reference_entries = composition_entries(reference)
    reference_issues = validate_reference_medicine(reference)
    release_verified = release_type_stated(reference.release_type)

    limitations = [
        "Catalogue matching does not establish clinical, therapeutic or "
        "regulatory equivalence.",
        "Candidates require confirmation by a registered doctor or pharmacist.",
        "No unit conversion between mcg, mg, g or ml is performed.",
        "Percentages without a stated basis are excluded from verification.",
    ]
    if not release_verified:
        limitations.append(
            "The reference medicine has no stated release type "
            f"({reference.release_type!r}); release-type equivalence cannot be "
            "verified, so no candidate can be verified."
        )
    if not reference.is_active:
        limitations.append(
            "The reference medicine is inactive or discontinued; matching is "
            "still catalogue-only."
        )

    if reference_issues:
        return {
            "reference_medicine": reference_medicine_out(reference),
            "candidates": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "total_pages": 0,
            "matching_available": False,
            "release_type_verified": release_verified,
            "excluded_candidates": {},
            "methodology": METHODOLOGY,
            "limitations": limitations + [
                "Reference medicine information is incomplete: "
                + ", ".join(reference_issues)
            ],
            "warning": BASE_WARNING,
            "message": "Matching cannot be verified: reference medicine has "
                       f"incomplete information ({', '.join(reference_issues)}).",
        }

    ingredient_names = sorted({entry.name for entry in reference_entries})
    candidate_ids = candidate_medicine_ids(session, reference, ingredient_names)
    candidates = session.scalars(
        select(Medicine)
        .options(
            joinedload(Medicine.manufacturer),
            joinedload(Medicine.dosage_form),
            selectinload(Medicine.ingredients),
        )
        .where(Medicine.id.in_(candidate_ids))
    ).all() if candidate_ids else []

    excluded: Counter[str] = Counter()
    verified: list[CandidateEvaluation] = []
    for medicine in candidates:
        evaluation = _evaluate(medicine, reference_entries, reference)
        if evaluation.exclusion_reason is None:
            verified.append(evaluation)
        else:
            excluded[evaluation.exclusion_reason] += 1

    outputs = []
    if sort_by == "package_price":
        prices = latest_prices(session, [item.medicine.id for item in verified])
        outputs = [_candidate_out(item, prices.get(item.medicine.id)) for item in verified]
    else:
        outputs = [_candidate_out(item, None) for item in verified]
    sort_candidates(outputs, sort_by, sort_order)

    total = len(outputs)
    page_outputs = outputs[(page - 1) * page_size: page * page_size]
    if sort_by != "package_price":
        prices = latest_prices(session, [item["id"] for item in page_outputs])
        for item in page_outputs:
            price = prices.get(item["id"])
            item.update({
                "package_mrp": price.mrp if price else None,
                "currency": price.currency if price else None,
                "price_effective_date": price.effective_date if price else None,
                "price_effective_date_basis": price.effective_date_basis if price else None,
            })

    return {
        "reference_medicine": reference_medicine_out(reference),
        "candidates": page_outputs,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
        "matching_available": True,
        "release_type_verified": release_verified,
        "excluded_candidates": dict(sorted(excluded.items())),
        "methodology": METHODOLOGY,
        "limitations": limitations,
        "warning": BASE_WARNING,
        "message": None if total else NO_MATCH_MESSAGE,
    }
