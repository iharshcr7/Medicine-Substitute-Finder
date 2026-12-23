from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class IngredientOut(BaseModel):
    name: str
    strength_value: Decimal
    strength_unit: str
    denominator_value: Decimal | None = None
    denominator_unit: str | None = None


class MedicineSummary(BaseModel):
    id: int
    brand_name: str
    generic_name: str
    manufacturer: str
    dosage_form: str
    release_type: str
    pack_size: str


class PriceFields(BaseModel):
    latest_package_price: Decimal | None = None
    currency: str | None = None


class MedicineSearchItem(MedicineSummary, PriceFields):
    search_match_type: str | None = None
    relevance_score: float | None = None


class SearchResponse(BaseModel):
    items: list[MedicineSearchItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class MedicineDetail(MedicineSummary, PriceFields):
    source_product_id: str | None = None
    is_active: bool
    prescription_required: bool
    ingredients: list[IngredientOut] = Field(default_factory=list)
    price_effective_date: date | None = None
    price_effective_date_basis: str | None = None
    price_per_unit: Decimal | None = None


class FiltersResponse(BaseModel):
    manufacturers: list[str]
    dosage_forms: list[str]


class HealthCounts(BaseModel):
    medicines: int = 0
    ingredients: int = 0
    price_history: int = 0


class HealthResponse(BaseModel):
    status: str
    database: str
    counts: HealthCounts


class CompositionEntryOut(BaseModel):
    name: str
    strength_value: Decimal | None = None
    strength_unit: str
    denominator_value: Decimal | None = None
    denominator_unit: str | None = None


class IngredientComparisonOut(BaseModel):
    name: str
    reference_entries: list[CompositionEntryOut]
    candidate_entries: list[CompositionEntryOut]
    match: bool


class ReferenceMedicineOut(BaseModel):
    id: int
    source_product_id: str | None = None
    brand_name: str
    generic_name: str
    manufacturer: str
    dosage_form: str
    release_type: str
    pack_size: str
    is_active: bool
    ingredients: list[CompositionEntryOut]


class SubstituteCandidateOut(BaseModel):
    id: int
    source_product_id: str | None = None
    brand_name: str
    generic_name: str
    manufacturer: str
    dosage_form: str
    release_type: str
    pack_size: str
    package_mrp: Decimal | None = None
    currency: str | None = None
    price_effective_date: date | None = None
    price_effective_date_basis: str | None = None
    composition: list[IngredientComparisonOut]
    composition_match: bool
    dosage_form_match: bool
    release_type_match: bool


class MatchingMethodologyOut(BaseModel):
    version: str
    ingredient_normalization: str
    strength_comparison: str
    concentration_comparison: str
    percentage_strength: str
    dosage_form_comparison: str
    release_type_comparison: str
    candidate_eligibility: str
    fuzzy_matching_used: bool


class SubstituteMatchResponse(BaseModel):
    reference_medicine: ReferenceMedicineOut
    candidates: list[SubstituteCandidateOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    matching_available: bool
    release_type_verified: bool
    excluded_candidates: dict[str, int]
    methodology: MatchingMethodologyOut
    limitations: list[str]
    warning: str
    message: str | None = None


class PriceComparisonItemOut(BaseModel):
    id: int
    source_product_id: str | None = None
    brand_name: str
    generic_name: str
    manufacturer: str
    dosage_form: str
    release_type: str
    pack_size: str
    package_mrp: Decimal | None = None
    currency: str | None = None
    price_effective_date: date | None = None
    price_effective_date_basis: str | None = None
    price_per_unit: Decimal | None = None
    price_availability_status: str
    release_type_verified: bool
    comparison_classification: str
    composition: list[IngredientComparisonOut]


class PriceComparisonResponse(BaseModel):
    reference_medicine: ReferenceMedicineOut
    candidates: list[PriceComparisonItemOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    matching_available: bool
    release_type_verified: bool
    excluded_candidates: dict[str, int]
    limitations: list[str]
    warning: str
    message: str | None = None
