from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import CLINIC_SCHEMA, PROFESSIONAL_SCD2_SCHEMA, SERVICE_SCHEMA, SPECIALTY_SCHEMA
from medicitas_etl.warehouse.transform_load import build_warehouse_frames

STARTS = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
CREATED = STARTS - timedelta(days=1)


def appointment(appointment_id: str, **overrides):
    row = dict(
        clinic_id="c1", appointment_id=appointment_id, professional_id="p1", service_id="sv1",
        status="booked", starts_at=STARTS, ends_at=STARTS + timedelta(minutes=30), duration_minutes=30,
        rescheduled_from_id=None, created_at=CREATED, status_changed_at=CREATED, updated_at=CREATED,
        version=1, change_seq=1,
    )
    row.update(overrides)
    return tuple(row[field.name] for field in RAW_APPOINTMENT_SCHEMA.fields)


def build(spark, rows):
    return build_warehouse_frames(
        appointments_raw=spark.createDataFrame(rows, schema=RAW_APPOINTMENT_SCHEMA),
        clinics_raw=spark.createDataFrame([("c1", "C1", "Clinic", "UTC", True)], schema=CLINIC_SCHEMA),
        specialties_raw=spark.createDataFrame([("sp1", "General")], schema=SPECIALTY_SCHEMA),
        services_raw=spark.createDataFrame([("c1", "sv1", "sp1", "Consult", 30, True)], schema=SERVICE_SCHEMA),
        professionals_raw=spark.createDataFrame(
            [("c1", "p1", "Dr. A", True, ["sp1"], datetime(2026, 1, 1, tzinfo=timezone.utc), None)],
            schema=PROFESSIONAL_SCD2_SCHEMA,
        ),
        batch_id="batch-1",
    )


def quarantined(frames):
    return {r.appointment_id: r.reason for r in frames["quarantine_appointment"].collect()}


def facts(frames):
    return {r.appointment_id for r in frames["fact_appointment"].collect()}


@pytest.mark.parametrize(("overrides", "reason"), [
    (dict(status=None), "missing_required_field"),
    (dict(status="lost"), "invalid_status"),
    (dict(version=0), "invalid_version"),
    (dict(duration_minutes=-30), "invalid_duration"),
    (dict(duration_minutes=45), "duration_mismatch"),
    (dict(created_at=STARTS + timedelta(hours=1)), "created_after_start"),
    (dict(clinic_id="c-unknown"), "unknown_clinic"),
    (dict(service_id="sv-unknown"), "unknown_service"),
    (dict(created_at=datetime(2025, 6, 1, tzinfo=timezone.utc)), "unknown_professional_version"),
])
def test_each_rejected_record_goes_to_quarantine_with_its_reason(spark, overrides, reason) -> None:
    frames = build(spark, [appointment("ok"), appointment("bad", **overrides)])
    assert quarantined(frames) == {"bad": reason}
    assert facts(frames) == {"ok"}


def test_the_first_failing_rule_names_the_reason(spark) -> None:
    frames = build(spark, [appointment("bad", status="lost", duration_minutes=-5)])
    assert quarantined(frames) == {"bad": "invalid_status"}


def test_the_latest_version_decides_and_an_invalid_one_never_reaches_the_fact(spark) -> None:
    frames = build(spark, [
        appointment("a1", version=1, change_seq=1),
        appointment("a1", version=2, change_seq=2, status="lost"),
    ])
    assert facts(frames) == set()
    assert [(r.appointment_id, r.source_version, r.reason) for r in frames["quarantine_appointment"].collect()] == [
        ("a1", 2, "invalid_status"),
    ]


def test_a_repeated_rejected_record_is_quarantined_once_with_its_full_record(spark) -> None:
    bad = appointment("bad", status="lost", change_seq=7)
    rows = build(spark, [bad, bad])["quarantine_appointment"].collect()
    assert len(rows) == 1
    record = json.loads(rows[0].record)
    assert record["status"] == "lost" and record["change_seq"] == 7
    assert set(record) == {field.name for field in RAW_APPOINTMENT_SCHEMA.fields}
    assert rows[0].batch_id == "batch-1" and rows[0].change_seq == 7


def test_valid_data_leaves_quarantine_empty(spark) -> None:
    assert build(spark, [appointment("a1"), appointment("a2")])["quarantine_appointment"].count() == 0
