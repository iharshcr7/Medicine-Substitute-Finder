-- Step 4H.1 SEPARATE, APPROVAL-GATED Alembic revision correction.
-- Run ONLY after reconcile_4h1.sql has succeeded and the schema has been
-- verified against the models.
--
-- Preconditions:
--   * exactly one alembic_version row, currently 5d9f826a86d3;
--   * the reconciled schema is present (OCR metadata column and embedding
--     tables exist);
--   * exactly one row is updated; otherwise the transaction aborts.
--
-- DO NOT EXECUTE against medicine_finder without the owner's explicit approval.

\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    current_revision text;
    revision_rows integer;
    updated integer;
BEGIN
    SELECT count(*) INTO revision_rows FROM alembic_version;
    IF revision_rows <> 1 THEN
        RAISE EXCEPTION 'Stamp preflight failed: expected exactly one alembic_version row, found %',
            revision_rows;
    END IF;
    SELECT version_num INTO current_revision FROM alembic_version;
    IF current_revision IS DISTINCT FROM '5d9f826a86d3' THEN
        RAISE EXCEPTION 'Stamp preflight failed: expected 5d9f826a86d3, found %',
            current_revision;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='public' AND table_name='rag_document_pages'
                     AND column_name='ocr_metadata') THEN
        RAISE EXCEPTION 'Stamp preflight failed: rag_document_pages.ocr_metadata is missing; run reconcile_4h1.sql first';
    END IF;
    IF to_regclass('public.rag_chunk_embeddings') IS NULL
       OR to_regclass('public.rag_embedding_jobs') IS NULL THEN
        RAISE EXCEPTION 'Stamp preflight failed: embedding tables are missing; run reconcile_4h1.sql first';
    END IF;

    UPDATE alembic_version
    SET version_num = 'f31c8a6d2e40'
    WHERE version_num = '5d9f826a86d3';
    GET DIAGNOSTICS updated = ROW_COUNT;
    IF updated <> 1 THEN
        RAISE EXCEPTION 'Stamp failed: expected exactly one row updated, got %', updated;
    END IF;

    RAISE NOTICE 'Revision updated from % to f31c8a6d2e40', current_revision;
END $$;

COMMIT;
