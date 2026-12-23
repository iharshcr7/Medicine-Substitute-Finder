"""Create the first administrator account securely.

Usage:
    set ADMIN_BOOTSTRAP_EMAIL=admin@example.com
    set ADMIN_BOOTSTRAP_PASSWORD=...        (or leave unset to be prompted)
    python scripts/bootstrap_admin.py

Never prints the password. Refuses if an administrator already exists.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = PROJECT_ROOT / "backend"
for path in (str(PROJECT_ROOT), str(BACKEND_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.database.connection import SessionLocal  # noqa: E402
from app.services.auth_service import AuthError, bootstrap_admin  # noqa: E402


def main() -> int:
    email = os.getenv("ADMIN_BOOTSTRAP_EMAIL") or input("Administrator email: ").strip()
    password = os.getenv("ADMIN_BOOTSTRAP_PASSWORD")
    if not password:
        password = getpass.getpass("Administrator password: ")
        confirmation = getpass.getpass("Confirm password: ")
        if password != confirmation:
            print("Passwords do not match.")
            return 1

    with SessionLocal() as session:
        try:
            user = bootstrap_admin(session, email=email, password=password)
        except AuthError as exc:
            print(f"Bootstrap refused: {exc}")
            return 1
    print(f"Administrator created: {user.email} (role: {user.role}).")
    print("The password was not printed or stored in plaintext.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
