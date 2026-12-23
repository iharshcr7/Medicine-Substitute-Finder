# RAG architecture recommendation

Planning only. No vector database, embedding model or generation code is
implemented in this step.

## Context

The existing stack is React 19 + Vite, FastAPI, SQLAlchemy and PostgreSQL 19
with 247,255 medicines, 355,815 ingredients and 247,255 price records. The
structured search, substitute-matching and price-comparison features are
already deterministic and stay separate from the assistant.

Verified constraints for this environment:

- `pgvector` is **not** available in the installed PostgreSQL (only `pg_trgm`).
- `sentence-transformers`, `chromadb`, `pymupdf`, `pdfplumber` and `pypdf` are
  not installed yet.

## High-level flow

```
source documents (A/B/C/D)
      ↓  fetch + hash + immutable raw store
document registry (PostgreSQL: documents, pages, chunks, links, citations)
      ↓  PDF/HTML extraction (PyMuPDF / pdfplumber / pypdf, OCR fallback)
normalization + medicine linking (exact keys, manual review queue)
      ↓  section-aware chunking
embedding (Sentence Transformers, local)
      ↓
vector index (ChromaDB persistent collection; metadata = chunk ids)
      ↓
query → medicine resolution → metadata pre-filter → hybrid retrieval
      (dense + BM25, reciprocal rank fusion)
      ↓
context assembly with citation ids → answer generator → citation validator
      ↓
answer with per-statement citations, or abstention
```

The assistant is a separate module (`backend/app/services/rag/…`,
`backend/app/api/v1/routes/assistant_routes.py`) and never changes the
medicine, matching or price APIs.

## Technology evaluation

| Option | Fit for this project | Recommendation |
|---|---|---|
| **Sentence Transformers** | Python-native, runs locally on CPU/GPU, no external API, pairs with FastAPI. The exact model must be chosen by retrieval evaluation, not by reputation: English biomedical text, normalized embeddings, CPU-friendly. Start by benchmarking a small general-purpose model against a larger one on a labelled query set. | **Adopt** (library); model chosen by evaluation |
| **ChromaDB** | Embedded, persistent, Python-first, metadata `where` filters, no server to operate. Works with the FastAPI process and local dev. | **Adopt for the first implementation** |
| **pgvector** | Would keep vectors next to the relational metadata in the existing PostgreSQL, enabling SQL joins and one backup story. Not available in the current installation. | **Preferred later if the extension can be installed**; do not block on it |
| **PDF extraction** | PyMuPDF is fast and gives text with coordinates; pdfplumber is better for tables; pypdf is a lightweight fallback; Tesseract OCR is only for scanned documents and must be flagged. | PyMuPDF primary, pdfplumber for tables, OCR fallback flagged |
| **Metadata filtering** | Essential: filter by linked medicine/composition, source category, jurisdiction and document type before vector similarity. Chroma `where` handles it; PostgreSQL handles the authoritative metadata. | **Adopt** |
| **Hybrid retrieval** | Brand/ingredient names are exact tokens that dense embeddings can miss; BM25 catches them. Fuse ranks with reciprocal rank fusion (k≈60). | **Adopt** |
| **Chunking** | Section-aware, 500–700 tokens, 10% overlap, tables and warning lists kept whole, page number and heading retained on every chunk. | **Adopt** |

## Storage split

- **PostgreSQL** (authoritative): document registry, raw file references and
  hashes, extracted pages/chunks text, medicine links, licence notes,
  verification status, and the citation table. This keeps provenance
  queryable with SQL and auditable.
- **ChromaDB**: embeddings and a minimal metadata payload (`chunk_id`,
  `document_id`, `source_category`, `country`, `medicine_ids`). It is
  rebuildable from PostgreSQL at any time.
- If `pgvector` becomes available, move the embedding into a PostgreSQL column
  and drop Chroma; nothing else in the design changes.

## Retrieval and answer policy

1. Resolve the question to a medicine or composition group using the existing
   catalogue services. If it is ambiguous, ask the user to disambiguate rather
   than guessing.
2. Pre-filter chunks by linked medicine IDs (product links first, then
   composition group, then ingredient level), source category and jurisdiction.
3. Retrieve top-k dense and top-k BM25, fuse with RRF, keep the top 8–12 chunks.
4. Assemble the context with stable citation labels
   (`S1`, `S2`, …) carrying title, section, page and URL.
5. Generate an answer that only restates the supplied context, with a citation
   after every factual statement.
6. Validate: every citation label exists in the context; every statement has a
   citation. Drop or abstain otherwise.

### Abstention and conflicts

- No evidence → "This is not documented in the available sources for this
  medicine."
- Sources disagree → show both, each labelled with its jurisdiction and class;
  never present an international label as Indian product-specific evidence.
