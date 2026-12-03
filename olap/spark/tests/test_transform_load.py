from __future__ import annotations

from datetime import datetime, timezone

import pytest

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import (
    CLINIC_SCHEMA,
    PROFESSIONAL_SCHEMA,
    SERVICE_SCHEMA,
    SPECIALTY_SCHEMA,
    conform_dimension,
)
from medicitas_etl.warehouse.transform_load import build_warehouse_frames


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_conform_dimension_drops_extra_columns_and_rejects_missing(spark):
    frame = spark.createDataFrame(
        [("c1", "DEMO-1", "Clinic 1", "America/Costa_Rica", True, "secret-field")],
        ["clinic_id", "identifier", "name", "time_zone", "is_active", "extra_pii"],
    )
    conformed = conform_dimension("clinic", frame)
    assert conformed.columns == ["clinic_id", "identifier", "name", "time_zone", "is_active"]

    missing_frame = spark.createDataFrame([("c1",)], ["clinic_id"])
    with pytest.raises(ValueError, match="missing contract columns"):
        conform_dimension("clinic", missing_frame)


def test_build_warehouse_frames_deduplicates_and_computes_local_dates(spark):
    clinics = spark.createDataFrame(
        [("c1", "DEMO-1", "Clinic 1", "America/Costa_Rica", True)],
        schema=CLINIC_SCHEMA,
    )
    specialties = spark.createDataFrame(
        [("sp1", "General Medicine")],
        schema=SPECIALTY_SCHEMA,
    )
    services = spark.createDataFrame(
        [("c1", "sv1", "sp1", "General Consultation", 30, True)],
        schema=SERVICE_SCHEMA,
    )
    professionals = spark.createDataFrame(
        [("c1", "p1", "Dr. Ana", True, ["sp1"])],
        schema=PROFESSIONAL_SCHEMA,
    )
    # 2026-12-01T02:00:00Z is 2026-11-30 20:00 in America/Costa_Rica (UTC-6)
    appointments = spark.createDataFrame(
        [
            # Older version of a1 (booked) + newer version of a1 (cancelled)
            ("c1", "a1", "p1", "sv1", "booked", _utc(2026, 12, 1, 2), _utc(2026, 12, 1, 2, 30), 30, None, _utc(2026, 11, 29, 12), _utc(2026, 11, 29, 12), _utc(2026, 11, 29, 12), 1, 1),
            ("c1", "a1", "p1", "sv1", "cancelled", _utc(2026, 12, 1, 2), _utc(2026, 12, 1, 2, 30), 30, None, _utc(2026, 11, 29, 12), _utc(2026, 11, 30, 12), _utc(2026, 11, 30, 12), 2, 2),
            # Second appointment a2 (booked)
            ("c1", "a2", "p1", "sv1", "booked", _utc(2026, 12, 2, 15), _utc(2026, 12, 2, 15, 30), 30, None, _utc(2026, 12, 1, 15), _utc(2026, 12, 1, 15), _utc(2026, 12, 1, 15), 1, 3),
        ],
        schema=RAW_APPOINTMENT_SCHEMA,
    )

    frames = build_warehouse_frames(
        appointments_raw=appointments,
        clinics_raw=clinics,
        specialties_raw=specialties,
        services_raw=services,
        professionals_raw=professionals,
        batch_id="0000000000000000000-0000000000000000003",
    )

    facts = {row["appointment_id"]: row for row in frames["fact_appointment"].collect()}
    assert len(facts) == 2
    assert facts["a1"]["status"] == "cancelled"
    assert facts["a1"]["source_version"] == 2
    assert facts["a1"]["scheduled_date_key"] == 20261130
    assert facts["a1"]["scheduled_month"] == "2026-11"
    assert facts["a2"]["status"] == "booked"
    assert facts["a2"]["scheduled_month"] == "2026-12"


def test_build_warehouse_frames_rejects_pii_columns(spark):
    clinics = spark.createDataFrame(
        [("c1", "DEMO-1", "Clinic 1", "America/Costa_Rica", True)],
        schema=CLINIC_SCHEMA,
    )
    specialties = spark.createDataFrame([("sp1", "General")], schema=SPECIALTY_SCHEMA)
    services = spark.createDataFrame([("c1", "sv1", "sp1", "Consult", 30, True)], schema=SERVICE_SCHEMA)
    professionals = spark.createDataFrame([("c1", "p1", "Dr. Ana", True, ["sp1"])], schema=PROFESSIONAL_SCHEMA)
    appointments_with_pii = spark.createDataFrame(
        [("c1", "a1", "patient-secret")],
        ["clinic_id", "appointment_id", "patient_id"],
    )

    with pytest.raises(ValueError, match="Forbidden PII"):
        build_warehouse_frames(
            appointments_raw=appointments_with_pii,
            clinics_raw=clinics,
            specialties_raw=specialties,
            services_raw=services,
            professionals_raw=professionals,
            batch_id="test",
        )
