"""External-processing permission governance tests (Step 4H.3A).

A positive external-processing claim in licence evidence is never sufficient
on its own: processing is allowed only after a separate reviewer decision,
while the licence is approved and unexpired and jurisdiction matches.
All provider calls in these tests use a scripted mock; no real credentials.
"""

import os
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import RagApiTestCase, make_pdf  # noqa: E402
from tests.test_rag_answer import ScriptedLlmProvider, generated  # noqa: E402

STORAGE_TEXT = (
    "Storage\nStore below 25 degrees in a dry place. Keep away from moisture."
)
ALL_SCOPES = {
    "storage": True, "extraction": True, "normalization": True,
    "chunking": True, "indexing": True, "retrieval": True,
    "intended_use": True,
}


class ExternalProcessingPermissionTest(RagApiTestCase):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, {
            "EMBEDDING_ENABLED": "true",
            "EMBEDDING_PROVIDER": "hashing",
            "EMBEDDING_DIMENSION": "384",
            "EMBEDDING_MODEL_VERSION": "1.0",
            "RAG_LLM_ENABLED": "true",
            "RAG_LLM_PROVIDER": "gemini",
            "RAG_LLM_MODEL": "test-model",
            "RAG_LLM_MAX_RETRIES": "0",
        })
        env.start()
        self.addCleanup(env.stop)
        from app.services.embedding_provider import reset_provider_cache
        reset_provider_cache()
        self.addCleanup(reset_provider_cache)

    # ------------------------------------------------------------- helpers

    def ready_document(self):
        document = self.approved_document(content=make_pdf([{"text": STORAGE_TEXT}]))
        self.assertEqual(self.post(
            f"/api/v1/rag/documents/{document['id']}/chunks/generate",
            {"reason": "Chunks", "target_tokens": 300, "overlap_tokens": 30},
        ).status_code, 200)
        self.assertEqual(self.post(
            f"/api/v1/rag/documents/{document['id']}/embeddings/generate",
            {"reason": "Embeddings"},
        ).status_code, 200)
        return document

    def external_provider(self):
        return ScriptedLlmProvider(
            [generated([{"text": "Store below 25 degrees in a dry place.",
                         "citation_ids": ["S1"]}])],
            is_external=True,
        )

    def ask(self, provider):
        with patch("app.services.rag_answer_service.get_llm_provider",
                   return_value=provider):
            response = self.post("/api/v1/rag/answer",
                                 {"query": "What are the storage conditions?"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def claim_external(self, document_id, *, expiration=None, scopes=None):
        payload_scopes = dict(ALL_SCOPES)
        payload_scopes["external_processing"] = True
        if scopes is not None:
            payload_scopes = scopes
        response = self.submit_licence_evidence(
            document_id, expiration_date=expiration,
            permission_scopes=payload_scopes)
        self.assertEqual(response.status_code, 200, response.text)
        return post_licence(self, document_id)

    def decide_external(self, document_id, decision, *, expected=200):
        response = self.post(
            f"/api/v1/rag/documents/{document_id}/external-processing-review",
            {"decision": decision, "reason": f"External processing {decision}"},
        )
        self.assertEqual(response.status_code, expected, response.text)
        return response

    def state(self, document_id):
        response = self.get(f"/api/v1/rag/documents/{document_id}/review")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # --------------------------------------------------------------- tests

    def test_missing_claim_denies_and_never_calls_provider(self):
        self.ready_document()
        provider = self.external_provider()
        body = self.ask(provider)
        self.assertEqual(body["status"], "generation_unavailable")
        self.assertEqual(provider.calls, 0)

    def test_other_scopes_alone_do_not_allow(self):
        # approved_document already grants every required scope except
        # external_processing; that must not be inferred.
        document = self.ready_document()
        evidence = self.state(document["id"])["document"]["licence_evidence"]
        self.assertEqual(evidence["permission_scopes"]["storage"], True)
        self.assertIsNot(evidence["permission_scopes"].get("external_processing"), True)
        provider = self.external_provider()
        self.assertEqual(self.ask(provider)["status"], "generation_unavailable")
        self.assertEqual(provider.calls, 0)

    def test_submitted_but_unreviewed_claim_denies(self):
        document = self.ready_document()
        self.claim_external(document["id"])
        provider = self.external_provider()
        body = self.ask(provider)
        self.assertEqual(body["status"], "generation_unavailable")
        self.assertEqual(provider.calls, 0)
        review = self.state(document["id"])["document"]["licence_evidence"][
            "external_processing_review"]
        self.assertEqual(review["status"], "pending")

    def test_rejected_claim_denies(self):
        document = self.ready_document()
        self.claim_external(document["id"])
        self.decide_external(document["id"], "rejected")
        provider = self.external_provider()
        body = self.ask(provider)
        self.assertEqual(body["status"], "generation_unavailable")
        self.assertEqual(provider.calls, 0)

    def test_approved_claim_allows_one_provider_call(self):
        document = self.ready_document()
        self.claim_external(document["id"])
        self.decide_external(document["id"], "approved")
        provider = self.external_provider()
        body = self.ask(provider)
        self.assertEqual(provider.calls, 1)
        self.assertNotEqual(body["status"], "generation_unavailable")
        self.assertEqual(body["status"], "answered")

    def test_revocation_blocks_immediately(self):
        document = self.ready_document()
        self.claim_external(document["id"])
        self.decide_external(document["id"], "approved")
        self.decide_external(document["id"], "revoked")
        provider = self.external_provider()
        body = self.ask(provider)
        self.assertEqual(body["status"], "generation_unavailable")
        self.assertEqual(provider.calls, 0)

    def test_approval_requires_approved_licence(self):
        document = self.ready_document()
        scopes = dict(ALL_SCOPES, external_processing=True)
        self.assertEqual(self.submit_licence_evidence(
            document["id"], permission_scopes=scopes).status_code, 200)
        # Licence is only evidence_submitted now; external approval must fail.
        self.decide_external(document["id"], "approved", expected=400)

    def test_decision_without_claim_fails(self):
        document = self.ready_document()
        self.decide_external(document["id"], "approved", expected=400)

    def test_expired_permission_denies_at_runtime(self):
        document = self.ready_document()
        future = (date.today() + timedelta(days=30)).isoformat()
        self.claim_external(document["id"], expiration=future)
        self.decide_external(document["id"], "approved")
        from app.models import RagDocument
        from app.services.rag_answer_service import external_processing_allowed
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            allowed, _ = external_processing_allowed(session, [document["id"]])
            self.assertTrue(allowed)
            stored.licence_expires_at = date.today() - timedelta(days=1)
            session.commit()
            allowed, reasons = external_processing_allowed(session, [document["id"]])
        self.assertFalse(allowed)
        self.assertTrue(any("expired" in r for r in reasons))

    def test_jurisdiction_mismatch_denies_at_runtime(self):
        document = self.ready_document()
        self.claim_external(document["id"], scopes=dict(
            ALL_SCOPES, external_processing=True))
        # claim_external re-submits with jurisdiction override via helper default;
        # instead verify runtime check directly with mismatched evidence.
        self.decide_external(document["id"], "approved")
        from app.models import RagDocument
        from app.services.rag_answer_service import external_processing_allowed
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            evidence = dict(stored.licence_evidence or {})
            evidence["jurisdiction"] = "European Union"
            stored.licence_evidence = evidence
            session.commit()
            allowed, reasons = external_processing_allowed(session, [document["id"]])
        self.assertFalse(allowed)
        self.assertTrue(any("jurisdiction" in r for r in reasons))

    def test_readonly_cannot_submit_or_decide(self):
        document = self.ready_document()
        self.authenticate_as("read_only")
        scopes = dict(ALL_SCOPES, external_processing=True)
        response = self.submit_licence_evidence(
            document["id"], permission_scopes=scopes)
        self.assertEqual(response.status_code, 403)
        response = self.decide_external(document["id"], "approved", expected=403)
        self.assertEqual(response.status_code, 403)

    def test_reviewer_identity_recorded_from_database_user(self):
        document = self.ready_document()
        reviewer = self.authenticate_as("reviewer")
        self.claim_external(document["id"])
        self.decide_external(document["id"], "approved")
        review = self.state(document["id"])["document"]["licence_evidence"][
            "external_processing_review"]
        self.assertEqual(review["status"], "approved")
        self.assertEqual(review["reviewer_identifier"], reviewer["email"])
        from sqlalchemy import select
        from app.models import RagDocumentReview
        with self.Session() as session:
            row = session.scalar(select(RagDocumentReview).where(
                RagDocumentReview.review_action == "external_processing_approved"))
        self.assertIsNotNone(row)
        self.assertEqual(row.reviewer_identifier, reviewer["email"])
        self.assertEqual(row.actor_role, "reviewer")


def post_licence(testcase, document_id):
    response = testcase.post(
        f"/api/v1/rag/documents/{document_id}/licensing-review",
        {"reason": "Licence re-reviewed", "licence_status": "approved",
         "evidence_reference": "Evidence reviewed"},
    )
    testcase.assertEqual(response.status_code, 200, response.text)
    return response


if __name__ == "__main__":
    import unittest
    unittest.main()
