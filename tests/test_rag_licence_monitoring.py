"""Licence-expiry monitoring tests (idempotency, buckets, failures, roles)."""

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

if BACKEND_AVAILABLE:
    from sqlalchemy import select, text

    from app.models import AdminAuditEvent, RagDocument, RagDocumentReview
    from app.services import rag_licence_monitor_service as monitor
    from app.services.licence_monitor_scheduler import (
        MONITOR_ADVISORY_LOCK_KEY,
        LicenceMonitorScheduler,
        advisory_monitor_lock,
        release_monitor_lock,
        try_acquire_monitor_lock,
    )


class LicenceMonitoringTest(RagApiTestCase):
    def setUp(self):
        super().setUp()
        self.counter = 0

    # ------------------------------------------------------------- helpers

    def make_document(self, expiry, status="approved"):
        self.counter += 1
        content = make_pdf([{
            "text": f"Licence monitoring document {self.counter} with enough text."
        }])
        document = self.upload_document(content=content)
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_status = status
            stored.licence_expires_at = expiry
            session.commit()
        return document

    def run_monitor(self, today=None):
        with self.Session() as session:
            return monitor.run_licence_monitor(
                session, actor=monitor.SYSTEM_ACTOR, trigger="test", today=today
            )

    def audit_rows(self, document_id, action=None):
        with self.Session() as session:
            statement = select(RagDocumentReview).where(
                RagDocumentReview.document_id == UUID(document_id)
            )
            if action:
                statement = statement.where(RagDocumentReview.review_action == action)
            return list(session.scalars(
                statement.order_by(RagDocumentReview.reviewed_at)
            ))

    def licence_status(self, document_id):
        with self.Session() as session:
            return session.get(RagDocument, UUID(document_id)).licence_status

    def test_expiring_within_30_days(self):
        document = self.make_document(date.today() + timedelta(days=20))
        summary = self.run_monitor()
        self.assertEqual(summary["expiring"], 1)
        rows = self.audit_rows(document["id"], "licence_expiring")
        self.assertEqual([row.review_metadata["threshold"] for row in rows], [30])

    def test_expiring_within_7_days_records_both_thresholds(self):
        document = self.make_document(date.today() + timedelta(days=5))
        self.run_monitor()
        rows = self.audit_rows(document["id"], "licence_expiring")
        self.assertEqual(sorted(row.review_metadata["threshold"] for row in rows), [7, 30])

    def test_expires_today(self):
        document = self.make_document(date.today())
        summary = self.run_monitor()
        self.assertEqual(summary["expired"], 0)
        rows = self.audit_rows(document["id"], "licence_expiring")
        self.assertEqual(sorted(row.review_metadata["threshold"] for row in rows), [0, 7, 30])

    def test_expired_licence_is_marked_expired(self):
        document = self.make_document(date.today() - timedelta(days=1))
        summary = self.run_monitor()
        self.assertEqual(summary["expired"], 1)
        self.assertEqual(summary["updated"], 1)
        self.assertEqual(self.licence_status(document["id"]), "expired")
        expired_rows = self.audit_rows(document["id"], "licence_expired")
        self.assertEqual(len(expired_rows), 1)
        self.assertEqual(expired_rows[0].new_status, "expired")

    def test_repeated_run_does_not_duplicate_events(self):
        document = self.make_document(date.today() + timedelta(days=5))
        self.run_monitor()
        second = self.run_monitor()
        self.assertEqual(second["expiring"], 0)
        self.assertEqual(second["already_processed"], 2)
        self.assertEqual(len(self.audit_rows(document["id"], "licence_expiring")), 2)

    def test_expired_document_is_not_reprocessed(self):
        document = self.make_document(date.today() - timedelta(days=1))
        self.run_monitor()
        second = self.run_monitor()
        self.assertEqual(second["scanned"], 0)
        self.assertEqual(len(self.audit_rows(document["id"], "licence_expired")), 1)

    def test_timezone_boundary(self):
        today = date(2026, 1, 10)
        today_document = self.make_document(today)
        yesterday_document = self.make_document(today - timedelta(days=1))
        self.run_monitor(today=today)
        self.assertEqual(self.licence_status(today_document["id"]), "approved")
        self.assertEqual(self.licence_status(yesterday_document["id"]), "expired")

    def test_monitoring_failure_is_isolated(self):
        self.make_document(date.today() + timedelta(days=10))
        self.make_document(date.today() + timedelta(days=12))
        original = monitor._process_document
        calls = {"count": 0}

        def flaky(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("simulated failure")
            return original(*args, **kwargs)

        with patch.object(monitor, "_process_document", side_effect=flaky):
            summary = self.run_monitor()
        self.assertEqual(summary["scanned"], 2)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["expiring"], 1)

    def test_manual_run_requires_admin(self):
        self.logout_client()
        self.assertEqual(self.post("/api/v1/rag/admin/licences/run-monitor").status_code, 401)
        self.authenticate_as("reviewer")
        self.assertEqual(self.post("/api/v1/rag/admin/licences/run-monitor").status_code, 403)
        self.authenticate(self.admin_account)
        response = self.post("/api/v1/rag/admin/licences/run-monitor")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("scanned", response.json())

    def test_overlapping_execution_is_rejected(self):
        self.assertTrue(try_acquire_monitor_lock())
        try:
            response = self.post("/api/v1/rag/admin/licences/run-monitor")
            self.assertEqual(response.status_code, 409)
        finally:
            release_monitor_lock()

    def test_expiring_and_expired_endpoints(self):
        self.make_document(date.today() + timedelta(days=20))
        self.make_document(date.today() + timedelta(days=5))
        self.make_document(date.today() - timedelta(days=2))
        self.run_monitor()

        expiring = self.get("/api/v1/rag/admin/licences/expiring").json()
        self.assertEqual(len(expiring["items"]), 2)
        self.assertEqual({item["bucket"] for item in expiring["items"]},
                         {"within_30_days", "within_7_days"})
        self.assertIsNotNone(expiring["last_run"])

        expired = self.get("/api/v1/rag/admin/licences/expired").json()
        self.assertEqual(len(expired["items"]), 1)
        self.assertEqual(expired["items"][0]["bucket"], "expired")

    def test_read_endpoints_require_authentication(self):
        self.logout_client()
        self.assertEqual(self.get("/api/v1/rag/admin/licences/expiring").status_code, 401)
        self.assertEqual(self.get("/api/v1/rag/admin/licences/expired").status_code, 401)

    # ------------------------------------------------------------- advisory lock

    def test_advisory_lock_is_exclusive_across_connections(self):
        with advisory_monitor_lock(self.test_engine) as first:
            self.assertTrue(first)
            with advisory_monitor_lock(self.test_engine) as second:
                self.assertFalse(second)

    def test_advisory_lock_is_released_after_use(self):
        with advisory_monitor_lock(self.test_engine) as first:
            self.assertTrue(first)
        with advisory_monitor_lock(self.test_engine) as second:
            self.assertTrue(second)

    def test_advisory_lock_is_released_when_connection_closes(self):
        connection = self.test_engine.connect()
        self.assertTrue(connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"),
            {"key": MONITOR_ADVISORY_LOCK_KEY},
        ).scalar())
        # invalidate() closes the real DBAPI connection (a crashed worker);
        # plain close() would only return it to the pool with the lock held.
        connection.invalidate()
        connection.close()
        with advisory_monitor_lock(self.test_engine) as acquired:
            self.assertTrue(acquired)

    def test_manual_endpoint_respects_advisory_lock(self):
        with advisory_monitor_lock(self.test_engine) as acquired:
            self.assertTrue(acquired)
            response = self.post("/api/v1/rag/admin/licences/run-monitor")
            self.assertEqual(response.status_code, 409)
        retry = self.post("/api/v1/rag/admin/licences/run-monitor")
        self.assertEqual(retry.status_code, 200, retry.text)

    def test_scheduler_skips_when_another_worker_holds_lock(self):
        scheduler = LicenceMonitorScheduler(self.Session, interval_seconds=3600)
        with advisory_monitor_lock(self.test_engine) as acquired:
            self.assertTrue(acquired)
            self.assertIsNone(scheduler.run_once(trigger="test"))
        with self.Session() as session:
            event = session.scalar(
                select(AdminAuditEvent)
                .where(AdminAuditEvent.action == "licence_monitor_skipped")
                .order_by(AdminAuditEvent.id.desc())
            )
        self.assertIsNotNone(event)
        summary = scheduler.run_once(trigger="test")
        self.assertIsNotNone(summary)
        self.assertIn("scanned", summary)


if __name__ == "__main__":
    unittest.main()
