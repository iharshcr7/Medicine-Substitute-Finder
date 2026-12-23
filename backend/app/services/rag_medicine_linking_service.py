"""Human-assisted, deterministic document-to-medicine linking.

No fuzzy matching, no LLM and no automatic approval. A proposed link is
validated against exact normalized identity fields and starts as
`pending_review`; approval is a separate human decision.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.medicine import Medicine
from app.models.rag_document import RagDocument
from app.models.rag_document_medicine_link import (
    LINK_REVIEW_STATUSES,
    LINK_TYPES,
    RagDocumentMedicineLink,
)
from app.services.auth_service import Actor
from app.services.medicine_search_service import search_medicines
from app.services.rag_review_service import record_audit
from app.services.substitute_matching_service import (
    CompositionEntry,
    composition_entries,
    normalize_ingredient_name,
    normalize_unit,
)


class MedicineLinkError(ValueError):
    """Invalid link type, duplicate active link, or failed identity validation."""


def _document(session: Session, document_id: UUID) -> RagDocument:
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    return document


def _require_text(value, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise MedicineLinkError(f"{field} is required")
    return text


def _decimal(value) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _collapse(value: str | None) -> str:
    return " ".join(str(value or "").split()).lower()


def document_ingredients(document: RagDocument) -> list[CompositionEntry]:
    """Read structured ingredients from the JSONB metadata.

    Items may be plain names (no strength evidence) or objects with
    name/strength_value/strength_unit/denominator_value/denominator_unit.
    """
    entries: list[CompositionEntry] = []
    for item in document.active_ingredients or []:
        if isinstance(item, str):
            entries.append(CompositionEntry(
                normalize_ingredient_name(item), None, "", None, None
            ))
        elif isinstance(item, dict):
            entries.append(CompositionEntry(
                normalize_ingredient_name(str(item.get("name") or "")),
                _decimal(item.get("strength_value")),
                normalize_unit(item.get("strength_unit")),
                _decimal(item.get("denominator_value")),
                normalize_unit(item.get("denominator_unit")) or None,
            ))
    return entries


def _entry_dict(entry: CompositionEntry) -> dict:
    return {
        "name": entry.name,
        "strength_value": None if entry.strength_value is None else str(entry.strength_value),
        "strength_unit": entry.strength_unit,
        "denominator_value": None if entry.denominator_value is None else str(entry.denominator_value),
        "denominator_unit": entry.denominator_unit,
    }


def document_jurisdiction(document: RagDocument) -> str:
    country, jurisdiction = _collapse(document.country), _collapse(document.jurisdiction)
    if "india" in country or jurisdiction.startswith("india"):
        return "india"
    if not country and not jurisdiction:
        return "unverified"
    return "international"


def validate_link(
    document: RagDocument, medicine: Medicine, link_type: str
) -> tuple[bool, dict, list[str]]:
    """Deterministic identity check for one proposed link."""
    document_entries = document_ingredients(document)
    medicine_entries = composition_entries(medicine)

    document_names = Counter(entry.name for entry in document_entries if entry.name)
    medicine_names = Counter(entry.name for entry in medicine_entries if entry.name)
    same_names = bool(document_names) and document_names == medicine_names
    strength_evidence = bool(document_entries) and all(
        entry.strength_value is not None and entry.strength_unit
        for entry in document_entries
    )
    same_strengths = strength_evidence and (
        sorted(entry.key() for entry in document_entries)
        == sorted(entry.key() for entry in medicine_entries)
    )
    same_dosage_form = (
        bool(_collapse(document.dosage_form))
        and _collapse(document.dosage_form) == _collapse(medicine.dosage_form.name)
    )
    same_brand = (
        bool(_collapse(document.brand_name))
        and _collapse(document.brand_name) == _collapse(medicine.brand_name)
    )
    same_manufacturer = (
        bool(_collapse(document.manufacturer))
        and _collapse(document.manufacturer)
        == _collapse(medicine.manufacturer.company_name)
    )
    jurisdiction = document_jurisdiction(document)

    reasons: list[str] = []
    if link_type == "product_level":
        if not same_brand:
            reasons.append("brand_mismatch")
        if not same_manufacturer:
            reasons.append("manufacturer_mismatch")
        if not same_dosage_form:
            reasons.append("dosage_form_mismatch")
        if not same_names:
            reasons.append("ingredient_composition_mismatch")
        elif not strength_evidence:
            reasons.append("strength_evidence_missing")
        elif not same_strengths:
            reasons.append("strength_mismatch")
        if jurisdiction == "international":
            reasons.append("cross_jurisdiction_product_link_forbidden")
        elif jurisdiction != "india":
            reasons.append("jurisdiction_unverified")
    elif link_type == "composition_group":
        if not same_dosage_form:
            reasons.append("dosage_form_mismatch")
        if not same_names:
            reasons.append("ingredient_composition_mismatch")
        elif not strength_evidence:
            reasons.append("strength_evidence_missing")
        elif not same_strengths:
            reasons.append("strength_mismatch")
    elif link_type == "ingredient_level":
        if not (document_names & medicine_names):
            reasons.append("no_shared_ingredient")
    else:
        reasons.append("invalid_link_type")

    basis = {
        "document": {
            "id": str(document.id),
            "brand_name": document.brand_name,
            "manufacturer": document.manufacturer,
            "dosage_form": document.dosage_form,
            "country": document.country,
            "jurisdiction": document.jurisdiction,
            "ingredients": [_entry_dict(entry) for entry in document_entries],
        },
        "medicine": {
            "id": medicine.id,
            "source_product_id": medicine.source_product_id,
            "brand_name": medicine.brand_name,
            "manufacturer": medicine.manufacturer.company_name,
            "dosage_form": medicine.dosage_form.name,
            "ingredients": [_entry_dict(entry) for entry in medicine_entries],
        },
        "comparisons": {
            "brand": same_brand,
            "manufacturer": same_manufacturer,
            "dosage_form": same_dosage_form,
            "ingredient_names": same_names,
            "strength_evidence": strength_evidence,
            "strengths": same_strengths,
            "jurisdiction": jurisdiction,
        },
        "release_type_inferred": False,
        "fuzzy_matching_used": False,
    }
    return not reasons, basis, reasons


def _load_medicine(session: Session, medicine_id: int) -> Medicine | None:
    return session.scalar(
        select(Medicine)
        .options(
            joinedload(Medicine.manufacturer),
            joinedload(Medicine.dosage_form),
            selectinload(Medicine.ingredients),
        )
        .where(Medicine.id == medicine_id)
    )


def _active_link(session: Session, document_id: UUID, medicine_id: int):
    return session.scalar(
        select(RagDocumentMedicineLink).where(
            RagDocumentMedicineLink.document_id == document_id,
            RagDocumentMedicineLink.medicine_id == medicine_id,
            RagDocumentMedicineLink.link_status.in_(("pending_review", "approved")),
        )
    )


def _link(session: Session, document_id: UUID, link_id: UUID) -> RagDocumentMedicineLink:
    link = session.scalar(
        select(RagDocumentMedicineLink)
        .options(
            joinedload(RagDocumentMedicineLink.medicine).joinedload(Medicine.manufacturer),
            joinedload(RagDocumentMedicineLink.medicine).joinedload(Medicine.dosage_form),
            joinedload(RagDocumentMedicineLink.medicine).selectinload(Medicine.ingredients),
        )
        .where(RagDocumentMedicineLink.id == link_id)
    )
    if link is None or link.document_id != document_id:
        raise LookupError(f"Medicine link {link_id} not found for this document")
    return link


def _rollup(session: Session, document: RagDocument) -> None:
    approved = session.scalars(
        select(RagDocumentMedicineLink.link_type).where(
            RagDocumentMedicineLink.document_id == document.id,
            RagDocumentMedicineLink.link_status == "approved",
        )
    ).all()
    types = set(approved)
    if "product_level" in types:
        document.link_status = "product_level"
    elif "composition_group" in types:
        document.link_status = "composition_group"
    elif "ingredient_level" in types:
        document.link_status = "ingredient_level"
    else:
        document.link_status = "unlinked"

    medicine_ids = sorted(set(session.scalars(
        select(RagDocumentMedicineLink.medicine_id).where(
            RagDocumentMedicineLink.document_id == document.id,
            RagDocumentMedicineLink.link_status == "approved",
        )
    ).all()))
    document.linked_medicine_ids = medicine_ids or None


def propose_link(session: Session, document_id: UUID, *, medicine_id: int,
                 link_type: str, actor: Actor,
                 reason: str) -> RagDocumentMedicineLink:
    document = _document(session, document_id)
    reviewer = _require_text(actor.identifier, "reviewer_identifier")
    reason_text = _require_text(reason, "reason")
    if link_type not in LINK_TYPES:
        raise MedicineLinkError(f"link_type must be one of {', '.join(LINK_TYPES)}")
    medicine = _load_medicine(session, medicine_id)
    if medicine is None:
        raise LookupError(f"Medicine {medicine_id} not found")
    if _active_link(session, document.id, medicine_id) is not None:
        raise MedicineLinkError(
            "An active link already exists for this document and medicine"
        )

    allowed, basis, reasons = validate_link(document, medicine, link_type)
    if not allowed:
        raise MedicineLinkError("Link rejected: " + ", ".join(reasons))

    link = RagDocumentMedicineLink(
        document_id=document.id,
        medicine_id=medicine.id,
        link_type=link_type,
        match_basis=basis,
        link_status="pending_review",
        reviewed_by=reviewer,
        review_reason=reason_text,
    )
    session.add(link)
    session.flush()
    record_audit(
        session, document,
        actor=actor, review_action="medicine_link_added",
        previous_status=document.link_status, new_status="pending_review",
        review_reason=reason_text,
        metadata={"link_id": str(link.id), "link_type": link_type,
                  "medicine_id": medicine.id, "decision": "proposed"},
    )
    session.commit()
    session.refresh(link)
    return link


def decide_link(session: Session, document_id: UUID, link_id: UUID, *,
                decision: str, actor: Actor,
                reason: str) -> RagDocumentMedicineLink:
    """Approve, reject or revoke one link and audit the decision."""
    reviewer = _require_text(actor.identifier, "reviewer_identifier")
    reason_text = _require_text(reason, "reason")
    if decision not in ("approve", "reject", "revoke"):
        raise MedicineLinkError("decision must be approve, reject or revoke")
    link = _link(session, document_id, link_id)
    document = session.get(RagDocument, document_id)
    previous_rollup = document.link_status

    if decision == "approve":
        if link.link_status != "pending_review":
            raise MedicineLinkError(
                f"Cannot approve a link with status {link.link_status!r}"
            )
        link.link_status = "approved"
        action, audit_decision = "medicine_link_added", "approved"
    elif decision == "reject":
        if link.link_status != "pending_review":
            raise MedicineLinkError(
                f"Cannot reject a link with status {link.link_status!r}"
            )
        link.link_status = "rejected"
        action, audit_decision = "medicine_link_rejected", "rejected"
    else:
        if link.link_status != "approved":
            raise MedicineLinkError(
                f"Cannot revoke a link with status {link.link_status!r}"
            )
        link.link_status = "revoked"
        action, audit_decision = "medicine_link_removed", "revoked"

    link.reviewed_by = reviewer
    link.review_reason = reason_text
    _rollup(session, document)
    record_audit(
        session, document,
        actor=actor, review_action=action,
        previous_status=previous_rollup, new_status=document.link_status,
        review_reason=reason_text,
        metadata={"link_id": str(link.id), "link_type": link.link_type,
                  "medicine_id": link.medicine_id, "decision": audit_decision},
    )
    session.commit()
    session.refresh(link)
    return link


def list_links(session: Session, document_id: UUID) -> tuple[RagDocument, list[RagDocumentMedicineLink]]:
    document = _document(session, document_id)
    links = list(session.scalars(
        select(RagDocumentMedicineLink)
        .options(
            joinedload(RagDocumentMedicineLink.medicine).joinedload(Medicine.manufacturer),
            joinedload(RagDocumentMedicineLink.medicine).joinedload(Medicine.dosage_form),
            joinedload(RagDocumentMedicineLink.medicine).selectinload(Medicine.ingredients),
        )
        .where(RagDocumentMedicineLink.document_id == document.id)
        .order_by(RagDocumentMedicineLink.created_at, RagDocumentMedicineLink.id)
    ))
    return document, links


def approved_links_with_medicine(
    session: Session, document_id: UUID
) -> list[RagDocumentMedicineLink]:
    """Only human-approved links, with medicine data eagerly loaded.

    Pending, rejected and revoked links are never returned: chunk metadata
    must never present them as verified evidence.
    """
    return list(session.scalars(
        select(RagDocumentMedicineLink)
        .options(
            joinedload(RagDocumentMedicineLink.medicine).joinedload(Medicine.manufacturer),
            joinedload(RagDocumentMedicineLink.medicine).joinedload(Medicine.dosage_form),
            joinedload(RagDocumentMedicineLink.medicine).selectinload(Medicine.ingredients),
        )
        .where(
            RagDocumentMedicineLink.document_id == document_id,
            RagDocumentMedicineLink.link_status == "approved",
        )
        .order_by(RagDocumentMedicineLink.created_at, RagDocumentMedicineLink.id)
    ))


def medicine_candidates(session: Session, *, q: str | None = None, page: int = 1,
                        page_size: int = 20) -> tuple[list[dict], int]:
    """Candidate discovery for reviewers; link validation stays strict."""
    return search_medicines(session, q=q, page=page, page_size=page_size)
