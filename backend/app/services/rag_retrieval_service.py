"""Hybrid keyword + vector retrieval over eligible RAG chunks.

Deterministic medicine search and substitute matching are untouched: this
service is a separate evidence-retrieval layer.

Keyword search uses PostgreSQL full text (with a trigram/ILIKE fallback).
Vector search uses exact cosine over active, model-scoped embeddings because
this PostgreSQL server has no pgvector extension. Candidates are fused with
Reciprocal Rank Fusion, and every result's document is revalidated for
retrieval readiness at query time - a revoked or expired licence excludes its
chunks even if a vector still exists.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from uuid import UUID

import numpy as np
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models.ingredient import Ingredient
from app.models.rag_chunk_embedding import RagChunkEmbedding
from app.models.rag_document import RagDocument
from app.models.rag_document_chunk import RagDocumentChunk
from app.services.auth_service import Actor, record_admin_event
from app.services.embedding_provider import (
    EmbeddingError,
    embedding_configuration,
    get_embedding_provider,
)
from app.services.rag_chunk_validation_service import retrieval_readiness

RETRIEVAL_KEYWORD_CANDIDATES = int(os.getenv("RETRIEVAL_KEYWORD_CANDIDATES", "20"))
RETRIEVAL_VECTOR_CANDIDATES = int(os.getenv("RETRIEVAL_VECTOR_CANDIDATES", "20"))
RETRIEVAL_DEFAULT_TOP_K = int(os.getenv("RETRIEVAL_DEFAULT_TOP_K", "5"))
RETRIEVAL_MAX_TOP_K = int(os.getenv("RETRIEVAL_MAX_TOP_K", "50"))
RETRIEVAL_RRF_K = int(os.getenv("RETRIEVAL_RRF_K", "60"))
RETRIEVAL_KEYWORD_WEIGHT = float(os.getenv("RETRIEVAL_KEYWORD_WEIGHT", "1.0"))
RETRIEVAL_VECTOR_WEIGHT = float(os.getenv("RETRIEVAL_VECTOR_WEIGHT", "1.0"))
RETRIEVAL_MIN_SIMILARITY = float(os.getenv("RETRIEVAL_MIN_SIMILARITY", "0.0"))
RETRIEVAL_VECTOR_SCAN_LIMIT = int(os.getenv("RETRIEVAL_VECTOR_SCAN_LIMIT", "5000"))
MAX_QUERY_LENGTH = 500

EVIDENCE_SCOPES = (
    "general", "product_specific", "composition_group", "ingredient_level",
)


class RetrievalError(ValueError):
    """Invalid query, filters or configuration."""


@dataclass(frozen=True)
class RetrievalFilters:
    document_id: UUID | None = None
    medicine_id: int | None = None
    ingredient_id: int | None = None
    manufacturer: str | None = None
    dosage_form: str | None = None
    document_type: str | None = None
    jurisdiction: str | None = None
    evidence_scope: str | None = None
    document_status: str | None = None

    def as_dict(self) -> dict:
        return {
            key: (str(value) if isinstance(value, UUID) else value)
            for key, value in self.__dict__.items() if value is not None
        }


def _cheap_governance_conditions() -> list:
    """SQL prefilter; full readiness is rechecked per candidate document."""
    today = date.today()
    return [
        RagDocument.verification_status == "approved",
        RagDocument.licence_status == "approved",
        or_(RagDocument.licence_expires_at.is_(None),
            RagDocument.licence_expires_at >= today),
        RagDocument.source_verification_status == "verified",
    ]


def _filter_conditions(session: Session, filters: RetrievalFilters) -> list:
    conditions: list = []
    if filters.document_id is not None:
        conditions.append(RagDocument.id == filters.document_id)
    if filters.document_type:
        conditions.append(RagDocument.document_type == filters.document_type)
    if filters.jurisdiction:
        conditions.append(RagDocument.jurisdiction.ilike(f"%{filters.jurisdiction}%"))
    if filters.document_status:
        conditions.append(RagDocument.verification_status == filters.document_status)
    if filters.evidence_scope:
        if filters.evidence_scope not in EVIDENCE_SCOPES:
            raise RetrievalError(
                f"evidence_scope must be one of {', '.join(EVIDENCE_SCOPES)}"
            )
        conditions.append(RagDocumentChunk.medicine_metadata.contains(
            {"evidence_scopes": [filters.evidence_scope]}
        ))
    if filters.medicine_id is not None:
        conditions.append(RagDocumentChunk.medicine_metadata["links"].contains(
            [{"medicine_id": filters.medicine_id}]
        ))
    if filters.ingredient_id is not None:
        ingredient = session.get(Ingredient, filters.ingredient_id)
        if ingredient is None:
            raise LookupError(f"Ingredient {filters.ingredient_id} not found")
        conditions.append(RagDocumentChunk.medicine_metadata["links"].contains(
            [{"ingredients": [{"name": ingredient.name}]}]
        ))
    if filters.manufacturer:
        conditions.append(RagDocumentChunk.medicine_metadata["links"].contains(
            [{"manufacturer": filters.manufacturer}]
        ))
    if filters.dosage_form:
        conditions.append(RagDocumentChunk.medicine_metadata["links"].contains(
            [{"dosage_form": filters.dosage_form}]
        ))
    return conditions


def _keyword_candidates(
    session: Session, query: str, filters: list, limit: int,
) -> list[tuple[UUID, float]]:
    if limit <= 0:
        return []
    tsquery = func.plainto_tsquery("english", query)
    tsvector = func.to_tsvector("english", RagDocumentChunk.chunk_text)
    rank = func.ts_rank_cd(tsvector, tsquery)
    rows = session.execute(
        select(RagDocumentChunk.id, rank.label("score"))
        .join(RagDocument, RagDocumentChunk.document_id == RagDocument.id)
        .where(
            RagDocumentChunk.is_active.is_(True),
            tsvector.op("@@")(tsquery),
            *_cheap_governance_conditions(),
            *filters,
        )
        .order_by(rank.desc(), RagDocumentChunk.id)
        .limit(limit)
    ).all()
    if rows:
        return [(row[0], float(row[1])) for row in rows]

    # Fallback for short or punctuation-heavy queries that full text misses.
    escaped = (
        query.strip()[:100]
        .replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    rows = session.execute(
        select(RagDocumentChunk.id)
        .join(RagDocument, RagDocumentChunk.document_id == RagDocument.id)
        .where(
            RagDocumentChunk.is_active.is_(True),
            *_cheap_governance_conditions(),
            *filters,
            RagDocumentChunk.chunk_text.ilike(f"%{escaped}%", escape="\\"),
        )
        .order_by(RagDocumentChunk.chunk_index)
        .limit(limit)
    ).all()
    return [(row[0], 0.0) for row in rows]


def _cosine(left: np.ndarray, right: np.ndarray) -> float:
    if left.shape != right.shape:
        return 0.0
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    return float(np.dot(left, right) / denominator) if denominator else 0.0


def _vector_candidates(
    session: Session, query: str, filters: list, limit: int, provider,
) -> tuple[list[tuple[UUID, float]], dict]:
    info = {"scanned": 0, "below_threshold": 0, "model_name": None,
            "model_version": None, "dimension": None}
    if limit <= 0:
        return [], info
    config = embedding_configuration(provider)
    info.update(
        model_name=config["model_name"], model_version=config["model_version"],
        dimension=config["dimension"],
    )
    query_vector = np.asarray(provider.encode([query])[0], dtype=np.float64)
    if query_vector.shape != (config["dimension"],):
        raise EmbeddingError(
            f"Query embedding has dimension {query_vector.shape[0]}, expected "
            f"{config['dimension']}"
        )

    rows = session.execute(
        select(RagChunkEmbedding.chunk_id, RagChunkEmbedding.embedding)
        .join(RagDocumentChunk, RagChunkEmbedding.chunk_id == RagDocumentChunk.id)
        .join(RagDocument, RagChunkEmbedding.document_id == RagDocument.id)
        .where(
            RagChunkEmbedding.is_active.is_(True),
            RagChunkEmbedding.model_name == config["model_name"],
            RagChunkEmbedding.model_version == config["model_version"],
            RagChunkEmbedding.dimension == config["dimension"],
            RagDocumentChunk.is_active.is_(True),
            RagChunkEmbedding.generation_fingerprint
            == RagDocumentChunk.generation_fingerprint,
            *_cheap_governance_conditions(),
            *filters,
        )
        .limit(max(1, RETRIEVAL_VECTOR_SCAN_LIMIT))
    ).all()
    info["scanned"] = len(rows)

    scored: list[tuple[UUID, float]] = []
    for chunk_id, vector in rows:
        try:
            values = np.asarray(vector, dtype=np.float64)
        except (TypeError, ValueError):
            continue
        score = _cosine(query_vector, values)
        if RETRIEVAL_MIN_SIMILARITY > 0 and score < RETRIEVAL_MIN_SIMILARITY:
            info["below_threshold"] += 1
            continue
        scored.append((chunk_id, score))
    scored.sort(key=lambda item: (-item[1], str(item[0])))
    return scored[:limit], info


def _rrf_fuse(
    keyword: list[tuple[UUID, float]],
    vector: list[tuple[UUID, float]],
    rrf_k: int,
) -> dict[UUID, dict]:
    fused: dict[UUID, dict] = {}
    for method, items, weight in (
        ("keyword", keyword, RETRIEVAL_KEYWORD_WEIGHT),
        ("vector", vector, RETRIEVAL_VECTOR_WEIGHT),
    ):
        for rank, (chunk_id, score) in enumerate(items, 1):
            entry = fused.setdefault(chunk_id, {
                "chunk_id": chunk_id,
                "hybrid_score": 0.0,
                "methods": [],
                "keyword_rank": None,
                "keyword_score": None,
                "vector_rank": None,
                "vector_score": None,
            })
            entry["hybrid_score"] += weight / (rrf_k + rank)
            entry["methods"].append(method)
            if method == "keyword":
                entry["keyword_rank"] = rank
                entry["keyword_score"] = score
            else:
                entry["vector_rank"] = rank
                entry["vector_score"] = score
    return fused


def _eligibility_cache(session: Session, document_ids: set[UUID]) -> dict[UUID, dict]:
    cache: dict[UUID, dict] = {}
    for document_id in document_ids:
        readiness = retrieval_readiness(session, document_id)
        cache[document_id] = {
            "retrieval_ready": bool(readiness and readiness["retrieval_ready"]),
            "state": readiness["state"] if readiness else None,
            "blocking_reasons": readiness["blocking_reasons"] if readiness else [],
        }
    return cache


def retrieve(
    session: Session,
    query: str,
    *,
    filters: RetrievalFilters | None = None,
    top_k: int | None = None,
    keyword_k: int | None = None,
    vector_k: int | None = None,
    rrf_k: int | None = None,
    provider=None,
    audit_actor: Actor | None = None,
) -> dict:
    """Run keyword, vector and fused retrieval with eligibility rechecks."""
    query = str(query or "").strip()
    if not query:
        raise RetrievalError("query is required")
    if len(query) > MAX_QUERY_LENGTH:
        raise RetrievalError(
            f"query must be at most {MAX_QUERY_LENGTH} characters"
        )
    filters = filters or RetrievalFilters()
    top_k = RETRIEVAL_DEFAULT_TOP_K if top_k is None else int(top_k)
    if not 1 <= top_k <= RETRIEVAL_MAX_TOP_K:
        raise RetrievalError(f"top_k must be between 1 and {RETRIEVAL_MAX_TOP_K}")
    keyword_k = RETRIEVAL_KEYWORD_CANDIDATES if keyword_k is None else int(keyword_k)
    vector_k = RETRIEVAL_VECTOR_CANDIDATES if vector_k is None else int(vector_k)
    rrf_k = RETRIEVAL_RRF_K if rrf_k is None else int(rrf_k)
    if keyword_k < 0 or vector_k < 0:
        raise RetrievalError("candidate counts cannot be negative")
    if keyword_k == 0 and vector_k == 0:
        raise RetrievalError("at least one retrieval method must be enabled")
    if rrf_k < 1:
        raise RetrievalError("rrf_k must be positive")

    filter_conditions = _filter_conditions(session, filters)
    warnings: list[str] = []
    keyword = _keyword_candidates(session, query, filter_conditions, keyword_k)

    vector: list[tuple[UUID, float]] = []
    vector_info = {"scanned": 0, "below_threshold": 0}
    if vector_k:
        try:
            provider = provider or get_embedding_provider()
            vector, vector_info = _vector_candidates(
                session, query, filter_conditions, vector_k, provider,
            )
        except EmbeddingError as exc:
            warnings.append(f"vector_retrieval_unavailable:{exc}")

    fused = _rrf_fuse(keyword, vector, rrf_k)
    ordered = sorted(
        fused.values(),
        key=lambda item: (-item["hybrid_score"], str(item["chunk_id"])),
    )

    chunks = {
        chunk.id: chunk for chunk in session.scalars(
            select(RagDocumentChunk)
            .options(joinedload(RagDocumentChunk.document))
            .where(RagDocumentChunk.id.in_(
                [item["chunk_id"] for item in ordered] or [None]
            ))
        )
    }
    eligibility = _eligibility_cache(
        session, {chunk.document_id for chunk in chunks.values()}
    )

    results = []
    filtered_ineligible = 0
    for item in ordered:
        if len(results) >= top_k:
            break
        chunk = chunks.get(item["chunk_id"])
        if chunk is None:
            continue
        document_state = eligibility.get(chunk.document_id, {})
        if not document_state.get("retrieval_ready"):
            filtered_ineligible += 1
            continue
        document = chunk.document
        metadata = chunk.medicine_metadata or {}
        page_references = chunk.page_references or [{
            "page_id": str(chunk.page_id), "page_number": chunk.page_number,
        }]
        methods = item["methods"]
        results.append({
            "rank": len(results) + 1,
            "chunk_id": str(chunk.id),
            "document_id": str(document.id),
            "document_title": document.document_title or document.original_filename,
            "source_name": document.source_name,
            "jurisdiction": document.jurisdiction,
            "document_type": document.document_type,
            "page_references": page_references,
            "page_numbers": [reference["page_number"] for reference in page_references],
            "section": chunk.section,
            "section_type": chunk.section_type,
            "section_hierarchy": chunk.section_hierarchy or [],
            "chunk_version": chunk.chunk_version,
            "chunk_text": chunk.chunk_text,
            "evidence_scopes": metadata.get("evidence_scopes") or ["general"],
            "medicine_associations": metadata.get("links") or [],
            "retrieval_method": (
                "hybrid" if len(set(methods)) > 1 else methods[0]
            ),
            "keyword_rank": item["keyword_rank"],
            "keyword_score": item["keyword_score"],
            "vector_rank": item["vector_rank"],
            "vector_similarity": item["vector_score"],
            "hybrid_score": round(item["hybrid_score"], 8),
            "eligibility": document_state,
        })

    counts = {
        "keyword_candidates": len(keyword),
        "vector_candidates": len(vector),
        "vector_scanned": vector_info["scanned"],
        "merged_candidates": len(fused),
        "duplicates_removed": len(keyword) + len(vector) - len(fused),
        "filtered_ineligible": filtered_ineligible,
        "filtered_below_threshold": vector_info["below_threshold"],
        "returned": len(results),
    }
    response = {
        "query": query,
        "filters": filters.as_dict(),
        "results": results,
        "counts": counts,
        "config": {
            "keyword_candidates": keyword_k,
            "vector_candidates": vector_k,
            "top_k": top_k,
            "rrf_k": rrf_k,
            "keyword_weight": RETRIEVAL_KEYWORD_WEIGHT,
            "vector_weight": RETRIEVAL_VECTOR_WEIGHT,
            "min_similarity": RETRIEVAL_MIN_SIMILARITY,
        },
        "vector_backend": "postgresql_jsonb_exact_cosine_scan",
        "model_name": vector_info.get("model_name"),
        "model_version": vector_info.get("model_version"),
        "warnings": warnings,
        "retrieval_timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if audit_actor is not None:
        record_admin_event(
            session,
            action="rag_retrieval_performed",
            actor_user_id=audit_actor.user_id,
            actor_email=audit_actor.identifier,
            actor_role=audit_actor.role,
            metadata={
                # The query itself is not stored: hash only.
                "query_hash": hashlib.sha256(query.encode("utf-8")).hexdigest(),
                "filters": filters.as_dict(),
                "result_count": len(results),
                "document_ids": sorted({item["document_id"] for item in results}),
                "retrieval_methods": {
                    method: sum(1 for item in results if item["retrieval_method"] == method)
                    for method in ("keyword", "vector", "hybrid")
                },
            },
        )
        session.commit()
    return response
