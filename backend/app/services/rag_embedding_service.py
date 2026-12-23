"""Eligible-chunk embedding generation, validation and status.

Embeddings are only produced for documents that are retrieval-ready at the
moment of generation (governance, licence, scopes, source, chunk integrity and
medicine evidence). Every row is model/version scoped and idempotent: unchanged
chunks are skipped, changed ones supersede the previous active row.

Vectors are stored as JSONB because this PostgreSQL server has no pgvector
extension; retrieval performs an exact cosine scan over bounded candidates.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select, text as sql_text, update
from sqlalchemy.orm import Session

from app.models.rag_chunk_embedding import RagChunkEmbedding
from app.models.rag_document import RagDocument
from app.models.rag_document_chunk import RagDocumentChunk
from app.models.rag_embedding_job import RagEmbeddingJob
from app.services.auth_service import Actor, record_admin_event
from app.services.embedding_provider import (
    EmbeddingDisabledError,
    EmbeddingError,
    EmbeddingUnavailableError,
    configured_batch_size,
    embedding_configuration,
    embedding_enabled,
    get_embedding_provider,
)
from app.services.rag_chunk_validation_service import retrieval_readiness
from app.services.rag_review_service import record_audit

logger = logging.getLogger(__name__)

MAX_REPROCESS_DOCUMENTS = 20


def _require_text(value, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise EmbeddingError(f"{field} is required")
    return text


def _lock_key(document_id: UUID) -> int:
    digest = hashlib.sha256(document_id.bytes).digest()
    value = int.from_bytes(digest[:8], "big", signed=False)
    return value - 2**64 if value >= 2**63 else value


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def chunk_input_hash(
    chunk: RagDocumentChunk, model_name: str, model_version: str, dimension: int,
) -> str:
    """Identity of one chunk's embedding input."""
    return hashlib.sha256(_canonical({
        "content_hash": chunk.content_hash,
        "generation_fingerprint": chunk.generation_fingerprint,
        "chunk_version": chunk.chunk_version,
        "chunk_id": str(chunk.id),
        "model_name": model_name,
        "model_version": model_version,
        "dimension": dimension,
    }).encode("utf-8")).hexdigest()


def _valid_vector(vector, dimension: int) -> bool:
    if not isinstance(vector, list) or len(vector) != dimension:
        return False
    if not all(
        isinstance(value, (int, float)) and math.isfinite(float(value))
        for value in vector
    ):
        return False
    return any(abs(float(value)) > 0 for value in vector)


def _require_retrieval_ready(session: Session, document: RagDocument) -> dict:
    readiness = retrieval_readiness(session, document.id)
    if readiness is None:
        raise LookupError(f"Document {document.id} not found")
    if not readiness["retrieval_ready"]:
        reasons = readiness["blocking_reasons"][:20]
        raise EmbeddingError(
            "Document is not retrieval ready: " + ", ".join(reasons)
        )
    return readiness


def _deactivate_existing(
    session: Session, chunk_id: UUID, model_name: str, model_version: str,
    now: datetime,
) -> int:
    return session.execute(
        update(RagChunkEmbedding)
        .where(
            RagChunkEmbedding.chunk_id == chunk_id,
            RagChunkEmbedding.model_name == model_name,
            RagChunkEmbedding.model_version == model_version,
            RagChunkEmbedding.is_active.is_(True),
        )
        .values(is_active=False, superseded_at=now)
    ).rowcount


def _record_failed_job(
    session: Session, document_id: UUID, *, actor: Actor, reason: str,
    config: dict, error: str,
) -> None:
    """Failure record survives a rolled-back generation transaction."""
    document = session.get(RagDocument, document_id)
    if document is None:
        return
    try:
        session.add(RagEmbeddingJob(
            document_id=document.id,
            status="failed",
            model_name=config.get("model_name"),
            model_version=config.get("model_version"),
            dimension=config.get("dimension"),
            error=error[:500],
            actor_identifier=actor.identifier,
            finished_at=datetime.now(timezone.utc),
        ))
        record_audit(
            session, document,
            actor=actor, review_action="embedding_generation_failed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason,
            metadata={"error": error[:300]},
        )
        session.commit()
    except Exception:  # audit must not mask the original failure
        session.rollback()


