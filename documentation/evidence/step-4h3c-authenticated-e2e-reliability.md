# Step 4H.3C — Authenticated E2E Reliability and Test Stabilization

**Verdict: PASS**

## 1. Original E2E failures
Authenticated Playwright suite (`frontend/e2e/rag-admin-e2e.mjs`) stood at 31/33 with:
1. *documents list renders* — FAIL: script expected text `e2e-synthetic.pdf`.
2. *viewing a document does not approve it* — FAIL: expected `pending_review`, got `approved`.
3. (Step 4H.3) *evidence answer page reports a real result state* — FAIL: frontend
   `timeout of 20000ms exceeded` on a cold backend process.

## 2. Root cause of duplicate-document assumptions
The script uploaded the same PDF bytes on every run. The backend's (correct)
SHA-256 duplicate detection therefore returned the previously registered document —
with its original filename (`testovex_a_leaflet.pdf`) and its already-`approved`
status from the Step 4H.3 reviewer workflow. Both assertions encoded assumptions
about a document the test did not create in that run. No application defect:
duplicate detection, filename preservation, and approval persistence all behaved
as designed; the fixture was not run-unique.

## 3. Test fixture changes (test-only)
- The test runner now generates a **fresh synthetic PDF per run** with a random run
  UUID embedded in the page content (plus the required
  `SYNTHETIC TEST DOCUMENT — FICTIONAL CONTENT — NOT FOR CLINICAL USE` notice),
  guaranteeing a unique SHA-256. The uploaded document is therefore always new and
  `pending_review`, returned by the API with the script's filename `e2e-synthetic.pdf`.
- The document ID used throughout comes from the upload response, never hardcoded.
- New explicit check: uploading the identical bytes a second time returns
  `duplicate=true` with the **same** document ID (duplicate behavior verified,
  business logic untouched).

## 4. Approval-state test changes (test-only)
- The "viewing" check is now state-agnostic: fetch the document's
  `verification_status` via API **before** opening the detail page, then fetch again
  after viewing and assert equality. This passes for pending, approved, or rejected
  documents and directly proves viewing does not mutate approval state.
- With the fresh fixture, the fetched initial state is `pending_review` (asserted
  via the before/after values in the check detail).
- Unauthorized approval attempts remain covered by API role probes (read-only → 403)
  and the existing backend suite; no workflow was bypassed and no SQL resets used.

## 5. Cold-start diagnosis
- Provider: `SentenceTransformerEmbeddingProvider` lazy-loads the model on first
  `encode` (`_load`), cached thereafter per process; package-level provider is a
  process singleton (`_provider_cache`), but `_load` itself had **no lock**, so
  concurrent first requests could construct the model twice.
- No startup warm-up existed: the first embedding-touching request after backend
  start paid the full cold load (measured 69.9 s fresh process in 4H.3B; 28.6 s
  observed end-to-end in 4H.3A), exceeding the frontend axios timeout (20 s,
  `frontend/src/api/client.js`) — hence the evidence-page timeout.
- No readiness endpoint exposes model state; health reflects the DB only.

## 6. Application changes made (minimal, behavior-preserving)
- `backend/app/services/embedding_provider.py`
  - `_load()` now uses double-checked locking (`threading.Lock`): concurrent first
    requests construct the model exactly once; uncontended afterwards.
  - New `warm_up_embedding_provider()`: no-op when embeddings are disabled or the
    hashing provider is configured; otherwise encodes one synthetic warmup string
    through the cached singleton and returns provider/model/dimension/device.
- `backend/app/main.py` — lifespan now runs the warm-up via `asyncio.to_thread`
  before serving. Failures are logged as exceptions (observable) and embeddings
  simply stay unavailable (503 on embedding endpoints) while unrelated endpoints
  keep serving — no silent provider fallback, no repeated downloads.
- No timeout changes (global or frontend), no provider/model/dimension changes,
  no governance or eligibility changes.

## 7. Model initialization timings
- Fresh process, first encode (cold): **69.9 s** (Step 4H.3B measurement).
- Warm encode: **0.023 s**.
- Scratch backend with startup warm-up: health endpoint reachable after **22.7 s**
  in the E2E run (includes warm-up; OS-warm cache), and the evidence-answer check
  passed with no manual pre-warming — the first-request timeout is gone.
- Concurrency: two simultaneous first encodes construct the underlying
  `SentenceTransformer` exactly once (unit-tested with a counting fake).

