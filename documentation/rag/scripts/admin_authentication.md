# Admin authentication

## Architecture

```
React admin area ──(Bearer JWT)──► FastAPI dependencies ──► SQLAlchemy User
                                        │
                                        ├── 401 unauthenticated / inactive
                                        └── 403 wrong role
```

- Accounts live in the `users` table (`id`, `email`, `password_hash`, `role`,
  `is_active`, timestamps).
- Roles: `admin`, `reviewer`, `read_only`.
- Authentication dependencies are in `backend/app/api/dependencies.py`;
  account logic is in `backend/app/services/auth_service.py`.

## Password hashing

- Argon2id via `argon2-cffi` (default `PasswordHasher` parameters).
- Plaintext passwords are never stored or logged.
- Policy: 12–128 characters, at least three of lowercase, uppercase, digit,
  symbol.
- Hashes are never returned by any API.

## JWT strategy

- HS256, signed with `JWT_SECRET` from the environment (no default secret).
- Claims: `sub` (user id), `email`, `role`, `iat`, `exp`.
- Short lifetime: 30 minutes by default (`JWT_ACCESS_TOKEN_MINUTES`).
- Signature and expiration are validated. Account status and the **role are
  re-read from the database**, so a token cannot grant a role the account no
  longer has.
- No refresh tokens in this phase; the frontend logs in again when the token
  expires.

## Role permissions

| Operation | Admin | Reviewer | Read-only |
|---|---|---|---|
| View documents, pages, audit, links, chunks, eligibility | Yes | Yes | Yes |
| Upload documents | Yes | Yes | No |
| Submit for review, source verification, licensing decisions | Yes | Yes | No |
| Approve / reject / request changes | Yes | Yes | No |
| Revoke approval | Yes | No | No |
| Manage reviewer accounts | Yes | No | No |
| Generate chunks | Yes | Yes | No |

Public medicine catalogue endpoints (search, details, substitutes, price
comparison, filters, health) remain unauthenticated.

## Bootstrap administrator

There is no public administrator registration. The first administrator is
created with:

```
set ADMIN_BOOTSTRAP_EMAIL=admin@example.com
set ADMIN_BOOTSTRAP_PASSWORD=...      # or be prompted
python scripts/bootstrap_admin.py
```

- Refuses when any administrator already exists.
- Never prints the password.
- Records an `admin_bootstrapped` event in `admin_audit_events`.

## Account management

Administrators can create accounts, change roles, deactivate/reactivate, and
reset passwords through `/api/v1/admin/users`. Self-deactivation and demoting
the last active administrator are refused. Every change is audited.

## Session handling (frontend)

- The access token is kept in `sessionStorage` (cleared when the tab closes),
  never `localStorage`.
- The session expires automatically at the token's expiry time.
- Logout clears the stored token and user.
- Admin routes redirect to `/admin/login` when there is no session.

## Audit

- Document actions: `rag_document_reviews` now stores `actor_user_id` and
  `actor_role`; `reviewer_identifier` holds the authenticated email.
- Account/auth actions: `admin_audit_events` (actor id/email/role, action,
  target, previous/new state, reason, metadata, timestamp).
- Both are append-only; no edit or delete APIs exist.

## Security limitations

- No MFA, no refresh tokens, no email-based password recovery.
- Login rate limiting (5 attempts / 60 s per email+IP) is in-process memory;
  multiple workers need a shared store.
- No CSRF concern with bearer tokens in `sessionStorage`, but any XSS could
  read the token; a hardened deployment should consider HttpOnly cookies with
  CSRF protection.
- HTTPS, secret rotation and secure secret storage are deployment
  responsibilities.
- The admin frontend is a local development/admin prototype; the backend
  authorization is authoritative.
