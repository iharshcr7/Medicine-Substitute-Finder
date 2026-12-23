"""Page-level OCR processing, review and downstream invalidation.

OCR is evidence, never a replacement for the native extraction:
`rag_document_pages.extracted_text` is never modified. OCR text, corrections,
confidence and review history are stored separately, and only an explicitly
approved review makes OCR text usable by normalization/chunking.

Processing is local, CPU-only, per page, and failure-isolated: one bad page
cannot corrupt the pages that succeeded.
"""

from __future__ import annotations

import hashlib
import io
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pymupdf
from PIL import Image, ImageOps
from sqlalchemy import func, select, text as sql_text, update
from sqlalchemy.orm import Session, selectinload

from app.models.rag_document import RagDocument
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_document_page import RagDocumentPage
from app.services.auth_service import Actor
from app.services.document_storage_service import DocumentStorageService
from app.services.ocr_engine import (
    OcrEngineError,
    OcrError,
    OcrTimeoutError,
    OcrUnavailableError,
    get_ocr_engine,
)
from app.services.ocr_text_service import (
    effective_page_text,
    ocr_text,
    page_has_usable_text,
)
from app.services.ocr_validation_service import has_critical_warning, validate_ocr_text
from app.services.rag_chunk_validation_service import (
    audit_retrieval_state,
    retrieval_readiness,
)
from app.services.rag_review_service import record_audit

OCR_DPI = int(os.getenv("OCR_DPI", "300"))
OCR_PREVIEW_DPI = int(os.getenv("OCR_PREVIEW_DPI", "120"))
OCR_LANGUAGE = os.getenv("OCR_LANGUAGE", "eng")
OCR_HIGH_CONFIDENCE = float(os.getenv("OCR_HIGH_CONFIDENCE", "85"))
OCR_MEDIUM_CONFIDENCE = float(os.getenv("OCR_MEDIUM_CONFIDENCE", "65"))
OCR_MAX_PAGES_PER_REQUEST = int(os.getenv("OCR_MAX_PAGES_PER_REQUEST", "20"))
OCR_TIMEOUT_SECONDS = int(os.getenv("OCR_TIMEOUT_SECONDS", "120"))
OCR_MAX_IMAGE_PIXELS = int(os.getenv("OCR_MAX_IMAGE_PIXELS", "40000000"))
OCR_MAX_PDF_BYTES = int(os.getenv("OCR_MAX_PDF_BYTES", str(25 * 1024 * 1024)))
OCR_PREPROCESSING = os.getenv("OCR_PREPROCESSING", "grayscale,autocontrast")
OCR_SCALE_FACTOR = float(os.getenv("OCR_SCALE_FACTOR", "1.0"))
OCR_THRESHOLD = int(os.getenv("OCR_THRESHOLD", "128"))

OCR_DECISIONS = ("approve", "reject", "correct")


class OcrProcessingError(ValueError):
    """Invalid OCR request or unusable page."""


