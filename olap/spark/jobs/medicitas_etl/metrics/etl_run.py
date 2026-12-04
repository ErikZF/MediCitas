from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg2
from pyspark.sql import SparkSession
from pyspark.sql.types import (
    DoubleType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

from medicitas_etl.extraction.batch_registry import RAW_BATCH_DDL
from medicitas_etl.settings import PostgresSource

ETL_RUN_DDL = """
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
CREATE INDEX IF NOT EXISTS idx_etl_run_status_started ON public.etl_run (status, started_at DESC);
"""

ETL_RUN_SPARK_SCHEMA = StructType([
    StructField("run_id", StringType()),
    StructField("dag_id", StringType()),
    StructField("mode", StringType()),
    StructField("batch_id", StringType()),
    StructField("attempt_number", IntegerType()),
    StructField("status", StringType()),
    StructField("started_at", TimestampType()),
    StructField("finished_at", TimestampType()),
    StructField("duration_seconds", DoubleType()),
    StructField("window_after", LongType()),
    StructField("window_cut", LongType()),
    StructField("date_range_start", StringType()),
    StructField("date_range_end", StringType()),
    StructField("rows_extracted", LongType()),
    StructField("rows_loaded", LongType()),
    StructField("error_message", StringType()),
])


class OverlappingRunError(RuntimeError):
    """Raised when another active ETL run is already holding the warehouse write lease."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _connect_pg(source: PostgresSource) -> Any:
    return psycopg2.connect(
        host=source.host,
        port=source.port,
        dbname=source.database,
        user=source.user,
        password=source.password,
    )


def cleanup_incomplete_raw_batches(raw_root: str | Path) -> list[str]:
    """Remove raw batch directories that lack manifest.json (left behind by crashed attempts)."""
    removed: list[str] = []
    root = Path(raw_root)
    for dataset in ("appointment", "dimensions"):
        ds_dir = root / dataset
        if not ds_dir.is_dir():
            continue
        for entry in sorted(ds_dir.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and not (entry / "manifest.json").is_file():
                shutil.rmtree(entry, ignore_errors=True)
                removed.append(f"{dataset}/{entry.name}")
    return removed


@dataclass(frozen=True)
class PreparedRun:
    run_id: str
    dag_id: str
    mode: str
    attempt_number: int
    after_seq: int
    date_range_start: str | None
    date_range_end: str | None
    recovered_from_stale_runs: int
    cleaned_incomplete_batches: list[str]


class EtlRunStore:
    """ACID metadata store for etl_run metrics, non-overlapping leases, and automatic recovery."""

    def __init__(
        self,
        source: PostgresSource,
        connect: Callable[[PostgresSource], Any] = _connect_pg,
        clock: Callable[[], datetime] = _utc_now,
        stale_after_minutes: int = 30,
    ) -> None:
        self._source = source
        self._connect = connect
        self._clock = clock
        self._stale_after = timedelta(minutes=stale_after_minutes)

    def ensure_table(self) -> None:
        conn = self._connect(self._source)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(ETL_RUN_DDL)
                    cur.execute(RAW_BATCH_DDL)
        finally:
            conn.close()

    def prepare_run(
        self,
        run_id: str,
        dag_id: str,
        mode: str = "incremental",
        explicit_after_seq: int | None = None,
        date_range_start: str | None = None,
        date_range_end: str | None = None,
        raw_root: str | Path | None = None,
    ) -> PreparedRun:
        self.ensure_table()
        now = self._clock()
        stale_cutoff = now - self._stale_after

        conn = self._connect(self._source)
        try:
            with conn:
                with conn.cursor() as cur:
                    # Serialize lease acquisition across all DAGs (pipeline + backfill)
                    cur.execute("SELECT pg_advisory_xact_lock(74202601)")

                    # 1. Automatically recover stale/crashed 'running' runs older than lease TTL
                    cur.execute(
                        """
                        UPDATE public.etl_run
                        SET status = 'failed',
                            finished_at = %s,
                            duration_seconds = EXTRACT(EPOCH FROM (%s - started_at)),
                            error_message = COALESCE(error_message, 'Auto-recovered stale running lease')
                        WHERE status = 'running' AND started_at < %s AND run_id <> %s
                        """,
                        (now, now, stale_cutoff, run_id),
                    )
                    recovered_stale = cur.rowcount

                    # 2. Reject overlapping active runs (different run_id still running)
                    cur.execute(
                        "SELECT run_id, dag_id FROM public.etl_run WHERE status = 'running' AND run_id <> %s LIMIT 1",
                        (run_id,),
                    )
                    active = cur.fetchone()
                    if active is not None:
                        raise OverlappingRunError(
                            f"Another ETL run is already active: run_id={active[0]} dag_id={active[1]}"
                        )

                    # 3. Determine recovery checkpoint (last published raw batch, see raw_batch)
                    if explicit_after_seq is not None:
                        after_seq = int(explicit_after_seq)
                    else:
                        cur.execute(
                            """
                            SELECT GREATEST(
                                COALESCE((SELECT MAX(window_cut) FROM public.raw_batch WHERE dataset = 'appointment'), 0),
                                COALESCE((SELECT MAX(window_cut) FROM public.etl_run WHERE status = 'success'), 0)
                            )
                            """
                        )
                        after_seq = int(cur.fetchone()[0])

                    # 4. Upsert this run_id (increment attempt_number on Airflow retry)
                    cur.execute("SELECT attempt_number FROM public.etl_run WHERE run_id = %s", (run_id,))
                    existing = cur.fetchone()
                    if existing is None:
                        attempt_number = 1
                        cur.execute(
                            """
                            INSERT INTO public.etl_run (
                                run_id, dag_id, mode, attempt_number, status, started_at,
                                window_after, date_range_start, date_range_end
                            ) VALUES (%s, %s, %s, %s, 'running', %s, %s, %s, %s)
                            """,
                            (run_id, dag_id, mode, attempt_number, now, after_seq, date_range_start, date_range_end),
                        )
                    else:
                        attempt_number = int(existing[0]) + 1
                        cur.execute(
                            """
                            UPDATE public.etl_run
                            SET attempt_number = %s,
                                status = 'running',
                                started_at = %s,
                                finished_at = NULL,
                                duration_seconds = NULL,
                                window_after = %s,
                                date_range_start = %s,
                                date_range_end = %s,
                                error_message = NULL
                            WHERE run_id = %s
                            """,
                            (attempt_number, now, after_seq, date_range_start, date_range_end, run_id),
                        )
        finally:
            conn.close()

        cleaned = cleanup_incomplete_raw_batches(raw_root) if raw_root else []
        return PreparedRun(
            run_id=run_id,
            dag_id=dag_id,
            mode=mode,
            attempt_number=attempt_number,
            after_seq=after_seq,
            date_range_start=date_range_start,
            date_range_end=date_range_end,
            recovered_from_stale_runs=recovered_stale,
            cleaned_incomplete_batches=cleaned,
        )

    def complete_run(
        self,
        run_id: str,
        batch_id: str | None,
        window_after: int,
        window_cut: int,
        rows_extracted: int,
        rows_loaded: int,
    ) -> dict[str, Any]:
        now = self._clock()
        conn = self._connect(self._source)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE public.etl_run
                        SET status = 'success',
                            batch_id = %s,
                            finished_at = %s,
                            duration_seconds = GREATEST(0.0, EXTRACT(EPOCH FROM (%s - started_at))),
                            window_after = %s,
                            window_cut = %s,
                            rows_extracted = %s,
                            rows_loaded = %s,
                            error_message = NULL
                        WHERE run_id = %s
                        RETURNING run_id, dag_id, mode, attempt_number, duration_seconds, window_after, window_cut, rows_extracted, rows_loaded
                        """,
                        (batch_id, now, now, window_after, window_cut, rows_extracted, rows_loaded, run_id),
                    )
                    row = cur.fetchone()
                    if row is None:
                        raise KeyError(f"etl_run not found for run_id={run_id}")
                    return {
                        "run_id": row[0],
                        "dag_id": row[1],
                        "mode": row[2],
                        "attempt_number": row[3],
                        "status": "success",
                        "duration_seconds": float(row[4] or 0.0),
                        "window_after": row[5],
                        "window_cut": row[6],
                        "rows_extracted": row[7],
                        "rows_loaded": row[8],
                    }
        finally:
            conn.close()

    def fail_run(self, run_id: str, error_message: str) -> None:
        self.ensure_table()
        now = self._clock()
        conn = self._connect(self._source)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE public.etl_run
                        SET status = 'failed',
                            finished_at = %s,
                            duration_seconds = GREATEST(0.0, EXTRACT(EPOCH FROM (%s - started_at))),
                            error_message = %s
                        WHERE run_id = %s
                        """,
                        (now, now, error_message[:1000], run_id),
                    )
        finally:
            conn.close()

    def fetch_all(self) -> list[dict[str, Any]]:
        self.ensure_table()
        conn = self._connect(self._source)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT run_id, dag_id, mode, batch_id, attempt_number, status,
                           started_at, finished_at, duration_seconds,
                           window_after, window_cut, date_range_start, date_range_end,
                           rows_extracted, rows_loaded, error_message
                    FROM public.etl_run
                    ORDER BY started_at DESC
                    """
                )
                cols = [desc[0] for desc in cur.description]
                return [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            conn.close()


def sync_etl_run_to_warehouse(spark: SparkSession, rows: list[dict[str, Any]]) -> int:
    """Mirror etl_run metadata rows into wh.etl_run Parquet table for Spark SQL / Superset."""
    if not rows:
        return 0
    frame = spark.createDataFrame(rows, schema=ETL_RUN_SPARK_SCHEMA)
    target_cols = spark.table("wh.etl_run").columns
    frame.select(*target_cols).write.mode("overwrite").insertInto("wh.etl_run")
    return len(rows)
