"""Integrity validation and retrieval-readiness for versioned RAG chunks.

Validation is computed live from the authoritative rows: document governance,
source integrity, chunk provenance, hashes, page references and approved
medicine evidence. Nothing is cached as a second source of truth.

A document is retrieval-ready only when governance, licence, source integrity,
chunk integrity and medicine metadata all pass. Document approval and licence
approval remain separate states and are never inferred from chunk existence.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.medicine import Medicine
from app.models.rag_document import RagDocument
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_document_medicine_link import LINK_TYPES
from app.models.rag_document_page import RagDocumentPage
from app.models.rag_document_review import RagDocumentReview
from app.services.auth_service import Actor
from app.services.ocr_text_service import page_has_usable_text
from app.services.pdf_extraction_service import EXTRACTION_VERSION
from app.services.rag_chunking_service import (
    CHUNKING_ALGORITHM_VERSION,
    generation_fingerprint,
    medicine_metadata_for_links,
)
from app.services.rag_eligibility_service import document_readiness
from app.services.rag_medicine_linking_service import approved_links_with_medicine
from app.services.rag_normalization_service import NORMALIZATION_VERSION
from app.services.rag_review_service import record_audit
from app.utils.text_hash import chunk_content_hash

VALIDATION_VERSION = "1.0.0"

RETRIEVAL_STATES = (
    "uploaded",
    "extracted",
    "governance_pending",
    "chunk_generation_pending",
    "superseded",
    "chunk_validation_failed",
    "not_retrieval_ready",
    "retrieval_ready",
)


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _dedupe(values) -> list:
    return list(dict.fromkeys(value for value in values if value))


def _uuid(value) -> UUID | None:
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _page_references(chunk: RagDocumentChunk) -> list[dict]:
    if chunk.page_references is not None:
        return chunk.page_references if isinstance(chunk.page_references, list) else []
    if chunk.page_id is not None:
        return [{"page_id": str(chunk.page_id), "page_number": chunk.page_number}]
    return []


def _medicine_metadata_reasons(
    metadata: dict | None,
    approved_links: list,
    expected: dict,
    existing_medicine_ids: set[int],
) -> list[str]:
    if not isinstance(metadata, dict):
        return ["missing_medicine_metadata"]

    reasons: list[str] = []
    approved_ids = {str(link.id) for link in approved_links}
    links = metadata.get("links")
    if not isinstance(links, list):
        return ["invalid_medicine_metadata"]

    for item in links:
        if not isinstance(item, dict):
            reasons.append("invalid_medicine_metadata")
            continue
        if item.get("link_id") not in approved_ids:
            reasons.append("unapproved_medicine_link_in_metadata")
        if item.get("link_type") not in LINK_TYPES:
            reasons.append("invalid_medicine_link_type")
        if item.get("medicine_id") not in existing_medicine_ids:
            reasons.append("medicine_id_missing")

    if sorted(metadata.get("evidence_scopes") or []) != expected["evidence_scopes"]:
        reasons.append("medicine_evidence_scope_mismatch")

    if _canonical(metadata) != _canonical(expected):
        expected_links = {item["link_id"]: item for item in expected["links"]}
        for item in links:
            if not isinstance(item, dict):
                continue
            expected_item = expected_links.get(item.get("link_id"))
            if expected_item and _canonical(item.get("ingredients")) != _canonical(
                expected_item["ingredients"]
            ):
                reasons.append("medicine_ingredient_metadata_mismatch")
                break
        if not reasons:
            reasons.append("medicine_metadata_stale")
    return _dedupe(reasons)


def _retrieval_state(
    document: RagDocument,
    pages: list[RagDocumentPage],
    chunks: list[RagDocumentChunk],
    readiness: dict,
    validation: dict,
) -> str:
    """Derive the retrieval state; never confuses it with approval states."""
    if document.verification_status in ("rejected", "revoked"):
        return "superseded"
    if not pages:
        return "uploaded"
    if document.extraction_status not in ("completed", "partial"):
        if not any(page_has_usable_text(page) for page in pages):
            return "extracted"
    if document.verification_status != "approved":
        return "governance_pending"
    active = [chunk for chunk in chunks if chunk.is_active]
    if not chunks:
        return "chunk_generation_pending"
    if not active:
        return "superseded"
    current = max(chunk.chunk_version for chunk in active)
    if any(chunk.chunk_version < current for chunk in active):
        return "superseded"
    if any(
        chunk.generation_fingerprint != validation["generation_fingerprint"]
        for chunk in active
    ):
        return "superseded"
    if not validation["chunk_integrity"]["valid"]:
        return "chunk_validation_failed"
    if not readiness["eligible"]:
        return "not_retrieval_ready"
    return "retrieval_ready"


def audit_retrieval_state(
    session: Session,
    document: RagDocument,
    *,
    actor: Actor,
    reason: str,
    cause: str,
    state: str | None = None,
) -> str:
    """Record a retrieval-state transition once; returns the current state."""
    session.flush()
    if state is None:
        state = retrieval_readiness(session, document.id)["state"]
    previous = session.scalar(
        select(RagDocumentReview.review_metadata)
        .where(
            RagDocumentReview.document_id == document.id,
            RagDocumentReview.review_action == "retrieval_readiness_changed",
        )
        .order_by(RagDocumentReview.reviewed_at.desc(), RagDocumentReview.id.desc())
        .limit(1)
    )
    previous_state = previous.get("state") if isinstance(previous, dict) else None
    if previous_state != state:
        record_audit(
            session, document,
            actor=actor, review_action="retrieval_readiness_changed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={
                "previous_state": previous_state,
                "state": state,
                "cause": cause,
            },
        )
    return state


def _record_validation_audit(
    session: Session,
    document: RagDocument,
    *,
    actor: Actor,
    reason: str,
    result: dict,
) -> None:
    digest = hashlib.sha256(_canonical({
        "valid": result["valid"],
        "chunk_version": result["chunk_version"],
        "blocking_reasons": result["blocking_reasons"],
        "chunks": len(result["chunks"]),
    }).encode("utf-8")).hexdigest()

    latest_digest = session.scalar(
        select(RagDocumentReview.review_metadata)
        .where(
            RagDocumentReview.document_id == document.id,
            RagDocumentReview.review_action.in_(
                ("chunk_validation_completed", "chunk_validation_failed")
            ),
        )
        .order_by(RagDocumentReview.reviewed_at.desc(), RagDocumentReview.id.desc())
        .limit(1)
    )
    if isinstance(latest_digest, dict) and latest_digest.get("result_digest") == digest:
        return

    state = result["retrieval_state"]
    record_audit(
        session, document,
        actor=actor,
        review_action=(
            "chunk_validation_completed" if result["valid"]
            else "chunk_validation_failed"
        ),
        previous_status=document.verification_status,
        new_status=document.verification_status,
        review_reason=reason,
        metadata={
            "result_digest": digest,
            "valid": result["valid"],
            "chunk_version": result["chunk_version"],
            "blocking_reasons": result["blocking_reasons"],
            "warnings": result["warnings"],
            "chunks_checked": len(result["chunks"]),
            "retrieval_state": state,
            "validation_version": VALIDATION_VERSION,
        },
    )

    audit_retrieval_state(
        session, document, actor=actor, reason=reason,
        cause="chunk_validation", state=state,
    )


def validate_document_chunks(
    session: Session,
    document_id: UUID,
    *,
    actor: Actor | None = None,
    reason: str | None = None,
    record: bool = True,
) -> dict:
    """Validate the current chunk version against every provenance input.

    Returns a structured report with per-chunk results. With `record=True`
    (the POST endpoint) the outcome and any retrieval-state change are audited,
    but an unchanged repeated validation writes no duplicate audit row.
    """
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    if record and (actor is None or not str(reason or "").strip()):
        raise ValueError("actor and reason are required to record validation")

    readiness = document_readiness(session, document_id)
    pages = list(session.scalars(
        select(RagDocumentPage)
        .where(RagDocumentPage.document_id == document.id)
        .order_by(RagDocumentPage.page_number)
    ))
    chunks = list(session.scalars(
        select(RagDocumentChunk)
        .where(RagDocumentChunk.document_id == document.id)
        .order_by(RagDocumentChunk.chunk_version, RagDocumentChunk.chunk_index)
    ))
    approved_links = approved_links_with_medicine(session, document.id)
    expected_metadata = medicine_metadata_for_links(approved_links)
    fingerprint = generation_fingerprint(document, pages, approved_links)

    blocking: list[str] = list(readiness["blocking_reasons"])
    warnings: list[str] = list(readiness["warnings"])
    integrity_blocking: list[str] = []
    pages_by_id = {page.id: page for page in pages}
    active = [chunk for chunk in chunks if chunk.is_active]
    current_version = max(
        (chunk.chunk_version for chunk in active), default=None
    )

    if not chunks:
        integrity_blocking.append("no_chunks")
    elif not active:
        integrity_blocking.append("no_active_chunks")
    if active and current_version is not None:
        if any(chunk.chunk_version < current_version for chunk in active):
            integrity_blocking.append("stale_active_chunk_version")
        duplicates = Counter(chunk.chunk_index for chunk in active)
        if any(count > 1 for count in duplicates.values()):
            integrity_blocking.append("duplicate_active_chunk")

    claimed_medicine_ids: set[int] = set()
    for chunk in active:
        metadata = chunk.medicine_metadata or {}
        for item in metadata.get("links") or []:
            if isinstance(item, dict) and isinstance(item.get("medicine_id"), int):
                claimed_medicine_ids.add(item["medicine_id"])
    existing_medicine_ids = set(session.scalars(
        select(Medicine.id).where(Medicine.id.in_(claimed_medicine_ids))
    )) if claimed_medicine_ids else set()

    chunk_results: list[dict] = []
    for chunk in active:
        reasons: list[str] = []
        if chunk.document_id != document.id:
            reasons.append("chunk_document_mismatch")
        if not chunk.content_hash or len(chunk.content_hash) != 64:
            reasons.append("invalid_content_hash")
        elif chunk.content_hash != chunk_content_hash(chunk.chunk_text):
            reasons.append("chunk_hash_mismatch")
        if current_version is not None and chunk.chunk_version != current_version:
            reasons.append("stale_chunk_version")

        references = _page_references(chunk)
        referenced_ids: set[UUID] = set()
        if not references:
            reasons.append("missing_page_reference")
        for reference in references:
            if not isinstance(reference, dict):
                reasons.append("invalid_page_reference")
                continue
            page_id = _uuid(reference.get("page_id"))
            page_number = reference.get("page_number")
            if page_id is None or not isinstance(page_number, int):
                reasons.append("invalid_page_reference")
                continue
            referenced_ids.add(page_id)
            page = pages_by_id.get(page_id)
            if page is None or page.document_id != document.id:
                reasons.append("page_reference_not_in_document")
            elif page.page_number != page_number:
                reasons.append("page_reference_number_mismatch")
        if chunk.page_id not in referenced_ids:
            reasons.append("anchor_page_not_referenced")

        if not chunk.source_pdf_hash:
            reasons.append("missing_source_pdf_hash")
        elif chunk.source_pdf_hash != document.document_hash:
            reasons.append("source_pdf_hash_stale")
        if not chunk.extraction_version:
            reasons.append("missing_extraction_version")
        elif chunk.extraction_version != EXTRACTION_VERSION:
            reasons.append("extraction_version_stale")
        if not chunk.normalization_version:
            reasons.append("missing_normalization_version")
        elif chunk.normalization_version != NORMALIZATION_VERSION:
            reasons.append("normalization_version_stale")
        if not chunk.chunking_algorithm_version:
            reasons.append("missing_chunking_algorithm_version")
        elif chunk.chunking_algorithm_version != CHUNKING_ALGORITHM_VERSION:
            reasons.append("chunking_algorithm_version_stale")
        if not chunk.generation_fingerprint:
            reasons.append("missing_generation_fingerprint")
        elif chunk.generation_fingerprint != fingerprint:
            reasons.append("generation_fingerprint_stale")
        if chunk.section_type is None:
            reasons.append("missing_section_type")
        if chunk.token_count is None or chunk.token_count < 1:
            reasons.append("missing_token_count")
        if chunk.char_count is None or chunk.char_count != len(chunk.chunk_text):
            reasons.append("char_count_mismatch")
        reasons.extend(_medicine_metadata_reasons(
            chunk.medicine_metadata, approved_links, expected_metadata,
            existing_medicine_ids,
        ))

        reasons = _dedupe(reasons)
        integrity_blocking.extend(reasons)
        chunk_results.append({
            "chunk_id": str(chunk.id),
            "chunk_version": chunk.chunk_version,
            "valid": not reasons,
            "blocking_reasons": reasons,
            "warnings": [],
        })

    result = {
        "valid": False,
        "document_id": str(document.id),
        "chunk_id": None,
        "chunk_version": current_version,
        "blocking_reasons": _dedupe(blocking + integrity_blocking),
        "warnings": _dedupe(warnings),
        "validation_timestamp": datetime.now(timezone.utc).isoformat(),
        "validation_version": VALIDATION_VERSION,
        "chunks": chunk_results,
        "chunk_integrity": {
            "valid": not integrity_blocking,
            "blocking_reasons": _dedupe(integrity_blocking),
        },
        "medicine_metadata": {
            "evidence_scopes": expected_metadata["evidence_scopes"],
            "approved_link_ids": [str(link.id) for link in approved_links],
            "approved_link_types": sorted({
                link.link_type for link in approved_links
            }),
        },
        "generation_fingerprint": fingerprint,
        "normalization_version": NORMALIZATION_VERSION,
        "chunking_algorithm_version": CHUNKING_ALGORITHM_VERSION,
        "retrieval_state": None,
    }
    result["valid"] = not result["blocking_reasons"]
    result["retrieval_state"] = _retrieval_state(
        document, pages, chunks, readiness, result,
    )

    if record:
        _record_validation_audit(
            session, document, actor=actor, reason=str(reason).strip(), result=result,
        )
        session.commit()
    return result


def retrieval_readiness(session: Session, document_id: UUID) -> dict | None:
    """Read-only retrieval readiness; derives everything from current data."""
    if session.get(RagDocument, document_id) is None:
        return None
    validation = validate_document_chunks(session, document_id, record=False)
    return {
        "document_id": validation["document_id"],
        "state": validation["retrieval_state"],
        "retrieval_ready": validation["retrieval_state"] == "retrieval_ready",
        "chunk_version": validation["chunk_version"],
        "blocking_reasons": validation["blocking_reasons"],
        "warnings": validation["warnings"],
        "validation_timestamp": validation["validation_timestamp"],
        "chunk_validation": validation,
    }
