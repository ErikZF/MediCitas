-- Metadata databases for the OLAP stack (strictly metadata, no OLTP or warehouse data).
-- Executed automatically by the PostgreSQL entrypoint on first initialization.

-- Keep the Hive 3 catalog separate from any existing Hive 4 schema.
SELECT 'CREATE DATABASE metastore_spark35'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'metastore_spark35')\gexec

SELECT 'CREATE DATABASE airflow'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'airflow')\gexec

SELECT 'CREATE DATABASE superset'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'superset')\gexec

-- Pipeline run metrics, automatic recovery checkpoint, and non-overlapping execution lease
CREATE TABLE IF NOT EXISTS public.etl_run (
    run_id           TEXT PRIMARY KEY,
    dag_id           TEXT NOT NULL,
    mode             TEXT NOT NULL DEFAULT 'incremental',
    batch_id         TEXT,
    attempt_number   INT NOT NULL DEFAULT 1,
    status           TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    started_at       TIMESTAMPTZ NOT NULL,
    finished_at      TIMESTAMPTZ,
    duration_seconds DOUBLE PRECISION,
    window_after     BIGINT,
    window_cut       BIGINT,
    date_range_start TEXT,
    date_range_end   TEXT,
    rows_extracted   BIGINT NOT NULL DEFAULT 0,
    rows_loaded      BIGINT NOT NULL DEFAULT 0,
    error_message    TEXT
);

CREATE INDEX IF NOT EXISTS idx_etl_run_status_started
    ON public.etl_run (status, started_at DESC);

CREATE TABLE IF NOT EXISTS public.raw_batch (
    dataset        TEXT NOT NULL,
    batch_id       TEXT NOT NULL,
    window_after   BIGINT NOT NULL,
    window_cut     BIGINT NOT NULL,
    row_count      BIGINT NOT NULL,
    extracted_at   TIMESTAMPTZ NOT NULL,
    run_id         TEXT,
    applied_at     TIMESTAMPTZ,
    applied_run_id TEXT,
    PRIMARY KEY (dataset, batch_id),
    CHECK (window_after < window_cut)
);
