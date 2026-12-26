"""HTTP routes for RAG review, licensing, linking, chunking and eligibility.

All routes require an authenticated account. Actor identity is derived from the
bearer token, never from the request body.
"""

from __future__ import annotations

import math
from uuid import UUID

from fastapi import (
    APIRouter, Depends, File, Form, HTTPException, Query, UploadFile,
)
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.dependencies import (
    admin_access,
    read_access,
    write_access,
)
from app.database.connection import get_db
from app.models.rag_document import RagDocument
from app.models.user import User
from app.schemas.rag_document_schema import RagDocumentOut
from app.schemas.rag_review_schema import (
    ApproveRequest,
    ChunkGenerateRequest,
    ChunkGenerateResponse,
    ChunkListResponse,
    ChunkOut,
    ChunkValidationOut,
    ChunkValidationRequest,
    ChunkVersionListResponse,
    EligibilityResponse,
    ExternalProcessingReviewRequest,
    LicensingReviewRequest,
    LicenceEvidenceRequest,
    DocumentReadinessOut,
    MedicineCandidateListResponse,
    MedicineLinkActionRequest,
    MedicineLinkCreateRequest,
    MedicineLinkListResponse,
    MedicineLinkOut,
    LinkedMedicineOut,
    MetadataUpdateRequest,
    RetrievalReadinessOut,
    ReviewActionRequest,
    ReviewOut,
    ReviewStateResponse,
    SourceEvidenceRequest,
    SourceUrlCheckOut,
    SourceUrlCheckRequest,
    SourceVerificationRequest,
)
from app.services import (
    rag_chunk_validation_service,
    rag_chunking_service,
    rag_eligibility_service,
    rag_medicine_linking_service,
    rag_review_service,
)
from app.services.auth_service import actor_for

router = APIRouter(prefix="/api/v1/rag/documents", tags=["rag-review"])


def _run(operation):
    """Map service errors to HTTP: missing rows 404, rule violations 400."""
    try:
        return operation()
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _state(db: Session, document_id: UUID) -> ReviewStateResponse:
    document, reviews = _run(
        lambda: rag_review_service.review_history(db, document_id)
    )
    return ReviewStateResponse(
        document=RagDocumentOut.model_validate(document),
        verification_status=document.verification_status,
        licence_status=document.licence_status,
        source_verification_status=document.source_verification_status,
        link_status=document.link_status,
        reviews=[
            ReviewOut(
                id=review.id,
                reviewer_identifier=review.reviewer_identifier,
                actor_user_id=review.actor_user_id,
                actor_role=review.actor_role,
                review_action=review.review_action,
                previous_status=review.previous_status,
                new_status=review.new_status,
                review_reason=review.review_reason,
                reviewed_at=review.reviewed_at,
                metadata=review.review_metadata,
            )
            for review in reviews
        ],
    )


def _link_out(link) -> MedicineLinkOut:
    return MedicineLinkOut(
        id=link.id,
        document_id=link.document_id,
        medicine=LinkedMedicineOut(
            id=link.medicine.id,
            source_product_id=link.medicine.source_product_id,
            brand_name=link.medicine.brand_name,
            generic_name=link.medicine.generic_name,
            manufacturer=link.medicine.manufacturer.company_name,
            dosage_form=link.medicine.dosage_form.name,
            pack_size=link.medicine.pack_size,
            ingredients=[
                {
                    "name": ingredient.name,
                    "strength_value": ingredient.strength_value,
                    "strength_unit": ingredient.strength_unit,
                    "denominator_value": ingredient.denominator_value,
                    "denominator_unit": ingredient.denominator_unit,
                }
                for ingredient in link.medicine.ingredients
            ],
        ),
        link_type=link.link_type,
        match_basis=link.match_basis,
        link_status=link.link_status,
        reviewed_by=link.reviewed_by,
        review_reason=link.review_reason,
        created_at=link.created_at,
        updated_at=link.updated_at,
    )


# --------------------------------------------------------------------------- review


@router.get("/{document_id}/review", response_model=ReviewStateResponse)
def get_review(document_id: UUID, db: Session = Depends(get_db),
               user: User = Depends(read_access)) -> ReviewStateResponse:
    return _state(db, document_id)


