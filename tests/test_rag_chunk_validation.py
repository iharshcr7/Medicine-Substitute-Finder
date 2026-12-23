"""Chunk integrity validation and retrieval-readiness tests."""

import copy
import sys
import unittest
from pathlib import Path
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

if BACKEND_AVAILABLE:
    from datetime import date, timedelta

    from sqlalchemy import select, text

    from app.models import (
        RagDocument, RagDocumentChunk, RagDocumentPage, RagDocumentReview,
    )
    from app.utils.text_hash import chunk_content_hash


class ChunkValidationTest(RagApiTestCase):
    # ------------------------------------------------------------- helpers

    def generate(self, document_id):
        return self.post(
            f"/api/v1/rag/documents/{document_id}/chunks/generate",
            {"reason": "Generate chunks for validation", "target_tokens": 300,
             "overlap_tokens": 30},
        )

    def approved_chunked(self):
        document = self.approved_document()
        response = self.generate(document["id"])
        self.assertEqual(response.status_code, 200, response.text)
        return document

    def validate(self, document_id, reason="Validate chunks"):
        return self.post(
            f"/api/v1/rag/documents/{document_id}/validate-chunks",
            {"reason": reason},
        )

    def readiness(self, document_id):
        return self.get(f"/api/v1/rag/documents/{document_id}/retrieval-readiness")

    def active_chunk(self, document_id):
        with self.Session() as session:
            return session.scalar(
                select(RagDocumentChunk).where(
                    RagDocumentChunk.document_id == UUID(document_id),
                    RagDocumentChunk.is_active.is_(True),
                ).limit(1)
            )

    def stored_path(self, document):
        digest = document["document_hash"]
        return self.root / digest[:2] / f"{digest}.pdf"

    # ------------------------------------------------------------- valid case

    def test_fully_approved_document_is_retrieval_ready(self):
        document = self.approved_chunked()
        response = self.validate(document["id"])
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["valid"], body["blocking_reasons"])
        self.assertEqual(body["chunk_version"], 1)
        self.assertTrue(body["chunks"])
        self.assertTrue(all(item["valid"] for item in body["chunks"]))
        self.assertEqual(body["retrieval_state"], "retrieval_ready")

        ready = self.readiness(document["id"])
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertTrue(ready.json()["retrieval_ready"], ready.json()["blocking_reasons"])
        self.assertEqual(ready.json()["state"], "retrieval_ready")

    def test_missing_chunks_is_not_retrieval_ready(self):
        document = self.approved_document()
        state = self.readiness(document["id"]).json()
        self.assertEqual(state["state"], "chunk_generation_pending")
        self.assertFalse(state["retrieval_ready"])
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertIn("no_chunks", body["blocking_reasons"])

    # ------------------------------------------------------------- integrity

    def test_invalid_document_hash_blocks(self):
        document = self.approved_chunked()
        with self.stored_path(document).open("ab") as handle:
            handle.write(b"tampered")
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertIn("integrity:stored_pdf_hash_mismatch", body["blocking_reasons"])

    def test_invalid_chunk_hash_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            chunk.chunk_text += " tampered"
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertIn("chunk_hash_mismatch", body["blocking_reasons"])

    def test_missing_page_reference_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            chunk.page_references = []
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("missing_page_reference", body["blocking_reasons"])

    def test_wrong_document_page_reference_blocks(self):
        document = self.approved_chunked()
        other = self.upload_document(content=make_pdf([
            {"text": "Warnings\nAnother document page for provenance checks."},
        ]))
        with self.Session() as session:
            other_page = session.scalar(
                select(RagDocumentPage).where(
                    RagDocumentPage.document_id == UUID(other["id"])
                )
            )
            chunk = session.scalar(select(RagDocumentChunk))
            chunk.page_references = [{
                "page_id": str(other_page.id),
                "page_number": other_page.page_number,
            }]
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("page_reference_not_in_document", body["blocking_reasons"])
        self.assertIn("anchor_page_not_referenced", body["blocking_reasons"])

    def test_stale_active_version_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            existing = session.scalar(select(RagDocumentChunk))
            session.add(RagDocumentChunk(
                document_id=existing.document_id,
                page_id=existing.page_id,
                chunk_index=999,
                chunk_version=0,
                is_active=True,
                chunk_text="stale active chunk content",
                token_count=4,
                section="Indications",
                section_type="indications",
                content_hash=chunk_content_hash("stale active chunk content"),
                page_number=existing.page_number,
            ))
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("stale_active_chunk_version", body["blocking_reasons"])

    def test_duplicate_active_chunk_blocks(self):
        document = self.approved_chunked()
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "DROP INDEX uq_rag_document_chunks_active_index"
            ))
        try:
            with self.Session() as session:
                existing = session.scalar(select(RagDocumentChunk))
                session.add(RagDocumentChunk(
                    document_id=existing.document_id,
                    page_id=existing.page_id,
                    chunk_index=existing.chunk_index,
                    chunk_version=99,
                    is_active=True,
                    chunk_text="duplicate active chunk content",
                    token_count=4,
                    section="Indications",
                    section_type="indications",
                    content_hash=chunk_content_hash("duplicate active chunk content"),
                    page_number=existing.page_number,
                ))
                session.commit()
            body = self.validate(document["id"]).json()
            self.assertIn("duplicate_active_chunk", body["blocking_reasons"])
        finally:
            with self.test_engine.begin() as connection:
                connection.execute(text(
                    "DELETE FROM rag_document_chunks WHERE chunk_version = 99"
                ))
                connection.execute(text(
                    "CREATE UNIQUE INDEX uq_rag_document_chunks_active_index "
                    "ON rag_document_chunks (document_id, chunk_index) "
                    "WHERE is_active"
                ))

    def test_generation_fingerprint_change_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            page = session.scalar(
                select(RagDocumentPage).order_by(RagDocumentPage.page_number)
            )
            page.extracted_text += "\nChanged after generation."
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("generation_fingerprint_stale", body["blocking_reasons"])
        self.assertEqual(self.readiness(document["id"]).json()["state"],
                         "superseded")

    def test_algorithm_version_change_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            chunk.chunking_algorithm_version = "0.0.0-legacy"
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("chunking_algorithm_version_stale", body["blocking_reasons"])

    def test_source_hash_change_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.document_hash = "f" * 64
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("source_pdf_hash_stale", body["blocking_reasons"])
        self.assertIn("generation_fingerprint_stale", body["blocking_reasons"])

    def test_medicine_link_change_blocks(self):
        document = self.approved_chunked()
        self.seed_medicine_link(document["id"])
        body = self.validate(document["id"]).json()
        self.assertIn("generation_fingerprint_stale", body["blocking_reasons"])
        self.assertIn("medicine_evidence_scope_mismatch", body["blocking_reasons"])

    # --------------------------------------------------------- medicine data

    def test_pending_and_rejected_links_are_never_verified_metadata(self):
        document = self.approved_chunked()
        pending_medicine_id, pending_link_id = self.seed_medicine_link(
            document["id"], status="pending_review", link_type="ingredient_level"
        )
        _, rejected_link_id = self.seed_medicine_link(
            document["id"], status="rejected", link_type="ingredient_level"
        )
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            metadata = copy.deepcopy(chunk.medicine_metadata)
            metadata["links"] = metadata["links"] + [
                {"link_id": str(pending_link_id), "link_type": "ingredient_level",
                 "medicine_id": pending_medicine_id, "ingredients": []},
                {"link_id": str(rejected_link_id), "link_type": "ingredient_level",
                 "medicine_id": pending_medicine_id, "ingredients": []},
            ]
            chunk.medicine_metadata = metadata
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("unapproved_medicine_link_in_metadata", body["blocking_reasons"])

    def test_missing_medicine_id_blocks(self):
        document = self.approved_chunked()
        _, link_id = self.seed_medicine_link(document["id"])
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            metadata = copy.deepcopy(chunk.medicine_metadata)
            metadata["links"].append({
                "link_id": str(link_id), "link_type": "product_level",
                "medicine_id": 999_999_999, "ingredients": [],
            })
            chunk.medicine_metadata = metadata
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("medicine_id_missing", body["blocking_reasons"])

    def test_ingredient_metadata_mismatch_blocks(self):
        document = self.approved_document()
        self.seed_medicine_link(document["id"])
        self.assertEqual(self.generate(document["id"]).status_code, 200)
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            metadata = copy.deepcopy(chunk.medicine_metadata)
            metadata["links"][0]["ingredients"][0]["strength_value"] = "999"
            chunk.medicine_metadata = metadata
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("medicine_ingredient_metadata_mismatch",
                      body["blocking_reasons"])

    def test_evidence_scope_mismatch_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            metadata = copy.deepcopy(chunk.medicine_metadata)
            metadata["evidence_scopes"] = ["product_specific"]
            chunk.medicine_metadata = metadata
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("medicine_evidence_scope_mismatch", body["blocking_reasons"])

    # ------------------------------------------------------------- governance

    def test_unapproved_document_blocks(self):
        document = self.upload_document(metadata=self.required_metadata())
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertTrue(any("document_not_approved" in reason
                            for reason in body["blocking_reasons"]),
                        body["blocking_reasons"])

    def test_expired_licence_blocks_and_changes_state(self):
        document = self.approved_chunked()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_expires_at = date.today() - timedelta(days=1)
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertTrue(any("licence_expired" in reason
                            for reason in body["blocking_reasons"]),
                        body["blocking_reasons"])
        ready = self.readiness(document["id"]).json()
        self.assertFalse(ready["retrieval_ready"])
        self.assertEqual(ready["state"], "not_retrieval_ready")

    def test_revoked_licence_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.licence_status = "revoked"
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertTrue(any("licence" in reason for reason in body["blocking_reasons"]))

    def test_missing_permission_scope_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            evidence = copy.deepcopy(stored.licence_evidence)
            evidence["permission_scopes"]["chunking"] = False
            stored.licence_evidence = evidence
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertIn("licence:permission_chunking_not_permitted",
                      body["blocking_reasons"])

    def test_unverified_source_blocks(self):
        document = self.approved_chunked()
        with self.Session() as session:
            stored = session.get(RagDocument, UUID(document["id"]))
            stored.source_verification_status = "unreviewed"
            session.commit()
        body = self.validate(document["id"]).json()
        self.assertFalse(body["valid"])
        self.assertTrue(any("source_not_verified" in reason
                            for reason in body["blocking_reasons"]),
                        body["blocking_reasons"])

    # ------------------------------------------------------------ authorization

    def test_validation_requires_authentication(self):
        document = self.approved_chunked()
        self.logout_client()
        self.assertEqual(self.validate(document["id"]).status_code, 401)
        self.assertEqual(self.readiness(document["id"]).status_code, 401)

    def test_validation_role_rules(self):
        document = self.approved_chunked()
        self.authenticate_as("read_only")
        self.assertEqual(self.readiness(document["id"]).status_code, 200)
        self.assertEqual(self.validate(document["id"]).status_code, 403)
        self.authenticate_as("reviewer")
        self.assertEqual(self.validate(document["id"]).status_code, 200)

    # -------------------------------------------------------------------- audit

    def test_repeated_validation_does_not_duplicate_audit(self):
        document = self.approved_chunked()
        self.assertEqual(self.validate(document["id"]).status_code, 200)
        self.assertEqual(self.validate(document["id"]).status_code, 200)
        with self.Session() as session:
            completed = session.scalars(
                select(RagDocumentReview).where(
                    RagDocumentReview.document_id == UUID(document["id"]),
                    RagDocumentReview.review_action == "chunk_validation_completed",
                )
            ).all()
            state_changes = session.scalars(
                select(RagDocumentReview).where(
                    RagDocumentReview.document_id == UUID(document["id"]),
                    RagDocumentReview.review_action == "retrieval_readiness_changed",
                )
            ).all()
        self.assertEqual(len(completed), 1)
        self.assertEqual(len(state_changes), 1)

        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            chunk.chunk_text += " tampered"
            session.commit()
        self.assertEqual(self.validate(document["id"]).status_code, 200)
        self.assertEqual(self.validate(document["id"]).status_code, 200)
        with self.Session() as session:
            failed = session.scalars(
                select(RagDocumentReview).where(
                    RagDocumentReview.document_id == UUID(document["id"]),
                    RagDocumentReview.review_action == "chunk_validation_failed",
                )
            ).all()
            state_changes = session.scalars(
                select(RagDocumentReview).where(
                    RagDocumentReview.document_id == UUID(document["id"]),
                    RagDocumentReview.review_action == "retrieval_readiness_changed",
                )
            ).all()
        self.assertEqual(len(failed), 1)
        # retrieval_ready -> chunk_validation_failed is a real state change
        self.assertEqual(len(state_changes), 2)


if __name__ == "__main__":
    unittest.main()
