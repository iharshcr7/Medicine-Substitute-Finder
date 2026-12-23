"""OCR processing, pharmaceutical validation, review and invalidation tests.

Unit tests use Pillow images and a fake engine. Integration tests use the real
local Tesseract engine when it is installed; they never need the internet.
"""

import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, make_pdf  # noqa: E402

import pymupdf  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app.services.ocr_engine import (  # noqa: E402
    OcrEngineError,
    OcrEngineResult,
    OcrTimeoutError,
    OcrUnavailableError,
    TesseractOcrEngine,
)
from app.services.ocr_validation_service import validate_ocr_text  # noqa: E402

if BACKEND_AVAILABLE:
    from sqlalchemy import select

    from app.models import RagDocumentChunk, RagDocumentPage, RagDocumentReview


FONT_PATH = Path(r"C:\Windows\Fonts\arial.ttf")


def _font(size: int):
    if FONT_PATH.is_file():
        return ImageFont.truetype(str(FONT_PATH), size)
    return ImageFont.load_default()


def text_image(lines: list[str], size=(1000, 400)) -> Image.Image:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = _font(42)
    for index, line in enumerate(lines):
        draw.text((30, 30 + index * 70), line, font=font, fill="black")
    return image


def scanned_pdf(lines: list[str], *, rotation: int = 0) -> bytes:
    """An image-only PDF page containing rendered text (no native text)."""
    buffer = io.BytesIO()
    text_image(lines).save(buffer, format="PNG")
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_image(pymupdf.Rect(30, 30, 582, 300), stream=buffer.getvalue())
    if rotation:
        page.set_rotation(rotation)
    content = document.tobytes()
    document.close()
    return content


class FakeOcrEngine:
    name = "fake"
    version = "1.0-test"
    available = True

    def __init__(self, text="Indications\nParacetamol 500 mg\nTake one tablet daily.",
                 confidence=95.0, fail_calls=(), timeout_calls=(),
                 empty_calls=()):
        self.text = text
        self.confidence = confidence
        self.fail_calls = set(fail_calls)
        self.timeout_calls = set(timeout_calls)
        self.empty_calls = set(empty_calls)
        self.calls = 0

    def extract(self, image, *, language=None, timeout=None):
        self.calls += 1
        if self.calls in self.timeout_calls:
            raise OcrTimeoutError("fake OCR timeout")
        if self.calls in self.fail_calls:
            raise OcrEngineError("fake OCR failure")
        text = "" if self.calls in self.empty_calls else self.text
        return OcrEngineResult(
            text=text,
            confidence=self.confidence,
            engine=self.name,
            engine_version=self.version,
            language=language or "eng",
            word_count=len(text.split()),
        )


class OcrEngineTest(unittest.TestCase):
    def test_engine_availability_and_version(self):
        engine = TesseractOcrEngine()
        if engine.available:
            self.assertIn("tesseract", (engine.version or "").lower())
        else:
            with self.assertRaises(OcrUnavailableError):
                engine.extract(Image.new("RGB", (10, 10), "white"))

    def test_missing_dependency_is_reported_gracefully(self):
        with patch("app.services.ocr_engine._pytesseract_module", return_value=None), \
                patch("app.services.ocr_engine.tesseract_binary", return_value=None):
            engine = TesseractOcrEngine()
            self.assertFalse(engine.available)
            with self.assertRaises(OcrUnavailableError):
                engine.extract(Image.new("RGB", (10, 10), "white"))

    @unittest.skipUnless(TesseractOcrEngine().available, "Tesseract is not installed")
    def test_real_tesseract_integration(self):
        engine = TesseractOcrEngine()
        result = engine.extract(
            text_image(["PARACETAMOL 500 mg", "Take one tablet daily"]),
            timeout=60,
        )
        self.assertIn("PARACETAMOL", result.text.upper())
        self.assertIn("500", result.text)
        self.assertIsNotNone(result.confidence)
        self.assertGreater(result.confidence, 0)
        self.assertEqual(result.engine, "tesseract")
        self.assertIn("tesseract", (result.engine_version or "").lower())


