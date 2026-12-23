# Step 4F - embedding generation and hybrid retrieval

Implemented on top of Steps 4A-4E. This step adds local embedding generation,
versioned vector storage, hybrid keyword/vector retrieval with page-level
citations and a retrieval evaluation framework. LLM answer generation is not
part of this step.

## 1. Architecture

```
retrieval-ready chunks (Step 4D validation)
        │
        ├── POST .../embeddings/generate ──► embedding provider (local)
        │        │                              │
        │        └── rag_chunk_embeddings ◄─────┘  (model/version scoped)
        │
POST /api/v1/rag/retrieve
        │
        ├── keyword candidates: PostgreSQL full text (+ ILIKE fallback)
        ├── vector candidates:  exact cosine over active embeddings
        ├── metadata filters (document, medicine, ingredient, scope, ...)
        ├── RRF fusion + duplicate removal
        └── per-document retrieval-readiness recheck ──► cited evidence
```

The deterministic medicine search, substitute matching and price comparison
APIs are untouched; this is a separate evidence-retrieval layer.

## 2. Embedding model selection

Primary: **`sentence-transformers/all-MiniLM-L6-v2`** through
`sentence-transformers` (PyTorch CPU). It is a 384-dimensional, normalized,
English-oriented sentence embedding model - small, fast on CPU and widely
used for semantic search.

The provider is replaceable:

| `EMBEDDING_PROVIDER` | Behaviour |
|---|---|
| `auto` (default) | sentence-transformers when installed, otherwise the local hashing fallback |
| `sentence_transformers` | all-MiniLM-L6-v2 (or `EMBEDDING_MODEL`) |
| `hashing` | deterministic hashed bag-of-words vectors; offline, no model |

The hashing provider is a real lexical vector representation used for
deterministic tests and as a no-model fallback. It is **not** a semantic model
and is labelled as such wherever it is reported.

## 3. Why the model is appropriate for CPU use

- MiniLM-L6 is ~90 MB of weights and 6 transformer layers; a short batch encodes
  in well under a second on CPU.
- `EMBEDDING_DEVICE=cpu` is the default; no GPU is required.
- The provider is process-cached, so the model loads once per worker, not per
  request.
- Batch size is configurable (`EMBEDDING_BATCH_SIZE`, default 16).

Verified in this environment: 384 dimensions, unit L2 norm, and semantic
ordering (related sentences score higher than unrelated ones). The optional
integration test is documented in section 14.

## 4. Vector database design

**pgvector is not available on this PostgreSQL server.** The audit query
`pg_available_extensions` returned only `pg_trgm`; `vector` was absent, so the
extension cannot be created and no vector column or ANN index can exist.

The specification says to stop rather than replace the database, so no vector
database was introduced. Instead, vectors are stored in the existing
PostgreSQL database as JSONB and compared with an exact cosine scan over a
bounded candidate set (`RETRIEVAL_VECTOR_SCAN_LIMIT`, default 5000). This keeps
one database, one backup story and full SQL joins with document governance.

`rag_chunk_embeddings`:

| Column | Purpose |
|---|---|
| `chunk_id`, `document_id` | Provenance to the exact chunk and document |
| `model_name`, `model_version`, `dimension` | Model identity; multiple versions coexist |
| `embedding` | JSONB float vector |
| `input_hash` | Chunk content + fingerprint + model identity (idempotency) |
| `chunk_version`, `generation_fingerprint`, `content_hash` | Integrity snapshot |
| `is_active`, `created_at`, `superseded_at` | Versioning without deletion |

A partial unique index on `(chunk_id, model_name, model_version) WHERE is_active`
prevents duplicate active embeddings. `rag_embedding_jobs` records each run
(status, counts, error, actor) for status display and failed-job replay.

Upgrade path: when pgvector becomes available, add a vector column/index and
swap the similarity implementation behind the retrieval service. The table
relationships and governance do not change.

## 5. Database migration details

`f31c8a6d2e40_add_embedding_storage_and_jobs` (down revision `9b2e5f7c4a10`):

