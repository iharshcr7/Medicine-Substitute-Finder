# RAG data strategy

Research and planning only. No document was ingested in this step.

## Principles

1. Evidence first: a statement is answerable only if a retrieved source passage
   supports it.
2. Jurisdiction is part of the evidence. Indian product-specific information
   (class A) is not interchangeable with international general information
   (class C).
3. The medicine catalogue identifies products; documents provide knowledge.
   Nothing from a document is written back into the medicine tables.
4. Original documents are preserved unmodified; derived text always points
   back to them.
5. No clinical advice: the assistant explains documented uses, side effects,
   warnings, precautions, contraindications and storage. It never recommends a
   medicine, a substitute or a dose.

## Medicine identity linking

Reuse the existing normalization (`normalize_ingredient_name`, unit
normalization, composition multiset with strengths and denominators) from the
matching services. Linking is deterministic; RapidFuzz and LLM judgement are
never used to attach a document to a product.

### Match tiers (highest wins)

| Tier | Required keys | Result |
|---|---|---|
| 1. Product link | exact normalized brand **and** manufacturer **and** complete composition with strengths **and** dosage form | `product_linked` to one medicine |
| 2. Composition group | complete composition with strengths **and** dosage form, no brand/manufacturer | `composition_group_linked` to the set of products with that composition |
| 3. Ingredient level | normalized ingredient names only | `ingredient_level`: retrieval context, never presented as product-specific |
| 4. No safe link | anything else, or multiple products at tier 1 | `unlinked_manual_review` |

Rules:

- Brand name alone never links a document.
- Fuzzy matching alone never links a document; no fuzzy linking is used at all.
- Ambiguity (two medicines with identical identity fields, or conflicting document identifiers) stays in manual review.
- International documents are never product-linked to Indian medicines. They may be composition-group linked for general information and are labelled class C.
- A regulatory identifier (SPL set ID, NDC, EMA number, CDSCO file number) is stored when present, but it is not assumed to correspond to an Indian `source_product_id`.
- Manual-review products (the existing 6,718) are not automatically linked.

## Document metadata schema

Document-level and chunk-level fields. `required` means the value must be
present before the document can be indexed; unknown values are stored as
`null` with a reason, never invented.

| Field | Type | Required | Notes |
|---|---|---|---|
| `document_id` | string | yes | Stable ID derived from `source_id` + source document ID or content hash |
| `source_id` | string | yes | Stable ID of the publisher/source record |
| `source_name` | string | yes | Human-readable publisher name |
| `source_url` | string | yes | Original URL where the document was obtained |
| `source_category` | enum A/B/C/D | yes | Reliability class from `source_research.md` |
| `document_title` | string | yes | Title as published |
| `country` | string | yes | Country of the publishing regulator/market |
| `jurisdiction` | string | yes | Regulatory jurisdiction (e.g. India-CDSCO, US-FDA, EU-EMA) |
| `manufacturer` | string | no | As stated in the document |
| `brand_name` | string | no | As stated in the document |
| `active_ingredients` | list[string] | no | Normalized ingredient names |
| `strength` | list[string] | no | Normalized strength + unit + denominator |
| `dosage_form` | string | no | Standardized dosage form |
| `document_type` | enum | yes | prescribing_information, patient_leaflet, approval, safety_alert, pharmacopoeia, other |
| `language` | string | yes | BCP-47 tag |
| `publication_date` | date | no | As documented |
| `revision_date` | date | no | As documented |
| `retrieval_date` | date | yes | When this copy was fetched |
| `page_number` | integer | no | Chunk-level; required when the source is paginated |
| `section` | string | no | Chunk-level heading (e.g. "Contraindications") |
| `content_hash` | string | yes | SHA-256 of the original bytes; chunk hash separately |
| `licence_information` | string | yes | Licence/reuse note; `unknown` is not a licence |
| `verification_status` | enum | yes | verified_product_specific, verified_general, international_general, unverified, rejected |
| `link_status` | enum | yes | product_linked, composition_group_linked, ingredient_level, unlinked_manual_review |
| `linked_medicine_ids` | list[int] | no | Only for product/composition-group links |
| `extraction_method` | string | yes | pdf_text, html, ocr, manual |
| `ocr_used` | boolean | yes | Flag scanned/OCR text for review |

