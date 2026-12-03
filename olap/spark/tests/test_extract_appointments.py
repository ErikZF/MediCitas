from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pyspark.sql import DataFrame, Row
from pyspark.sql.types import StringType, StructField, StructType

from medicitas_etl.extraction.appointment_schema import EXTRACTED_COLUMNS, RAW_APPOINTMENT_SCHEMA, SOURCE_TABLE
from medicitas_etl.extraction.extract_appointments import extract_appointments
from medicitas_etl.extraction.postgres_source import PostgresCutProvider
from medicitas_etl.extraction.raw_batch_writer import MANIFEST_NAME, RawBatchWriter
from medicitas_etl.extraction.window import ExtractionWindow
from medicitas_etl.settings import PostgresSource

FIXED_NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)

OLTP_SCHEMA = StructType([
    *RAW_APPOINTMENT_SCHEMA.fields,
    StructField("patient_id", StringType()),
    StructField("cancel_reason", StringType()),
])


class FixedCut:
    def __init__(self, cut: int) -> None:
        self.cut = cut

    def freeze_cut(self) -> int:
        return self.cut


class FakeOltp:
    def __init__(self, spark, rows: list[Row]) -> None:
        self._spark = spark
        self._rows = rows
        self.windows: list[ExtractionWindow] = []

    def read(self, window: ExtractionWindow) -> DataFrame:
        self.windows.append(window)
        rows = [row.asDict() for row in self._rows]
        return self._spark.createDataFrame(rows, OLTP_SCHEMA).where(f"change_seq > {window.after} AND change_seq <= {window.cut}")


def appointment(change_seq: int, version: int = 1, status: str = "booked") -> Row:
    return Row(
        clinic_id="019a0000-0000-7000-8000-00000000aa01", appointment_id=f"appt-{change_seq}",
        professional_id="prof-1", patient_id="patient-secret", service_id="service-30", status=status,
        starts_at=datetime(2027, 1, 4, 14, 0, tzinfo=timezone.utc), ends_at=datetime(2027, 1, 4, 14, 30, tzinfo=timezone.utc),
        duration_minutes=30, rescheduled_from_id=None, cancel_reason="free text",
        created_at=datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc),
        status_changed_at=datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc),
        updated_at=datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc), version=version, change_seq=change_seq,
    )


@pytest.fixture
def writer(tmp_path: Path) -> RawBatchWriter:
    return RawBatchWriter(tmp_path, dataset="appointment", source_table=SOURCE_TABLE, clock=lambda: FIXED_NOW)


def test_the_historical_load_writes_the_window_up_to_the_cut_with_its_manifest(spark, writer, tmp_path) -> None:
    oltp = FakeOltp(spark, [appointment(1), appointment(2), appointment(3, version=2, status="cancelled")])

    manifest = extract_appointments(after=0, cut=FixedCut(2), reader=oltp, writer=writer)

    assert oltp.windows == [ExtractionWindow(0, 2)]
    assert manifest["row_count"] == 2
    assert manifest["window"] == {"after_change_seq": 0, "cut_change_seq": 2}
    assert manifest["initial_load"] is True and manifest["status"] == "complete"
    assert manifest["extracted_at"] == FIXED_NOW.isoformat()

    batch = tmp_path / "appointment" / ExtractionWindow(0, 2).batch_id
    on_disk = json.loads((batch / MANIFEST_NAME).read_text())
    assert on_disk == manifest
    persisted = spark.read.parquet(str(batch / "data"))
    assert tuple(persisted.columns) == EXTRACTED_COLUMNS
    assert sorted(r.change_seq for r in persisted.collect()) == [1, 2]


def test_no_patient_data_reaches_the_raw_zone(spark, writer, tmp_path) -> None:
    extract_appointments(after=0, cut=FixedCut(1), reader=FakeOltp(spark, [appointment(1)]), writer=writer)
    files = list((tmp_path / "appointment").rglob("*"))
    persisted = spark.read.parquet(str(tmp_path / "appointment" / ExtractionWindow(0, 1).batch_id / "data"))
    assert "patient_id" not in persisted.columns and "cancel_reason" not in persisted.columns
    assert not any(b"patient-secret" in f.read_bytes() or b"free text" in f.read_bytes() for f in files if f.is_file())


def test_timestamps_are_stored_as_utc_instants(spark, writer, tmp_path) -> None:
    extract_appointments(after=0, cut=FixedCut(1), reader=FakeOltp(spark, [appointment(1)]), writer=writer)
    row = spark.read.parquet(str(tmp_path / "appointment" / ExtractionWindow(0, 1).batch_id / "data")).first()
    assert spark.conf.get("spark.sql.session.timeZone") == "UTC"
    assert row.starts_at == datetime(2027, 1, 4, 14, 0)


def test_extracting_the_same_window_again_replaces_the_batch(spark, writer, tmp_path) -> None:
    oltp = FakeOltp(spark, [appointment(1), appointment(2)])
    first = extract_appointments(after=0, cut=FixedCut(2), reader=oltp, writer=writer)
    second = extract_appointments(after=0, cut=FixedCut(2), reader=oltp, writer=writer)

    assert first == second
    batches = [p.name for p in (tmp_path / "appointment").iterdir()]
    assert batches == [ExtractionWindow(0, 2).batch_id]
    assert spark.read.parquet(str(tmp_path / "appointment" / batches[0] / "data")).count() == 2


def test_an_incremental_window_starts_after_the_checkpoint(spark, writer) -> None:
    oltp = FakeOltp(spark, [appointment(1), appointment(2), appointment(3, version=2, status="cancelled")])
    manifest = extract_appointments(after=2, cut=FixedCut(3), reader=oltp, writer=writer)
    assert manifest["row_count"] == 1 and manifest["initial_load"] is False


def test_nothing_is_read_or_written_when_nothing_changed(spark, writer, tmp_path) -> None:
    oltp = FakeOltp(spark, [appointment(1)])
    assert extract_appointments(after=5, cut=FixedCut(5), reader=oltp, writer=writer) is None
    assert oltp.windows == []
    assert not (tmp_path / "appointment").exists()


def test_a_failed_write_leaves_no_manifest_so_the_batch_is_not_ready(spark, tmp_path) -> None:
    class BrokenFrame:
        @property
        def write(self):
            raise OSError("disk full")

    writer = RawBatchWriter(tmp_path, dataset="appointment", source_table=SOURCE_TABLE)
    window = ExtractionWindow(0, 3)
    writer.batch_dir(window).mkdir(parents=True)
    (writer.batch_dir(window) / MANIFEST_NAME).write_text("{}")

    with pytest.raises(OSError):
        writer.write(BrokenFrame(), window)
    assert not (writer.batch_dir(window) / MANIFEST_NAME).exists()


class RecordingConnection:
    def __init__(self, cut: int) -> None:
        self.autocommit = False
        self.closed = False
        self.statements: list[tuple[bool, str]] = []
        self._cut = cut

    def cursor(self):
        connection = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql: str) -> None:
                connection.statements.append((connection.autocommit, sql))

            def fetchone(self):
                return (connection._cut,)

        return Cursor()

    def close(self) -> None:
        self.closed = True


def test_the_cut_runs_alone_in_autocommit_so_the_write_pause_ends_with_it() -> None:
    connection = RecordingConnection(cut=42)
    source = PostgresSource("db", "appointments_db", "olap_reader", "secret")
    assert PostgresCutProvider(source, connect=lambda _: connection).freeze_cut() == 42
    assert connection.statements == [(True, "SELECT public.etl_freeze_cut()")]
    assert connection.closed
