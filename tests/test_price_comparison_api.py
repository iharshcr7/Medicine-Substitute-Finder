"""HTTP tests for the price comparison endpoint.

Runs against a disposable <configured database>_test database. Production
medicine records are never modified.
"""

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
    if path not in sys.path:
        sys.path.insert(0, path)


def _backend_available() -> bool:
    try:
        from sqlalchemy import text

        from app.database.connection import engine

        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


BACKEND_AVAILABLE = _backend_available()

if BACKEND_AVAILABLE:
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.database.connection import Base, engine, get_db
    from app.main import app
    from app.models import (
        DataSource,
        DosageForm,
        Ingredient,
        Manufacturer,
        Medicine,
        PriceHistory,
    )

REQUIRED_WARNING = (
    "Composition-matched products are catalogue comparisons only. Release-type "
    "equivalence is not verified. These results are not medical recommendations "
    "or confirmation of clinical equivalence. Consult a registered doctor or "
    "pharmacist before considering any medicine change."
)


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class PriceComparisonApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.admin_engine = create_engine(
            engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT"
        )
        cls.test_db_name = f"{engine.url.database}_test"
        assert cls.test_db_name != engine.url.database
        with cls.admin_engine.connect() as connection:
            connection.execute(text(
                f'DROP DATABASE IF EXISTS "{cls.test_db_name}" WITH (FORCE)'
            ))
            connection.execute(text(f'CREATE DATABASE "{cls.test_db_name}"'))
        cls.test_engine = create_engine(engine.url.set(database=cls.test_db_name))
        Base.metadata.create_all(cls.test_engine)
        cls.Session = sessionmaker(bind=cls.test_engine, autocommit=False, autoflush=False)

        def override_get_db():
            session = cls.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = override_get_db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.client.close()
        cls.test_engine.dispose()
        with cls.admin_engine.connect() as connection:
            connection.execute(text(
                f'DROP DATABASE IF EXISTS "{cls.test_db_name}" WITH (FORCE)'
            ))
        cls.admin_engine.dispose()

    def setUp(self):
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "TRUNCATE price_history, ingredients, medicines, manufacturers, "
                "dosage_forms, data_sources RESTART IDENTITY CASCADE"
            ))
        self.ids = {}
        self.seed()

    # ------------------------------------------------------------- fixtures

    def seed(self):
        with self.Session() as session:
            source = DataSource(
                name="Revooda Indian Pharmaceutical Products",
                source_type="dataset", url="", verification_date=date(2026, 12, 20),
            )
            forms = {
                name: DosageForm(name=name) for name in ("tablet", "capsule", "syrup")
            }
            manufacturer = Manufacturer(company_name="Acme Pharma Ltd")

            def add(key, brand, ingredients, form="tablet", release="unspecified",
                    prices=(), pack="10.0 strip", active=True):
                product_id = str(1000 + len(self.ids))
                medicine = Medicine(
                    source_product_id=product_id,
                    brand_name=brand, generic_name=ingredients[0][0],
                    manufacturer=manufacturer, dosage_form=forms[form],
                    release_type=release, pack_size=pack, is_active=active,
                )
                medicine.ingredients = [
                    Ingredient(
                        name=name, strength_value=Decimal(value), strength_unit=unit,
                        denominator_value=Decimal(denominator) if denominator else None,
                        denominator_unit=denominator_unit,
                    )
                    for name, value, unit, denominator, denominator_unit in ingredients
                ]
                medicine.price_history = [
                    PriceHistory(
                        mrp=Decimal(mrp), price_per_unit=None, currency="INR",
                        effective_date=effective_date,
                        effective_date_basis="ingestion_date",
                        source_price_id=f"revooda:{product_id}:{mrp}",
                        data_source=source,
                    )
                    for mrp, effective_date in prices
                ]
                session.add(medicine)
                session.flush()
                self.ids[key] = medicine.id

            paracetamol_500 = [("Paracetamol", "500", "mg", None, None)]
            add("ref", "Compare Ref Tablet", paracetamol_500, prices=[("10.00", date(2026, 12, 20))])
            add("exact_one", "Compare One Tablet", paracetamol_500,
                prices=[("30.00", date(2026, 12, 20))])
            add("exact_two", "Compare Two Tablet", paracetamol_500,
                prices=[("15.00", date(2024, 1, 1)), ("20.00", date(2026, 12, 20))],
                pack="30.0 strip")
            add("exact_three", "Compare Three Tablet", paracetamol_500,
                release="immediate", prices=[("25.00", date(2026, 12, 20))])
            add("no_price", "Compare No Price Tablet", paracetamol_500)
            add("diff_strength", "Compare Strength Tablet",
                [("Paracetamol", "250", "mg", None, None)])
            add("diff_unit", "Compare Unit Tablet",
                [("Paracetamol", "500", "mcg", None, None)])
            add("diff_extra", "Compare Extra Tablet",
                paracetamol_500 + [("Cetirizine", "10", "mg", None, None)])
            add("diff_ingredient", "Compare Other Tablet",
                [("Ibuprofen", "500", "mg", None, None)])
            add("diff_form", "Compare Capsule", paracetamol_500, form="capsule")
            add("inactive", "Compare Inactive Tablet", paracetamol_500, active=False)

            combo = [("IngredientA", "500", "mg", None, None),
                     ("IngredientB", "125", "mg", None, None)]
            add("combo_ref", "Combo Compare Ref", combo,
                prices=[("50.00", date(2026, 12, 20))])
            add("combo_exact", "Combo Compare Exact", combo,
                prices=[("60.00", date(2026, 12, 20))])
            add("combo_strength", "Combo Compare Strength",
                [("IngredientA", "500", "mg", None, None),
                 ("IngredientB", "100", "mg", None, None)])

            add("conc_ref", "Conc Compare Ref", [("Ambroxol", "30", "mg", "5", "ml")],
                form="syrup")
            add("conc_same", "Conc Compare Same", [("Ambroxol", "30", "mg", "5", "ml")],
                form="syrup", prices=[("12.00", date(2026, 12, 20))])
            add("conc_per_ml", "Conc Compare Per Ml", [("Ambroxol", "30", "mg", "1", "ml")],
                form="syrup")
            add("conc_diff_denom", "Conc Compare Diff Denom",
                [("Ambroxol", "30", "mg", "10", "ml")], form="syrup")

            add("immediate_ref", "Immediate Ref Tablet",
                [("Paracetamol", "700", "mg", None, None)], release="immediate")
            add("immediate_cand", "Immediate Cand Tablet",
                [("Paracetamol", "700", "mg", None, None)], release="immediate")

            add("incomplete_ref", "Incomplete Ref Tablet",
                [("Paracetamol", "500", "", None, None)])
            session.commit()

    # ------------------------------------------------------------- helpers

    def compare(self, key, **params):
        return self.client.get(
            f"/api/v1/medicines/{self.ids[key]}/price-comparison", params=params
        )

    def body(self, key, **params):
        response = self.compare(key, **params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def candidate_ids(self, key, **params):
        return {item["id"] for item in self.body(key, **params)["candidates"]}

    # ------------------------------------------------------------- tests

    def test_exact_composition_comparison(self):
        body = self.body("ref", page_size=100)
        self.assertEqual(body["total"], 4)
        for candidate in body["candidates"]:
            self.assertTrue(all(entry["match"] for entry in candidate["composition"]))
            self.assertEqual(candidate["comparison_classification"],
                             "composition_match_release_unverified")

    def test_combination_medicine_comparison(self):
        ids = self.candidate_ids("combo_ref", page_size=100)
        self.assertIn(self.ids["combo_exact"], ids)
        self.assertEqual(len(self.body("combo_ref")["candidates"][0]["composition"]), 2)

    def test_different_strengths_excluded(self):
        body = self.body("ref", page_size=100)
        ids = {item["id"] for item in body["candidates"]}
        self.assertNotIn(self.ids["diff_strength"], ids)
        self.assertNotIn(self.ids["diff_unit"], ids)
        self.assertGreaterEqual(body["excluded_candidates"].get("different_strength"), 2)

    def test_different_concentration_denominators_excluded(self):
        body = self.body("conc_ref", page_size=100)
        ids = {item["id"] for item in body["candidates"]}
        self.assertNotIn(self.ids["conc_per_ml"], ids)
        self.assertNotIn(self.ids["conc_diff_denom"], ids)
        self.assertEqual(ids, {self.ids["conc_same"]})
        self.assertEqual(body["excluded_candidates"].get("different_strength"), 2)

    def test_different_ingredient_sets_excluded(self):
        ids = self.candidate_ids("ref", page_size=100)
        self.assertNotIn(self.ids["diff_extra"], ids)
        self.assertNotIn(self.ids["diff_ingredient"], ids)

    def test_dosage_form_mismatch_excluded(self):
        self.assertNotIn(self.ids["diff_form"], self.candidate_ids("ref", page_size=100))

    def test_unspecified_release_type_is_unverified(self):
        body = self.body("ref", page_size=100)
        self.assertFalse(body["release_type_verified"])
        self.assertTrue(all(item["release_type_verified"] is False
                            for item in body["candidates"]))
        self.assertTrue(any("release-type" in text.lower() for text in body["limitations"]))

    def test_release_type_verified_when_both_stated(self):
        body = self.body("immediate_ref", page_size=100)
        self.assertTrue(body["release_type_verified"])
        self.assertEqual([item["id"] for item in body["candidates"]],
                         [self.ids["immediate_cand"]])
        self.assertTrue(body["candidates"][0]["release_type_verified"])
        self.assertEqual(body["candidates"][0]["comparison_classification"],
                         "composition_match_release_verified")

    def test_latest_package_price(self):
        items = {item["id"]: item for item in self.body("ref", page_size=100)["candidates"]}
        self.assertEqual(Decimal(str(items[self.ids["exact_two"]]["package_mrp"])),
                         Decimal("20.00"))
        self.assertEqual(items[self.ids["exact_two"]]["price_effective_date"], "2026-12-20")

    def test_null_per_unit_price_is_preserved(self):
        items = self.body("ref", page_size=100)["candidates"]
        self.assertTrue(all(item["price_per_unit"] is None for item in items))

    def test_missing_price_history(self):
        items = {item["id"]: item for item in self.body("ref", page_size=100)["candidates"]}
        missing = items[self.ids["no_price"]]
        self.assertEqual(missing["price_availability_status"], "missing")
        self.assertIsNone(missing["package_mrp"])
        self.assertIsNone(missing["currency"])

    def test_different_package_sizes_are_visible(self):
        items = {item["id"]: item for item in self.body("ref", page_size=100)["candidates"]}
        self.assertEqual(items[self.ids["exact_one"]]["pack_size"], "10.0 strip")
        self.assertEqual(items[self.ids["exact_two"]]["pack_size"], "30.0 strip")

    def test_price_sorting(self):
        ascending = self.body("ref", sort_by="package_price", sort_order="asc",
                              page_size=100)["candidates"]
        prices = [item["package_mrp"] for item in ascending]
        self.assertIsNone(prices[-1])
        numeric = [Decimal(str(price)) for price in prices[:-1]]
        self.assertEqual(numeric, sorted(numeric))
        descending = self.body("ref", sort_by="package_price", sort_order="desc",
                               page_size=100)["candidates"]
        self.assertEqual(Decimal(str(descending[0]["package_mrp"])), Decimal("30.00"))
        self.assertIsNone(descending[-1]["package_mrp"])

    def test_brand_sorting(self):
        items = self.body("ref", sort_by="brand_name", sort_order="asc",
                          page_size=100)["candidates"]
        brands = [item["brand_name"].lower() for item in items]
        self.assertEqual(brands, sorted(brands))

    def test_pagination(self):
        first = self.body("ref", page_size=2, page=1)
        second = self.body("ref", page_size=2, page=2)
        self.assertEqual(first["total"], 4)
        self.assertEqual(first["total_pages"], 2)
        self.assertFalse({item["id"] for item in first["candidates"]}
                         & {item["id"] for item in second["candidates"]})

    def test_inactive_medicine_excluded(self):
        self.assertNotIn(self.ids["inactive"], self.candidate_ids("ref", page_size=100))

    def test_duplicate_candidate_prevention(self):
        ids = [item["id"] for item in self.body("combo_ref")["candidates"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_nonexistent_reference_medicine(self):
        response = self.client.get("/api/v1/medicines/999999/price-comparison")
        self.assertEqual(response.status_code, 404)

    def test_incomplete_reference_medicine(self):
        body = self.body("incomplete_ref")
        self.assertFalse(body["matching_available"])
        self.assertEqual(body["candidates"], [])
        self.assertIn("cannot be verified", body["message"])

    def test_warning_text(self):
        self.assertEqual(self.body("ref")["warning"], REQUIRED_WARNING)

    def test_invalid_parameters(self):
        self.assertEqual(self.compare("ref", page_size=101).status_code, 422)
        self.assertEqual(self.compare("ref", page=0).status_code, 422)
        self.assertEqual(self.compare("ref", sort_by="unknown").status_code, 422)


if __name__ == "__main__":
    unittest.main()
