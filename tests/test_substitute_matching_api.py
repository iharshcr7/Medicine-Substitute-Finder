"""HTTP tests for the substitute matching engine.

Runs against a disposable <configured database>_test database. The production
database is never modified.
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
    from sqlalchemy import text
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy import create_engine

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

NO_MATCH_MESSAGE = "No verified substitute found in the current catalogue."


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class SubstituteMatchingApiTest(unittest.TestCase):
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
                name: DosageForm(name=name)
                for name in ("tablet", "capsule", "syrup", "cream")
            }
            manufacturer = Manufacturer(company_name="Test Pharma Ltd")

            def add(key, source_id, brand, ingredients, form="tablet",
                    release="immediate", price=None, active=True):
                item = Medicine(
                    source_product_id=source_id,
                    brand_name=brand,
                    generic_name=brand.split(" ")[0],
                    manufacturer=manufacturer,
                    dosage_form=forms[form],
                    release_type=release,
                    pack_size="10.0 strip",
                    is_active=active,
                )
                item.ingredients = [
                    Ingredient(
                        name=name,
                        strength_value=Decimal(value) if value else None,
                        strength_unit=unit,
                        denominator_value=Decimal(denominator) if denominator else None,
                        denominator_unit=denominator_unit,
                    )
                    for name, value, unit, denominator, denominator_unit in ingredients
                ]
                if price is not None:
                    item.price_history = [PriceHistory(
                        mrp=Decimal(price), price_per_unit=None, currency="INR",
                        effective_date=date(2026, 12, 20),
                        effective_date_basis="ingestion_date",
                        source_price_id=f"revooda:{source_id}:{price}",
                        data_source=source,
                    )]
                session.add(item)
                session.flush()
                self.ids[key] = item.id

            paracetamol_500 = [("Paracetamol", "500", "mg", None, None)]

            add("s_ref", "100", "Ref Tablet", paracetamol_500)
            add("s_exact", "101", "Exact Tablet", paracetamol_500, price="12.00")
            add("s_strength", "102", "Strength Tablet",
                [("Paracetamol", "250", "mg", None, None)])
            add("s_unit", "103", "Unit Tablet",
                [("Paracetamol", "500", "mcg", None, None)])
            add("s_capsule", "104", "Capsule Medicine", paracetamol_500, form="capsule")
            add("s_extended", "105", "Extended Tablet", paracetamol_500,
                release="extended")
            add("s_unspecified", "106", "Unspecified Tablet", paracetamol_500,
                release="unspecified")
            add("s_inactive", "107", "Inactive Tablet", paracetamol_500, active=False)
            add("s_extra", "108", "Extra Tablet",
                paracetamol_500 + [("Cetirizine", "10", "mg", None, None)])
            add("s_other_name", "109", "Other Tablet",
                [("ParacetamolX", "500", "mg", None, None)])
            add("s_missing_unit", "110", "Missing Unit Tablet",
                [("Paracetamol", "500", "", None, None)])

            add("p_ref", "200", "Pct Ref Cream",
                [("Hydrocortisone", "25", "% w/w", None, None)],
                form="cream")
            add("p_exact", "201", "Pct Exact Cream",
                [("Hydrocortisone", "25", "% w/w", None, None)], form="cream")
            add("p_wv", "202", "Pct Wv Cream",
                [("Hydrocortisone", "25", "% w/v", None, None)], form="cream")
            add("p_bare", "203", "Pct Bare Cream",
                [("Hydrocortisone", "25", "%", None, None)], form="cream")
            add("p_ref_bare", "210", "Bare Ref Cream",
                [("Lidocaine", "20", "%", None, None)], form="cream")

            add("c_ref", "300", "Conc Ref Syrup",
                [("Ambroxol", "30", "mg", "5", "ml")], form="syrup")
            add("c_exact", "301", "Conc Exact Syrup",
                [("Ambroxol", "30", "mg", "5", "ml")], form="syrup")
            add("c_per_ml", "302", "Conc Per Ml Syrup",
                [("Ambroxol", "30", "mg", "1", "ml")], form="syrup")
            add("c_diff_denom", "303", "Conc Diff Denom Syrup",
                [("Ambroxol", "30", "mg", "10", "ml")], form="syrup")

            combo = [("IngredientA", "500", "mg", None, None),
                     ("IngredientB", "125", "mg", None, None)]
            add("k_ref", "400", "Combo Ref Tablet", combo)
            add("k_exact", "401", "Combo Exact Tablet", combo, price="30.00")
            add("k_page2", "406", "Combo Page Two Tablet", combo, price="20.00")
            add("k_page3", "407", "Combo Page Three Tablet", combo, price="40.00")
            add("k_extra", "402", "Combo Extra Tablet",
                combo + [("IngredientC", "5", "mg", None, None)])
            add("k_missing", "403", "Combo Missing Tablet",
                [("IngredientA", "500", "mg", None, None)])
            add("k_diff_name", "404", "Combo Diff Name Tablet",
                [("IngredientA", "500", "mg", None, None),
                 ("IngredientD", "125", "mg", None, None)])
            add("k_strength", "405", "Combo Strength Tablet",
                [("IngredientA", "250", "mg", None, None),
                 ("IngredientB", "125", "mg", None, None)])
            add("k_unspecified", "408", "Combo Unspecified Tablet", combo,
                release="unspecified")
            add("k_extended", "409", "Combo Extended Tablet", combo,
                release="extended")

            add("n_ref", "500", "Unique Ref Tablet",
                [("Uniqueium", "1", "mg", None, None)])
            add("r_unspec_ref", "600", "Unspecified Ref Tablet",
                [("Unspecifiedium", "500", "mg", None, None)], release="unspecified")
            add("r_unspec_candidate", "601", "Unspecified Candidate Tablet",
                [("Unspecifiedium", "500", "mg", None, None)])
            add("inc_ref", "700", "Incomplete Ref Tablet",
                [("Incompleteium", "500", "", None, None)])
            session.commit()

    # ------------------------------------------------------------- helpers

    def substitutes(self, key, **params):
        return self.client.get(
            f"/api/v1/medicines/{self.ids[key]}/substitutes", params=params
        )

    def body(self, key, **params):
        response = self.substitutes(key, **params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def candidate_ids(self, key, **params):
        return {item["id"] for item in self.body(key, **params)["candidates"]}

    # ------------------------------------------------------------- tests

    def test_exact_single_ingredient_composition(self):
        body = self.body("s_ref")
        self.assertEqual(body["total"], 1)
        candidate = body["candidates"][0]
        self.assertEqual(candidate["id"], self.ids["s_exact"])
        self.assertTrue(candidate["composition_match"])
        self.assertTrue(candidate["dosage_form_match"])
        self.assertTrue(candidate["release_type_match"])
        self.assertEqual(len(candidate["composition"]), 1)
        self.assertTrue(candidate["composition"][0]["match"])

    def test_exact_two_ingredient_combination(self):
        body = self.body("k_ref", page_size=100)
        self.assertEqual(body["total"], 3)
        for candidate in body["candidates"]:
            self.assertEqual(len(candidate["composition"]), 2)
            self.assertTrue(all(entry["match"] for entry in candidate["composition"]))

    def test_different_ingredient_count_and_missing_ingredient(self):
        ids = self.candidate_ids("k_ref", page_size=100)
        self.assertNotIn(self.ids["k_missing"], ids)

    def test_additional_ingredient_is_excluded(self):
        body = self.body("k_ref", page_size=100)
        self.assertNotIn(self.ids["k_extra"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("different_ingredient_composition"), 1)

    def test_different_ingredient_names_are_excluded(self):
        self.assertNotIn(self.ids["s_other_name"], self.candidate_ids("s_ref"))

    def test_same_ingredient_different_strength_is_excluded(self):
        body = self.body("s_ref")
        self.assertNotIn(self.ids["s_strength"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("different_strength"), 2)

    def test_different_strength_units_are_excluded(self):
        body = self.body("p_ref")
        self.assertNotIn(self.ids["p_wv"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("different_strength"), 1)

    def test_different_concentration_denominators_are_excluded(self):
        body = self.body("c_ref")
        ids = {item["id"] for item in body["candidates"]}
        self.assertNotIn(self.ids["c_per_ml"], ids)
        self.assertNotIn(self.ids["c_diff_denom"], ids)
        self.assertEqual(body["excluded_candidates"].get("different_strength"), 2)
        self.assertEqual(ids, {self.ids["c_exact"]})

    def test_different_dosage_forms_are_excluded(self):
        self.assertNotIn(self.ids["s_capsule"], self.candidate_ids("s_ref"))

    def test_different_release_types_are_excluded(self):
        body = self.body("s_ref")
        self.assertNotIn(self.ids["s_extended"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("release_type_mismatch"), 1)

    def test_unspecified_release_type_is_unverified(self):
        body = self.body("s_ref")
        self.assertNotIn(self.ids["s_unspecified"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("release_type_unverified"), 1)

    def test_unspecified_reference_release_type_cannot_verify(self):
        body = self.body("r_unspec_ref")
        self.assertFalse(body["release_type_verified"])
        self.assertEqual(body["total"], 0)
        self.assertGreater(body["excluded_candidates"].get("release_type_unverified", 0), 0)
        self.assertEqual(body["message"], NO_MATCH_MESSAGE)
        self.assertTrue(any("release type" in text.lower() for text in body["limitations"]))

    def test_ambiguous_percentage_strength_is_excluded(self):
        body = self.body("p_ref")
        self.assertNotIn(self.ids["p_bare"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("ambiguous_percentage_strength"), 1)

    def test_percentage_with_known_basis_matches(self):
        body = self.body("p_ref")
        self.assertEqual([item["id"] for item in body["candidates"]], [self.ids["p_exact"]])

    def test_missing_strength_is_excluded(self):
        body = self.body("s_ref")
        self.assertNotIn(self.ids["s_missing_unit"], {item["id"] for item in body["candidates"]})
        self.assertEqual(body["excluded_candidates"].get("incomplete_candidate_composition"), 1)

    def test_discontinued_candidate_is_excluded(self):
        self.assertNotIn(self.ids["s_inactive"], self.candidate_ids("s_ref"))

    def test_inactive_candidate_is_excluded(self):
        with self.Session() as session:
            medicine = session.get(Medicine, self.ids["s_inactive"])
            self.assertFalse(medicine.is_active)

    def test_incomplete_reference_medicine(self):
        body = self.body("inc_ref")
        self.assertFalse(body["matching_available"])
        self.assertEqual(body["candidates"], [])
        self.assertIn("cannot be verified", body["message"])
        self.assertIn("missing_strength_unit", body["message"])

    def test_ambiguous_reference_percentage_is_incomplete(self):
        body = self.body("p_ref_bare")
        self.assertFalse(body["matching_available"])
        self.assertIn("percentage_basis_missing", body["message"])

    def test_no_matching_candidates(self):
        body = self.body("n_ref")
        self.assertEqual(body["candidates"], [])
        self.assertEqual(body["total"], 0)
        self.assertEqual(body["total_pages"], 0)
        self.assertEqual(body["message"], NO_MATCH_MESSAGE)
        self.assertEqual(body["excluded_candidates"], {})

    def test_price_retrieval(self):
        candidate = self.body("s_ref")["candidates"][0]
        self.assertEqual(Decimal(str(candidate["package_mrp"])), Decimal("12.00"))
        self.assertEqual(candidate["currency"], "INR")
        self.assertEqual(candidate["price_effective_date"], "2026-12-20")
        self.assertEqual(candidate["price_effective_date_basis"], "ingestion_date")

    def test_pagination(self):
        pages = [self.body("k_ref", page=page, page_size=1) for page in (1, 2, 3)]
        self.assertTrue(all(page["total"] == 3 for page in pages))
        self.assertTrue(all(page["total_pages"] == 3 for page in pages))
        ids = [page["candidates"][0]["id"] for page in pages]
        self.assertEqual(len(ids), len(set(ids)))

    def test_sorting_by_package_price(self):
        items = self.body("k_ref", sort_by="package_price", sort_order="asc",
                          page_size=100)["candidates"]
        prices = [Decimal(str(item["package_mrp"])) for item in items]
        self.assertEqual(prices, sorted(prices))
        descending = self.body("k_ref", sort_by="package_price", sort_order="desc",
                               page_size=100)["candidates"]
        self.assertEqual(Decimal(str(descending[0]["package_mrp"])), Decimal("40.00"))

    def test_duplicate_candidate_prevention(self):
        ids = [item["id"] for item in self.body("k_ref", page_size=100)["candidates"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_missing_medicine_id(self):
        response = self.client.get("/api/v1/medicines/999999/substitutes")
        self.assertEqual(response.status_code, 404)

    def test_invalid_parameters(self):
        self.assertEqual(self.substitutes("s_ref", page_size=101).status_code, 422)
        self.assertEqual(self.substitutes("s_ref", page=0).status_code, 422)
        self.assertEqual(self.substitutes("s_ref", sort_by="unknown").status_code, 422)


if __name__ == "__main__":
    unittest.main()
