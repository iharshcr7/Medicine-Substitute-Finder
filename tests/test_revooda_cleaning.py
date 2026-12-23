"""Tests for scripts/clean_revooda.py using small synthetic datasets."""

import csv
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.clean_revooda import run_pipeline  # noqa: E402

RAW_COLUMNS = [
    "product_id", "brand_name", "manufacturer", "price_inr", "is_discontinued",
    "dosage_form", "pack_size", "pack_unit", "num_active_ingredients",
    "primary_ingredient", "primary_strength", "active_ingredients",
    "therapeutic_class", "packaging_raw", "manufacturer_raw",
]


def ingredient(name, strength, description=None):
    return {
        "name": name,
        "strength": strength,
        "full_description": description if description is not None else f"{name} ({strength})",
    }


def make_row(product_id="1", brand="Testol 500 Tablet", manufacturer="Test Pharma Ltd",
             price="10.00", discontinued="False", dosage_form="tablet",
             pack_size="10.0", pack_unit="strip", ingredients=None, declared=None):
    items = ingredients if ingredients is not None else [ingredient("Paracetamol", "500mg")]
    return {
        "product_id": product_id,
        "brand_name": brand,
        "manufacturer": manufacturer,
        "price_inr": price,
        "is_discontinued": discontinued,
        "dosage_form": dosage_form,
        "pack_size": pack_size,
        "pack_unit": pack_unit,
        "num_active_ingredients": str(declared if declared is not None else len(items)),
        "primary_ingredient": items[0]["name"] if items and isinstance(items[0], dict) else "",
        "primary_strength": items[0]["strength"] if items and isinstance(items[0], dict) else "",
        "active_ingredients": repr(items),
        "therapeutic_class": "analgesic",
        "packaging_raw": f"strip of {pack_size} {pack_unit}",
        "manufacturer_raw": manufacturer,
    }


class PipelineTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.raw = self.root / "raw.csv"
        self.processed = self.root / "processed"
        self.reports = self.root / "reports"

    def tearDown(self):
        self._tmp.cleanup()

    def run_rows(self, rows):
        with self.raw.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=RAW_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        run_pipeline(raw_path=self.raw, processed_dir=self.processed, reports_dir=self.reports)

    def read(self, name, subdir="processed"):
        path = (self.processed if subdir == "processed" else self.reports) / name
        with path.open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def medicines(self):
        return self.read("revooda_medicines_clean.csv")

    def ingredients(self):
        return self.read("revooda_ingredients_clean.csv")

    def medicine(self, product_id):
        return next(m for m in self.medicines() if m["product_id"] == product_id)


class IngredientValidationTest(PipelineTestCase):
    def test_single_ingredient_product_is_valid(self):
        self.run_rows([make_row()])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "valid")
        entries = self.ingredients()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["ingredient_name"], "Paracetamol")
        self.assertEqual((entries[0]["strength_value"], entries[0]["strength_unit"]),
                         ("500", "mg"))

    def test_combination_medicine_keeps_every_ingredient(self):
        items = [ingredient("Amoxycillin", "500mg"), ingredient("Clavulanic Acid", "125mg"),
                 ingredient("Lactic Acid", "50mg")]
        self.run_rows([make_row(ingredients=items)])
        entries = self.ingredients()
        self.assertEqual([e["ingredient_name"] for e in entries],
                         ["Amoxycillin", "Clavulanic Acid", "Lactic Acid"])
        self.assertTrue(all(e["count_match"] == "True" for e in entries))
        self.assertEqual(self.medicine("1")["validation_status"], "valid")

    def test_concentration_strength_preserves_denominator(self):
        self.run_rows([make_row(
            dosage_form="syrup", pack_unit="bottle",
            ingredients=[ingredient("Ambroxol", "30mg/5ml")],
        )])
        entry = self.ingredients()[0]
        self.assertEqual((entry["strength_value"], entry["strength_unit"]), ("30", "mg"))
        self.assertEqual((entry["denominator_value"], entry["denominator_unit"]), ("5", "ml"))

    def test_percentage_with_basis_is_valid(self):
        self.run_rows([make_row(
            dosage_form="cream", pack_unit="tube",
            ingredients=[ingredient("Hydrocortisone", "25% w/w")],
        )])
        entry = self.ingredients()[0]
        self.assertEqual(entry["strength_unit"], "% w/w")
        self.assertEqual(entry["percentage_basis_stated"], "True")
        self.assertEqual(entry["ingredient_validation_status"], "valid")

    def test_percentage_without_basis_is_review_not_converted(self):
        self.run_rows([make_row(ingredients=[ingredient("Lidocaine", "20%")])])
        entry = self.ingredients()[0]
        self.assertEqual(entry["strength_unit"], "%")
        self.assertEqual(entry["percentage_basis_stated"], "False")
        self.assertEqual(entry["denominator_value"], "")
        self.assertEqual(entry["ingredient_validation_status"], "manual_review")
        self.assertEqual(self.medicine("1")["validation_status"], "manual_review")

    def test_missing_strength_is_manual_review_not_rejected(self):
        self.run_rows([make_row(
            ingredients=[ingredient("Guaifenesin", "", "Guaifenesin (NA)")],
        )])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "manual_review")
        self.assertIn("ingredient_requires_review", medicine["validation_reasons"])
        entries = self.ingredients()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["normalization_status"], "missing")
        self.assertEqual(entries[0]["ingredient_validation_status"], "manual_review")

    def test_declared_count_mismatch_is_manual_review(self):
        self.run_rows([make_row(ingredients=[ingredient("Paracetamol", "500mg")],
                                declared=3)])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "manual_review")
        self.assertIn("declared_count_mismatch", medicine["validation_reasons"])
        self.assertEqual(medicine["count_match"], "False")


