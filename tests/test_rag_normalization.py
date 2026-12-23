"""Deterministic page normalization tests (no database required)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.rag_normalization_service import (  # noqa: E402
    NORMALIZATION_VERSION,
    detect_repeated_header_footer_lines,
    normalize_document_pages,
    normalize_page_text,
)


def page(number: int, text: str):
    return SimpleNamespace(id=f"page-{number}", page_number=number, extracted_text=text)


class NormalizationTest(unittest.TestCase):
    def test_whitespace_is_collapsed_but_words_are_unchanged(self):
        normalized, removed = normalize_page_text(
            "Indications   \n\n\n\n  Pain   and fever.  "
        )
        self.assertEqual(normalized, "Indications\n\nPain and fever.")
        self.assertEqual(removed, [])

    def test_line_endings_are_normalized(self):
        normalized, _ = normalize_page_text("a\r\nb\rc")
        self.assertEqual(normalized, "a\nb\nc")

    def test_headings_and_numbered_sections_are_preserved(self):
        normalized, _ = normalize_page_text(
            "2.1 Dosage and administration\nAdults: 1 tablet daily."
        )
        self.assertEqual(
            normalized, "2.1 Dosage and administration\nAdults: 1 tablet daily."
        )

    def test_numbered_lists_and_bullets_are_preserved(self):
        text = "1. First item\n2. Second item\n- Bullet item\n\u2022 Another item"
        normalized, _ = normalize_page_text(text)
        self.assertEqual(normalized, text)

    def test_table_alignment_is_preserved(self):
        text = "Ingredient      Strength\nParacetamol     500 mg"
        normalized, _ = normalize_page_text(text)
        self.assertIn("Ingredient      Strength", normalized)
        self.assertIn("Paracetamol     500 mg", normalized)

    def test_dosage_units_and_symbols_are_not_rewritten(self):
        # No NFKC: the micro sign must survive exactly as extracted.
        text = "Dose: 5 \u00b5g; 500 mg; 1.5 mL"
        normalized, _ = normalize_page_text(text)
        self.assertIn("5 \u00b5g", normalized)
        self.assertIn("500 mg", normalized)
        self.assertIn("1.5 mL", normalized)

    def test_original_extracted_text_is_immutable(self):
        source = page(1, "Indications\n\n\nOriginal   text.")
        original = source.extracted_text
        results = normalize_document_pages([source])
        self.assertEqual(source.extracted_text, original)
        self.assertEqual(results[0].original_text, original)
        self.assertEqual(results[0].normalized_text, "Indications\n\nOriginal text.")

    def test_repeated_headers_and_footers_are_removed_only_at_boundaries(self):
        pages = [
            page(
                number,
                "Confidential Label\nBody paragraph for page "
                f"{number}.\nConfidential Label",
            )
            for number in (1, 2, 3)
        ]
        self.assertIn("Confidential Label", detect_repeated_header_footer_lines(pages))
        results = normalize_document_pages(pages)
        for result in results:
            self.assertNotIn("Confidential Label", result.normalized_text)
            self.assertIn("Body paragraph", result.normalized_text)
            self.assertEqual(result.removed_lines, ("Confidential Label", "Confidential Label"))

    def test_interior_repeated_line_is_not_removed(self):
        pages = [
            page(number, f"Header {number}\nSecond {number}\nConfidential Label\n"
                         f"Body {number}\nFooter {number}")
            for number in (1, 2, 3)
        ]
        results = normalize_document_pages(pages)
        self.assertTrue(all("Confidential Label" in result.normalized_text
                            for result in results))

    def test_multi_page_content_is_normalized_per_page(self):
        pages = [page(1, "Indications\nFirst page."), page(2, "Warnings\nSecond page.")]
        results = normalize_document_pages(pages)
        self.assertEqual([result.page_number for result in results], [1, 2])
        self.assertEqual(results[0].normalized_text, "Indications\nFirst page.")
        self.assertEqual(results[1].normalized_text, "Warnings\nSecond page.")

    def test_normalization_version_is_recorded(self):
        self.assertTrue(NORMALIZATION_VERSION)


if __name__ == "__main__":
    unittest.main()
