-- Step 4H.1 hardened reconciliation for the development database.
-- Idempotent and additive: no table or row is dropped.
-- DO NOT EXECUTE against medicine_finder without the owner's explicit approval
-- and a verified backup.
--
-- Behaviour:
--   * Runs as one transaction; any RAISE EXCEPTION aborts everything and the
--     connection close rolls the transaction back (psql exits because of
--     ON_ERROR_STOP).
--   * Preflight requires the exact recorded revision 5d9f826a86d3, the expected
--     legacy tables/columns and an empty chunk table before the varchar->jsonb
--     conversion.
--   * Re-running before the separate stamp script is idempotent.
--   * Re-running after the stamp aborts safely in preflight (revision already
--     f31c8a6d2e40); restore the backup to run it again intentionally.
--   * The alembic_version update is NOT part of this file; see
--     reconcile_4h1_stamp.sql.

\set ON_ERROR_STOP on

BEGIN;

-- =========================================================== preflight ====
DO $$
DECLARE
    current_revision text;
    revision_rows integer;
    chunk_rows bigint;
    hierarchy_type text;
BEGIN
    IF to_regclass('public.alembic_version') IS NULL THEN
        RAISE EXCEPTION 'Preflight failed: alembic_version table is missing';
    END IF;
    SELECT count(*) INTO revision_rows FROM alembic_version;
    IF revision_rows <> 1 THEN
        RAISE EXCEPTION 'Preflight failed: expected exactly one alembic_version row, found %',
            revision_rows;
    END IF;
    SELECT version_num INTO current_revision FROM alembic_version;
    IF current_revision IS DISTINCT FROM '5d9f826a86d3' THEN
        RAISE EXCEPTION 'Preflight failed: expected Alembic revision 5d9f826a86d3, found %',
            current_revision;
    END IF;

    IF to_regclass('public.rag_documents') IS NULL
       OR to_regclass('public.rag_document_pages') IS NULL
       OR to_regclass('public.rag_document_chunks') IS NULL
       OR to_regclass('public.rag_document_reviews') IS NULL
       OR to_regclass('public.rag_document_medicine_links') IS NULL
       OR to_regclass('public.medicines') IS NULL THEN
        RAISE EXCEPTION 'Preflight failed: one or more required tables are missing';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='public' AND table_name='rag_document_pages'
                     AND column_name='extracted_text')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_pages'
                        AND column_name='ocr_required')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_pages'
                        AND column_name='page_number')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_pages'
                        AND column_name='document_id') THEN
        RAISE EXCEPTION 'Preflight failed: expected rag_document_pages legacy columns are missing';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='public' AND table_name='rag_document_chunks'
                     AND column_name='document_id')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_chunks'
                        AND column_name='chunk_index')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_chunks'
                        AND column_name='is_active')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_chunks'
                        AND column_name='page_id')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_chunks'
                        AND column_name='page_number')
       OR NOT EXISTS (SELECT 1 FROM information_schema.columns
                      WHERE table_schema='public' AND table_name='rag_document_chunks'
                        AND column_name='section_hierarchy') THEN
        RAISE EXCEPTION 'Preflight failed: expected rag_document_chunks legacy columns are missing';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema='public' AND table_name='rag_document_chunks'
                     AND column_name='character_count')
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_schema='public' AND table_name='rag_document_chunks'
                         AND column_name='char_count') THEN
        RAISE EXCEPTION 'Preflight failed: neither character_count nor char_count exists';
    END IF;

    SELECT data_type INTO hierarchy_type
    FROM information_schema.columns
    WHERE table_schema='public' AND table_name='rag_document_chunks'
      AND column_name='section_hierarchy';
    IF hierarchy_type = 'character varying' THEN
        SELECT count(*) INTO chunk_rows FROM rag_document_chunks;
        IF chunk_rows <> 0 THEN
            RAISE EXCEPTION 'Preflight failed: rag_document_chunks must be empty before the varchar->jsonb conversion; found % rows',
                chunk_rows;
        END IF;
    ELSIF hierarchy_type IS DISTINCT FROM 'jsonb' THEN
        RAISE EXCEPTION 'Preflight failed: unexpected section_hierarchy type %',
            hierarchy_type;
    END IF;

    RAISE NOTICE 'Preflight passed for revision %', current_revision;
END $$;

-- ========================================== page normalization and OCR ====
ALTER TABLE rag_document_pages
    ADD COLUMN IF NOT EXISTS normalization_metadata jsonb,
    ADD COLUMN IF NOT EXISTS ocr_status character varying(30) NOT NULL DEFAULT 'not_required',
    ADD COLUMN IF NOT EXISTS ocr_engine character varying(50),
    ADD COLUMN IF NOT EXISTS ocr_engine_version character varying(50),
    ADD COLUMN IF NOT EXISTS ocr_confidence double precision,
    ADD COLUMN IF NOT EXISTS ocr_language character varying(20),
    ADD COLUMN IF NOT EXISTS ocr_processed_at timestamp with time zone,
    ADD COLUMN IF NOT EXISTS ocr_metadata jsonb,
    ADD COLUMN IF NOT EXISTS ocr_version integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS ocr_review_status character varying(30) NOT NULL DEFAULT 'not_required',
    ADD COLUMN IF NOT EXISTS ocr_reviewed_by character varying(255),
    ADD COLUMN IF NOT EXISTS ocr_reviewed_at timestamp with time zone,
    ADD COLUMN IF NOT EXISTS ocr_review_notes text,
    ADD COLUMN IF NOT EXISTS corrected_text text;

