"""HTTP routes for medicine catalogue search and details."""

from __future__ import annotations

import math
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.schemas.medicine_schema import (
    FiltersResponse,
    MedicineDetail,
    PriceComparisonResponse,
    SearchResponse,
    SubstituteMatchResponse,
)
from app.services import medicine_search_service as service
from app.services import price_comparison_service, substitute_matching_service

router = APIRouter(prefix="/api/v1/medicines", tags=["medicines"])

SortField = Literal["relevance", "brand_name", "price"]
SortOrder = Literal["asc", "desc"]
SubstituteSortField = Literal["brand_name", "package_price"]
PriceComparisonSortField = Literal["package_price", "brand_name"]


@router.get("/search", response_model=SearchResponse)
def search_medicines(
    q: str | None = Query(None, max_length=200,
                         description="Brand, generic or ingredient text"),
    manufacturer: str | None = Query(None, max_length=200),
    dosage_form: str | None = Query(None, max_length=100),
    ingredient: str | None = Query(None, max_length=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: SortField = Query("relevance"),
    sort_order: SortOrder = Query("desc"),
    db: Session = Depends(get_db),
) -> SearchResponse:
    items, total = service.search_medicines(
        db,
        q=q,
        manufacturer=manufacturer,
        dosage_form=dosage_form,
        ingredient=ingredient,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return SearchResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/filters", response_model=FiltersResponse)
def get_filters(db: Session = Depends(get_db)) -> FiltersResponse:
    return FiltersResponse(**service.list_filters(db))


@router.get("/{medicine_id}/substitutes", response_model=SubstituteMatchResponse)
def get_substitutes(
    medicine_id: int = Path(ge=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: SubstituteSortField = Query("brand_name"),
    sort_order: SortOrder = Query("asc"),
    db: Session = Depends(get_db),
) -> SubstituteMatchResponse:
    result = substitute_matching_service.find_substitutes(
        db, medicine_id, page=page, page_size=page_size,
        sort_by=sort_by, sort_order=sort_order,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Medicine {medicine_id} not found")
    return SubstituteMatchResponse(**result)


@router.get("/{medicine_id}/price-comparison", response_model=PriceComparisonResponse)
def get_price_comparison(
    medicine_id: int = Path(ge=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: PriceComparisonSortField = Query("package_price"),
    sort_order: SortOrder = Query("asc"),
    db: Session = Depends(get_db),
) -> PriceComparisonResponse:
    result = price_comparison_service.find_price_comparisons(
        db, medicine_id, page=page, page_size=page_size,
        sort_by=sort_by, sort_order=sort_order,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Medicine {medicine_id} not found")
    return PriceComparisonResponse(**result)


@router.get("/{medicine_id}", response_model=MedicineDetail)
def get_medicine(
    medicine_id: int = Path(ge=1),
    db: Session = Depends(get_db),
) -> MedicineDetail:
    detail = service.get_medicine_detail(db, medicine_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Medicine {medicine_id} not found")
    return MedicineDetail(**detail)
