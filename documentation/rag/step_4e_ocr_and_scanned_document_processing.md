# Step 4E - OCR and scanned pharmaceutical document processing

Implemented on top of Step 4D. OCR runs locally, on CPU, per page. It never
replaces the native extraction and never enters the retrieval corpus without
explicit human review. Embeddings, vector stores and semantic retrieval remain
out of scope.

## OCR engine selection

**Primary engine: Tesseract 5 (via `pytesseract`).**

| Candidate | Assessment |
|---|---|
| **Tesseract** | Lightest local option: one native binary plus a pure-Python wrapper, CPU-only, offline, Windows installer available, English + other language data. Chosen. |
| PaddleOCR | Strong accuracy but pulls the PaddlePaddle runtime (large, GPU-oriented, heavy on a CPU-only machine). |
| EasyOCR | Pulls PyTorch (very large download and memory footprint) for a task that only needs printed-text recognition. |
| RapidOCR / ONNX variants | Attractive, but `onnxruntime` has no wheel for this environment's Python 3.15, so it cannot run here. |

Tesseract is also the easiest engine to replace: only
`backend/app/services/ocr_engine.py` knows about it, and `OCR_ENGINE` selects
the adapter.

### Installation requirements

- Tesseract binary (Windows: `winget install --id UB-Mannheim.TesseractOCR -e`).
- Python packages: `pytesseract`, `Pillow` (both in `requirements.txt`).
- If the binary is not on `PATH`, set `TESSERACT_CMD` to `tesseract.exe`.
- Missing binary or wrapper is reported as `OcrUnavailableError`; the API
  returns HTTP 503 with a clear message and the rest of the registry keeps
  working.

## Configuration

All configuration is environment-driven and read by the OCR service.

| Variable | Default | Meaning |
|---|---|---|
| `OCR_ENGINE` | `tesseract` | Engine adapter name |
| `TESSERACT_CMD` | auto-detected | Path to the Tesseract binary |
| `OCR_LANGUAGE` | `eng` | Tesseract language data |
| `OCR_PSM` | `3` | Tesseract page segmentation mode |
| `OCR_DPI` | `300` | Page render resolution for OCR |
| `OCR_PREVIEW_DPI` | `120` | Page-preview resolution |
| `OCR_PREPROCESSING` | `grayscale,autocontrast` | Ordered preprocessing operations |
| `OCR_SCALE_FACTOR` | `1.0` | Scale applied when `scale` is enabled |
| `OCR_THRESHOLD` | `128` | Threshold used when `threshold` is enabled |
| `OCR_HIGH_CONFIDENCE` | `85` | High-confidence threshold |
| `OCR_MEDIUM_CONFIDENCE` | `65` | Medium-confidence threshold |
| `OCR_MAX_PAGES_PER_REQUEST` | `20` | Page-level processing limit per call |
| `OCR_TIMEOUT_SECONDS` | `120` | Per-page engine timeout |
| `OCR_MAX_IMAGE_PIXELS` | `40000000` | Rendered-image memory guard |
| `OCR_MAX_PDF_BYTES` | `26214400` | PDF size limit for OCR |

## Image preprocessing

In-memory and non-destructive; the stored PDF is opened read-only and never
modified. Supported configurable operations: `grayscale`, `autocontrast`,
`scale`, `threshold`. Unknown operations fail with a clear error instead of
being ignored. Defaults are deliberately conservative (grayscale + contrast).
PDF page rotation is honored by the renderer.

Aggressive transforms are not enabled by default because they can destroy
decimal points, slashes, hyphens and unit symbols. Validation flags suspicious
values instead of trying to repair them.

## Page-level OCR architecture

`backend/app/services/ocr_service.py`:

1. Select pages with `ocr_required` (all, an explicit list, or one page).
2. Serialize processing per document with a PostgreSQL transaction advisory
   lock; duplicate processing cannot activate twice.
3. Render one page at a time to RGB with PyMuPDF (pixel limit enforced).
4. Preprocess in memory and run the configured engine with a timeout.
5. Rebuild text in reading order and record engine, engine version, language,
   confidence, preprocessing and timestamp.
6. Run pharmaceutical validation and assign a confidence tier.
7. Store OCR evidence in the page columns/JSONB; native `extracted_text` is
   untouched.
8. Invalidate derived normalization and deactivate active chunks.
9. Audit the run and commit once.

Failure isolation: a page that times out, produces no text or raises an engine
error is marked failed while other pages keep their results. A failed
reprocess keeps a previously reviewed OCR result and records
`ocr_metadata.last_failure`. Temporary files are not used (all rendering is in
memory).

## Stored OCR evidence

`rag_document_pages` (migration `9b2e5f7c4a10`):

`ocr_status`, `ocr_engine`, `ocr_engine_version`, `ocr_confidence`,
`ocr_language`, `ocr_processed_at`, `ocr_metadata` (JSONB), `ocr_version`,
`ocr_review_status`, `ocr_reviewed_by`, `ocr_reviewed_at`, `ocr_review_notes`,
`corrected_text`.

