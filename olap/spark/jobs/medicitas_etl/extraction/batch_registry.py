from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from medicitas_etl.extraction.postgres_source import Connect, connect_postgres
from medicitas_etl.settings import PostgresSource

RAW_BATCH_DDL = """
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
"""


@dataclass(frozen=True)
class RegisteredBatch:
    batch_id: str
    window_after: int
    window_cut: int
    row_count: int


@dataclass(frozen=True)
class RunWindow:
    batch_id: str | None
    window_after: int
    window_cut: int
    rows_extracted: int


def summarize_run(batches: Sequence[RegisteredBatch], checkpoint: int) -> RunWindow:
    if not batches:
        return RunWindow(batch_id=None, window_after=checkpoint, window_cut=checkpoint, rows_extracted=0)
    ordered = sorted(batches, key=lambda batch: batch.window_cut)
    return RunWindow(
        batch_id=ordered[-1].batch_id,
        window_after=min(batch.window_after for batch in ordered),
        window_cut=ordered[-1].window_cut,
        rows_extracted=sum(batch.row_count for batch in ordered),
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RawBatchRegistry:
    def __init__(
        self,
        source: PostgresSource,
        dataset: str = "appointment",
        connect: Connect = connect_postgres,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._source = source
        self._dataset = dataset
        self._connect = connect
        self._clock = clock

    def ensure_table(self) -> None:
        self._execute(RAW_BATCH_DDL)

    def checkpoint(self) -> int:
        _, rows = self._query(
            "SELECT COALESCE(MAX(window_cut), 0) FROM public.raw_batch WHERE dataset = %s",
            (self._dataset,),
        )
        return int(rows[0][0])

    def register(self, manifest: dict[str, Any], run_id: str | None) -> None:
        window = manifest["window"]
        self._execute(
            """
            INSERT INTO public.raw_batch (dataset, batch_id, window_after, window_cut, row_count, extracted_at, run_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (dataset, batch_id) DO UPDATE SET run_id = EXCLUDED.run_id
            """,
            (
                self._dataset,
                manifest["batch_id"],
                int(window["after_change_seq"]),
                int(window["cut_change_seq"]),
                int(manifest["row_count"]),
                self._clock(),
                run_id,
            ),
        )

    def batches_for_run(self, run_id: str) -> list[RegisteredBatch]:
        _, rows = self._query(
            """
            SELECT batch_id, window_after, window_cut, row_count
            FROM public.raw_batch
            WHERE dataset = %s AND run_id = %s
            ORDER BY window_cut
            """,
            (self._dataset, run_id),
        )
        return [RegisteredBatch(row[0], int(row[1]), int(row[2]), int(row[3])) for row in rows]

    def pending(self) -> list[str]:
        _, rows = self._query(
            "SELECT batch_id FROM public.raw_batch WHERE dataset = %s AND applied_at IS NULL ORDER BY window_cut",
            (self._dataset,),
        )
        return [row[0] for row in rows]

    def mark_applied(self, run_id: str) -> int:
        return self._execute(
            """
            UPDATE public.raw_batch
            SET applied_at = %s, applied_run_id = %s
            WHERE dataset = %s AND applied_at IS NULL
            """,
            (self._clock(), run_id, self._dataset),
        )

    def fetch_all(self) -> list[dict[str, Any]]:
        columns, rows = self._query(
            """
            SELECT dataset, batch_id, window_after, window_cut, row_count,
                   extracted_at, run_id, applied_at, applied_run_id
            FROM public.raw_batch
            WHERE dataset = %s
            ORDER BY window_cut
            """,
            (self._dataset,),
        )
        return [dict(zip(columns, row)) for row in rows]

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        connection = self._connect(self._source)
        try:
            with connection:
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)
                    return cursor.rowcount
        finally:
            connection.close()

    def _query(self, sql: str, params: tuple[Any, ...]) -> tuple[list[str], list[tuple[Any, ...]]]:
        connection = self._connect(self._source)
        try:
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
                return [description[0] for description in cursor.description], cursor.fetchall()
        finally:
            connection.close()