@router.post("/{document_id}/review/submit", response_model=ReviewStateResponse)
def submit_review(document_id: UUID, payload: ReviewActionRequest,
                  db: Session = Depends(get_db),
                  user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.submit_for_review(
        db, document_id, actor=actor_for(user), reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/review/approve", response_model=ReviewStateResponse)
def approve_review(document_id: UUID, payload: ApproveRequest,
                   db: Session = Depends(get_db),
                   user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.approve_document(
        db, document_id,
        actor=actor_for(user),
        reason=payload.reason,
        extraction_limitations_acknowledged=payload.extraction_limitations_acknowledged,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/review/reject", response_model=ReviewStateResponse)
def reject_review(document_id: UUID, payload: ReviewActionRequest,
                  db: Session = Depends(get_db),
                  user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.reject_document(
        db, document_id, actor=actor_for(user), reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/review/request-changes", response_model=ReviewStateResponse)
def request_changes(document_id: UUID, payload: ReviewActionRequest,
                    db: Session = Depends(get_db),
                    user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.request_changes(
        db, document_id, actor=actor_for(user), reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/review/revoke", response_model=ReviewStateResponse)
def revoke_review(document_id: UUID, payload: ReviewActionRequest,
                  db: Session = Depends(get_db),
                  user: User = Depends(admin_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.revoke_document(
        db, document_id, actor=actor_for(user), reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/licensing-review", response_model=ReviewStateResponse)
def licensing_review(document_id: UUID, payload: LicensingReviewRequest,
                     db: Session = Depends(get_db),
                     user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.review_licensing(
        db, document_id,
        licence_status=payload.licence_status,
        evidence_reference=payload.evidence_reference,
        actor=actor_for(user),
        reason=payload.reason,
        source_url=payload.source_url,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/external-processing-review", response_model=ReviewStateResponse)
def external_processing_review(document_id: UUID, payload: ExternalProcessingReviewRequest,
                               db: Session = Depends(get_db),
                               user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.review_external_processing(
        db, document_id,
        decision=payload.decision,
        actor=actor_for(user),
        reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/source-verification", response_model=ReviewStateResponse)
def source_verification(document_id: UUID, payload: SourceVerificationRequest,
                        db: Session = Depends(get_db),
                        user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.verify_source(
        db, document_id,
        source_authentic=payload.source_authentic,
        source_category=payload.source_category,
        country=payload.country,
        jurisdiction=payload.jurisdiction,
        classification=payload.classification,
        actor=actor_for(user),
        reason=payload.reason,
    ))
    return _state(db, document_id)


@router.patch("/{document_id}/metadata", response_model=RagDocumentOut)
def update_metadata(document_id: UUID, payload: MetadataUpdateRequest,
                    db: Session = Depends(get_db),
                    user: User = Depends(write_access)) -> RagDocumentOut:
    updates = payload.model_dump(exclude_unset=True, exclude={"reason"})
    document = _run(lambda: rag_review_service.update_document_metadata(
        db, document_id, updates, actor=actor_for(user), reason=payload.reason,
    ))
    return RagDocumentOut.model_validate(document)


@router.post("/{document_id}/source-evidence", response_model=ReviewStateResponse)
def submit_source_evidence(document_id: UUID, payload: SourceEvidenceRequest,
                           db: Session = Depends(get_db),
                           user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.submit_source_evidence(
        db, document_id,
        official_source_url=payload.official_source_url,
        publisher=payload.publisher,
        source_document_reference=payload.source_document_reference,
        publication_information=payload.publication_information,
        evidence_notes=payload.evidence_notes,
        actor=actor_for(user),
        reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/licence-evidence", response_model=ReviewStateResponse)
def submit_licence_evidence(document_id: UUID, payload: LicenceEvidenceRequest,
                            db: Session = Depends(get_db),
                            user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.submit_licence_evidence(
        db, document_id,
        licence_name=payload.licence_name,
        permission_granted_by=payload.permission_granted_by,
        permitted_usage=payload.permitted_usage,
        licence_url=payload.licence_url,
        permission_document_reference=payload.permission_document_reference,
        permission_date=payload.permission_date,
        permission_start_date=payload.permission_start_date,
        commercial_restrictions=payload.commercial_restrictions,
        expiration_date=payload.expiration_date,
        permission_scopes=payload.permission_scopes.model_dump(),
        jurisdiction=payload.jurisdiction,
        permitted_user_groups=payload.permitted_user_groups,
        reviewer_notes=payload.reviewer_notes,
        actor=actor_for(user),
        reason=payload.reason,
    ))
    return _state(db, document_id)


@router.post("/{document_id}/licence-evidence/file", response_model=ReviewStateResponse)
def attach_licence_evidence_file(document_id: UUID,
                                 file: UploadFile = File(...),
                                 reason: str = Form(...),
                                 db: Session = Depends(get_db),
                                 user: User = Depends(write_access)) -> ReviewStateResponse:
    _run(lambda: rag_review_service.attach_licence_evidence_file(
        db, document_id,
        filename=file.filename or "licence-evidence.pdf",
        content=file.file.read(),
        actor=actor_for(user),
        reason=reason,
    ))
    return _state(db, document_id)


@router.get("/{document_id}/licence-evidence/file")
def download_licence_evidence(document_id: UUID, db: Session = Depends(get_db),
                              user: User = Depends(read_access)):
    filename, path = _run(lambda: rag_review_service.licence_evidence_file(db, document_id))
    return FileResponse(path, media_type="application/pdf", filename=filename)


@router.post("/{document_id}/source-url-check", response_model=SourceUrlCheckOut)
def source_url_check(document_id: UUID, payload: SourceUrlCheckRequest,
                     db: Session = Depends(get_db),
                     user: User = Depends(write_access)) -> SourceUrlCheckOut:
    document = _run(lambda: rag_review_service.check_source_url(
        db, document_id, url=payload.url, actor=actor_for(user), reason=payload.reason,
    ))
    return SourceUrlCheckOut(
        document_id=document.id,
        source_verification_status=document.source_verification_status,
        url_check=(document.source_evidence or {}).get("url_check") or {},
    )


@router.get("/{document_id}/readiness", response_model=DocumentReadinessOut)
def get_readiness(document_id: UUID, db: Session = Depends(get_db),
                  user: User = Depends(read_access)) -> DocumentReadinessOut:
    result = rag_eligibility_service.document_readiness(db, document_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentReadinessOut(**result)


@router.post("/{document_id}/validate-readiness", response_model=DocumentReadinessOut)
def validate_readiness(document_id: UUID, payload: ReviewActionRequest,
                       db: Session = Depends(get_db),
                       user: User = Depends(write_access)) -> DocumentReadinessOut:
    result = _run(lambda: rag_review_service.validate_readiness(
        db, document_id, actor=actor_for(user), reason=payload.reason,
    ))
    return DocumentReadinessOut(**result)


# --------------------------------------------------------------------------- links


@router.get("/{document_id}/medicine-links", response_model=MedicineLinkListResponse)
def get_medicine_links(document_id: UUID,
                       db: Session = Depends(get_db),
                       user: User = Depends(read_access)) -> MedicineLinkListResponse:
    document, links = _run(
        lambda: rag_medicine_linking_service.list_links(db, document_id)
    )
    return MedicineLinkListResponse(
        document_id=document.id,
        link_status=document.link_status,
        items=[_link_out(link) for link in links],
    )


@router.get("/{document_id}/medicine-candidates",
            response_model=MedicineCandidateListResponse)
def get_medicine_candidates(
    document_id: UUID,
    q: str | None = Query(None, max_length=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(read_access),
) -> MedicineCandidateListResponse:
    if db.get(RagDocument, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    items, total = rag_medicine_linking_service.medicine_candidates(
        db, q=q, page=page, page_size=page_size
    )
    return MedicineCandidateListResponse(
        items=items, total=total, page=page, page_size=page_size,
        total_pages=math.ceil(total / page_size) if total else 0,
    )


@router.post("/{document_id}/medicine-links", response_model=MedicineLinkOut,
             status_code=201)
def create_medicine_link(document_id: UUID, payload: MedicineLinkCreateRequest,
                         db: Session = Depends(get_db),
                         user: User = Depends(write_access)) -> MedicineLinkOut:
    link = _run(lambda: rag_medicine_linking_service.propose_link(
        db, document_id,
        medicine_id=payload.medicine_id,
        link_type=payload.link_type,
        actor=actor_for(user),
        reason=payload.reason,
    ))
    return _link_out(link)


def _decide_link(document_id: UUID, link_id: UUID, decision: str,
                 payload: MedicineLinkActionRequest, user: User,
                 db: Session) -> MedicineLinkOut:
    link = _run(lambda: rag_medicine_linking_service.decide_link(
        db, document_id, link_id, decision=decision,
        actor=actor_for(user),
        reason=payload.reason,
    ))
    return _link_out(link)


@router.post("/{document_id}/medicine-links/{link_id}/approve",
             response_model=MedicineLinkOut)
def approve_medicine_link(document_id: UUID, link_id: UUID,
                          payload: MedicineLinkActionRequest,
                          db: Session = Depends(get_db),
                          user: User = Depends(write_access)) -> MedicineLinkOut:
    return _decide_link(document_id, link_id, "approve", payload, user, db)


@router.post("/{document_id}/medicine-links/{link_id}/reject",
             response_model=MedicineLinkOut)
def reject_medicine_link(document_id: UUID, link_id: UUID,
                         payload: MedicineLinkActionRequest,
                         db: Session = Depends(get_db),
                         user: User = Depends(write_access)) -> MedicineLinkOut:
    return _decide_link(document_id, link_id, "reject", payload, user, db)


@router.post("/{document_id}/medicine-links/{link_id}/revoke",
             response_model=MedicineLinkOut)
def revoke_medicine_link(document_id: UUID, link_id: UUID,
                         payload: MedicineLinkActionRequest,
                         db: Session = Depends(get_db),
                         user: User = Depends(write_access)) -> MedicineLinkOut:
    return _decide_link(document_id, link_id, "revoke", payload, user, db)


# --------------------------------------------------------------------------- chunks


@router.post("/{document_id}/chunks/generate", response_model=ChunkGenerateResponse)
def generate_chunks(document_id: UUID, payload: ChunkGenerateRequest,
                    db: Session = Depends(get_db),
                    user: User = Depends(write_access)) -> ChunkGenerateResponse:
    result = _run(lambda: rag_chunking_service.generate_chunks(
        db, document_id,
        actor=actor_for(user),
        reason=payload.reason,
        target_tokens=payload.target_tokens,
        overlap_tokens=payload.overlap_tokens,
    ))
    return ChunkGenerateResponse(**result)


@router.get("/{document_id}/chunks", response_model=ChunkListResponse)
def get_chunks(
    document_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    active_only: bool = Query(False),
    chunk_version: int | None = Query(None, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(read_access),
) -> ChunkListResponse:
    _, rows, total = _run(lambda: rag_chunking_service.list_chunks(
        db, document_id, page=page, page_size=page_size,
        active_only=active_only, chunk_version=chunk_version,
    ))
    return ChunkListResponse(
        items=[ChunkOut.model_validate(row) for row in rows],
        total=total, page=page, page_size=page_size,
        total_pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/{document_id}/eligibility", response_model=EligibilityResponse)
def get_eligibility(document_id: UUID, db: Session = Depends(get_db),
                    user: User = Depends(read_access)) -> EligibilityResponse:
    result = rag_eligibility_service.evaluate_document(db, document_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return EligibilityResponse(**result)


@router.get("/{document_id}/chunks/{chunk_id}", response_model=ChunkOut)
def get_chunk(document_id: UUID, chunk_id: UUID, db: Session = Depends(get_db),
              user: User = Depends(read_access)) -> ChunkOut:
    _, chunk = _run(
        lambda: rag_chunking_service.get_chunk(db, document_id, chunk_id)
    )
    return ChunkOut.model_validate(chunk)


@router.get("/{document_id}/chunk-versions", response_model=ChunkVersionListResponse)
def get_chunk_versions(document_id: UUID, db: Session = Depends(get_db),
                       user: User = Depends(read_access)) -> ChunkVersionListResponse:
    document, items = _run(
        lambda: rag_chunking_service.chunk_versions(db, document_id)
    )
    current = next(
        (item["chunk_version"] for item in items if item["is_current"]), None
    )
    return ChunkVersionListResponse(
        document_id=document.id, current_version=current, items=items,
    )


@router.post("/{document_id}/validate-chunks", response_model=ChunkValidationOut)
def validate_chunks(document_id: UUID, payload: ChunkValidationRequest,
                    db: Session = Depends(get_db),
                    user: User = Depends(write_access)) -> ChunkValidationOut:
    result = _run(lambda: rag_chunk_validation_service.validate_document_chunks(
        db, document_id, actor=actor_for(user), reason=payload.reason,
    ))
    return ChunkValidationOut(**result)


@router.get("/{document_id}/retrieval-readiness", response_model=RetrievalReadinessOut)
def get_retrieval_readiness(document_id: UUID, db: Session = Depends(get_db),
                            user: User = Depends(read_access)) -> RetrievalReadinessOut:
    result = rag_chunk_validation_service.retrieval_readiness(db, document_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return RetrievalReadinessOut(**result)