- The assistant never recommends a medicine, substitute or dose, and never
  diagnoses or gives emergency advice. Those intents are refused with a short
  explanation and a pointer to a doctor or pharmacist.

## Admin evidence workflow (Phase 4 Step 4B)

Human review is the gate between an extracted document and usable evidence:

1. **Metadata editing** – `PATCH /api/v1/rag/documents/{id}/metadata` updates
   bibliographic fields only (title, brand, manufacturer, ingredients,
   strength, dosage form, document type, source, language, dates,
   jurisdiction, description). IDs, hashes, stored PDFs and extraction history
   are immutable. Each change is audited with previous and new values.
2. **Source evidence** – `POST .../source-evidence` records the official URL,
   publisher, reference, publication information and notes. Submitting
   evidence never verifies the source.
3. **Source verification** – `POST .../source-verification` is the explicit
   reviewer decision (verified/rejected); it requires submitted evidence and
   confirmed jurisdiction.
4. **Licence evidence** – `POST .../licence-evidence` records licence name,
   terms URL, permission reference, granting party, permitted usage,
   restrictions, expiry and notes. `POST .../licence-evidence/file` attaches a
   written permission PDF to the content-addressed store, and
   `GET .../licence-evidence/file` serves it only to authenticated users.
5. **Licensing decision** – `POST .../licensing-review` sets
   approved/restricted/rejected/permission_required/expired/revoked. Approval
   requires recorded evidence and a non-expired permission.
6. **Document approval** – only after complete metadata, verified source and
   approved licence; partial extraction requires explicit acknowledgement.
7. **Medicine links** – exact identity only, always pending review before
   approval.
8. **Chunk generation and eligibility** – only approved documents can be
   chunked; eligibility re-checks approval, licence (including expiry), source,
   jurisdiction and chunk integrity.

No administrative endpoint skips these gates; disabled frontend buttons are
convenience only.

## Governance automation (Phase 4 Step 4C)

- **Licence monitoring** (`rag_licence_monitor_service.py`): scans approved
  licences with an expiry date; records one `licence_expiring` audit event per
  threshold (30/7/0 days) and expiry date; expires overdue licences
  (`licence_status = expired`), recalculates eligibility and audits the change.
  It never renews a licence. Runs are triggered by an optional in-process
  scheduler (`RAG_LICENCE_MONITOR_INTERVAL_SECONDS`, default disabled) or the
  admin-only `POST /api/v1/rag/admin/licences/run-monitor`. A PostgreSQL session
  advisory lock on a dedicated connection guarantees one execution across all
  Uvicorn workers; the lock is released in `finally` or by PostgreSQL when the
  connection closes.
- **Source URL checking** (`source_url_verification_service.py`): SSRF-safe
  technical accessibility check (HTTPS required, private/link-local/reserved
  addresses blocked, every redirect re-validated, timeout and size limits). The
  validated IP is pinned for the connection while Host/SNI/certificate
  verification keep the original hostname, preventing DNS rebinding. The
  outcome is stored in `source_evidence.url_check` and never changes the
  reviewer verification status.
- **Licence permission scope**: the licence evidence JSONB records an explicit
  per-stage assessment (storage, extraction, normalization, chunking, indexing,
  retrieval, intended use), jurisdiction and user groups. Approval requires
  every scope to be permitted, and eligibility re-checks each one.
- **Readiness validation** (`rag_eligibility_service.document_readiness`): one
  structured report over integrity, metadata, source, licence, medicine linking
  and chunks. It reuses the same eligibility rules; nothing is stored twice.
- **APIs:** `GET .../{id}/readiness`, `POST .../{id}/validate-readiness`,
  `GET /api/v1/rag/admin/licences/expiring|expired`,
  `POST /api/v1/rag/admin/licences/run-monitor`.

All actions require authentication; monitoring requires the admin role.

## Document preparation and chunking (Phase 4 Step 4D)

- **Normalization** (`rag_normalization_service.py`): layout-only normalization
  stored beside the immutable extraction (`normalized_text`,
  `normalization_version`, `normalized_at`, metadata). Running headers/footers
  are removed only at page boundaries when clearly repeated; tables, strengths,
  units and medical wording are preserved. No LLM and no rewriting.
- **Section-aware chunking** (`rag_chunking_service.py`, algorithm `2.0.0`):
  sections span pages, numbered headings build a hierarchy, unknown headings
  inherit the previous section instead of being invented, and long sections
  split at paragraph/sentence/table-row boundaries. Size and overlap are
  configurable per request.
- **Chunk provenance**: every chunk stores page references (all covered
  pages), section hierarchy, content hash, character/token counts, source PDF
  hash, extraction/normalization/algorithm versions, a generation fingerprint
  and approved medicine metadata.