`ocr_metadata` keeps: current `ocr_text`, preprocessing list, confidence tier,
validation warnings, word count, `previous_runs` (full earlier OCR text with
engine/confidence/version) and `corrections` (previous and corrected text,
reviewer, reason, timestamp).

Statuses:

- OCR: `not_required | pending | processing | completed | low_confidence | failed`
- Review: `not_required | pending_review | review_required | approved | rejected`

A successful run is `completed` + `pending_review` only when confidence is
high **and** no critical warning exists. Medium, low or critical results are
`low_confidence` + `review_required`. No OCR result is ever auto-approved.

## Pharmaceutical validation

`backend/app/services/ocr_validation_service.py` flags, and never corrects:

- OCR-confusable characters in numeric strengths (`0/O`, `1/I/l`, `5/S`, `8/B`),
  critical in dosage or high-risk sections;
- leading-zero strengths that may have lost a decimal point;
- ambiguous comma decimals;
- `mg`/`mcg` mixed on one line;
- two numbers before a unit without a slash (possible lost combination
  separator, e.g. `125 31.25 mg`);
- orphan decimal points in dosage lines (`5. mg`);
- near-miss ingredient, brand or manufacturer names (edit-distance warning,
  never a rewrite).

Warnings carry `code`, `severity`, `message`, `line`, `token` and `section`.
Engine confidence is never treated as proof of medical accuracy.

## Manual review

Reviewers can approve, reject or correct OCR text, add notes and request
reprocessing. A correction:

- keeps the original OCR text and appends to correction history;
- records authenticated reviewer identity, reason and timestamp;
- sets the page back to `review_required`;
- clears derived normalization and deactivates active chunks.

Only `ocr_review_status = approved` makes OCR text usable by normalization and
chunking. The native extraction remains available for comparison.

## Version invalidation

OCR changes (`ocr_version`, text or review status) are part of the Step 4D
`generation_fingerprint`. A changed OCR result therefore makes existing chunks
stale, blocks retrieval readiness and requires normalization and chunk
regeneration. Active chunks are deactivated explicitly (`superseded_at` set),
never deleted; previous chunk versions stay queryable. Audit actions:
`normalization_invalidated` and `chunk_version_invalidated`.

## Retrieval readiness

A document is not retrieval-ready when any OCR page:

- is pending/processing/failed;
- has OCR text but no approved review;
- was rejected;
- has a correction that was not normalized or chunked;
- has chunks generated from unapproved OCR text.

Readiness also keeps every governance requirement: source verification,
licence approval and expiry, permission scopes, document approval, PDF
integrity, chunk integrity and medicine-link integrity. OCR completion never
bypasses them. The `ocr` readiness section reports per-page reasons.

## API endpoints

All require authentication; writes require admin/reviewer.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/v1/rag/documents/{id}/ocr/process` | OCR selected/all pending pages |
| GET | `/api/v1/rag/documents/{id}/ocr/status` | Paginated OCR summary |
| GET | `/api/v1/rag/documents/{id}/pages/{page_id}/ocr` | Page OCR evidence |
| PATCH | `/api/v1/rag/documents/{id}/pages/{page_id}/ocr/review` | Approve/reject/correct |
| POST | `/api/v1/rag/documents/{id}/pages/{page_id}/ocr/reprocess` | Force reprocess |
| GET | `/api/v1/rag/documents/{id}/pages/{page_id}/preview` | Authenticated PNG preview |

No endpoint returns a filesystem path or the original PDF; preview is rendered
from the content-addressed store after authentication and ownership checks.

## Audit events

`OCR processing started`, `OCR processing completed`, `OCR processing failed`,
`Page OCR reprocessed`, `Low-confidence result detected`, `OCR review
completed`, `OCR text corrected`, `OCR text rejected`, `Normalization
invalidated`, `Chunk version invalidated`, `Retrieval readiness changed`.

Each event records document ID, page ID where applicable, actor (or system),
timestamp, engine/version where applicable, status transition and reason. Full
document text is never written to the audit log.

## Security considerations

- Bearer authentication on every OCR endpoint; JWT actor identity only.
- Page and document ownership is checked before any read or write; foreign
  page IDs return 404.
- Rendering resolves the PDF from the document hash, never from user input.
- Pixel, page-count, PDF-size and timeout limits bound resource use.
- Engine output is untrusted data: no instruction inside OCR text is executed.
- No third-party OCR API and no upload of pharmaceutical PDFs.

## Known limitations

- Tesseract's accuracy on dense tables and multi-column layouts varies; table
  structure is only as good as the OCR reading order.
- Confidence is a word-average from the engine, not a calibrated medical
  accuracy measure.
- Language support depends on installed `tessdata` files.
- History is stored in JSONB and grows with each reprocess/correction; it is
  intentionally never pruned.
- Deskewing is not implemented; only PDF page rotation is honored.
- Processing is synchronous and bounded per request; very large scanned
  documents need multiple calls. A client disconnect does not cancel the
  in-flight OCR; limits bound the work instead.
- Failed pages are retried by the next process call; the reprocess endpoint
  forces a page even when a result already exists.
- If Tesseract is not installed, OCR endpoints return 503 and the real-OCR
  integration tests skip; mocked and validation tests still run.