CREATE INDEX IF NOT EXISTS ix_rag_document_pages_document_ocr_status
    ON rag_document_pages (document_id, ocr_status);

UPDATE rag_document_pages
SET ocr_status = 'pending'
WHERE ocr_required AND ocr_status = 'not_required';

-- ================================================= chunk provenance =====
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='rag_document_chunks'
                 AND column_name='character_count')
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_schema='public' AND table_name='rag_document_chunks'
                         AND column_name='char_count') THEN
        EXECUTE 'ALTER TABLE rag_document_chunks RENAME COLUMN character_count TO char_count';
    END IF;
END $$;

ALTER TABLE rag_document_chunks
    ADD COLUMN IF NOT EXISTS page_references jsonb,
    ADD COLUMN IF NOT EXISTS superseded_at timestamp with time zone;

UPDATE rag_document_chunks
SET page_references = jsonb_build_array(
    jsonb_build_object('page_id', page_id::text, 'page_number', page_number)
)
WHERE page_references IS NULL AND page_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_rag_document_chunks_active_index
    ON rag_document_chunks (document_id, chunk_index)
    WHERE is_active;

-- ================================== align remaining types/nullability ====
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='rag_document_chunks'
                 AND column_name='char_count' AND is_nullable='NO') THEN
        EXECUTE 'ALTER TABLE rag_document_chunks ALTER COLUMN char_count DROP NOT NULL';
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='rag_document_chunks'
                 AND column_name='char_count' AND column_default IS NOT NULL) THEN
        EXECUTE 'ALTER TABLE rag_document_chunks ALTER COLUMN char_count DROP DEFAULT';
    END IF;
END $$;

-- The chunk table was asserted empty above; re-check at conversion time.
DO $$
DECLARE
    hierarchy_type text;
    chunk_rows bigint;
BEGIN
    SELECT data_type INTO hierarchy_type
    FROM information_schema.columns
    WHERE table_schema='public' AND table_name='rag_document_chunks'
      AND column_name='section_hierarchy';
    IF hierarchy_type = 'character varying' THEN
        SELECT count(*) INTO chunk_rows FROM rag_document_chunks;
        IF chunk_rows <> 0 THEN
            RAISE EXCEPTION 'Aborting: rag_document_chunks is not empty (% rows)', chunk_rows;
        END IF;
        EXECUTE 'ALTER TABLE rag_document_chunks ALTER COLUMN section_hierarchy TYPE jsonb USING section_hierarchy::jsonb';
    END IF;
END $$;

DO $$
DECLARE
    version_length integer;
BEGIN
    SELECT character_maximum_length INTO version_length
    FROM information_schema.columns
    WHERE table_schema='public' AND table_name='rag_document_pages'
      AND column_name='normalization_version';
    IF version_length IS NOT NULL AND version_length < 50 THEN
        EXECUTE 'ALTER TABLE rag_document_pages ALTER COLUMN normalization_version TYPE character varying(50)';
    END IF;
END $$;

-- ========================================== embeddings and jobs (4F) ======
CREATE TABLE IF NOT EXISTS rag_chunk_embeddings (
    id uuid NOT NULL,
    chunk_id uuid NOT NULL,
    document_id uuid NOT NULL,
    model_name character varying(255) NOT NULL,
    model_version character varying(100) NOT NULL,
    dimension integer NOT NULL,
    embedding jsonb NOT NULL,
    input_hash character varying(64) NOT NULL,
    chunk_version integer NOT NULL,
    generation_fingerprint character varying(64),
    content_hash character varying(64) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    superseded_at timestamp with time zone,
    CONSTRAINT rag_chunk_embeddings_pkey PRIMARY KEY (id),
    CONSTRAINT rag_chunk_embeddings_chunk_id_fkey FOREIGN KEY (chunk_id)
        REFERENCES rag_document_chunks (id) ON DELETE CASCADE,
    CONSTRAINT rag_chunk_embeddings_document_id_fkey FOREIGN KEY (document_id)
        REFERENCES rag_documents (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_rag_chunk_embeddings_chunk_id
    ON rag_chunk_embeddings (chunk_id);
CREATE INDEX IF NOT EXISTS ix_rag_chunk_embeddings_document_id
    ON rag_chunk_embeddings (document_id);
CREATE INDEX IF NOT EXISTS ix_rag_chunk_embeddings_document_active
    ON rag_chunk_embeddings (document_id, is_active);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rag_chunk_embeddings_active
    ON rag_chunk_embeddings (chunk_id, model_name, model_version)
    WHERE is_active;

CREATE TABLE IF NOT EXISTS rag_embedding_jobs (
    id uuid NOT NULL,
    document_id uuid NOT NULL,
    status character varying(30) NOT NULL,
    model_name character varying(255),
    model_version character varying(100),
    dimension integer,
    chunks_total integer DEFAULT '0' NOT NULL,
    chunks_embedded integer DEFAULT '0' NOT NULL,
    chunks_skipped integer DEFAULT '0' NOT NULL,
    chunks_failed integer DEFAULT '0' NOT NULL,
    error text,
    actor_identifier character varying(255),
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    finished_at timestamp with time zone,
    CONSTRAINT rag_embedding_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT rag_embedding_jobs_document_id_fkey FOREIGN KEY (document_id)
        REFERENCES rag_documents (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_rag_embedding_jobs_document_id
    ON rag_embedding_jobs (document_id);
CREATE INDEX IF NOT EXISTS ix_rag_embedding_jobs_document_started
    ON rag_embedding_jobs (document_id, started_at);

COMMIT;
