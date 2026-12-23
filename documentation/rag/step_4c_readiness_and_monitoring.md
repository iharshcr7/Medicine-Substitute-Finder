# Step 4C – readiness and monitoring

Governance automation on top of the Phase 4 Step 3/4B document workflow. No
embeddings, vector store, retrieval or LLM generation is involved.

## Monitoring architecture

```
scheduler thread (optional) ──┐
                              ├── monitor lock ──► run_licence_monitor(session, actor, trigger)
POST /licences/run-monitor ────┘                          │
                                                         ├─ scan approved licences
                                                         ├─ warn 30 / 7 / today (once per expiry)
                                                         ├─ expire past licences
                                                         ├─ recalculate eligibility
                                                         └─ audit events
```

- The scheduler is an in-process daemon thread (`licence_monitor_scheduler.py`),
  started by the FastAPI lifespan only when configured. No external scheduler
  is used.
- A process-wide lock guarantees that scheduled and manual runs never overlap.
- Manual runs require the `admin` role; read endpoints require authentication.
- Per-document failures are isolated (savepoint per document); the run
  continues and reports `failed` documents.

### Configuration

| Environment variable | Default | Meaning |
|---|---|---|
| `RAG_LICENCE_MONITOR_INTERVAL_SECONDS` | `0` | Seconds between scheduled runs; `0` disables the scheduler (manual runs still work) |

Example (PowerShell):

```powershell
$env:RAG_LICENCE_MONITOR_INTERVAL_SECONDS = "86400"   # daily
```

### Manual execution

```powershell
$body = @{ } | ConvertTo-Json
Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/api/v1/rag/admin/licences/run-monitor `
  -Headers @{ Authorization = "Bearer $env:TOKEN" } -ContentType "application/json"
```

## Licence expiry handling

Thresholds: **30 days**, **7 days**, on the **expiry date**, and **after
expiry**.

- Warnings are audit events (`licence_expiring`) keyed by threshold and expiry
  date, so repeated runs never duplicate them.
- After expiry the document's `licence_status` becomes `expired` (audited as
  `licence_expired`); it is never renewed automatically.
- Eligibility is recalculated for affected documents; an `eligibility_changed`
  event is recorded when the result changes.
- Expired documents are excluded from retrieval by eligibility (both
  `licence_not_approved` and `licence_expired` checks).
- Previous decisions remain in the append-only audit history.
- All date arithmetic uses UTC dates.

## Source verification

Technical URL checking is separate from the reviewer's verification decision.

`POST /api/v1/rag/documents/{id}/source-url-check`:

- validates URL syntax and requires HTTPS for external hosts
  (`RAG_INTERNAL_SOURCE_HOSTS` may allow explicit internal references),
- rejects credentials in URLs and non-standard ports for external hosts,
- resolves the hostname and blocks every non-global address (localhost, private,
  link-local, reserved, multicast, IPv6 equivalents),
- re-validates **every redirect destination** (max 5 redirects),
- applies an 8 s timeout and a 1 MiB response-size limit,
- records HTTP status, final URL, hostname, timestamp and outcome in
  `source_evidence.url_check`,
- never executes downloaded content and never changes the verification status.

Technical outcomes: `accessible`, `inaccessible`, `verification_failed`,
`blocked`. Review states remain `unreviewed`, `evidence_submitted`, `verified`,
`rejected`. A successful check is **not** proof of authenticity or licensing.

**Limitation:** DNS is validated before the request, so a determined DNS-rebinding
attacker could resolve differently at connection time; this is documented and
beyond the current scope.

## Readiness validation

`rag_eligibility_service.document_readiness()` reuses the existing eligibility
rules and adds structured per-area validation:

| Area | Checks |
|---|---|
| integrity | stored PDF exists and matches its hash, extraction completed (or approved partial), page records and count, no failed pages, OCR pages excluded from chunks |
| metadata | required fields, valid https URL, date consistency, ingredient shape, dosage form |
| source | evidence submitted, source verified, URL valid, provenance recorded |
| licence | evidence exists, approved, not expired, permitted usage recorded |
| medicine_linking | no fuzzy links, pending links warned, approved links have strength evidence, rollup consistent |
| chunks | document approved, chunks exist and are active, hashes valid, page provenance valid, no stale active versions |

The response contains `eligible`, `blocking_reasons`, `warnings`,
`validation_timestamp`, `document_id`, `document_status` and the per-area
detail. Readiness is computed on demand and never stored as a second source of
truth.

## API endpoints

| Method | Path | Access |
|---|---|---|
| GET | `/api/v1/rag/documents/{id}/readiness` | authenticated |
| POST | `/api/v1/rag/documents/{id}/validate-readiness` | admin/reviewer (audited) |
| GET | `/api/v1/rag/admin/licences/expiring` | authenticated |
| GET | `/api/v1/rag/admin/licences/expired` | authenticated |
| POST | `/api/v1/rag/admin/licences/run-monitor` | admin |

## Audit events

Document-scoped (`rag_document_reviews`): `licence_expiring`, `licence_expired`,
`eligibility_changed`, `source_url_checked`, `readiness_validated`.

Administrative (`admin_audit_events`): `licence_monitor_started`,
`licence_monitor_completed`, `licence_monitor_failed` with the run summary.

Every event records the authenticated actor (or the system actor for scheduled
runs), timestamp, previous/new state where applicable, reason and validation
metadata.

## Security controls

- JWT-authenticated access for every endpoint; admin-only monitoring.
- No caller-supplied actor identity.
- SSRF blocking, redirect re-validation, timeouts and size limits.
- Evidence files served only through authenticated endpoints.
- No shell execution from user input; no credentials in logs.
- No authentication bypass exists in application code (`dependency_overrides`
  is used only by tests).

## Limitations

- The scheduler is per-process; the PostgreSQL advisory lock guarantees a single
  execution across workers, while the in-process lock only short-circuits the
  same process.
- DNS rebinding is prevented by pinning the connection to the validated IP;
  certificate trust still depends on the system CA store.
- Licence scope coverage is enforced structurally (every scope must be
  explicitly permitted), but the legal interpretation remains a reviewer
  judgement.
- Readiness is computed on request; there is no background materialization.

## Step 4D extension

Chunk readiness is now backed by a dedicated validation service
(rag_chunk_validation_service.py) that reuses `document_readiness` and adds
chunk hash, page-reference, provenance-version, fingerprint and
medicine-metadata checks. Retrieval readiness is reported as a distinct derived
state (`retrieval_ready`) only when governance, licence, source integrity,
chunk integrity and medicine evidence all pass. The readiness endpoint remains
`GET /api/v1/rag/documents/{id}/readiness`; the chunk-specific report is
`GET /api/v1/rag/documents/{id}/retrieval-readiness` and
`POST .../validate-chunks`. See `step_4d_document_preparation_and_chunking.md`.
