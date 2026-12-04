from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import (
    CLINIC_SCHEMA,
    PROFESSIONAL_SCHEMA,
    SERVICE_SCHEMA,
    SPECIALTY_SCHEMA,
)
from medicitas_etl.metrics.etl_run import (
    EtlRunStore,
    OverlappingRunError,
    cleanup_incomplete_raw_batches,
)
from medicitas_etl.settings import PostgresSource
from medicitas_etl.warehouse.transform_load import build_warehouse_frames


class InMemoryEtlRunConn:
    """Minimal psycopg2-compatible in-memory stub for testing EtlRunStore state transitions."""

    def __init__(self, rows: dict[str, dict[str, Any]], raw_cuts: list[int] | None = None) -> None:
        self._rows = rows
        self._raw_cuts = raw_cuts or []

    def __enter__(self) -> InMemoryEtlRunConn:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def close(self) -> None:
        pass

    def cursor(self) -> Any:
        rows = self._rows
        raw_cuts = self._raw_cuts

        class Cursor:
            def __init__(self) -> None:
                self._result: list[tuple[Any, ...]] = []
                self.rowcount = 0
                self.description = []

            def __enter__(self) -> Cursor:
                return self

            def __exit__(self, *exc: Any) -> bool:
                return False

            def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
                s = " ".join(sql.split())
                self._result = []
                self.rowcount = 0
                if s.startswith("CREATE TABLE") or s.startswith("SELECT pg_advisory_xact_lock"):
                    return
                if "SET status = 'failed'" in s and "started_at < %s" in s:
                    now, _, stale_cutoff, run_id = params
                    for rid, r in rows.items():
                        if r["status"] == "running" and r["started_at"] < stale_cutoff and rid != run_id:
                            r["status"] = "failed"
                            r["finished_at"] = now
                            r["error_message"] = "Auto-recovered stale running lease"
                            self.rowcount += 1
                    return
                if "SELECT run_id, dag_id FROM public.etl_run WHERE status = 'running'" in s:
                    (run_id,) = params
                    for rid, r in rows.items():
                        if r["status"] == "running" and rid != run_id:
                            self._result = [(rid, r["dag_id"])]
                            return
                    return
                if s.startswith("SELECT GREATEST("):
                    cuts = [r["window_cut"] for r in rows.values() if r["status"] == "success" and r["window_cut"] is not None]
                    self._result = [(max(cuts + raw_cuts + [0]),)]
                    return
                if "SELECT attempt_number FROM public.etl_run WHERE run_id = %s" in s:
                    (run_id,) = params
                    if run_id in rows:
                        self._result = [(rows[run_id]["attempt_number"],)]
                    return
                if s.startswith("INSERT INTO public.etl_run"):
                    run_id, dag_id, mode, attempt, now, after_seq, d_start, d_end = params
                    rows[run_id] = {
                        "run_id": run_id, "dag_id": dag_id, "mode": mode, "batch_id": None,
                        "attempt_number": attempt, "status": "running", "started_at": now,
                        "finished_at": None, "duration_seconds": None, "window_after": after_seq,
                        "window_cut": None, "date_range_start": d_start, "date_range_end": d_end,
                        "rows_extracted": 0, "rows_loaded": 0, "error_message": None,
                    }
                    return
                if "SET attempt_number = %s" in s:
                    attempt, now, after_seq, d_start, d_end, run_id = params
                    r = rows[run_id]
                    r.update(
                        attempt_number=attempt, status="running", started_at=now,
                        finished_at=None, duration_seconds=None, window_after=after_seq,
                        date_range_start=d_start, date_range_end=d_end, error_message=None,
                    )
                    return
                if "SET status = 'success'" in s:
                    batch_id, now, _, w_after, w_cut, r_ext, r_load, run_id = params
                    if run_id in rows:
                        r = rows[run_id]
                        r.update(
                            status="success", batch_id=batch_id, finished_at=now,
                            duration_seconds=(now - r["started_at"]).total_seconds(),
                            window_after=w_after, window_cut=w_cut,
                            rows_extracted=r_ext, rows_loaded=r_load, error_message=None,
                        )
                        self._result = [(
                            r["run_id"], r["dag_id"], r["mode"], r["attempt_number"],
                            r["duration_seconds"], r["window_after"], r["window_cut"],
                            r["rows_extracted"], r["rows_loaded"],
                        )]
                    return
                if "SET status = 'failed'" in s and "error_message = %s" in s:
                    now, _, err, run_id = params
                    if run_id in rows:
                        r = rows[run_id]
                        r.update(status="failed", finished_at=now, error_message=err)
                    return

            def fetchone(self) -> Any:
                return self._result[0] if self._result else None

            def fetchall(self) -> list[Any]:
                return list(self._result)

        return Cursor()


