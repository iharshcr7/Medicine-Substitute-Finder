"""Source-to-database mapping rules for the Revooda dataset.

Only values present in the source are mapped. Nothing is inferred: fields the
source does not provide get explicit "unspecified" sentinels or schema defaults.
"""

from decimal import Decimal

SOURCE_NAME = "Revooda Indian Pharmaceutical Products"
SOURCE_TYPE = "dataset"
# The dataset ships without a canonical URL; an empty value is honest.
SOURCE_URL = ""
SOURCE_LICENSE = None
CURRENCY = "INR"

# The source has no release-type field, so no release type is claimed.
RELEASE_TYPE_UNSPECIFIED = "unspecified"
# pack_size is NOT NULL; this sentinel means "the source published no pack".
PACK_SIZE_UNSPECIFIED = "unspecified"
GENERIC_NAME_UNSPECIFIED = "unspecified"

# The source prices carry no effective date; the import date is used as a
# documented proxy and labelled through PriceHistory.effective_date_basis.
EFFECTIVE_DATE_BASIS_INGESTION = "ingestion_date"
EFFECTIVE_DATE_BASIS_SOURCE = "source"


def normalize_manufacturer_name(raw: str) -> str:
    """Collapse whitespace only; distinct company names stay distinct."""
    return " ".join(str(raw or "").split())


def dosage_form_name(raw: str) -> str:
    return " ".join(str(raw or "").split()).lower()


def pack_size_label(pack_size: str, pack_unit: str) -> str:
    label = " ".join(part for part in (
        str(pack_size or "").strip(), str(pack_unit or "").strip()
    ) if part)
    return label or PACK_SIZE_UNSPECIFIED


def generic_name(primary: str, ingredient_names: list[str]) -> str:
    """Join the distinct ingredient names, falling back to the source field."""
    unique = list(dict.fromkeys(
        name.strip() for name in ingredient_names if name and name.strip()
    ))
    joined = " + ".join(unique)
    if joined and len(joined) <= 255:
        return joined
    primary = (primary or "").strip()
    if primary and len(primary) <= 255:
        return primary
    return GENERIC_NAME_UNSPECIFIED


def price_source_id(product_id: str, price: Decimal) -> str:
    """Stable key of one source price, used to prevent duplicate price rows."""
    canonical = format(price.normalize(), "f")
    return f"revooda:{product_id}:{canonical}"
