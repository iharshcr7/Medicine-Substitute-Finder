# Step 4H.1 - Database revision reconciliation

## Objective

Safely reconcile the development PostgreSQL database (`medicine_finder`) with
the current application schema and Alembic history while preserving all
project and medicine-catalogue data.

## Status

**BLOCKED - awaiting explicit approval.**
Read-only audit, migration-history reconstruction, schema comparison, verified
backups and scratch-database validation are complete. **No change was made to
the development database.**

## Root cause

The development database was migrated by a local, uncommitted Alembic revision
`5d9f826a86d3` representing an intermediate Step 4D schema variant. The file
was never committed and is not recoverable from this repository, so the
database cannot be matched to any known revision.

## Migration history reconstruction

| Search | Result |
|---|---|
| Git history (`-S` across all refs) | Not found |
| Branches / remotes | Not found |
| Tags | No tags exist |
| Stashes | None |
| Untracked migration files | None |
| Deleted migration files in history | None |
| Unreachable Git objects | 25 objects (6 blobs) scanned; revision not found |
| Documentation | Only second-hand references in Step 4F-4H reports |

The known chain is `cc58c9a291fa -> 824cbfcb93e2 -> 7393f89d7d48 ->
350e5d1aa14d -> cbf7ca963ee9 -> 1ae4c2e81355 -> 61de2137bb86 ->
30a70fdbf9c1 -> 7c4e9d2a1b60 -> 9b2e5f7c4a10 -> f31c8a6d2e40`.
The database records a revision outside it.

## Schema comparison (development DB vs current models)

| Object | Classification | Detail |
|---|---|---|
| `rag_chunk_embeddings` | Missing table | Step 4F storage |
| `rag_embedding_jobs` | Missing table | Step 4F jobs |
| `rag_document_pages` | Missing columns | `normalization_metadata` + 13 OCR columns |
| `rag_document_pages.normalization_version` | Type mismatch | `varchar(30)` vs `varchar(50)` |
| `rag_document_pages` OCR index | Missing index | `ix_rag_document_pages_document_ocr_status` |
| `rag_document_chunks.character_count` | Unexpected/missing column | DB `character_count NOT NULL DEFAULT` vs model `char_count NULL` |
| `rag_document_chunks.section_hierarchy` | Type mismatch | `varchar(500)` vs `jsonb` |
| `rag_document_chunks.page_references` | Missing column | - |
| `rag_document_chunks.superseded_at` | Missing column | - |
| `rag_document_chunks` active index | Missing index | `uq_rag_document_chunks_active_index` |
| `alembic_version` | Migration history mismatch | Records `5d9f826a86d3` |

All medicine-catalogue tables match the models. RAG impact: yes.
Catalogue impact: none.

## Data integrity findings

- Counts measured: 247,255 medicines; 355,815 ingredients; 247,255 price
  records; 7,609 manufacturers; 15 dosage forms; 3 RAG documents; 49 pages;
  0 chunks; 1 user; 10 audit events.
- No catalogue table differs from the models.
- No data was modified.

## Backups (verified)

| Location | Size | Verification |
|---|---:|---|
| `C:\Users\harsh\medicine-finder-backups\medicine_finder_20261223T221442Z.dump` (outside repo) | 11,506,198 B | `pg_restore --list` OK, 117 TOC entries |
| `D:\medicine-substitute-finder\data\backups\medicine_finder_20261223T215752Z.dump` | 11,506,198 B | `pg_restore --list` OK |

Credentials were read from local configuration and never printed.

Restore to a replacement database:

```powershell
& 'C:\Program Files\PostgreSQL\19\bin\createdb.exe' -h localhost -U postgres medicine_finder_restore
& 'C:\Program Files\PostgreSQL\19\bin\pg_restore.exe' -h localhost -U postgres -d medicine_finder_restore --no-owner --no-privileges "C:\Users\harsh\medicine-finder-backups\medicine_finder_20261223T221442Z.dump"
```

## Proposed recovery plan

**Recommended: additive reconciliation, verification, then a reviewed metadata update.**

1. Keep the verified backups.
2. Apply `documentation/rag/scripts/reconcile_4h1.sql` (idempotent, additive;
   no drops; existing data preserved).
3. Run `alembic check` against `medicine_finder` and confirm "No new upgrade
   operations detected".
4. Only then update `alembic_version` from `5d9f826a86d3` to `f31c8a6d2e40`.
   This is a reviewed metadata correction after schema verification, not a
   shortcut.
5. Re-run the backend regression and RAG integration suites.

Alternatives: recover the original migration (impossible here), recreate the
database and reimport (loses RAG registry/users/audit, not recommended), or
leave unchanged (RAG code cannot run against this database).

## Scratch database validation

A scratch database `msf_reconcile` was created by restoring the verified
off-repository backup, then the reconciliation SQL was applied.

| Check | Result |
|---|---|
| Pre-reconciliation revision | `5d9f826a86d3` |
| Pre-reconciliation counts | identical to development DB |
| Post-reconciliation `alembic current` | `f31c8a6d2e40 (head)` |
| Post-reconciliation `alembic check` | No new upgrade operations detected |
| Catalogue counts after | all match the baseline |
| Orphan rows after | 0 in every checked relationship |
| Current RAG readiness code executed | yes - all 3 documents `governance_pending`, not retrieval-ready |
| Scratch database | dropped after validation |

