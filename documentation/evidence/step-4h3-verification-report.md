# Step 4H.3 — Isolated Authenticated E2E and Synthetic RAG Pipeline Validation

**Overall verdict: PASS WITH WARNINGS**

The full synthetic pipeline (accounts → upload → governance review → eligibility →
chunking → embeddings → hybrid retrieval → authenticated APIs and browser E2E) was
executed successfully against an isolated scratch database. Two configuration-level
blockers prevent *live Gemini generation* and *dev-database embeddings* and are
documented below with root causes; neither was bypassed. The development database
`medicine_finder` was not modified in any way.

## A. Scratch database
- Created `medicine_finder_step4h3_test` on PostgreSQL 19 (localhost:5432); the
  original `medicine_finder` was never written to.
- Restore source: verified pre-reconciliation backup
  (`pg_restore --list` OK, 11,506,198 bytes). Restored revision `5d9f826a86d3` with
  catalogue counts intact (247,255 medicines).
- The backup predates the current schema, so the previously tested Step 4H.1
  migration sequence (main reconciliation SQL, then the separate stamp SQL) was
  applied **to the scratch database only**, bringing it to `f31c8a6d2e40`.
- Scratch Alembic: `current = f31c8a6d2e40 (head)`, `check = No new upgrade
  operations detected.`
- Isolation: backend test processes used an explicit `DB_NAME` process-environment
  override (`.env` untouched; `load_dotenv` does not override existing env). Dev and
  scratch were read back separately at the end (§I).

## B. Test accounts (scratch database only; no credentials recorded here)
Three disposable accounts were created through the existing `auth_service.create_user`
(Argon2id, strong random passwords generated in-process, held only in runner memory
and a temporary file outside the repo, deleted after use; nothing printed or committed):

| Role | Creation | Login | Authorization observed |
|---|---|---|---|
| Admin | created | 200 | create user 201 with reason; list users 200; embeddings generate/validate allowed |
| Reviewer | created | 200 | uploads, licence/source evidence, licensing review, document approval, chunk generation all allowed; create user **403**; embeddings generate **403** (admin-only by design) |
| Read-only | created | 200 | retrieval/answers/read endpoints allowed; approve document **403**; list users **403** |

Invalid credentials → 401. Roles are loaded from the database
(`dependencies.get_current_user` → `require_roles` checks DB `user.role`); a
wrong-secret token carrying an `admin` claim is rejected (401) in prior probes.

## C. Synthetic corpus
Four original fictional documents were generated locally (PyMuPDF), each page headed
`SYNTHETIC TEST DOCUMENT — FICTIONAL CONTENT — NOT FOR CLINICAL USE`, using fictional
names (Testovex-A/Testovexine, DemoCura-B/DemoCurin, Fictionaline; manufacturer
"Fictional Pharma Labs"). Coverage: composition, strength/dosage form, storage,
warnings, contraindications, adverse effects, manufacturer, structured pack table,
multi-page references (cross-page chunks), and intentionally missing information
(batch numbers).

Provenance/licence recorded through the normal workflow: source evidence (local
generation reference, `example.invalid` test URL), source verification (authentic,
synthetic category), licence evidence ("Step 4H.3 synthetic test-only permission",
granted by project owner as corpus creator; scopes storage/extraction/normalization/
chunking/indexing/retrieval/intended_use all true; jurisdiction India; 12-month term),
licensing review **approved**, document review **approved** — all as the reviewer
account with audit trail, no SQL bypass. Result per document: `eligible=true`,
`reasons=[]`. No medicine links were created or approved. The restored Augmentin and
Nilotinib copies remained ineligible (chunk generation correctly refused with 400);
they were not touched in the dev database at all.

## D. Processing
- Extraction: completed for all 4 documents (9 pages); OCR required on 0 pages.
- Normalization: version `1.0.0` recorded; original extracted text preserved.
- Chunking (v1, 600-token target): 13 chunks. Chunking (v2, 150-token target,
  current): **15 active chunks** (Testovex-A 6, DemoCura-B 5, safety 2, multi-page 2),
  algorithm `2.0.0`; v1 superseded (`chunks_deactivated` recorded), no duplicate
  active `(chunk_index, chunk_version)` pairs; cross-page chunks carry page references
  spanning pages (e.g. pages [1,2,3]). Chunk validation: **valid**, no blocking reasons.