class MedicineRecordTest(PipelineTestCase):
    def test_invalid_product_id_rejected(self):
        self.run_rows([make_row(product_id="not-an-id")])
        medicine = self.medicine("not-an-id")
        self.assertEqual(medicine["validation_status"], "rejected")
        self.assertIn("invalid_product_id", medicine["validation_reasons"])

    def test_missing_brand_name_rejected(self):
        self.run_rows([make_row(brand="")])
        self.assertEqual(self.medicine("1")["validation_status"], "rejected")

    def test_unparseable_ingredients_rejected(self):
        row = make_row()
        row["active_ingredients"] = "not a python list"
        self.run_rows([row])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "rejected")
        self.assertIn("ingredients_unparseable", medicine["validation_reasons"])

    def test_dosage_form_standardized_without_losing_raw(self):
        self.run_rows([make_row(dosage_form="tab")])
        medicine = self.medicine("1")
        self.assertEqual(medicine["dosage_form"], "tab")
        self.assertEqual(medicine["dosage_form_standardized"], "tablet")
        self.assertEqual(medicine["dosage_form_mapped"], "True")

    def test_unknown_dosage_form_is_kept_and_warned(self):
        self.run_rows([make_row(dosage_form="liniment")])
        medicine = self.medicine("1")
        self.assertEqual(medicine["dosage_form_standardized"], "liniment")
        self.assertEqual(medicine["validation_status"], "valid_with_warnings")
        self.assertIn("dosage_form_unmapped", medicine["validation_reasons"])

    def test_discontinued_status_validated(self):
        self.run_rows([make_row(product_id="1", discontinued="True"),
                       make_row(product_id="2", discontinued="maybe")])
        self.assertEqual(self.medicine("1")["is_discontinued_standardized"], "True")
        self.assertEqual(self.medicine("1")["is_discontinued_valid"], "True")
        self.assertEqual(self.medicine("2")["is_discontinued_standardized"], "")
        self.assertIn("discontinued_flag_invalid",
                      self.medicine("2")["validation_reasons"])

    def test_missing_pack_size_is_warning(self):
        self.run_rows([make_row(pack_size="", pack_unit="")])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "valid_with_warnings")
        self.assertEqual(medicine["pack_validation"], "pack_missing")

    def test_original_source_values_are_preserved(self):
        row = make_row(price="0012.50", dosage_form="tab")
        original_ingredients = row["active_ingredients"]
        self.run_rows([row])
        medicine = self.medicine("1")
        self.assertEqual(medicine["price_inr"], "0012.50")
        self.assertEqual(medicine["price_value"], "12.5")
        self.assertEqual(medicine["dosage_form"], "tab")
        self.assertEqual(medicine["active_ingredients"], original_ingredients)
        self.assertEqual(medicine["manufacturer_raw"], "Test Pharma Ltd")