Chunks additionally store `chunk_id`, `chunk_index`, `text`, `token_count` and
the citation fields (`source_url`, `document_title`, `page_number`, `section`).

## Evidence storage (Phase 4 Step 4B)

New document columns: `description`, `source_evidence` (JSONB),
`licence_evidence` (JSONB) and `licence_expires_at`.

- `source_evidence`: official source URL, publisher, source document
  reference, publication information, evidence notes, submitted by/at.
- `licence_evidence`: licence name, licence URL, permission document
  reference, granted by, permission date, permitted usage, commercial
  restrictions, expiration date, reviewer notes, evidence file
  (`document_hash`, `original_filename`), submitted by/at.
- Written-permission PDFs use the same SHA-256 content-addressed storage as
  medicine documents. Only the hash and original filename are stored in the
  JSONB; a protected download endpoint resolves the hash. Storage paths are
  never exposed.
- Status values – source verification:
  `unreviewed | evidence_submitted | verified | rejected`; licence:
  `unreviewed | permission_required | evidence_submitted | approved |
  restricted | rejected | expired | revoked`.

## Governance state (Phase 4 Step 4C)

No new columns or tables were added.

- `source_evidence.url_check` (inside the existing JSONB) stores the technical
  URL check: requested/final URL, hostname, HTTP status, accessible flag,
  outcome, error, checked_at and redirect count. It is evidence, not a review
  decision.
- Licence monitoring state is derived from the append-only audit
  (`rag_document_reviews.review_metadata` threshold/expiry pairs and
  `licence_status`), so repeated runs stay idempotent without a new table.
- Run-level monitoring events (`licence_monitor_started/completed/failed`) live
  in `admin_audit_events`.
- Readiness reports are computed on demand; they are not persisted as a second
  source of truth. Validation runs are audited with a compact result summary.
- `licence_evidence.permission_scopes` records an explicit assessment per RAG
  stage (storage, extraction, normalization, chunking, indexing, retrieval,
  intended use) together with jurisdiction, permitted user groups and start
  date. Missing or denied scopes block approval and eligibility.
- Advisory-lock coordination lives in the database session, not in a new
  column; the lock key is `728190345`.

## Document preparation (Phase 4 Step 4D)

Migration `7c4e9d2a1b60` adds derived storage only. The original extraction and
the document registry are preserved.

- `rag_document_pages`: `normalized_text`, `normalization_version`,
  `normalized_at`, `normalization_metadata`. `extracted_text` is never
  modified; normalized text is a versioned derived copy.
- `rag_document_chunks`: `char_count`, `section_hierarchy`, `page_references`,
  `source_pdf_hash`, `extraction_version`, `normalization_version`,
  `chunking_algorithm_version`, `generation_fingerprint`, `medicine_metadata`,
  `superseded_at`.
- `medicine_metadata` contains only approved document-to-medicine links
  (product, composition group or ingredient level) with catalogue-derived
  brand, manufacturer, dosage form, release type and ingredient strengths.
  Pending, rejected and revoked links are never represented as verified, and
  general evidence stays labelled `general`.
- `generation_fingerprint` is the deterministic hash of all invalidation
  inputs (source PDF, revision date, page text, approved links, normalization
  and algorithm versions), so stale chunks are detectable without storing a
  second copy of the inputs.
- Retrieval readiness is derived live from governance, licence, integrity,
  chunk validation and medicine metadata. It is not stored as a competing
  status column; audited transitions live in the append-only review log.
