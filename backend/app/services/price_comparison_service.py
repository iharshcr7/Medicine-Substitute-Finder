"""Catalogue price comparison for medicines sharing an exact composition.

Composition and dosage form must match exactly (ingredient names, strengths,
units and concentration denominators). Release-type equivalence is reported but
never required and never claimed. Results are catalogue comparisons, not
verified substitutes and not medical recommendations.

SQL narrows candidates by dosage form, active status and ingredient membership
using the same bounded strategy as the substitute matching engine.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import Medicine
from app.services.medicine_search_service import latest_prices
from app.services.substitute_matching_service import (
    candidate_medicine_ids,
    compare_dosage_forms,
    compare_ingredient_compositions,
    compare_release_types,
    composition_entries,
    load_medicine,
    reference_medicine_out,
    release_type_stated,
    sort_candidates,
    validate_reference_medicine,
)

WARNING = (
    "Composition-matched products are catalogue comparisons only. Release-type "
    "equivalence is not verified. These results are not medical recommendations "
    "or confirmation of clinical equivalence. Consult a registered doctor or "
    "pharmacist before considering any medicine change."
)
NO_MATCH_MESSAGE = "No composition-matched products found in the current catalogue."


def _limitations(reference) -> list[str]:
    limitations = [
        "Package prices refer to the pack size shown; they are not per-tablet "
        "or per-dose prices.",
        "A lower package price is not evidence that a medicine is better or "
        "clinically equivalent.",
        "Composition matching is deterministic and never uses fuzzy ingredient "
        "matching or an LLM.",
    ]
    if not release_type_stated(reference.release_type):
        limitations.append(
            "Release-type equivalence is unverified: the reference medicine has "
            f"no stated release type ({reference.release_type!r})."
        )
    return limitations


def find_price_comparisons(
    session: Session,
    medicine_id: int,
    *,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "package_price",
    sort_order: str = "asc",
) -> dict | None:
    """Return the price-comparison response for one reference medicine."""
    reference = load_medicine(session, medicine_id)
    if reference is None:
        return None

    entries = composition_entries(reference)
    issues = validate_reference_medicine(reference)
    release_verified = release_type_stated(reference.release_type)
    limitations = _limitations(reference)

    if issues:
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
            "limitations": limitations,
            "warning": WARNING,
            "message": "Comparison cannot be verified: reference medicine has "
                       f"incomplete information ({', '.join(issues)}).",
        }

    ingredient_names = sorted({entry.name for entry in entries})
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

    matched: list[dict] = []
    excluded: Counter[str] = Counter()
    for medicine in candidates:
        composition_match, composition_reason, comparison = (
            compare_ingredient_compositions(entries, composition_entries(medicine))
        )
        dosage_form_match = compare_dosage_forms(reference, medicine)
        release_match, _ = compare_release_types(reference, medicine)

        if not composition_match:
            excluded[composition_reason or "different_ingredient_composition"] += 1
            continue
        if not dosage_form_match:
            excluded["different_dosage_form"] += 1
            continue

        matched.append({
            "id": medicine.id,
            "source_product_id": medicine.source_product_id,
            "brand_name": medicine.brand_name,
            "generic_name": medicine.generic_name,
            "manufacturer": medicine.manufacturer.company_name,
            "dosage_form": medicine.dosage_form.name,
            "release_type": medicine.release_type,
            "pack_size": medicine.pack_size,
            "release_type_verified": release_match,
            "comparison_classification": (
                "composition_match_release_verified" if release_match
                else "composition_match_release_unverified"
            ),
            "composition": comparison,
        })

    prices = latest_prices(session, [item["id"] for item in matched])
    for item in matched:
        price = prices.get(item["id"])
        item.update({
            "package_mrp": price.mrp if price else None,
            "currency": price.currency if price else None,
            "price_effective_date": price.effective_date if price else None,
            "price_effective_date_basis": price.effective_date_basis if price else None,
            "price_per_unit": price.price_per_unit if price else None,
            "price_availability_status": "available" if price else "missing",
        })

    sort_candidates(matched, sort_by, sort_order)

    total = len(matched)
    return {
        "reference_medicine": reference_medicine_out(reference),
        "candidates": matched[(page - 1) * page_size: page * page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
        "matching_available": True,
        "release_type_verified": release_verified,
        "excluded_candidates": dict(sorted(excluded.items())),
        "limitations": limitations,
        "warning": WARNING,
        "message": None if total else NO_MATCH_MESSAGE,
    }