Scratch success is **not** proof that the development database is reconciled;
it only validates the proposed operations.

## Exact operations requiring approval

The full SQL is in `documentation/rag/scripts/reconcile_4h1.sql`. It:
adds the missing page/OCR columns and index; backfills OCR status; renames
`character_count` to `char_count`; adds `page_references`/`superseded_at`;
creates the active-uniqueness index; aligns three column types/nullability;
and creates `rag_chunk_embeddings` and `rag_embedding_jobs`.

The separate metadata step (approval-gated, only after verification):

```sql
UPDATE alembic_version SET version_num = 'f31c8a6d2e40'
WHERE version_num = '5d9f826a86d3';
```

## Risks and rollback

- The original unknown revision's intent cannot be verified; the plan is based
  on observed schema.
- The varchar-to-jsonb conversion assumes valid JSON; the chunk table is empty
  (0 rows).
- The metadata update must follow schema verification.
- Rollback: restore the verified dump into a replacement database and repoint
  the connection.

## Hardened reconciliation scripts

Two separate files, deliberately:

- `documentation/rag/scripts/reconcile_4h1.sql` - schema reconciliation only.
- `documentation/rag/scripts/reconcile_4h1_stamp.sql` - the Alembic revision
  correction, conditional on the old revision and on the reconciled schema.

### Exact preflight conditions (main script)

All run inside the transaction before any modification; any failure raises an
exception and aborts:

1. `alembic_version` exists, has exactly one row, and equals
   `5d9f826a86d3`.
2. Required tables exist: `alembic_version`, `rag_documents`,
   `rag_document_pages`, `rag_document_chunks`, `rag_document_reviews`,
   `rag_document_medicine_links`, `medicines`.
3. `rag_document_pages` legacy columns exist: `extracted_text`,
   `ocr_required`, `page_number`, `document_id`.
4. `rag_document_chunks` legacy columns exist: `document_id`, `chunk_index`,
   `is_active`, `page_id`, `page_number`, `section_hierarchy`.
5. `rag_document_chunks` has `character_count` or `char_count`.
6. `section_hierarchy` is `jsonb`, or is `character varying` **and**
   `rag_document_chunks` contains zero rows.

### Stamp preflight conditions

1. Exactly one `alembic_version` row, equal to `5d9f826a86d3`.
2. `rag_document_pages.ocr_metadata` exists and both embedding tables exist
   (proof the schema step ran).
3. The conditional `UPDATE` must report exactly one affected row, otherwise
   the transaction aborts.

### Rollback and rerun behaviour

- Everything runs in one transaction. The scripts set
  `ON_ERROR_STOP on`, so psql exits non-zero on any error and the closing
  connection rolls the transaction back completely.
- Before stamping, the main script is idempotent (`IF NOT EXISTS`, guarded
  conversions) and safe to rerun.
- After stamping, a rerun aborts in preflight ("expected 5d9f826a86d3, found
  f31c8a6d2e40") and changes nothing. Restore the backup to run it again
  intentionally.

### Exact commands for eventual development-database execution

Only after explicit approval and with the verified backup in place. Credentials
are supplied by the local libpq configuration or `PGPASSWORD`; they are never
printed.

```powershell
# 1. Main reconciliation (single transaction, preflight asserted)
& 'C:\Program Files\PostgreSQL\19\bin\psql.exe' -h localhost -p 5432 -U postgres `
  -d medicine_finder -w -f documentation\rag\scripts\reconcile_4h1.sql

# 2. Verify the schema before touching the revision metadata
cd backend
..\.venv\Scripts\python.exe -m alembic check   # must say: No new upgrade operations detected.

# 3. Separate, approval-gated revision correction
cd ..
& 'C:\Program Files\PostgreSQL\19\bin\psql.exe' -h localhost -p 5432 -U postgres `
  -d medicine_finder -w -f documentation\rag\scripts\reconcile_4h1_stamp.sql
cd backend
..\.venv\Scripts\python.exe -m alembic current  # must show f31c8a6d2e40 (head)
```

## Test results

Scratch validation used `msf_reconcile2`, freshly restored from the verified
off-repository backup for each round. Scratch results are not proof about the
development database.

| Round | Operation | Result |
|---|---|---|
| 1 | Restore -> main script | exit 0, COMMIT |
| 1 | Stamp script | exit 0, one row updated to `f31c8a6d2e40` |
| 1 | `alembic current` / `alembic check` | `f31c8a6d2e40 (head)` / "No new upgrade operations detected." |
| 1 | Catalogue counts | 247,255 / 355,815 / 247,255 / 7,609 / 15 - all match |
| 1 | Rerun main script | aborted in preflight (exit 3), revision unchanged |
| 2 | Restore -> insert one chunk row | 1 row |
| 2 | Main script | aborted: "rag_document_chunks must be empty ... found 1 rows"; `section_hierarchy` still `varchar(500)`, no OCR column added, revision still `5d9f826a86d3` |
| 2 | Stamp script | aborted: OCR metadata missing; revision unchanged |

- Read-only audit: passed.
- Backup creation and listing: passed.
- Scratch reconciliation: passed (schema, counts, orphans, readiness code,
  rollback, rerun safety).
- Development database change: **not performed (approval required)**.

## Remaining limitations

Until approval, the development database cannot run the current RAG services,
and RAG admin browser E2E must use an isolated scratch database.