def generate_document_embeddings(
    session: Session,
    document_id: UUID,
    *,
    actor: Actor,
    reason: str,
    force: bool = False,
    provider=None,
) -> dict:
    """Embed the active chunk version of a retrieval-ready document."""
    _require_text(actor.identifier, "reviewer_identifier")
    reason_text = _require_text(reason, "reason")
    if not embedding_enabled():
        raise EmbeddingDisabledError("Embedding generation is disabled (EMBEDDING_ENABLED)")

    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    provider = provider or get_embedding_provider()
    config = embedding_configuration(provider)
    if not config["available"]:
        raise EmbeddingUnavailableError(
            f"Embedding provider {config['provider']!r} is not available"
        )
    _require_retrieval_ready(session, document)

    job = RagEmbeddingJob(
        document_id=document.id,
        status="running",
        model_name=config["model_name"],
        model_version=config["model_version"],
        dimension=config["dimension"],
        actor_identifier=actor.identifier,
    )
    session.add(job)
    session.flush()

    try:
        session.execute(
            sql_text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _lock_key(document.id)},
        )
        _require_retrieval_ready(session, document)

        chunks = list(session.scalars(
            select(RagDocumentChunk)
            .where(
                RagDocumentChunk.document_id == document.id,
                RagDocumentChunk.is_active.is_(True),
            )
            .order_by(RagDocumentChunk.chunk_index)
        ))
        if not chunks:
            raise EmbeddingError("Document has no active chunks to embed")

        record_audit(
            session, document,
            actor=actor, review_action="embedding_generation_started",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={
                "model_name": config["model_name"],
                "model_version": config["model_version"],
                "dimension": config["dimension"],
                "chunks": len(chunks),
                "force": force,
            },
        )

        pending: list[tuple[RagDocumentChunk, str, RagChunkEmbedding | None]] = []
        skipped_empty = 0
        for chunk in chunks:
            if not (chunk.chunk_text or "").strip():
                skipped_empty += 1
                continue
            identity = chunk_input_hash(
                chunk, config["model_name"], config["model_version"],
                config["dimension"],
            )
            existing = session.scalar(
                select(RagChunkEmbedding)
                .where(
                    RagChunkEmbedding.chunk_id == chunk.id,
                    RagChunkEmbedding.model_name == config["model_name"],
                    RagChunkEmbedding.model_version == config["model_version"],
                    RagChunkEmbedding.is_active.is_(True),
                )
                .order_by(RagChunkEmbedding.created_at.desc())
                .limit(1)
            )
            if (
                existing is not None and not force
                and existing.input_hash == identity
                and existing.dimension == config["dimension"]
            ):
                continue
            pending.append((chunk, identity, existing))

        vectors: list[list[float]] = []
        batch_size = configured_batch_size()
        for start in range(0, len(pending), batch_size):
            batch = pending[start:start + batch_size]
            try:
                encoded = provider.encode([item[0].chunk_text for item in batch])
            except EmbeddingError as exc:
                job.status = "failed"
                job.error = str(exc)[:500]
                job.chunks_total = len(chunks)
                job.chunks_skipped = len(chunks) - len(pending) + skipped_empty
                job.finished_at = datetime.now(timezone.utc)
                record_audit(
                    session, document,
                    actor=actor, review_action="embedding_generation_failed",
                    previous_status=document.verification_status,
                    new_status=document.verification_status,
                    review_reason=reason_text,
                    metadata={"error": str(exc)[:300],
                              "batch_start": start,
                              "chunks_total": len(chunks)},
                )
                session.commit()
                raise
            if len(encoded) != len(batch):
                raise EmbeddingError("Embedding provider returned a wrong batch size")
            vectors.extend(encoded)

        if len(vectors) != len(pending):
            raise EmbeddingError("Embedding provider returned incomplete vectors")
        for (chunk, _, _), vector in zip(pending, vectors):
            if not _valid_vector(vector, config["dimension"]):
                raise EmbeddingError(
                    f"Invalid embedding for chunk {chunk.id}: expected "
                    f"{config['dimension']} finite values"
                )

        now = datetime.now(timezone.utc)
        for (chunk, identity, existing), vector in zip(pending, vectors):
            if existing is not None:
                existing.is_active = False
                existing.superseded_at = now
            session.add(RagChunkEmbedding(
                chunk_id=chunk.id,
                document_id=document.id,
                model_name=config["model_name"],
                model_version=config["model_version"],
                dimension=config["dimension"],
                embedding=vector,
                input_hash=identity,
                chunk_version=chunk.chunk_version,
                generation_fingerprint=chunk.generation_fingerprint,
                content_hash=chunk.content_hash,
                is_active=True,
            ))

        job.status = "completed"
        job.chunks_total = len(chunks)
        job.chunks_embedded = len(pending)
        job.chunks_skipped = len(chunks) - len(pending) + skipped_empty
        job.chunks_failed = 0
        job.finished_at = now
        record_audit(
            session, document,
            actor=actor, review_action="embedding_generation_completed",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={
                "model_name": config["model_name"],
                "model_version": config["model_version"],
                "dimension": config["dimension"],
                "chunks_total": len(chunks),
                "chunks_embedded": len(pending),
                "chunks_skipped": job.chunks_skipped,
                "skipped_empty": skipped_empty,
            },
        )
        session.commit()
    except Exception as exc:
        if job.status != "failed":
            session.rollback()
            _record_failed_job(
                session, document_id, actor=actor, reason=reason_text,
                config=config, error=f"{type(exc).__name__}: {exc}",
            )
        raise

    logger.info(
        "embeddings generated document=%s model=%s version=%s embedded=%d skipped=%d",
        document.id, config["model_name"], config["model_version"],
        len(pending), job.chunks_skipped,
    )
    return {
        "job_id": str(job.id),
        "document_id": str(document.id),
        "model_name": config["model_name"],
        "model_version": config["model_version"],
        "dimension": config["dimension"],
        "chunks_total": len(chunks),
        "chunks_embedded": len(pending),
        "chunks_skipped": job.chunks_skipped,
        "chunks_failed": 0,
    }


