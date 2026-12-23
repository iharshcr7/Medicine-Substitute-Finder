# Step 4C.1 – security hardening

Hardening of the Step 4C governance layer: cross-worker monitoring coordination,
DNS-rebinding-resistant source checks and explicit licence permission scopes.
No embeddings, vector store or retrieval were added.

## PostgreSQL advisory-lock implementation

`backend/app/services/licence_monitor_scheduler.py`

- `advisory_monitor_lock(connectable)` opens a **dedicated connection** and runs
  `pg_try_advisory_lock(728190345)`.
- The lock is held for the whole monitoring operation and released with
  `pg_advisory_unlock` in a `finally` block; the connection is always closed.
- PostgreSQL releases a session advisory lock automatically when the connection
  ends, so a crashed worker cannot hold it forever.
- The in-process `threading.Lock` is kept as a fast local guard (and for
  backward compatibility); it is no longer the only protection.
- If the database disconnects during a run, the unlock fails, the connection is
  closed and PostgreSQL releases the lock.

## Multi-worker scheduler behaviour

| Situation | Behaviour |
|---|---|
| Worker A starts monitoring | Advisory lock acquired |
| Worker B starts monitoring | `pg_try_advisory_lock` fails; run skipped and audited |
| Admin triggers monitoring during a run | 409 (local guard or advisory lock) |
| Monitoring finishes | Lock released in `finally` |
| Worker crashes | Connection closes; PostgreSQL releases the lock |

Each Uvicorn worker runs its own scheduler thread, but only one worker executes
the monitor at a time. The scheduler is configured with
`RAG_LICENCE_MONITOR_INTERVAL_SECONDS` (0 disables it; the manual admin endpoint
always works).

Audit events: `licence_monitor_lock_acquired`, `licence_monitor_skipped`,
`licence_monitor_started`, `licence_monitor_completed`, `licence_monitor_failed`.

## DNS pinning architecture

`backend/app/services/source_url_verification_service.py`

1. Parse and validate the URL (scheme, credentials, port).
2. Resolve the hostname and validate **every** IPv4/IPv6 answer.
3. Pick one validated address and connect to it **as an IP literal**, so the
   HTTP client never performs a second DNS lookup.
4. Keep the original hostname for the `Host` header and for TLS SNI and
   certificate verification (`sni_hostname` extension). Certificate and
   hostname verification stay enabled.
5. Repeat the whole process for every redirect hop (maximum five).

Because the TCP destination is the validated IP, a DNS answer that changes
between the check and the connection cannot redirect the request. This was
verified with a live HTTPS request against a real public host: the pinned IP
returned HTTP 200 with a valid certificate for the hostname.

## SSRF prevention

- Only `http`/`https`; external URLs must be HTTPS (`RAG_INTERNAL_SOURCE_HOSTS`
  may explicitly allow internal references).
- Credentials in URLs are rejected; non-standard ports are rejected for
  external hosts.
- Every resolved address must be global: loopback, private, link-local,
  reserved, multicast, unspecified and IPv4-mapped IPv6 forms are rejected.
- Any blocked address in a multi-answer DNS response blocks the request.
- Malformed DNS answers are blocked; DNS errors/timeouts fail closed.
- Redirect targets are fully re-validated.
- 8 s timeout and 1 MiB response limit; downloaded content is never executed.
- The stored result never includes internal IP addresses.

## Licence permission scope

`licence_evidence` (existing JSONB) now records:

```
permission_scopes: {
  storage, extraction, normalization, chunking, indexing, retrieval, intended_use
}   # true | false | null (not assessed)
jurisdiction, permitted_user_groups, permission_start_date
```

Licence approval (`licensing-review` → `approved`/`restricted`) requires every
scope to be `true`, a recorded jurisdiction that is compatible with the
document jurisdiction, and a non-expired permission. A reviewer must assess the
scopes explicitly; a URL or uploaded document never implies them.

The UI shows each scope with its status and lists unpermitted scopes before the
approval control. Approval and rejection require confirmation.

## New eligibility rules

`document_eligibility()` now reports:

- `licence_permission_not_assessed`
- `licence_<scope>_not_permitted` for each scope not `true`
- `licence_jurisdiction_mismatch`
- `licence_expired`
- `licence_revoked`
- existing `licence_not_approved`

`document_readiness()` repeats the scope detail in its licence section and adds
the same facts as blocking reasons.

## Audit behaviour

Document-scoped (`rag_document_reviews`): URL check results, licence evidence
submissions (with permission-scope summary), licence approvals/rejections,
readiness validations and eligibility changes.

Administrative (`admin_audit_events`): monitor lock acquired/skipped and monitor
run start/completion/failure, with actor (user or system), role and summary.

No credentials, tokens or permission-document content are logged.

## Configuration and deployment

| Variable | Default | Purpose |
|---|---|---|
| `JWT_SECRET` | required | Access-token signing |
| `RAG_LICENCE_MONITOR_INTERVAL_SECONDS` | `0` | Scheduler interval; `0` disables |
| `RAG_INTERNAL_SOURCE_HOSTS` | empty | Explicit internal hosts allowed over HTTP |
| `RAG_MAX_DOCUMENT_BYTES` | 25 MiB | Upload size limit |
| `RAG_DOCUMENT_ROOT` | `data/rag_documents/raw` | Content-addressed storage |

Multiple workers are safe for monitoring (advisory lock). The evidence-file
storage and document registry are shared through PostgreSQL and the filesystem,
as before.

## Known limitations

- The advisory lock is per database; two deployments pointing at different
  databases are independent.
- DNS is pinned per request, but the certificate is still validated by the
  HTTP stack against the hostname; a compromised local CA remains a risk.
- Permission-scope coverage is still a human judgement recorded in booleans;
  the system enforces that every scope is explicitly assessed, not the legal
  interpretation behind it.
- The protected evidence file download requires an authenticated bearer token;
  there is no signed-URL mechanism.

## Step 4D extension

The chunk preparation endpoints (`chunks/generate`, `validate-chunks`) keep
the existing role boundary: admin/reviewer for writes, any authenticated role
for reads. Chunk responses expose only catalogue-derived, human-approved
medicine evidence, never storage paths or raw licence evidence. Chunk metadata
never presents a pending, rejected or revoked medicine link as verified, and
general document evidence is never relabelled as product-specific. Generation
and validation audit events are append-only; identical repeated validation does
not duplicate them. See `step_4d_document_preparation_and_chunking.md`.
