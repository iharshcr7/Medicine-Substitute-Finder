# Phase 4 Step 2 report – document registry and PDF extraction

## Scope

Foundation for the medicine-information RAG system: document registry,
immutable storage, page-level PDF extraction, scanned-page flagging and
registry APIs. No embeddings, vector store, retrieval or generation.

## Files created

Backend:

- `app/models/rag_document.py`
- `app/models/rag_document_page.py`
- `app/models/rag_document_chunk.py`
- `app/services/document_storage_service.py`
- `app/services/pdf_extraction_service.py`
- `app/schemas/rag_document_schema.py`
- `app/api/v1/routes/rag_document_routes.py`
- `app/utils/file_hash.py`
- `alembic/versions/cbf7ca963ee9_add_rag_document_registry_tables.py`

Tests:

- `tests/test_rag_document_processing.py`
- `tests/test_rag_documents_api.py`

Documentation:

- `documentation/rag/document_registry.md`
- `documentation/rag/pdf_extraction.md`
- `documentation/rag/phase_4_step_2_report.md`

## Files modified

- `backend/app/models/__init__.py` (register the three models)
- `backend/app/api/v1/router.py` (mount the RAG registry router)
- `backend/app/main.py` (CORS: allow POST for the new upload endpoint)
- `requirements.txt` (three pinned dependencies)
- `.gitignore` (`data/rag_documents/`)

## Migration

- Revision: **`cbf7ca963ee9`** (`add rag document registry tables`)
- Previous head: `350e5d1aa14d`
- Creates `rag_documents`, `rag_document_pages`, `rag_document_chunks` with
  unique constraints, foreign keys and indexes.
- Downgrade drops only these three tables.
- Applied to the local database: `alembic current` = `cbf7ca963ee9 (head)`;
  `alembic check` reports no drift.

## Dependencies added

| Package | Version | Purpose |
|---|---|---|
| `pymupdf` | 1.28.2 | Primary PDF text extraction and image detection |
| `pdfplumber` | 0.11.11 | Per-page fallback extraction |
| `python-multipart` | 0.0.37 | FastAPI multipart uploads |

No vector database, embedding model, LLM SDK, BM25 or pgvector dependency was
added.

## API endpoints

- `POST /api/v1/rag/documents` – multipart upload; 201 new, 200 duplicate,
  400 invalid PDF, 413 oversized.
- `GET /api/v1/rag/documents` – paginated listing with filters
  (`extraction_status`, `verification_status`, `link_status`, `country`,
  `source_category`).
- `GET /api/v1/rag/documents/{document_id}` – metadata and extraction summary.
- `GET /api/v1/rag/documents/{document_id}/pages` – paginated page results.

`storage_path` is never returned; unknown UUIDs return 404 and malformed UUIDs
422.

## Test results

- Backend: **190 tests pass** (158 existing + 32 new).
  - 18 storage/extraction tests: valid/invalid PDFs, SHA-256, deduplication,
    original bytes, unsafe filenames, path traversal, oversize, single/multi
    page, numbering, counts, empty page, image-only page, pdfplumber fallback,
    malformed PDF, partial preservation.
  - 14 API/database tests: upload, duplicate idempotency, invalid/oversized
    PDFs, listing/filters/pagination, detail, page listing, 404/422, metadata
    preservation, scanned and partial documents, no medicine-table changes.
- Frontend: 21 tests pass; ESLint passes; production build passes.

## Storage verification (real database, synthetic PDF)

- HTTP 201; SHA-256 of the stored bytes equals the registry `document_hash`.
- File exists at `data/rag_documents/raw/<hh>/<sha256>.pdf` and its bytes are
  unchanged.
- No `storage_path` in the response.
- Second upload: HTTP 200, `duplicate: true`, same document ID, one registry row
  and one physical file.

## Database verification

- Registry tables exist in `medicine_finder`; `alembic current` is
  `cbf7ca963ee9`.
- Medicine catalogue unchanged: 247,255 medicines, 355,815 ingredients,
  247,255 price records, 7,609 manufacturers, 15 dosage forms.
- Existing search, substitute-matching and price-comparison endpoints still
  return 200.
- The synthetic verification document is registered as unverified/unlinked
  (`licence_verified = false`, `verification_status = "unverified"`,
  `link_status = "unlinked"`, `linked_medicine_ids = null`).

## Known limitations

- No OCR: scanned pages are registered and flagged, not transcribed.
- Extraction is synchronous inside the upload request.
- No chunk generation yet; `rag_document_chunks` exists but is empty.
- No automatic medicine linking, licensing verification or retrieval
  eligibility gate yet.
- Only PDFs are accepted.
- The API accepts limited metadata at upload; the rest of the fields are for a
  future review workflow.
- Extraction quality depends on the PDF; partial documents keep successful
  pages.

## Confirmation

No ChromaDB, pgvector, Sentence Transformers, embeddings, BM25, hybrid
retrieval, LLM integration or RAG answer generation was implemented. The result
is a document-ingestion foundation only.
