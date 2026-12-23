# Step 4D - document preparation and chunking

Implemented: page normalization, section-aware cross-page chunking, medicine
metadata on chunks, chunk versioning, integrity validation and a distinct
retrieval-readiness state. Embeddings, vector stores, semantic search and LLM
retrieval are **not** part of this step.

## Normalization architecture

`backend/app/services/rag_normalization_service.py` (version `1.0.0`):

- The original extraction stays untouched in
  `rag_document_pages.extracted_text`. The derived copy is stored in
  `normalized_text` with `normalization_version`, `normalized_at` and
  `normalization_metadata`.
- Layout-only changes: line endings, trailing whitespace, runs of spaces in
  prose, and repeated running headers/footers at page boundaries.
- Table-like rows (tab, pipe, or a short unpunctured row with a wide column
  gap) keep their internal alignment.
- No NFKC, no spelling correction, no unit conversion, no summarization. The
  micro sign, strengths, ingredient names and warnings stay exactly as
  extracted.
- A repeated line is removed only when it appears in the first/last two
  non-empty lines of at least three pages and half of the pages with text.
  Interior occurrences are never removed.
- Normalization runs inside chunk generation and is audited as
  `document_normalized` only when a page actually changed.

## Section detection

Headings are detected conservatively from line text (max 120 characters):

- numbering prefixes (`2.1`, `SECTION 3`) are stripped before matching;
- the normalized heading must match a known alias in `SECTION_ALIASES`;
- recognized families include composition, indications/uses, dosage and
  administration, contraindications, warnings/precautions, adverse reactions,
  drug interactions, pregnancy and lactation, overdose, pharmacological
  properties, storage, manufacturer information, references and patient
  information;
- the original heading is kept in `section`, the family in `section_type`;
- numbered headings build a hierarchy (`2` -> `2.1`); an unnumbered heading
  starts a new one-level hierarchy;
- an unrecognized heading never becomes a new label: text stays under the
  carried section, or `unknown` when nothing was detected yet.

## Chunking strategy

`backend/app/services/rag_chunking_service.py`, algorithm version `2.0.0`:

- Sections are collected across page boundaries, so a section that continues
  on the next page remains one logical unit.
- Long sections are split preferring paragraph breaks, then sentence ends,
  then line/table-row boundaries. No sentence is rewritten.
- Overlap is optional and reuses whole sentence/paragraph boundaries only.
- Unrelated sections are never merged.
- Default target 600 tokens, overlap 75. Per request: target 100-2000,
  overlap 0-500 and below target. `token_count` is the documented
  whitespace-word proxy.
- Every chunk keeps ordered `page_references`
  (`[{page_id, page_number}]`); `page_id`/`page_number` are the anchor (first)
  page. A chunk never loses the page it came from.

## Chunk metadata schema

`rag_document_chunks` (migration `7c4e9d2a1b60`):

| Column | Meaning |
|---|---|
| `chunk_version`, `is_active` | Version identity and current-version flag |
| `chunk_index` | Position inside the version |
| `section`, `section_type`, `section_hierarchy` | Heading, family and numbered hierarchy |
| `page_references` | Every source page covered by this chunk |
| `content_hash` | SHA-256 of the normalized chunk text (whitespace-collapsed) |
| `token_count`, `char_count` | Size metadata |
| `source_pdf_hash` | Document hash at generation time |
| `extraction_version` | Extraction pipeline version |
| `normalization_version` | Normalization version used |
| `chunking_algorithm_version` | Chunking algorithm version |
| `generation_fingerprint` | Hash of all invalidation inputs |
| `medicine_metadata` | Approved medicine evidence (JSONB) |
| `superseded_at` | When the version was deactivated |

`medicine_metadata` shape:

