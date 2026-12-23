"""Medicine catalogue search over PostgreSQL.

Ranking (highest first), with deterministic tie-breaking by match type,
brand name and medicine id:
1. exact brand match
2. exact generic match
3. exact ingredient match
4. brand prefix
5. generic prefix
6. partial SQL match (every query token appears in brand, generic or ingredient)
7. fuzzy match (RapidFuzz WRatio >= 80)

Fuzzy similarity only finds catalogue entries; it says nothing about clinical
equivalence. Free-text searches are scored over at most CANDIDATE_LIMIT SQL
candidates (ordered by medicine id for determinism) so a request never loads
the full table into application memory; for very broad terms the candidate
cap bounds which matches can be ranked.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from rapidfuzz import fuzz
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import DosageForm, Ingredient, Manufacturer, Medicine, PriceHistory
from app.utils.search_normalizer import escape_like, normalize_text, query_tokens

CANDIDATE_LIMIT = 1000
FUZZY_THRESHOLD = 80
MAX_PAGE_SIZE = 100

_MATCH_ORDER = {
    "exact_brand": 0,
    "exact_generic": 1,
    "exact_ingredient": 2,
    "prefix_brand": 3,
    "prefix_generic": 4,
    "partial": 5,
    "fuzzy": 6,
}


@dataclass(frozen=True)
class LatestPrice:
    mrp: Decimal
    currency: str
    effective_date: date
    effective_date_basis: str
    price_per_unit: Decimal | None


@dataclass
class SearchHit:
    id: int
    brand_name: str
    generic_name: str
    manufacturer: str
    dosage_form: str
    release_type: str
    pack_size: str
    match_type: str
    relevance_score: float
    price: Decimal | None = None


# --------------------------------------------------------------------------- SQL helpers


def _ingredient_exists(like_pattern: str):
    return exists(
        select(Ingredient.id).where(
            Ingredient.medicine_id == Medicine.id,
            func.lower(Ingredient.name).like(like_pattern),
        )
    )


def _token_condition(token: str):
    pattern = f"%{escape_like(token)}%"
    return or_(
        func.lower(Medicine.brand_name).like(pattern),
        func.lower(Medicine.generic_name).like(pattern),
        _ingredient_exists(pattern),
    )


def _prefix_condition(token: str):
    prefix = token[:3] if len(token) > 3 else token
    pattern = f"{escape_like(prefix)}%"
    return or_(
        func.lower(Medicine.brand_name).like(pattern),
        func.lower(Medicine.generic_name).like(pattern),
        _ingredient_exists(pattern),
    )


def _filter_conditions(manufacturer, dosage_form, ingredient) -> list:
    conditions = []
    if manufacturer and manufacturer.strip():
        text = " ".join(manufacturer.lower().split())
        conditions.append(
            func.lower(Manufacturer.company_name).like(f"%{escape_like(text)}%")
        )
    if dosage_form and dosage_form.strip():
        text = normalize_text(dosage_form)
        conditions.append(func.lower(DosageForm.name).like(f"%{escape_like(text)}%"))
    if ingredient and ingredient.strip():
        text = normalize_text(ingredient)
        conditions.append(_ingredient_exists(f"%{escape_like(text)}%"))
    return conditions


def _candidate_statement(conditions: list):
    return (
        select(
            Medicine.id,
            Medicine.brand_name,
            Medicine.generic_name,
            Medicine.release_type,
            Medicine.pack_size,
            Manufacturer.company_name.label("manufacturer"),
            DosageForm.name.label("dosage_form"),
        )
        .join(Manufacturer, Medicine.manufacturer_id == Manufacturer.id)
        .join(DosageForm, Medicine.dosage_form_id == DosageForm.id)
        .where(*conditions)
    )


def _count(session: Session, conditions: list) -> int:
    statement = (
        select(func.count(Medicine.id))
        .select_from(Medicine)
        .join(Manufacturer, Medicine.manufacturer_id == Manufacturer.id)
        .join(DosageForm, Medicine.dosage_form_id == DosageForm.id)
        .where(*conditions)
    )
    return session.scalar(statement) or 0


def _latest_price_subquery():
    ranked = (
        select(
            PriceHistory.medicine_id.label("medicine_id"),
            PriceHistory.mrp.label("mrp"),
            func.row_number().over(
                partition_by=PriceHistory.medicine_id,
                order_by=(PriceHistory.effective_date.desc(), PriceHistory.id.desc()),
            ).label("rank"),
        ).subquery()
    )
    return (
        select(ranked.c.medicine_id, ranked.c.mrp)
        .where(ranked.c.rank == 1)
        .subquery()
    )


def latest_prices(session: Session, medicine_ids: list[int]) -> dict[int, LatestPrice]:
    """Latest price per medicine in one query (no N+1)."""
    if not medicine_ids:
        return {}
    rows = session.execute(
        select(
            PriceHistory.medicine_id, PriceHistory.mrp, PriceHistory.currency,
            PriceHistory.effective_date, PriceHistory.effective_date_basis,
            PriceHistory.price_per_unit,
        )
        .where(PriceHistory.medicine_id.in_(medicine_ids))
        .order_by(
            PriceHistory.medicine_id,
            PriceHistory.effective_date.desc(),
            PriceHistory.id.desc(),
        )
    ).all()
    prices: dict[int, LatestPrice] = {}
    for row in rows:
        prices.setdefault(row.medicine_id, LatestPrice(
            mrp=row.mrp,
            currency=row.currency,
            effective_date=row.effective_date,
            effective_date_basis=row.effective_date_basis,
            price_per_unit=row.price_per_unit,
        ))
    return prices


def _ingredient_names(session: Session, medicine_ids: list[int]) -> dict[int, list[str]]:
    if not medicine_ids:
        return {}
    names: dict[int, list[str]] = defaultdict(list)
    for medicine_id, name in session.execute(
        select(Ingredient.medicine_id, Ingredient.name)
        .where(Ingredient.medicine_id.in_(medicine_ids))
        .order_by(Ingredient.medicine_id, Ingredient.id)
    ):
        names[medicine_id].append(name)
    return dict(names)


# --------------------------------------------------------------------------- scoring


def _score_hit(row, ingredient_names: list[str], query_norm: str,
               fuzzy_mode: bool) -> SearchHit | None:
    brand = normalize_text(row.brand_name)
    generic = normalize_text(row.generic_name)
    ingredients = [normalize_text(name) for name in ingredient_names]
    candidates = [value for value in (brand, generic, *ingredients) if value]
    ratio = max((fuzz.WRatio(query_norm, value) for value in candidates), default=0.0)

    if query_norm and brand == query_norm:
        match_type, base = "exact_brand", 100.0
    elif query_norm and generic == query_norm:
        match_type, base = "exact_generic", 95.0
    elif query_norm in ingredients:
        match_type, base = "exact_ingredient", 90.0
    elif query_norm and brand.startswith(query_norm):
        match_type, base = "prefix_brand", 85.0
    elif query_norm and generic.startswith(query_norm):
        match_type, base = "prefix_generic", 80.0
    elif fuzzy_mode:
        if ratio < FUZZY_THRESHOLD:
            return None
        match_type, base = "fuzzy", 30.0
    else:
        match_type, base = "partial", 60.0

    return SearchHit(
        id=row.id,
        brand_name=row.brand_name,
        generic_name=row.generic_name,
        manufacturer=row.manufacturer,
        dosage_form=row.dosage_form,
        release_type=row.release_type,
        pack_size=row.pack_size,
        match_type=match_type,
        relevance_score=round(base + ratio / 1000.0, 4),
    )


def _sort_hits(hits: list[SearchHit], sort_by: str, sort_order: str) -> None:
    if sort_by == "brand_name":
        hits.sort(key=lambda hit: (hit.brand_name.lower(), hit.id),
                  reverse=sort_order == "desc")
    elif sort_by == "price":
        def price_key(hit: SearchHit):
            if hit.price is None:
                return (1, Decimal("0"), hit.brand_name.lower(), hit.id)
            ordered = hit.price if sort_order == "asc" else -hit.price
            return (0, ordered, hit.brand_name.lower(), hit.id)
        hits.sort(key=price_key)
    else:
        hits.sort(key=lambda hit: (
            -hit.relevance_score if sort_order == "desc" else hit.relevance_score,
            _MATCH_ORDER.get(hit.match_type, 99),
            hit.brand_name.lower(),
            hit.id,
        ))


# --------------------------------------------------------------------------- public API


def _item(row, price: LatestPrice | None, match_type=None, score=None) -> dict:
    return {
        "id": row.id,
        "brand_name": row.brand_name,
        "generic_name": row.generic_name,
        "manufacturer": row.manufacturer,
        "dosage_form": row.dosage_form,
        "release_type": row.release_type,
        "pack_size": row.pack_size,
        "latest_package_price": price.mrp if price else None,
        "currency": price.currency if price else None,
        "search_match_type": match_type,
        "relevance_score": score,
    }


def _browse(session: Session, conditions: list, page: int, page_size: int,
            sort_by: str, sort_order: str) -> tuple[list[dict], int]:
    total = _count(session, conditions)
    statement = _candidate_statement(conditions)
    if sort_by == "price":
        latest = _latest_price_subquery()
        statement = statement.add_columns(latest.c.mrp).outerjoin(
            latest, latest.c.medicine_id == Medicine.id
        )
        price_order = latest.c.mrp.desc() if sort_order == "desc" else latest.c.mrp.asc()
        statement = statement.order_by(
            latest.c.mrp.is_(None), price_order,
            func.lower(Medicine.brand_name), Medicine.id,
        )
    else:
        # brand_name is indexed, so the ordered scan avoids sorting 247k rows.
        brand_order = Medicine.brand_name
        brand_order = brand_order.desc() if sort_order == "desc" else brand_order.asc()
        statement = statement.order_by(brand_order, Medicine.id)

    rows = session.execute(
        statement.offset((page - 1) * page_size).limit(page_size)
    ).all()
    prices = latest_prices(session, [row.id for row in rows])
    return [_item(row, prices.get(row.id)) for row in rows], total


def _search(session: Session, q: str, conditions: list, page: int, page_size: int,
            sort_by: str, sort_order: str) -> tuple[list[dict], int]:
    tokens = query_tokens(q)
    match = and_(*[_token_condition(token) for token in tokens])
    rows = session.execute(
        _candidate_statement([*conditions, match])
        .order_by(Medicine.id)
        .limit(CANDIDATE_LIMIT)
    ).all()

    fuzzy_mode = False
    if not rows:
        # Typo fallback: bound the candidate set by token prefixes before
        # running RapidFuzz in Python.
        prefix = or_(*[_prefix_condition(token) for token in tokens])
        rows = session.execute(
            _candidate_statement([*conditions, prefix])
            .order_by(Medicine.id)
            .limit(CANDIDATE_LIMIT)
        ).all()
        fuzzy_mode = True

    query_norm = normalize_text(q)
    ingredient_names = _ingredient_names(session, [row.id for row in rows])
    hits: list[SearchHit] = []
    for row in rows:
        hit = _score_hit(row, ingredient_names.get(row.id, []), query_norm, fuzzy_mode)
        if hit is not None:
            hits.append(hit)

    if sort_by == "price":
        prices = latest_prices(session, [hit.id for hit in hits])
        for hit in hits:
            hit.price = prices[hit.id].mrp if hit.id in prices else None
    _sort_hits(hits, sort_by, sort_order)

    total = len(hits)
    page_hits = hits[(page - 1) * page_size: page * page_size]
    prices = latest_prices(session, [hit.id for hit in page_hits])
    return [
        _item(hit, prices.get(hit.id), hit.match_type, hit.relevance_score)
        for hit in page_hits
    ], total


def search_medicines(
    session: Session,
    *,
    q: str | None = None,
    manufacturer: str | None = None,
    dosage_form: str | None = None,
    ingredient: str | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "relevance",
    sort_order: str = "desc",
) -> tuple[list[dict], int]:
    """Return one page of search items and the total result count.

    With a free-text query the total counts the bounded, ranked candidate set;
    without one it is the exact SQL count and pagination happens in the database.
    """
    conditions = _filter_conditions(manufacturer, dosage_form, ingredient)
    if q and normalize_text(q):
        return _search(session, q, conditions, page, page_size, sort_by, sort_order)
    return _browse(session, conditions, page, page_size, sort_by, sort_order)


def get_medicine_detail(session: Session, medicine_id: int) -> dict | None:
    medicine = session.scalar(
        select(Medicine)
        .options(
            joinedload(Medicine.manufacturer),
            joinedload(Medicine.dosage_form),
            selectinload(Medicine.ingredients),
        )
        .where(Medicine.id == medicine_id)
    )
    if medicine is None:
        return None
    price = latest_prices(session, [medicine.id]).get(medicine.id)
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
        "prescription_required": medicine.prescription_required,
        "ingredients": [
            {
                "name": ingredient.name,
                "strength_value": ingredient.strength_value,
                "strength_unit": ingredient.strength_unit,
                "denominator_value": ingredient.denominator_value,
                "denominator_unit": ingredient.denominator_unit,
            }
            for ingredient in medicine.ingredients
        ],
        "latest_package_price": price.mrp if price else None,
        "currency": price.currency if price else None,
        "price_effective_date": price.effective_date if price else None,
        "price_effective_date_basis": price.effective_date_basis if price else None,
        "price_per_unit": price.price_per_unit if price else None,
    }


def list_filters(session: Session) -> dict:
    manufacturers = session.scalars(
        select(Manufacturer.company_name)
        .order_by(func.lower(Manufacturer.company_name), Manufacturer.company_name)
    ).all()
    dosage_forms = session.scalars(
        select(DosageForm.name).order_by(func.lower(DosageForm.name), DosageForm.name)
    ).all()
    return {"manufacturers": list(manufacturers), "dosage_forms": list(dosage_forms)}


def database_counts(session: Session) -> dict:
    session.execute(select(1))  # fail fast when the database is unreachable
    return {
        "medicines": session.scalar(select(func.count()).select_from(Medicine)) or 0,
        "ingredients": session.scalar(select(func.count()).select_from(Ingredient)) or 0,
        "price_history": session.scalar(select(func.count()).select_from(PriceHistory)) or 0,
    }
