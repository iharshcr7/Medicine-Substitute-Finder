"""HTTP route for evidence-grounded RAG answers.

Authentication is mandatory; the actor comes from the JWT. The endpoint never
exposes provider keys, stack traces or storage paths.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.dependencies import read_access
from app.database.connection import get_db
from app.models.user import User
from app.schemas.rag_answer_schema import RagAnswerRequest, RagAnswerResponse
from app.services import rag_answer_service
from app.services.auth_service import actor_for
from app.services.rag_retrieval_service import RetrievalFilters

router = APIRouter(prefix="/api/v1/rag", tags=["rag-answer"])


def _run(operation):
    try:
        return operation()
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/answer", response_model=RagAnswerResponse)
def answer_question(payload: RagAnswerRequest,
                    db: Session = Depends(get_db),
                    user: User = Depends(read_access)) -> RagAnswerResponse:
    filters = RetrievalFilters(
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
    result = _run(lambda: rag_answer_service.answer_question(
        db, payload.query,
        actor=actor_for(user), filters=filters, top_k=payload.top_k,
    ))
    return RagAnswerResponse(**result)
