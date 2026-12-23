"""Comprehensive RAG readiness validation tests."""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

if BACKEND_AVAILABLE:
    from sqlalchemy import select

    from app.models import (
        DosageForm, Ingredient, Manufacturer, Medicine, RagDocument,
        RagDocumentChunk, RagDocumentReview,
    )


class ReadinessTest(RagApiTestCase):
    # ------------------------------------------------------------- helpers

    def ready_document(self, **metadata) -> dict:
        document = self.approved_document(metadata=metadata or None)
        generated = self.post(
            f"/api/v1/rag/documents/{document['id']}/chunks/generate",
            {"reason": "Chunk for readiness", "target_tokens": 300, "overlap_tokens": 30},
        )
        self.assertEqual(generated.status_code, 200, generated.text)
        return document

    def readiness(self, document_id):
        return self.get(f"/api/v1/rag/documents/{document_id}/readiness")

    def blocking(self, document_id) -> list[str]:
        body = self.readiness(document_id).json()
        return body["blocking_reasons"]

    def stored_path(self, document) -> Path:
        digest = document["document_hash"]
        return self.root / digest[:2] / f"{digest}.pdf"

    def seed_medicine(self) -> int:
        with self.Session() as session:
            tablet = DosageForm(name="tablet")
            manufacturer = Manufacturer(company_name="Acme Pharma Ltd")
            medicine = Medicine(
                source_product_id="9101", brand_name="Acme Tablet",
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

    # ------------------------------------------------------------- tests

    def test_fully_eligible_document(self):
        document = self.ready_document()
        response = self.readiness(document["id"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["eligible"], body["blocking_reasons"])
        self.assertEqual(body["blocking_reasons"], [])
        self.assertTrue(all(section["passed"] for section in body["sections"].values()))
        self.assertIn("validation_timestamp", body)
        self.assertEqual(body["document_id"], document["id"])

    def test_missing_pdf_blocks_readiness(self):
        document = self.ready_document()
        self.stored_path(document).unlink()
        self.assertIn("integrity:stored_pdf_missing", self.blocking(document["id"]))

    def test_invalid_file_hash_blocks_readiness(self):
        document = self.ready_document()
        with self.stored_path(document).open("ab") as handle:
            handle.write(b"tampered")
        self.assertIn("integrity:stored_pdf_hash_mismatch", self.blocking(document["id"]))

    def test_failed_extraction_blocks_readiness(self):
        document = self.upload_document(content=make_pdf([{"image": True}]))
        self.assertIn("integrity:extraction_failed", self.blocking(document["id"]))

    def test_missing_metadata_blocks_readiness(self):
        document = self.upload_document()
        reasons = self.blocking(document["id"])
        self.assertIn("metadata:missing_source_name", reasons)
        self.assertIn("metadata:missing_source_url", reasons)
        self.assertIn("metadata:missing_jurisdiction", reasons)

    def test_unverified_source_blocks_readiness(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.verify_licence(document["id"])
        reasons = self.blocking(document["id"])
        self.assertIn("source:source_evidence_missing", reasons)
        self.assertIn("source:source_not_verified", reasons)

    def test_missing_licence_evidence_blocks_readiness(self):
        document = self.upload_document(metadata=self.required_metadata())
        self.verify_source(document["id"])
        reasons = self.blocking(document["id"])
        self.assertIn("licence:licence_evidence_missing", reasons)
        self.assertIn("licence:licence_not_approved", reasons)

    def test_expired_licence_blocks_readiness(self):
        from datetime import date, timedelta

        document = self.ready_document()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_expires_at = date.today() - timedelta(days=1)
            session.commit()
        reasons = self.blocking(document["id"])
        self.assertIn("licence:licence_expired", reasons)

    def test_pending_medicine_link_is_a_warning(self):
        document = self.approved_document(metadata={
            "dosage_form": "tablet",
            "active_ingredients": json.dumps([
                {"name": "Paracetamol", "strength_value": "500", "strength_unit": "mg"}
            ]),
        })
        medicine_id = self.seed_medicine()
        created = self.post(
            f"/api/v1/rag/documents/{document['id']}/medicine-links",
            {"medicine_id": medicine_id, "link_type": "composition_group",
             "reason": "Exact composition"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        body = self.readiness(document["id"]).json()
        self.assertIn("medicine_linking:medicine_link_pending_review", body["warnings"])

    def test_missing_chunks_blocks_readiness(self):
        document = self.approved_document()
        self.assertIn("chunks:no_chunks", self.blocking(document["id"]))

    def test_invalid_chunk_hash_blocks_readiness(self):
        document = self.ready_document()
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk).limit(1))
            chunk.chunk_text += " tampered"
            session.commit()
        self.assertIn("chunks:chunk_hash_invalid", self.blocking(document["id"]))

    def test_stale_chunk_version_blocks_readiness(self):
        document = self.ready_document()
        self.post(f"/api/v1/rag/documents/{document['id']}/chunks/generate",
                  {"reason": "Regenerate", "target_tokens": 300, "overlap_tokens": 30})
        with self.Session() as session:
            old = session.scalar(
                select(RagDocumentChunk)
                .where(RagDocumentChunk.chunk_version == 1)
                .limit(1)
            )
            # Keep the invariant "one active row per chunk index" and still
            # simulate a partially-activated old version.
            old.chunk_index = 10_000
            old.is_active = True
            session.commit()
        self.assertIn("chunks:stale_active_chunks", self.blocking(document["id"]))

    def test_readiness_requires_authentication(self):
        document = self.upload_document()
        self.logout_client()
        self.assertEqual(self.readiness(document["id"]).status_code, 401)

    def test_readiness_role_rules_and_audit(self):
        document = self.ready_document()
        self.authenticate_as("read_only")
        self.assertEqual(self.readiness(document["id"]).status_code, 200)
        self.assertEqual(self.post(
            f"/api/v1/rag/documents/{document['id']}/validate-readiness",
            {"reason": "Read-only cannot validate"},
        ).status_code, 403)

        self.authenticate_as("reviewer")
        validated = self.post(
            f"/api/v1/rag/documents/{document['id']}/validate-readiness",
            {"reason": "Reviewer validation"},
        )
        self.assertEqual(validated.status_code, 200, validated.text)
        with self.Session() as session:
            audit = session.scalar(
                select(RagDocumentReview)
                .where(RagDocumentReview.document_id == UUID(document["id"]),
                       RagDocumentReview.review_action == "readiness_validated")
            )
        self.assertIsNotNone(audit)
        self.assertEqual(audit.actor_role, "reviewer")

    def test_unknown_document_returns_404(self):
        from uuid import uuid4

        self.assertEqual(self.readiness(uuid4()).status_code, 404)


if __name__ == "__main__":
    unittest.main()
