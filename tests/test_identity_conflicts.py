"""Tests for the identity-conflict classification rules."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.extract_identity_conflicts import (  # noqa: E402
    EXACT,
    LEGITIMATE,
    MANUAL,
    classify_group,
)


def product(signature, price="10.0", discontinued="False"):
    return {
        "signature": signature,
        "price_inr": price,
        "is_discontinued": discontinued,
    }


class ClassifyGroupTest(unittest.TestCase):
    def test_distinct_compositions_are_legitimate_variants(self):
        group = [product(("tablet", "a:1 mg")), product(("tablet", "b:2 mg"))]
        self.assertEqual(classify_group(group), LEGITIMATE)

    def test_different_dosage_forms_are_legitimate_variants(self):
        group = [product(("tablet", "a:1 mg")), product(("syrup", "a:1 mg"))]
        self.assertEqual(classify_group(group), LEGITIMATE)

    def test_identical_signature_price_and_status_are_exact_duplicates(self):
        signature = ("tablet", "a:1 mg")
        self.assertEqual(classify_group([product(signature), product(signature)]), EXACT)

    def test_identical_composition_with_different_price_needs_review(self):
        signature = ("tablet", "a:1 mg")
        group = [product(signature, price="10.0"), product(signature, price="12.0")]
        self.assertEqual(classify_group(group), MANUAL)

    def test_identical_composition_with_different_status_needs_review(self):
        signature = ("tablet", "a:1 mg")
        group = [product(signature, discontinued="False"),
                 product(signature, discontinued="True")]
        self.assertEqual(classify_group(group), MANUAL)

    def test_mixed_duplicates_and_variants_need_review(self):
        signature = ("tablet", "a:1 mg")
        group = [product(signature), product(signature), product(("tablet", "b:2 mg"))]
        self.assertEqual(classify_group(group), MANUAL)

    def test_missing_composition_needs_review(self):
        self.assertEqual(classify_group([product(()), product(())]), MANUAL)


if __name__ == "__main__":
    unittest.main()