```json
{
  "evidence_scopes": ["product_specific"],
  "links": [{
    "link_id": "…", "link_type": "product_level", "medicine_id": 12,
    "brand_name": "…", "manufacturer": "…", "dosage_form": "tablet",
    "release_type": "…",
    "ingredients": [{"name": "…", "strength_value": "500", "strength_unit": "mg",
                     "denominator_value": null, "denominator_unit": null}]
  }]
}
```

Only links with `link_status = approved` are read, with eager loading.
Pending, rejected and revoked links are never attached. With no approved
link the metadata is `{"evidence_scopes": ["general"], "links": []}`.
Product-level, composition-group and ingredient-level scopes keep their
distinct labels; general evidence is never relabelled as product-specific.
Values come from the medicine catalogue and document JSONB only - nothing is
invented.

## Version management

- Every generation takes a PostgreSQL transaction advisory lock keyed by the
  document, computes `max(chunk_version) + 1`, deactivates the previous active
  rows (`is_active = false`, `superseded_at = now`) and inserts the new
  version in one transaction.
- Historical rows are never updated in place, deleted or overwritten.
- A partial unique index `uq_rag_document_chunks_active_index` on
  `(document_id, chunk_index) WHERE is_active` makes duplicate active chunks
  impossible. The migration first marks older active duplicates superseded.
- A failed generation rolls back the deactivation and insertion; the previous
  version stays active. The failure is audited in a separate transaction.
- `generation_fingerprint` is a canonical SHA-256 over: source PDF hash,
  document revision date, page IDs/numbers/text hashes/status, approved link
  IDs/types/medicine IDs/update timestamps, normalization version and
  chunking algorithm version. Any relevant input change makes the active
  version stale.

## Integrity validation

`backend/app/services/rag_chunk_validation_service.py` (version `1.0.0`)
returns:

```json
{
  "valid": false,
  "document_id": "…",
  "chunk_id": null,
  "chunk_version": 2,
  "blocking_reasons": ["chunk_hash_mismatch"],
  "warnings": [],
  "validation_timestamp": "…",
  "validation_version": "1.0.0",
  "chunks": [{"chunk_id": "…", "chunk_version": 2, "valid": false,
              "blocking_reasons": ["chunk_hash_mismatch"], "warnings": []}],
  "chunk_integrity": {"valid": false, "blocking_reasons": ["chunk_hash_mismatch"]},
  "medicine_metadata": {"evidence_scopes": ["general"], "approved_link_ids": [],
                        "approved_link_types": []},
  "generation_fingerprint": "…",
  "normalization_version": "1.0.0",
  "chunking_algorithm_version": "2.0.0",
  "retrieval_state": "chunk_validation_failed"
}
```

Document-level checks reuse `document_readiness` (approval, licence, expiry,
permission scopes, source verification, stored PDF hash, extraction, page
records). Chunk-level checks add: document ownership, content hash, current
version, page references that exist in the same document, anchor page,
source hash, extraction/normalization/algorithm versions, fingerprint,
section type, token and character counts, and medicine metadata (approved
links only, existing medicine IDs, valid link types, evidence scope,
ingredient consistency, no pending/rejected link).

`chunk_integrity` isolates chunk-specific failures so that a licence problem is
reported as `not_retrieval_ready` rather than as a chunk failure.

## Retrieval-readiness conditions

The state is derived live; it is not a second stored source of truth and
cannot go stale:

`uploaded` -> `extracted` -> `governance_pending` -> `chunk_generation_pending`
-> (`superseded` | `chunk_validation_failed` | `not_retrieval_ready`) ->
`retrieval_ready`

A document is `retrieval_ready` only when all of the following hold:

1. governance approval is `approved`;
2. source verification is `verified`;
3. licence is `approved`, has not expired, and every required permission
   scope is permitted;
4. stored PDF integrity, extraction and page records pass;
5. an active chunk version exists and no active row is stale;
6. every active chunk passes integrity and medicine-metadata validation;
7. `generation_fingerprint` still matches the current inputs.

