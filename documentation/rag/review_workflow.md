# Review workflow

Human review of RAG documents. No document becomes usable evidence just because
it was uploaded or extracted.

## Lifecycle

```
uploaded ──► extracted ──► pending_review ──► approved ──► chunks generated
                                │  ▲
                                │  └── changes_requested
                                ├──► rejected
                                └──► (approved) ──► revoked
```

`verification_status` is the single review-state field (the old `unverified`
value was migrated to `pending_review`; `verified` to `approved`). A rejected or
revoked document can never be approved again without a new review cycle.

## Review states

| State | Meaning |
|---|---|
| `pending_review` | Awaiting human review (initial state) |
| `approved` | All approval conditions met |
| `rejected` | Not usable |
| `changes_requested` | Reviewer wants corrections before re-submission |
| `revoked` | Previously approved, now withdrawn; active chunks are deactivated |

## Licensing decisions

`licence_status` replaces the old boolean `licence_verified` (migrated:
`true → approved`, `false → unreviewed`). Values:

- `unreviewed` (default)
- `approved`
- `restricted`
- `rejected`
- `permission_required`

A licensing review requires reviewer identity, a reason and an evidence
reference. Public accessibility or a government domain never implies approval.

## Source verification

`source_verification_status`: `unreviewed` → `verified` / `rejected`.

Verification requires the reviewer to confirm:

- source authenticity,
- source category (A–D classification from the RAG research),
- country and jurisdiction,
- whether the document is product-specific or general-safety information.

The confirmed values are stored on the document and in the audit metadata.
Indian and international evidence stay separate: a US/EU document keeps its own
jurisdiction and can never be product-linked to an Indian medicine.

## Approval conditions

A document can be approved only when:

1. Extraction is `completed`, or `partial` and acknowledged by the reviewer.
2. At least one usable page exists.
3. Source authenticity **and** jurisdiction are verified.
4. `licence_status = approved`.
5. `source_name`, `source_url`, `country`, `jurisdiction` and `document_type` are present.
6. Reviewer identity and reason are provided.

Any failure returns HTTP 400 listing every unmet condition.

## Audit history

`rag_document_reviews` is append-only: every action inserts a row with reviewer,
action, previous/new status, reason, timestamp and metadata. There is no API to
edit or delete audit rows. Actions include submissions, approvals, rejections,
change requests, revocations, licensing/source decisions and medicine-link and
chunk-generation events.

## Reviewer identity

There is no authentication yet. `reviewer_identifier` is supplied by the
caller and is an audit label, **not** a secure authorization claim. A real
deployment needs authentication before this workflow is exposed.

## Endpoints

| Method | Path |
|---|---|
| GET | `/api/v1/rag/documents/{id}/review` |
| POST | `.../review/submit` |
| POST | `.../review/approve` |
| POST | `.../review/reject` |
| POST | `.../review/request-changes` |
| POST | `.../review/revoke` |
| POST | `.../licensing-review` |
| POST | `.../source-verification` |
