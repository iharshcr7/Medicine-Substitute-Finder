"""HTTP routes for the RAG document registry.

Documents are registered as unverified and unlinked. Licensing and medicine
linking are explicit future review steps; upload never sets them.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import read_access, write_access
from app.database.connection import get_db
from app.models.rag_document import RagDocument
from app.models.rag_document_page import RagDocumentPage
from app.models.user import User
from app.schemas.rag_document_schema import (
    ExtractionSummary,
    RagDocumentDetailOut,
    RagDocumentListResponse,
    RagDocumentOut,
    RagDocumentPageListResponse,
    RagDocumentPageOut,
    RagDocumentStatsResponse,
    RagDocumentUploadResponse,
)
from app.services import rag_eligibility_service
from app.services.document_storage_service import (
    DocumentStorageError,
    DocumentStorageService,
    DocumentTooLargeError,
    InvalidPdfError,
)
from app.services.pdf_extraction_service import (
    PdfExtractionService,
    persist_extraction,
    validate_pdf_bytes,
)

router = APIRouter(prefix="/api/v1/rag/documents", tags=["rag-documents"])


def _extraction_summary(session: Session, document: RagDocument) -> dict:
    counts = dict(session.execute(
        select(RagDocumentPage.extraction_status, func.count())
        .where(RagDocumentPage.document_id == document.id)
        .group_by(RagDocumentPage.extraction_status)
    ).all())
    return {
        "pages_extracted": counts.get("completed", 0),
        "pages_ocr_required": counts.get("ocr_required", 0),
        "pages_failed": counts.get("failed", 0),
    }


def _summary_model(session: Session, document: RagDocument) -> ExtractionSummary:
    return ExtractionSummary(**_extraction_summary(session, document))


@router.post("", response_model=RagDocumentUploadResponse, status_code=201)
def upload_document(
    response: Response,
    file: UploadFile = File(...),
    source_name: str | None = Form(None),
    source_url: str | None = Form(None),
    source_category: str | None = Form(None),
    document_title: str | None = Form(None),
    country: str | None = Form(None),
    jurisdiction: str | None = Form(None),
    manufacturer: str | None = Form(None),
    brand_name: str | None = Form(None),
    source_id: str | None = Form(None),
    language: str | None = Form(None),
    publication_date: date | None = Form(None),
    revision_date: date | None = Form(None),
    active_ingredients: str | None = Form(
        None, description="JSON list of ingredient names or objects with "
                          "name/strength_value/strength_unit/denominator fields"
    ),
    strength: str | None = Form(None),
    dosage_form: str | None = Form(None),
    document_type: str | None = Form(None),
    licence_information: str | None = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(write_access),
) -> RagDocumentUploadResponse:
    content = file.file.read()
    if not validate_pdf_bytes(content):
        raise HTTPException(status_code=400, detail="Uploaded file is not a readable PDF")

    parsed_ingredients = None
    if active_ingredients:
        try:
            parsed_ingredients = json.loads(active_ingredients)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400, detail="active_ingredients must be valid JSON"
            ) from exc
        if not isinstance(parsed_ingredients, list):
            raise HTTPException(
                status_code=400, detail="active_ingredients must be a JSON list"
            )

    storage = DocumentStorageService()
    try:
        stored = storage.store_pdf(content, file.filename)
    except DocumentTooLargeError as exc:
        raise HTTPException(
            status_code=413, detail="Document exceeds the maximum allowed size"
        ) from exc
    except InvalidPdfError as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a PDF") from exc
    except DocumentStorageError as exc:
        raise HTTPException(
            status_code=400, detail="Document could not be stored safely"
        ) from exc

    existing = db.scalar(
        select(RagDocument).where(RagDocument.document_hash == stored.document_hash)
    )
    if existing is not None:
        response.status_code = 200
        return RagDocumentUploadResponse(
            duplicate=True,
            document=RagDocumentOut.model_validate(existing),
            extraction_summary=_summary_model(db, existing),
        )

    document = RagDocument(
        document_hash=stored.document_hash,
        original_filename=DocumentStorageService.safe_original_filename(file.filename),
        storage_path=str(stored.path),
        file_type="pdf",
        file_size_bytes=stored.file_size_bytes,
        retrieval_date=datetime.now(timezone.utc),
        source_name=source_name,
        source_url=source_url,
        source_category=source_category,
        document_title=document_title,
        country=country,
        jurisdiction=jurisdiction,
        manufacturer=manufacturer,
        brand_name=brand_name,
        source_id=source_id,
        language=language,
        publication_date=publication_date,
        revision_date=revision_date,
        active_ingredients=parsed_ingredients,
        strength=strength,
        dosage_form=dosage_form,
        document_type=document_type,
        licence_information=licence_information,
    )
    db.add(document)
    db.flush()

    result = PdfExtractionService().extract(stored.path)
    persist_extraction(db, document, result)
    db.commit()
    db.refresh(document)

    return RagDocumentUploadResponse(
        duplicate=False,
        document=RagDocumentOut.model_validate(document),
        extraction_summary=_summary_model(db, document),
    )


@router.get("", response_model=RagDocumentListResponse)
def list_documents(
    extraction_status: str | None = Query(None),
    verification_status: str | None = Query(None),
    link_status: str | None = Query(None),
    country: str | None = Query(None),
    source_category: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(read_access),
) -> RagDocumentListResponse:
    conditions = []
    if extraction_status:
        conditions.append(RagDocument.extraction_status == extraction_status)
    if verification_status:
        conditions.append(RagDocument.verification_status == verification_status)
    if link_status:
        conditions.append(RagDocument.link_status == link_status)
    if country:
        conditions.append(RagDocument.country == country)
    if source_category:
        conditions.append(RagDocument.source_category == source_category)

    total = db.scalar(
        select(func.count()).select_from(RagDocument).where(*conditions)
    ) or 0
    rows = db.scalars(
        select(RagDocument)
        .where(*conditions)
        .order_by(RagDocument.created_at.desc(), RagDocument.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return RagDocumentListResponse(
        items=[RagDocumentOut.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/stats", response_model=RagDocumentStatsResponse)
def get_document_stats(db: Session = Depends(get_db),
                       user: User = Depends(read_access)) -> RagDocumentStatsResponse:
    return RagDocumentStatsResponse(**rag_eligibility_service.document_stats(db))


@router.get("/{document_id}", response_model=RagDocumentDetailOut)
def get_document(
    document_id: UUID, db: Session = Depends(get_db),
    user: User = Depends(read_access),
) -> RagDocumentDetailOut:
    document = db.get(RagDocument, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return RagDocumentDetailOut(
        **RagDocumentOut.model_validate(document).model_dump(),
        error_message=document.error_message,
        extraction_summary=_summary_model(db, document),
    )


@router.get("/{document_id}/pages", response_model=RagDocumentPageListResponse)
def list_document_pages(
    document_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(read_access),
) -> RagDocumentPageListResponse:
    if db.get(RagDocument, document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    total = db.scalar(
        select(func.count()).select_from(RagDocumentPage)
        .where(RagDocumentPage.document_id == document_id)
    ) or 0
    rows = db.scalars(
        select(RagDocumentPage)
        .where(RagDocumentPage.document_id == document_id)
        .order_by(RagDocumentPage.page_number)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return RagDocumentPageListResponse(
        items=[RagDocumentPageOut.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=math.ceil(total / page_size) if total else 0,
    )
