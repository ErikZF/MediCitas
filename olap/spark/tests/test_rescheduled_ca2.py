from __future__ import annotations

import math
from datetime import datetime, timezone

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import (
    CLINIC_SCHEMA,
    PROFESSIONAL_SCHEMA,
    SERVICE_SCHEMA,
    SPECIALTY_SCHEMA,
)
from medicitas_etl.warehouse.transform_load import build_warehouse_frames


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_rescheduled_bidirectional_links_and_cancellation_rate_excludes_rescheduled(spark) -> None:
    clinics = spark.createDataFrame([("c1", "D1", "Clinic 1", "UTC", True)], schema=CLINIC_SCHEMA)
    specs = spark.createDataFrame([("sp1", "General")], schema=SPECIALTY_SCHEMA)
    services = spark.createDataFrame([("c1", "sv1", "sp1", "Consult", 30, True)], schema=SERVICE_SCHEMA)
    profs = spark.createDataFrame([("c1", "p1", "Dr. Mora", True, ["sp1"])], schema=PROFESSIONAL_SCHEMA)

    # 5 appointments:
    # - a1: rescheduled -> a2 (booked) -> a3 (attended)  [2-hop chain!]
    # - a4: cancelled
    # - a5: no_show
    # Effective denominator (booked + attended + no_show + cancelled) = 0 + 1 + 1 + 1 = 3
    # (a1 and a2 are 'rescheduled' and MUST be excluded from cancelled numerator & denominator)
    # Expected cancellation_rate = 1 / 3
    appts = spark.createDataFrame(
        [
            ("c1", "a1", "p1", "sv1", "rescheduled", _utc(2026, 12, 10, 10), _utc(2026, 12, 10, 10, 30), 30, None, _utc(2026, 12, 1, 10), _utc(2026, 12, 2, 10), _utc(2026, 12, 2, 10), 2, 1),
            ("c1", "a2", "p1", "sv1", "rescheduled", _utc(2026, 12, 11, 10), _utc(2026, 12, 11, 10, 30), 30, "a1", _utc(2026, 12, 2, 10), _utc(2026, 12, 3, 10), _utc(2026, 12, 3, 10), 2, 2),
            ("c1", "a3", "p1", "sv1", "attended", _utc(2026, 12, 12, 10), _utc(2026, 12, 12, 10, 30), 30, "a2", _utc(2026, 12, 3, 10), _utc(2026, 12, 12, 10), _utc(2026, 12, 12, 10), 2, 3),
            ("c1", "a4", "p1", "sv1", "cancelled", _utc(2026, 12, 13, 10), _utc(2026, 12, 13, 10, 30), 30, None, _utc(2026, 12, 4, 10), _utc(2026, 12, 5, 10), _utc(2026, 12, 5, 10), 2, 4),
            ("c1", "a5", "p1", "sv1", "no_show", _utc(2026, 12, 14, 10), _utc(2026, 12, 14, 10, 30), 30, None, _utc(2026, 12, 5, 10), _utc(2026, 12, 14, 10), _utc(2026, 12, 14, 10), 2, 5),
        ],
        schema=RAW_APPOINTMENT_SCHEMA,
    )

    frames = build_warehouse_frames(appts, clinics, specs, services, profs, batch_id="ca2-test")
    facts = {r["appointment_id"]: r for r in frames["fact_appointment"].collect()}

    assert facts["a1"]["rescheduled_from_id"] is None and facts["a1"]["rescheduled_to_id"] == "a2"
    assert facts["a2"]["rescheduled_from_id"] == "a1" and facts["a2"]["rescheduled_to_id"] == "a3"
    assert facts["a3"]["rescheduled_from_id"] == "a2" and facts["a3"]["rescheduled_to_id"] is None
    assert facts["a4"]["rescheduled_from_id"] is None and facts["a4"]["rescheduled_to_id"] is None

    frames["fact_appointment"].createOrReplaceTempView("tmp_facts_ca2")
    kpi = spark.sql("""
        SELECT
            SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
            SUM(CASE WHEN status = 'rescheduled' THEN 1 ELSE 0 END) AS rescheduled_count,
            SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END) AS denom,
            CAST(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS DOUBLE)
              / NULLIF(SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END), 0) AS cancellation_rate
        FROM tmp_facts_ca2
    """).first()

    assert kpi["cancelled_count"] == 1
    assert kpi["rescheduled_count"] == 2
    assert kpi["denom"] == 3
    assert math.isclose(kpi["cancellation_rate"], 1 / 3, rel_tol=1e-9)
