"""Storage and PDF-extraction tests for the RAG document foundation."""

import base64
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import pymupdf  # noqa: E402

from app.services.document_storage_service import (  # noqa: E402
    DocumentStorageService,
    DocumentTooLargeError,
    InvalidPdfError,
)
from app.services.pdf_extraction_service import (  # noqa: E402
    PAGE_COMPLETED,
    PAGE_OCR_REQUIRED,
    PdfExtractionService,
    validate_pdf_bytes,
)

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def make_pdf(pages: list[dict]) -> bytes:
    """Build a synthetic PDF. Each page: {'text': str, 'image': bool}."""
    document = pymupdf.open()
    for spec in pages:
        page = document.new_page()
        if spec.get("text"):
            page.insert_text((72, 72), spec["text"], fontsize=11)
        if spec.get("image"):
            page.insert_image(pymupdf.Rect(72, 120, 122, 170), stream=TINY_PNG)
    content = document.tobytes()
    document.close()
    return content


TEXT_PDF = make_pdf([{"text": "Aspirin 500 mg tablet for pain and inflammation."}])


class DocumentStorageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.storage = DocumentStorageService(root=self.root, max_file_bytes=1024 * 1024)

    def files(self):
        return sorted(path for path in self.root.rglob("*") if path.is_file())

    def test_valid_pdf_is_accepted(self):
        stored = self.storage.store_pdf(TEXT_PDF, "insert.pdf")
        self.assertTrue(stored.created)
        self.assertTrue(stored.path.is_file())
        self.assertEqual(stored.path.name, f"{stored.document_hash}.pdf")
        self.assertEqual(stored.path.parent.name, stored.document_hash[:2])

    def test_invalid_pdf_is_rejected(self):
        with self.assertRaises(InvalidPdfError):
            self.storage.store_pdf(b"not a pdf at all", "fake.pdf")

    def test_sha256_is_calculated_from_original_bytes(self):
        stored = self.storage.store_pdf(TEXT_PDF, "insert.pdf")
        self.assertEqual(stored.document_hash, hashlib.sha256(TEXT_PDF).hexdigest())

    def test_duplicate_content_is_detected_and_not_stored_twice(self):
        first = self.storage.store_pdf(TEXT_PDF, "insert.pdf")
        second = self.storage.store_pdf(TEXT_PDF, "renamed.pdf")
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.document_hash, second.document_hash)
        self.assertEqual(first.path, second.path)
        self.assertEqual(len(self.files()), 1)

    def test_different_content_gets_a_different_hash(self):
        other = make_pdf([{"text": "Ibuprofen 200 mg tablet for pain."}])
        first = self.storage.store_pdf(TEXT_PDF, "a.pdf")
        second = self.storage.store_pdf(other, "b.pdf")
        self.assertNotEqual(first.document_hash, second.document_hash)
        self.assertEqual(len(self.files()), 2)

    def test_original_bytes_remain_unchanged(self):
        stored = self.storage.store_pdf(TEXT_PDF, "insert.pdf")
        self.assertEqual(stored.path.read_bytes(), TEXT_PDF)

    def test_unsafe_filename_is_sanitized(self):
        self.assertEqual(
            DocumentStorageService.safe_original_filename("../../evil.pdf"), "evil.pdf"
        )
        self.assertEqual(
            DocumentStorageService.safe_original_filename("C:\\temp\\evil.pdf"), "evil.pdf"
        )
        self.assertEqual(DocumentStorageService.safe_original_filename(None), "document.pdf")

    def test_path_traversal_is_prevented(self):
        stored = self.storage.store_pdf(TEXT_PDF, "..\\..\\..\\evil.pdf")
        resolved = stored.path.resolve()
        self.assertTrue(resolved.is_relative_to(self.root.resolve()))
        self.assertEqual(stored.path.name, f"{stored.document_hash}.pdf")

    def test_oversized_file_is_rejected(self):
        storage = DocumentStorageService(root=self.root, max_file_bytes=len(TEXT_PDF) - 1)
        with self.assertRaises(DocumentTooLargeError):
            storage.store_pdf(TEXT_PDF, "insert.pdf")
        self.assertEqual(self.files(), [])


class PdfExtractionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.directory = Path(self._tmp.name)
        self.service = PdfExtractionService()

    def write(self, content: bytes, name="document.pdf") -> Path:
        path = self.directory / name
        path.write_bytes(content)
        return path

    def test_single_page_pdf(self):
        result = self.service.extract(self.write(TEXT_PDF))
        self.assertEqual(result.page_count, 1)
        self.assertEqual(result.extraction_status, "completed")
        self.assertEqual(result.pages[0].page_number, 1)
        self.assertIn("Aspirin", result.pages[0].text)

    def test_multi_page_pdf_and_page_numbering(self):
        path = self.write(make_pdf([
            {"text": "First page about aspirin."},
            {"text": "Second page about ibuprofen."},
            {"text": "Third page about paracetamol."},
        ]))
        result = self.service.extract(path)
        self.assertEqual([page.page_number for page in result.pages], [1, 2, 3])
        self.assertEqual(result.page_count, 3)
        self.assertEqual(result.extraction_status, "completed")

    def test_character_and_word_counts(self):
        result = self.service.extract(self.write(TEXT_PDF))
        page = result.pages[0]
        self.assertEqual(page.character_count, len(page.text))
        self.assertGreater(page.word_count, 3)

    def test_empty_page_is_flagged(self):
        path = self.write(make_pdf([{"text": "Usable text on the first page."}, {}]))
        result = self.service.extract(path)
        self.assertEqual(result.extraction_status, "partial")
        self.assertEqual(result.pages[0].extraction_status, PAGE_COMPLETED)
        self.assertEqual(result.pages[1].extraction_status, PAGE_OCR_REQUIRED)
        self.assertTrue(result.pages[1].ocr_required)
        self.assertTrue(result.ocr_required)

    def test_image_only_page_is_flagged_as_scanned(self):
        path = self.write(make_pdf([{"image": True}]))
        result = self.service.extract(path)
        page = result.pages[0]
        self.assertTrue(page.is_scanned)
        self.assertTrue(page.ocr_required)
        self.assertEqual(result.extraction_status, "failed")

    def test_pdfplumber_fallback_is_used(self):
        path = self.write(TEXT_PDF)
        with patch("app.services.pdf_extraction_service._page_text", return_value=""):
            result = self.service.extract(path)
        page = result.pages[0]
        self.assertEqual(page.extraction_method, "pdfplumber")
        self.assertIn("Aspirin", page.text)
        self.assertEqual(result.extraction_method, "pymupdf+pdfplumber")
        self.assertIn("pdfplumber fallback", page.extraction_warning)

    def test_malformed_pdf_is_handled_safely(self):
        result = self.service.extract(self.write(b"%PDF-1.4\nthis is not a real pdf"))
        self.assertEqual(result.extraction_status, "failed")
        self.assertIsNotNone(result.error_message)
        self.assertEqual(result.pages, [])

    def test_partial_extraction_preserves_successful_pages(self):
        path = self.write(make_pdf([
            {"text": "This page has usable medical text."},
            {},
        ]))
        result = self.service.extract(path)
        successful = [page for page in result.pages if page.extraction_status == PAGE_COMPLETED]
        self.assertEqual(len(successful), 1)
        self.assertIn("usable medical text", successful[0].text)
        self.assertEqual(len(result.pages), 2)

    def test_validate_pdf_bytes(self):
        self.assertTrue(validate_pdf_bytes(TEXT_PDF))
        self.assertFalse(validate_pdf_bytes(b"garbage"))
        self.assertFalse(validate_pdf_bytes(b"%PDF-1.4 but broken"))


if __name__ == "__main__":
    unittest.main()
