"""Authentication, role authorization and administrative audit tests."""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tests.rag_support import BACKEND_AVAILABLE, RagApiTestCase, TEST_PASSWORD  # noqa: E402

if BACKEND_AVAILABLE:
    import jwt
    from sqlalchemy import select, text

    from app.models.admin_audit_event import AdminAuditEvent
    from app.models.user import User
    from app.services import auth_service


class AuthAuthorizationTest(RagApiTestCase):
    # ------------------------------------------------------------- helpers

    def login(self, email, password):
        return self.client.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )

    def me(self, token):
        return self.client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
        )

    # ------------------------------------------------------------- authentication

    def test_valid_login(self):
        self.logout_client()
        response = self.login(self.admin_account["email"], TEST_PASSWORD)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["token_type"], "bearer")
        self.assertEqual(body["user"]["email"], self.admin_account["email"])
        self.assertEqual(body["user"]["role"], "admin")
        self.assertEqual(self.me(body["access_token"]).status_code, 200)

    def test_invalid_password(self):
        self.logout_client()
        response = self.login(self.admin_account["email"], "wrong-password-123")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "Invalid email or password")

    def test_unknown_account_returns_same_generic_error(self):
        self.logout_client()
        unknown = self.login("nobody@example.test", TEST_PASSWORD)
        wrong = self.login(self.admin_account["email"], "wrong-password-123")
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(unknown.json()["detail"], wrong.json()["detail"])

    def test_expired_token(self):
        expired = jwt.encode(
            {"sub": str(self.admin_account["id"]),
             "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
            os.environ["JWT_SECRET"], algorithm="HS256",
        )
        response = self.client.get(
            "/api/v1/rag/documents",
            headers={"Authorization": f"Bearer {expired}"},
        )
        self.assertEqual(response.status_code, 401)

    def test_invalid_token(self):
        response = self.client.get(
            "/api/v1/rag/documents", headers={"Authorization": "Bearer not-a-token"}
        )
        self.assertEqual(response.status_code, 401)

    def test_deactivated_account(self):
        reviewer = self.authenticate_as("reviewer")
        self.authenticate(self.admin_account)
        update = self.client.patch(
            f"/api/v1/admin/users/{reviewer['id']}",
            json={"is_active": False, "reason": "Left the team"},
        )
        self.assertEqual(update.status_code, 200, update.text)
        self.authenticate(reviewer)
        self.assertEqual(self.client.get("/api/v1/rag/documents").status_code, 401)

    def test_password_hash_verification(self):
        with self.Session() as session:
            user = session.scalar(
                select(User).where(User.email == self.admin_account["email"])
            )
        self.assertNotEqual(user.password_hash, TEST_PASSWORD)
        self.assertTrue(user.password_hash.startswith("$argon2id$"))
        self.assertTrue(auth_service.verify_password(user.password_hash, TEST_PASSWORD))
        self.assertFalse(auth_service.verify_password(user.password_hash, "wrong"))

    def test_no_password_or_token_leakage(self):
        self.logout_client()
        response = self.login(self.admin_account["email"], TEST_PASSWORD)
        text = response.text
        self.assertNotIn(TEST_PASSWORD, text)
        self.assertNotIn("password_hash", text)
        self.assertNotIn("$argon2", text)
        listing = self.client.get("/api/v1/admin/users")
        # Not authenticated: rejected before any data is returned.
        self.assertEqual(listing.status_code, 401)

    def test_login_rate_limit(self):
        self.logout_client()
        for _ in range(auth_service.LOGIN_MAX_ATTEMPTS):
            self.assertEqual(
                self.login(self.admin_account["email"], "wrong-password-123").status_code,
                401,
            )
        self.assertEqual(
            self.login(self.admin_account["email"], "wrong-password-123").status_code,
            429,
        )

    # ------------------------------------------------------------- authorization

    def test_anonymous_upload_rejected(self):
        self.logout_client()
        response = self.upload()
        self.assertEqual(response.status_code, 401)

    def test_anonymous_approval_rejected(self):
        document = self.upload_document()
        self.logout_client()
        response = self.client.post(
            f"/api/v1/rag/documents/{document['id']}/review/approve",
            json={"reason": "anonymous"},
        )
        self.assertEqual(response.status_code, 401)

    def test_read_only_cannot_upload(self):
        self.authenticate_as("read_only")
        self.assertEqual(self.upload().status_code, 403)

    def test_read_only_can_view_documents(self):
        self.authenticate_as("read_only")
        self.assertEqual(self.client.get("/api/v1/rag/documents").status_code, 200)

    def test_reviewer_can_upload(self):
        self.authenticate_as("reviewer")
        self.assertEqual(self.upload().status_code, 201)

    def test_reviewer_cannot_create_admin(self):
        self.authenticate_as("reviewer")
        response = self.client.post("/api/v1/admin/users", json={
            "email": "new-admin@example.test",
            "password": "AnotherStrong!234",
            "role": "admin",
            "reason": "should not work",
        })
        self.assertEqual(response.status_code, 403)

    def test_reviewer_cannot_revoke_approval(self):
        document = self.upload_document()
        self.authenticate_as("reviewer")
        response = self.client.post(
            f"/api/v1/rag/documents/{document['id']}/review/revoke",
            json={"reason": "should not work"},
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_can_manage_users(self):
        created = self.client.post("/api/v1/admin/users", json={
            "email": "managed@example.test",
            "password": "ManagedPass!234",
            "role": "reviewer",
            "reason": "New reviewer",
        })
        self.assertEqual(created.status_code, 201, created.text)
        user_id = created.json()["id"]
        promoted = self.client.patch(
            f"/api/v1/admin/users/{user_id}",
            json={"role": "read_only", "reason": "Role change"},
        )
        self.assertEqual(promoted.status_code, 200)
        self.assertEqual(promoted.json()["role"], "read_only")
        deactivated = self.client.patch(
            f"/api/v1/admin/users/{user_id}",
            json={"is_active": False, "reason": "Deactivate"},
        )
        self.assertFalse(deactivated.json()["is_active"])

    def test_body_identity_cannot_override_authenticated_identity(self):
        document = self.upload_document()
        reviewer = self.authenticate_as("reviewer")
        response = self.client.post(
            f"/api/v1/rag/documents/{document['id']}/review/request-changes",
            json={"reason": "Needs metadata", "reviewer_identifier": "attacker@example.test"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        history = self.client.get(
            f"/api/v1/rag/documents/{document['id']}/review"
        ).json()
        latest = history["reviews"][-1]
        self.assertEqual(latest["reviewer_identifier"], reviewer["email"])
        self.assertEqual(latest["actor_user_id"], reviewer["id"])
        self.assertEqual(latest["actor_role"], "reviewer")

    def test_public_catalogue_endpoints_remain_public(self):
        self.logout_client()
        for path in (
            "/api/v1/medicines/search?q=Augmentin&page_size=1",
            "/api/v1/medicines/2",
            "/api/v1/medicines/2/substitutes",
            "/api/v1/medicines/2/price-comparison?page_size=1",
            "/api/v1/medicines/health",
            "/api/v1/medicines/filters",
        ):
            status = self.client.get(path).status_code
            self.assertNotIn(status, (401, 403), path)
        for path in ("/api/v1/medicines/search?q=Augmentin&page_size=1",
                     "/api/v1/medicines/health", "/api/v1/medicines/filters"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    # ------------------------------------------------------------- audit

    def test_admin_audit_records_actor(self):
        self.logout_client()
        self.login(self.admin_account["email"], TEST_PASSWORD)
        with self.Session() as session:
            event = session.scalar(
                select(AdminAuditEvent)
                .where(AdminAuditEvent.action == "login_succeeded")
                .order_by(AdminAuditEvent.id.desc())
            )
        self.assertEqual(event.actor_email, self.admin_account["email"])
        self.assertEqual(event.actor_role, "admin")
        self.assertEqual(event.actor_user_id, self.admin_account["id"])

    def test_account_management_is_audited(self):
        created = self.client.post("/api/v1/admin/users", json={
            "email": "audited@example.test",
            "password": "AuditedPass!234",
            "role": "reviewer",
            "reason": "Audited creation",
        }).json()
        with self.Session() as session:
            event = session.scalar(
                select(AdminAuditEvent)
                .where(AdminAuditEvent.action == "user_created")
                .order_by(AdminAuditEvent.id.desc())
            )
        self.assertEqual(event.actor_email, self.admin_account["email"])
        self.assertEqual(event.actor_role, "admin")
        self.assertEqual(event.target_user_id, created["id"])
        self.assertNotIn("password", (event.event_metadata or {}))

    def test_bootstrap_admin_creates_first_admin_and_refuses_second(self):
        with self.test_engine.begin() as connection:
            connection.execute(text("TRUNCATE admin_audit_events, users CASCADE"))
        with self.Session() as session:
            user = auth_service.bootstrap_admin(
                session, email="first@example.test", password="Bootstrap!Pass123"
            )
            self.assertEqual(user.role, "admin")
            with self.assertRaises(auth_service.AuthError):
                auth_service.bootstrap_admin(
                    session, email="second@example.test", password="Bootstrap!Pass123"
                )
        with self.Session() as session:
            self.assertEqual(len(auth_service.list_users(session)), 1)

    def test_password_policy(self):
        for weak in ("short", "alllowercaseonly", "123456789012"):
            with self.assertRaises(auth_service.AuthError):
                auth_service.validate_password(weak)
        auth_service.validate_password("GoodPassword!23")

    def test_audit_records_cannot_be_edited_or_deleted(self):
        document = self.upload_document()
        self.assertEqual(self.client.delete(
            f"/api/v1/rag/documents/{document['id']}/review").status_code, 405)
        self.assertEqual(self.client.put(
            f"/api/v1/admin/users/{self.admin_account['id']}",
            json={"role": "read_only", "reason": "nope"}).status_code, 405)


if __name__ == "__main__":
    unittest.main()