class DuplicateDetectionTest(PipelineTestCase):
    def test_duplicate_product_ids_are_manual_review(self):
        self.run_rows([make_row(product_id="7"), make_row(product_id="7", price="11.00")])
        self.assertTrue(all(m["validation_status"] == "manual_review"
                            for m in self.medicines()))
        analysis = self.read("revooda_duplicate_analysis.csv", subdir="reports")
        self.assertIn("product_id", [row["duplicate_type"] for row in analysis])

    def test_exact_duplicate_records_flagged(self):
        self.run_rows([make_row(product_id="7"), make_row(product_id="7")])
        analysis = self.read("revooda_duplicate_analysis.csv", subdir="reports")
        exact = [row for row in analysis if row["duplicate_type"] == "exact_duplicate_record"]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["count"], "2")

    def test_different_pack_sizes_reported_not_merged(self):
        self.run_rows([
            make_row(product_id="1", pack_size="10.0"),
            make_row(product_id="2", pack_size="20.0"),
        ])
        self.assertEqual(len(self.medicines()), 2)
        analysis = self.read("revooda_duplicate_analysis.csv", subdir="reports")
        packs = [row for row in analysis
                 if row["duplicate_type"] == "brand_manufacturer_different_pack"]
        self.assertEqual(len(packs), 1)
        self.assertEqual(packs[0]["product_ids"], "1;2")
        self.assertIn("10.0|strip", packs[0]["distinct_values"])
        self.assertIn("20.0|strip", packs[0]["distinct_values"])

    def test_different_dosage_forms_reported(self):
        self.run_rows([
            make_row(product_id="1", dosage_form="tablet"),
            make_row(product_id="2", dosage_form="syrup", pack_unit="bottle"),
        ])
        analysis = self.read("revooda_duplicate_analysis.csv", subdir="reports")
        self.assertIn("brand_manufacturer_different_dosage_form",
                      [row["duplicate_type"] for row in analysis])

    def test_different_strengths_reported(self):
        self.run_rows([
            make_row(product_id="1", ingredients=[ingredient("Paracetamol", "500mg")]),
            make_row(product_id="2", ingredients=[ingredient("Paracetamol", "250mg")]),
        ])
        analysis = self.read("revooda_duplicate_analysis.csv", subdir="reports")
        strengths = [row for row in analysis
                     if row["duplicate_type"] == "brand_manufacturer_different_strength"]
        self.assertEqual(len(strengths), 1)
        self.assertIn("Paracetamol:500mg", strengths[0]["distinct_values"])
        self.assertIn("Paracetamol:250mg", strengths[0]["distinct_values"])

    def test_fuzzy_brand_names_are_not_merged(self):
        self.run_rows([
            make_row(product_id="1", brand="Testol 500 Tablet"),
            make_row(product_id="2", brand="Testol-500 Tab"),
        ])
        self.assertEqual(len(self.medicines()), 2)


class PriceValidationTest(PipelineTestCase):
    def test_zero_price_is_warning_and_kept(self):
        self.run_rows([make_row(price="0")])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "valid_with_warnings")
        self.assertEqual(medicine["price_issue"], "zero")
        self.assertEqual(medicine["price_inr"], "0")

    def test_negative_price_is_rejected(self):
        self.run_rows([make_row(price="-5.00")])
        medicine = self.medicine("1")
        self.assertEqual(medicine["validation_status"], "rejected")
        self.assertEqual(medicine["price_issue"], "negative")
        rejected = self.read("revooda_rejected.csv")
        self.assertEqual([row["product_id"] for row in rejected], ["1"])

    def test_extreme_price_is_warning_and_kept(self):
        rows = [make_row(product_id=str(i + 1), price=str(price))
                for i, price in enumerate([10, 12, 14, 16, 18, 20])]
        rows.append(make_row(product_id="99", price="1000000"))
        self.run_rows(rows)
        medicine = self.medicine("99")
        self.assertEqual(medicine["validation_status"], "valid_with_warnings")
        self.assertEqual(medicine["price_issue"], "extreme_outlier")
        self.assertEqual(len(self.medicines()), 7)


class PipelineSafetyTest(PipelineTestCase):
    def test_deterministic_and_safe_to_rerun(self):
        rows = [make_row(product_id="1"),
                make_row(product_id="2", ingredients=[ingredient("A", "1mg"),
                                                      ingredient("B", "2mg")]),
                make_row(product_id="3", price="0"),
                make_row(product_id="4", price="-1")]
        self.run_rows(rows)
        raw_hash = hashlib.sha256(self.raw.read_bytes()).hexdigest()

        output_names = [
            (self.processed, name) for name in (
                "revooda_medicines_clean.csv", "revooda_ingredients_clean.csv",
                "revooda_manual_review.csv", "revooda_rejected.csv")
        ] + [
            (self.reports, name) for name in (
                "revooda_cleaning_report.json", "revooda_cleaning_summary.csv",
                "revooda_duplicate_analysis.csv")
        ]
        first = {(folder, name): (folder / name).read_bytes() for folder, name in output_names}

        run_pipeline(raw_path=self.raw, processed_dir=self.processed, reports_dir=self.reports)
        second = {(folder, name): (folder / name).read_bytes() for folder, name in output_names}

        self.assertEqual(first, second)
        self.assertEqual(raw_hash, hashlib.sha256(self.raw.read_bytes()).hexdigest())

    def test_every_derived_output_carries_product_id(self):
        self.run_rows([make_row(product_id="1"), make_row(product_id="2", price="-1")])
        for name in ("revooda_medicines_clean.csv", "revooda_ingredients_clean.csv",
                     "revooda_manual_review.csv", "revooda_rejected.csv"):
            for row in self.read(name):
                self.assertTrue(row["product_id"], name)
        duplicates = self.read("revooda_duplicate_analysis.csv", subdir="reports")
        self.assertTrue(all(row["product_ids"] for row in duplicates))


if __name__ == "__main__":
    unittest.main()