def validate_document_embeddings(
    session: Session, document_id: UUID, *, actor: Actor, reason: str,
) -> dict:
    """Deactivate embeddings that no longer match an active, current chunk."""
    reason_text = _require_text(reason, "reason")
    _require_text(actor.identifier, "reviewer_identifier")
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    config = embedding_configuration()

    chunks = list(session.scalars(
        select(RagDocumentChunk).where(RagDocumentChunk.document_id == document.id)
    ))
    chunk_by_id = {chunk.id: chunk for chunk in chunks}
    current_version = max(
        (chunk.chunk_version for chunk in chunks if chunk.is_active), default=None
    )
    embeddings = list(session.scalars(
        select(RagChunkEmbedding).where(
            RagChunkEmbedding.document_id == document.id,
            RagChunkEmbedding.is_active.is_(True),
        )
    ))

    invalid: list[dict] = []
    now = datetime.now(timezone.utc)
    for embedding in embeddings:
        reasons: list[str] = []
        chunk = chunk_by_id.get(embedding.chunk_id)
        if chunk is None:
            reasons.append("chunk_missing")
        else:
            if not chunk.is_active:
                reasons.append("chunk_inactive")
            if current_version is not None and chunk.chunk_version != current_version:
                reasons.append("chunk_version_superseded")
            if embedding.generation_fingerprint != chunk.generation_fingerprint:
                reasons.append("chunk_fingerprint_changed")
            if embedding.content_hash != chunk.content_hash:
                reasons.append("chunk_content_changed")
            if embedding.input_hash != chunk_input_hash(
                chunk, config["model_name"], config["model_version"],
                config["dimension"],
            ):
                reasons.append("embedding_input_stale")
        if embedding.model_name != config["model_name"] \
                or embedding.model_version != config["model_version"]:
            reasons.append("model_identity_obsolete")
        if embedding.dimension != config["dimension"]:
            reasons.append("dimension_mismatch")
        if not _valid_vector(embedding.embedding, embedding.dimension):
            reasons.append("invalid_vector")
        if reasons:
            embedding.is_active = False
            embedding.superseded_at = now
            invalid.append({
                "embedding_id": str(embedding.id),
                "chunk_id": str(embedding.chunk_id),
                "reasons": list(dict.fromkeys(reasons)),
            })

    if invalid:
        counts: dict[str, int] = {}
        for item in invalid:
            for reason in item["reasons"]:
                counts[reason] = counts.get(reason, 0) + 1
        record_audit(
            session, document,
            actor=actor, review_action="embedding_invalidated",
            previous_status=document.verification_status,
            new_status=document.verification_status,
            review_reason=reason_text,
            metadata={"invalidated": len(invalid), "reasons": counts},
        )
    session.commit()
    return {
        "document_id": str(document.id),
        "valid": not invalid,
        "checked": len(embeddings),
        "invalidated": len(invalid),
        "details": invalid,
        "model_name": config["model_name"],
        "model_version": config["model_version"],
        "dimension": config["dimension"],
    }


