from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pyspark.sql.types import ArrayType, BooleanType, StringType, StructField, StructType, TimestampType

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import (
    CLINIC_SCHEMA,
    PROFESSIONAL_SCD2_SCHEMA,
    PROFESSIONAL_SCHEMA,
    SERVICE_SCHEMA,
    SPECIALTY_SCHEMA,
)
from medicitas_etl.warehouse.scd2 import merge_professional_scd2, validate_scd2_intervals
from medicitas_etl.warehouse.transform_load import build_warehouse_frames


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_merge_professional_scd2_versions_specialty_changes_and_preserves_unchanged(spark) -> None:
    t0 = _utc(2026, 1, 1, 0)
    t1 = _utc(2026, 11, 15, 12)

    snap_v1 = spark.createDataFrame(
        [
            ("c1", "p1", "Dr. Laura Mora", True, ["sp1"]),
            ("c1", "p2", "Dr. Carlos Solis", True, ["sp2"]),
        ],
        schema=PROFESSIONAL_SCHEMA,
    )
    dim_v1 = merge_professional_scd2(None, snap_v1, effective_at=t0)
    assert dim_v1.count() == 2

    # p1 gains sp2; p2 is unchanged; p3 is newly hired
    snap_v2 = spark.createDataFrame(
        [
            ("c1", "p1", "Dr. Laura Mora", True, ["sp2", "sp1"]),
            ("c1", "p2", "Dr. Carlos Solis", True, ["sp2"]),
            ("c1", "p3", "Dr. Elena Vega", True, ["sp3"]),
        ],
        schema=PROFESSIONAL_SCHEMA,
    )
    dim_v2 = merge_professional_scd2(dim_v1, snap_v2, effective_at=t1)
    rows = dim_v2.orderBy("professional_id", "valid_from").collect()
    assert len(rows) == 4

    p1_rows = [r for r in rows if r["professional_id"] == "p1"]
    assert len(p1_rows) == 2
    assert p1_rows[0]["specialty_ids"] == ["sp1"]
    assert p1_rows[0]["valid_from"] == t0.replace(tzinfo=None)
    assert p1_rows[0]["valid_to"] == t1.replace(tzinfo=None)
    assert p1_rows[0]["is_current"] is False

    assert p1_rows[1]["specialty_ids"] == ["sp1", "sp2"]
    assert p1_rows[1]["valid_from"] == t1.replace(tzinfo=None)
    assert p1_rows[1]["valid_to"] is None
    assert p1_rows[1]["is_current"] is True
    assert p1_rows[0]["professional_key"] != p1_rows[1]["professional_key"]

    p2_rows = [r for r in rows if r["professional_id"] == "p2"]
    assert len(p2_rows) == 1 and p2_rows[0]["is_current"] is True


def test_appointments_preserve_historical_professional_specialty_at_created_at(spark) -> None:
    t0 = _utc(2026, 1, 1, 0)
    t_change = _utc(2026, 11, 15, 12)

    clinics = spark.createDataFrame([("c1", "D1", "Clinic 1", "UTC", True)], schema=CLINIC_SCHEMA)
    specs = spark.createDataFrame([("sp1", "General"), ("sp2", "Cardiology")], schema=SPECIALTY_SCHEMA)
    services = spark.createDataFrame([("c1", "sv1", "sp1", "Consult", 30, True)], schema=SERVICE_SCHEMA)
    profs_scd2 = spark.createDataFrame(
        [
            ("c1", "p1", "Dr. Laura Mora", True, ["sp1"], t0, t_change),
            ("c1", "p1", "Dr. Laura Mora", True, ["sp1", "sp2"], t_change, None),
        ],
        schema=PROFESSIONAL_SCD2_SCHEMA,
    )
    appts = spark.createDataFrame(
        [
            # Created BEFORE specialty change -> must link to v1 (["sp1"])
            ("c1", "a-before", "p1", "sv1", "attended", _utc(2026, 11, 14, 15), _utc(2026, 11, 14, 15, 30), 30, None, _utc(2026, 11, 10, 9), _utc(2026, 11, 14, 15), _utc(2026, 11, 14, 15), 1, 1),
            # Created AFTER specialty change -> must link to v2 (["sp1", "sp2"])
            ("c1", "a-after", "p1", "sv1", "booked", _utc(2026, 11, 20, 15), _utc(2026, 11, 20, 15, 30), 30, None, _utc(2026, 11, 16, 9), _utc(2026, 11, 16, 9), _utc(2026, 11, 16, 9), 1, 2),
        ],
        schema=RAW_APPOINTMENT_SCHEMA,
    )

    frames = build_warehouse_frames(appts, clinics, specs, services, profs_scd2, batch_id="scd2-test")
    joined = (
        frames["fact_appointment"]
        .join(frames["dim_professional"], "professional_key")
        .select("appointment_id", "specialty_ids", "is_current")
        .collect()
    )
    by_id = {r["appointment_id"]: r for r in joined}
    assert by_id["a-before"]["specialty_ids"] == ["sp1"]
    assert by_id["a-before"]["is_current"] is False
    assert by_id["a-after"]["specialty_ids"] == ["sp1", "sp2"]
    assert by_id["a-after"]["is_current"] is True


def test_validate_scd2_intervals_rejects_overlaps(spark) -> None:
    schema = StructType([
        StructField("professional_key", StringType()),
        StructField("clinic_id", StringType()),
        StructField("professional_id", StringType()),
        StructField("full_name", StringType()),
        StructField("is_active", BooleanType()),
        StructField("specialty_ids", ArrayType(StringType(), True)),
        StructField("valid_from", TimestampType()),
        StructField("valid_to", TimestampType()),
        StructField("is_current", BooleanType()),
    ])
    overlapping = spark.createDataFrame(
        [
            ("k1", "c1", "p1", "Dr. A", True, ["sp1"], _utc(2026, 1, 1, 0), _utc(2026, 6, 1, 0), False),
            ("k2", "c1", "p1", "Dr. A", True, ["sp2"], _utc(2026, 5, 1, 0), None, True),
        ],
        schema=schema,
    )
    with pytest.raises(ValueError, match="overlapping"):
        validate_scd2_intervals(overlapping)