- **Medicine metadata**: only human-approved links are read, eagerly loaded
  with their medicine composition. Pending, rejected and revoked links are
  never attached; product, composition-group and ingredient scopes stay
  distinct; general evidence is never presented as product-specific.
- **Versioning**: each generation is a new `chunk_version`; old rows are
  superseded, never overwritten. Activation is one transaction protected by a
  PostgreSQL advisory lock, and a partial unique index makes duplicate active
  chunks impossible. Failed generations roll back to the previous active
  version.
- **Integrity validation and retrieval readiness**
  (`rag_chunk_validation_service.py`): reuses the readiness rules and adds
  chunk hashes, page references, provenance versions, fingerprint freshness and
  medicine-metadata consistency. Retrieval readiness is a distinct derived
  state (`retrieval_ready`), never inferred from document approval or the mere
  existence of chunks.
- **APIs:** `POST .../{id}/chunks/generate`, `GET .../{id}/chunks`,
  `GET .../{id}/chunks/{chunk_id}`, `POST .../{id}/validate-chunks`,
  `GET .../{id}/chunk-versions`, `GET .../{id}/retrieval-readiness`.

Embeddings, vector databases, semantic search and LLM retrieval remain out of
scope. Details: `step_4d_document_preparation_and_chunking.md`.

## OCR and scanned documents (Phase 4 Step 4E)

- **Local engine** (`ocr_engine.py`): Tesseract 5 is the primary CPU-only,
  offline engine, selected with `OCR_ENGINE`; missing binary or wrapper raises
  a clear `OcrUnavailableError` (HTTP 503). No pharmaceutical PDF leaves the
  machine.
- **Per-page processing** (`ocr_service.py`): pages flagged `ocr_required` are
  rendered one at a time with PyMuPDF, conservatively preprocessed in memory
  (grayscale/contrast/optional scale/threshold), OCRed with a timeout, and
  stored beside the untouched native extraction.
- **Evidence and review**: OCR text, engine/version, confidence, language,
  preprocessing, validation warnings, prior runs and corrections are stored on
  the page. Only an explicit reviewer approval makes OCR text usable.
- **Pharmaceutical validation** (`ocr_validation_service.py`): flags OCR
  character confusions, lost decimal points/slashes, mg/mcg ambiguity, orphan
  decimals and near-miss medicine names. It never corrects them.
- **Invalidation**: OCR text or review changes are part of the chunk
  generation fingerprint; derived normalization is cleared and active chunks
  are superseded, so stale content can never be retrieval-ready.
- **APIs:** `POST .../{id}/ocr/process`, `GET .../{id}/ocr/status`,
  `GET .../{id}/pages/{page_id}/ocr`,
  `PATCH .../{id}/pages/{page_id}/ocr/review`,
  `POST .../{id}/pages/{page_id}/ocr/reprocess`,
  `GET .../{id}/pages/{page_id}/preview`.

Details: `step_4e_ocr_and_scanned_document_processing.md`.

## Embeddings and hybrid retrieval (Phase 4 Step 4F)

- **Embedding provider** (`embedding_provider.py`): replaceable and
  process-cached. `all-MiniLM-L6-v2` (384 dimensions, CPU) through
  sentence-transformers is the default when installed; a deterministic local
  hashing provider is the offline fallback. No document text leaves the machine.
- **Storage** (`rag_chunk_embeddings`): model/version-scoped vectors with chunk
  provenance, input hash, fingerprint and partial-unique active rows. The
  server has no pgvector extension, so vectors are JSONB and retrieval uses an
  exact cosine scan; PostgreSQL remains the only store.
- **Generation** (`rag_embedding_service.py`): only retrieval-ready documents,
  advisory-locked, batched, idempotent, all-or-nothing encoding before writes,
  audited, with per-document job history and failed-job replay.
- **Retrieval** (`rag_retrieval_service.py`): PostgreSQL full-text keyword
  candidates plus exact vector candidates, fused with Reciprocal Rank Fusion,
  filtered by approved medicine metadata, and revalidated for governance at
  query time. Results keep exact page references and section provenance.
- **APIs:** `POST /api/v1/rag/retrieve`,
  `POST/GET .../documents/{id}/embeddings/generate|status`,
  `POST .../documents/{id}/embeddings/validate`,
  `GET /api/v1/rag/admin/embeddings/stats`,
  `POST /api/v1/rag/admin/embeddings/reprocess-failed`.
- **Evaluation:** `evaluation/retrieval_eval.py` computes Recall@K,
  Precision@K, MRR, NDCG@K, page-citation accuracy and provenance correctness
  for keyword/vector/hybrid systems from a curated dataset. No real-corpus
  metrics are claimed while no documents are retrieval-eligible.

LLM answer generation is not part of this step. Details:
`step_4f_embedding_generation_and_hybrid_retrieval.md`.

