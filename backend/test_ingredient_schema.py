"""Verify the Ingredient denominator columns support concentration strengths.

The database round-trip runs inside a transaction that is always rolled back,
so no records are added to medicine_finder.
"""

from decimal import Decimal

from sqlalchemy import inspect, text

from app.database.connection import SessionLocal, engine
from app.models import DosageForm, Ingredient, Manufacturer, Medicine

CASES = [
    ("500 mg tablet", Decimal("500"), "mg", None, None),
    ("30 mg/5 ml syrup", Decimal("30"), "mg", Decimal("5"), "ml"),
    ("1 mg/5 ml syrup", Decimal("1"), "mg", Decimal("5"), "ml"),
    ("25% w/w cream", Decimal("25"), "% w/w", None, None),
]


def check_orm_attributes() -> None:
    for label, value, unit, denominator_value, denominator_unit in CASES:
        ingredient = Ingredient(
            name=label, strength_value=value, strength_unit=unit,
            denominator_value=denominator_value, denominator_unit=denominator_unit,
        )
        assert ingredient.strength_value == value
        assert ingredient.strength_unit == unit
        assert ingredient.denominator_value == denominator_value
        assert ingredient.denominator_unit == denominator_unit
        print(f"PASS orm: {label}")


def check_database_columns() -> None:
    columns = {column["name"]: column for column in inspect(engine).get_columns("ingredients")}
    expected = {"denominator_value": "NUMERIC(12, 4)", "denominator_unit": "VARCHAR(30)"}
    for name, type_name in expected.items():
        assert name in columns, f"missing column {name}"
        assert str(columns[name]["type"]) == type_name, (name, str(columns[name]["type"]))
        assert columns[name]["nullable"] is True, f"{name} must be nullable"
        print(f"PASS column: {name} {type_name} NULL")


def count_ingredients() -> int:
    with engine.connect() as connection:
        return connection.execute(text("SELECT count(*) FROM ingredients")).scalar_one()


def check_round_trip() -> None:
    before = count_ingredients()
    session = SessionLocal()
    try:
        manufacturer = Manufacturer(company_name="__schema_test__")
        dosage_form = DosageForm(name="__schema_test__")
        medicine = Medicine(
            brand_name="__schema_test__", generic_name="test",
            manufacturer=manufacturer, dosage_form=dosage_form,
            release_type="immediate-release", pack_size="1 unit",
        )
        medicine.ingredients.append(
            Ingredient(name="Ambroxol", strength_value=Decimal("30"), strength_unit="mg",
                       denominator_value=Decimal("5"), denominator_unit="ml")
        )
        medicine.ingredients.append(
            Ingredient(name="Hydrocortisone", strength_value=Decimal("25"), strength_unit="% w/w")
        )
        session.add(medicine)
        session.flush()
        concentration_id = medicine.ingredients[0].id
        percent_id = medicine.ingredients[1].id
        session.expire_all()

        stored = session.get(Ingredient, concentration_id)
        assert stored.strength_value == Decimal("30.0000")
        assert stored.denominator_value == Decimal("5.0000")
        assert stored.denominator_unit == "ml"
        percent = session.get(Ingredient, percent_id)
        assert percent.denominator_value is None
        assert percent.strength_unit == "% w/w"
        print("PASS db round-trip: 30 mg/5 ml and 25% w/w")
    finally:
        session.rollback()
        session.close()

    after = count_ingredients()
    assert before == after, f"ingredient rows changed: {before} -> {after}"
    print(f"PASS existing records unaffected: {before} rows before, {after} after (rollback)")


if __name__ == "__main__":
    check_orm_attributes()
    check_database_columns()
    check_round_trip()
    print("All Ingredient schema checks passed.")
