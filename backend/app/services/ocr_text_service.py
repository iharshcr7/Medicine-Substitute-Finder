"""Effective page text and OCR usability rules, shared without import cycles.

The native extraction is always kept in `extracted_text`. OCR text and manual
corrections are separate evidence; only an approved review makes them usable.
"""

from __future__ import annotations


def _ocr_required(page) -> bool:
    return bool(getattr(page, "ocr_required", False))


def ocr_text(page) -> str | None:
    """The current OCR engine output, if any."""
    metadata = getattr(page, "ocr_metadata", None) or {}
    value = metadata.get("ocr_text")
    return value if isinstance(value, str) and value.strip() else None


def effective_page_text(page) -> str:
    """Text that downstream normalization/chunking may use for this page."""
    if _ocr_required(page):
        if getattr(page, "ocr_review_status", None) == "approved":
            corrected = getattr(page, "corrected_text", None)
            if corrected is not None:
                return corrected
            return ocr_text(page) or ""
        return getattr(page, "extracted_text", None) or ""
    return getattr(page, "extracted_text", None) or ""


def page_has_usable_text(page) -> bool:
    """True only for native text or OCR text a human has approved."""
    if _ocr_required(page):
        return (
            getattr(page, "ocr_review_status", None) == "approved"
            and bool(effective_page_text(page).strip())
        )
    return (
        getattr(page, "extraction_status", None) == "completed"
        and bool((getattr(page, "extracted_text", None) or "").strip())
    )


def latest_correction_at(page) -> str | None:
    corrections = (getattr(page, "ocr_metadata", None) or {}).get("corrections") or []
    if corrections and isinstance(corrections[-1], dict):
        return corrections[-1].get("at")
    return None
