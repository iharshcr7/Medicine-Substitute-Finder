# Phase 4 Step 3 report – review workflow, approval and section-aware chunking

## Scope

Controlled document lifecycle with human review, licensing/source verification,
deterministic medicine linking, append-only audit, versioned section-aware
chunking and central retrieval-eligibility rules. No embeddings, vector search
or LLM generation.

## Files created

Models/services:

- `backend/app/models/rag_document_review.py`
- `backend/app/models/rag_document_medicine_link.py`
- `backend/app/services/rag_review_service.py`
- `backend/app/services/rag_medicine_linking_service.py`
- `backend/app/services/rag_chunking_service.py`
- `backend/app/services/rag_eligibility_service.py`
- `backend/app/utils/text_hash.py`
- `backend/app/schemas/rag_review_schema.py`
- `backend/app/api/v1/routes/rag_workflow_routes.py`

Migration:

- `backend/alembic/versions/1ae4c2e81355_add_rag_review_workflow_and_chunk_.py`

Tests:

- `tests/rag_support.py` (shared fixtures)
- `tests/test_rag_review_workflow.py` (21)
- `tests/test_rag_medicine_linking.py` (15)
- `tests/test_rag_chunking.py` (18)

Documentation:

- `documentation/rag/review_workflow.md`
- `documentation/rag/medicine_linking.md`
- `documentation/rag/chunking_strategy.md`
- `documentation/rag/retrieval_eligibility.md`
- `documentation/rag/phase_4_step_3_report.md`

## Files modified

- `backend/app/models/rag_document.py` – explicit review/licensing/source states, relationships
- `backend/app/models/rag_document_chunk.py` – versioning fields and unique key
- `backend/app/models/__init__.py` – register new models
- `backend/app/schemas/rag_document_schema.py` – `licence_status`, `source_verification_status`, structured ingredients
- `backend/app/api/v1/routes/rag_document_routes.py` – composition metadata on upload
- `backend/app/api/v1/router.py` – mount the workflow router
- `tests/test_rag_documents_api.py` – assertions for the migrated states
- `documentation/rag/document_registry.md`, `pdf_extraction.md` – updated field names

## Migration

Revision **`1ae4c2e81355`** (`add rag review workflow and chunk versioning`),
from `cbf7ca963ee9`:

- Adds `licence_status` and `source_verification_status` to `rag_documents`.
- Migrates `licence_verified` → `licence_status` and
  `verification_status`: `unverified → pending_review`, `verified → approved`;
  then drops `licence_verified`.
- Creates `rag_document_reviews` (with a `metadata` JSONB column).
- Creates `rag_document_medicine_links` plus a partial unique index for active
  links.
- Adds `chunk_version`, `is_active`, `section_type`, `content_hash` to
  `rag_document_chunks`; replaces the unique key with
  `(document_id, chunk_index, chunk_version)` and adds a document/active index.

`alembic current` = `1ae4c2e81355 (head)`; `alembic check` reports no drift.

## New endpoints

Review: `GET .../{id}/review`, `POST .../review/submit|approve|reject|request-changes|revoke`,
`POST .../licensing-review`, `POST .../source-verification`.

Links: `GET .../{id}/medicine-links`, `GET .../{id}/medicine-candidates`,
`POST .../{id}/medicine-links`, `POST .../medicine-links/{link_id}/approve|reject|revoke`.

Chunks/eligibility: `POST .../{id}/chunks/generate`, `GET .../{id}/chunks`,
`GET .../{id}/eligibility`.

## Workflow implementation

State machine over one `verification_status` field
(`pending_review/approved/rejected/changes_requested/revoked`), one
`licence_status` field and one `source_verification_status` field. Approvals
require extraction usability, source + jurisdiction verification, approved
licensing, complete metadata, reviewer identity and reason. Partial extraction
requires explicit acknowledgement. Invalid transitions return 400.

## Licensing verification

Explicit decisions only (`approved/restricted/rejected/permission_required`),
with evidence reference and audit metadata. No inference from domains,
government branding, filenames or metadata. Only `approved` unblocks approval
and retrieval eligibility.

## Medicine linking

Explicit relational links with `product_level`, `composition_group` and
`ingredient_level` types. Identity validation is deterministic and exact; no
fuzzy matching, no LLM, no brand-only linking, no cross-jurisdiction product
links. Links start `pending_review`; approval/rejection/revocation are audited
and update the document rollup.

## Chunking implementation

Page-bounded, section-aware chunks from stored page text only. Conservative
heading detection, sentence-preferred splits, whole-sentence overlap, exact text
slices, SHA-256 content hashes and configurable target/overlap. OCR-required,
empty or failed pages are excluded.

## Chunk versioning and provenance

`chunk_version` increases on every generation; previous chunks are deactivated,
never overwritten. Unique `(document_id, chunk_index, chunk_version)`. Every
chunk keeps page ID and page number, section heading and type, token count and
content hash.

## Retrieval eligibility

`rag_eligibility_service.evaluate_document` checks approval, licence, source,
jurisdiction, extraction and provenance; it reports evidence scopes from
approved links (`general`, `ingredient_level`, `composition_group`,
`product_specific`) and evaluates each chunk (active, page usable, hash valid,
provenance valid).

## Test results

**244 backend tests pass**, including 54 new: 21 review/licensing/source/
eligibility, 15 medicine linking and 18 chunking. Rejection/revocation,
append-only audit history, invalid transitions, cross-jurisdiction rules,
versioning, deterministic hashes and OCR-page exclusions are covered.

Frontend: 21 tests pass, ESLint passes, production build passes.

## Existing database integrity

Medicine catalogue unchanged: 247,255 medicines, 355,815 ingredients,
247,255 price records, 7,609 manufacturers, 15 dosage forms. Existing search,
substitute-matching and price-comparison endpoints return 200. No medicine,
ingredient or price record was modified.

## Known limitations

- No authentication: `reviewer_identifier` is caller-supplied and not a secure
  authorization mechanism.
- No frontend admin UI was implemented: the existing SPA is public, there is no
  auth, and exposing approval controls would be unsafe. This is documented as a
  deliberate scope decision.
- Chunking is page-bounded and uses whitespace word counts as a token proxy.
- Section detection is conservative; unrecognized headings stay `unknown`.
- Link validation depends on structured composition metadata supplied at upload;
  nothing is linked automatically.
- `chunks_generated` is an added audit action for a real state-changing
  operation beyond the listed review actions.
- No retrieval endpoint, embeddings or vector store exist yet.

## Confirmation

No ChromaDB, pgvector, Sentence Transformers, embeddings, BM25, LLM integration
or answer generation was implemented. The structured substitute-matching engine
is untouched.
