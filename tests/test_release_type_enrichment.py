"""Tests for the release-type enrichment pipeline.

Runs against a disposable <configured database>_test database. The production
database is never modified, and the pipeline itself never writes to any database.
"""

import csv
import sys
import tempfile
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
    from sqlalchemy import create_engine, select, text
    from sqlalchemy.orm import sessionmaker

    from app.database.connection import Base, engine
    from app.models import DosageForm, Ingredient, Manufacturer, Medicine
    from app.services.release_type_enrichment_service import (
        ALREADY_VERIFIED,
        AMBIGUOUS,
        CONFLICT_EXISTING,
        CONFLICT_SOURCES,
        INVALID,
        NO_RELEASE,
        UNMATCHED,
        VERIFIED,
        classify_release_term,
        load_source_records,
        run_enrichment,
        sha256,
    )

SOURCE_COLUMNS = [
    "source_record_id", "brand_name", "manufacturer", "dosage_form",
    "active_ingredients", "release_term", "source_name", "source_url", "evidence",
]


def ingredient(name, strength):
    return {"name": name, "strength": strength, "full_description": f"{name} ({strength})"}


def source_row(source_record_id="S1", brand="Relief Tablet", manufacturer="Acme Pharma Ltd",
               dosage_form="tablet", ingredients=None,
               release_term="extended release", source_name="Test Source",
               source_url="https://example.test/source", evidence="label text"):
    items = ingredients if ingredients is not None else [ingredient("Paracetamol", "500mg")]
    return {
        "source_record_id": source_record_id,
        "brand_name": brand,
        "manufacturer": manufacturer,
        "dosage_form": dosage_form,
        "active_ingredients": repr(items),
        "release_term": release_term,
        "source_name": source_name,
        "source_url": source_url,
        "evidence": evidence,
    }


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class ReleaseTypeEnrichmentTest(unittest.TestCase):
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
        self.root = Path(self._tmp.name)
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "TRUNCATE price_history, ingredients, medicines, manufacturers, "
                "dosage_forms, data_sources RESTART IDENTITY CASCADE"
            ))
        self.ids = {}
        self.seed()

    def tearDown(self):
        self._tmp.cleanup()

    # ------------------------------------------------------------- fixtures

    def seed(self):
        with self.Session() as session:
            tablet = DosageForm(name="tablet")
            acme = Manufacturer(company_name="Acme Pharma Ltd")
            other = Manufacturer(company_name="Other Pharma")

            def add(key, brand, manufacturer, ingredients, release="unspecified"):
                medicine = Medicine(
                    source_product_id=str(1000 + len(self.ids)),
                    brand_name=brand, generic_name=ingredients[0][0],
                    manufacturer=manufacturer, dosage_form=tablet,
                    release_type=release, pack_size="10.0 strip", is_active=True,
                )
                medicine.ingredients = [
                    Ingredient(name=name, strength_value=Decimal(value),
                               strength_unit=unit)
                    for name, value, unit in ingredients
                ]
                session.add(medicine)
                session.flush()
                self.ids[key] = medicine.id

            add("relief", "Relief Tablet", acme, [("Paracetamol", "500", "mg")])
            add("other_composition", "Relief Tablet", acme,
                [("Cetirizine", "10", "mg")])
            add("other_strength", "Relief Tablet", acme,
                [("Paracetamol", "250", "mg")])
            add("other_manufacturer", "Relief Tablet", other,
                [("Paracetamol", "500", "mg")])
            add("twin_one", "Twin Tablet", acme, [("Ibuprofen", "200", "mg")])
            add("twin_two", "Twin Tablet", acme, [("Ibuprofen", "200", "mg")])
            add("existing_extended", "Existing Tablet", acme,
                [("Aspirin", "75", "mg")], release="extended_release")
            add("existing_immediate", "Existing Imm Tablet", acme,
                [("Aspirin", "100", "mg")], release="immediate_release")
            add("conflict", "Conflict Tablet", acme, [("Omeprazole", "20", "mg")])
            session.commit()

    # ------------------------------------------------------------- helpers

    def enrich(self, rows):
        path = self.root / "source.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=SOURCE_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        records, duplicates, total = load_source_records(path)
        with self.Session() as session:
            return run_enrichment(
                session, records, duplicates, source_path=str(path),
                source_rows=total, source_hash=sha256(path),
            )

    def release_type(self, key):
        with self.Session() as session:
            return session.get(Medicine, self.ids[key]).release_type

    # ------------------------------------------------------------- tests

    def test_explicit_immediate_release_evidence(self):
        report = self.enrich([source_row(release_term="Immediate Release")])
        self.assertEqual(report["counts"][VERIFIED], 1)
        entry = report[VERIFIED][0]
        self.assertEqual(entry["release_type_canonical"], "immediate_release")
        self.assertEqual(entry["release_term_original"], "Immediate Release")
        self.assertEqual(entry["matched_medicine"]["id"], self.ids["relief"])

    def test_explicit_extended_release_evidence(self):
        report = self.enrich([source_row(release_term="ER")])
        self.assertEqual(report["counts"][VERIFIED], 1)
        entry = report[VERIFIED][0]
        self.assertEqual(entry["release_type_canonical"], "extended_release")
        self.assertEqual(entry["release_term_original"], "ER")
        self.assertEqual(entry["matched_medicine"]["id"], self.ids["relief"])

    def test_explicit_delayed_release_evidence(self):
        report = self.enrich([source_row(release_term="delayed release")])
        self.assertEqual(report[VERIFIED][0]["release_type_canonical"], "delayed_release")

    def test_missing_release_information(self):
        report = self.enrich([source_row(release_term="")])
        self.assertEqual(report["counts"][NO_RELEASE], 1)
        self.assertEqual(report[NO_RELEASE][0]["release_term_original"], "")

    def test_unknown_release_terminology_is_not_guessed(self):
        report = self.enrich([source_row(release_term="film coated")])
        self.assertEqual(report["counts"][NO_RELEASE], 1)
        entry = report[NO_RELEASE][0]
        self.assertEqual(entry["release_type_canonical"], "unspecified")
        self.assertEqual(entry["release_term_original"], "film coated")

    def test_ambiguous_evidence(self):
        report = self.enrich([source_row(
            brand="Twin Tablet", ingredients=[ingredient("Ibuprofen", "200mg")])])
        self.assertEqual(report["counts"][AMBIGUOUS], 1)
        self.assertEqual(
            report[AMBIGUOUS][0]["candidate_medicine_ids"],
            [self.ids["twin_one"], self.ids["twin_two"]],
        )

    def test_conflicting_sources(self):
        report = self.enrich([
            source_row(source_record_id="S1", brand="Conflict Tablet",
                       ingredients=[ingredient("Omeprazole", "20mg")],
                       release_term="immediate release"),
            source_row(source_record_id="S2", brand="Conflict Tablet",
                       ingredients=[ingredient("Omeprazole", "20mg")],
                       release_term="extended release"),
        ])
        self.assertEqual(report["counts"][CONFLICT_SOURCES], 2)
        self.assertEqual(report["counts"][VERIFIED], 0)
        self.assertEqual(self.release_type("conflict"), "unspecified")

    def test_manufacturer_mismatch(self):
        matched = self.enrich([source_row(manufacturer="Other Pharma")])
        self.assertEqual(matched[VERIFIED][0]["matched_medicine"]["id"],
                         self.ids["other_manufacturer"])
        unmatched = self.enrich([source_row(manufacturer="Unknown Pharma")])
        self.assertEqual(unmatched["counts"][UNMATCHED], 1)

    def test_ingredient_composition_mismatch(self):
        report = self.enrich([source_row(
            ingredients=[ingredient("Nonexistentium", "1mg")])])
        self.assertEqual(report["counts"][UNMATCHED], 1)

    def test_strength_mismatch(self):
        report = self.enrich([source_row(
            ingredients=[ingredient("Paracetamol", "999mg")])])
        self.assertEqual(report["counts"][UNMATCHED], 1)
        matched = self.enrich([source_row(
            ingredients=[ingredient("Paracetamol", "250mg")])])
        self.assertEqual(matched[VERIFIED][0]["matched_medicine"]["id"],
                         self.ids["other_strength"])

    def test_duplicate_source_records(self):
        report = self.enrich([source_row(), source_row()])
        self.assertEqual(report["source"]["duplicates_removed"], 1)
        self.assertEqual(report["source"]["records_after_deduplication"], 1)
        self.assertEqual(report["counts"][VERIFIED], 1)

    def test_idempotent_enrichment(self):
        rows = [source_row(), source_row(source_record_id="S2", release_term="delayed release")]
        self.assertEqual(self.enrich(rows), self.enrich(rows))

    def test_preserves_existing_verified_values(self):
        report = self.enrich([
            source_row(source_record_id="S1", brand="Existing Tablet",
                       ingredients=[ingredient("Aspirin", "75mg")],
                       release_term="extended release"),
            source_row(source_record_id="S2", brand="Existing Imm Tablet",
                       ingredients=[ingredient("Aspirin", "100mg")],
                       release_term="extended release"),
        ])
        self.assertEqual(report["counts"][ALREADY_VERIFIED], 1)
        self.assertEqual(report["counts"][CONFLICT_EXISTING], 1)
        self.assertEqual(self.release_type("existing_extended"), "extended_release")
        self.assertEqual(self.release_type("existing_immediate"), "immediate_release")

    def test_invalid_source_record(self):
        report = self.enrich([{
            **source_row(),
            "active_ingredients": "not a list",
        }])
        self.assertEqual(report["counts"][INVALID], 1)

    def test_release_term_mapping_preserves_original(self):
        self.assertEqual(classify_release_term("SR"), ("modified_release", "SR"))
        self.assertEqual(classify_release_term("Tablet"), ("unspecified", "Tablet"))


if __name__ == "__main__":
    unittest.main()
