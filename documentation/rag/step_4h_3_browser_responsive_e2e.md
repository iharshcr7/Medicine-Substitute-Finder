# Step 4H.3 - Browser and responsive end-to-end testing

## Objective

Verify the real application in a browser (not only React component tests),
including RAG admin workflows, role restrictions and responsive layouts.

## Status

**PASS_WITH_WARNINGS.** 33/33 browser checks passed across five viewports. One
real responsive layout defect was found and fixed. A full WCAG audit was not
run.

## Initial status

Frontend unit tests passed, but no browser E2E had been completed for the RAG
admin pages. The development database cannot serve current RAG models, so an
isolated scratch database was used.

## Test environment

- Scratch database `msf_e2e` created from Alembic migrations at head
  (`f31c8a6d2e40`) and dropped afterwards; the development database was never
  touched.
- Dedicated accounts for `admin`, `reviewer` and `read_only` in the scratch
  database only; passwords were supplied through environment variables and are
  not in Git.
- Backend: `uvicorn` on `127.0.0.1:8010` with `DB_NAME=msf_e2e`.
- Frontend: Vite on `127.0.0.1:5173` with `VITE_API_BASE_URL` pointing at that
  backend.
- Browser: Microsoft Edge, driven by Playwright 1.66.1 (`channel: msedge`,
  headless). No second framework was added.

## Implementation

`frontend/e2e/rag-admin-e2e.mjs` (new) covers:

- unauthenticated admin route redirect and invalid-password error;
- admin login and dashboard;
- synthetic PDF upload through the API, documents list, document detail
  (workflow, chunk and embedding panels);
- verification that viewing a document does not approve it
  (`pending_review` remained);
- evidence-answer page: labelled question input, real submission, real
  insufficient-evidence state;
- RAG evaluation page: run evaluation from the dashboard, real gates displayed;
- expired-token redirect;
- reviewer/read-only role restrictions (no admin nav, no evaluation execution);
- responsive overflow checks for evidence, evaluation and documents pages at
  1920x1080, 1366x768, 768x1024, 390x844 and 360x800;
- screenshots and a JSON report.

No real Gemini call is made from the browser; no Gemini key is in browser code.

## Commands executed

```powershell
# Backend (scratch DB)
cd backend
$env:DB_NAME='msf_e2e'
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010

# Frontend
cd frontend
$env:VITE_API_BASE_URL='http://127.0.0.1:8010'
npx vite --host 127.0.0.1 --port 5173 --bypass-lock

# E2E (credentials from environment, never committed)
$env:E2E_BASE_URL='http://127.0.0.1:5173'
$env:E2E_API_URL='http://127.0.0.1:8010'
$env:E2E_ADMIN_EMAIL='e2e-admin@example.test'
$env:E2E_ADMIN_PASSWORD='<test-only>'
$env:E2E_REVIEWER_EMAIL='e2e-reviewer@example.test'
$env:E2E_REVIEWER_PASSWORD='<test-only>'
$env:E2E_READONLY_EMAIL='e2e-readonly@example.test'
$env:E2E_READONLY_PASSWORD='<test-only>'
$env:E2E_SYNTHETIC_PDF='C:\Users\harsh\AppData\Local\Temp\opencode\e2e_synthetic.pdf'
node e2e/rag-admin-e2e.mjs
```

## Results

- Checks: **33**
- Passed: **33**
- Failed: **0**
- Page errors: **0**
- Failed network requests: **0**
- Console errors: **1** - the deliberate 401 from the invalid-password test.

Viewports tested: 1920x1080, 1366x768, 768x1024, 390x844, 360x800.

## Defect found and fixed

At 768 px, 390 px and 360 px the documents and evaluation pages overflowed
horizontally (scroll width 890/870 px). Cause: `.admin-page` is a CSS grid and
its items kept `min-width: auto`, so 820 px-wide tables widened the page
instead of scrolling inside `.table-scroll`.

Fix (`frontend/src/admin/admin.css`): `.admin-page > * { min-width: 0; }`.
All 15 responsive checks pass after the fix.

## Accessibility findings

Basic checks passed: every tested input has an accessible label, buttons have
accessible names, tables have headers/captions where used, status messages use
live regions. Full keyboard-traversal, contrast measurement and axe/WCAG audit
were **not** run; that remains a limitation.

## Evidence

- `documentation/evidence/rag_4h3/rag-admin-e2e-report.json`
- `documentation/evidence/rag_4h3/screenshots/` (dashboard, document detail,
  evidence answer, evaluation, and evidence page at all five viewports)
- Screenshots contain no passwords, tokens or API keys; the login page is not
  captured.

## Remaining limitations

- Only Edge was tested (the installed browser).
- Admin RAG actions requiring approvals (OCR review, chunk generation,
  embedding generation) were not exercised in the browser because they require
  fully governed documents; their APIs are covered by backend tests.
- Mobile touch-target sizing was inspected visually through screenshots, not
  measured programmatically.
- No axe/WCAG automated audit.