- creates `rag_chunk_embeddings` and `rag_embedding_jobs`;
- creates the active-uniqueness partial index and document/active indexes;
- creates no extension and changes no existing table;
- downgrade drops only the two new tables.

Verified on a disposable scratch database: upgrade -> `alembic check` ("No new
upgrade operations detected") -> current `f31c8a6d2e40` -> downgrade -> upgrade.

**Development database:** it records `5d9f826a86d3`, which is not in this
repository's migration history. It was inspected read-only and left untouched;
no stamp, reset, downgrade or migration was run against it.

## 6. Embedding generation workflow

`generate_document_embeddings`:

1. Validate configuration and `EMBEDDING_ENABLED`.
2. Require the document to be retrieval-ready (section 7).
3. Take a PostgreSQL transaction advisory lock per document.
4. Re-check readiness after the lock.
5. Load the active chunk version.
6. For each chunk compute `input_hash`; skip unchanged active embeddings.
7. Encode all pending texts in batches **before** any write.
8. Validate count, dimension, finiteness and non-zero norm.
9. Supersede previous active rows and insert new ones.
10. Record a job row and audit events; commit once.

Because encoding finishes before writes, a provider failure leaves every
previously active embedding usable. Re-running is idempotent.

## 7. Eligibility checks

Embedding is refused unless `retrieval_readiness` is `retrieval_ready` at that
moment. That reuses the Step 4D/4E validation, which requires:

1. document approved;
2. source evidence submitted and source verified;
3. licence approved and unexpired;
4. every permission scope permitted (storage, extraction, normalization,
   chunking, indexing, retrieval, intended use);
5. jurisdiction metadata valid;
6. valid chunk generation and integrity (hashes, page references, provenance,
   fingerprint);
7. source PDF hash and chunk fingerprint current;
8. OCR pages reviewed and approved where required;
9. medicine links approved and metadata consistent.

Pending, rejected, expired, revoked or permission-limited documents cannot be
embedded. Document approval alone is never treated as indexing permission.
The two sample documents (Augmentin, Nilotinib) remain ineligible until their
real source and licence evidence is approved; their statuses were not changed.

## 8. Versioning and invalidation

An embedding is tied to `chunk_id`, `chunk_version`, `generation_fingerprint`,
`content_hash`, model name, model version and dimension. It is superseded when:

- the chunk is superseded or regenerated;
- chunk text or its fingerprint changes;
- OCR text/correction changes (the fingerprint includes OCR state);
- the embedding model or model version changes;
- the configured dimension changes.

Old rows are marked `is_active = false` with `superseded_at`; they are never
deleted. `validate_document_embeddings` performs this sweep and audits it.
Retrieval independently joins the active chunk and requires the embedding
fingerprint to equal the chunk fingerprint, so a stale vector is never
retrieved even before the sweep runs.

## 9. Hybrid retrieval algorithm

1. Validate query length (<= 500) and `top_k` (1-50).
2. Keyword candidates: `to_tsvector('english', chunk_text) @@
   plainto_tsquery('english', query)` ranked by `ts_rank_cd`. If none match, a
   safe escaped `ILIKE` fallback runs.
3. Vector candidates: encode the query with the configured provider, compute
   exact cosine against active, model-matched embeddings whose chunk is active
   and whose fingerprint matches, then sort.
4. Reciprocal Rank Fusion:
   `score = keyword_weight/(k + keyword_rank) + vector_weight/(k + vector_rank)`
   with `k = RETRIEVAL_RRF_K` (default 60).
5. Deduplicate by chunk id (RRF naturally merges duplicates).
6. Recheck retrieval readiness for every candidate document; drop ineligible
   documents.
7. Return the top `top_k` with provenance.

Raw keyword and vector scores are never added together; RRF only uses ranks.
Similarity threshold defaults to 0 (keep all) and, when configured, filtered
items are counted in the response rather than silently dropped.

## 10. Metadata filters

`document_id`, `medicine_id`, `ingredient_id`, `manufacturer`, `dosage_form`,
`document_type`, `jurisdiction`, `evidence_scope`, `document_status`.

Medicine/ingredient/manufacturer/dosage-form filters query approved medicine
metadata only. `evidence_scope` is one of `general`, `product_specific`,
`composition_group`, `ingredient_level`. Semantic similarity never creates a
medicine association.

## 11. Evidence citation format

Each result carries: chunk id, document id, title, source name, jurisdiction,
document type, ordered page references, page numbers, section and hierarchy,
chunk version, evidence scopes, approved medicine associations, retrieval
method, keyword rank/score, vector rank/similarity, hybrid score and the
query-time eligibility snapshot. Page numbers come only from stored page
references.

## 12. API documentation

| Method | Endpoint | Role | Purpose |
|---|---|---|---|
| POST | `/api/v1/rag/retrieve` | authenticated read | Hybrid evidence retrieval |
| POST | `/api/v1/rag/documents/{id}/embeddings/generate` | admin | Generate embeddings |
| GET | `/api/v1/rag/documents/{id}/embeddings/status` | authenticated read | Per-document status |
| POST | `/api/v1/rag/documents/{id}/embeddings/validate` | admin | Sweep invalid/obsolete embeddings |
| GET | `/api/v1/rag/admin/embeddings/stats` | authenticated read | Registry statistics |
| POST | `/api/v1/rag/admin/embeddings/reprocess-failed` | admin | Replay failed jobs |

Retrieval request supports `query`, the filters above, `top_k`,
`keyword_candidates`, `vector_candidates` and `rrf_k`.

## 13. Security controls

- Bearer authentication on every endpoint; the actor comes only from the JWT.
- Admin-only embedding mutations; read-only roles can retrieve and inspect.
- Query-time eligibility recheck means an expired or revoked licence stops
  results immediately even if vectors remain.
- Retrieval audit stores a query hash, filters, result count and document ids -
  never the query text or chunk text.
- No document text is sent to an external service; the default providers run
  locally.
- Unauthorized/foreign resources are rejected; no storage paths are returned.
- Existing medicine, substitute and price APIs are unchanged.

## 14. Testing results

Backend (full suite): **470 tests, OK**, including:

- 13 embedding tests: dimensions, batching, idempotency, duplicate-active
  prevention, eligibility matrix (pending/rejected/expired/revoked/missing
  indexing-retrieval-intended-use/invalid chunk/changed fingerprint/unapproved
  OCR), model-version coexistence, invalidation, failure preservation,
  failed-job replay, status/stats, authorization.
- 21 retrieval tests: keyword-only, vector-only, hybrid, duplicate removal,
  ranking, top-k, medicine/ingredient/document/scope filters, exact page
  provenance, missing page metadata, revoked/expired licence and revoked
  document exclusion despite existing vectors, authentication/roles, query
  validation, JWT-based audit, provider-degradation warning and threshold
  accounting.
- 7 evaluation-metric tests (Recall, Precision, MRR, NDCG, page citation,
  provenance).

Opt-in real-model integration test (`RUN_EMBEDDING_MODEL_TESTS=1`):
`all-MiniLM-L6-v2`, 384 dimensions, semantic ordering verified - **passed** in
this environment. The default suite does not require the model or internet.

## 15. Retrieval evaluation results

`evaluation/retrieval_eval.py` implements Recall@K, Precision@K, MRR, NDCG@K,
page-citation accuracy and provenance correctness for keyword, vector and
hybrid systems, driven by a curated JSON dataset with documented relevance.

**No real-corpus metrics are claimed.** The development corpus has no
retrieval-eligible documents (the sample documents remain unapproved), so a
meaningful evaluation dataset cannot be curated from it. The metric math is
unit-tested with a documented toy dataset; running the CLI against a real
labeled set is the next step once eligible documents exist. A small dataset has
high variance regardless.

## 16. Performance observations

- Model load happens once per process; batches default to 16.
- Only eligible chunks are embedded; the medicine catalogue is never embedded.
- Retrieval is bounded: keyword/vector candidate limits, a vector scan cap and
  paginated admin endpoints.
- Exact cosine is O(candidates x dimension) in memory; fine for local corpora,
  not for large-scale ANN - the pgvector upgrade path exists for that.
- Embedding generation for a document runs in one request transaction; no
  Redis/Celery infrastructure was added.

## 17. Known limitations

- No pgvector: exact scan instead of ANN; large corpora will be slower.
- The hashing fallback is lexical, not semantic; the default `auto` provider
  reports which one is active.
- Embedding dimension is configuration-driven; changing it requires
  re-embedding (old rows are superseded, not deleted).
- `embedding_stats` evaluates every RAG document for eligibility; it is an
  admin operation and RAG document counts are small.
- Retrieval audits are written per query (hash only); there is no retention
  policy beyond the existing audit table.
- Real-corpus retrieval evaluation is blocked until eligible documents exist.
- The development database's unknown Alembic revision remains unresolved.
- The sentence-transformer model is English-oriented; other languages need a
  different `EMBEDDING_MODEL`.

## 18. Installation and execution commands

```powershell
# Install embedding runtime (already installed in this environment)
.venv\Scripts\python.exe -m pip install sentence-transformers

# Optional model integration test (downloads/caches all-MiniLM-L6-v2 once)
$env:RUN_EMBEDDING_MODEL_TESTS='1'
.venv\Scripts\python.exe -m unittest tests.test_rag_embeddings.RealEmbeddingModelTest -v

# Backend tests
$modules = Get-ChildItem tests\test_*.py | ForEach-Object { 'tests.' + $_.BaseName }
.venv\Scripts\python.exe -m unittest -b $modules

# Frontend
cd frontend
npm test
npm run lint
npm run build
cd ..

# Migrations (scratch database only; never the unknown-revision dev DB)
cd backend
$env:DB_NAME='msf_step4f_check'
..\.venv\Scripts\python.exe -c "from sqlalchemy import create_engine, text; from app.database.connection import engine; admin=create_engine(engine.url.set(database='postgres'), isolation_level='AUTOCOMMIT'); c=admin.connect(); c.execute(text('DROP DATABASE IF EXISTS msf_step4f_check WITH (FORCE)')); c.execute(text('CREATE DATABASE msf_step4f_check')); c.close()"
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m alembic check
..\.venv\Scripts\python.exe -m alembic current

# Retrieval evaluation (requires a curated dataset and eligible corpus)
..\.venv\Scripts\python.exe evaluation\retrieval_eval.py --dataset path\to\dataset.json --k 5
```

Environment variables: `EMBEDDING_ENABLED`, `EMBEDDING_PROVIDER`,
`EMBEDDING_MODEL`, `EMBEDDING_MODEL_VERSION`, `EMBEDDING_DIMENSION`,
`EMBEDDING_BATCH_SIZE`, `EMBEDDING_DEVICE`, `RETRIEVAL_KEYWORD_CANDIDATES`,
`RETRIEVAL_VECTOR_CANDIDATES`, `RETRIEVAL_DEFAULT_TOP_K`, `RETRIEVAL_RRF_K`,
`RETRIEVAL_KEYWORD_WEIGHT`, `RETRIEVAL_VECTOR_WEIGHT`,
`RETRIEVAL_MIN_SIMILARITY`, `RETRIEVAL_VECTOR_SCAN_LIMIT`.

## 19. Rollback procedure

1. Stop embedding generation and retrieval use.
2. Run `alembic downgrade 9b2e5f7c4a10` on the target database: drops
   `rag_embedding_jobs` and `rag_chunk_embeddings` only. Documents, pages,
   chunks, OCR evidence and medicine data are untouched.
3. Remove `EMBEDDING_*`/`RETRIEVAL_*` environment overrides.
4. Re-run the backend and frontend suites; medicine search, substitute and
   price APIs are independent of this step.