class OcrValidationTest(unittest.TestCase):
    DOCUMENT = SimpleNamespace(
        active_ingredients=["Paracetamol"], brand_name="Acme Tablet",
        manufacturer="Acme Pharma",
    )

    def codes(self, text):
        return [warning["code"] for warning in validate_ocr_text(text)]

    def test_decimal_strengths_are_preserved_and_not_flagged(self):
        for text in ("0.5 mg", "5 mg", "50 mg", "250 mg", "125/31.25 mg"):
            warnings = validate_ocr_text(text)
            self.assertFalse(
                [w for w in warnings if w["code"] == "ocr_ambiguous_numeric_characters"],
                (text, warnings),
            )

    def test_combination_strength_with_slash_is_not_flagged(self):
        self.assertNotIn(
            "ocr_possible_missing_slash", self.codes("Amoxycillin 125/31.25 mg")
        )

    def test_missing_slash_is_flagged(self):
        self.assertIn("ocr_possible_missing_slash", self.codes("125 31.25 mg"))

    def test_character_confusions_are_flagged(self):
        self.assertIn("ocr_ambiguous_numeric_characters", self.codes("5O mg"))
        self.assertIn("ocr_ambiguous_numeric_characters", self.codes("l0 mg"))

    def test_possible_missing_decimal_is_flagged(self):
        self.assertIn("ocr_possible_missing_decimal", self.codes("05 mg"))

    def test_mg_mcg_ambiguity_is_flagged(self):
        self.assertIn("ocr_mg_mcg_ambiguity", self.codes("5 mg and 250 mcg"))

    def test_orphan_decimal_in_dosage_is_flagged(self):
        self.assertIn("ocr_orphan_decimal_point", self.codes("Take 5. mg daily"))

    def test_ingredient_name_near_miss_is_flagged(self):
        warnings = validate_ocr_text(
            "Paracetamoi 500 mg", document=self.DOCUMENT
        )
        self.assertIn("ocr_possible_name_error", [w["code"] for w in warnings])

    def test_exact_ingredient_name_is_not_flagged(self):
        warnings = validate_ocr_text(
            "Paracetamol 500 mg", document=self.DOCUMENT
        )
        self.assertNotIn("ocr_possible_name_error", [w["code"] for w in warnings])

    def test_validation_never_changes_the_text(self):
        text = "Take 5O mg twice daily"
        validate_ocr_text(text)
        self.assertEqual(text, "Take 5O mg twice daily")


