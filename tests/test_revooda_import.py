"""Importer tests against an isolated PostgreSQL test database.

The test database is created from the configured server as
<configured database>_test and dropped afterwards. medicine_finder itself is
never touched.
"""

import csv
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
    if path not in sys.path:
        sys.path.insert(0, path)

from scripts.clean_revooda import run_pipeline  # noqa: E402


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
    from sqlalchemy import create_engine, func, select, text
    from sqlalchemy.orm import selectinload, sessionmaker

    from app.database.connection import Base, engine
    from app.ingestion import RevoodaImporter, load_dataset
    from app.models import (
        DataSource,
        DosageForm,
        Ingredient,
        Manufacturer,
        Medicine,
        PriceHistory,
    )

INGESTION_DATE = date(2026, 12, 20)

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


def make_raw_row(product_id="1", brand="Testol 500 Tablet", manufacturer="Test Pharma Ltd",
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


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class ImportPipelineTest(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        cls.test_engine.dispose()
        with cls.admin_engine.connect() as connection:
            connection.execute(text(
                f'DROP DATABASE IF EXISTS "{cls.test_db_name}" WITH (FORCE)'
            ))
        cls.admin_engine.dispose()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.processed = Path(self._tmp.name) / "processed"
        self.reports = Path(self._tmp.name) / "reports"
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "TRUNCATE price_history, ingredients, medicines, manufacturers, "
                "dosage_forms, data_sources RESTART IDENTITY CASCADE"
            ))

    def tearDown(self):
        self._tmp.cleanup()

    # ------------------------------------------------------------- helpers

    def clean(self, rows):
        raw_path = Path(self._tmp.name) / "raw.csv"
        with raw_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=RAW_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        with redirect_stdout(io.StringIO()):
            run_pipeline(
                raw_path=raw_path, processed_dir=self.processed, reports_dir=self.reports
            )

    def import_rows(self, rows, limit=None, batch_size=100):
        self.clean(rows)
        return self.import_cleaned(limit=limit, batch_size=batch_size)

    def import_cleaned(self, limit=None, batch_size=100):
        bundle = load_dataset(
            self.processed / "revooda_medicines_clean.csv",
            self.processed / "revooda_ingredients_clean.csv",
        )
        importer = RevoodaImporter(
            self.Session, batch_size=batch_size, today=INGESTION_DATE
        )
        return importer.run(bundle, limit=limit), importer

    def count(self, model):
        with self.Session() as session:
            return session.scalar(select(func.count()).select_from(model))

    def source_ids(self):
        with self.Session() as session:
            return set(session.scalars(select(Medicine.source_product_id)))

    def medicine_by_source(self, source_id):
        with self.Session() as session:
            return session.scalar(
                select(Medicine)
                .options(selectinload(Medicine.ingredients))
                .where(Medicine.source_product_id == source_id)
            )

    # ------------------------------------------------------------- tests

    def test_single_ingredient_medicine(self):
        stats, _ = self.import_rows([make_raw_row()])
        self.assertEqual(
            (stats.imported_medicines, stats.imported_ingredients, stats.imported_prices),
            (1, 1, 1),
        )
        medicine = self.medicine_by_source("1")
        self.assertEqual(medicine.brand_name, "Testol 500 Tablet")
        self.assertEqual(medicine.release_type, "unspecified")
        self.assertEqual(medicine.pack_size, "10.0 strip")
        entry = medicine.ingredients[0]
        self.assertEqual(
            (entry.name, entry.strength_value, entry.strength_unit),
            ("Paracetamol", Decimal("500"), "mg"),
        )
        self.assertIsNone(entry.denominator_value)

    def test_combination_medicine(self):
        items = [ingredient("Amoxycillin", "500mg"), ingredient("Clavulanic Acid", "125mg")]
        stats, _ = self.import_rows([make_raw_row(ingredients=items)])
        self.assertEqual(stats.imported_ingredients, 2)
        self.assertEqual(self.count(Ingredient), 2)
        self.assertEqual(
            {e.name for e in self.medicine_by_source("1").ingredients},
            {"Amoxycillin", "Clavulanic Acid"},
        )

    def test_concentration_strength(self):
        self.import_rows([make_raw_row(
            dosage_form="syrup", pack_unit="bottle",
            ingredients=[ingredient("Ambroxol", "30mg/5ml")],
        )])
        entry = self.medicine_by_source("1").ingredients[0]
        self.assertEqual(entry.strength_value, Decimal("30"))
        self.assertEqual(entry.denominator_value, Decimal("5"))
        self.assertEqual(entry.denominator_unit, "ml")

    def test_percentage_strength(self):
        self.import_rows([make_raw_row(
            dosage_form="cream", pack_unit="tube",
            ingredients=[ingredient("Hydrocortisone", "25% w/w")],
        )])
        entry = self.medicine_by_source("1").ingredients[0]
        self.assertEqual(entry.strength_unit, "% w/w")
        self.assertIsNone(entry.denominator_value)

    def test_missing_optional_fields(self):
        stats, _ = self.import_rows([make_raw_row(pack_size="", pack_unit="")])
        self.assertEqual(stats.imported_medicines, 1)
        medicine = self.medicine_by_source("1")
        self.assertEqual(medicine.pack_size, "unspecified")
        self.assertIsNone(medicine.ingredients[0].denominator_value)

    def test_manufacturer_reuse(self):
        self.import_rows([
            make_raw_row(product_id="1", brand="Brand A Tablet"),
            make_raw_row(product_id="2", brand="Brand B Tablet", pack_size="5.0"),
        ])
        self.assertEqual(self.count(Manufacturer), 1)
        with self.Session() as session:
            manufacturer_ids = set(session.scalars(select(Medicine.manufacturer_id)))
        self.assertEqual(len(manufacturer_ids), 1)

    def test_dosage_form_reuse(self):
        self.import_rows([
            make_raw_row(product_id="1", brand="Brand A Tablet"),
            make_raw_row(product_id="2", brand="Brand B Tablet", pack_size="5.0"),
        ])
        self.assertEqual(self.count(DosageForm), 1)

    def test_duplicate_import_prevention(self):
        self.import_rows([make_raw_row(product_id="1"),
                          make_raw_row(product_id="2", brand="Other Tablet")])
        before = (self.count(Medicine), self.count(Ingredient),
                  self.count(PriceHistory), self.count(DataSource))
        stats, _ = self.import_cleaned()
        after = (self.count(Medicine), self.count(Ingredient),
                 self.count(PriceHistory), self.count(DataSource))
        self.assertEqual(stats.imported_medicines, 0)
        self.assertEqual(stats.duplicate_medicines_skipped, 2)
        self.assertEqual(before, after)
        self.assertEqual(before[3], 1)

    def test_transaction_rollback_keeps_good_records(self):
        stats, _ = self.import_rows([
            make_raw_row(product_id="1", brand="Good Tablet"),
            make_raw_row(product_id="2", brand="Bad Tablet",
                         ingredients=[ingredient("X" * 300, "5mg")]),
        ], batch_size=10)
        self.assertEqual(stats.imported_medicines, 1)
        self.assertEqual(stats.batches_committed, 1)
        self.assertEqual(stats.batches_rolled_back, 0)
        self.assertEqual([f["product_id"] for f in stats.failed_records], ["2"])
        self.assertEqual(self.source_ids(), {"1"})
        self.assertEqual(self.count(Ingredient), 1)
        self.assertIsNone(self.medicine_by_source("2"))

    def test_price_preservation(self):
        self.import_rows([make_raw_row(price="223.42")])
        with self.Session() as session:
            price = session.scalar(select(PriceHistory))
        self.assertEqual(price.mrp, Decimal("223.42"))
        self.assertIsNone(price.price_per_unit)
        self.assertEqual(price.currency, "INR")
        self.assertEqual(price.effective_date, INGESTION_DATE)
        self.assertEqual(price.effective_date_basis, "ingestion_date")
        self.assertEqual(price.source_price_id, "revooda:1:223.42")

    def test_source_product_id_traceability(self):
        self.import_rows([make_raw_row(product_id="42")])
        self.assertEqual(self.source_ids(), {"42"})
        with self.Session() as session:
            price = session.scalar(select(PriceHistory))
            self.assertEqual(price.source_price_id, "revooda:42:10")

    def test_manual_review_products_are_not_imported(self):
        stats, _ = self.import_rows([
            make_raw_row(product_id="1"),
            make_raw_row(product_id="2", brand="Unresolved Tablet",
                         ingredients=[ingredient("Foo", "", "Foo (NA)")]),
        ])
        self.assertEqual(stats.imported_medicines, 1)
        self.assertEqual(stats.excluded.get("manual_review"), 1)
        self.assertEqual(self.source_ids(), {"1"})

    def test_same_identity_fields_different_strengths_coexist(self):
        stats, _ = self.import_rows([
            make_raw_row(product_id="1", ingredients=[ingredient("Paracetamol", "500mg")]),
            make_raw_row(product_id="2", ingredients=[ingredient("Paracetamol", "250mg")]),
        ])
        self.assertEqual(stats.imported_medicines, 2)
        self.assertEqual(stats.imported_ingredients, 2)
        self.assertEqual(self.count(Medicine), 2)
        with self.Session() as session:
            strengths = set(session.scalars(select(Ingredient.strength_value)))
        self.assertEqual(strengths, {Decimal("500"), Decimal("250")})

    def test_same_brand_manufacturer_different_compositions_coexist(self):
        stats, _ = self.import_rows([
            make_raw_row(product_id="1", ingredients=[ingredient("Paracetamol", "500mg")]),
            make_raw_row(product_id="2", ingredients=[
                ingredient("Paracetamol", "500mg"), ingredient("Cetirizine", "10mg"),
            ]),
        ])
        self.assertEqual(stats.imported_medicines, 2)
        self.assertEqual(stats.imported_ingredients, 3)
        self.assertEqual(self.count(Medicine), 2)

    def test_same_brand_different_dosage_forms_coexist(self):
        stats, _ = self.import_rows([
            make_raw_row(product_id="1", dosage_form="tablet"),
            make_raw_row(product_id="2", dosage_form="syrup", pack_unit="bottle"),
        ])
        self.assertEqual(stats.imported_medicines, 2)
        self.assertEqual(self.count(DosageForm), 2)
        self.assertEqual(self.count(Medicine), 2)

    def test_different_source_ids_with_identical_identity_fields_coexist(self):
        stats, _ = self.import_rows([
            make_raw_row(product_id="1"),
            make_raw_row(product_id="2"),
        ])
        self.assertEqual(stats.imported_medicines, 2)
        self.assertEqual(stats.imported_prices, 2)
        self.assertEqual(self.source_ids(), {"1", "2"})
        self.assertEqual(self.count(Medicine), 2)


if __name__ == "__main__":
    unittest.main()