- A partial unique index on `(document_id, chunk_index) WHERE is_active`
  guarantees one active chunk per index; historical versions remain.

## OCR evidence (Phase 4 Step 4E)

Migration `9b2e5f7c4a10` extends `rag_document_pages`; no existing data is
rewritten.

- Native `extracted_text` stays immutable. OCR output lives in
  `ocr_metadata.ocr_text`; reviewer corrections in `corrected_text`.
- Queryable columns: `ocr_status`, `ocr_engine`, `ocr_engine_version`,
  `ocr_confidence`, `ocr_language`, `ocr_processed_at`, `ocr_version`,
  `ocr_review_status`, `ocr_reviewed_by`, `ocr_reviewed_at`,
  `ocr_review_notes`.
- `ocr_metadata` keeps preprocessing, confidence tier, validation warnings,
  full previous OCR runs and the correction history (previous and corrected
  text, reviewer, reason, timestamp).
- The effective text for normalization/chunking is: approved corrected text,
  else approved OCR text, else the native extraction (which is never usable for
  an unresolved OCR page).
- OCR text, review status and `ocr_version` are part of the Step 4D generation
  fingerprint; a change invalidates normalized text and supersedes active
  chunks without deleting history.
- Only approved OCR participates. Pending, low-confidence or rejected OCR is
  excluded from chunks and blocks retrieval readiness.

## Preserving the original source

- Raw documents are stored once, content-addressed by SHA-256, immutable.
- The file name, URL, retrieval date, licence note and HTTP metadata (where
  captured) live beside the file.
- Derived text (extracted, cleaned, chunked) is reproducible from the raw file
  and records the extraction tool and version.
- Deletion of a source document is an explicit, logged operation, never
  implicit.

## RAG information categories

Supported, each answerable only from retrieved passages:

| Category | What may be said |
|---|---|
| Medicine uses / indications | What the document lists as approved or documented indications |
| Commonly documented side effects | Only side effects present in the source, with frequency wording kept as written |
| Serious warnings | Boxed warnings, warnings, serious risks |
| Precautions | General and special-population precautions |
| Contraindications | As documented |
| Storage instructions | As documented |

Explicitly excluded: dosage recommendations, dose adjustment, diagnosis,
emergency advice, substitute recommendations, or any statement that two
products are clinically equivalent.

## Citation strategy

Every factual statement in a generated answer must be traceable to a retrieved
chunk:

```
[India-CDSCO|S12|p.4 §Contraindications]  https://<source url>
```

- Citation identity: `source_id`, `document_title`, `section` or page, and
  `source_url`.
- The generator may only cite chunks supplied in the retrieval context.
- A statement without a citation is dropped. If no statement survives, the
  answer becomes an explicit refusal.
- No retrieval evidence: "This is not documented in the available sources for
  this medicine." Never fill the gap from model knowledge.
- Conflicting sources: present each position with its source and jurisdiction.
  For an Indian brand question, class A evidence is shown first, but class C
  evidence is never hidden or relabelled as Indian.
- Mixed evidence in one answer is labelled per statement, e.g.
  "[India-CDSCO]" vs "[US-FDA general information]".
- A class C citation must never appear in an answer to a question framed as
  "for this Indian product" without an explicit jurisdiction caveat.

## Verification status values

- `verified_product_specific` – class A document linked to one product.
- `verified_general` – class A/B document about a medicine or class, not one product.
- `international_general` – class C evidence, jurisdiction-bound.
- `unverified` – metadata incomplete or link uncertain.
- `rejected` – bad provenance, unreadable, or licensing prohibits use.

## Quality rules

- No document is indexed without a source URL, retrieval date, hash and licence note.
- Duplicate documents are detected by `content_hash`; duplicate chunks by chunk hash.
- OCR-derived text is flagged and must be spot-checked before use.
- Tables (contraindications, strength lists) are kept whole during chunking.
- Documents whose licence does not permit RAG use are excluded, not silently included.