- Embeddings: `sentence-transformers/all-MiniLM-L6-v2`, version `1.0`, **384 dimensions**,
  CPU, JSONB storage: 15/15 eligible chunks embedded, 0 skipped/failed, validation
  **valid** for every document.
- **Config finding:** the dev `.env` sets `EMBEDDING_PROVIDER='sentence-transformers'`
  but the code accepts only `sentence_transformers` → embedding endpoints return 503
  with the dev configuration. For the isolated scratch backend process only, the env
  var was overridden to the supported value; `.env` itself was not modified. Owner
  action recommended: fix the value in `.env`.

## E. Retrieval (scratch, authenticated as read-only)
PostgreSQL FTS + exact cosine scan over JSONB + RRF, warm-process latencies 130–189 ms:

| Query | Results | Top hit |
|---|---:|---|
| Exact composition "Testovexine 250 mg" | 5 | hybrid, kw#1 + vec#1 (sim 0.68), Testovex-A pp.1–2 |
| Exact storage "Store below 25 degrees C" | 5 | hybrid, Testovex/safety/multipage storage chunks |
| Semantic paraphrase (heat damage) | 5 | vector-only #1 (sim 0.55) — no keyword match needed |
| Contraindication question | 5 | vector #1 (sim 0.68), Testovex-A p.2 |
| Multi-page Fictionaline/warnings | 5 | hybrid, chunk spanning pp.1–3 |
| Manufacturer of DemoCura-B | 5 | vector #1 (sim 0.52), DemoCura-B p.1 |
| Pack-table query | 5 | hybrid #1, Testovex-A |
| Missing batch-number info | 5 candidates | vector near-neighbours only; answer layer must refuse (below) |

`filtered_ineligible=0` throughout; superseded v1 chunks never returned; duplicates
removed by RRF merging. Ranking formulas were not altered.

## F. Gemini
- Provider/model (owner configuration, unchanged): enabled, `gemini-3.5-flash-lite`,
  key configured, `available()=true`. Prior smoke: transient 503 then success (4.4 s).
- **Live grounded generation is BLOCKED by a real gap:** every evidence-backed answer
  returns `generation_unavailable` with `attempted=false` and limitation
  *"External processing was blocked: … external LLM processing is not explicitly
  permitted"*. Root cause: `rag_answer_service.external_processing_allowed` requires
  an `external_processing` marker in `licence_evidence`, but neither the
  `LicenceEvidenceRequest` schema nor `submit_licence_evidence` can record such a
  marker through the API — so **no document approved through the normal workflow can
  ever be sent to Gemini**. This is a safe failure (0 provider calls; only synthetic
  content would have been sent), but it blocks Phase 8 generation testing. Fix
  requires a small governance-schema change (add optional external-processing scope
  to licence evidence) — **not implemented; needs explicit approval**. Direct SQL was
  not used to bypass it.
- Safety behavior observed live: dosage-recommendation, substitution-recommendation
  and prompt-injection queries → `insufficient_evidence` (deterministic intent gate /
  no safe completion), 200 HTTP, no invented facts. Unsupported batch-number question
  retrieved near-neighbour evidence and was stopped at the same external-processing
  gate rather than answered.
- Offline scripted safety suite (§H) passes prompt-injection, negation, numeric/unit
  and unsupported-claim checks with 0 critical failures.

## G. Authenticated E2E (Playwright/Edge, `rag-admin-e2e.mjs` vs scratch)
**30/33 checks passed**, 0 page errors, 1 console error, 3 failed requests.
Passed: unauthenticated redirect, invalid-password safe error, admin login/dashboard,
JWT in session storage only, synthetic upload, document detail workflow/chunk/embedding
panels, evaluation dashboard run + gates display, expired-token redirect, reviewer and
read-only nav/permission restrictions, and no horizontal overflow at
1920×1080 / 1366×768 / 768×1024 / 390×844 / 360×800 on evidence, evaluation and documents.
Failures (root-caused, not app regressions):
1. *documents list renders* — script expects filename `e2e-synthetic.pdf`; the upload
   was a duplicate of the already-registered same-hash file, so the list shows the
   original filename.
