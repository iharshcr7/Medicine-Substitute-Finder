"""Page-by-page PDF text extraction with PyMuPDF and a pdfplumber fallback.

No OCR is performed. Pages that need it are flagged (`ocr_required`) and
retained with whatever text was extracted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
import pymupdf
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.rag_document import RagDocument
from app.models.rag_document_page import RagDocumentPage

MIN_USABLE_CHARACTERS = 25
EXTRACTION_VERSION = "pymupdf-pdfplumber-1.0.0"
PAGE_COMPLETED = "completed"
PAGE_OCR_REQUIRED = "ocr_required"
PAGE_FAILED = "failed"

DOCUMENT_COMPLETED = "completed"
DOCUMENT_PARTIAL = "partial"
DOCUMENT_FAILED = "failed"


@dataclass
class ExtractedPage:
    page_number: int
    text: str = ""
    extraction_method: str | None = None
    character_count: int = 0
    word_count: int = 0
    is_scanned: bool = False
    ocr_required: bool = False
    extraction_status: str = PAGE_FAILED
    extraction_warning: str | None = None


@dataclass
class ExtractionResult:
    pages: list[ExtractedPage] = field(default_factory=list)
    page_count: int = 0
    extraction_method: str | None = None
    extraction_status: str = DOCUMENT_FAILED
    ocr_required: bool = False
    error_message: str | None = None


def validate_pdf_bytes(content: bytes) -> bool:
    """True only for readable PDFs with at least one page."""
    if not content or b"%PDF-" not in content[:1024]:
        return False
    try:
        with pymupdf.open(stream=content, filetype="pdf") as document:
            return document.page_count > 0
    except Exception:
        return False


def _page_text(page) -> str:
    return page.get_text("text") or ""


def _page_has_images(page) -> bool:
    try:
        return bool(page.get_images(full=True))
    except Exception:
        return False


def _pdfplumber_page_text(path: Path, page_number: int) -> str | None:
    """Fallback extraction for one page; None when pdfplumber cannot read it."""
    try:
        with pdfplumber.open(path) as document:
            if page_number > len(document.pages):
                return None
            return document.pages[page_number - 1].extract_text() or ""
    except Exception:
        return None


def _method_label(methods: set[str]) -> str | None:
    order = ("pymupdf", "pdfplumber")
    return "+".join(name for name in order if name in methods) or None


class PdfExtractionService:
    def __init__(self, min_usable_characters: int = MIN_USABLE_CHARACTERS):
        if min_usable_characters < 1:
            raise ValueError("min_usable_characters must be positive")
        self.min_usable_characters = min_usable_characters

    def extract(self, path: Path) -> ExtractionResult:
        """Extract every page independently. Never raises for a bad PDF."""
        try:
            document = pymupdf.open(path)
        except Exception as exc:
            return ExtractionResult(
                extraction_status=DOCUMENT_FAILED,
                error_message=f"Could not open PDF: {type(exc).__name__}",
            )

        pages: list[ExtractedPage] = []
        methods: set[str] = set()
        try:
            page_count = document.page_count
            for index in range(page_count):
                page = document.load_page(index)
                pages.append(self._extract_page(path, page, index + 1, methods))
        except Exception as exc:
            return ExtractionResult(
                pages=pages,
                page_count=len(pages),
                extraction_method=_method_label(methods),
                extraction_status=DOCUMENT_PARTIAL if pages else DOCUMENT_FAILED,
                ocr_required=any(page.ocr_required for page in pages),
                error_message=f"Extraction stopped: {type(exc).__name__}",
            )
        finally:
            document.close()

        usable = [page for page in pages if page.extraction_status == PAGE_COMPLETED]
        if not pages or not usable:
            status = DOCUMENT_FAILED
        elif len(usable) == len(pages):
            status = DOCUMENT_COMPLETED
        else:
            status = DOCUMENT_PARTIAL

        return ExtractionResult(
            pages=pages,
            page_count=len(pages),
            extraction_method=_method_label(methods),
            extraction_status=status,
            ocr_required=any(page.ocr_required for page in pages),
            error_message=(
                "No usable text could be extracted from any page"
                if status == DOCUMENT_FAILED and pages else None
            ),
        )

    def _extract_page(self, path: Path, page, page_number: int,
                      methods: set[str]) -> ExtractedPage:
        text, method, warning, has_images = "", None, None, False
        try:
            has_images = _page_has_images(page)
            text = _page_text(page)
            method = "pymupdf"
            methods.add(method)
        except Exception:
            warning = "PyMuPDF extraction failed for this page"

        if len(text.strip()) < self.min_usable_characters:
            fallback = _pdfplumber_page_text(path, page_number)
            if fallback is not None and len(fallback.strip()) > len(text.strip()):
                text = fallback
                method = "pdfplumber"
                methods.add(method)
                warning = "PyMuPDF text was insufficient; pdfplumber fallback used"
            elif warning is None:
                warning = "Low extractable text; OCR recommended"

        stripped = text.strip()
        ocr_required = len(stripped) < self.min_usable_characters
        if ocr_required and warning is None:
            warning = "No extractable text; OCR required"

        status = PAGE_OCR_REQUIRED if ocr_required else PAGE_COMPLETED
        if method is None and not stripped:
            status = PAGE_FAILED

        return ExtractedPage(
            page_number=page_number,
            text=text,
            extraction_method=method,
            character_count=len(text),
            word_count=len(text.split()),
            is_scanned=has_images and ocr_required,
            ocr_required=ocr_required,
            extraction_status=status,
            extraction_warning=warning,
        )


def persist_extraction(session: Session, document: RagDocument,
                       result: ExtractionResult) -> None:
    """Replace a document's page rows with one extraction result."""
    document.page_count = result.page_count
    document.extraction_method = result.extraction_method
    document.extraction_status = result.extraction_status
    document.ocr_required = result.ocr_required
    document.error_message = result.error_message

    session.execute(
        delete(RagDocumentPage).where(RagDocumentPage.document_id == document.id)
    )
    session.flush()
    for page in result.pages:
        session.add(RagDocumentPage(
            document_id=document.id,
            page_number=page.page_number,
            extracted_text=page.text,
            extraction_method=page.extraction_method,
            character_count=page.character_count,
            word_count=page.word_count,
            is_scanned=page.is_scanned,
            ocr_required=page.ocr_required,
            ocr_status="pending" if page.ocr_required else "not_required",
            extraction_status=page.extraction_status,
            extraction_warning=page.extraction_warning,
        ))