def test_etl_run_prevents_overlap_and_recovers_after_failure(tmp_path: Path) -> None:
    db_rows: dict[str, dict[str, Any]] = {}
    now = [datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)]
    source = PostgresSource("db", "olap_meta", "olap_meta", "secret")
    store = EtlRunStore(source, connect=lambda _: InMemoryEtlRunConn(db_rows), clock=lambda: now[0])

    # Run 1 starts and completes up to change_seq=50
    p1 = store.prepare_run("run-1", "medicitas_olap_pipeline")
    assert p1.after_seq == 0 and p1.attempt_number == 1

    # Overlapping Run 2 is rejected while Run 1 is active
    with pytest.raises(OverlappingRunError):
        store.prepare_run("run-2", "medicitas_olap_backfill")

    now[0] += timedelta(seconds=12)
    c1 = store.complete_run("run-1", "0-50", window_after=0, window_cut=50, rows_extracted=50, rows_loaded=50)
    assert c1["status"] == "success" and c1["duration_seconds"] == 12.0

    # Run 2 starts at recovered checkpoint 50, fails, then retries with attempt_number=2
    now[0] += timedelta(minutes=1)
    p2 = store.prepare_run("run-2", "medicitas_olap_pipeline")
    assert p2.after_seq == 50 and p2.attempt_number == 1
    store.fail_run("run-2", "transient JDBC timeout")

    # Retry of run-2 increments attempt_number and keeps checkpoint=50
    now[0] += timedelta(minutes=1)
    p2_retry = store.prepare_run("run-2", "medicitas_olap_pipeline")
    assert p2_retry.after_seq == 50 and p2_retry.attempt_number == 2


def test_stale_running_lease_is_auto_recovered() -> None:
    db_rows: dict[str, dict[str, Any]] = {}
    now = [datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)]
    source = PostgresSource("db", "olap_meta", "olap_meta", "secret")
    store = EtlRunStore(
        source, connect=lambda _: InMemoryEtlRunConn(db_rows), clock=lambda: now[0], stale_after_minutes=30
    )

    store.prepare_run("crashed-run", "medicitas_olap_pipeline")
    # 31 minutes later, a new run auto-recovers the stale lease
    now[0] += timedelta(minutes=31)
    recovered = store.prepare_run("fresh-run", "medicitas_olap_pipeline")
    assert recovered.recovered_from_stale_runs == 1
    assert db_rows["crashed-run"]["status"] == "failed"


def test_cleanup_incomplete_raw_batches_removes_only_manifestless_dirs(tmp_path: Path) -> None:
    complete = tmp_path / "appointment" / "0000000000000000000-0000000000000000010"
    incomplete = tmp_path / "appointment" / "0000000000000000010-0000000000000000020"
    complete.mkdir(parents=True)
    incomplete.mkdir(parents=True)
    (complete / "manifest.json").write_text("{}", encoding="utf-8")

    removed = cleanup_incomplete_raw_batches(tmp_path)
    assert removed == ["appointment/0000000000000000010-0000000000000000020"]
    assert complete.is_dir()
    assert not incomplete.exists()


def test_transform_supports_date_range_filtering(spark) -> None:
    def _utc(y: int, m: int, d: int, h: int, mi: int = 0) -> datetime:
        return datetime(y, m, d, h, mi, tzinfo=timezone.utc)

    clinics = spark.createDataFrame([("c1", "D1", "C1", "UTC", True)], schema=CLINIC_SCHEMA)
    specs = spark.createDataFrame([("sp1", "General")], schema=SPECIALTY_SCHEMA)
    services = spark.createDataFrame([("c1", "sv1", "sp1", "Consult", 30, True)], schema=SERVICE_SCHEMA)
    profs = spark.createDataFrame([("c1", "p1", "Dr. A", True, ["sp1"])], schema=PROFESSIONAL_SCHEMA)
    appts = spark.createDataFrame(
        [
            ("c1", "a-nov", "p1", "sv1", "attended", _utc(2026, 11, 10, 10), _utc(2026, 11, 10, 10, 30), 30, None, _utc(2026, 11, 9, 10), _utc(2026, 11, 10, 10), _utc(2026, 11, 10, 10), 1, 1),
            ("c1", "a-dec", "p1", "sv1", "booked", _utc(2026, 12, 15, 10), _utc(2026, 12, 15, 10, 30), 30, None, _utc(2026, 12, 14, 10), _utc(2026, 12, 14, 10), _utc(2026, 12, 14, 10), 1, 2),
        ],
        schema=RAW_APPOINTMENT_SCHEMA,
    )

    frames = build_warehouse_frames(
        appts, clinics, specs, services, profs, batch_id="range-test",
        start_date="2026-12-01", end_date="2026-12-31",
    )
    ids = [r["appointment_id"] for r in frames["fact_appointment"].collect()]
    assert ids == ["a-dec"]


def test_the_checkpoint_follows_the_published_raw_batches_even_if_the_warehouse_load_failed() -> None:
    db_rows: dict[str, dict[str, Any]] = {}
    raw_cuts: list[int] = []
    now = [datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)]
    source = PostgresSource("db", "olap_meta", "olap_meta", "secret")
    store = EtlRunStore(source, connect=lambda _: InMemoryEtlRunConn(db_rows, raw_cuts), clock=lambda: now[0])

    store.prepare_run("run-1", "medicitas_olap_pipeline")
    raw_cuts.append(80)
    store.fail_run("run-1", "transform failed after extraction")

    now[0] += timedelta(minutes=1)
    assert store.prepare_run("run-2", "medicitas_olap_pipeline").after_seq == 80
