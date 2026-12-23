"""HTTP routes for embedding administration and hybrid evidence retrieval.

Authentication is mandatory. Retrieval follows the read-only role rules;
embedding generation, validation and failed-job replay require the admin role.
Actor identity always comes from the JWT.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import admin_access, read_access
from app.database.connection import get_db
from app.models.user import User
from app.schemas.rag_retrieval_schema import (
    EmbeddingGenerateRequest,
    EmbeddingGenerateResponse,
    EmbeddingReprocessRequest,
    EmbeddingReprocessResponse,
    EmbeddingStatsResponse,
    EmbeddingStatusResponse,
    EmbeddingValidateRequest,
    EmbeddingValidateResponse,
    RetrievalRequest,
    RetrievalResponse,
)
from app.services import rag_embedding_service, rag_retrieval_service
from app.services.auth_service import actor_for
from app.services.embedding_provider import (
    EmbeddingError,
    EmbeddingUnavailableError,
)

router = APIRouter(prefix="/api/v1/rag", tags=["rag-retrieval"])


def _run(operation):
    try:
        return operation()
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EmbeddingUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except EmbeddingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --------------------------------------------------------------------- retrieval


@router.post("/retrieve", response_model=RetrievalResponse)
def retrieve_evidence(payload: RetrievalRequest,
                      db: Session = Depends(get_db),
                      user: User = Depends(read_access)) -> RetrievalResponse:
    filters = rag_retrieval_service.RetrievalFilters(
        document_id=payload.document_id,
        medicine_id=payload.medicine_id,
        ingredient_id=payload.ingredient_id,
        manufacturer=payload.manufacturer,
        dosage_form=payload.dosage_form,
        document_type=payload.document_type,
        jurisdiction=payload.jurisdiction,
        evidence_scope=payload.evidence_scope,
        document_status=payload.document_status,
    )
    result = _run(lambda: rag_retrieval_service.retrieve(
        db, payload.query,
        filters=filters,
        top_k=payload.top_k,
        keyword_k=payload.keyword_candidates,
        vector_k=payload.vector_candidates,
        rrf_k=payload.rrf_k,
        audit_actor=actor_for(user),
    ))
    return RetrievalResponse(**result)


# -------------------------------------------------------------------- embeddings


@router.post("/documents/{document_id}/embeddings/generate",
             response_model=EmbeddingGenerateResponse)
def generate_embeddings(document_id: UUID, payload: EmbeddingGenerateRequest,
                        db: Session = Depends(get_db),
                        user: User = Depends(admin_access)) -> EmbeddingGenerateResponse:
    result = _run(lambda: rag_embedding_service.generate_document_embeddings(
        db, document_id,
        actor=actor_for(user), reason=payload.reason, force=payload.force,
    ))
    return EmbeddingGenerateResponse(**result)


@router.get("/documents/{document_id}/embeddings/status",
            response_model=EmbeddingStatusResponse)
def get_embedding_status(document_id: UUID, db: Session = Depends(get_db),
                         user: User = Depends(read_access)) -> EmbeddingStatusResponse:
    return EmbeddingStatusResponse(**_run(
        lambda: rag_embedding_service.embedding_status(db, document_id)
    ))


@router.post("/documents/{document_id}/embeddings/validate",
             response_model=EmbeddingValidateResponse)
def validate_embeddings(document_id: UUID, payload: EmbeddingValidateRequest,
                        db: Session = Depends(get_db),
                        user: User = Depends(admin_access)) -> EmbeddingValidateResponse:
    return EmbeddingValidateResponse(**_run(
        lambda: rag_embedding_service.validate_document_embeddings(
            db, document_id, actor=actor_for(user), reason=payload.reason,
        )
    ))


@router.get("/admin/embeddings/stats", response_model=EmbeddingStatsResponse)
def get_embedding_stats(db: Session = Depends(get_db),
                        user: User = Depends(read_access)) -> EmbeddingStatsResponse:
    return EmbeddingStatsResponse(**_run(
        lambda: rag_embedding_service.embedding_stats(db)
    ))


@router.post("/admin/embeddings/reprocess-failed",
             response_model=EmbeddingReprocessResponse)
def reprocess_failed_embeddings(payload: EmbeddingReprocessRequest,
                                db: Session = Depends(get_db),
                                user: User = Depends(admin_access),
                                ) -> EmbeddingReprocessResponse:
    return EmbeddingReprocessResponse(**_run(
        lambda: rag_embedding_service.reprocess_failed_embeddings(
            db, actor=actor_for(user), reason=payload.reason, limit=payload.limit,
        )
    ))
