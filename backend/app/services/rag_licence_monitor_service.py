"""Automated licence-expiry monitoring for RAG documents.

Never renews a licence. One audit event is recorded per threshold/expiry-date
pair, so repeated runs are idempotent. Dates are UTC.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.admin_audit_event import AdminAuditEvent
from app.models.rag_document import RagDocument
from app.models.rag_document_review import RagDocumentReview
from app.services.auth_service import Actor, record_admin_event
from app.services.rag_eligibility_service import evaluate_document
from app.services.rag_review_service import record_audit

logger = logging.getLogger(__name__)

THRESHOLDS = (30, 7, 0)
SYSTEM_ACTOR = Actor(user_id=None, identifier="system:licence-monitor", role="system")


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _existing_warning(session: Session, document: RagDocument, threshold: int,
                      expiry: date):
    return session.scalar(
        select(RagDocumentReview.id).where(
            RagDocumentReview.document_id == document.id,
            RagDocumentReview.review_action == "licence_expiring",
            RagDocumentReview.review_metadata["threshold"].astext == str(threshold),
            RagDocumentReview.review_metadata["expiry_date"].astext == expiry.isoformat(),
        ).limit(1)
    )


def _eligible(session: Session, document: RagDocument) -> bool | None:
    evaluation = evaluate_document(session, document.id)
    return None if evaluation is None else evaluation["eligible"]


def _process_document(session: Session, document: RagDocument, today: date,
                      actor: Actor, summary: dict) -> None:
    expiry = document.licence_expires_at
    days = (expiry - today).days

    if days < 0:
        before = _eligible(session, document)
        previous = document.licence_status
        document.licence_status = "expired"
        after = _eligible(session, document)
        record_audit(
            session, document, actor=actor, review_action="licence_expired",
            previous_status=previous, new_status="expired",
            review_reason=f"Licence expired on {expiry.isoformat()}",
            metadata={
                "expiry_date": expiry.isoformat(),
                "days_overdue": -days,
                "eligibility_before": before,
                "eligibility_after": after,
            },
        )
        summary["expired"] += 1
        summary["updated"] += 1
        if before != after:
            record_audit(
                session, document, actor=actor, review_action="eligibility_changed",
                previous_status=str(before), new_status=str(after),
                review_reason="Licence expiry changed RAG eligibility",
                metadata={"cause": "licence_expired"},
            )
        summary["documents"].append({
            "document_id": str(document.id), "event": "expired",
            "days_remaining": days,
        })
        return

    for threshold in THRESHOLDS:
        if days > threshold:
            continue
        if _existing_warning(session, document, threshold, expiry):
            summary["already_processed"] += 1
            continue
        record_audit(
            session, document, actor=actor, review_action="licence_expiring",
            previous_status=document.licence_status,
            new_status=document.licence_status,
            review_reason=f"Licence expires in {days} days",
            metadata={
                "threshold": threshold,
                "days_remaining": days,
                "expiry_date": expiry.isoformat(),
            },
        )
        summary["expiring"] += 1
        summary["warnings"] += 1
        summary["documents"].append({
            "document_id": str(document.id), "event": "expiring",
            "threshold": threshold, "days_remaining": days,
        })


def run_licence_monitor(session: Session, *, actor: Actor | None = None,
                        trigger: str = "scheduled",
                        today: date | None = None) -> dict:
    """Scan approved licences, warn before expiry and expire past ones."""
    actor = actor or SYSTEM_ACTOR
    today = today or utc_today()
    run_at = datetime.now(timezone.utc)
    record_admin_event(
        session, action="licence_monitor_started",
        actor_user_id=actor.user_id, actor_email=actor.identifier,
        actor_role=actor.role, reason=f"trigger={trigger}",
        metadata={"trigger": trigger},
    )
    session.commit()

    summary = {
        "scanned": 0, "expiring": 0, "expired": 0, "updated": 0,
        "failed": 0, "warnings": 0, "already_processed": 0,
        "documents": [], "errors": [],
        "trigger": trigger, "run_at": run_at.isoformat(),
    }
    try:
        documents = list(session.scalars(
            select(RagDocument)
            .where(
                RagDocument.licence_status == "approved",
                RagDocument.licence_expires_at.is_not(None),
            )
            .order_by(RagDocument.id)
        ))
        for document in documents:
            summary["scanned"] += 1
            try:
                with session.begin_nested():
                    _process_document(session, document, today, actor, summary)
                session.commit()
            except Exception as exc:  # one bad document must not stop the run
                session.rollback()
                logger.exception("Licence monitoring failed for %s", document.id)
                summary["failed"] += 1
                summary["errors"].append({
                    "document_id": str(document.id), "error": type(exc).__name__,
                })
    except Exception as exc:
        logger.exception("Licence monitor run aborted")
        summary["failed"] += 1
        summary["errors"].append({"document_id": None, "error": type(exc).__name__})
        record_admin_event(
            session, action="licence_monitor_failed",
            actor_user_id=actor.user_id, actor_email=actor.identifier,
            actor_role=actor.role, reason=f"trigger={trigger}", metadata=summary,
        )
        session.commit()
        return summary

    record_admin_event(
        session, action="licence_monitor_completed",
        actor_user_id=actor.user_id, actor_email=actor.identifier,
        actor_role=actor.role, reason=f"trigger={trigger}", metadata=summary,
    )
    session.commit()
    return summary


def last_monitor_run(session: Session) -> dict | None:
    event = session.scalar(
        select(AdminAuditEvent)
        .where(AdminAuditEvent.action.in_(
            ("licence_monitor_completed", "licence_monitor_failed")
        ))
        .order_by(AdminAuditEvent.id.desc())
        .limit(1)
    )
    if event is None:
        return None
    return {
        "action": event.action,
        "at": event.created_at.isoformat() if event.created_at else None,
        "actor": event.actor_email,
        "summary": event.event_metadata,
    }


def _expiry_item(document: RagDocument, today: date) -> dict:
    days = (document.licence_expires_at - today).days
    if days < 0:
        bucket = "expired"
    elif days == 0:
        bucket = "expires_today"
    elif days <= 7:
        bucket = "within_7_days"
    else:
        bucket = "within_30_days"
    return {
        "document_id": document.id,
        "original_filename": document.original_filename,
        "document_title": document.document_title,
        "licence_status": document.licence_status,
        "licence_expires_at": document.licence_expires_at,
        "days_remaining": days,
        "bucket": bucket,
    }


def expiring_licences(session: Session, *, days: int = 30,
                      today: date | None = None) -> list[dict]:
    today = today or utc_today()
    documents = session.scalars(
        select(RagDocument)
        .where(
            RagDocument.licence_status == "approved",
            RagDocument.licence_expires_at.is_not(None),
            RagDocument.licence_expires_at >= today,
            RagDocument.licence_expires_at <= today + timedelta(days=days),
        )
        .order_by(RagDocument.licence_expires_at, RagDocument.id)
    ).all()
    return [_expiry_item(document, today) for document in documents]


def expired_licences(session: Session, *, today: date | None = None) -> list[dict]:
    today = today or utc_today()
    documents = session.scalars(
        select(RagDocument)
        .where(
            (RagDocument.licence_status == "expired")
            | (
                (RagDocument.licence_status == "approved")
                & RagDocument.licence_expires_at.is_not(None)
                & (RagDocument.licence_expires_at < today)
            )
        )
        .order_by(RagDocument.licence_expires_at, RagDocument.id)
    ).all()
    return [_expiry_item(document, today) for document in documents]
