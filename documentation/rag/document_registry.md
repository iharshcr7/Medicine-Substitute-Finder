# RAG document registry

## Registry architecture

```
POST /api/v1/rag/documents
        │
        ▼
PDF validation (signature + readable structure)
        │
        ▼
content-addressed storage  data/rag_documents/raw/<hh>/<sha256>.pdf
        │  (exclusive create, never overwritten)
        ▼
rag_documents row ──► extraction (PyMuPDF, pdfplumber fallback)
        │                        │
        ▼                        ▼
rag_document_pages ──► rag_document_chunks (table only; no chunking yet)
```

PostgreSQL is the authoritative registry; the filesystem holds only the
immutable original files. Upload never marks a document verified and never
links it to a medicine.

## Tables

### rag_documents

One row per unique PDF content (unique `document_hash`).

| Field | Meaning |
|---|---|
| `id` | UUID primary key |
| `document_hash` | SHA-256 of the original bytes; unique, indexed |
| `original_filename` | Sanitized basename only |
| `storage_path` | Internal path; **never returned by the API** |
| `file_type`, `file_size_bytes` | `pdf` and the original size |
| `source_id`, `source_name`, `source_url`, `source_category` | Provenance supplied at upload or later review |
| `document_title`, `country`, `jurisdiction`, `manufacturer`, `brand_name` | Bibliographic metadata |
| `active_ingredients` (JSONB), `strength`, `dosage_form` | Normalized medicine identity hints |
| `document_type`, `language`, `publication_date`, `revision_date`, `retrieval_date` | Document metadata |
| `licence_information`, `licence_status` | Licensing state: `unreviewed` (default), `approved`, `restricted`, `rejected`, `permission_required` |
| `verification_status` | Review state: `pending_review` (initial) \| `approved` \| `rejected` \| `changes_requested` \| `revoked` |
| `source_verification_status` | `unreviewed` \| `verified` \| `rejected` |
| `link_status` | `unlinked` \| `ingredient_level` \| `composition_group` \| `product_level` \| `manual_review` |
| `linked_medicine_ids` (JSONB) | Only after a future explicit review workflow |
| `extraction_status` | `pending` \| `processing` \| `completed` \| `partial` \| `failed` |
| `extraction_method`, `ocr_required`, `page_count`, `error_message` | Extraction outcome |
| `created_at`, `updated_at` | Timestamps |

### rag_document_pages

One row per page, unique on `(document_id, page_number)`, FK to
`rag_documents` with `ON DELETE CASCADE`. Indexed on `document_id` and
`extraction_status`. Holds `extracted_text`, `extraction_method`,
`character_count`, `word_count`, `is_scanned`, `ocr_required`,
`extraction_status` (`completed` \| `ocr_required` \| `failed`) and
`extraction_warning`.

### rag_document_chunks

Created for the next phase; no chunks are generated yet. Unique on
`(document_id, chunk_index)`, FK to `rag_documents` and
`rag_document_pages` with `ON DELETE CASCADE`. Holds `chunk_text`,
`token_count`, `section`, `page_number`.

## Relationship diagram

```
rag_documents 1 ──── * rag_document_pages
      │                      │
      │                      │
      └──── 1 ──── * rag_document_chunks ──── * ── 1
```

## Document lifecycle

1. **Upload** – bytes validated, hashed and stored; registry row created.
2. **Extraction** – synchronous in this phase; page rows written; document
   status becomes `completed`, `partial` or `failed`.
3. **Review** – a human sets `verification_status`, `licence_status`,
   `source_verification_status`, `link_status` and `linked_medicine_ids`.
   See `review_workflow.md` and `medicine_linking.md`.
4. **Chunking** – section-aware chunks are written to
   `rag_document_chunks` with versions (see `chunking_strategy.md`).
5. **Retrieval eligibility** – only approved, licensed, verified documents and
   valid active chunks are eligible (see `retrieval_eligibility.md`).

## Storage structure

```
data/rag_documents/raw/
  └── <first two hash characters>/
        └── <sha256>.pdf
```

- `RAG_DOCUMENT_ROOT` overrides the root; `RAG_MAX_DOCUMENT_BYTES` overrides the
  default 25 MiB limit.
- `data/rag_documents/` is git-ignored.

## Hash-based deduplication

- The SHA-256 of the original bytes is the storage identity.
- Existing content is never rewritten: `xb` exclusive creation, then verification
  that the stored bytes hash to the expected digest.
- Uploading the same content again returns the existing registry record with
  `duplicate: true` and HTTP 200 (new documents return 201).
- The original filename never becomes the storage filename, so path traversal
  through multipart filenames cannot escape the storage root.

## Verification and licensing states

Defaults for every upload:

```
licence_status = "unreviewed"
verification_status = "pending_review"
source_verification_status = "unreviewed"
link_status = "unlinked"
linked_medicine_ids = null
```

Licensing is never inferred from a domain, government branding, filename or PDF
metadata. A document must be explicitly reviewed before it can become
retrieval-eligible. The API response states these values so clients can show
the document as unverified.
