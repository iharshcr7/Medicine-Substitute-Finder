"""Shared fixtures for RAG workflow tests. This module contains no tests."""

import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for path in (str(PROJECT_ROOT), str(PROJECT_ROOT / "backend")):
    if path not in sys.path:
        sys.path.insert(0, path)

import pymupdf  # noqa: E402

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
REVIEWER = "admin@example.test"


def make_pdf(pages: list[dict]) -> bytes:
    """Build a synthetic PDF. Each page: {'text': str, 'image': bool}."""
    document = pymupdf.open()
    for spec in pages:
        page = document.new_page()
        if spec.get("text"):
            page.insert_textbox(
                pymupdf.Rect(50, 50, 550, 800), spec["text"], fontsize=10
            )
        if spec.get("image"):
            page.insert_image(pymupdf.Rect(72, 120, 122, 170), stream=TINY_PNG)
    content = document.tobytes()
    document.close()
    return content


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
    from app.services import auth_service

TEST_PASSWORD = "TestPassword!234"


@unittest.skipUnless(BACKEND_AVAILABLE, "PostgreSQL backend is not available")
class RagApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._jwt_patcher = patch.dict(
            os.environ, {"JWT_SECRET": "test-jwt-secret-with-at-least-32-bytes"}
        )
        cls._jwt_patcher.start()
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
        cls._jwt_patcher.stop()

    def setUp(self):
        with self.test_engine.begin() as connection:
            connection.execute(text(
                "TRUNCATE rag_document_chunks, rag_document_medicine_links, "
                "rag_document_reviews, rag_document_pages, rag_documents, "
                "admin_audit_events, users CASCADE"
            ))
        auth_service.reset_rate_limits()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = patch.dict(os.environ, {"RAG_DOCUMENT_ROOT": self._tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self._tmp.name)
        self.pdf = make_pdf([
            {"text": "Indications\nSynthetic label text for testing."},
            {"text": "Warnings\nSynthetic warning text for testing."},
        ])
        self.admin_account = self.create_account("admin", "admin@example.test")
        self.authenticate(self.admin_account)

    # ------------------------------------------------------------- auth helpers

    def create_account(self, role, email=None) -> dict:
        email = email or f"{role}@example.test"
        with self.Session() as session:
            user = auth_service.create_user(
                session, email=email, password=TEST_PASSWORD, role=role,
                actor=None, reason="test account",
            )
            return {"id": user.id, "email": user.email, "role": user.role,
                    "token": auth_service.create_access_token(user)}

    def authenticate(self, account: dict) -> None:
        self.client.headers["Authorization"] = f"Bearer {account['token']}"

    def authenticate_as(self, role) -> dict:
        account = self.create_account(role, f"{role}-{uuid4().hex[:8]}@example.test")
        self.authenticate(account)
        return account

    def logout_client(self) -> None:
        self.client.headers.pop("Authorization", None)

    # ------------------------------------------------------------- helpers

    def upload(self, metadata=None, content=None, filename="label.pdf"):
        return self.client.post(
            "/api/v1/rag/documents",
            files={"file": (filename, content if content is not None else self.pdf,
                            "application/pdf")},
            data=metadata or {},
        )

    def upload_document(self, metadata=None, content=None) -> dict:
        response = self.upload(metadata=metadata, content=content)
        self.assertIn(response.status_code, (200, 201), response.text)
        return response.json()["document"]

    def post(self, path, payload=None):
        return self.client.post(path, json=payload if payload is not None else {})

    def get(self, path, **params):
        return self.client.get(path, params=params)

    def stored_path(self, document) -> Path:
        digest = document["document_hash"]
        return self.root / digest[:2] / f"{digest}.pdf"

    def required_metadata(self, **overrides) -> dict:        return {
            "source_name": "Test Source",
            "source_url": "https://example.test/label",
            "document_type": "prescribing_information",
            "country": "India",
            "jurisdiction": "India-CDSCO",
            **overrides,
        }

    def submit_licence_evidence(self, document_id, expiration_date=None, **overrides):
        payload = {
            "reason": "Licence evidence collected",
            "licence_name": "Test reuse permission",
            "permission_granted_by": "Test Publisher",
            "permitted_usage": "local processing and storage",
            "jurisdiction": "India",
            "permission_scopes": {
                "storage": True, "extraction": True, "normalization": True,
                "chunking": True, "indexing": True, "retrieval": True,
                "intended_use": True,
            },
            **overrides,
        }
        if expiration_date:
            payload["expiration_date"] = expiration_date
        return self.post(
            f"/api/v1/rag/documents/{document_id}/licence-evidence", payload
        )

    def verify_licence(self, document_id, status="approved", jurisdiction="India"):
        self.submit_licence_evidence(document_id, jurisdiction=jurisdiction)
        return self.post(f"/api/v1/rag/documents/{document_id}/licensing-review", {
            "reason": "Licence terms reviewed",
            "licence_status": status,
            "evidence_reference": "Terms page reviewed",
        })

    def submit_source_evidence(self, document_id, url="https://example.test/label"):
        return self.post(f"/api/v1/rag/documents/{document_id}/source-evidence", {
            "reason": "Source evidence collected",
            "official_source_url": url,
            "publisher": "Test Source",
            "source_document_reference": "ref-1",
            "publication_information": "Test publication",
            "evidence_notes": "Checked the official source page",
        })

    def verify_source(self, document_id, *, authentic=True, country="India",
                      jurisdiction="India-CDSCO", category="A"):
        self.submit_source_evidence(document_id)
        return self.post(f"/api/v1/rag/documents/{document_id}/source-verification", {
            "reason": "Source authenticity and jurisdiction checked",
            "source_authentic": authentic,
            "source_category": category,
            "country": country,
            "jurisdiction": jurisdiction,
            "classification": "product_specific",
        })

    def approve(self, document_id, *, acknowledge=False,
                reason="Approved after review"):
        return self.post(f"/api/v1/rag/documents/{document_id}/review/approve", {
            "reason": reason,
            "extraction_limitations_acknowledged": acknowledge,
        })

    def approved_document(self, metadata=None, content=None) -> dict:
        document = self.upload_document(
            metadata=self.required_metadata(**(metadata or {})), content=content
        )
        self.assertEqual(self.verify_licence(document["id"]).status_code, 200)
        self.assertEqual(self.verify_source(document["id"]).status_code, 200)
        self.assertEqual(self.approve(document["id"]).status_code, 200)
        return document

    def seed_medicine_link(self, document_id, *, status="approved",
                           link_type="product_level"):
        """Create a medicine with one document link in the given state."""
        from decimal import Decimal
        from uuid import UUID, uuid4

        from app.models import (
            DosageForm, Ingredient, Manufacturer, Medicine, RagDocument,
            RagDocumentMedicineLink,
        )

        with self.Session() as session:
            suffix = uuid4().hex[:8]
            tablet = DosageForm(name=f"tablet-{suffix}")
            manufacturer = Manufacturer(company_name=f"Acme Pharma {suffix}")
            medicine = Medicine(
                source_product_id=f"src-{suffix}",
                brand_name=f"Acme Tablet {suffix}",
                generic_name="Paracetamol",
                manufacturer=manufacturer,
                dosage_form=tablet,
                release_type="unspecified",
                pack_size="10.0 strip",
                is_active=True,
            )
            medicine.ingredients = [Ingredient(
                name="Paracetamol", strength_value=Decimal("500"),
                strength_unit="mg",
            )]
            session.add(medicine)
            session.flush()
            link = RagDocumentMedicineLink(
                document_id=UUID(document_id),
                medicine_id=medicine.id,
                link_type=link_type,
                match_basis={"comparisons": {"strengths": True}},
                link_status=status,
                reviewed_by="admin@example.test",
                review_reason="Synthetic test link",
            )
            session.add(link)
            session.flush()
            if status == "approved":
                document = session.get(RagDocument, UUID(document_id))
                document.link_status = link_type
            session.commit()
            return medicine.id, link.id
