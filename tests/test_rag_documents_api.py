"""API and database tests for the RAG document registry.

Runs against a disposable <configured database>_test database through the
shared authenticated test support. Uploaded files go to a temporary storage
root; the production database and data directory are never touched.
"""

import hashlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
    if path not in sys.path:
        sys.path.insert(0, path)

from tests.rag_support import (  # noqa: E402
    BACKEND_AVAILABLE,
    RagApiTestCase,
    make_pdf,
)

if BACKEND_AVAILABLE:
    from sqlalchemy import func, select

    from app.models import (
        Ingredient,
        Medicine,
        PriceHistory,
        RagDocument,
        RagDocumentPage,
    )


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class RagDocumentsApiTest(RagApiTestCase):
    def setUp(self):
        super().setUp()
        self.pdf = make_pdf([
            {"text": "Aspirin 500 mg tablet for pain and inflammation."},
            {"text": "Ibuprofen 200 mg tablet for pain."},
        ])

    def document_count(self) -> int:
        with self.Session() as session:
            return session.scalar(select(func.count()).select_from(RagDocument))

    def page_rows(self):
        with self.Session() as session:
            return session.scalars(
                select(RagDocumentPage).order_by(RagDocumentPage.page_number)
            ).all()

    def stored_files(self):
        return sorted(path for path in self.root.rglob("*") if path.is_file())

    # ------------------------------------------------------------- tests

    def test_upload_registers_document_and_extracts_pages(self):
        body = self.upload(content=self.pdf)
        self.assertEqual(body.status_code, 201, body.text)
        body = body.json()
        self.assertFalse(body["duplicate"])
        document = body["document"]
        expected_hash = hashlib.sha256(self.pdf).hexdigest()

        self.assertEqual(document["document_hash"], expected_hash)
        self.assertEqual(document["file_type"], "pdf")
        self.assertEqual(document["file_size_bytes"], len(self.pdf))
        self.assertEqual(document["extraction_status"], "completed")
        self.assertEqual(document["extraction_method"], "pymupdf")
        self.assertEqual(document["page_count"], 2)
        self.assertFalse(document["ocr_required"])
        self.assertEqual(document["licence_status"], "unreviewed")
        self.assertEqual(document["verification_status"], "pending_review")
        self.assertEqual(document["link_status"], "unlinked")
        self.assertIsNone(document["linked_medicine_ids"])
        self.assertEqual(body["extraction_summary"],
                         {"pages_extracted": 2, "pages_ocr_required": 0, "pages_failed": 0})

        stored = self.root / expected_hash[:2] / f"{expected_hash}.pdf"
        self.assertTrue(stored.is_file())
        self.assertEqual(stored.read_bytes(), self.pdf)

        pages = self.page_rows()
        self.assertEqual([page.page_number for page in pages], [1, 2])
        self.assertIn("Aspirin", pages[0].extracted_text)
        self.assertIn("Ibuprofen", pages[1].extracted_text)

    def test_duplicate_upload_is_idempotent(self):
        first = self.upload_document()
        response = self.upload()
        self.assertEqual(response.status_code, 200)
        second = response.json()
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["document"]["id"], first["id"])
        self.assertEqual(self.document_count(), 1)
        self.assertEqual(len(self.stored_files()), 1)

    def test_invalid_pdf_is_rejected(self):
        response = self.upload(content=b"this is not a pdf")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.document_count(), 0)
        self.assertEqual(self.stored_files(), [])

    def test_malformed_pdf_with_signature_is_rejected(self):
        response = self.upload(content=b"%PDF-1.4\nnot really a pdf")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.document_count(), 0)

    def test_oversized_pdf_is_rejected(self):
        with patch.dict(os.environ, {"RAG_MAX_DOCUMENT_BYTES": "10"}):
            response = self.upload()
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.document_count(), 0)

    def test_document_listing_and_filters(self):
        self.upload_document(metadata={"country": "India", "source_category": "A"})
        other = make_pdf([{"text": "Paracetamol 650 mg tablet for fever."}])
        self.upload_document(content=other, metadata={"country": "United States",
                                                     "source_category": "C"})

        listing = self.client.get("/api/v1/rag/documents").json()
        self.assertEqual(listing["total"], 2)
        self.assertEqual(listing["total_pages"], 1)

        paged = self.client.get("/api/v1/rag/documents",
                                params={"page": 1, "page_size": 1}).json()
        self.assertEqual(len(paged["items"]), 1)
        self.assertEqual(paged["total_pages"], 2)

        self.assertEqual(self.client.get(
            "/api/v1/rag/documents", params={"country": "India"}).json()["total"], 1)
        self.assertEqual(self.client.get(
            "/api/v1/rag/documents", params={"source_category": "C"}).json()["total"], 1)
        self.assertEqual(self.client.get(
            "/api/v1/rag/documents",
            params={"verification_status": "pending_review"}).json()["total"], 2)
        self.assertEqual(self.client.get(
            "/api/v1/rag/documents",
            params={"extraction_status": "completed"}).json()["total"], 2)

    def test_document_detail(self):
        document = self.upload_document()
        response = self.client.get(f"/api/v1/rag/documents/{document['id']}")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["id"], document["id"])
        self.assertEqual(body["extraction_summary"]["pages_extracted"], 2)
        self.assertNotIn("storage_path", body)

    def test_page_listing_and_pagination(self):
        document = self.upload_document()
        first = self.client.get(
            f"/api/v1/rag/documents/{document['id']}/pages"
        ).json()
        self.assertEqual(first["total"], 2)
        self.assertEqual([item["page_number"] for item in first["items"]], [1, 2])

        paged = self.client.get(
            f"/api/v1/rag/documents/{document['id']}/pages",
            params={"page": 2, "page_size": 1},
        ).json()
        self.assertEqual([item["page_number"] for item in paged["items"]], [2])

    def test_unknown_document_returns_404(self):
        missing = uuid4()
        self.assertEqual(
            self.client.get(f"/api/v1/rag/documents/{missing}").status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/v1/rag/documents/{missing}/pages").status_code, 404)

    def test_invalid_uuid_returns_422(self):
        self.assertEqual(
            self.client.get("/api/v1/rag/documents/not-a-uuid").status_code, 422)

    def test_metadata_is_preserved_and_stays_unverified(self):
        document = self.upload_document(metadata={
            "source_id": "TEST-001",
            "source_name": "Example Source",
            "source_url": "https://example.test/label",
            "source_category": "A",
            "document_title": "Example label",
            "country": "India",
            "jurisdiction": "India-CDSCO",
            "manufacturer": "Example Pharma",
            "brand_name": "Example Tablet",
            "document_type": "prescribing_information",
            "language": "en",
            "publication_date": "2018-08-21",
            "revision_date": "2025-10-13",
            "licence_information": "permission required",
        })
        self.assertEqual(document["source_id"], "TEST-001")
        self.assertEqual(document["source_name"], "Example Source")
        self.assertEqual(document["country"], "India")
        self.assertEqual(document["jurisdiction"], "India-CDSCO")
        self.assertEqual(document["document_type"], "prescribing_information")
        self.assertEqual(document["language"], "en")
        self.assertEqual(document["publication_date"], "2018-08-21")
        self.assertEqual(document["revision_date"], "2025-10-13")
        self.assertEqual(document["licence_information"], "permission required")
        self.assertEqual(document["licence_status"], "unreviewed")
        self.assertEqual(document["verification_status"], "pending_review")
        self.assertEqual(document["link_status"], "unlinked")

    def test_scanned_pdf_is_registered_with_ocr_flags(self):
        scanned = make_pdf([{"image": True}])
        document = self.upload_document(content=scanned)
        self.assertEqual(document["extraction_status"], "failed")
        self.assertTrue(document["ocr_required"])
        page = self.page_rows()[0]
        self.assertTrue(page.is_scanned)
        self.assertTrue(page.ocr_required)

    def test_partial_extraction_document(self):
        partial = make_pdf([{"text": "Usable medical text on page one."}, {}])
        document = self.upload_document(content=partial)
        self.assertEqual(document["extraction_status"], "partial")
        self.assertTrue(document["ocr_required"])
        self.assertEqual(len(self.page_rows()), 2)

    def test_medicine_tables_are_not_modified(self):
        with self.Session() as session:
            before = tuple(session.scalar(select(func.count()).select_from(model))
                           for model in (Medicine, Ingredient, PriceHistory))
        self.upload_document()
        with self.Session() as session:
            after = tuple(session.scalar(select(func.count()).select_from(model))
                          for model in (Medicine, Ingredient, PriceHistory))
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
