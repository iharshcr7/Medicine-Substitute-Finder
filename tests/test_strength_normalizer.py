"""Unit tests for scripts/strength_normalizer.py."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.strength_normalizer import (  # noqa: E402
    extract_strengths,
    normalize_composition,
    normalize_ingredient,
    normalize_strength,
)


class SimpleUnitsTest(unittest.TestCase):
    def test_milligrams(self):
        result = normalize_strength("500mg")
        self.assertEqual((result.strength_value, result.strength_unit), (Decimal("500"), "mg"))
        self.assertIsNone(result.denominator_value)
        self.assertEqual(result.normalization_status, "normalized")
        self.assertEqual(result.extraction_source, "strength_field")

    def test_space_before_unit(self):
        result = normalize_strength("325 mg")
        self.assertEqual((result.strength_value, result.strength_unit), (Decimal("325"), "mg"))

    def test_micrograms(self):
        result = normalize_strength("100mcg")
        self.assertEqual((result.strength_value, result.strength_unit), (Decimal("100"), "mcg"))

    def test_grams_are_canonicalised(self):
        for raw in ("1gm", "1g", "1 gram"):
            result = normalize_strength(raw)
            self.assertEqual((result.strength_value, result.strength_unit), (Decimal("1"), "g"), raw)

    def test_decimal_value_is_decimal_not_float(self):
        result = normalize_strength("0.5mg")
        self.assertIsInstance(result.strength_value, Decimal)
        self.assertEqual(result.strength_value, Decimal("0.5"))


class LiquidConcentrationTest(unittest.TestCase):
    def test_mg_per_5ml(self):
        result = normalize_strength("30mg/5ml")
        self.assertEqual(result.strength_value, Decimal("30"))
        self.assertEqual(result.strength_unit, "mg")
        self.assertEqual(result.denominator_value, Decimal("5"))
        self.assertEqual(result.denominator_unit, "ml")

    def test_mg_per_ml_defaults_denominator_to_one(self):
        result = normalize_strength("7.5mg/ml")
        self.assertEqual(result.denominator_value, Decimal("1"))
        self.assertEqual(result.denominator_unit, "ml")

    def test_compound_denominator_is_one_token(self):
        self.assertEqual(extract_strengths("Disodium Hydrogen Citrate (1.4gm/5ml)"),
                         ["1.4gm/5ml"])


class PercentageTest(unittest.TestCase):
    def test_percentage_with_basis_is_normalized(self):
        result = normalize_strength("0.10% w/w")
        self.assertEqual(result.strength_value, Decimal("0.10"))
        self.assertEqual(result.strength_unit, "% w/w")
        self.assertEqual(result.normalization_status, "normalized")

    def test_percentage_without_basis_is_flagged_not_converted(self):
        result = normalize_strength("20%")
        self.assertEqual(result.strength_value, Decimal("20"))
        self.assertEqual(result.strength_unit, "%")
        self.assertEqual(result.normalization_status, "ambiguous")
        self.assertIsNone(result.denominator_value)

    def test_percentage_recovery_from_description_keeps_basis(self):
        result = normalize_ingredient("Anovate", "", "Anovate (0.10% w/w)")
        self.assertEqual(result.normalization_status, "recovered")
        self.assertEqual(result.strength_unit, "% w/w")


class MissingStrengthTest(unittest.TestCase):
    def test_no_description_evidence_stays_missing(self):
        result = normalize_ingredient("Guaifenesin", "", "Guaifenesin (NA)")
        self.assertEqual(result.normalization_status, "missing")
        self.assertIsNone(result.strength_value)
        self.assertEqual(result.extraction_source, "none")

    def test_explicit_description_is_recovered(self):
        result = normalize_ingredient("Clonidine", "", "Clonidine (100mcg)")
        self.assertEqual(result.normalization_status, "recovered")
        self.assertEqual(result.extraction_source, "full_description")
        self.assertEqual((result.strength_value, result.strength_unit), (Decimal("100"), "mcg"))

    def test_multiple_candidates_are_ambiguous(self):
        result = normalize_ingredient("Foo", "", "Foo (5mg) or Foo (10mg)")
        self.assertEqual(result.normalization_status, "ambiguous")
        self.assertIsNone(result.strength_value)

    def test_name_not_in_description_is_ambiguous(self):
        result = normalize_ingredient("Bar", "", "Foo (5mg)")
        self.assertEqual(result.normalization_status, "ambiguous")


class MalformedFormatTest(unittest.TestCase):
    def test_malformed_values_are_unsupported(self):
        for raw in ("4k", "30.mg/5ml", ".5mg", "2.5mlmg"):
            result = normalize_strength(raw)
            self.assertEqual(result.normalization_status, "unsupported", raw)
            self.assertIsNone(result.strength_value, raw)

    def test_malformed_original_is_never_recovered_from_a_repeating_description(self):
        # Regression: .5mg must not become 5mg by matching inside the description.
        result = normalize_ingredient("Clonazepam", ".5mg", "Clonazepam (.5mg)")
        self.assertEqual(result.normalization_status, "unsupported")
        self.assertIsNone(result.strength_value)

    def test_malformed_fragments_are_not_extracted(self):
        self.assertEqual(extract_strengths("Clonazepam (.5mg)"), [])
        self.assertEqual(extract_strengths("Paracetamol (2.5mlmg)"), [])


class CombinationMedicineTest(unittest.TestCase):
    def test_each_ingredient_is_preserved_and_associated_independently(self):
        items = [
            {"name": "Amoxycillin", "strength": "500mg",
             "full_description": "Amoxycillin (500mg)"},
            {"name": "Clavulanic Acid", "strength": "",
             "full_description": "Clavulanic Acid (125mg)"},
        ]
        results = normalize_composition(items)
        self.assertEqual(len(results), 2)
        self.assertEqual((results[0].strength_value, results[0].strength_unit), (Decimal("500"), "mg"))
        self.assertEqual(results[1].normalization_status, "recovered")
        self.assertEqual((results[1].strength_value, results[1].strength_unit), (Decimal("125"), "mg"))

    def test_no_component_is_dropped(self):
        items = [{"name": f"Ingredient {i}", "strength": "1mg",
                  "full_description": f"Ingredient {i} (1mg)"} for i in range(5)]
        self.assertEqual(len(normalize_composition(items)), 5)


if __name__ == "__main__":
    unittest.main()
