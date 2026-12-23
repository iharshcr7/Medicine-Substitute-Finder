"""Review, licensing, source-verification and eligibility tests."""

import sys
import unittest
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import RagApiTestCase, make_pdf  # noqa: E402


class ReviewWorkflowTest(RagApiTestCase):
    def state(self, document_id) -> dict:
        response = self.get(f"/api/v1/rag/documents/{document_id}/review")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def eligibility(self, document_id) -> dict:
        response = self.get(f"/api/v1/rag/documents/{document_id}/eligibility")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_new_document_starts_pending_review(self):
        document = self.upload_document()
        self.assertEqual(document["verification_status"], "pending_review")
        self.assertEqual(document["licence_status"], "unreviewed")
        self.assertEqual(document["source_verification_status"], "unreviewed")
        self.assertEqual(document["link_status"], "unlinked")

    def test_approval_without_licensing_and_source_fails(self):
        document = self.upload_document(metadata=self.required_metadata())
        response = self.approve(document["id"])
        self.assertEqual(response.status_code, 400)
        detail = response.json()["detail"]
        self.assertIn("licence", detail)
        self.assertIn("source", detail)

    def test_approval_without_source_verification_fails(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.assertEqual(self.verify_licence(document["id"]).status_code, 200)
        response = self.approve(document["id"])
        self.assertEqual(response.status_code, 400)
        self.assertIn("source", response.json()["detail"])

    def test_approval_without_reason_fails(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.verify_licence(document["id"])
        self.verify_source(document["id"])
        self.assertEqual(self.approve(document["id"], reason="").status_code, 422)
        response = self.approve(document["id"], reason="   ")
        self.assertEqual(response.status_code, 400)
        self.assertIn("reason", response.json()["detail"])

    def test_public_url_does_not_imply_licensing(self):
        document = self.upload_document(metadata=self.required_metadata(
            source_url="https://public.example.test/label"))
        self.verify_source(document["id"])
        self.assertEqual(self.approve(document["id"]).status_code, 400)
        self.assertEqual(self.state(document["id"])["licence_status"], "unreviewed")

    def test_government_domain_does_not_imply_licensing(self):
        document = self.upload_document(metadata=self.required_metadata(
            source_url="https://cdsco.gov.in/example-label"))
        self.verify_source(document["id"])
        self.assertEqual(self.approve(document["id"]).status_code, 400)
        self.assertEqual(self.state(document["id"])["licence_status"], "unreviewed")

    def test_missing_licence_evidence_blocks_licensing_review(self):
        document = self.upload_document()
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "checked",
             "licence_status": "approved"},
        )
        self.assertEqual(response.status_code, 422)

    def test_restricted_licence_blocks_approval_and_retrieval(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.verify_licence(document["id"], status="restricted")
        self.verify_source(document["id"])
        self.assertEqual(self.approve(document["id"]).status_code, 400)
        evaluation = self.eligibility(document["id"])
        self.assertFalse(evaluation["eligible"])
        self.assertIn("licence_not_approved", evaluation["reasons"])

    def test_permission_required_blocks_retrieval(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.verify_licence(document["id"], status="permission_required")
        self.verify_source(document["id"])
        self.assertEqual(self.approve(document["id"]).status_code, 400)
        self.assertFalse(self.eligibility(document["id"])["eligible"])

    def test_explicit_approved_licence_passes_gate(self):
        document = self.approved_document()
        evaluation = self.eligibility(document["id"])
        self.assertTrue(evaluation["eligible"], evaluation)
        self.assertEqual(evaluation["evidence_scopes"], ["general"])

    def test_unverified_document_is_ineligible(self):
        document = self.upload_document()
        evaluation = self.eligibility(document["id"])
        self.assertFalse(evaluation["eligible"])
        for reason in ("document_not_approved", "licence_not_approved",
                       "source_not_verified"):
            self.assertIn(reason, evaluation["reasons"])

    def test_rejection_is_recorded(self):
        document = self.upload_document()
        response = self.post(f"/api/v1/rag/documents/{document['id']}/review/reject",
                             {"reason": "Not usable"})
        self.assertEqual(response.status_code, 200)
        state = self.state(document["id"])
        self.assertEqual(state["verification_status"], "rejected")
        self.assertEqual(state["reviews"][-1]["review_action"], "rejected")
        self.assertFalse(self.eligibility(document["id"])["eligible"])

    def test_changes_requested_is_recorded(self):
        document = self.upload_document()
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/review/request-changes",
            {"reason": "Fix metadata"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.state(document["id"])["verification_status"],
                         "changes_requested")

    def test_revocation_is_recorded(self):
        document = self.approved_document()
        response = self.post(f"/api/v1/rag/documents/{document['id']}/review/revoke",
                             {"reason": "Superseded"})
        self.assertEqual(response.status_code, 200)
        state = self.state(document["id"])
        self.assertEqual(state["verification_status"], "revoked")
        self.assertFalse(self.eligibility(document["id"])["eligible"])

    def test_invalid_state_transitions_are_rejected(self):
        document = self.approved_document()
        self.assertEqual(self.approve(document["id"]).status_code, 400)
        self.assertEqual(self.post(
            f"/api/v1/rag/documents/{document['id']}/review/reject",
            {"reason": "late"},
        ).status_code, 400)
        fresh = self.upload_document(
            content=make_pdf([{"text": "A completely different synthetic label page for testing."}])
        )
        self.assertEqual(self.post(
            f"/api/v1/rag/documents/{fresh['id']}/review/revoke",
            {"reason": "nothing to revoke"},
        ).status_code, 400)

    def test_audit_history_is_append_only(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.verify_licence(document["id"])
        self.verify_source(document["id"])
        self.approve(document["id"])
        self.post(f"/api/v1/rag/documents/{document['id']}/review/revoke",
                  {"reason": "Withdrawn"})
        state = self.state(document["id"])
        self.assertEqual(
            [review["review_action"] for review in state["reviews"]],
            ["licence_evidence_submitted", "licensing_verified",
             "source_evidence_submitted", "source_verified", "approved", "revoked"],
        )
        self.assertEqual(len({review["id"] for review in state["reviews"]}), 6)

    def test_source_verification_persists_metadata(self):
        document = self.upload_document()
        self.verify_source(document["id"])
        state = self.state(document["id"])
        self.assertEqual(state["document"]["source_category"], "A")
        self.assertEqual(state["document"]["country"], "India")
        self.assertEqual(state["document"]["jurisdiction"], "India-CDSCO")
        self.assertEqual(state["source_verification_status"], "verified")
        self.assertEqual(state["reviews"][-1]["review_action"], "source_verified")
        self.assertEqual(state["reviews"][-1]["metadata"]["classification"],
                         "product_specific")

    def test_partial_extraction_requires_acknowledgement(self):
        content = make_pdf([
            {"text": "Usable indications text that is long enough to extract."}, {}
        ])
        document = self.upload_document(metadata=self.required_metadata(), content=content)
        self.assertEqual(document["extraction_status"], "partial")
        self.verify_licence(document["id"])
        self.verify_source(document["id"])
        refused = self.approve(document["id"])
        self.assertEqual(refused.status_code, 400)
        self.assertIn("acknowledgement", refused.json()["detail"])
        accepted = self.approve(document["id"], acknowledge=True)
        self.assertEqual(accepted.status_code, 200, accepted.text)

    def test_failed_extraction_cannot_be_approved(self):
        content = make_pdf([{"image": True}])
        document = self.upload_document(metadata=self.required_metadata(), content=content)
        self.assertEqual(document["extraction_status"], "failed")
        self.verify_licence(document["id"])
        self.verify_source(document["id"])
        response = self.approve(document["id"])
        self.assertEqual(response.status_code, 400)
        self.assertIn("extraction", response.json()["detail"])

    def test_document_stats(self):
        self.approved_document()
        response = self.get("/api/v1/rag/documents/stats")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["documents"], 1)
        self.assertEqual(body["approved"], 1)
        self.assertEqual(body["eligible"], 1)
        self.assertEqual(body["pending_review"], 0)

    def test_unknown_document_returns_404(self):
        missing = uuid4()
        self.assertEqual(self.get(f"/api/v1/rag/documents/{missing}/review").status_code, 404)
        self.assertEqual(
            self.get(f"/api/v1/rag/documents/{missing}/eligibility").status_code, 404
        )


if __name__ == "__main__":
    unittest.main()
