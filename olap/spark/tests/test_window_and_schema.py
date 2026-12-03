from __future__ import annotations

import pytest
from pyspark.sql import Row
from pyspark.sql.types import IntegerType, LongType, TimestampType

from medicitas_etl.extraction.appointment_schema import EXTRACTED_COLUMNS, conform, window_query
from medicitas_etl.extraction.window import ExtractionWindow
from medicitas_etl.settings import PostgresSource


@pytest.mark.parametrize(("after", "cut"), [(-1, 5), (6, 5)])
def test_a_window_cannot_start_below_zero_or_end_before_its_checkpoint(after: int, cut: int) -> None:
    with pytest.raises(ValueError):
        ExtractionWindow(after=after, cut=cut)


def test_batch_ids_are_deterministic_and_sort_like_the_windows() -> None:
    windows = [ExtractionWindow(0, 9), ExtractionWindow(9, 10), ExtractionWindow(10, 123)]
    ids = [w.batch_id for w in windows]
    assert ids == sorted(ids)
    assert ExtractionWindow(9, 10).batch_id == ExtractionWindow(9, 10).batch_id


def test_the_query_reads_only_the_window_and_only_the_contract_columns() -> None:
    sql = window_query(ExtractionWindow(after=10, cut=25))
    assert "change_seq > 10 AND change_seq <= 25" in sql
    for excluded in ("patient_id", "cancel_reason", "cancelled_by", "created_by", "status_changed_by", "*"):
        assert excluded not in sql


def test_conform_keeps_contract_columns_in_order_with_their_types(spark) -> None:
    source = spark.createDataFrame([Row(
        patient_id="must-not-leave", version=3, change_seq=7, clinic_id="c", appointment_id="a",
        professional_id="p", service_id="s", status="booked", starts_at="2027-01-04 14:00:00",
        ends_at="2027-01-04 14:30:00", duration_minutes=30, rescheduled_from_id="previous",
        created_at="2027-01-01 10:00:00", status_changed_at="2027-01-01 10:00:00", updated_at="2027-01-01 10:00:00",
    )])
    conformed = conform(source)
    assert tuple(conformed.columns) == EXTRACTED_COLUMNS
    types = {f.name: f.dataType for f in conformed.schema.fields}
    assert types["starts_at"] == TimestampType()
    assert types["duration_minutes"] == IntegerType()
    assert types["version"] == LongType() and types["change_seq"] == LongType()


def test_conform_fails_when_the_source_lost_a_column(spark) -> None:
    source = spark.createDataFrame([Row(clinic_id="c", appointment_id="a")])
    with pytest.raises(ValueError, match="missing contract columns"):
        conform(source)


def test_settings_require_the_reader_credentials_and_hide_the_password() -> None:
    env = {"OLTP_APPOINTMENTS_HOST": "db_appointments", "OLTP_APPOINTMENTS_DB": "appointments_db",
           "OLTP_READER_USER": "olap_reader", "OLTP_READER_PASSWORD": "secret"}
    source = PostgresSource.appointments_from_env(env)
    assert source.jdbc_url == "jdbc:postgresql://db_appointments:5432/appointments_db"
    assert "secret" not in repr(source)
    with pytest.raises(RuntimeError, match="OLTP_READER_PASSWORD"):
        PostgresSource.appointments_from_env({**env, "OLTP_READER_PASSWORD": ""})
