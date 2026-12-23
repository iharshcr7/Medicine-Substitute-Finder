"""Central retrieval-eligibility rules for RAG documents and chunks.

No retrieval endpoint is exposed; this service only decides. Document approval
and medicine-link approval are separate decisions: one approved product link
does not make the whole document product-specific.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.models.rag_document import RagDocument
from app.models.rag_document import REQUIRED_PERMISSION_SCOPES
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_document_medicine_link import RagDocumentMedicineLink
from app.models.rag_document_page import RagDocumentPage
from app.services.document_storage_service import DocumentStorageService
from app.services.ocr_text_service import (
    latest_correction_at,
    page_has_usable_text,
)
from app.utils.file_hash import sha256_file
from app.utils.text_hash import chunk_content_hash
from app.utils.validation import is_http_url


def document_eligibility(document: RagDocument, links: list) -> dict:
    reasons: list[str] = []
    if document.verification_status in ("rejected", "revoked"):
        reasons.append("document_rejected_or_revoked")
    elif document.verification_status != "approved":
        reasons.append("document_not_approved")
    if document.licence_status == "revoked":
        reasons.append("licence_revoked")
    elif document.licence_status == "expired":
        reasons.append("licence_expired")
    elif document.licence_status != "approved":
        reasons.append("licence_not_approved")
    elif document.licence_expires_at and document.licence_expires_at < date.today():
        reasons.append("licence_expired")
    else:
        evidence = document.licence_evidence or {}
        scopes = evidence.get("permission_scopes")
        if not scopes or all(value is None for value in scopes.values()):
            reasons.append("licence_permission_not_assessed")
        else:
            for scope in REQUIRED_PERMISSION_SCOPES:
                if scopes.get(scope) is not True:
                    reasons.append(f"licence_{scope}_not_permitted")
        evidence_jurisdiction = str(evidence.get("jurisdiction") or "").lower()
        document_jurisdiction = str(document.jurisdiction or "").lower()
        if evidence_jurisdiction and document_jurisdiction and not (
            evidence_jurisdiction in document_jurisdiction
            or document_jurisdiction in evidence_jurisdiction
        ):
            reasons.append("licence_jurisdiction_mismatch")
    if document.source_verification_status != "verified":
        reasons.append("source_not_verified")
    if not document.country or not document.jurisdiction:
        reasons.append("jurisdiction_not_verified")
    if not document.source_url:
        reasons.append("missing_source_url")
    elif not is_http_url(document.source_url):
        reasons.append("invalid_source_url")
    if document.extraction_status not in ("completed", "partial"):
        ocr_usable = any(
            page_has_usable_text(page) for page in (document.pages or [])
        )
        if not ocr_usable:
            reasons.append("extraction_not_usable")

    approved_link_types = sorted({
        link.link_type for link in links if link.link_status == "approved"
    })
    scopes: list[str] = []
    if "product_level" in approved_link_types:
        scopes.append("product_specific")
    if "composition_group" in approved_link_types:
        scopes.append("composition_group")
    if "ingredient_level" in approved_link_types:
        scopes.append("ingredient_level")
    if not approved_link_types:
        scopes.append("general")

    return {
        "eligible": not reasons,
        "reasons": reasons,
        "evidence_scopes": scopes,
        "approved_link_types": approved_link_types,
    }


def chunk_eligibility(chunk: RagDocumentChunk, document_evaluation: dict,
                      page: RagDocumentPage | None) -> dict:
    reasons: list[str] = []
    if not document_evaluation["eligible"]:
        reasons.append("document_ineligible")
    if not chunk.is_active:
        reasons.append("chunk_inactive")
    if page is None:
        reasons.append("missing_page")
    else:
        if page.id != chunk.page_id:
            reasons.append("page_id_mismatch")
        if page.document_id != chunk.document_id:
            reasons.append("page_document_mismatch")
        if page.page_number != chunk.page_number:
            reasons.append("page_number_mismatch")
        if not page_has_usable_text(page):
            reasons.append("page_not_usable")
    if not chunk.content_hash or len(chunk.content_hash) != 64:
        reasons.append("invalid_content_hash")
    elif chunk.content_hash != chunk_content_hash(chunk.chunk_text):
        reasons.append("content_hash_mismatch")
    if chunk.token_count is None or chunk.token_count < 1:
        reasons.append("missing_token_count")
    if chunk.section_type is None:
        reasons.append("missing_section_type")
    return {"eligible": not reasons, "reasons": reasons}


def document_stats(session: Session) -> dict:
    """Registry-wide counts for the admin dashboard (no N+1 requests)."""
    def count(*conditions) -> int:
        return session.scalar(
            select(func.count()).select_from(RagDocument).where(*conditions)
        ) or 0

    eligible_conditions = (
        RagDocument.verification_status == "approved",
        RagDocument.licence_status == "approved",
        RagDocument.source_verification_status == "verified",
        RagDocument.country.is_not(None), RagDocument.country != "",
        RagDocument.jurisdiction.is_not(None), RagDocument.jurisdiction != "",
        RagDocument.source_url.is_not(None), RagDocument.source_url != "",
        RagDocument.extraction_status.in_(("completed", "partial")),
    )
    today = date.today()
    licence_approved = RagDocument.licence_status == "approved"
    expiry = RagDocument.licence_expires_at
    eligible = count(*eligible_conditions)
    return {
        "documents": count(),
        "pending_review": count(RagDocument.verification_status == "pending_review"),
        "approved": count(RagDocument.verification_status == "approved"),
        "rejected": count(RagDocument.verification_status == "rejected"),
        "permission_required": count(RagDocument.licence_status == "permission_required"),
        "ocr_required": count(RagDocument.ocr_required.is_(True)),
        "eligible": eligible,
        "ineligible": count() - eligible,
        "with_chunks_generated": session.scalar(
            select(func.count(func.distinct(RagDocumentChunk.document_id)))
        ) or 0,
        "extracted": count(RagDocument.extraction_status.in_(("completed", "partial"))),
        "awaiting_source_verification":
            count(RagDocument.source_verification_status != "verified"),
        "awaiting_licence_approval": count(RagDocument.licence_status != "approved"),
        "awaiting_chunk_generation": count(
            RagDocument.verification_status == "approved",
            ~exists(select(RagDocumentChunk.id).where(
                RagDocumentChunk.document_id == RagDocument.id
            )),
        ),
        "licence_approved": count(licence_approved),
        "licence_expiring_30": count(
            licence_approved, expiry.is_not(None), expiry >= today,
            expiry <= today + timedelta(days=30),
        ),
        "licence_expiring_7": count(
            licence_approved, expiry.is_not(None), expiry >= today,
            expiry <= today + timedelta(days=7),
        ),
        "licence_expired": count(or_(
            RagDocument.licence_status == "expired",
            and_(licence_approved, expiry.is_not(None), expiry < today),
        )),
        "blocked_due_to_licensing": count(RagDocument.licence_status != "approved"),
    }


def evaluate_document(session: Session, document_id: UUID) -> dict | None:
    document = session.get(RagDocument, document_id)
    if document is None:
        return None

    links = list(session.scalars(
        select(RagDocumentMedicineLink).where(
            RagDocumentMedicineLink.document_id == document.id
        )
    ))
    evaluation = document_eligibility(document, links)

    pages = {
        page.id: page for page in session.scalars(
            select(RagDocumentPage).where(RagDocumentPage.document_id == document.id)
        )
    }
    chunks = list(session.scalars(
        select(RagDocumentChunk).where(RagDocumentChunk.document_id == document.id)
    ))
    results = [
        chunk_eligibility(chunk, evaluation, pages.get(chunk.page_id))
        for chunk in chunks
    ]
    reasons = Counter(
        reason for result in results for reason in result["reasons"]
    )

    return {
        "document_id": str(document.id),
        **evaluation,
        "chunks": {
            "total": len(chunks),
            "active": sum(1 for chunk in chunks if chunk.is_active),
            "eligible": sum(1 for result in results if result["eligible"]),
            "ineligible": sum(1 for result in results if not result["eligible"]),
            "ineligibility_reasons": dict(sorted(reasons.items())),
        },
    }


def _stored_document_path(document: RagDocument):
    if not document.document_hash or len(document.document_hash) != 64:
        return None
    root = DocumentStorageService().root
    return root / document.document_hash[:2] / f"{document.document_hash}.pdf"


def document_readiness(session: Session, document_id: UUID) -> dict | None:
    """Comprehensive readiness validation, reusing the eligibility rules.

    Returns structured per-area results with blocking reasons and warnings.
    A document is only ready when every area passes.
    """
    document = session.get(RagDocument, document_id)
    if document is None:
        return None

    pages = list(session.scalars(
        select(RagDocumentPage)
        .where(RagDocumentPage.document_id == document.id)
        .order_by(RagDocumentPage.page_number)
    ))
    chunks = list(session.scalars(
        select(RagDocumentChunk).where(RagDocumentChunk.document_id == document.id)
    ))
    links = list(session.scalars(
        select(RagDocumentMedicineLink).where(
            RagDocumentMedicineLink.document_id == document.id
        )
    ))
    document_evaluation = document_eligibility(document, links)

    sections: dict[str, dict] = {}

    def add_section(name: str, blocking: list[str], warnings: list[str]) -> None:
        sections[name] = {
            "passed": not blocking,
            "blocking_reasons": list(dict.fromkeys(blocking)),
            "warnings": list(dict.fromkeys(warnings)),
        }

    # ------------------------------------------------------------- integrity
    blocking: list[str] = []
    warnings: list[str] = []
    stored = _stored_document_path(document)
    if stored is None:
        blocking.append("invalid_document_hash")
    elif not stored.is_file():
        blocking.append("stored_pdf_missing")
    elif sha256_file(stored) != document.document_hash:
        blocking.append("stored_pdf_hash_mismatch")
    if document.extraction_status == "failed":
        if not pages or not all(page_has_usable_text(page) for page in pages):
            blocking.append("extraction_failed")
        else:
            warnings.append("native_extraction_failed_ocr_reviewed")
    elif document.extraction_status == "partial":
        if document.verification_status != "approved":
            blocking.append("partial_extraction_not_approved")
        else:
            warnings.append("partial_extraction_unusable_pages_excluded")
    elif document.extraction_status != "completed":
        blocking.append("extraction_not_completed")
    if not pages:
        blocking.append("missing_page_records")
    elif document.page_count != len(pages):
        blocking.append("page_count_mismatch")
    if any(
        page.extraction_status == "failed" and not page_has_usable_text(page)
        for page in pages
    ):
        blocking.append("failed_pages_present")
    ocr_pages = [page for page in pages if page.ocr_required]
    ocr_page_ids = {page.id for page in ocr_pages}
    if ocr_page_ids and any(
        chunk.page_id in ocr_page_ids and chunk.is_active for chunk in chunks
    ):
        unusable_ids = {
            page.id for page in ocr_pages if not page_has_usable_text(page)
        }
        if any(chunk.page_id in unusable_ids and chunk.is_active for chunk in chunks):
            blocking.append("chunk_from_ocr_required_page")
    add_section("integrity", blocking, warnings)

    # ------------------------------------------------------------------- ocr
    blocking, warnings = [], []
    for page in ocr_pages:
        if page_has_usable_text(page):
            if page.ocr_status == "low_confidence":
                warnings.append(f"page_{page.page_number}_low_confidence_approved")
            continue
        status = page.ocr_status or "not_required"
        if status in ("not_required", "pending"):
            blocking.append(f"page_{page.page_number}_ocr_pending")
        elif status == "processing":
            blocking.append(f"page_{page.page_number}_ocr_processing")
        elif status == "failed":
            blocking.append(f"page_{page.page_number}_ocr_failed")
        elif page.ocr_review_status == "rejected":
            blocking.append(f"page_{page.page_number}_ocr_rejected")
        elif page.ocr_review_status in ("pending_review", "review_required"):
            blocking.append(f"page_{page.page_number}_ocr_review_required")
        else:
            blocking.append(f"page_{page.page_number}_ocr_not_approved")
        if (page.ocr_processed_at and page.normalized_at
                and page.normalized_at < page.ocr_processed_at):
            blocking.append(f"page_{page.page_number}_ocr_text_not_normalized")
        correction = latest_correction_at(page)
        if correction and page.normalized_at:
            try:
                correction_at = datetime.fromisoformat(correction)
            except ValueError:
                correction_at = None
            if correction_at and page.normalized_at < correction_at:
                blocking.append(
                    f"page_{page.page_number}_ocr_correction_not_propagated"
                )
    add_section("ocr", blocking, warnings)

    # ------------------------------------------------------------- metadata
    blocking, warnings = [], []
    for name in ("source_name", "source_url", "country", "jurisdiction",
                 "document_type"):
        if not getattr(document, name):
            blocking.append(f"missing_{name}")
    if document.source_url and not is_http_url(document.source_url):
        blocking.append("invalid_source_url")
    elif document.source_url and not document.source_url.lower().startswith("https://"):
        warnings.append("source_url_not_https")
    if (document.publication_date and document.revision_date
            and document.revision_date < document.publication_date):
        blocking.append("revision_date_before_publication_date")
    if document.publication_date and document.publication_date > date.today():
        warnings.append("publication_date_in_future")
    for index, item in enumerate(document.active_ingredients or []):
        if isinstance(item, str):
            if not item.strip():
                blocking.append(f"empty_ingredient_{index}")
        elif isinstance(item, dict):
            if not str(item.get("name") or "").strip():
                blocking.append(f"ingredient_name_missing_{index}")
            elif item.get("strength_value") in (None, ""):
                warnings.append(f"ingredient_strength_missing_{index}")
        else:
            blocking.append(f"invalid_ingredient_{index}")
    if document.active_ingredients and not document.dosage_form:
        warnings.append("dosage_form_missing")
    add_section("metadata", blocking, warnings)

    # ------------------------------------------------------------- source
    blocking, warnings = [], []
    if not document.source_evidence:
        blocking.append("source_evidence_missing")
    if document.source_verification_status != "verified":
        blocking.append("source_not_verified")
    if not document.source_url or not is_http_url(document.source_url):
        blocking.append("source_url_invalid")
    if not document.source_name and not (document.source_evidence or {}).get("publisher"):
        blocking.append("source_provenance_missing")
    url_check = (document.source_evidence or {}).get("url_check") or {}
    if url_check.get("accessible") is False:
        warnings.append("source_url_check_inaccessible")
    add_section("source", blocking, warnings)

    # ------------------------------------------------------------- licence
    blocking, warnings = [], []
    evidence = document.licence_evidence or {}
    if not evidence:
        blocking.append("licence_evidence_missing")
    if document.licence_status != "approved":
        blocking.append("licence_not_approved")
    if document.licence_expires_at and document.licence_expires_at < date.today():
        blocking.append("licence_expired")
    if evidence and not evidence.get("permitted_usage"):
        blocking.append("permitted_usage_missing")
    if evidence.get("commercial_restrictions"):
        warnings.append("commercial_restrictions_require_review")
    scopes = evidence.get("permission_scopes") or {}
    for scope in REQUIRED_PERMISSION_SCOPES:
        if scopes.get(scope) is not True:
            blocking.append(f"permission_{scope}_not_permitted")
    add_section("licence", blocking, warnings)

    # ------------------------------------------------------------- linking
    blocking, warnings = [], []
    approved_types: set[str] = set()
    for link in links:
        basis = link.match_basis or {}
        if basis.get("fuzzy_matching_used"):
            blocking.append("fuzzy_link_present")
        if link.link_status == "pending_review":
            warnings.append("medicine_link_pending_review")
        if link.link_status == "approved":
            approved_types.add(link.link_type)
            comparisons = basis.get("comparisons") or {}
            if link.link_type in ("product_level", "composition_group") \
                    and not comparisons.get("strengths"):
                blocking.append("approved_link_lacks_strength_match")
    expected = "unlinked"
    if "product_level" in approved_types:
        expected = "product_level"
    elif "composition_group" in approved_types:
        expected = "composition_group"
    elif "ingredient_level" in approved_types:
        expected = "ingredient_level"
    if document.link_status != expected:
        blocking.append("link_status_rollup_mismatch")
    add_section("medicine_linking", blocking, warnings)

    # ------------------------------------------------------------- chunks
    blocking, warnings = [], []
    if document.verification_status != "approved":
        blocking.append("document_not_approved")
    active = [chunk for chunk in chunks if chunk.is_active]
    if not chunks:
        blocking.append("no_chunks")
    elif not active:
        blocking.append("no_active_chunks")
    if active:
        latest_version = max(chunk.chunk_version for chunk in active)
        if any(chunk.chunk_version < latest_version for chunk in active):
            blocking.append("stale_active_chunks")
        if any(chunk.content_hash != chunk_content_hash(chunk.chunk_text)
               for chunk in active):
            blocking.append("chunk_hash_invalid")
        pages_by_id = {page.id: page for page in pages}
        if any(
            pages_by_id.get(chunk.page_id) is None
            or pages_by_id[chunk.page_id].page_number != chunk.page_number
            or pages_by_id[chunk.page_id].document_id != chunk.document_id
            or not page_has_usable_text(pages_by_id[chunk.page_id])
            for chunk in active
        ):
            blocking.append("chunk_page_provenance_invalid")
    add_section("chunks", blocking, warnings)

    blocking_reasons = [
        f"{name}:{reason}"
        for name, section in sections.items()
        for reason in section["blocking_reasons"]
    ]
    if not document_evaluation["eligible"]:
        blocking_reasons.extend(
            f"eligibility:{reason}" for reason in document_evaluation["reasons"]
        )
    warning_reasons = list(dict.fromkeys(
        f"{name}:{warning}"
        for name, section in sections.items()
        for warning in section["warnings"]
    ))

    return {
        "document_id": str(document.id),
        "document_status": {
            "verification_status": document.verification_status,
            "licence_status": document.licence_status,
            "source_verification_status": document.source_verification_status,
            "link_status": document.link_status,
            "extraction_status": document.extraction_status,
        },
        "eligible": not blocking_reasons,
        "blocking_reasons": blocking_reasons,
        "warnings": warning_reasons,
        "validation_timestamp": datetime.now(timezone.utc).isoformat(),
        "sections": sections,
        "evidence_scopes": document_evaluation["evidence_scopes"],
    }
