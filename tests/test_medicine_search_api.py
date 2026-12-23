"""HTTP tests for the medicine search API.

Runs against a disposable <configured database>_test database that is created
and dropped by the test class. The production database is never modified.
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


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class MedicineSearchApiTest(unittest.TestCase):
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
        cls.Session = sessionmaker(
            bind=cls.test_engine, autocommit=False, autoflush=False
        )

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
        self.seed()

    # ------------------------------------------------------------- fixtures

    def seed(self):
        with self.Session() as session:
            source = DataSource(
                name="Revooda Indian Pharmaceutical Products",
                source_type="dataset", url="", verification_date=date(2026, 12, 20),
            )
            tablet = DosageForm(name="tablet")
            syrup = DosageForm(name="syrup")
            cream = DosageForm(name="cream")
            gsk = Manufacturer(company_name="Glaxo SmithKline Pharmaceuticals Ltd")
            alembic = Manufacturer(company_name="Alembic Pharmaceuticals Ltd")
            cipla = Manufacturer(company_name="Cipla Ltd")
            micro = Manufacturer(company_name="Micro Labs Ltd")

            def medicine(source_id, brand, generic, manufacturer, dosage_form,
                         ingredients, prices=(), pack="10.0 strip"):
                item = Medicine(
                    source_product_id=source_id, brand_name=brand, generic_name=generic,
                    manufacturer=manufacturer, dosage_form=dosage_form,
                    release_type="unspecified", pack_size=pack, is_active=True,
                )
                item.ingredients = [
                    Ingredient(name=name, strength_value=Decimal(value),
                               strength_unit=unit,
                               denominator_value=Decimal(denominator) if denominator else None,
                               denominator_unit=denominator_unit)
                    for name, value, unit, denominator, denominator_unit in ingredients
                ]
                item.price_history = [
                    PriceHistory(
                        mrp=Decimal(mrp), price_per_unit=None, currency="INR",
                        effective_date=effective_date,
                        effective_date_basis="ingestion_date",
                        source_price_id=f"revooda:{source_id}:{mrp}",
                        data_source=source,
                    )
                    for mrp, effective_date in prices
                ]
                session.add(item)
                return item

            self.augmentin = medicine(
                "1", "Augmentin 625 Duo Tablet", "Amoxycillin + Clavulanic Acid", gsk, tablet,
                [("Amoxycillin", "500", "mg", None, None),
                 ("Clavulanic Acid", "125", "mg", None, None)],
                [("223.42", date(2026, 12, 20))],
            )
            self.augmentin_375 = medicine(
                "2", "Augmentin 375 Tablet", "Amoxycillin + Clavulanic Acid", gsk, tablet,
                [("Amoxycillin", "250", "mg", None, None),
                 ("Clavulanic Acid", "125", "mg", None, None)],
                [("150.00", date(2026, 12, 20))],
            )
            self.azithral = medicine(
                "3", "Azithral 500 Tablet", "Azithromycin", alembic, tablet,
                [("Azithromycin", "500", "mg", None, None)],
                [("132.36", date(2026, 12, 20))],
            )
            self.ambroxol = medicine(
                "4", "Ambroxol Syrup", "Ambroxol", cipla, syrup,
                [("Ambroxol", "30", "mg", "5", "ml")],
                [("45.50", date(2026, 12, 20))], pack="100.0 bottle",
            )
            self.hydrocort = medicine(
                "5", "Hydrocort Cream", "Hydrocortisone", cipla, cream,
                [("Hydrocortisone", "25", "% w/w", None, None)],
                [("60.00", date(2026, 12, 20))], pack="15.0 tube",
            )
            self.paracetamol = medicine(
                "6", "Paracetamol 500 Tablet", "Paracetamol", micro, tablet,
                [("Paracetamol", "500", "mg", None, None)],
                [("20.00", date(2026, 12, 20))],
            )
            self.zincovit = medicine(
                "7", "Zincovit Tablet", "Multivitamin", micro, tablet,
                [("Zinc", "50", "mg", None, None), ("Vitamin C", "75", "mg", None, None)],
                [("100.00", date(2026, 12, 20))],
            )
            self.no_price = medicine(
                "8", "NoPrice Tablet", "NoPrice", micro, tablet,
                [("NoPriceium", "5", "mg", None, None)],
                [],
            )
            self.two_price = medicine(
                "9", "TwoPrice Tablet", "TwoPrice", micro, tablet,
                [("TwoPriceium", "5", "mg", None, None)],
                [("50.00", date(2024, 1, 1)), ("60.00", date(2026, 12, 20))],
            )
            session.commit()
            self.ids = {
                "augmentin": self.augmentin.id, "augmentin_375": self.augmentin_375.id,
                "azithral": self.azithral.id, "ambroxol": self.ambroxol.id,
                "hydrocort": self.hydrocort.id, "paracetamol": self.paracetamol.id,
                "zincovit": self.zincovit.id, "no_price": self.no_price.id,
                "two_price": self.two_price.id,
            }

    # ------------------------------------------------------------- helpers

    def search(self, **params):
        return self.client.get("/api/v1/medicines/search", params=params)

    def items(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["items"]

    def detail(self, medicine_id):
        return self.client.get(f"/api/v1/medicines/{medicine_id}")

    # ------------------------------------------------------------- tests

    def test_exact_brand_search(self):
        response = self.search(q="Azithral 500 Tablet")
        items = self.items(response)
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(items[0]["id"], self.ids["azithral"])
        self.assertEqual(items[0]["search_match_type"], "exact_brand")

    def test_partial_brand_search(self):
        items = self.items(self.search(q="Augmen"))
        self.assertEqual({item["id"] for item in items},
                         {self.ids["augmentin"], self.ids["augmentin_375"]})
        self.assertTrue(all(item["brand_name"].startswith("Augmentin") for item in items))

    def test_generic_name_search(self):
        items = self.items(self.search(q="Azithromycin"))
        self.assertEqual([item["id"] for item in items], [self.ids["azithral"]])
        self.assertEqual(items[0]["search_match_type"], "exact_generic")

    def test_ingredient_name_search(self):
        items = self.items(self.search(q="Clavulanic Acid"))
        self.assertEqual({item["id"] for item in items},
                         {self.ids["augmentin"], self.ids["augmentin_375"]})
        self.assertEqual(items[0]["search_match_type"], "exact_ingredient")

    def test_ingredient_filter(self):
        items = self.items(self.search(ingredient="Azithromycin"))
        self.assertEqual([item["id"] for item in items], [self.ids["azithral"]])

    def test_case_insensitive_search(self):
        items = self.items(self.search(q="AZITHRAL 500 TABLET"))
        self.assertEqual([item["id"] for item in items], [self.ids["azithral"]])

    def test_whitespace_normalization(self):
        items = self.items(self.search(q="  azithral   500   tablet "))
        self.assertEqual([item["id"] for item in items], [self.ids["azithral"]])

    def test_punctuation_normalization(self):
        items = self.items(self.search(q="Augmentin-625"))
        self.assertEqual([item["id"] for item in items], [self.ids["augmentin"]])

    def test_manufacturer_filter(self):
        items = self.items(self.search(manufacturer="Cipla"))
        self.assertEqual({item["id"] for item in items},
                         {self.ids["ambroxol"], self.ids["hydrocort"]})
        self.assertTrue(all(item["manufacturer"] == "Cipla Ltd" for item in items))

    def test_dosage_form_filter(self):
        items = self.items(self.search(dosage_form="cream"))
        self.assertEqual([item["id"] for item in items], [self.ids["hydrocort"]])

    def test_combined_filters(self):
        items = self.items(self.search(manufacturer="Cipla", dosage_form="syrup"))
        self.assertEqual([item["id"] for item in items], [self.ids["ambroxol"]])

    def test_fuzzy_typo_matching(self):
        items = self.items(self.search(q="amoxycilin"))
        self.assertEqual({item["id"] for item in items},
                         {self.ids["augmentin"], self.ids["augmentin_375"]})
        self.assertTrue(all(item["search_match_type"] == "fuzzy" for item in items))

    def test_no_result_query(self):
        response = self.search(q="zzzzzz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])
        self.assertEqual(response.json()["total"], 0)
        self.assertEqual(response.json()["total_pages"], 0)

    def test_pagination(self):
        first = self.search(page=1, page_size=3).json()
        last = self.search(page=3, page_size=3).json()
        self.assertEqual(first["total"], 9)
        self.assertEqual(first["total_pages"], 3)
        self.assertEqual(len(first["items"]), 3)
        self.assertEqual(len(last["items"]), 3)
        self.assertFalse({item["id"] for item in first["items"]}
                         & {item["id"] for item in last["items"]})

    def test_sorting_by_price(self):
        ascending = self.items(self.search(sort_by="price", sort_order="asc", page_size=100))
        prices = [item["latest_package_price"] for item in ascending]
        self.assertEqual(prices[-1], None)
        numeric = [Decimal(str(price)) for price in prices[:-1]]
        self.assertEqual(numeric, sorted(numeric))

        descending = self.items(self.search(sort_by="price", sort_order="desc", page_size=100))
        self.assertEqual(Decimal(str(descending[0]["latest_package_price"])),
                         Decimal("223.42"))
        self.assertIsNone(descending[-1]["latest_package_price"])

    def test_sorting_by_brand_name(self):
        items = self.items(self.search(sort_by="brand_name", sort_order="asc", page_size=100))
        brands = [item["brand_name"].lower() for item in items]
        self.assertEqual(brands, sorted(brands))

    def test_duplicate_prevention_from_ingredient_joins(self):
        items = self.items(self.search(q="Augmentin"))
        self.assertEqual(len(items), 2)
        self.assertEqual(len({item["id"] for item in items}), 2)

    def test_medicine_details(self):
        response = self.detail(self.ids["augmentin"])
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["source_product_id"], "1")
        self.assertEqual(body["brand_name"], "Augmentin 625 Duo Tablet")
        self.assertEqual(body["manufacturer"], "Glaxo SmithKline Pharmaceuticals Ltd")
        self.assertEqual(body["dosage_form"], "tablet")
        self.assertEqual(Decimal(str(body["latest_package_price"])), Decimal("223.42"))
        self.assertEqual(body["currency"], "INR")
        self.assertEqual(body["price_effective_date"], "2026-12-20")
        self.assertEqual(body["price_effective_date_basis"], "ingestion_date")

    def test_missing_medicine_id(self):
        response = self.detail(999999)
        self.assertEqual(response.status_code, 404)

    def test_combination_medicine_ingredient_list(self):
        body = self.detail(self.ids["augmentin"]).json()
        self.assertEqual(len(body["ingredients"]), 2)
        self.assertEqual(
            {(ingredient["name"], Decimal(str(ingredient["strength_value"])))
             for ingredient in body["ingredients"]},
            {("Amoxycillin", Decimal("500")), ("Clavulanic Acid", Decimal("125"))},
        )

    def test_concentration_denominator_preserved(self):
        body = self.detail(self.ids["ambroxol"]).json()
        ingredient = body["ingredients"][0]
        self.assertEqual(Decimal(str(ingredient["strength_value"])), Decimal("30"))
        self.assertEqual(Decimal(str(ingredient["denominator_value"])), Decimal("5"))
        self.assertEqual(ingredient["denominator_unit"], "ml")

    def test_latest_package_price_selection(self):
        body = self.detail(self.ids["two_price"]).json()
        self.assertEqual(Decimal(str(body["latest_package_price"])), Decimal("60.00"))
        self.assertEqual(body["price_effective_date"], "2026-12-20")

    def test_null_per_unit_price(self):
        body = self.detail(self.ids["augmentin"]).json()
        self.assertIsNone(body["price_per_unit"])

    def test_medicine_without_price(self):
        body = self.detail(self.ids["no_price"]).json()
        self.assertIsNone(body["latest_package_price"])
        self.assertIsNone(body["currency"])

    def test_health_endpoint(self):
        response = self.client.get("/api/v1/medicines/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["database"], "connected")
        self.assertEqual(body["counts"],
                         {"medicines": 9, "ingredients": 12, "price_history": 9})

    def test_filters_endpoint(self):
        response = self.client.get("/api/v1/medicines/filters")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["dosage_forms"], ["cream", "syrup", "tablet"])
        self.assertEqual(body["manufacturers"],
                         ["Alembic Pharmaceuticals Ltd", "Cipla Ltd",
                          "Glaxo SmithKline Pharmaceuticals Ltd", "Micro Labs Ltd"])
        self.assertEqual(len(body["manufacturers"]), len(set(body["manufacturers"])))

    def test_invalid_parameters(self):
        self.assertEqual(self.search(page_size=101).status_code, 422)
        self.assertEqual(self.search(page=0).status_code, 422)
        self.assertEqual(self.search(sort_by="unknown").status_code, 422)


if __name__ == "__main__":
    unittest.main()