2. *viewing does not approve it* — the duplicate document was already `approved` by
   the earlier reviewer workflow; viewing changed nothing.
3. *evidence answer reports a real result state* — screenshot shows
   `timeout of 20000ms exceeded`: on a cold backend process the first embedding-model
   load during the answer request exceeded the frontend's 20 s axios timeout (warm
   API answers take 31–60 ms; warm retrieval 130–189 ms). Cold-start latency finding.

## H. Regression
- **Backend:** 549 ran — **548 passed, 0 failed, 1 skipped** (baseline unchanged).
- **Frontend:** **80 passed** · ESLint clean (exit 0) · production build successful.
- **Public Playwright E2E** (against dev backend read-only pages): **44/44 passed**.
- **Authenticated E2E:** 30/33 (above).
- **Offline evaluation** (27-case synthetic dataset, scripted provider):
  `PASS_WITH_WARNINGS` — 23 passed, 0 failed, 4 blocked (DB-backed offline), 0 critical
  failures. Metrics: Recall@5 1.0, Precision@5 0.2 (1 relevant/query by construction),
  HitRate@5 1.0, MRR 1.0, MAP@5 1.0, NDCG@5 1.0, citation page accuracy 1.0,
  provenance completeness 1.0, ineligible-retrieval 0, invalid-citation acceptance 0,
  unsupported safe handling 1.0. These are synthetic-set numbers, not real-world
  pharmaceutical performance. Authenticated evaluation API: run 200, latest 200.

## I. Original database isolation (final audit)
Dev `medicine_finder` after all runs: revision `f31c8a6d2e40`, Alembic check clean,
medicines 247,255 · ingredients 355,815 · price_history 247,255 · manufacturers 7,609 ·
dosage_forms 15 · users **1** · documents **3** · pages 49 · chunks **0** · embeddings
**0** · all 3 documents still `pending_review`. Scratch database (preserved, not
dropped): revision `f31c8a6d2e40`, users 5, documents 7, pages 58, chunks 28 total /
15 active, embeddings 15 active, 4 approved+verified synthetic documents. All test
accounts, synthetic documents, chunks and embeddings exist only in the scratch DB.
Working-tree changes from this run are limited to E2E evidence artifacts
(`documentation/evidence/…`) and evaluation report files; no application code changed.

## J. Risks and recommendations
- **Critical blockers:** none for the isolated pipeline.
- **Non-critical issues:**
  1. `.env` embedding-provider value uses a hyphen where the code expects an
     underscore → dev embedding endpoints 503 until corrected (owner one-line fix).
  2. Cold-start embedding load can exceed the frontend's 20 s request timeout on the
     first answer call after backend start (consider warm-up or longer timeout).
  3. E2E script assumptions (fresh pending duplicate upload) need updating if reused
     against a pre-populated scratch DB.
  4. JWT secret remains below the 32-byte recommendation (pre-existing; not rotated).
- **Governance limitations:** real Augmentin/Nilotinib PDFs remain ineligible (no
  written reuse permission) — correctly so. The synthetic licence is test-only and
  scoped to this environment; it must never be reused as production evidence.
- **Recommended next milestone (needs approval):** (1) correct
  `EMBEDDING_PROVIDER` in `.env`; (2) approve the minimal licence-evidence change to
  record an explicit external-processing permission, then re-test live grounded
  Gemini answers (citations, refusals, injection) end-to-end; (3) only then consider
  a real licensed corpus through the same governance workflow.

**Verdict: PASS WITH WARNINGS** — isolated authenticated pipeline validated;
live Gemini generation blocked by the marker-recording gap (§F), dev embedding
config typo (§D), and one cold-start timeout (§G). Scratch database preserved for
inspection; cleanup requires explicit owner authorization.
