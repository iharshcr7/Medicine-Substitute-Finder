"""Section-aware chunking, versioning and chunk-eligibility tests."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

if BACKEND_AVAILABLE:
    from unittest.mock import patch
    from uuid import UUID

    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError

    from app.models import RagDocument, RagDocumentChunk, RagDocumentPage
    from app.services.rag_chunking_service import ChunkingError
    from app.utils.text_hash import chunk_content_hash


class ChunkingTest(RagApiTestCase):
    # ------------------------------------------------------------- helpers

    def generate(self, document_id, **overrides):
        payload = {
            "reason": "Chunking an approved document",
            "target_tokens": 600,
            "overlap_tokens": 75,
            **overrides,
        }
        return self.post(
            f"/api/v1/rag/documents/{document_id}/chunks/generate", payload
        )

    def chunks(self, document_id, **params):
        response = self.get(
            f"/api/v1/rag/documents/{document_id}/chunks",
            **{"page_size": 100, **params},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def approved_content(self, content, acknowledge=False):
        document = self.upload_document(metadata=self.required_metadata(), content=content)
        self.verify_licence(document["id"])
        self.verify_source(document["id"])
        response = self.approve(document["id"], acknowledge=acknowledge)
        self.assertEqual(response.status_code, 200, response.text)
        return document

    def generate_ok(self, document_id, **overrides):
        response = self.generate(document_id, **overrides)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # ------------------------------------------------------------- tests

    def test_short_section_creates_one_chunk(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        result = self.chunks(document["id"])
        self.assertEqual(result["total"], 2)  # Indications page + Warnings page
        section_types = {chunk["section_type"] for chunk in result["items"]}
        self.assertEqual(section_types, {"indications", "warnings"})

    def test_long_section_splits_into_multiple_chunks(self):
        text = "Indications\n" + "Pain and fever are treated with this medicine. " * 60
        document = self.approved_content(make_pdf([{"text": text}]))
        summary = self.generate_ok(document["id"], target_tokens=100, overlap_tokens=20)
        self.assertGreater(summary["chunks_created"], 1)
        result = self.chunks(document["id"], active_only=True)
        self.assertEqual(result["total"], summary["chunks_created"])

    def test_section_headings_are_preserved(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        items = self.chunks(document["id"])["items"]
        by_type = {chunk["section_type"]: chunk["section"] for chunk in items}
        self.assertEqual(by_type["indications"], "Indications")
        self.assertEqual(by_type["warnings"], "Warnings")

    def test_unknown_headings_remain_unknown(self):
        document = self.approved_content(
            make_pdf([{"text": "Special remarks\nSome unlabelled medical text."}])
        )
        self.generate_ok(document["id"])
        chunk = self.chunks(document["id"])["items"][0]
        self.assertEqual(chunk["section_type"], "unknown")

    def test_paragraph_boundaries_are_preserved(self):
        document = self.upload_document(metadata=self.required_metadata())
        with self.Session() as session:
            page = session.scalar(
                select(RagDocumentPage)
                .where(RagDocumentPage.document_id == document["id"])
                .order_by(RagDocumentPage.page_number)
            )
            page.extracted_text = ("Indications\nFirst paragraph about use.\n\n"
                                   "Second paragraph about use.")
            session.commit()
        self.verify_licence(document["id"])
        self.verify_source(document["id"])
        self.approve(document["id"])
        self.generate_ok(document["id"])
        chunk = self.chunks(document["id"])["items"][0]
        self.assertIn("First paragraph about use.\n\nSecond paragraph about use.",
                      chunk["chunk_text"])

    def test_chunk_size_is_configurable(self):
        text = "Indications\n" + "This medicine helps with pain and fever. " * 80
        document = self.approved_content(make_pdf([{"text": text}]))
        small = self.generate_ok(document["id"], target_tokens=100)
        large = self.generate_ok(document["id"], target_tokens=400)
        self.assertGreater(small["chunks_created"], large["chunks_created"])

    def test_overlap_is_configurable(self):
        sentences = [f"Sentence number {index} has eight words in total." for index in range(1, 21)]
        document = self.approved_content(make_pdf([{"text": " ".join(sentences)}]))
        self.generate_ok(document["id"], target_tokens=100, overlap_tokens=30)
        items = sorted(self.chunks(document["id"], active_only=True)["items"],
                       key=lambda chunk: chunk["chunk_index"])
        self.assertGreater(len(items), 1)
        first_sentence = items[1]["chunk_text"].split(". ")[0] + "."
        self.assertIn(first_sentence, items[0]["chunk_text"])

        document_no_overlap = self.approved_content(make_pdf([
            {"text": " ".join(sentences) + " Unique trailing text for the second upload."}
        ]))
        self.generate_ok(document_no_overlap["id"], target_tokens=100, overlap_tokens=0)
        no_overlap = sorted(
            self.chunks(document_no_overlap["id"], active_only=True)["items"],
            key=lambda chunk: chunk["chunk_index"],
        )
        first_sentence_no_overlap = no_overlap[1]["chunk_text"].split(". ")[0] + "."
        self.assertNotIn(first_sentence_no_overlap, no_overlap[0]["chunk_text"])

    def test_empty_pages_do_not_generate_chunks(self):
        content = make_pdf([
            {"text": "Indications\nUsable text that is long enough to extract."}, {}
        ])
        document = self.approved_content(content, acknowledge=True)
        summary = self.generate_ok(document["id"])
        self.assertEqual(summary["pages_used"], 1)
        self.assertEqual(summary["pages_excluded"], 1)
        self.assertEqual(self.chunks(document["id"])["total"], 1)

    def test_ocr_required_pages_do_not_generate_chunks(self):
        content = make_pdf([
            {"text": "Warnings\nUsable text that is long enough to extract."},
            {"image": True},
        ])
        document = self.approved_content(content, acknowledge=True)
        summary = self.generate_ok(document["id"])
        self.assertEqual(summary["pages_used"], 1)
        self.assertEqual(summary["pages_excluded"], 1)

    def test_rejected_document_cannot_generate_chunks(self):
        document = self.upload_document()
        self.post(f"/api/v1/rag/documents/{document['id']}/review/reject",
                  {"reason": "Bad document"})
        self.assertEqual(self.generate(document["id"]).status_code, 400)

    def test_unapproved_document_cannot_generate_chunks(self):
        document = self.upload_document()
        self.assertEqual(self.generate(document["id"]).status_code, 400)

    def test_chunk_hashes_are_deterministic(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        first = {chunk["chunk_index"]: chunk["content_hash"]
                 for chunk in self.chunks(document["id"], chunk_version=1)["items"]}
        self.generate_ok(document["id"])
        second = {chunk["chunk_index"]: chunk["content_hash"]
                  for chunk in self.chunks(document["id"], chunk_version=2)["items"]}
        self.assertEqual(first, second)
        for chunk in self.chunks(document["id"], chunk_version=2)["items"]:
            self.assertEqual(chunk["content_hash"], chunk_content_hash(chunk["chunk_text"]))

    def test_regeneration_creates_traceable_versions(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        first_texts = {chunk["chunk_index"]: chunk["chunk_text"]
                       for chunk in self.chunks(document["id"], chunk_version=1)["items"]}
        summary = self.generate_ok(document["id"])
        self.assertEqual(summary["chunk_version"], 2)
        self.assertEqual(summary["chunks_deactivated"], len(first_texts))
        active = self.chunks(document["id"], active_only=True)["items"]
        self.assertTrue(all(chunk["chunk_version"] == 2 for chunk in active))
        version_one = self.chunks(document["id"], chunk_version=1)["items"]
        self.assertTrue(all(chunk["is_active"] is False for chunk in version_one))
        self.assertEqual({chunk["chunk_index"]: chunk["chunk_text"]
                          for chunk in version_one}, first_texts)

    def test_page_provenance_is_accurate(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        with self.Session() as session:
            pages = {page.id: page for page in session.scalars(
                select(RagDocumentPage)
            )}
            chunks = session.scalars(select(RagDocumentChunk)).all()
        self.assertTrue(chunks)
        for chunk in chunks:
            page = pages[chunk.page_id]
            self.assertEqual(chunk.page_number, page.page_number)
            self.assertEqual(page.document_id, chunk.document_id)

    def test_revoked_document_deactivates_chunks(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        self.post(f"/api/v1/rag/documents/{document['id']}/review/revoke",
                  {"reason": "Revoked"})
        with self.Session() as session:
            active = session.scalars(
                select(RagDocumentChunk).where(RagDocumentChunk.is_active.is_(True))
            ).all()
        self.assertEqual(active, [])
        evaluation = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertFalse(evaluation["eligible"])
        self.assertEqual(evaluation["chunks"]["eligible"], 0)

    def test_inactive_chunk_is_ineligible(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        self.generate_ok(document["id"])
        evaluation = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertGreater(
            evaluation["chunks"]["ineligibility_reasons"].get("chunk_inactive", 0), 0
        )

    def test_ocr_page_chunk_is_ineligible(self):
        content = make_pdf([
            {"text": "Warnings\nUsable text that is long enough to extract."},
            {"image": True},
        ])
        document = self.approved_content(content, acknowledge=True)
        self.generate_ok(document["id"])
        with self.Session() as session:
            ocr_page = session.scalar(
                select(RagDocumentPage).where(RagDocumentPage.ocr_required.is_(True))
            )
            session.add(RagDocumentChunk(
                document_id=ocr_page.document_id,
                page_id=ocr_page.id,
                chunk_index=999,
                chunk_version=99,
                is_active=True,
                chunk_text="placeholder text for the scanned page",
                token_count=6,
                section=None,
                section_type="unknown",
                content_hash=chunk_content_hash("placeholder text for the scanned page"),
                page_number=ocr_page.page_number,
            ))
            session.commit()
        evaluation = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertGreater(
            evaluation["chunks"]["ineligibility_reasons"].get("page_not_usable", 0), 0
        )

    def test_tampered_chunk_hash_is_ineligible(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        with self.Session() as session:
            chunk = session.scalar(select(RagDocumentChunk))
            chunk.chunk_text += " tampered"
            session.commit()
        evaluation = self.get(
            f"/api/v1/rag/documents/{document['id']}/eligibility"
        ).json()
        self.assertGreater(
            evaluation["chunks"]["ineligibility_reasons"].get("content_hash_mismatch", 0),
            0,
        )


    # ------------------------------------------------------------- provenance

    def test_cross_page_section_keeps_all_page_references(self):
        content = make_pdf([
            {"text": "Indications\nFirst part of the same section."},
            {"text": "Second part continues without a heading."},
        ])
        document = self.approved_content(content)
        self.generate_ok(document["id"])
        items = self.chunks(document["id"], active_only=True)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(
            [reference["page_number"] for reference in items[0]["page_references"]],
            [1, 2],
        )
        self.assertEqual(items[0]["page_number"], 1)

    def test_section_hierarchy_is_recorded(self):
        content = make_pdf([{"text": (
            "2. Warnings and precautions\nBe careful with this medicine.\n"
            "2.1 Dosage and administration\nTake one tablet daily."
        )}])
        document = self.approved_content(content)
        self.generate_ok(document["id"])
        items = self.chunks(document["id"], active_only=True)["items"]
        by_type = {chunk["section_type"]: chunk for chunk in items}
        self.assertEqual(
            by_type["warnings"]["section_hierarchy"],
            ["2. Warnings and precautions"],
        )
        self.assertEqual(
            by_type["dosage_and_administration"]["section_hierarchy"],
            ["2. Warnings and precautions", "2.1 Dosage and administration"],
        )

    def test_chunk_provenance_is_complete(self):
        document = self.approved_document()
        summary = self.generate_ok(document["id"])
        chunk = self.chunks(document["id"], active_only=True)["items"][0]
        self.assertEqual(chunk["source_pdf_hash"], document["document_hash"])
        self.assertEqual(chunk["normalization_version"], summary["normalization_version"])
        self.assertEqual(
            chunk["chunking_algorithm_version"], summary["chunking_algorithm_version"]
        )
        self.assertEqual(
            chunk["generation_fingerprint"], summary["generation_fingerprint"]
        )
        self.assertTrue(chunk["page_references"])
        self.assertEqual(chunk["char_count"], len(chunk["chunk_text"]))
        detail = self.get(
            f"/api/v1/rag/documents/{document['id']}/chunks/{chunk['id']}"
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["id"], chunk["id"])

    def test_chunk_detail_is_scoped_to_document(self):
        first = self.approved_document()
        second = self.approved_document(content=make_pdf([
            {"text": "Warnings\nA different document used to test scoping."},
        ]))
        self.generate_ok(first["id"])
        chunk = self.chunks(first["id"], active_only=True)["items"][0]
        response = self.get(
            f"/api/v1/rag/documents/{second['id']}/chunks/{chunk['id']}"
        )
        self.assertEqual(response.status_code, 404)

    def test_only_approved_medicine_links_are_attached(self):
        document = self.approved_document()
        _, approved_link_id = self.seed_medicine_link(document["id"])
        _, pending_link_id = self.seed_medicine_link(
            document["id"], status="pending_review", link_type="ingredient_level"
        )
        _, rejected_link_id = self.seed_medicine_link(
            document["id"], status="rejected", link_type="ingredient_level"
        )
        self.generate_ok(document["id"])
        metadata = self.chunks(
            document["id"], active_only=True
        )["items"][0]["medicine_metadata"]
        link_ids = {item["link_id"] for item in metadata["links"]}
        self.assertEqual(link_ids, {str(approved_link_id)})
        self.assertNotIn(str(pending_link_id), link_ids)
        self.assertNotIn(str(rejected_link_id), link_ids)
        self.assertEqual(metadata["evidence_scopes"], ["product_specific"])

    def test_no_approved_link_keeps_general_evidence_only(self):
        document = self.approved_document()
        self.seed_medicine_link(document["id"], status="pending_review")
        self.generate_ok(document["id"])
        metadata = self.chunks(
            document["id"], active_only=True
        )["items"][0]["medicine_metadata"]
        self.assertEqual(metadata, {"evidence_scopes": ["general"], "links": []})

    def test_chunk_version_history_endpoint(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        self.generate_ok(document["id"])
        body = self.get(
            f"/api/v1/rag/documents/{document['id']}/chunk-versions"
        ).json()
        self.assertEqual(body["current_version"], 2)
        self.assertEqual([item["chunk_version"] for item in body["items"]], [2, 1])
        self.assertTrue(body["items"][0]["is_current"])
        self.assertFalse(body["items"][1]["is_current"])
        self.assertEqual(body["items"][1]["active_chunks"], 0)

    def test_failed_generation_rolls_back_activation(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        with patch(
            "app.services.rag_chunking_service.split_spans",
            side_effect=ChunkingError("forced failure"),
        ):
            response = self.generate(document["id"])
        self.assertEqual(response.status_code, 400, response.text)
        with self.Session() as session:
            chunks = session.scalars(select(RagDocumentChunk)).all()
            active = [chunk for chunk in chunks if chunk.is_active]
        self.assertEqual({chunk.chunk_version for chunk in chunks}, {1})
        self.assertTrue(active)
        self.assertTrue(all(chunk.chunk_version == 1 for chunk in active))

    def test_duplicate_active_chunk_is_rejected_by_database(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        with self.Session() as session:
            existing = session.scalar(
                select(RagDocumentChunk).where(RagDocumentChunk.is_active.is_(True))
            )
            session.add(RagDocumentChunk(
                document_id=existing.document_id,
                page_id=existing.page_id,
                chunk_index=existing.chunk_index,
                chunk_version=99,
                is_active=True,
                chunk_text="duplicate active chunk",
                token_count=3,
                section="Indications",
                section_type="indications",
                content_hash=chunk_content_hash("duplicate active chunk"),
                page_number=existing.page_number,
            ))
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

    def test_regeneration_after_extraction_change_supersedes_previous(self):
        document = self.approved_document()
        self.generate_ok(document["id"])
        with self.Session() as session:
            page = session.scalar(
                select(RagDocumentPage)
                .where(RagDocumentPage.document_id == UUID(document["id"]))
                .order_by(RagDocumentPage.page_number)
            )
            page.extracted_text += "\nAdditional extracted sentence."
            session.commit()
        summary = self.generate_ok(document["id"])
        self.assertEqual(summary["chunk_version"], 2)
        with self.Session() as session:
            version_one = session.scalars(
                select(RagDocumentChunk).where(RagDocumentChunk.chunk_version == 1)
            ).all()
        self.assertTrue(version_one)
        self.assertTrue(all(chunk.is_active is False for chunk in version_one))
        self.assertTrue(all(chunk.superseded_at is not None for chunk in version_one))


if __name__ == "__main__":
    unittest.main()
