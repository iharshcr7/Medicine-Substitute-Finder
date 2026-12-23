# Step 4H.1 - Database revision reconciliation

## Objective

Safely reconcile the development PostgreSQL database (`medicine_finder`) with
the current application schema and Alembic history while preserving all
project and medicine-catalogue data.

## Status

**BLOCKED - awaiting explicit approval.** Read-only inspection, schema
comparison and a verified backup are complete. No schema change, stamp,
migration or data modification was made.

## Initial status

- Recorded revision: `5d9f826a86d3` (exists in no repository migration file).
- Repository head: `f31c8a6d2e40`.
- The database schema is an intermediate local Step 4D variant.

## Read-only inspection

- PostgreSQL 19, database `medicine_finder`.
- Row counts: 247,255 medicines; 355,815 ingredients; 247,255 price records;
  7,609 manufacturers; 15 dosage forms; 3 RAG documents; 49 RAG pages;
  0 chunks; 1 user; 10 admin audit events.
- `alembic_version` contains exactly `5d9f826a86d3`.
- The revision was searched for in Git history, all branches, stashes and the
  migration directory: **not found**. It was a local, uncommitted revision.

## Schema comparison (development database vs current models)

| Object | Difference |
|---|---|
| `rag_chunk_embeddings` | Missing table |
| `rag_embedding_jobs` | Missing table |
| `rag_document_pages` | Missing `normalization_metadata` and 13 OCR columns (`ocr_status`, `ocr_engine`, `ocr_engine_version`, `ocr_confidence`, `ocr_language`, `ocr_processed_at`, `ocr_metadata`, `ocr_version`, `ocr_review_status`, `ocr_reviewed_by`, `ocr_reviewed_at`, `ocr_review_notes`, `corrected_text`) |
| `rag_document_chunks` | Has `character_count` instead of `char_count`; missing `page_references`, `superseded_at`, and `uq_rag_document_chunks_active_index` |
| `rag_document_pages` index | Missing `ix_rag_document_pages_document_ocr_status` |
| `rag_documents`, `rag_document_reviews`, `rag_document_medicine_links` | No differences |
| Medicine catalogue tables | No differences; counts match the verified baseline |
| `alembic_version` | Extra table by design; records the unknown revision |

Data impact: the chunk table is empty, so the `character_count` rename and the
new chunk columns affect no existing chunk rows. The 49 page rows only receive
nullable/defaulted columns. No catalogue table is touched.

## Backup and recovery

- Tool: `C:\Program Files\PostgreSQL\19\bin\pg_dump.exe` (custom format).
- Location: `D:\medicine-substitute-finder\data\backups\medicine_finder_20261223T215752Z.dump`
- Size: 11,506,198 bytes; non-empty; `pg_restore --list` succeeded
  (117 TOC entries, gzip compression).
- Credentials were read from the existing local configuration and never
  printed.

Restore (to a new database, never overwriting the live one):

```powershell
& 'C:\Program Files\PostgreSQL\19\bin\createdb.exe' -h localhost -U postgres medicine_finder_restore
& 'C:\Program Files\PostgreSQL\19\bin\pg_restore.exe' -h localhost -U postgres -d medicine_finder_restore --no-owner "D:\medicine-substitute-finder\data\backups\medicine_finder_20261223T215752Z.dump"
```

## Proposed reconciliation strategy (requires approval)

**Option A - additive reconciliation then a reviewed stamp (recommended).**

1. Keep the verified backup.
2. Write an idempotent, reviewed SQL/Alembic reconciliation that:
   - adds the missing page columns and OCR index (with the OCR-status backfill);
   - renames `rag_document_chunks.character_count` to `char_count`;
   - adds `page_references` and `superseded_at`, backfilling page references
     from `(page_id, page_number)` (no chunk rows exist);
   - creates the active-uniqueness partial index;
   - creates `rag_chunk_embeddings` and `rag_embedding_jobs`.
3. Verify with `alembic check` on a clone and with read-only queries.
4. After verification, update `alembic_version` to `f31c8a6d2e40` (a reviewed
   stamp, not a shortcut) so future migrations chain normally.
5. Re-run the backend regression and RAG integration suites against the
   database.

Expected affected tables: `rag_document_chunks`, `rag_document_pages`,
plus the two new embedding tables. Expected data loss: none.

Rollback: restore the verified dump into a replacement database and repoint
the connection.

**Option B - recover the original `5d9f826a86d3` migration.** Lowest risk if
the file can be found on another machine or backup, but it is absent from this
repository and its contents cannot be trusted blindly.

**Option C - recreate the database from migrations and reimport the
catalogue.** Highest risk: expensive and loses RAG registry, users and audit
history. Not recommended.

**Option D - leave as is.** The medicine search works, but current RAG code
cannot query pages/chunks on this database. Not viable long-term.

## Approval required

Before any schema change, please approve Option A (or choose another option).
The exact sequence, with the reconciliation script, will be shown for review
first.

## Test results

- Read-only audit: passed.
- Backup creation and listing: passed.
- Schema comparison: completed.
- Reconciliation execution: **not run (approval gate)**.
- Post-reconciliation regression: **not run (approval gate)**.

## Remaining limitations

The unknown revision cannot be reconstructed from this repository. Until the
reconciliation is approved, the development database cannot run the current RAG
services, and browser E2E for RAG admin workflows must use an isolated scratch
database (as Step 4H.3 did).