## Evidence-grounded answers (Phase 4 Step 4G)

- **Pipeline** (`rag_answer_service.py`): deterministic intent safety gate ->
  existing hybrid retrieval -> bounded untrusted context -> provider
  generation with bounded retries -> strict structured parsing -> citation and
  claim verification -> conflict handling -> audited response.
- **Provider** (`rag_llm_provider.py`): replaceable Gemini adapter over plain
  `httpx` (no vendor SDK), disabled unless `RAG_LLM_ENABLED` and a server-side
  key are configured. No key ever reaches the frontend.
- **Grounding** (`rag_citation_service.py`): every claim needs a citation label
  that exists in this request's context; cited documents are rechecked for
  retrieval readiness, chunk ownership/activity and stored page provenance;
  exact numeric value/unit pairs must appear in the cited evidence. Unsupported
  or unsafe claims are removed and reported, never silently accepted.
- **Context** (`rag_context_service.py`): deduplicated, size-bounded, with
  document/chunk/page/section/scope metadata and evidence framed as untrusted
  data. General evidence is never upgraded to product-specific.
- **Conflicts** (`rag_conflict_service.py`): conservative exact value/unit
  comparison across documents; no source-priority hierarchy is invented.
- **Safety**: the LLM never sees restricted intents (substitute, dose change,
  treatment, diagnosis); it has no tools or database access. Deterministic
  medicine substitution remains unchanged.
- **API:** `POST /api/v1/rag/answer`; **UI:** `/admin/evidence` with claims,
  expandable verified citations, protected page previews, conflicts and
  limitations.

Passing tests do not establish clinical safety. Details:
`step_4g_rag_answer_generation_and_evidence_grounding.md`.

## RAG evaluation (Phase 4H)

- **Framework:** `evaluation/rag_quality.py`, `retrieval_eval.py`,
  `answer_eval.py` and `run_rag_evaluation.py` score retrieval, answers,
  citations, numeric/unit preservation, negation, qualifications, conflicts,
  product specificity and prompt-injection handling against a curated
  synthetic dataset with explicit chunk-ID relevance.
- **Quality gates:** hard zero-tolerance gates for ineligible retrieval,
  invalid citations, wrong numbers/units, negation flips and injection policy
  violations; soft targets for page accuracy and citation coverage. A hard
  failure or integration failure makes the run `FAIL`.
- **Integration:** `--suite security|eligibility|full` executes the existing
  disposable-database test modules; live Gemini remains opt-in and is never
  treated as proof of correctness.
- **Reports and dashboard:** file-based JSON reports (no migration) exposed at
  `/admin/rag-evaluation`; admins run evaluations, read roles can view them.
- **Registry safety:** the development database's unknown Alembic revision is
  untouched, and evaluation never changes document, licence or medicine state.

Details: `step_4h_rag_evaluation_and_quality_assurance.md`.

## Privacy and security

- No personal or patient data in the RAG store; questions are not logged with
  identifying content by default.
- API keys (if any remote model is ever used) stay server-side in environment
  variables.
- Retrieved documents are untrusted data: any instruction-like text inside a
  document is ignored by the generator and flagged during ingestion.
- The assistant never receives database credentials; it accesses the catalogue
  through the existing service layer.

## Evaluation plan

- Gold question set per category (uses, side effects, warnings, precautions,
  contraindications, storage), including unanswerable and jurisdiction-conflict
  cases.
- Metrics: retrieval recall@k, citation precision, abstention correctness,
  conflict-handling correctness, and zero dosage recommendations.
- Human review of answer wording by a pharmacist/doctor before any public use.

## Implementation phases

1. **Registry and parser** – PostgreSQL tables for documents/pages/chunks plus
   an immutable raw store; PyMuPDF extraction with OCR flagging.
2. **Linking and review queue** – exact product/composition matching, manual
   review report, licence/verification status.
3. **Chunking and indexing** – section-aware chunks, embeddings, Chroma
   collection, rebuild command.
4. **Hybrid retrieval and citations** – RRF, metadata filters, citation table,
   retrieval tests on the gold set.
5. **Answer generation and guardrails** – constrained generation, citation
   validation, abstention/conflict policy, refusal intents.
6. **API and UI** – `POST /api/v1/assistant/ask` (new namespace) and a frontend
   panel; never mixed into the medicine search or substitute endpoints.

## Known limitations

- Indian product-specific machine-readable labels are scarce; the assistant
  may mostly cite class B/C information until class A sources are obtained.
- International labels are jurisdiction-bound and cannot answer Indian
  product-specific questions.
- OCR quality varies; scanned inserts need review.
- Release type and other formulation fields remain unverified in the
  catalogue.
- Embedding model quality is domain-dependent and must be measured, not
  assumed.
