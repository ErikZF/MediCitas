from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from medicitas_etl.extraction.batch_registry import RawBatchRegistry, RegisteredBatch, RunWindow, summarize_run
from medicitas_etl.extraction.window import ExtractionWindow
from medicitas_etl.settings import PostgresSource

SOURCE = PostgresSource("db_olap_meta", "olap_meta", "olap_meta", "secret")


class InMemoryRawBatchConn:
    def __init__(self, table: dict[tuple[str, str], dict[str, Any]]) -> None:
        self._table = table

    def __enter__(self) -> InMemoryRawBatchConn:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def close(self) -> None:
        pass

    def cursor(self) -> Any:
        table = self._table

        class Cursor:
            def __init__(self) -> None:
                self.description: list[tuple[str]] = []
                self.rowcount = 0
                self._rows: list[tuple[Any, ...]] = []

            def __enter__(self) -> Cursor:
                return self

            def __exit__(self, *exc: Any) -> bool:
                return False

            def _answer(self, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
                self.description = [(name,) for name in columns]
                self._rows = rows

            def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
                s = " ".join(sql.split())
                if s.startswith("CREATE TABLE"):
                    return
                if s.startswith("SELECT COALESCE(MAX(window_cut), 0)"):
                    (dataset,) = params
                    cuts = [r["window_cut"] for (d, _), r in table.items() if d == dataset]
                    self._answer(["coalesce"], [(max(cuts, default=0),)])
                    return
                if s.startswith("INSERT INTO public.raw_batch"):
                    dataset, batch_id, after, cut, rows, extracted_at, run_id = params
                    key = (dataset, batch_id)
                    if key in table:
                        table[key]["run_id"] = run_id
                    else:
                        table[key] = dict(dataset=dataset, batch_id=batch_id, window_after=after, window_cut=cut,
                                          row_count=rows, extracted_at=extracted_at, run_id=run_id,
                                          applied_at=None, applied_run_id=None)
                    self.rowcount = 1
                    return
                if s.startswith("SELECT batch_id, window_after, window_cut, row_count"):
                    dataset, run_id = params
                    found = sorted((r for (d, _), r in table.items() if d == dataset and r["run_id"] == run_id),
                                   key=lambda r: r["window_cut"])
                    self._answer(["batch_id", "window_after", "window_cut", "row_count"],
                                 [(r["batch_id"], r["window_after"], r["window_cut"], r["row_count"]) for r in found])
                    return
                if s.startswith("SELECT batch_id FROM public.raw_batch WHERE dataset = %s AND applied_at IS NULL"):
                    (dataset,) = params
                    found = sorted((r for (d, _), r in table.items() if d == dataset and r["applied_at"] is None),
                                   key=lambda r: r["window_cut"])
                    self._answer(["batch_id"], [(r["batch_id"],) for r in found])
                    return
                if s.startswith("UPDATE public.raw_batch SET applied_at"):
                    applied_at, run_id, dataset = params
                    pending = [r for (d, _), r in table.items() if d == dataset and r["applied_at"] is None]
                    for r in pending:
                        r.update(applied_at=applied_at, applied_run_id=run_id)
                    self.rowcount = len(pending)
                    return
                if s.startswith("SELECT dataset, batch_id"):
                    (dataset,) = params
                    columns = ["dataset", "batch_id", "window_after", "window_cut", "row_count",
                               "extracted_at", "run_id", "applied_at", "applied_run_id"]
                    found = sorted((r for (d, _), r in table.items() if d == dataset), key=lambda r: r["window_cut"])
                    self._answer(columns, [tuple(r[c] for c in columns) for r in found])
                    return
                raise AssertionError(f"unexpected SQL: {s}")

            def fetchone(self) -> Any:
                return self._rows[0] if self._rows else None

            def fetchall(self) -> list[tuple[Any, ...]]:
                return list(self._rows)

        return Cursor()


def manifest(after: int, cut: int, rows: int) -> dict[str, Any]:
    return {
        "batch_id": ExtractionWindow(after, cut).batch_id,
        "window": {"after_change_seq": after, "cut_change_seq": cut},
        "row_count": rows,
    }


def make_registry(table: dict, clock=lambda: datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)) -> RawBatchRegistry:
    return RawBatchRegistry(SOURCE, connect=lambda _: InMemoryRawBatchConn(table), clock=clock)


def test_the_checkpoint_is_the_last_registered_cut() -> None:
    registry = make_registry({})
    assert registry.checkpoint() == 0
    registry.register(manifest(0, 100, 100), "run-1")
    registry.register(manifest(100, 130, 12), "run-2")
    assert registry.checkpoint() == 130


def test_registering_the_same_batch_twice_keeps_one_row_owned_by_the_last_run() -> None:
    table: dict = {}
    registry = make_registry(table)
    registry.register(manifest(0, 100, 100), "run-1")
    registry.register(manifest(0, 100, 100), "backfill-1")
    assert len(table) == 1
    assert [b.batch_id for b in registry.batches_for_run("backfill-1")] == [ExtractionWindow(0, 100).batch_id]
    assert registry.batches_for_run("run-1") == []


def test_extraction_and_warehouse_application_are_tracked_separately() -> None:
    now = [datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)]
    table: dict = {}
    registry = make_registry(table, clock=lambda: now[0])
    registry.register(manifest(0, 100, 100), "run-1")
    registry.register(manifest(100, 130, 12), "run-2")

    assert registry.checkpoint() == 130
    assert all(row["applied_at"] is None for row in registry.fetch_all())

    now[0] += timedelta(minutes=2)
    assert registry.mark_applied("run-2") == 2
    assert registry.mark_applied("run-3") == 0
    assert {row["applied_run_id"] for row in registry.fetch_all()} == {"run-2"}


def test_a_run_summary_spans_its_batches() -> None:
    batches = [RegisteredBatch("b-2", 100, 130, 12), RegisteredBatch("b-1", 0, 100, 100)]
    assert summarize_run(batches, checkpoint=130) == RunWindow("b-2", 0, 130, 112)


def test_a_run_that_extracted_nothing_reports_an_empty_window_at_the_checkpoint() -> None:
    assert summarize_run([], checkpoint=130) == RunWindow(None, 130, 130, 0)


def test_pending_lists_the_batches_the_warehouse_has_not_applied_in_window_order() -> None:
    registry = make_registry({})
    registry.register(manifest(100, 130, 12), "run-2")
    registry.register(manifest(0, 100, 100), "run-1")
    assert registry.pending() == [ExtractionWindow(0, 100).batch_id, ExtractionWindow(100, 130).batch_id]
    registry.mark_applied("run-2")
    assert registry.pending() == []
