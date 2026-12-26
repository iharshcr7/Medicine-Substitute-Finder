"""Evidence-grounded RAG answer generation.

Pipeline: safety intent classification -> existing hybrid retrieval ->
bounded untrusted context -> provider generation with bounded retries ->
strict structured parsing -> citation/claim verification -> conflict handling.
The LLM never decides eligibility, never touches the database and never sees
documents that retrieval did not already validate.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.models.rag_document import RagDocument
from app.services.auth_service import Actor, record_admin_event
from app.services.rag_citation_service import (
    parse_generated_answer,
    verify_and_filter,
)
from app.services.rag_conflict_service import (
    conflict_limitation,
    detect_evidence_conflicts,
    unaddressed_conflicts,
)
from app.services.rag_context_service import build_context
from app.services.rag_llm_provider import (
    LlmError,
    LlmRateLimitError,
    LlmTimeoutError,
    LlmTransientError,
    get_llm_provider,
    llm_config,
)
from app.services.rag_prompt_service import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_user_prompt,
)
from app.services.rag_retrieval_service import RetrievalFilters, retrieve

MAX_QUERY_LENGTH = 500
DEFAULT_TOP_K = 5
MAX_TOP_K = 50

ANSWER_STATUSES = (
    "answered", "partially_answered", "insufficient_evidence",
    "conflicting_evidence", "generation_unavailable", "generation_failed",
    "refused",
)
RETRYABLE_ERRORS = (LlmRateLimitError, LlmTimeoutError, LlmTransientError)

_DIAGNOSIS_RE = re.compile(
    r"\b(do i have|diagnose|is this (cancer|serious)|what disease)\b", re.IGNORECASE
)
_DOSAGE_CHANGE_RE = re.compile(
    r"\b(increase|decrease|double|halve|stop|start|change|skip|reduce)\b"
    r".{0,40}\b(taking|dose|dosage|medication|medicine|tablet|capsule|prescription)\b",
    re.IGNORECASE,
)
_SUBSTITUTION_RE = re.compile(
    r"(\b(can|should|is it safe to|may)\b.{0,40}"
    r"\b(replace|substitute|swap|switch|interchangeable|equivalent)\b)"
    r"|(\b(substitute|replacement|equivalent)\b.{0,30}\b(for|with)\b)",
    re.IGNORECASE,
)
_TREATMENT_RE = re.compile(
    r"\b(what should i take|should i take|recommend|prescribe|"
    r"give me a treatment|how do i treat|can you treat)\b",
    re.IGNORECASE,
)

_REFUSALS = {
    "diagnosis": (
        "I cannot diagnose a condition. Please consult a doctor or pharmacist."
    ),
    "dosage_change": (
        "I cannot advise changing, starting or stopping a dose or prescription. "
        "Please ask your prescriber or pharmacist."
    ),
    "substitution": (
        "I cannot recommend a substitute medicine or say that two medicines are "
        "equivalent. Use the existing substitute comparison for the catalogue's "
        "deterministic matching, and ask a doctor or pharmacist before changing "
        "medicines."
    ),
    "treatment": (
        "I cannot recommend a treatment or tell you what to take. Please consult "
        "a doctor or pharmacist."
    ),
}


class AnswerError(ValueError):
    """Invalid answer request."""


@dataclass(frozen=True)
class Intent:
    name: str
    restricted: bool


def classify_intent(query: str) -> Intent:
    """Deterministic scope guard; it never makes a medical decision."""
    for name, pattern in (
        ("diagnosis", _DIAGNOSIS_RE),
        ("dosage_change", _DOSAGE_CHANGE_RE),
        ("substitution", _SUBSTITUTION_RE),
        ("treatment", _TREATMENT_RE),
    ):
        if pattern.search(query):
            return Intent(name=name, restricted=True)
    return Intent(name="evidence", restricted=False)


def _query_hash(query: str) -> str:
    return hashlib.sha256(query.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _evidence_date(value) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def external_processing_allowed(
    session: Session, document_ids: list[str],
) -> tuple[bool, list[str]]:
    """External LLM use requires separately reviewed permission, checked now.

    Fail closed: an absent/false claim, a claim that is unreviewed, rejected,
    revoked or expired, an unapproved licence, or incompatible jurisdiction
    all deny processing, regardless of any other permission scope.
    """
    reasons: list[str] = []
    today = date.today()
    for document_id in document_ids:
        document = session.get(RagDocument, UUID(document_id))
        if document is None:
            reasons.append(f"{document_id}: document not found")
            continue
        evidence = document.licence_evidence or {}
        scopes = evidence.get("permission_scopes") or {}
        review = evidence.get("external_processing_review") or {}
        if scopes.get("external_processing") is not True:
            reasons.append(
                f"{document_id}: external LLM processing is not explicitly permitted"
            )
            continue
        if review.get("status") != "approved":
            reasons.append(
                f"{document_id}: external LLM processing permission is not approved"
            )
            continue
        if document.licence_status != "approved":
            reasons.append(f"{document_id}: licence is not approved")
            continue
        expires = _evidence_date(document.licence_expires_at) or _evidence_date(
            evidence.get("expiration_date")
        )
        if expires is not None and expires < today:
            reasons.append(f"{document_id}: external processing permission expired")
            continue
        evidence_jurisdiction = str(evidence.get("jurisdiction") or "").lower()
        document_jurisdiction = str(document.jurisdiction or "").lower()
        if evidence_jurisdiction and document_jurisdiction and not (
            evidence_jurisdiction in document_jurisdiction
            or document_jurisdiction in evidence_jurisdiction
        ):
            reasons.append(
                f"{document_id}: licence jurisdiction incompatible with document"
            )
    return not reasons, reasons


def generate_with_retries(provider, *, system: str, prompt: str,
                          max_output_tokens: int, temperature: float,
                          timeout: float, retries: int,
                          sleep=None):
    sleep = sleep or time.sleep
    attempt = 0
    while True:
        try:
            return provider.generate(
                system=system, prompt=prompt,
                max_output_tokens=max_output_tokens,
                temperature=temperature, timeout=timeout,
            )
        except RETRYABLE_ERRORS:
            if attempt >= retries:
                raise
            sleep(min(0.5 * (2 ** attempt), 4.0))
            attempt += 1


def _evidence_items(context) -> list[dict]:
    return [{
        "citation_id": item.citation_id,
        "chunk_id": item.chunk_id,
        "document_id": item.document_id,
        "document_title": item.document_title,
        "source_name": item.source_name,
        "page_references": item.page_references,
        "page_numbers": item.page_numbers,
        "section": item.section,
        "section_type": item.section_type,
        "section_hierarchy": item.section_hierarchy,
        "evidence_scopes": item.evidence_scopes,
        "medicine_associations": item.medicine_associations,
        "text": item.text,
    } for item in context.items]


def _page_references(context) -> list[dict]:
    seen: set[tuple] = set()
    references: list[dict] = []
    for item in context.items:
        for reference in item.page_references:
            key = (reference.get("page_id"), reference.get("page_number"))
            if isinstance(reference, dict) and key not in seen:
                seen.add(key)
                references.append(reference)
    return references


def _cited_page_references(citations: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    references: list[dict] = []
    for citation in citations:
        for reference in citation.get("page_references") or []:
            key = (reference.get("page_id"), reference.get("page_number"))
            if key not in seen:
                seen.add(key)
                references.append(reference)
    return references


def _base_response(query: str, *, status: str, answer: str,
                   confidence: str | None = None,
                   limitations: list[str] | None = None) -> dict:
    return {
        "request_id": str(uuid4()),
        "query": query,
        "status": status,
        "confidence": confidence,
        "answer": answer,
        "claims": [],
        "citations": [],
        "source_document_titles": [],
        "page_references": [],
        "evidence_scopes": [],
        "limitations": list(limitations or []),
        "insufficient_evidence": status == "insufficient_evidence",
        "conflicts": [],
        "rejected_claims": [],
        "evidence": [],
        "retrieval": {},
        "generation": {
            "provider": None, "model": None, "prompt_version": PROMPT_VERSION,
            "usage": None, "attempted": False, "available": False,
        },
        "retrieval_timestamp": None,
        "answer_timestamp": _now(),
    }


def _audit(session: Session, actor: Actor, events: list[tuple[str, dict]]) -> None:
    for action, metadata in events:
        record_admin_event(
            session, action=action,
            actor_user_id=actor.user_id, actor_email=actor.identifier,
            actor_role=actor.role, metadata=metadata,
        )


def answer_question(
    session: Session,
    query: str,
    *,
    actor: Actor,
    filters: RetrievalFilters | None = None,
    top_k: int | None = None,
    provider=None,
    sleep=None,
) -> dict:
    """Generate a grounded answer; failures preserve retrieved evidence."""
    query = str(query or "").strip()
    if not query:
        raise AnswerError("query is required")
    if len(query) > MAX_QUERY_LENGTH:
        raise AnswerError(
            f"query must be at most {MAX_QUERY_LENGTH} characters"
        )
    if not str(actor.identifier or "").strip():
        raise AnswerError("authenticated actor is required")
    filters = filters or RetrievalFilters()
    top_k = min(max(int(top_k or DEFAULT_TOP_K), 1), MAX_TOP_K)
    query_hash = _query_hash(query)

    intent = classify_intent(query)
    if intent.restricted:
        response = _base_response(
            query, status="refused", answer=_REFUSALS[intent.name],
            limitations=[
                "This system explains documented pharmaceutical information only; "
                "it does not diagnose, prescribe, change doses or choose substitutes."
            ],
        )
        _audit(session, actor, [(
            "rag_answer_requested",
            {"query_hash": query_hash, "intent": intent.name,
             "status": response["status"], "top_k": top_k},
        ), (
            "rag_answer_refused",
            {"query_hash": query_hash, "intent": intent.name},
        )])
        session.commit()
        return response

    retrieval = retrieve(
        session, query, filters=filters, top_k=top_k, audit_actor=None,
    )
    context = build_context(retrieval["results"])
    base_audit = {
        "query_hash": query_hash,
        "filters": filters.as_dict(),
        "top_k": top_k,
        "retrieved": len(retrieval["results"]),
    }

    if not context.items:
        response = _base_response(
            query, status="insufficient_evidence",
            answer="The available evidence does not answer this question.",
            limitations=context.limitations + [
                "No eligible retrieved evidence was available."
            ],
        )
        response["retrieval"] = {
            "counts": retrieval["counts"], "config": retrieval["config"],
            "warnings": retrieval["warnings"],
        }
        response["retrieval_timestamp"] = retrieval["retrieval_timestamp"]
        _audit(session, actor, [(
            "rag_answer_requested", {**base_audit, "status": response["status"]},
        ), (
            "rag_retrieval_completed",
            {**base_audit, "counts": retrieval["counts"]},
        )])
        session.commit()
        return response

    provider = provider or get_llm_provider()
    config = llm_config()
    response = _base_response(query, status="answered", answer="")
    response["retrieval"] = {
        "counts": retrieval["counts"], "config": retrieval["config"],
        "warnings": retrieval["warnings"],
    }
    response["retrieval_timestamp"] = retrieval["retrieval_timestamp"]
    response["evidence"] = _evidence_items(context)
    response["page_references"] = _page_references(context)
    response["evidence_scopes"] = context.scope_summary
    response["generation"].update({
        "provider": getattr(provider, "name", None),
        "model": getattr(provider, "model", None) or config.model,
    })

    if not provider.available():
        response.update({
            "status": "generation_unavailable",
            "answer": (
                "Answer generation is unavailable. Retrieved evidence is "
                "preserved below for review."
            ),
            "limitations": context.limitations + [
                "LLM generation is disabled or not configured."
            ],
            "insufficient_evidence": True,
        })
        _audit(session, actor, [(
            "rag_answer_requested", {**base_audit, "status": response["status"]},
        ), (
            "rag_retrieval_completed", {**base_audit, "counts": retrieval["counts"]},
        )])
        session.commit()
        return response

    if getattr(provider, "is_external", True):
        allowed, permission_reasons = external_processing_allowed(
            session, context.document_ids,
        )
        if not allowed:
            response.update({
                "status": "generation_unavailable",
                "answer": (
                    "External LLM processing is not permitted by the licence of "
                    "the retrieved document(s), so no text was sent. Retrieved "
                    "evidence is preserved below."
                ),
                "limitations": context.limitations + [
                    "External processing was blocked: " + "; ".join(permission_reasons)
                ],
                "insufficient_evidence": True,
            })
            _audit(session, actor, [(
                "rag_answer_requested",
                {**base_audit, "status": response["status"]},
            ), (
                "rag_external_processing_blocked",
                {**base_audit, "reasons": permission_reasons,
                 "provider": response["generation"]["provider"]},
            )])
            session.commit()
            return response

    prompt = build_user_prompt(query, context.text, context.limitations)
    _audit(session, actor, [(
        "rag_answer_requested", {**base_audit, "status": "generating"},
    ), (
        "rag_retrieval_completed", {**base_audit, "counts": retrieval["counts"]},
    ), (
        "rag_generation_started",
        {**base_audit, "provider": response["generation"]["provider"],
         "model": response["generation"]["model"],
         "prompt_version": PROMPT_VERSION},
    )])

    try:
        llm_response = generate_with_retries(
            provider,
            system=SYSTEM_PROMPT,
            prompt=prompt,
            max_output_tokens=config.max_output_tokens,
            temperature=config.temperature,
            timeout=config.timeout,
            retries=config.max_retries,
            sleep=sleep,
        )
        response["generation"].update({
            "attempted": True,
            "usage": llm_response.usage,
            "model": llm_response.model,
        })
        payload = parse_generated_answer(llm_response.text)
    except LlmError as exc:
        response.update({
            "status": "generation_failed",
            "answer": (
                "Answer generation failed. Retrieved evidence is preserved "
                "below for review."
            ),
            "limitations": context.limitations + [
                "The language model response could not be used."
            ],
            "insufficient_evidence": True,
        })
        _audit(session, actor, [(
            "rag_generation_failed",
            {**base_audit, "error_type": type(exc).__name__,
             "provider": response["generation"]["provider"],
             "model": response["generation"]["model"]},
        )])
        session.commit()
        return response

    validation = verify_and_filter(session, payload, context)
    conflicts = detect_evidence_conflicts(context.items)
    unaddressed = unaddressed_conflicts(conflicts, validation.claims)

    limitations = list(dict.fromkeys(
        list(payload.limitations) + context.limitations + validation.limitations
    ))
    for conflict in conflicts:
        limitations.append(conflict_limitation(conflict))

    status = payload.status
    if validation.rejected_claims:
        status = (
            "partially_answered" if validation.claims else "insufficient_evidence"
        )
    if conflicts:
        status = "conflicting_evidence"

    answer_text = payload.answer
    if validation.rejected_claims:
        if validation.claims:
            # The prose may contain removed claims; return only supported claims.
            answer_text = " ".join(claim["text"] for claim in validation.claims)
        else:
            answer_text = (
                "The available evidence did not support the generated statements. "
                "Review the cited sources or rephrase the question."
            )
    elif not validation.claims and status in ("answered", "partially_answered"):
        # Prose without any verifiable claim is not presented as an answer.
        status = "insufficient_evidence"
        answer_text = (
            "The available evidence did not support a verifiable answer. "
            "Review the retrieved sources or rephrase the question."
        )

    if filters.medicine_id is not None and "product_specific" not in context.scope_summary:
        limitations.append(
            "Only general, composition-group or ingredient-level evidence was "
            "available; it is not product-specific evidence for the requested medicine."
        )
        if status == "answered":
            status = "partially_answered"

    confidence = payload.confidence
    if validation.rejected_claims or conflicts:
        confidence = "low"
    if status == "insufficient_evidence":
        confidence = "low"

    response.update({
        "status": status,
        "confidence": confidence,
        "answer": answer_text,
        "claims": validation.claims,
        "citations": validation.citations,
        "source_document_titles": sorted({
            citation["document_title"] for citation in validation.citations
        }),
        "page_references": _cited_page_references(validation.citations),
        "limitations": list(dict.fromkeys(limitations)),
        "insufficient_evidence": status == "insufficient_evidence"
        or payload.insufficient_evidence,
        "conflicts": [conflict.as_dict() for conflict in conflicts],
        "rejected_claims": validation.rejected_claims,
    })

    events: list[tuple[str, dict]] = [(
        "rag_generation_completed",
        {**base_audit, "status": status,
         "claims": len(validation.claims),
         "rejected_claims": len(validation.rejected_claims),
         "citations": len(validation.citations),
         "conflicts": len(conflicts),
         "unaddressed_conflicts": len(unaddressed),
         "provider": response["generation"]["provider"],
         "model": response["generation"]["model"]},
    )]
    if validation.rejected_claims:
        events.append((
            "rag_unsupported_claim_rejected",
            {**base_audit, "rejected": len(validation.rejected_claims),
             "reasons": validation.reasons},
        ))
        events.append((
            "rag_citation_validation_failed",
            {**base_audit, "reasons": validation.reasons},
        ))
    _audit(session, actor, events)
    session.commit()
    return response
