"""Check that the configured SQLAlchemy engine can reach PostgreSQL."""

from sqlalchemy import text

try:
    from app.database.connection import engine
except RuntimeError as exc:
    raise SystemExit(f"Database configuration error: {exc}") from exc


def main() -> int:
    try:
        with engine.connect() as connection:
            database, version = connection.execute(
                text("SELECT current_database(), version()")
            ).one()
    except Exception as exc:
        print("Database connection failed!")
        print(f"Error: {exc}")
        return 1

    print("Database connection successful!")
    print(f"Database: {database}")
    print(f"PostgreSQL: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
