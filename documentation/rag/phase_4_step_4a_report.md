# Phase 4 Step 4A report – admin authentication and document approval

## Files created

Backend:

- `app/models/user.py`, `app/models/admin_audit_event.py`
- `app/services/auth_service.py`
- `app/api/dependencies.py`
- `app/schemas/auth_schema.py`
- `app/api/v1/routes/auth_routes.py`, `user_admin_routes.py`
- `alembic/versions/61de2137bb86_add_users_and_admin_audit.py`
- `scripts/bootstrap_admin.py`

Frontend:

- `src/admin/adminApi.js`, `AuthContext.jsx`, `ProtectedRoute.jsx`,
  `AdminLayout.jsx`, `AdminLoginPage.jsx`, `AdminDashboardPage.jsx`,
  `AdminDocumentsPage.jsx`, `AdminDocumentPage.jsx`, `AdminReviewersPage.jsx`,
  `admin.css`
- `src/test/admin.test.jsx`

Tests/docs:

- `tests/test_auth_authorization.py`
- `documentation/rag/admin_authentication.md`,
  `source_acquisition_validation.md`, `admin_workflow.md`,
  `phase_4_step_4a_report.md`

## Files modified

- `backend/app/models/rag_document_review.py` (actor columns)
- `backend/app/models/__init__.py`
- `backend/app/services/rag_review_service.py`, `rag_medicine_linking_service.py`,
  `rag_chunking_service.py`, `rag_eligibility_service.py`
- `backend/app/schemas/rag_document_schema.py`, `rag_review_schema.py`
- `backend/app/api/v1/routes/rag_document_routes.py`, `rag_workflow_routes.py`
- `backend/app/api/v1/router.py`
- `frontend/src/App.jsx`, `src/api/client.js`
- `tests/rag_support.py`, `test_rag_documents_api.py`,
  `test_rag_review_workflow.py`, `test_rag_medicine_linking.py`,
  `test_rag_chunking.py`
- `requirements.txt` (argon2-cffi, PyJWT)
- `backend/.env` (local `JWT_SECRET`; not committed)

## Migration revision

`61de2137bb86` (`add users and admin audit`), from `1ae4c2e81355`:
creates `users` and `admin_audit_events`, and adds `actor_user_id`/`actor_role`
to `rag_document_reviews`. Applied; `alembic check` reports no drift.

## Authentication implementation

- Argon2id password hashes; 12–128 character policy with three character classes.
- HS256 JWT, 30-minute lifetime, `JWT_SECRET` required from the environment.
- Login rate limiting (5 attempts / 60 s per email + IP, in process).
- Generic login errors for unknown, wrong-password and inactive accounts.
- Role and account status are re-read from the database on every request.
- Bootstrap CLI for the first administrator; no public registration.
- Admin-only account creation, role changes, deactivation/reactivation and
  password resets, all audited.

## Role authorization

Admin / reviewer / read-only as documented in `admin_authentication.md`.
Document and account-management routes are protected; public medicine
catalogue routes remain public. Request-body reviewer identity was removed
from schemas and is ignored.

## Admin frontend

Routes: `/admin/login`, `/admin`, `/admin/documents`,
`/admin/documents/:documentId`, `/admin/reviewers` (admin only).
The area is a separate protected layout, not part of the public catalogue.
Marked as a local development/admin prototype because no production-grade
session hardening (MFA, refresh, HttpOnly cookies) exists yet.

## Source acquisition results

No genuine document with sufficiently clear reuse permission was available;
no document was downloaded or approved. See `source_acquisition_validation.md`.
Synthetic PDFs are used for technical tests only.

## End-to-end validation

Covered by automated tests against a disposable PostgreSQL test database:
authenticated upload → source verification → licensing decision → approval →
medicine link → chunk generation → eligibility. A genuine-source run was not
performed (blocked by licensing).

## Security test results

24 authentication/authorization/audit tests pass: valid/invalid/unknown login,
expired and invalid tokens, deactivated account, Argon2id hash verification, no
secret leakage, rate limiting, anonymous rejection, read-only restrictions,
reviewer restrictions (no admin creation, no revocation), admin management,
body-identity override prevention, public catalogue access, actor/role audit,
and append-only audit surfaces.

## Regression results

- Backend: **268 tests pass**.
- Frontend: **29 tests pass**; ESLint passes; production build passes.
- Medicine catalogue counts and existing APIs unchanged.

## Known limitations

- No MFA, refresh tokens or email password recovery.
- In-process rate limiting is per worker.
- The admin frontend is a prototype; backend authorization is authoritative.
- No genuine source document was validated.
- No embeddings, vector store or RAG generation exist yet.
