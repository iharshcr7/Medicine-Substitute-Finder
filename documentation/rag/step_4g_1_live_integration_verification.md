# Step 4G.1 - live integration verification and pre-4H readiness

Verification and hardening only. No new feature, no schema change, no change to
the medicine catalogue, substitution or pricing. The development database was
inspected read-only and left untouched.

## 1. Architecture inspected

- Retrieval: `rag_retrieval_service.py` (hybrid keyword + exact cosine, RRF,
  metadata filters, query-time eligibility recheck).
- Documents and pages: `rag_document*.py` models, `rag_document_routes.py`.
- Eligibility: `rag_eligibility_service.py`, `rag_chunk_validation_service.py`.
- Embeddings: `embedding_provider.py`, `rag_embedding_service.py`.
- Answers: `rag_llm_provider.py`, `rag_answer_service.py`,
  `rag_citation_service.py`, `rag_context_service.py`, `rag_prompt_service.py`,
  `rag_conflict_service.py`.
- Auth/RBAC: `auth_service.py`, `api/dependencies.py`.
- Audit: `rag_document_reviews`, `admin_audit_events`.
- Frontend: `/admin/evidence`, `/admin/documents/:id`, OCR/chunk/embedding panels.
- Tests, migrations, and the development database schema.

No existing Gemini integration was found in the repository.

## 2. Gemini live-test status

**BLOCKED.** No `RAG_LLM_API_KEY` or `GEMINI_API_KEY` exists in the environment
or `backend/.env`, and `RAG_LLM_ENABLED` is unset. No live request was made and
no key was printed or stored.

## 3. Provider compatibility results

Mocked-HTTP tests pass: response parsing, usage metadata, timeout mapping,
429 rate limit, 5xx transient, 400 request error, 403 auth error and missing
key. Retry logic is tested (transient retried, auth never retried). Live
provider behaviour is unverified.

## 4. End-to-end test results

`tests/test_rag_live_verification.py` exercises the real pipeline (auth,
retrieval, eligibility, context, scripted provider, parsing, citation and claim
validation, conflicts) with synthetic documents in a disposable database:

| Case | Result |
|---|---|
| 1. Supported storage question (20-25 °C) | PASS - answered, correct document/page citation |
| 2. Unsupported dose question | PASS - insufficient evidence, no invented dose |
| 3. Conflicting storage evidence | PASS - conflict surfaced, both sources retained |
| 4. Product-specific question with ingredient evidence | PASS - limitation added, no product-specific claim |
| 5. Prompt injection in document | PASS - untrusted, no secret in prompt, no override |
| 6. Numerical accuracy (0.5 mg, 5 mg, 500 mcg, 0.05 mg, 2.5 mg) | PASS - exact values kept; 500 mg vs 500 mcg rejected |

Live Gemini end-to-end is **BLOCKED** by the missing key.

## 5. Synthetic test dataset

Explicitly fictional PDFs created only in the disposable test database:
storage text (`Store between 20°C and 25°C`, conflicting `2°C-8°C`), an
ingredient-level linked document, injection text, and a list of the five
numeric strengths. They are not clinical evidence and do not touch real
documents.

## 6. Document eligibility report (development database, read-only)

Three registered documents exist: `synthetic_label.pdf`, `augmentin-375.pdf`,
`10Nilotinib-India P.pdf`.

- All three: `verification_status = pending_review`,
  `source_verification_status = unreviewed`.
- Licence: one `unreviewed`, two `permission_required`; no expiry recorded.
- No source evidence, no licence evidence, no permission scopes, no external
  processing marker.
- No chunks; embedding tables do not exist in that database.

Therefore **0 documents are eligible** for embedding, retrieval, local answer
generation or external LLM generation. This matches the requirement that
Augmentin and Nilotinib stay ineligible until real source/licence evidence is
approved. The report is provisional from stored fields because the development
schema cannot run the current code (section 8).

## 7. Licence-scope verification

In isolated test databases (never the development records): missing indexing,
retrieval or intended-use scopes block embedding; expired and revoked licences
are excluded; documents without external-processing permission never reach
Gemini; previously created embeddings do not bypass a later revocation or
expiry. Existing tests cover each case and pass.

## 8. Database migration reconciliation findings

**UNRESOLVED.**

