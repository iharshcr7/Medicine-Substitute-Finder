# Chunking strategy

Deterministic, section-aware, page-bounded chunking of already-extracted page
text (`rag_document_pages`). PDF extraction is never re-run, and medical content
is never summarized or rewritten: chunk text is an exact slice of the stored
page text with edge whitespace trimmed.

## Preconditions

Chunk generation is allowed only for documents that are:

- `verification_status = approved`,
- `licence_status = approved`,
- `source_verification_status = verified`,
- extraction `completed` or `partial`.

Pages are used only when extraction is `completed`, `ocr_required` is false and
text is non-empty. OCR-required, empty or failed pages never produce chunks; the
rest of the document is still processed.

## Section detection

Conservative heading detection on extracted lines:

- line length ≤ 120 characters;
- numbering prefixes (`1.`, `4.2`, `SECTION 3`) are stripped before matching;
- the normalized heading must match a known alias
  (`indications`, `uses`, `contraindications`, `warnings`, `precautions`,
  `side effects`, `adverse reactions`, `drug interactions`, `storage`,
  `patient information`, `composition`, ...);
- the original heading text is stored in `section`, the category in
  `section_type`.

Recognized categories: `indications`, `uses`, `contraindications`, `warnings`,
`precautions`, `side_effects`, `adverse_reactions`, `drug_interactions`,
`storage`, `patient_information`, `composition`, `general_information`,
`unknown`.

Unrecognized headings are not invented: the section stays `unknown` (or the
previous carried heading) and the text is preserved. The last detected heading
is carried across pages so continuation pages keep their section label.

## Chunk size and overlap

- Default target: **600 tokens**, default overlap: **75 tokens**.
- Configurable per request: target 100–2,000, overlap 0–500 (and < target).
- `token_count` is the whitespace word count, a documented proxy until a model
  tokenizer is introduced.
- Sections shorter than the target become one chunk.
- Longer sections prefer sentence boundaries near the target.
- Overlap reuses whole sentences only; if no sentence boundary exists in the
  overlap window, the next chunk starts fresh rather than duplicating a
  mid-sentence fragment.
- Unrelated sections are never combined to fill a chunk.

## Page provenance

Every chunk keeps `document_id`, `page_id`, `page_number`, `chunk_index`,
`section`, `section_type`, `chunk_version`, `content_hash` and `token_count`.
Chunks are page-bounded: a chunk never spans two pages, so its page number is
always accurate.

## Versioning

- Every generation increments `chunk_version` (max existing + 1).
- All previously active chunks are marked `is_active = false`; they are never
  overwritten or deleted.
- The unique key is `(document_id, chunk_index, chunk_version)`.
- Revoking a document deactivates its chunks.
- `GET .../chunks?chunk_version=N` returns historical versions.

## Hashing

`content_hash = SHA-256(NFKC(text) with whitespace collapsed)`. The hash is an
identity check; the stored text remains the original slice. A chunk whose stored
text no longer matches its hash is ineligible.

## OCR-required pages

They are excluded from chunking. A document with OCR pages can only be approved
after the reviewer explicitly acknowledges the extraction limitations. No OCR is
performed.
