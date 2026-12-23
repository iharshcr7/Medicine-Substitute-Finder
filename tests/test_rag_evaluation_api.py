"""RAG evaluation report API and persistence tests."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase  # noqa: E402

if BACKEND_AVAILABLE:
    from sqlalchemy import select

    from app.models import AdminAuditEvent, RagDocument


if BACKEND_AVAILABLE:

    class RagEvaluationApiTest(RagApiTestCase):
        def setUp(self):
            super().setUp()
            self._tmp = tempfile.TemporaryDirectory()
            self.addCleanup(self._tmp.cleanup)
            env = patch.dict(os.environ, {
                "RAG_EVALUATION_REPORT_DIR": self._tmp.name,
                "RAG_LLM_API_KEY": "sk-evaluation-secret",
            })
            env.start()
            self.addCleanup(env.stop)
            self.report_dir = Path(self._tmp.name)

        def run_evaluation(self, reason="Quality gate run"):
            return self.post(
                "/api/v1/rag/admin/evaluations/run", {"reason": reason}
            )

        def latest(self):
            return self.get("/api/v1/rag/admin/evaluations/latest")

        def history(self):
            return self.get("/api/v1/rag/admin/evaluations/history")

        def test_admin_can_run_and_read_evaluation(self):
            response = self.run_evaluation()
            self.assertEqual(response.status_code, 200, response.text)
            report = response.json()["report"]
            self.assertIn(report["summary"]["status"], ("PASS", "PASS_WITH_WARNINGS"))
            self.assertEqual(report["provider"]["mode"], "scripted")
            self.assertTrue(
                (self.report_dir / "latest.json").is_file()
            )

            latest = self.latest()
            self.assertEqual(latest.status_code, 200, latest.text)
            self.assertEqual(
                latest.json()["report"]["summary"]["status"],
                report["summary"]["status"],
            )
            history = self.history()
            self.assertEqual(history.status_code, 200)
            self.assertEqual(len(history.json()["items"]), 1)

            with self.Session() as session:
                event = session.scalar(select(AdminAuditEvent).where(
                    AdminAuditEvent.action == "rag_evaluation_run"
                ))
            self.assertIsNotNone(event)
            self.assertEqual(event.actor_email, "admin@example.test")

        def test_report_contains_no_api_key(self):
            response = self.run_evaluation()
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(
                "sk-evaluation-secret", json.dumps(response.json())
            )

        def test_no_report_yet_is_404(self):
            self.assertEqual(self.latest().status_code, 404)

        def test_requires_authentication(self):
            self.logout_client()
            self.assertEqual(self.run_evaluation().status_code, 401)
            self.assertEqual(self.latest().status_code, 401)

        def test_read_only_can_read_but_not_run(self):
            self.assertEqual(self.run_evaluation().status_code, 200)
            self.authenticate_as("read_only")
            self.assertEqual(self.latest().status_code, 200)
            self.assertEqual(self.run_evaluation().status_code, 403)

        def test_reviewer_cannot_run(self):
            self.authenticate_as("reviewer")
            self.assertEqual(self.run_evaluation().status_code, 403)

        def test_evaluation_does_not_change_document_state(self):
            document = self.upload_document(metadata=self.required_metadata())
            with self.Session() as session:
                before = session.get(RagDocument, document["id"])
                snapshot = (
                    before.verification_status, before.licence_status,
                    before.source_verification_status,
                )
            self.assertEqual(self.run_evaluation().status_code, 200)
            with self.Session() as session:
                after = session.get(RagDocument, document["id"])
                restored = (
                    after.verification_status, after.licence_status,
                    after.source_verification_status,
                )
            self.assertEqual(snapshot, restored)

        def test_reason_is_required(self):
            self.assertEqual(self.run_evaluation(reason="   ").status_code, 400)


if __name__ == "__main__":
    unittest.main()