def _embedding_counts(session: Session, document_id: UUID) -> dict[tuple, int]:
    rows = session.execute(
        select(
            RagChunkEmbedding.is_active,
            RagChunkEmbedding.model_name,
            RagChunkEmbedding.model_version,
            func.count(),
        )
        .where(RagChunkEmbedding.document_id == document_id)
        .group_by(
            RagChunkEmbedding.is_active,
            RagChunkEmbedding.model_name,
            RagChunkEmbedding.model_version,
        )
    ).all()
    return {(active, name, version): count for active, name, version, count in rows}


def _job_out(job: RagEmbeddingJob | None) -> dict | None:
    if job is None:
        return None
    return {
        "id": str(job.id),
        "status": job.status,
        "model_name": job.model_name,
        "model_version": job.model_version,
        "dimension": job.dimension,
        "chunks_total": job.chunks_total,
        "chunks_embedded": job.chunks_embedded,
        "chunks_skipped": job.chunks_skipped,
        "chunks_failed": job.chunks_failed,
        "error": job.error,
        "actor_identifier": job.actor_identifier,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def embedding_status(session: Session, document_id: UUID) -> dict:
    document = session.get(RagDocument, document_id)
    if document is None:
        raise LookupError(f"Document {document_id} not found")
    readiness = retrieval_readiness(session, document.id)
    try:
        config = embedding_configuration()
    except EmbeddingError as exc:
        config = {
            "enabled": embedding_enabled(), "provider": None,
            "model_name": None, "model_version": None,
            "dimension": None, "available": False, "error": str(exc),
        }

    active_chunks = session.scalar(
        select(func.count()).select_from(RagDocumentChunk).where(
            RagDocumentChunk.document_id == document.id,
            RagDocumentChunk.is_active.is_(True),
        )
    ) or 0
    counts = _embedding_counts(session, document.id)
    active = sum(count for (is_active, _, _), count in counts.items() if is_active)
    current_model = sum(
        count for (is_active, name, version), count in counts.items()
        if is_active and name == config["model_name"]
        and version == config["model_version"]
    )
    inactive = sum(count for (is_active, _, _), count in counts.items() if not is_active)
    obsolete = max(active - current_model, 0)

    latest_job = session.scalar(
        select(RagEmbeddingJob)
        .where(RagEmbeddingJob.document_id == document.id)
        .order_by(RagEmbeddingJob.started_at.desc(), RagEmbeddingJob.id.desc())
        .limit(1)
    )
    failed_jobs = session.scalar(
        select(func.count()).select_from(RagEmbeddingJob).where(
            RagEmbeddingJob.document_id == document.id,
            RagEmbeddingJob.status == "failed",
        )
    ) or 0
    last_embedding_at = session.scalar(
        select(func.max(RagChunkEmbedding.created_at)).where(
            RagChunkEmbedding.document_id == document.id,
            RagChunkEmbedding.is_active.is_(True),
        )
    )

    ready = bool(readiness and readiness["retrieval_ready"])
    pending = max(active_chunks - current_model, 0) if ready else active_chunks
    return {
        "document_id": str(document.id),
        "readiness_state": readiness["state"] if readiness else None,
        "retrieval_ready": ready,
        "blocking_reasons": readiness["blocking_reasons"] if readiness else [],
        "warnings": readiness["warnings"] if readiness else [],
        "eligible_chunks": active_chunks if ready else 0,
        "embedded_chunks": current_model,
        "pending_embeddings": pending,
        "failed_embeddings": failed_jobs,
        "obsolete_embeddings": obsolete,
        "inactive_embeddings": inactive,
        "active_embeddings_all_models": active,
        "model": config,
        "last_generation": (
            latest_job.finished_at.isoformat()
            if latest_job and latest_job.finished_at else
            (last_embedding_at.isoformat() if last_embedding_at else None)
        ),
        "last_job": _job_out(latest_job),
    }


def embedding_stats(session: Session) -> dict:
    """Registry-wide embedding health for the admin dashboard."""
    model_rows = session.execute(
        select(
            RagChunkEmbedding.model_name,
            RagChunkEmbedding.model_version,
            RagChunkEmbedding.dimension,
            RagChunkEmbedding.is_active,
            func.count(),
        )
        .group_by(
            RagChunkEmbedding.model_name,
            RagChunkEmbedding.model_version,
            RagChunkEmbedding.dimension,
            RagChunkEmbedding.is_active,
        )
    ).all()
    total_active = sum(row[4] for row in model_rows if row[3])
    total_inactive = sum(row[4] for row in model_rows if not row[3])

    try:
        config = embedding_configuration()
    except EmbeddingError as exc:
        config = {"available": False, "error": str(exc), "enabled": embedding_enabled()}

    eligible_documents = 0
    eligible_chunks = 0
    for document_id in session.scalars(select(RagDocument.id)):
        readiness = retrieval_readiness(session, document_id)
        if readiness and readiness["retrieval_ready"]:
            eligible_documents += 1
            eligible_chunks += session.scalar(
                select(func.count()).select_from(RagDocumentChunk).where(
                    RagDocumentChunk.document_id == document_id,
                    RagDocumentChunk.is_active.is_(True),
                )
            ) or 0

    failed_jobs = session.scalar(
        select(func.count()).select_from(RagEmbeddingJob).where(
            RagEmbeddingJob.status == "failed"
        )
    ) or 0
    latest_job = session.scalar(
        select(RagEmbeddingJob)
        .order_by(RagEmbeddingJob.started_at.desc(), RagEmbeddingJob.id.desc())
        .limit(1)
    )
    current_model_active = sum(
        r[4] for r in model_rows
        if r[3] and r[0] == config.get("model_name")
        and r[1] == config.get("model_version")
    )
    return {
        "documents_with_embeddings": session.scalar(
            select(func.count(func.distinct(RagChunkEmbedding.document_id)))
        ) or 0,
        "eligible_documents": eligible_documents,
        "eligible_chunks": eligible_chunks,
        "active_embeddings": total_active,
        "current_model_embeddings": current_model_active,
        "pending_embeddings": max(eligible_chunks - current_model_active, 0),
        "inactive_embeddings": total_inactive,
        "obsolete_embeddings": max(total_active - current_model_active, 0),
        "failed_jobs": failed_jobs,
        "model": config,
        "by_model": [{
            "model_name": row[0], "model_version": row[1],
            "dimension": row[2], "is_active": row[3], "count": row[4],
        } for row in model_rows],
        "last_job": _job_out(latest_job),
    }


def reprocess_failed_embeddings(
    session: Session, *, actor: Actor, reason: str, limit: int = 10,
) -> dict:
    """Re-run generation for documents whose latest job failed."""
    _require_text(reason, "reason")
    _require_text(actor.identifier, "reviewer_identifier")
    limit = max(1, min(int(limit), MAX_REPROCESS_DOCUMENTS))
    jobs = list(session.scalars(
        select(RagEmbeddingJob)
        .order_by(RagEmbeddingJob.started_at.desc(), RagEmbeddingJob.id.desc())
    ))
    latest_by_document: dict[UUID, RagEmbeddingJob] = {}
    for job in jobs:
        latest_by_document.setdefault(job.document_id, job)
    failed_documents = [
        document_id for document_id, job in latest_by_document.items()
        if job.status == "failed"
    ][:limit]

    results = []
    succeeded = 0
    for document_id in failed_documents:
        try:
            summary = generate_document_embeddings(
                session, document_id, actor=actor, reason=reason,
            )
            results.append({"document_id": str(document_id),
                            "status": "completed", **summary})
            succeeded += 1
        except Exception as exc:
            results.append({
                "document_id": str(document_id),
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}"[:300],
            })
    record_admin_event(
        session,
        action="embedding_reprocess_failed",
        actor_user_id=actor.user_id,
        actor_email=actor.identifier,
        actor_role=actor.role,
        reason=reason,
        metadata={"attempted": len(failed_documents), "succeeded": succeeded},
    )
    session.commit()
    return {
        "documents_attempted": len(failed_documents),
        "succeeded": succeeded,
        "failed": len(failed_documents) - succeeded,
        "results": results,
    }