## 8. Admin / reviewer / read-only results (scratch DB, disposable accounts)
| Role | Result |
|---|---|
| Admin | login OK; dashboard, user list, user creation (201 with reason), document/evidence management OK; embedding generation allowed |
| Reviewer | login OK; evidence/licence review and document approval allowed; user creation **403**; embedding generation **403** (admin-only) |
| Read-only | login OK; read views OK; approve **403**, list users **403**, evidence mutation **403** |

Authentication security: wrong-password login shows the safe UI error and is
rejected (401); unauthenticated admin routes redirect to sign-in; expired-token
session expiry redirects to sign-in (script check); JWT remains in session storage
only; roles remain database-backed (dependencies load the user row per request).

## 9. Public and authenticated Playwright results
- **Authenticated E2E: 34/34 PASS, exit 0** (33 original checks + 1 new duplicate-upload check).
- **Public E2E: 44/44 PASS, exit 0.**
- Responsive viewports (1920×1080, 1366×768, 768×1024, 390×844, 360×800): no
  horizontal overflow on evidence/evaluation/documents routes; role navigation correct.

## 10. Console errors and failed request analysis
Authenticated report: 1 console error, 0 page errors, 4 failed requests — all explained:
- Console `401 (Unauthorized)` = the script's deliberate wrong-password attempt.
- Failed requests are `net::ERR_ABORTED` GETs (ocr/status, stats, licences) aborted
  by Playwright's own rapid navigations/viewport changes — no 5xx, no app failures.
  (The public suite likewise excludes aborted requests by design.) Nothing was
  suppressed; genuine failures would still surface.

## 11. Backend/frontend regression results
- **Backend: 574 ran — 573 passed, 0 failed, 1 skipped** (570 baseline + 4 new
  warm-up/locking tests; no count changes elsewhere).
- **Frontend: 80 passed** · ESLint clean (exit 0) · production build successful.
- **Offline RAG evaluation: `PASS_WITH_WARNINGS`** (27 cases: 23 passed, 0 failed,
  4 blocked offline, 0 critical failures) — unchanged; dataset untouched.

## 12. Database isolation verification
Final read-only audit:
- **Dev `medicine_finder`:** revision `f31c8a6d2e40`; medicines 247,255 ·
  ingredients 355,815 · price_history 247,255 · manufacturers 7,609 · dosage_forms 15;
  users **1**; documents **3, all pending review**; pages 49; chunks **0**; embeddings **0**.
- **Scratch `medicine_finder_step4h3_test` (preserved):** users 11 (3 disposable
  4H.3C accounts added); documents 8 (one fresh pending E2E document added);
  previously approved synthetic chunks/embeddings intact (**15 active chunks,
  15 active embeddings**); no real Augmentin/Nilotinib document is eligible (0).
  Test-created records were left in place per policy; credentials were held only
  in runner memory/a temp file outside the repo and deleted afterwards.
- No migrations run; schema unchanged; the E2E backend process explicitly targeted
  the scratch DB via `DB_NAME` process env (`.env` untouched) with the corrected
  `sentence_transformers` provider now loading from config directly.

## 13. Files changed
Application (behavior-preserving):
- `backend/app/services/embedding_provider.py` — load lock + `warm_up_embedding_provider()`.
- `backend/app/main.py` — lifespan warm-up (threaded, logged failure).

Test-only:
- `frontend/e2e/rag-admin-e2e.mjs` — duplicate-upload check; state-agnostic viewing check.
- `tests/test_embedding_provider_config.py` — warm-up (disabled/hashing/real-path) and
  concurrent-single-construction tests (+4).
- E2E evidence artifacts regenerated (reports/screenshots under `documentation/evidence/`).

## 14. Known limitations
- Startup now includes model load when sentence-transformers is configured (~20–70 s
  depending on cache warmth); health/readiness responds only after lifespan completes.
  Warm-up failure is logged and embeddings 503, but the app otherwise serves.
- The two previously failing checks now pass for the right reason (fresh fixture),
  so if the runner ever reuses a fixed PDF path the duplicate check will catch it
  via the new explicit duplicate assertion rather than cryptic failures.
- Aborted-request noise during rapid E2E navigation remains (Playwright-side, explained §10).

## 15. Verdict
**PASS** — authenticated E2E is deterministic and repeatable (34/34), independent of
scratch state, duplicate behavior is explicitly verified, cold-start no longer breaks
the first user request, and all regressions/isolation checks are green. Scratch
database preserved; stopping here per instructions.

Test-only vs application changes are separated in §13: application changes are
limited to the model-load lock and startup warm-up in §6.
