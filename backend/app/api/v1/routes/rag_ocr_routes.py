"""HTTP routes for OCR processing, review and page previews.

Authentication is mandatory. Processing and review require admin/reviewer;
reads follow the existing read-only rules. Actor identity comes from the JWT.
No route exposes a filesystem path or the original PDF.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.dependencies import read_access, write_access
from app.database.connection import get_db
from app.models.user import User
from app.schemas.rag_ocr_schema import (
    OcrPageDetailResponse,
    OcrProcessRequest,
    OcrProcessResponse,
    OcrReprocessRequest,
    OcrReviewRequest,
    OcrStatusResponse,
)
from app.services import ocr_service
from app.services.auth_service import actor_for
from app.services.ocr_engine import OcrUnavailableError

router = APIRouter(prefix="/api/v1/rag/documents", tags=["rag-ocr"])


def _run(operation):
    try:
        return operation()
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OcrUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{document_id}/ocr/process", response_model=OcrProcessResponse)
def process_ocr(document_id: UUID, payload: OcrProcessRequest,
                db: Session = Depends(get_db),
                user: User = Depends(write_access)) -> OcrProcessResponse:
    result = _run(lambda: ocr_service.process_document_ocr(
        db, document_id,
        actor=actor_for(user),
        reason=payload.reason,
        page_ids=payload.page_ids,
        force=payload.force,
    ))
    return OcrProcessResponse(**result)


@router.get("/{document_id}/ocr/status", response_model=OcrStatusResponse)
def get_ocr_status(
    document_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(read_access),
) -> OcrStatusResponse:
    return OcrStatusResponse(**_run(lambda: ocr_service.ocr_status(
        db, document_id, page=page, page_size=page_size,
    )))


@router.get("/{document_id}/pages/{page_id}/ocr", response_model=OcrPageDetailResponse)
def get_page_ocr(document_id: UUID, page_id: UUID,
                 db: Session = Depends(get_db),
                 user: User = Depends(read_access)) -> OcrPageDetailResponse:
    return OcrPageDetailResponse(**_run(
        lambda: ocr_service.page_ocr_detail(db, document_id, page_id)
    ))


@router.post(
    "/{document_id}/pages/{page_id}/ocr/reprocess", response_model=OcrProcessResponse
)
def reprocess_page_ocr(document_id: UUID, page_id: UUID,
                       payload: OcrReprocessRequest,
                       db: Session = Depends(get_db),
                       user: User = Depends(write_access)) -> OcrProcessResponse:
    result = _run(lambda: ocr_service.process_document_ocr(
        db, document_id,
        actor=actor_for(user), reason=payload.reason,
        page_ids=[page_id], force=True,
    ))
    return OcrProcessResponse(**result)


@router.patch(
    "/{document_id}/pages/{page_id}/ocr/review", response_model=OcrPageDetailResponse
)
def review_page_ocr(document_id: UUID, page_id: UUID,
                    payload: OcrReviewRequest,
                    db: Session = Depends(get_db),
                    user: User = Depends(write_access)) -> OcrPageDetailResponse:
    return OcrPageDetailResponse(**_run(lambda: ocr_service.review_ocr_page(
        db, document_id, page_id,
        decision=payload.decision,
        actor=actor_for(user),
        reason=payload.reason,
        corrected_text=payload.corrected_text,
        notes=payload.notes,
    )))


@router.get("/{document_id}/pages/{page_id}/preview")
def get_page_preview(document_id: UUID, page_id: UUID,
                     db: Session = Depends(get_db),
                     user: User = Depends(read_access)) -> Response:
    content = _run(
        lambda: ocr_service.page_preview(db, document_id, page_id)
    )
    return Response(
        content=content,
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )
