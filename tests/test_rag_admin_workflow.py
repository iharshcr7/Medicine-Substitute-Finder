"""Metadata editing, source/licence evidence and approval-sequence tests."""

import sys
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase  # noqa: E402

if BACKEND_AVAILABLE:
    from sqlalchemy import select, text

    from app.models import (
        DosageForm, Ingredient, Manufacturer, Medicine, RagDocument, RagDocumentReview,
    )


class AdminWorkflowTest(RagApiTestCase):
    def setUp(self):
        super().setUp()
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "TRUNCATE price_history, ingredients, medicines, manufacturers, "
                "dosage_forms, data_sources RESTART IDENTITY CASCADE"
            ))

    # ------------------------------------------------------------- helpers

    def full_document(self, **overrides) -> dict:
        return self.upload_document(metadata=self.required_metadata(**{
            "document_title": "Test label",
            "language": "en",
            **overrides,
        }))

    def licence_evidence(self, document_id, expiration_date=None, **overrides):
        payload = {
            "reason": "Permission document reviewed",
            "licence_name": "Publisher reuse permission",
            "permission_granted_by": "Test Publisher",
            "permitted_usage": "local processing and storage",
            "jurisdiction": "India",
            "permission_scopes": {
                "storage": True, "extraction": True, "normalization": True,
                "chunking": True, "indexing": True, "retrieval": True,
                "intended_use": True,
            },
            **overrides,
        }
        if expiration_date:
            payload["expiration_date"] = expiration_date
        return self.post(f"/api/v1/rag/documents/{document_id}/licence-evidence", payload)

    def source_evidence(self, document_id, url="https://example.test/label"):
        return self.post(f"/api/v1/rag/documents/{document_id}/source-evidence", {
            "reason": "Official source inspected",
            "official_source_url": url,
            "publisher": "Test Publisher",
            "source_document_reference": "ref-1",
            "publication_information": "Published 2026",
            "evidence_notes": "Inspected the page",
        })

    def approval(self, document_id, **overrides):
        return self.post(f"/api/v1/rag/documents/{document_id}/review/approve", {
            "reason": "Reviewed", **overrides,
        })

    def history(self, document_id) -> list[dict]:
        return self.get(f"/api/v1/rag/documents/{document_id}/review").json()["reviews"]

    def seed_medicine(self) -> int:
        with self.Session() as session:
            tablet = DosageForm(name="tablet")
            manufacturer = Manufacturer(company_name="Acme Pharma Ltd")
            medicine = Medicine(
                source_product_id="9001", brand_name="Acme Tablet",
                generic_name="Paracetamol", manufacturer=manufacturer,
                dosage_form=tablet, release_type="unspecified",
                pack_size="10.0 strip", is_active=True,
            )
            medicine.ingredients = [Ingredient(
                name="Paracetamol", strength_value=Decimal("500"), strength_unit="mg",
            )]
            session.add(medicine)
            session.commit()
            return medicine.id

    # ------------------------------------------------------------- metadata

    def test_metadata_update_records_previous_and_new_values(self):
        document = self.full_document()
        response = self.client.patch(
            f"/api/v1/rag/documents/{document['id']}/metadata",
            json={"reason": "Corrected title", "document_title": "Corrected label",
                  "country": "India"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document_title"], "Corrected label")
        entry = self.history(document["id"])[-1]
        self.assertEqual(entry["review_action"], "metadata_updated")
        self.assertEqual(entry["metadata"]["changes"]["document_title"],
                         {"previous": "Test label", "new": "Corrected label"})

    def test_metadata_update_rejects_immutable_fields(self):
        document = self.full_document()
        for field in ("document_hash", "storage_path", "extraction_status",
                      "verification_status", "licence_status"):
            response = self.client.patch(
                f"/api/v1/rag/documents/{document['id']}/metadata",
                json={"reason": "should fail", field: "x"},
            )
            self.assertEqual(response.status_code, 422, field)

    def test_metadata_update_validates_values(self):
        document = self.full_document()
        path = f"/api/v1/rag/documents/{document['id']}/metadata"
        self.assertEqual(self.client.patch(
            path, json={"reason": "bad url", "source_url": "not-a-url"}).status_code, 400)
        self.assertEqual(self.client.patch(
            path, json={"reason": "too long", "document_title": "x" * 600}).status_code, 400)
        self.assertEqual(self.client.patch(
            path, json={"reason": "bad date", "publication_date": "not-a-date"}).status_code,
            422)
        self.assertEqual(self.client.patch(
            path, json={"reason": "no change", "document_title": "Test label"}).status_code,
            400)

    def test_metadata_update_requires_write_role(self):
        document = self.full_document()
        path = f"/api/v1/rag/documents/{document['id']}/metadata"
        self.authenticate_as("read_only")
        self.assertEqual(self.client.patch(
            path, json={"reason": "x", "brand_name": "New"}).status_code, 403)
        self.logout_client()
        self.assertEqual(self.client.patch(
            path, json={"reason": "x", "brand_name": "New"}).status_code, 401)

    # ------------------------------------------------------------- source evidence

    def test_source_evidence_does_not_verify_the_source(self):
        document = self.full_document()
        response = self.source_evidence(document["id"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["source_verification_status"], "evidence_submitted")
        self.assertEqual(body["document"]["source_url"], "https://example.test/label")
        self.assertEqual(body["document"]["source_evidence"]["publisher"],
                         "Test Publisher")
        self.assertEqual(self.history(document["id"])[-1]["review_action"],
                         "source_evidence_submitted")

    def test_source_verification_requires_submitted_evidence(self):
        document = self.full_document()
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/source-verification",
            {"reason": "checked", "source_authentic": True, "source_category": "A",
             "country": "India", "jurisdiction": "India-CDSCO",
             "classification": "product_specific"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("source evidence", response.json()["detail"])

    def test_source_evidence_requires_http_url(self):
        document = self.full_document()
        response = self.source_evidence(document["id"], url="cdsco.gov.in")
        self.assertEqual(response.status_code, 400)

    def test_source_verification_and_rejection_are_preserved(self):
        document = self.full_document()
        self.source_evidence(document["id"])
        self.verify_source(document["id"])
        self.assertEqual(
            self.get(f"/api/v1/rag/documents/{document['id']}").json()
            ["source_verification_status"], "verified")
        self.source_evidence(document["id"])
        self.verify_source(document["id"], authentic=False)
        statuses = [entry["review_action"] for entry in self.history(document["id"])]
        self.assertIn("source_verified", statuses)
        self.assertIn("source_rejected", statuses)

    def test_source_url_check_records_evidence_without_verifying(self):
        from unittest.mock import patch

        from app.services.source_url_verification_service import SourceCheckResult

        document = self.full_document()
        self.source_evidence(document["id"])
        fake = SourceCheckResult(
            requested_url="https://example.test/label",
            final_url="https://example.test/label",
            hostname="example.test",
            http_status=200,
            accessible=True,
            outcome="accessible",
            error=None,
            checked_at="2026-12-21T00:00:00+00:00",
        )
        with patch("app.services.rag_review_service.SourceUrlVerifier") as verifier:
            verifier.return_value.check.return_value = fake
            response = self.post(
                f"/api/v1/rag/documents/{document['id']}/source-url-check",
                {"reason": "Check the URL", "url": "https://example.test/label"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        # Accessibility is technical evidence, not a verification decision.
        self.assertEqual(body["source_verification_status"], "evidence_submitted")
        self.assertTrue(body["url_check"]["accessible"])
        state = self.get(f"/api/v1/rag/documents/{document['id']}/review").json()
        self.assertEqual(state["reviews"][-1]["review_action"], "source_url_checked")

    def test_source_url_check_requires_evidence_first(self):
        document = self.full_document()
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/source-url-check",
            {"reason": "Check the URL", "url": "https://example.test/label"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("source evidence", response.json()["detail"])

    # ------------------------------------------------------------- licensing

    def test_licence_approval_requires_evidence(self):
        document = self.full_document()
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "approved", "licence_status": "approved",
             "evidence_reference": "reviewed"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("licence evidence", response.json()["detail"])

    def test_licence_evidence_approval_and_rejection(self):
        document = self.full_document()
        self.assertEqual(self.licence_evidence(document["id"]).status_code, 200)
        approved = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "approved", "licence_status": "approved",
             "evidence_reference": "permission letter"},
        )
        self.assertEqual(approved.json()["licence_status"], "approved")

        # New evidence requires a fresh decision.
        self.assertEqual(self.licence_evidence(document["id"]).status_code, 200)
        self.assertEqual(
            self.get(f"/api/v1/rag/documents/{document['id']}").json()["licence_status"],
            "evidence_submitted",
        )
        rejected = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "rejected", "licence_status": "rejected",
             "evidence_reference": "reviewed"},
        )
        self.assertEqual(rejected.json()["licence_status"], "rejected")
        actions = [entry["review_action"] for entry in self.history(document["id"])]
        self.assertGreaterEqual(actions.count("licensing_verified"), 1)
        self.assertGreaterEqual(actions.count("licensing_rejected"), 1)

    def test_expired_licence_blocks_approval_and_eligibility(self):
        document = self.full_document()
        past = (date.today() - timedelta(days=30)).isoformat()
        self.licence_evidence(document["id"], expiration_date=past)
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "approved", "licence_status": "approved",
             "evidence_reference": "permission letter"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("expired", response.json()["detail"])

        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_status = "approved"
            stored.licence_expires_at = date.today() - timedelta(days=1)
            session.commit()
        eligibility = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertIn("licence_expired", eligibility["reasons"])

    def test_licence_evidence_file_is_protected(self):
        document = self.full_document()
        self.licence_evidence(document["id"])
        attached = self.client.post(
            f"/api/v1/rag/documents/{document['id']}/licence-evidence/file",
            files={"file": ("permission.pdf", self.pdf, "application/pdf")},
            data={"reason": "Permission letter uploaded"},
        )
        self.assertEqual(attached.status_code, 200, attached.text)
        evidence = attached.json()["document"]["licence_evidence"]
        self.assertIsNotNone(evidence["evidence_file"])

        download = self.client.get(
            f"/api/v1/rag/documents/{document['id']}/licence-evidence/file"
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, self.pdf)

        self.logout_client()
        self.assertEqual(self.client.get(
            f"/api/v1/rag/documents/{document['id']}/licence-evidence/file"
        ).status_code, 401)

    # ------------------------------------------------------------- sequencing

    def test_approval_requires_complete_evidence_sequence(self):
        document = self.full_document()
        self.assertEqual(self.approval(document["id"]).status_code, 400)

        self.licence_evidence(document["id"])
        self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "approved", "licence_status": "approved",
             "evidence_reference": "permission letter"},
        )
        self.assertEqual(self.approval(document["id"]).status_code, 400)

        self.source_evidence(document["id"])
        self.verify_source(document["id"])
        approved = self.approval(document["id"])
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["verification_status"], "approved")

        generated = self.post(
            f"/api/v1/rag/documents/{document['id']}/chunks/generate",
            {"reason": "Chunk approved document", "target_tokens": 300,
             "overlap_tokens": 30},
        )
        self.assertEqual(generated.status_code, 200, generated.text)

        eligibility = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertTrue(eligibility["eligible"], eligibility)
        self.assertGreater(eligibility["chunks"]["eligible"], 0)

    def test_eligibility_blocked_while_licence_not_approved(self):
        document = self.full_document()
        self.licence_evidence(document["id"])
        self.source_evidence(document["id"])
        self.verify_source(document["id"])
        eligibility = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertFalse(eligibility["eligible"])
        self.assertIn("licence_not_approved", eligibility["reasons"])
        self.assertIn("document_not_approved", eligibility["reasons"])

    # ------------------------------------------------------------- linking output

    def test_medicine_link_output_includes_composition(self):
        medicine_id = self.seed_medicine()
        document = self.upload_document(metadata=self.required_metadata(**{
            "document_title": "Acme label",
            "dosage_form": "tablet",
            "active_ingredients": '[{"name": "Paracetamol", "strength_value": "500", '
                                  '"strength_unit": "mg"}]',
        }))
        created = self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links",
            {"medicine_id": medicine_id, "link_type": "composition_group",
             "reason": "Exact composition"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        links = self.get(
            f"/api/v1/rag/documents/{document['id']}/medicine-links"
        ).json()
        medicine = links["items"][0]["medicine"]
        self.assertEqual(medicine["id"], medicine_id)
        self.assertEqual(medicine["brand_name"], "Acme Tablet")
        self.assertEqual(medicine["ingredients"][0]["name"], "Paracetamol")
        self.assertEqual(Decimal(medicine["ingredients"][0]["strength_value"]),
                         Decimal("500"))

    def test_licence_permission_scope_must_be_complete(self):
        document = self.full_document()
        self.licence_evidence(document["id"], permission_scopes={
            "storage": True, "extraction": True, "normalization": True,
            "chunking": True, "indexing": True, "retrieval": False,
            "intended_use": True,
        })
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "approved", "licence_status": "approved",
             "evidence_reference": "permission letter"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("retrieval", response.json()["detail"])

    def test_licence_scope_gaps_block_eligibility(self):
        document = self.full_document()
        self.licence_evidence(document["id"])
        self.verify_source(document["id"])
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_status = "approved"
            evidence = dict(stored.licence_evidence)
            evidence["permission_scopes"] = {**evidence["permission_scopes"],
                                             "storage": False}
            stored.licence_evidence = evidence
            session.commit()
        body = self.get(f"/api/v1/rag/documents/{document['id']}/eligibility").json()
        self.assertIn("licence_storage_not_permitted", body["reasons"])

    def test_licence_jurisdiction_mismatch_blocks_approval(self):
        document = self.full_document()
        self.licence_evidence(document["id"], jurisdiction="United States")
        response = self.post(
            f"/api/v1/rag/documents/{document['id']}/licensing-review",
            {"reason": "approved", "licence_status": "approved",
             "evidence_reference": "permission letter"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("jurisdiction", response.json()["detail"])

    def test_licence_permission_not_assessed(self):
        document = self.full_document()
        self.licence_evidence(document["id"], permission_scopes={
            "storage": None, "extraction": None, "normalization": None,
            "chunking": None, "indexing": None, "retrieval": None,
            "intended_use": None,
        })
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_status = "approved"
            session.commit()
        body = self.get(f"/api/v1/rag/documents/{document['id']}/eligibility").json()
        self.assertIn("licence_permission_not_assessed", body["reasons"])

    def test_revoked_licence_blocks_eligibility(self):
        document = self.full_document()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_status = "revoked"
            session.commit()
        body = self.get(f"/api/v1/rag/documents/{document['id']}/eligibility").json()
        self.assertIn("licence_revoked", body["reasons"])

    # ------------------------------------------------------------- audit

    def test_audit_records_authenticated_actor(self):
        document = self.full_document()
        self.client.patch(
            f"/api/v1/rag/documents/{document['id']}/metadata",
            json={"reason": "audit check", "brand_name": "Audited Brand"},
        )
        with self.Session() as session:
            entry = session.scalar(
                select(RagDocumentReview)
                .where(RagDocumentReview.document_id == UUID(document["id"]))
                .order_by(RagDocumentReview.reviewed_at.desc())
            )
        self.assertEqual(entry.actor_user_id, self.admin_account["id"])
        self.assertEqual(entry.actor_role, "admin")
        self.assertEqual(entry.reviewer_identifier, self.admin_account["email"])


if __name__ == "__main__":
    unittest.main()