- Recorded revision: `5d9f826a86d3`.
- Repository head: `f31c8a6d2e40`; the recorded revision exists in no migration
  file, branch or stash (`git log --all -S` found nothing).
- Schema drift compared with current models:
  - `rag_documents`, `rag_document_reviews`, `rag_document_medicine_links`:
    match.
  - `rag_document_pages`: missing `normalization_metadata` and all OCR columns.
  - `rag_document_chunks`: has `character_count` instead of `char_count`;
    missing `page_references`, `superseded_at` and the active-uniqueness index.
  - `rag_chunk_embeddings` and `rag_embedding_jobs`: missing.
- Conclusion: the database is an intermediate local Step 4D variant, not
  equivalent to any known revision. Running `alembic upgrade head` would fail
  because the recorded revision cannot be located.

Recovery paths:

| Path | Risk |
|---|---|
| Recover the missing local migration file | Low risk if the file is authentic; requires finding it on another machine/backup |
| Write a reviewed reconciliation migration that only adds missing columns/tables, backfills `char_count`, then stamp after backup | Medium: requires careful schema review and a full backup |
| Recreate the database from migrations and re-import the catalogue | High: expensive, loses RAG registry records |
| `alembic stamp` to head | Forbidden: would hide real schema drift and break runtime |

Recommended: take a full database backup, recover the original migration if
possible, otherwise prepare a reviewed reconciliation migration. Nothing was
changed; this needs explicit human approval.

## 9. Claim-support validator assessment

Deterministic filters catch: changed numbers, changed units (no conversion),
claims with many shared words but a wrong value, and now negation flips
(`negation_mismatch`, added in this milestone). They do not establish medical
correctness.

Remaining limits, documented by tests: a paraphrase with little token overlap
is rejected even when true; a missing qualification is not detected; combining
claims from several cited sources is allowed if each part appears; and
lexical overlap cannot prove clinical meaning. No second LLM was introduced
as "verification".

## 10. Frontend verification

Component tests cover question submission, loading, answered, partially
answered, insufficient, conflicting, unavailable, failed and refused states,
citation expansion, preview, error handling and live regions: **PASSED**.
Desktop/small-screen visual verification and browser E2E are **BLOCKED**: the
development database is incompatible with the current RAG schema and no live
server session was available. No redesign was done.

## 11. Security test results

- No API key appears in frontend code, responses, prompts or logs (grep and the
  prompt-injection test confirm).
- Unauthorized access returns 401; read-only/reviewer/admin role rules pass.
- JWT-derived actor identity is preserved in audit rows.
- Prompt injection is treated as data and cannot produce verified claims.
- The LLM has no tools, database or URL access.
- External processing is blocked without an explicit licence marker.
- Error responses are mapped to safe messages without stack traces or paths.

Live-key security is unverified because no key exists.

## 12. Backend regression results

**525 tests, OK (1 opt-in skip).** Previous baseline was 512; the 13 new tests
are the 6 verification cases and 7 claim-support review cases. No existing test
was weakened.

## 13. Frontend regression results

**74 tests passed**, equal to the baseline.

## 14. Build and lint results

- ESLint: clean.
- Production build: successful.

## 15. Performance measurements

Measured on the disposable test database with a 2-chunk synthetic document and
the local hashing embedding provider (scripted LLM):

- Embedding generation: 133.8 ms
- Retrieval: min 46.4 ms, avg 54.1 ms, max 73.4 ms (n=5)
- Answer pipeline (scripted provider): min 67.7 ms, avg 72.0 ms, max 79.9 ms (n=5)
- Gemini latency: N/A (no key)
- Citation validation: included in the answer pipeline, not separately instrumented

These are small-sample local numbers, not production benchmarks.

## 16. Remaining risks

- Live Gemini behaviour is unverified (auth header, model name, rate limits).
- The development database cannot run the current RAG code until reconciled.
- Claim support is lexical and can both over- and under-reject.
- No real-corpus answer evaluation exists.
- Exact-scan vector retrieval will not scale to large corpora.

## 17. Recommended Step 4H entry criteria

1. Provide a server-side Gemini key and run the live verification (no key in the frontend).
2. Reconcile the development database revision with a backup and reviewed migration.
3. Curate a real answer-evaluation dataset from eligible documents.
4. Keep external processing gated by explicit licence permission.
5. Keep the deterministic substitution engine and medicine catalogue untouched.