class OcrReviewError(ValueError):
    """Invalid OCR review transition."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_text(value, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise OcrProcessingError(f"{field} is required")
    return text


def confidence_tier(confidence: float | None) -> str:
    if confidence is None:
        return "unknown"
    if confidence >= OCR_HIGH_CONFIDENCE:
        return "high"
    if confidence >= OCR_MEDIUM_CONFIDENCE:
        return "medium"
    return "low"


def stored_pdf_path(document: RagDocument) -> Path | None:
    if not document.document_hash or len(document.document_hash) != 64:
        return None
    root = DocumentStorageService().root
    return root / document.document_hash[:2] / f"{document.document_hash}.pdf"


def _open_pdf(document: RagDocument):
    if document.file_size_bytes and document.file_size_bytes > OCR_MAX_PDF_BYTES:
        raise OcrProcessingError(
            f"PDF exceeds the OCR size limit of {OCR_MAX_PDF_BYTES} bytes"
        )
    path = stored_pdf_path(document)
    if path is None or not path.is_file():
        raise OcrProcessingError("Stored source PDF is missing")
    try:
        return pymupdf.open(path)
    except Exception as exc:
        raise OcrProcessingError("Stored source PDF cannot be opened") from exc


def render_page_image(document: RagDocument, page_number: int,
                      *, dpi: int | None = None) -> Image.Image:
    """Render one page in memory. The stored PDF is opened read-only."""
    pdf = _open_pdf(document)
    try:
        if page_number < 1 or page_number > pdf.page_count:
            raise OcrProcessingError(f"Page {page_number} does not exist")
        page = pdf.load_page(page_number - 1)
        pixmap = page.get_pixmap(
            dpi=dpi or OCR_DPI, colorspace=pymupdf.csRGB, alpha=False
        )
        if pixmap.width * pixmap.height > OCR_MAX_IMAGE_PIXELS:
            raise OcrProcessingError(
                "Rendered page exceeds the OCR image pixel limit"
            )
        payload = pixmap.tobytes("png")
    finally:
        pdf.close()
    with Image.open(io.BytesIO(payload)) as image:
        return image.convert("RGB")


def page_preview_png(document: RagDocument, page_number: int) -> bytes:
    image = render_page_image(document, page_number, dpi=OCR_PREVIEW_DPI)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def page_preview(session: Session, document_id: UUID, page_id: UUID) -> bytes:
    document = _document(session, document_id)
    page = _page(session, document, page_id)
    return page_preview_png(document, page.page_number)


def configured_preprocessing() -> list[str]:
    return [
        operation.strip().lower()
        for operation in os.getenv("OCR_PREPROCESSING", OCR_PREPROCESSING).split(",")
        if operation.strip()
    ]


def preprocess_image(image: Image.Image,
                     operations: list[str] | None = None) -> tuple[Image.Image, list[str]]:
    """Conservative, configurable, non-destructive preprocessing."""
    operations = configured_preprocessing() if operations is None else operations
    applied: list[str] = []
    for operation in operations:
        if operation == "grayscale":
            if image.mode != "L":
                image = image.convert("L")
                applied.append(operation)
        elif operation == "autocontrast":
            image = ImageOps.autocontrast(image)
            applied.append(operation)
        elif operation == "scale":
            factor = float(os.getenv("OCR_SCALE_FACTOR", OCR_SCALE_FACTOR))
            if factor > 0 and factor != 1:
                image = image.resize(
                    (max(1, int(image.width * factor)),
                     max(1, int(image.height * factor))),
                    Image.LANCZOS,
                )
                applied.append(f"scale:{factor}")
        elif operation == "threshold":
            threshold = int(os.getenv("OCR_THRESHOLD", OCR_THRESHOLD))
            image = image.point(lambda pixel: 255 if pixel > threshold else 0)
            applied.append(f"threshold:{threshold}")
        else:
            raise OcrProcessingError(f"Unknown preprocessing operation {operation!r}")
    return image, applied


def _lock_key(document_id: UUID) -> int:
    digest = hashlib.sha256(document_id.bytes).digest()
    value = int.from_bytes(digest[:8], "big", signed=False)
    return value - 2**64 if value >= 2**63 else value


def _document(session: Session, document_id: UUID) -> RagDocument:
    document = session.scalar(
        select(RagDocument)
        .options(selectinload(RagDocument.pages))
        .where(RagDocument.id == document_id)
    )
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    return document


def _page(session: Session, document: RagDocument, page_id: UUID) -> RagDocumentPage:
    page = session.scalar(
        select(RagDocumentPage).where(
            RagDocumentPage.id == page_id,
            RagDocumentPage.document_id == document.id,
        )
    )
    if page is None:
        raise LookupError(f"Page {page_id} not found for this document")
    return page


def _clear_normalization(page: RagDocumentPage) -> bool:
    if page.normalized_text is None and page.normalization_version is None:
        return False
    page.normalized_text = None
    page.normalization_version = None
    page.normalized_at = None
    page.normalization_metadata = None
    return True


def _invalidate_derived_content(
    session: Session, document: RagDocument, pages: list[RagDocumentPage], *,
    actor: Actor, reason: str, cause: str,
) -> int:
    """Clear normalization and deactivate chunks; history is preserved."""
    cleared = [page for page in pages if _clear_normalization(page)]
    if cleared:
        record_audit(
            session, document,
            actor=actor, review_action="normalization_invalidated",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={
                "page_ids": [str(page.id) for page in cleared],
                "pages": len(cleared),
                "cause": cause,
            },
        )
    deactivated = session.execute(
        update(RagDocumentChunk)
        .where(RagDocumentChunk.document_id == document.id,
               RagDocumentChunk.is_active.is_(True))
        .values(is_active=False, superseded_at=_now())
    ).rowcount
    if deactivated:
        record_audit(
            session, document,
            actor=actor, review_action="chunk_version_invalidated",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={"chunks_deactivated": deactivated, "cause": cause},
        )
    return deactivated


def _process_page(
    document: RagDocument, page: RagDocumentPage, engine,
) -> dict:
    """Run OCR for one page and store the evidence. Raises on failure."""
    metadata = dict(page.ocr_metadata or {})
    previous_runs = list(metadata.get("previous_runs") or [])
    previous_text = metadata.get("ocr_text")
    if previous_text:
        previous_runs.append({
            "ocr_version": int(page.ocr_version or 0),
            "text": previous_text,
            "engine": page.ocr_engine,
            "engine_version": page.ocr_engine_version,
            "confidence": page.ocr_confidence,
            "processed_at": (
                page.ocr_processed_at.isoformat() if page.ocr_processed_at else None
            ),
        })
    corrections = list(metadata.get("corrections") or [])

    image = render_page_image(document, page.page_number)
    processed, applied = preprocess_image(image)
    previous_status = page.ocr_status
    page.ocr_status = "processing"
    try:
        result = engine.extract(
            processed, language=OCR_LANGUAGE, timeout=OCR_TIMEOUT_SECONDS,
        )
    except Exception:
        # A failed reprocess must not leave a previously good page "processing".
        page.ocr_status = previous_status
        raise
    text = (result.text or "").strip()
    if not text:
        raise OcrEngineError("OCR produced no text for this page")

    warnings = validate_ocr_text(text, document=document)
    tier = confidence_tier(result.confidence)
    critical = has_critical_warning(warnings)
    now = _now()

    page.ocr_metadata = {
        "ocr_text": text,
        "preprocessing": applied,
        "confidence_tier": tier,
        "validation_warnings": warnings,
        "word_count": result.word_count,
        "previous_runs": previous_runs,
        "corrections": corrections,
    }
    page.ocr_engine = result.engine
    page.ocr_engine_version = result.engine_version
    page.ocr_confidence = result.confidence
    page.ocr_language = result.language
    page.ocr_processed_at = now
    page.ocr_version = int(page.ocr_version or 0) + 1
    page.corrected_text = None
    if tier == "high" and not critical:
        page.ocr_status = "completed"
        page.ocr_review_status = "pending_review"
    else:
        page.ocr_status = "low_confidence"
        page.ocr_review_status = "review_required"

    return {
        "page_id": str(page.id),
        "page_number": page.page_number,
        "ocr_status": page.ocr_status,
        "ocr_review_status": page.ocr_review_status,
        "confidence": page.ocr_confidence,
        "confidence_tier": tier,
        "engine": page.ocr_engine,
        "engine_version": page.ocr_engine_version,
        "warnings": warnings,
        "reprocessed": bool(previous_text),
        "ocr_version": page.ocr_version,
    }


def _record_page_failure(page: RagDocumentPage, error: Exception) -> dict:
    metadata = dict(page.ocr_metadata or {})
    failure = {
        "error": str(error)[:500],
        "error_type": type(error).__name__,
        "failed_at": _now().isoformat(),
        "ocr_version": int(page.ocr_version or 0),
    }
    metadata["last_failure"] = failure
    page.ocr_metadata = metadata
    # A failed reprocess must not destroy a previous, reviewed OCR result.
    if not metadata.get("ocr_text"):
        page.ocr_status = "failed"
        page.ocr_review_status = "review_required"
    return failure


def _record_processing_failure(session: Session, document_id: UUID, *,
                               actor: Actor, reason: str, error: str) -> None:
    document = session.get(RagDocument, document_id)
    if document is None:
        return
    try:
        record_audit(
            session, document,
            actor=actor, review_action="ocr_processing_failed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={"error": error[:300]},
        )
        session.commit()
    except Exception:  # audit must not mask the original failure
        session.rollback()


def process_document_ocr(
    session: Session,
    document_id: UUID,
    *,
    actor: Actor,
    reason: str,
    engine=None,
    page_ids: list[UUID] | None = None,
    force: bool = False,
) -> dict:
    """OCR the selected pages in one serialized transaction."""
    _require_text(actor.identifier, "reviewer_identifier")
    reason_text = _require_text(reason, "reason")
    document = _document(session, document_id)
    pages = sorted(document.pages, key=lambda page: page.page_number)
    ocr_pages = [page for page in pages if page.ocr_required]
    if not ocr_pages:
        raise OcrProcessingError("This document has no pages that require OCR")

    if page_ids is not None:
        by_id = {page.id: page for page in ocr_pages}
        selected = []
        for page_id in page_ids:
            page = by_id.get(UUID(str(page_id)))
            if page is None:
                raise LookupError(f"Page {page_id} not found or does not require OCR")
            selected.append(page)
        targets = selected
    else:
        targets = ocr_pages
    # Preserve order while removing duplicate page ids.
    targets = list({page.id: page for page in targets}.values())

    if not force:
        targets = [
            page for page in targets
            if page.ocr_review_status != "approved"
            and (
                page.ocr_status in (None, "not_required", "pending", "failed")
                or page.ocr_review_status == "rejected"
            )
        ]
    batch = targets[:max(1, OCR_MAX_PAGES_PER_REQUEST)]
    remaining = max(len(targets) - len(batch), 0)

    processed: list[dict] = []
    failed: list[dict] = []
    low_confidence: list[dict] = []
    invalidated_chunks = 0
    engine_name = engine_version = None
    try:
        session.execute(
            sql_text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _lock_key(document.id)},
        )
        engine = engine or get_ocr_engine()
        engine_name = getattr(engine, "name", None)
        engine_version = getattr(engine, "version", None)
        if not getattr(engine, "available", False):
            raise OcrUnavailableError(
                "OCR engine is not available; install Tesseract and pytesseract"
            )

        record_audit(
            session, document,
            actor=actor, review_action="ocr_processing_started",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={
                "engine": engine_name,
                "engine_version": engine_version,
                "pages_targeted": len(batch),
                "pages_remaining": remaining,
                "force": force,
            },
        )

        for page in batch:
            try:
                info = _process_page(document, page, engine)
            except (OcrError, OcrProcessingError) as exc:
                failure = _record_page_failure(page, exc)
                failed.append({
                    "page_id": str(page.id),
                    "page_number": page.page_number,
                    "error": failure["error"],
                    "error_type": failure["error_type"],
                })
                record_audit(
                    session, document,
                    actor=actor, review_action="ocr_processing_failed",
                    previous_status=document.verification_status,
                    new_status=document.verification_status,
                    review_reason=reason_text,
                    metadata={
                        "page_id": str(page.id),
                        "page_number": page.page_number,
                        "error_type": failure["error_type"],
                        "timeout": isinstance(exc, OcrTimeoutError),
                    },
                )
                continue

            processed.append(info)
            if info["reprocessed"]:
                record_audit(
                    session, document,
                    actor=actor, review_action="page_ocr_reprocessed",
                    previous_status=document.verification_status,
                    new_status=document.verification_status,
                    review_reason=reason_text,
                    metadata={
                        "page_id": info["page_id"],
                        "ocr_version": info["ocr_version"],
                        "engine": info["engine"],
                        "engine_version": info["engine_version"],
                        "confidence": info["confidence"],
                    },
                )
            if info["ocr_status"] == "low_confidence":
                low_confidence.append(info)
                record_audit(
                    session, document,
                    actor=actor, review_action="ocr_low_confidence_detected",
                    previous_status=document.verification_status,
                    new_status=document.verification_status,
                    review_reason=reason_text,
                    metadata={
                        "page_id": info["page_id"],
                        "confidence": info["confidence"],
                        "confidence_tier": info["confidence_tier"],
                        "warnings": len(info["warnings"]),
                        "critical_warnings": sum(
                            1 for warning in info["warnings"]
                            if warning.get("severity") == "critical"
                        ),
                    },
                )

        if processed:
            invalidated_chunks = _invalidate_derived_content(
                session, document,
                [page for page in batch
                 if str(page.id) in {item["page_id"] for item in processed}],
                actor=actor, reason=reason_text, cause="ocr_result_changed",
            )

        record_audit(
            session, document,
            actor=actor, review_action="ocr_processing_completed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={
                "engine": engine_name,
                "engine_version": engine_version,
                "pages_processed": len(processed),
                "pages_failed": len(failed),
                "pages_low_confidence": len(low_confidence),
                "pages_remaining": remaining,
                "chunks_invalidated": invalidated_chunks,
            },
        )
        audit_retrieval_state(
            session, document, actor=actor, reason=reason_text,
            cause="ocr_processing",
        )
        session.commit()
    except Exception as exc:
        session.rollback()
        _record_processing_failure(
            session, document_id, actor=actor, reason=reason_text,
            error=f"{type(exc).__name__}: {exc}",
        )
        raise

    return {
        "document_id": str(document.id),
        "engine": engine_name,
        "engine_version": engine_version,
        "pages_targeted": len(batch),
        "pages_processed": len(processed),
        "pages_failed": len(failed),
        "pages_low_confidence": len(low_confidence),
        "pages_remaining": remaining,
        "chunks_invalidated": invalidated_chunks,
        "pages": processed,
        "failures": failed,
    }


def review_ocr_page(
    session: Session,
    document_id: UUID,
    page_id: UUID,
    *,
    decision: str,
    actor: Actor,
    reason: str,
    corrected_text: str | None = None,
    notes: str | None = None,
) -> dict:
    """Approve, reject or correct OCR text. Original OCR is never overwritten."""
    if decision not in OCR_DECISIONS:
        raise OcrReviewError(
            f"decision must be one of {', '.join(OCR_DECISIONS)}"
        )
    _require_text(actor.identifier, "reviewer_identifier")
    reason_text = _require_text(reason, "reason")
    document = _document(session, document_id)
    page = _page(session, document, page_id)
    if not page.ocr_required:
        raise OcrReviewError("This page does not require OCR")
    if not ocr_text(page) and page.corrected_text is None:
        raise OcrReviewError("There is no OCR text to review for this page")

    now = _now()
    metadata = dict(page.ocr_metadata or {})
    if decision == "approve":
        if page.ocr_status not in ("completed", "low_confidence"):
            raise OcrReviewError(
                f"Cannot approve OCR in status {page.ocr_status!r}"
            )
        candidate = (
            page.corrected_text if page.corrected_text is not None
            else (ocr_text(page) or "")
        )
        if not candidate.strip():
            raise OcrReviewError("There is no OCR text to approve")
        page.ocr_review_status = "approved"
        action = "ocr_review_completed"
        audit_metadata = {"page_id": str(page.id), "decision": "approved"}
    elif decision == "reject":
        page.ocr_review_status = "rejected"
        action = "ocr_text_rejected"
        audit_metadata = {"page_id": str(page.id), "decision": "rejected"}
    else:
        corrected = str(corrected_text or "").strip()
        if not corrected:
            raise OcrReviewError("corrected_text is required for a correction")
        current = (
            page.corrected_text if page.corrected_text is not None
            else (ocr_text(page) or "")
        )
        if corrected == current:
            raise OcrReviewError("Corrected text does not differ from current text")
        corrections = list(metadata.get("corrections") or [])
        corrections.append({
            "previous_text": current,
            "corrected_text": corrected,
            "reviewer": actor.identifier,
            "reason": reason_text,
            "at": now.isoformat(),
        })
        metadata["corrections"] = corrections
        page.ocr_metadata = metadata
        page.corrected_text = corrected
        page.ocr_review_status = "review_required"
        action = "ocr_text_corrected"
        audit_metadata = {
            "page_id": str(page.id),
            "decision": "corrected",
            "previous_hash": hashlib.sha256(current.encode("utf-8")).hexdigest(),
            "corrected_hash": hashlib.sha256(corrected.encode("utf-8")).hexdigest(),
            "previous_characters": len(current),
            "corrected_characters": len(corrected),
        }

    page.ocr_reviewed_by = actor.identifier
    page.ocr_reviewed_at = now
    if notes is not None:
        page.ocr_review_notes = str(notes)[:2000]

    if decision in ("approve", "reject", "correct"):
        _invalidate_derived_content(
            session, document, [page], actor=actor, reason=reason_text,
            cause="ocr_review_" + decision,
        )

    record_audit(
        session, document,
        actor=actor, review_action=action,
        previous_status=document.verification_status,
        new_status=document.verification_status,
        review_reason=reason_text,
        metadata=audit_metadata,
    )
    audit_retrieval_state(
        session, document, actor=actor, reason=reason_text, cause="ocr_review",
    )
    session.commit()
    return page_ocr_detail(session, document_id, page_id)


def ocr_status(
    session: Session, document_id: UUID, *, page: int = 1, page_size: int = 50,
) -> dict:
    document = _document(session, document_id)
    conditions = RagDocumentPage.document_id == document.id, \
        RagDocumentPage.ocr_required.is_(True)
    total = session.scalar(
        select(func.count()).select_from(RagDocumentPage).where(*conditions)
    ) or 0
    rows = list(session.scalars(
        select(RagDocumentPage)
        .where(*conditions)
        .order_by(RagDocumentPage.page_number)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ))
    status_counts = dict(session.execute(
        select(RagDocumentPage.ocr_status, func.count())
        .where(*conditions).group_by(RagDocumentPage.ocr_status)
    ).all())
    review_counts = dict(session.execute(
        select(RagDocumentPage.ocr_review_status, func.count())
        .where(*conditions).group_by(RagDocumentPage.ocr_review_status)
    ).all())

    try:
        engine = get_ocr_engine()
        engine_info = {
            "name": engine.name,
            "version": engine.version,
            "available": engine.available,
        }
    except OcrUnavailableError as exc:
        engine_info = {"name": os.getenv("OCR_ENGINE", "tesseract"),
                       "version": None, "available": False,
                       "error": str(exc)}

    return {
        "document_id": str(document.id),
        "ocr_required_pages": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
        "engine": engine_info,
        "thresholds": {
            "high_confidence": OCR_HIGH_CONFIDENCE,
            "medium_confidence": OCR_MEDIUM_CONFIDENCE,
        },
        "status_counts": status_counts,
        "review_counts": review_counts,
        "pages": [{
            "page_id": str(item.id),
            "page_number": item.page_number,
            "ocr_status": item.ocr_status,
            "ocr_review_status": item.ocr_review_status,
            "confidence": item.ocr_confidence,
            "confidence_tier": (item.ocr_metadata or {}).get("confidence_tier"),
            "engine": item.ocr_engine,
            "engine_version": item.ocr_engine_version,
            "language": item.ocr_language,
            "processed_at": (
                item.ocr_processed_at.isoformat() if item.ocr_processed_at else None
            ),
            "ocr_version": item.ocr_version,
            "warnings": len((item.ocr_metadata or {}).get("validation_warnings") or []),
            "critical_warnings": sum(
                1 for warning in
                (item.ocr_metadata or {}).get("validation_warnings") or []
                if warning.get("severity") == "critical"
            ),
            "usable": page_has_usable_text(item),
        } for item in rows],
    }


def page_ocr_detail(
    session: Session, document_id: UUID, page_id: UUID,
) -> dict:
    document = _document(session, document_id)
    page = _page(session, document, page_id)
    metadata = page.ocr_metadata or {}
    previous_runs = metadata.get("previous_runs") or []
    corrections = metadata.get("corrections") or []
    return {
        "document_id": str(document.id),
        "page_id": str(page.id),
        "page_number": page.page_number,
        "ocr_required": page.ocr_required,
        "native_extraction_status": page.extraction_status,
        "native_extraction_method": page.extraction_method,
        "native_extracted_text": page.extracted_text,
        "ocr_status": page.ocr_status,
        "ocr_review_status": page.ocr_review_status,
        "ocr_engine": page.ocr_engine,
        "ocr_engine_version": page.ocr_engine_version,
        "ocr_confidence": page.ocr_confidence,
        "ocr_language": page.ocr_language,
        "ocr_processed_at": (
            page.ocr_processed_at.isoformat() if page.ocr_processed_at else None
        ),
        "ocr_version": page.ocr_version,
        "ocr_text": ocr_text(page),
        "corrected_text": page.corrected_text,
        "effective_text": effective_page_text(page),
        "usable": page_has_usable_text(page),
        "preprocessing": metadata.get("preprocessing") or [],
        "validation_warnings": metadata.get("validation_warnings") or [],
        "last_failure": metadata.get("last_failure"),
        "review": {
            "reviewed_by": page.ocr_reviewed_by,
            "reviewed_at": (
                page.ocr_reviewed_at.isoformat() if page.ocr_reviewed_at else None
            ),
            "notes": page.ocr_review_notes,
        },
        "previous_runs": [{
            "ocr_version": run.get("ocr_version"),
            "engine": run.get("engine"),
            "engine_version": run.get("engine_version"),
            "confidence": run.get("confidence"),
            "processed_at": run.get("processed_at"),
            "text_hash": hashlib.sha256(
                str(run.get("text") or "").encode("utf-8")
            ).hexdigest(),
        } for run in previous_runs if isinstance(run, dict)],
        "corrections": [{
            "reviewer": item.get("reviewer"),
            "reason": item.get("reason"),
            "at": item.get("at"),
            "previous_hash": hashlib.sha256(
                str(item.get("previous_text") or "").encode("utf-8")
            ).hexdigest(),
            "corrected_hash": hashlib.sha256(
                str(item.get("corrected_text") or "").encode("utf-8")
            ).hexdigest(),
        } for item in corrections if isinstance(item, dict)],
        "normalization": {
            "version": page.normalization_version,
            "normalized_at": (
                page.normalized_at.isoformat() if page.normalized_at else None
            ),
        },
    }
