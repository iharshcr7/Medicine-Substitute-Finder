# PDF extraction

## Upload workflow

1. Client sends `multipart/form-data` with a `file` part and optional metadata
   fields (`source_name`, `source_url`, `source_category`, `document_title`,
   `country`, `jurisdiction`, `manufacturer`, `brand_name`, `document_type`,
   `licence_information`).
2. The PDF signature (`%PDF-` within the first 1024 bytes) and readability
   (PyMuPDF can open it with at least one page) are validated. Invalid files
   return HTTP 400 before anything is stored.
3. Size is checked against `RAG_MAX_DOCUMENT_BYTES` (default 25 MiB) → HTTP 413.
4. SHA-256 is calculated from the original bytes and the file is stored once.
5. If the hash already exists, the existing registry record is returned
   (HTTP 200, `duplicate: true`).
6. Otherwise a `rag_documents` row is created and extraction runs
   synchronously.

## Extraction pipeline

For each document:

1. Open with PyMuPDF (`pymupdf.open`).
2. Read the page count.
3. For every page (numbers start at 1):
   - extract text with PyMuPDF,
   - detect embedded images,
   - if the text is below the usable threshold, try pdfplumber for that page,
   - keep the longer/better text, record the method and a warning,
   - record character count, word count, scanned/OCR flags and page status.
4. Compute the document status from the page statuses.
5. Persist page rows and update the document atomically.

## PyMuPDF and pdfplumber responsibilities

- **PyMuPDF** is the primary extractor: fast text extraction and reliable
  image detection per page.
- **pdfplumber** is a per-page fallback used only when PyMuPDF produces
  insufficient text. It is better with some layouts and tables. If it also
  extracts little or nothing, the page is flagged for OCR.
- No OCR is installed or executed. Scanned pages keep any extracted text and
  are marked `ocr_required`.

## Scanned-page detection

A page is flagged `ocr_required = true` when its stripped text is shorter than
the usable threshold (25 characters by default). `is_scanned` is additionally
true when the page contains embedded images. This is deliberately conservative:
it flags rather than claims, and never asserts that OCR was performed.

## Extraction statuses

Document level:

| Status | Meaning |
|---|---|
| `pending` | not started (default) |
| `processing` | reserved for asynchronous extraction |
| `completed` | every page produced usable text |
| `partial` | at least one page usable and at least one requiring OCR/failed |
| `failed` | no usable page, or the PDF could not be processed |

Page level: `completed`, `ocr_required`, `failed`.

Successful pages are never discarded because another page failed.

## Error handling

- Unreadable uploads are rejected with 400 before registration.
- A document that opens but yields no text is registered with
  `extraction_status = "failed"` and `ocr_required = true`; it is not silently
  dropped.
- Extraction exceptions are converted to a failed/partial result with a safe
  message (`type(exc).__name__`), never a traceback.
- Oversized files: 413. Duplicate content: idempotent 200. Unknown document
  UUID: 404. Malformed UUID: 422.

## OCR limitations

- No OCR software is installed or run in this phase.
- Scanned/image-only documents are registered but have no usable text.
- `ocr_required` is a queue marker for a future, separate OCR step.

## Example requests and responses

Upload:

```bash
curl -X POST http://localhost:8000/api/v1/rag/documents \
  -F "file=@label.pdf;type=application/pdf" \
  -F "source_name=Example Source" \
  -F "country=India"
```

```json
{
  "duplicate": false,
  "document": {
    "id": "…",
    "document_hash": "…",
    "original_filename": "label.pdf",
    "file_type": "pdf",
    "file_size_bytes": 2048,
    "extraction_status": "completed",
    "extraction_method": "pymupdf",
    "ocr_required": false,
    "page_count": 2,
    "licence_status": "unreviewed",
    "verification_status": "pending_review",
    "source_verification_status": "unreviewed",
    "link_status": "unlinked",
    "linked_medicine_ids": null
  },
  "extraction_summary": {
    "pages_extracted": 2,
    "pages_ocr_required": 0,
    "pages_failed": 0
  }
}
```

Duplicate upload: HTTP 200 with `"duplicate": true` and the same document id.

List: `GET /api/v1/rag/documents?extraction_status=completed&page=1&page_size=20`

Detail: `GET /api/v1/rag/documents/{document_id}`

Pages: `GET /api/v1/rag/documents/{document_id}/pages?page=1&page_size=50`