Document approval and licence approval stay separate fields. Chunk existence
alone never makes a document retrieval-ready. Expiring or revoking a licence,
revoking the document, changing links/pages/extraction, or changing
normalization/algorithm versions all flip readiness on the next evaluation.

## API endpoints

All require authentication; actor identity comes from the JWT.

| Method | Endpoint | Role |
|---|---|---|
| POST | `/api/v1/rag/documents/{id}/chunks/generate` | admin/reviewer |
| GET | `/api/v1/rag/documents/{id}/chunks` | any authenticated role |
| GET | `/api/v1/rag/documents/{id}/chunks/{chunk_id}` | any authenticated role |
| POST | `/api/v1/rag/documents/{id}/validate-chunks` | admin/reviewer |
| GET | `/api/v1/rag/documents/{id}/chunk-versions` | any authenticated role |
| GET | `/api/v1/rag/documents/{id}/retrieval-readiness` | any authenticated role |

Chunk listings are paginated (default 50, max 100). The detail endpoint is
scoped to its document (a chunk ID from another document returns 404).
Responses never contain storage paths.

## Audit events

Append-only `rag_document_reviews` (actor ID/role, document, timestamp,
action, reason, metadata summary):

- `document_normalized`
- `chunk_generation_started`
- `chunk_generation_completed`
- `chunk_generation_failed`
- `chunk_version_superseded`
- `chunk_validation_completed`
- `chunk_validation_failed`
- `retrieval_readiness_changed`

Repeated validation with an identical result digest writes no duplicate row.
Chunk text is never written to the audit metadata.

## Security considerations

- Uploaded documents and their evidence are private: every endpoint requires a
  valid bearer token and follows the existing admin/reviewer/read-only roles.
- Actor identity is derived from the authenticated user, never from the
  request body.
- The pipeline reuses the existing licence permission scopes (including
  `normalization` and `chunking`), source verification and jurisdiction rules.
- Chunk metadata exposes only catalogue-derived medicine evidence that a
  reviewer already approved; no storage paths or raw licence evidence are
  returned.
- Documents remain untrusted data. No LLM reads or rewrites them in this step.

## Configuration

- Chunk size: `target_tokens` (100-2000, default 600) and `overlap_tokens`
  (0-500, default 75) per generation request.
- Versions are recorded on every chunk: normalization `1.0.0`, chunking
  algorithm `2.0.0`, extraction `pymupdf-pdfplumber-1.0.0`, validation `1.0.0`.
- No new environment variables or infrastructure were added.

## Step 4E extension

Scanned pages are no longer permanently excluded. Step 4E adds local OCR
(`ocr_service.py`), human OCR review (`ocr_review_status`) and
pharmaceutical-content validation. The effective page text consumed here is:
approved corrected text, else approved OCR text, else the native extraction;
unresolved OCR pages still produce no chunks. OCR text, its review status and
`ocr_version` are part of `generation_fingerprint`, so any OCR change makes the
active chunk version stale and blocks retrieval readiness until normalization
and chunk regeneration. See
`step_4e_ocr_and_scanned_document_processing.md`.

## Known limitations

- `token_count` is a whitespace-word proxy, not a model tokenizer count.
- Cross-page chunks are anchored to their first page; all covered pages are in
  `page_references`.
- Header/footer detection needs at least three pages and exact repeated text;
  per-page varying footers (for example `Page 1 of 3`) are not removed.
- Table preservation is line-based; complex multi-column layouts can still be
  linearized by the PDF extractor before normalization sees them.
- Chunks generated before Step 4D have no provenance metadata and must be
  regenerated before they can be retrieval-ready. History is preserved.
- OCR-required pages are excluded unless Step 4E OCR has been reviewed and
  approved; the native extraction is never replaced.
- `chunk_version` is an integer sequence guarded by an advisory lock, not a
  content-addressed version; `generation_fingerprint` provides the
  deterministic input identity.
- Retrieval readiness is computed on demand; the UI shows the last computed
  result and the last audited transition.
