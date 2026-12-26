"""Human review, licensing and source-verification workflow for RAG documents.

Actor identity comes from authentication (see app.api.dependencies); request
bodies can never override it.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.rag_document import RagDocument
from app.models.rag_document import REQUIRED_PERMISSION_SCOPES
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_document_page import RagDocumentPage
from app.models.rag_document_review import RagDocumentReview
from app.services.auth_service import Actor
from app.services.document_storage_service import (
    DocumentStorageError,
    DocumentStorageService,
)
from app.services.ocr_text_service import page_has_usable_text
from app.services.rag_eligibility_service import document_readiness
from app.services.source_url_verification_service import SourceUrlVerifier
from app.utils.validation import is_http_url


class ReviewError(ValueError):
    """Invalid transition or unmet approval condition."""


REQUIRED_APPROVAL_METADATA = (
    "source_name", "source_url", "country", "jurisdiction", "document_type",
)
LICENSING_DECISIONS = (
    "approved", "restricted", "rejected", "permission_required", "expired", "revoked",
)
CLASSIFICATIONS = ("product_specific", "general_safety")

EDITABLE_METADATA_LIMITS = {
    "source_id": 100,
    "source_name": 255,
    "source_url": None,
    "source_category": 50,
    "document_title": 500,
    "country": 100,
    "jurisdiction": 100,
    "manufacturer": 255,
    "brand_name": 255,
    "strength": 255,
    "dosage_form": 100,
    "document_type": 100,
    "language": 50,
    "description": None,
}
EDITABLE_DATE_FIELDS = ("publication_date", "revision_date")
EDITABLE_LIST_FIELDS = ("active_ingredients",)
REQUIRED_LICENCE_EVIDENCE = ("licence_name", "permission_granted_by", "permitted_usage")

_TRANSITIONS = {
    "submit": ({"pending_review", "changes_requested"}, "pending_review"),
    "approve": ({"pending_review"}, "approved"),
    "reject": ({"pending_review", "changes_requested"}, "rejected"),
    "request_changes": ({"pending_review"}, "changes_requested"),
    "revoke": ({"approved"}, "revoked"),
}


def _document(session: Session, document_id: UUID) -> RagDocument:
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    return document


def _require_text(value, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ReviewError(f"{field} is required")
    return text


def _json_safe(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def record_audit(session: Session, document: RagDocument, *,
                 actor: Actor, review_action: str,
                 previous_status: str | None, new_status: str,
                 review_reason: str, metadata: dict | None = None) -> None:
    session.add(RagDocumentReview(
        document_id=document.id,
        reviewer_identifier=actor.identifier,
        actor_user_id=actor.user_id,
        actor_role=actor.role,
        review_action=review_action,
        previous_status=previous_status,
        new_status=new_status,
        review_reason=review_reason,
        review_metadata=metadata,
    ))


def _finish(session: Session, document: RagDocument) -> RagDocument:
    session.commit()
    session.refresh(document)
    return document


def _transition(session: Session, document: RagDocument, action: str, *,
                actor: Actor, reason: str,
                metadata: dict | None = None) -> RagDocument:
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    allowed, target = _TRANSITIONS[action]
    previous = document.verification_status
    if previous not in allowed:
        raise ReviewError(
            f"Cannot {action.replace('_', ' ')} a document with status {previous!r}"
        )
    document.verification_status = target
    record_audit(
        session, document, actor=actor,
        review_action={
            "submit": "submitted_for_review", "approve": "approved",
            "reject": "rejected", "request_changes": "changes_requested",
            "revoke": "revoked",
        }[action],
        previous_status=previous, new_status=target,
        review_reason=reason_text, metadata=metadata,
    )
    return _finish(session, document)


def submit_for_review(session: Session, document_id: UUID, *,
                      actor: Actor, reason: str) -> RagDocument:
    document = _document(session, document_id)
    return _transition(session, document, "submit", actor=actor, reason=reason)


def request_changes(session: Session, document_id: UUID, *,
                    actor: Actor, reason: str) -> RagDocument:
    document = _document(session, document_id)
    return _transition(session, document, "request_changes", actor=actor, reason=reason)


def reject_document(session: Session, document_id: UUID, *,
                    actor: Actor, reason: str) -> RagDocument:
    document = _document(session, document_id)
    return _transition(session, document, "reject", actor=actor, reason=reason)


def approve_document(session: Session, document_id: UUID, *,
                     actor: Actor, reason: str,
                     extraction_limitations_acknowledged: bool = False) -> RagDocument:
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    _require_text(reason, "reason")

    problems: list[str] = []
    document_pages = list(session.scalars(
        select(RagDocumentPage).where(RagDocumentPage.document_id == document.id)
    ))
    usable_pages = sum(
        1 for page in document_pages if page_has_usable_text(page)
    )
    if document.extraction_status not in ("completed", "partial"):
        if usable_pages == 0:
            problems.append("extraction must be completed or partially completed")
        elif not extraction_limitations_acknowledged:
            problems.append(
                "failed extraction requires explicit acknowledgement of its limitations"
            )
    elif usable_pages == 0:
        problems.append("no usable extracted pages")
    if document.extraction_status == "partial" and not extraction_limitations_acknowledged:
        problems.append(
            "partial extraction requires explicit acknowledgement of its limitations"
        )
    if document.source_verification_status != "verified":
        problems.append("source authenticity and jurisdiction must be verified first")
    elif not document.source_evidence:
        problems.append("source evidence must be submitted before approval")
    if not is_http_url(document.source_url):
        problems.append("source_url must be a valid http(s) URL")
    if document.licence_status != "approved":
        problems.append("licence must be explicitly approved first")
    elif not document.licence_evidence:
        problems.append("licence evidence must be submitted before approval")
    elif document.licence_expires_at and document.licence_expires_at < date.today():
        problems.append("licence evidence has expired")
    missing = [name for name in REQUIRED_APPROVAL_METADATA if not getattr(document, name)]
    if missing:
        problems.append(f"missing required metadata: {', '.join(missing)}")
    if problems:
        raise ReviewError("; ".join(problems))

    return _transition(
        session, document, "approve", actor=actor, reason=reason,
        metadata={
            "extraction_limitations_acknowledged": extraction_limitations_acknowledged,
            "usable_pages": usable_pages,
            "ocr_required": document.ocr_required,
        },
    )


def revoke_document(session: Session, document_id: UUID, *,
                    actor: Actor, reason: str) -> RagDocument:
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    _require_text(reason, "reason")
    deactivated = session.execute(
        update(RagDocumentChunk)
        .where(RagDocumentChunk.document_id == document.id,
               RagDocumentChunk.is_active.is_(True))
        .values(is_active=False)
    ).rowcount
    return _transition(
        session, document, "revoke", actor=actor, reason=reason,
        metadata={"chunks_deactivated": deactivated},
    )


def review_licensing(session: Session, document_id: UUID, *,
                     licence_status: str, evidence_reference: str,
                     actor: Actor, reason: str,
                     source_url: str | None = None) -> RagDocument:
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    evidence = _require_text(evidence_reference, "evidence_reference")
    if licence_status not in LICENSING_DECISIONS:
        raise ReviewError(
            f"licence_status must be one of {', '.join(LICENSING_DECISIONS)}"
        )
    if licence_status in ("approved", "restricted"):
        evidence = document.licence_evidence or {}
        missing = [name for name in REQUIRED_LICENCE_EVIDENCE if not evidence.get(name)]
        if missing:
            raise ReviewError(
                f"licence evidence is missing: {', '.join(missing)}"
            )
        if not evidence.get("jurisdiction"):
            raise ReviewError("licence evidence must record its jurisdiction")
        unpermitted = [
            scope for scope in REQUIRED_PERMISSION_SCOPES
            if (evidence.get("permission_scopes") or {}).get(scope) is not True
        ]
        if unpermitted:
            raise ReviewError(
                "permission scope not approved for: " + ", ".join(unpermitted)
            )
        evidence_jurisdiction = str(evidence.get("jurisdiction") or "").lower()
        document_jurisdiction = str(document.jurisdiction or "").lower()
        if document_jurisdiction and not (
            evidence_jurisdiction in document_jurisdiction
            or document_jurisdiction in evidence_jurisdiction
        ):
            raise ReviewError(
                "licence jurisdiction does not match the document jurisdiction"
            )
        if document.licence_expires_at and document.licence_expires_at < date.today():
            raise ReviewError("licence evidence has expired")
    previous = document.licence_status
    document.licence_status = licence_status
    record_audit(
        session, document, actor=actor,
        review_action=(
            "licensing_verified" if licence_status == "approved"
            else "licensing_rejected"
        ),
        previous_status=previous, new_status=licence_status,
        review_reason=reason_text,
        metadata={"evidence_reference": evidence, "source_url": source_url,
                  "licence_status": licence_status},
    )
    return _finish(session, document)


EXTERNAL_PROCESSING_DECISIONS = ("approved", "rejected", "revoked")


def review_external_processing(session: Session, document_id: UUID, *,
                               decision: str, actor: Actor, reason: str) -> RagDocument:
    """Record a separate reviewer decision on external (LLM) processing.

    Approval here never substitutes for licence approval: the external claim
    must have been submitted in licence evidence, and approving requires an
    approved licence. Rejection/revocation take effect immediately.
    """
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    if decision not in EXTERNAL_PROCESSING_DECISIONS:
        raise ReviewError(
            f"decision must be one of {', '.join(EXTERNAL_PROCESSING_DECISIONS)}"
        )
    evidence = dict(document.licence_evidence or {})
    scopes = evidence.get("permission_scopes") or {}
    if scopes.get("external_processing") is not True:
        raise ReviewError(
            "external processing permission has not been claimed in licence evidence"
        )
    if decision == "approved" and document.licence_status != "approved":
        raise ReviewError(
            "external processing can only be approved for an approved licence"
        )
    previous_review = evidence.get("external_processing_review") or {}
    previous_status = previous_review.get("status", "not_requested")
    evidence["external_processing_review"] = {
        "status": decision,
        "reviewer_identifier": actor.identifier,
        "actor_user_id": actor.user_id,
        "actor_role": actor.role,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "reason": reason_text,
        "submitted_by": previous_review.get("submitted_by"),
        "submitted_at": previous_review.get("submitted_at"),
    }
    document.licence_evidence = evidence
    record_audit(
        session, document, actor=actor,
        review_action=f"external_processing_{decision}",
        previous_status=previous_status, new_status=decision,
        review_reason=reason_text,
        metadata={
            "external_processing_review": decision,
            "licence_status": document.licence_status,
        },
    )
    return _finish(session, document)


def verify_source(session: Session, document_id: UUID, *,
                  source_authentic: bool, source_category: str,
                  country: str, jurisdiction: str, classification: str,
                  actor: Actor, reason: str) -> RagDocument:
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    category = _require_text(source_category, "source_category")
    country_text = _require_text(country, "country")
    jurisdiction_text = _require_text(jurisdiction, "jurisdiction")
    if classification not in CLASSIFICATIONS:
        raise ReviewError(f"classification must be one of {', '.join(CLASSIFICATIONS)}")
    if not document.source_evidence:
        raise ReviewError("source evidence must be submitted before verification")

    document.source_category = category
    document.country = country_text
    document.jurisdiction = jurisdiction_text
    document.source_verification_status = "verified" if source_authentic else "rejected"
    record_audit(
        session, document, actor=actor,
        review_action="source_verified" if source_authentic else "source_rejected",
        previous_status="unreviewed", new_status=document.source_verification_status,
        review_reason=reason_text,
        metadata={
            "source_category": category, "country": country_text,
            "jurisdiction": jurisdiction_text, "classification": classification,
            "source_authentic": source_authentic,
        },
    )
    return _finish(session, document)


def update_document_metadata(session: Session, document_id: UUID, updates: dict, *,
                             actor: Actor, reason: str) -> RagDocument:
    """Edit bibliographic metadata only; identity, hashes and history are fixed."""
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    if not updates:
        raise ReviewError("At least one metadata field is required")
    allowed = (set(EDITABLE_METADATA_LIMITS) | set(EDITABLE_DATE_FIELDS)
               | set(EDITABLE_LIST_FIELDS))
    unknown = sorted(set(updates) - allowed)
    if unknown:
        raise ReviewError(f"Fields are not editable: {', '.join(unknown)}")

    changes: dict[str, dict] = {}
    for name, value in updates.items():
        if name in EDITABLE_METADATA_LIMITS:
            if value is not None:
                if not isinstance(value, str):
                    raise ReviewError(f"{name} must be a string")
                value = value.strip()
                limit = EDITABLE_METADATA_LIMITS[name]
                if limit and len(value) > limit:
                    raise ReviewError(f"{name} exceeds {limit} characters")
            if name == "source_url" and value and not is_http_url(value):
                raise ReviewError("source_url must be an http(s) URL")
        elif name in EDITABLE_DATE_FIELDS:
            if value is not None and not isinstance(value, date):
                raise ReviewError(f"{name} must be an ISO date")
        else:
            if value is not None:
                if not isinstance(value, list):
                    raise ReviewError("active_ingredients must be a list")
                for item in value:
                    if not isinstance(item, (str, dict)):
                        raise ReviewError(
                            "active_ingredients entries must be strings or objects"
                        )
        previous = getattr(document, name)
        if previous == value:
            continue
        changes[name] = {"previous": _json_safe(previous), "new": _json_safe(value)}
        setattr(document, name, value)

    if not changes:
        raise ReviewError("No metadata values changed")
    record_audit(
        session, document, actor=actor, review_action="metadata_updated",
        previous_status=document.verification_status,
        new_status=document.verification_status,
        review_reason=reason_text, metadata={"changes": changes},
    )
    return _finish(session, document)


def submit_source_evidence(session: Session, document_id: UUID, *,
                           official_source_url: str, publisher: str,
                           source_document_reference: str | None = None,
                           publication_information: str | None = None,
                           evidence_notes: str | None = None,
                           actor: Actor, reason: str) -> RagDocument:
    """Record source evidence. This never verifies the source by itself."""
    document = _document(session, document_id)
    reviewer = _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    url = _require_text(official_source_url, "official_source_url")
    if not is_http_url(url):
        raise ReviewError("official_source_url must be an http(s) URL")
    publisher_text = _require_text(publisher, "publisher")

    previous_status = document.source_verification_status
    previous_url = document.source_url
    document.source_evidence = {
        "official_source_url": url,
        "publisher": publisher_text,
        "source_document_reference": str(source_document_reference or "").strip() or None,
        "publication_information": str(publication_information or "").strip() or None,
        "evidence_notes": str(evidence_notes or "").strip() or None,
        "submitted_by": reviewer,
        "submitted_at": datetime.now(timezone.utc).isoformat(),
    }
    if document.source_url != url:
        document.source_url = url
    document.source_verification_status = "evidence_submitted"
    record_audit(
        session, document, actor=actor, review_action="source_evidence_submitted",
        previous_status=previous_status, new_status="evidence_submitted",
        review_reason=reason_text,
        metadata={"official_source_url": url, "publisher": publisher_text,
                  "previous_source_url": previous_url},
    )
    return _finish(session, document)


def submit_licence_evidence(
    session: Session,
    document_id: UUID,
    *,
    licence_name: str,
    permission_granted_by: str,
    permitted_usage: str,
    licence_url: str | None = None,
    permission_document_reference: str | None = None,
    permission_date: date | None = None,
    permission_start_date: date | None = None,
    commercial_restrictions: str | None = None,
    expiration_date: date | None = None,
    permission_scopes: dict | None = None,
    jurisdiction: str | None = None,
    permitted_user_groups: str | None = None,
    reviewer_notes: str | None = None,
    actor: Actor,
    reason: str,
) -> RagDocument:
    """Record licence evidence; approval remains a separate decision."""
    document = _document(session, document_id)
    reviewer = _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    name = _require_text(licence_name, "licence_name")
    granted_by = _require_text(permission_granted_by, "permission_granted_by")
    usage = _require_text(permitted_usage, "permitted_usage")
    if licence_url and not is_http_url(licence_url):
        raise ReviewError("licence_url must be an http(s) URL")
    scopes = {}
    for scope in REQUIRED_PERMISSION_SCOPES:
        value = (permission_scopes or {}).get(scope)
        if value is not None and not isinstance(value, bool):
            raise ReviewError(f"permission scope {scope} must be true, false or null")
        scopes[scope] = value
    external_claim = (permission_scopes or {}).get("external_processing")
    if external_claim is not None and not isinstance(external_claim, bool):
        raise ReviewError("permission scope external_processing must be true, false or null")
    scopes["external_processing"] = external_claim

    previous_status = document.licence_status
    previous_evidence = document.licence_evidence or {}
    document.licence_evidence = {
        "licence_name": name,
        "licence_url": str(licence_url or "").strip() or None,
        "permission_document_reference":
            str(permission_document_reference or "").strip() or None,
        "permission_granted_by": granted_by,
        "permission_date": permission_date.isoformat() if permission_date else None,
        "permission_start_date":
            permission_start_date.isoformat() if permission_start_date else None,
        "permitted_usage": usage,
        "permission_scopes": scopes,
        "jurisdiction": str(jurisdiction or "").strip() or None,
        "permitted_user_groups":
            str(permitted_user_groups or "").strip() or None,
        "commercial_restrictions":
            str(commercial_restrictions or "").strip() or None,
        "expiration_date": expiration_date.isoformat() if expiration_date else None,
        "reviewer_notes": str(reviewer_notes or "").strip() or None,
        "evidence_file": previous_evidence.get("evidence_file"),
        "submitted_by": reviewer,
        "submitted_at": datetime.now(timezone.utc).isoformat(),
        # A positive external-processing claim stays pending until a reviewer
        # approves it separately; submission alone never authorizes sending
        # content to an external provider. New evidence resets this state.
        "external_processing_review": {
            "status": "pending" if external_claim is True else "not_requested",
            "submitted_by": reviewer,
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    document.licence_expires_at = expiration_date
    # New evidence requires a fresh approval decision.
    document.licence_status = "evidence_submitted"
    record_audit(
        session, document, actor=actor, review_action="licence_evidence_submitted",
        previous_status=previous_status, new_status="evidence_submitted",
        review_reason=reason_text,
        metadata={
            "licence_name": name,
            "permission_granted_by": granted_by,
            "permitted_usage": usage,
            "expiration_date": expiration_date.isoformat() if expiration_date else None,
            "previous_licence_status": previous_status,
            "previous_evidence_present": bool(previous_evidence),
        },
    )
    return _finish(session, document)


def attach_licence_evidence_file(
    session: Session,
    document_id: UUID,
    *,
    filename: str,
    content: bytes,
    actor: Actor,
    reason: str,
) -> RagDocument:
    """Store a written-permission PDF next to recorded licence evidence."""
    document = _document(session, document_id)
    reviewer = _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    if not document.licence_evidence:
        raise ReviewError("licence evidence must be recorded before attaching a file")

    stored = DocumentStorageService().store_pdf(content, filename)
    evidence = dict(document.licence_evidence)
    evidence["evidence_file"] = {
        "document_hash": stored.document_hash,
        "original_filename": DocumentStorageService.safe_original_filename(filename),
    }
    document.licence_evidence = evidence
    record_audit(
        session, document, actor=actor, review_action="licence_evidence_submitted",
        previous_status=document.licence_status,
        new_status=document.licence_status,
        review_reason=reason_text,
        metadata={"evidence_file_hash": stored.document_hash,
                  "original_filename": evidence["evidence_file"]["original_filename"]},
    )
    return _finish(session, document)


def licence_evidence_file(session: Session, document_id: UUID) -> tuple[str, object]:
    """Return (original filename, stored path) for the licence evidence PDF."""
    document = _document(session, document_id)
    file_info = (document.licence_evidence or {}).get("evidence_file") or {}
    document_hash = file_info.get("document_hash")
    if not document_hash:
        raise LookupError("No licence evidence file is stored for this document")
    storage = DocumentStorageService()
    path = storage.root / document_hash[:2] / f"{document_hash}.pdf"
    if not path.is_file():
        raise LookupError("The stored licence evidence file is missing")
    return file_info.get("original_filename") or "licence-evidence.pdf", path


def check_source_url(session: Session, document_id: UUID, *,
                     url: str | None, actor: Actor, reason: str) -> RagDocument:
    """Run a safe technical URL check and store it as evidence.

    Accessibility is not authenticity or licensing, so the review status is
    deliberately left unchanged.
    """
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    if not document.source_evidence:
        raise ReviewError("source evidence must be submitted before checking a URL")
    target = str(url or document.source_url or "").strip()
    if not target:
        raise ReviewError("a source URL is required")

    result = SourceUrlVerifier().check(target)
    evidence = dict(document.source_evidence)
    evidence["url_check"] = result.as_dict()
    document.source_evidence = evidence
    record_audit(
        session, document, actor=actor, review_action="source_url_checked",
        previous_status=document.source_verification_status,
        new_status=document.source_verification_status,
        review_reason=reason_text, metadata=result.as_dict(),
    )
    return _finish(session, document)


def validate_readiness(session: Session, document_id: UUID, *,
                       actor: Actor, reason: str) -> dict:
    """Compute and audit the readiness report (no state change)."""
    document = _document(session, document_id)
    _require_text(actor.identifier, "authenticated reviewer")
    reason_text = _require_text(reason, "reason")
    result = document_readiness(session, document.id)
    record_audit(
        session, document, actor=actor, review_action="readiness_validated",
        previous_status=document.verification_status,
        new_status=document.verification_status,
        review_reason=reason_text,
        metadata={
            "eligible": result["eligible"],
            "blocking_reasons": result["blocking_reasons"],
            "warnings": result["warnings"],
        },
    )
    session.commit()
    return result


def review_history(session: Session, document_id: UUID) -> tuple[RagDocument, list[RagDocumentReview]]:
    document = _document(session, document_id)
    reviews = list(session.scalars(
        select(RagDocumentReview)
        .where(RagDocumentReview.document_id == document.id)
        .order_by(RagDocumentReview.reviewed_at, RagDocumentReview.id)
    ))
    return document, reviews