if BACKEND_AVAILABLE:

    class OcrWorkflowTest(RagApiTestCase):
        # --------------------------------------------------------- helpers

        def scanned_document(self, lines=None, **metadata):
            return self.upload_document(
                metadata=self.required_metadata(**metadata),
                content=scanned_pdf(lines or [
                    "Indications", "Paracetamol 500 mg", "Take one tablet daily",
                ]),
            )

        def process(self, document_id, *, engine=None, **payload):
            engine = engine or FakeOcrEngine()
            with patch(
                "app.services.ocr_service.get_ocr_engine", return_value=engine
            ):
                return self.post(
                    f"/api/v1/rag/documents/{document_id}/ocr/process",
                    {"reason": "OCR processing test", **payload},
                )

        def reprocess(self, document_id, page_id, *, engine=None):
            engine = engine or FakeOcrEngine()
            with patch(
                "app.services.ocr_service.get_ocr_engine", return_value=engine
            ):
                return self.post(
                    f"/api/v1/rag/documents/{document_id}/pages/{page_id}"
                    f"/ocr/reprocess",
                    {"reason": "OCR reprocess test"},
                )

        def review(self, document_id, page_id, payload):
            return self.client.patch(
                f"/api/v1/rag/documents/{document_id}/pages/{page_id}/ocr/review",
                json=payload,
            )

        def detail(self, document_id, page_id):
            return self.get(
                f"/api/v1/rag/documents/{document_id}/pages/{page_id}/ocr"
            )

        def status(self, document_id, **params):
            return self.get(
                f"/api/v1/rag/documents/{document_id}/ocr/status", **params
            )

        def process_ok(self, document_id, **kwargs):
            response = self.process(document_id, **kwargs)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        def page_id(self, document_id) -> str:
            with self.Session() as session:
                return str(session.scalar(
                    select(RagDocumentPage.id).where(
                        RagDocumentPage.document_id == UUID(document_id),
                        RagDocumentPage.ocr_required.is_(True),
                    ).order_by(RagDocumentPage.page_number)
                ))

        # ----------------------------------------------------------- engine

        def test_native_text_document_has_no_ocr_work(self):
            document = self.upload_document(metadata=self.required_metadata())
            response = self.process(document["id"])
            self.assertEqual(response.status_code, 400, response.text)
            self.assertIn("no pages that require OCR", response.json()["detail"])

        def test_image_only_page_is_ocred_and_metadata_recorded(self):
            document = self.scanned_document()
            result = self.process_ok(document["id"])
            self.assertEqual(result["pages_processed"], 1)
            self.assertEqual(result["pages_failed"], 0)
            self.assertEqual(result["engine"], "fake")
            self.assertEqual(result["engine_version"], "1.0-test")
            page = result["pages"][0]
            self.assertEqual(page["ocr_status"], "completed")
            self.assertEqual(page["ocr_review_status"], "pending_review")
            detail = self.detail(document["id"], page["page_id"]).json()
            self.assertEqual(detail["ocr_engine"], "fake")
            self.assertEqual(detail["ocr_engine_version"], "1.0-test")
            self.assertEqual(detail["ocr_confidence"], 95.0)
            self.assertEqual(detail["ocr_version"], 1)
            self.assertFalse(detail["usable"])

        def test_mixed_pdf_only_scanned_page_is_ocred(self):
            content = make_pdf([
                {"text": "Indications\nNative text page that needs no OCR."},
                {"image": True},
            ])
            document = self.upload_document(
                metadata=self.required_metadata(), content=content,
            )
            result = self.process_ok(document["id"])
            self.assertEqual(result["pages_targeted"], 1)
            self.assertEqual(result["pages_processed"], 1)

        def test_multi_page_scanned_document(self):
            content = pymupdf.open()
            for lines in (["Indications", "Paracetamol 500 mg"],
                          ["Warnings", "Do not exceed the dose"]):
                buffer = io.BytesIO()
                text_image(lines).save(buffer, format="PNG")
                page = content.new_page(width=612, height=792)
                page.insert_image(pymupdf.Rect(30, 30, 582, 300),
                                  stream=buffer.getvalue())
            two_pages = content.tobytes()
            content.close()
            document = self.upload_document(
                metadata=self.required_metadata(), content=two_pages,
            )
            result = self.process_ok(document["id"])
            self.assertEqual(result["pages_processed"], 2)
            self.assertEqual(
                len(self.status(document["id"]).json()["pages"]), 2
            )

        def test_rotated_page_is_processed(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Indications", "Rotated scanned page"],
                                    rotation=90),
            )
            result = self.process_ok(document["id"])
            self.assertEqual(result["pages_processed"], 1)

        def test_empty_ocr_result_is_a_failure(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Empty output page"]),
            )
            result = self.process_ok(
                document["id"], engine=FakeOcrEngine(empty_calls=(1,)),
            )
            self.assertEqual(result["pages_processed"], 0)
            self.assertEqual(result["pages_failed"], 1)
            self.assertEqual(result["failures"][0]["error_type"], "OcrEngineError")
            detail = self.detail(document["id"], self.page_id(document["id"])).json()
            self.assertEqual(detail["ocr_status"], "failed")

        def test_one_failed_page_does_not_corrupt_other_pages(self):
            content = pymupdf.open()
            for lines in (["Indications", "First page"], ["Warnings", "Second page"]):
                buffer = io.BytesIO()
                text_image(lines).save(buffer, format="PNG")
                page = content.new_page(width=612, height=792)
                page.insert_image(pymupdf.Rect(30, 30, 582, 300),
                                  stream=buffer.getvalue())
            payload = content.tobytes()
            content.close()
            document = self.upload_document(
                metadata=self.required_metadata(), content=payload,
            )
            result = self.process_ok(
                document["id"], engine=FakeOcrEngine(fail_calls=(2,)),
            )
            self.assertEqual(result["pages_processed"], 1)
            self.assertEqual(result["pages_failed"], 1)
            statuses = {
                item["ocr_status"]
                for item in self.status(document["id"]).json()["pages"]
            }
            self.assertIn("completed", statuses)
            self.assertIn("failed", statuses)

        def test_timeout_is_recorded(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Timeout page"]),
            )
            result = self.process_ok(
                document["id"], engine=FakeOcrEngine(timeout_calls=(1,)),
            )
            self.assertEqual(result["failures"][0]["error_type"], "OcrTimeoutError")

        def test_oversized_rendered_page_fails_safely(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Oversized page"]),
            )
            with patch("app.services.ocr_service.OCR_MAX_IMAGE_PIXELS", 1):
                result = self.process_ok(document["id"])
            self.assertEqual(result["pages_failed"], 1)
            self.assertIn("pixel limit", result["failures"][0]["error"])

        # ------------------------------------------------------- confidence

        def test_high_confidence_waits_for_review(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["High confidence page"]),
            )
            result = self.process_ok(
                document["id"], engine=FakeOcrEngine(confidence=95),
            )
            self.assertEqual(result["pages"][0]["ocr_status"], "completed")
            self.assertEqual(
                result["pages"][0]["ocr_review_status"], "pending_review"
            )

        def test_medium_confidence_requires_review(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Medium confidence page"]),
            )
            result = self.process_ok(
                document["id"], engine=FakeOcrEngine(confidence=75),
            )
            self.assertEqual(result["pages"][0]["confidence_tier"], "medium")
            self.assertEqual(result["pages"][0]["ocr_status"], "low_confidence")
            self.assertEqual(
                result["pages"][0]["ocr_review_status"], "review_required"
            )

        def test_low_confidence_requires_review(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Low confidence page"]),
            )
            result = self.process_ok(
                document["id"], engine=FakeOcrEngine(confidence=40),
            )
            self.assertEqual(result["pages"][0]["confidence_tier"], "low")
            self.assertEqual(
                result["pages"][0]["ocr_review_status"], "review_required"
            )

        def test_critical_warning_forces_review_at_high_confidence(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Dangerous ambiguity"]),
            )
            result = self.process_ok(
                document["id"],
                engine=FakeOcrEngine(text="Take 5O mg daily", confidence=99),
            )
            self.assertEqual(result["pages"][0]["ocr_status"], "low_confidence")
            self.assertEqual(
                result["pages"][0]["ocr_review_status"], "review_required"
            )

        # ----------------------------------------------------------- review

        def _processed_page(self):
            document = self.scanned_document()
            self.process_ok(document["id"])
            return document, self.page_id(document["id"])

        def test_manual_approval_makes_text_usable(self):
            document, page_id = self._processed_page()
            response = self.review(document["id"], page_id, {
                "decision": "approve", "reason": "Checked against the source page",
                "notes": "Strength matches",
            })
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["ocr_review_status"], "approved")
            self.assertTrue(body["usable"])
            self.assertIn("Paracetamol 500 mg", body["effective_text"])
            with self.Session() as session:
                review = session.scalar(
                    select(RagDocumentReview).where(
                        RagDocumentReview.review_action == "ocr_review_completed"
                    )
                )
            self.assertIsNotNone(review)

        def test_manual_rejection_keeps_text_unusable(self):
            document, page_id = self._processed_page()
            response = self.review(document["id"], page_id, {
                "decision": "reject", "reason": "Illegible strength",
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["ocr_review_status"], "rejected")
            self.assertFalse(response.json()["usable"])
            with self.Session() as session:
                review = session.scalar(
                    select(RagDocumentReview).where(
                        RagDocumentReview.review_action == "ocr_text_rejected"
                    )
                )
            self.assertIsNotNone(review)

        def test_manual_correction_preserves_original_ocr(self):
            document, page_id = self._processed_page()
            original = self.detail(document["id"], page_id).json()["ocr_text"]
            corrected = "Indications\nParacetamol 500 mg\nTake one tablet daily after food."
            response = self.review(document["id"], page_id, {
                "decision": "correct", "reason": "Fixed dosing sentence",
                "corrected_text": corrected,
            })
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["ocr_text"], original)
            self.assertEqual(body["corrected_text"], corrected)
            self.assertEqual(body["ocr_review_status"], "review_required")
            self.assertEqual(len(body["corrections"]), 1)
            with self.Session() as session:
                review = session.scalar(
                    select(RagDocumentReview).where(
                        RagDocumentReview.review_action == "ocr_text_corrected"
                    )
                )
            self.assertIsNotNone(review)
            self.assertNotIn("Paracetamol 500 mg", review.review_reason)

            approved = self.review(document["id"], page_id, {
                "decision": "approve", "reason": "Correction checked",
            }).json()
            self.assertEqual(approved["effective_text"], corrected)

        def test_correction_cannot_overwrite_with_identical_text(self):
            document, page_id = self._processed_page()
            current = self.detail(document["id"], page_id).json()["ocr_text"]
            response = self.review(document["id"], page_id, {
                "decision": "correct", "reason": "No change",
                "corrected_text": current,
            })
            self.assertEqual(response.status_code, 400)

        def test_review_of_native_page_is_rejected(self):
            document = self.upload_document(metadata=self.required_metadata())
            with self.Session() as session:
                page_id = session.scalar(select(RagDocumentPage.id))
            response = self.review(document["id"], str(page_id), {
                "decision": "approve", "reason": "Should fail",
            })
            self.assertEqual(response.status_code, 400)

        def test_invalid_page_id_is_404(self):
            document = self.scanned_document()
            response = self.detail(document["id"], uuid4())
            self.assertEqual(response.status_code, 404)

        def test_page_from_another_document_is_404(self):
            first = self.scanned_document()
            second = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["Different scanned page"]),
            )
            response = self.detail(second["id"], self.page_id(first["id"]))
            self.assertEqual(response.status_code, 404)

        def test_reprocess_preserves_previous_run(self):
            document, page_id = self._processed_page()
            response = self.reprocess(document["id"], page_id)
            self.assertEqual(response.status_code, 200, response.text)
            detail = self.detail(document["id"], page_id).json()
            self.assertEqual(detail["ocr_version"], 2)
            self.assertEqual(len(detail["previous_runs"]), 1)
            self.assertTrue(detail["previous_runs"][0]["text_hash"])

        def test_failed_reprocess_preserves_approved_result(self):
            document, page_id = self._processed_page()
            self.assertEqual(self.review(document["id"], page_id, {
                "decision": "approve", "reason": "OCR checked",
            }).status_code, 200)
            response = self.reprocess(
                document["id"], page_id,
                engine=FakeOcrEngine(fail_calls=(1,)),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["pages_failed"], 1)
            detail = self.detail(document["id"], page_id).json()
            self.assertEqual(detail["ocr_status"], "completed")
            self.assertEqual(detail["ocr_review_status"], "approved")
            self.assertIsNotNone(detail["last_failure"])

        # --------------------------------------------------------- preview

        def test_page_preview_is_png_and_authenticated(self):
            document, page_id = self._processed_page()
            response = self.get(
                f"/api/v1/rag/documents/{document['id']}/pages/{page_id}/preview"
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["content-type"], "image/png")
            self.assertTrue(response.content.startswith(b"\x89PNG"))
            self.logout_client()
            self.assertEqual(self.get(
                f"/api/v1/rag/documents/{document['id']}/pages/{page_id}/preview"
            ).status_code, 401)

        def test_missing_stored_pdf_does_not_leak_paths(self):
            document, page_id = self._processed_page()
            path = self.stored_path(document)
            path.unlink()
            response = self.get(
                f"/api/v1/rag/documents/{document['id']}/pages/{page_id}/preview"
            )
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(str(self.root), response.json()["detail"])

        # ------------------------------------------------- authorization

        def test_process_requires_authentication(self):
            document = self.scanned_document()
            self.logout_client()
            self.assertEqual(self.process(document["id"]).status_code, 401)

        def test_role_rules(self):
            document = self.scanned_document()
            self.authenticate_as("read_only")
            self.assertEqual(self.status(document["id"]).status_code, 200)
            self.assertEqual(self.process(document["id"]).status_code, 403)
            self.authenticate_as("reviewer")
            self.assertEqual(self.process(document["id"]).status_code, 200)

        # -------------------------------------------- version invalidation

        def test_correction_invalidates_chunks_and_blocks_retrieval(self):
            document = self.scanned_document()
            self.process_ok(document["id"])
            page_id = self.page_id(document["id"])
            self.assertEqual(self.review(document["id"], page_id, {
                "decision": "approve", "reason": "OCR checked",
            }).status_code, 200)
            self.verify_licence(document["id"])
            self.verify_source(document["id"])
            approval = self.approve(document["id"], acknowledge=True)
            self.assertEqual(approval.status_code, 200, approval.text)
            generated = self.post(
                f"/api/v1/rag/documents/{document['id']}/chunks/generate",
                {"reason": "Chunks from approved OCR", "target_tokens": 300,
                 "overlap_tokens": 30},
            )
            self.assertEqual(generated.status_code, 200, generated.text)

            readiness = self.get(
                f"/api/v1/rag/documents/{document['id']}/retrieval-readiness"
            ).json()
            self.assertTrue(readiness["retrieval_ready"],
                            readiness["blocking_reasons"])

            corrected = self.review(document["id"], page_id, {
                "decision": "correct", "reason": "Corrected dosing line",
                "corrected_text": "Indications\nParacetamol 500 mg\n"
                                  "Take one tablet daily after food.",
            })
            self.assertEqual(corrected.status_code, 200, corrected.text)
            self.assertEqual(corrected.json()["ocr_review_status"],
                             "review_required")

            with self.Session() as session:
                chunks = session.scalars(select(RagDocumentChunk)).all()
                active = [chunk for chunk in chunks if chunk.is_active]
            self.assertEqual(active, [])
            self.assertTrue(chunks)  # previous version is preserved

            after = self.get(
                f"/api/v1/rag/documents/{document['id']}/retrieval-readiness"
            ).json()
            self.assertFalse(after["retrieval_ready"])
            self.assertNotEqual(after["state"], "retrieval_ready")
            validated = self.post(
                f"/api/v1/rag/documents/{document['id']}/validate-chunks",
                {"reason": "Check after correction"},
            ).json()
            self.assertFalse(validated["valid"])

            self.assertEqual(self.review(document["id"], page_id, {
                "decision": "approve", "reason": "Correction checked",
            }).status_code, 200)
            regenerated = self.post(
                f"/api/v1/rag/documents/{document['id']}/chunks/generate",
                {"reason": "Chunks from corrected OCR", "target_tokens": 300,
                 "overlap_tokens": 30},
            )
            self.assertEqual(regenerated.status_code, 200, regenerated.text)
            self.assertEqual(regenerated.json()["chunk_version"], 2)
            with self.Session() as session:
                version_one = session.scalars(
                    select(RagDocumentChunk).where(
                        RagDocumentChunk.chunk_version == 1
                    )
                ).all()
            self.assertTrue(version_one)
            self.assertTrue(all(not chunk.is_active for chunk in version_one))

        def test_unapproved_ocr_pages_block_document_retrieval(self):
            content = make_pdf([
                {"text": "Indications\nNative page text is usable."},
                {"image": True},
            ])
            document = self.upload_document(
                metadata=self.required_metadata(), content=content,
            )
            self.process_ok(document["id"])
            self.verify_licence(document["id"])
            self.verify_source(document["id"])
            approval = self.approve(document["id"], acknowledge=True)
            self.assertEqual(approval.status_code, 200, approval.text)
            readiness = self.get(
                f"/api/v1/rag/documents/{document['id']}/retrieval-readiness"
            ).json()
            self.assertFalse(readiness["retrieval_ready"])
            self.assertTrue(any(
                "ocr_review_required" in reason
                for reason in readiness["blocking_reasons"]
            ), readiness["blocking_reasons"])

        # -------------------------------------------- real OCR integration

        @unittest.skipUnless(
            TesseractOcrEngine().available, "Tesseract is not installed"
        )
        def test_real_ocr_end_to_end_on_scanned_pdf(self):
            document = self.upload_document(
                metadata=self.required_metadata(),
                content=scanned_pdf(["PARACETAMOL 500 mg", "Take one tablet daily"]),
            )
            with patch("app.services.ocr_service.get_ocr_engine",
                       return_value=TesseractOcrEngine()):
                response = self.post(
                    f"/api/v1/rag/documents/{document['id']}/ocr/process",
                    {"reason": "Real OCR integration test"},
                )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["pages_processed"], 1)
            self.assertEqual(result["engine"], "tesseract")
            detail = self.detail(document["id"], self.page_id(document["id"])).json()
            self.assertIn("PARACETAMOL", (detail["ocr_text"] or "").upper())
            self.assertIn("500", detail["ocr_text"] or "")


if __name__ == "__main__":
    unittest.main()
