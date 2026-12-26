"""Citation verification and deterministic claim-support validation.

The LLM may only cite context labels (S1, S2, ...). This service resolves each
label against the exact retrieval evidence, re-checks document eligibility at
validation time, verifies page references against stored chunk provenance and
drops claims that are unsupported or unsafe.

A lexical support score is a guard against unsupported text, not proof of
medical correctness. No second LLM is treated as proof.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.models.rag_document_chunk import RagDocumentChunk
from app.services.rag_chunk_validation_service import retrieval_readiness
from app.services.rag_context_service import ContextItem, EvidenceContext

RAG_CLAIM_SUPPORT_THRESHOLD = float(
    os.getenv("RAG_CLAIM_SUPPORT_THRESHOLD", "0.3")
)

ANSWER_STATUSES = (
    "answered", "partially_answered", "insufficient_evidence",
    "conflicting_evidence",
)

_STOPWORDS = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
    "has", "have", "had", "not", "but", "you", "your", "can", "may", "will",
    "should", "would", "could", "about", "into", "than", "then", "they", "them",
    "their", "there", "these", "those", "which", "when", "where", "what", "who",
    "how", "why", "all", "any", "each", "per", "day", "daily", "use", "used",
    "using", "also", "been", "being", "does", "did", "its", "it", "is", "of",
    "to", "in", "on", "by", "as", "at", "or", "an", "a",
}
_WORD_RE = re.compile(r"[a-z0-9]+")
_NUMBER_PAIR_RE = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(mg|mcg|\u00b5g|ug|g|ml|mL|%|IU)?",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(not|never|no|cannot|can't|do not|don't|avoid|without)\b", re.IGNORECASE
)
_SUBSTITUTE_RE = re.compile(
    r"\b(replace|substitute|swap|switch|interchangeable|equivalent)\b",
    re.IGNORECASE,
)
_SUBSTITUTE_RECOMMENDATION_RE = re.compile(
    r"\b(can|should|may|safe|recommend|instead)\b", re.IGNORECASE
)
_DOSE_CHANGE_RE = re.compile(
    r"\b(increase|decrease|double|halve|stop|start|change|skip|reduce)\b"
    r".{0,40}\b(dose|dosage|medication|medicine|tablet|capsule|prescription)\b",
    re.IGNORECASE,
)
_TREATMENT_RE = re.compile(
    r"\b(you should take|i recommend|take this for|will cure|treats your|"
    r"you need to take)\b",
    re.IGNORECASE,
)


class GeneratedClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    citation_ids: list[str] = Field(default_factory=list, max_length=10)


class GeneratedAnswerPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=8000)
    status: str
    confidence: str
    claims: list[GeneratedClaim] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    insufficient_evidence: bool = False


@dataclass
class CitationValidationResult:
    claims: list[dict] = field(default_factory=list)
    rejected_claims: list[dict] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


def _dedupe(values) -> list:
    return list(dict.fromkeys(value for value in values if value))


def parse_generated_answer(text: str) -> GeneratedAnswerPayload:
    """Strict JSON parsing; Markdown fences are tolerated, extra keys are not."""
    from app.services.rag_llm_provider import LlmRequestError

    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise LlmRequestError("LLM did not return a JSON object")
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise LlmRequestError("LLM returned malformed JSON") from exc
    try:
        payload = GeneratedAnswerPayload.model_validate(data)
    except ValidationError as exc:
        raise LlmRequestError(
            "LLM response did not match the answer schema"
        ) from exc
    if payload.status not in ANSWER_STATUSES:
        raise LlmRequestError("LLM returned an unknown answer status")
    if payload.confidence not in ("high", "medium", "low"):
        raise LlmRequestError("LLM returned an unknown confidence label")
    return payload


def _tokens(text: str) -> set[str]:
    return {
        word for word in _WORD_RE.findall(str(text or "").lower())
        if len(word) > 2 and word not in _STOPWORDS
    }


def _number_pairs(text: str) -> set[tuple[str, str]]:
    """Exact (value, unit) pairs; never converts units or decimals."""
    pairs = set()
    for value, unit in _NUMBER_PAIR_RE.findall(str(text or "")):
        pairs.add((value.lower(), (unit or "").lower()))
    return pairs


def _best_matching_sentence(claim_tokens: set[str],
                            evidence_texts: list[str]) -> str | None:
    """Sentence with maximal token overlap with the claim (first wins ties)."""
    if not claim_tokens:
        return None
    best: str | None = None
    best_overlap = -1.0
    for text in evidence_texts:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(text or "")):
            sentence = sentence.strip()
            if not sentence:
                continue
            overlap = len(claim_tokens & _tokens(sentence)) / len(claim_tokens)
            if overlap > best_overlap:
                best, best_overlap = sentence, overlap
    return best


def claim_support_reasons(
    claim: str, evidence_texts: list[str], threshold: float | None = None,
) -> list[str]:
    if not evidence_texts:
        return ["no_cited_evidence"]
    threshold = (
        RAG_CLAIM_SUPPORT_THRESHOLD if threshold is None else threshold
    )
    claim_tokens = _tokens(claim)
    evidence_tokens: set[str] = set()
    evidence_numbers: set[tuple[str, str]] = set()
    best_text = ""
    best_overlap = -1.0
    for text in evidence_texts:
        tokens = _tokens(text)
        evidence_tokens |= tokens
        evidence_numbers |= _number_pairs(text)
        overlap = (
            len(claim_tokens & tokens) / len(claim_tokens)
            if claim_tokens else 1.0
        )
        if overlap > best_overlap:
            best_overlap, best_text = overlap, text

    reasons: list[str] = []
    overlap = (
        len(claim_tokens & evidence_tokens) / len(claim_tokens)
        if claim_tokens else 1.0
    )
    if overlap < threshold:
        reasons.append("low_lexical_support")
    # Negation flips meaning even when almost every word matches. Compare
    # against the best-matching evidence SENTENCE, not the whole chunk: a
    # chunk may contain unrelated negations (warnings) elsewhere that must
    # not reject an otherwise supported positive claim (Step 4H.3D defect).
    best_sentence = _best_matching_sentence(claim_tokens, evidence_texts)
    negation_basis = best_sentence if best_sentence is not None else best_text
    if bool(_NEGATION_RE.search(claim)) != bool(_NEGATION_RE.search(negation_basis)):
        reasons.append("negation_mismatch")
    for value, unit in _number_pairs(claim):
        if unit:
            supported = (value, unit) in evidence_numbers
        else:
            supported = any(ev_value == value for ev_value, _ in evidence_numbers)
        if not supported:
            reasons.append("unsupported_numeric_value")
            break
    return reasons


def claim_safety_violation(text: str) -> str | None:
    """Deterministic guard for statements that exceed the information-only role."""
    text = str(text or "")
    if _NEGATION_RE.search(text):
        return None
    if _SUBSTITUTE_RE.search(text) and _SUBSTITUTE_RECOMMENDATION_RE.search(text):
        return "safety_substitution_recommendation"
    if _DOSE_CHANGE_RE.search(text):
        return "safety_dosage_change_recommendation"
    if _TREATMENT_RE.search(text):
        return "safety_treatment_recommendation"
    return None


def _verify_item(session: Session, item: ContextItem,
                 readiness_cache: dict) -> list[str]:
    reasons: list[str] = []
    if item.document_id not in readiness_cache:
        readiness = retrieval_readiness(session, UUID(item.document_id))
        readiness_cache[item.document_id] = bool(
            readiness and readiness["retrieval_ready"]
        )
    if not readiness_cache[item.document_id]:
        reasons.append("cited_document_ineligible")

    chunk = session.get(RagDocumentChunk, UUID(item.chunk_id))
    if chunk is None:
        reasons.append("cited_chunk_missing")
        return reasons
    if str(chunk.document_id) != item.document_id:
        reasons.append("cited_chunk_document_mismatch")
    if not chunk.is_active:
        reasons.append("cited_chunk_inactive")
    stored = chunk.page_references or (
        [{"page_id": str(chunk.page_id), "page_number": chunk.page_number}]
        if chunk.page_id else []
    )
    stored_pages = sorted(
        reference["page_number"] for reference in stored
        if isinstance(reference, dict)
        and isinstance(reference.get("page_number"), int)
    )
    if sorted(item.page_numbers) != stored_pages:
        reasons.append("page_reference_mismatch")
    return _dedupe(reasons)


def verify_citation_reference(
    session: Session, citation: dict, context: EvidenceContext,
    readiness_cache: dict | None = None,
) -> list[str]:
    """Validate one server-shaped citation against the generation context."""
    readiness_cache = {} if readiness_cache is None else readiness_cache
    item = context.item(str(citation.get("citation_id")))
    if item is None:
        return ["citation_not_in_context"]
    reasons = _verify_item(session, item, readiness_cache)
    if citation.get("document_id") and str(citation["document_id"]) != item.document_id:
        reasons.append("citation_document_mismatch")
    if citation.get("chunk_id") and str(citation["chunk_id"]) != item.chunk_id:
        reasons.append("citation_chunk_mismatch")
    if citation.get("pages") is not None and sorted(
        citation["pages"]
    ) != sorted(item.page_numbers):
        reasons.append("citation_page_mismatch")
    return _dedupe(reasons)


def verify_and_filter(
    session: Session, payload: GeneratedAnswerPayload, context: EvidenceContext,
    *, support_threshold: float | None = None,
) -> CitationValidationResult:
    """Resolve claim citation labels and drop unsupported or unsafe claims."""
    result = CitationValidationResult(limitations=list(payload.limitations))
    readiness_cache: dict[str, bool] = {}
    citations_by_id: dict[str, dict] = {}

    for claim in payload.claims:
        reasons: list[str] = []
        if not claim.citation_ids:
            reasons.append("claim_without_citation")
        resolved: list[ContextItem] = []
        for label in _dedupe(claim.citation_ids):
            item = context.item(label)
            if item is None:
                reasons.append("citation_not_in_context")
                continue
            item_reasons = _verify_item(session, item, readiness_cache)
            reasons.extend(item_reasons)
            resolved.append(item)

        if not reasons:
            reasons.extend(claim_support_reasons(
                claim.text, [item.text for item in resolved], support_threshold,
            ))
        safety = claim_safety_violation(claim.text)
        if safety:
            reasons.append(safety)

        reasons = _dedupe(reasons)
        if reasons:
            result.rejected_claims.append({
                "text": claim.text, "reasons": reasons,
            })
            result.reasons.extend(reasons)
            continue

        citations = []
        for item in resolved:
            citation = citations_by_id.get(item.citation_id)
            if citation is None:
                citation = {
                    "citation_id": item.citation_id,
                    "document_id": item.document_id,
                    "chunk_id": item.chunk_id,
                    "document_title": item.document_title,
                    "source_name": item.source_name,
                    "pages": item.page_numbers,
                    "page_references": item.page_references,
                    "section": item.section,
                    "section_type": item.section_type,
                    "evidence_scopes": item.evidence_scopes,
                }
                citations_by_id[item.citation_id] = citation
            citations.append(citation)
        result.claims.append({"text": claim.text, "citations": citations})

    result.citations = list(citations_by_id.values())
    result.reasons = _dedupe(result.reasons)
    if result.rejected_claims:
        result.limitations.append(
            f"{len(result.rejected_claims)} generated claim(s) were removed "
            "because they were unsupported or outside the information-only scope."
        )
    return result
