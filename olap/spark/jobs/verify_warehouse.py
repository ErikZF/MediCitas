"""Verify the control fixture from a fresh Spark session, without creating tables."""
import argparse
import json
import math
import shutil
import tempfile
from pathlib import Path

from warehouse_common import CONTRACT, require_no_rows, require_unique, session, validate_batch


def verify_privacy(batch):
    validate_batch(batch)
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "batch"
        shutil.copytree(batch, copy)
        path = copy / "appointment.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        row = json.loads(lines[0])
        row["patient_id"] = "synthetic-forbidden-field"
        lines[0] = json.dumps(row)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            validate_batch(copy)
        except ValueError as error:
            assert "Contract violation" in str(error)
        else:
            raise AssertionError("Patient identifier accepted")
        path.write_text((batch / "appointment.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
        (copy / "_SUCCESS").unlink()
        try:
            validate_batch(copy)
        except ValueError as error:
            assert "Incomplete batch" in str(error)
        else:
            raise AssertionError("Incomplete batch accepted")
    print("PASS privacy allowlist and incomplete-batch rejection (E2-3, E2-10)")


def verify(spark, expected):
    facts = spark.table("wh.fact_appointment")
    assert facts.count() == expected["fact_count"]
    require_unique(facts, ["clinic_id", "appointment_id"], "fact_appointment")
    assert spark.table("wh.dim_professional").count() == expected["professional_versions"]
    assert spark.table("wh.v_appointment_detail").count() == expected["fact_count"]
    require_no_rows(spark.sql("""
        SELECT f.appointment_id FROM wh.fact_appointment f
        JOIN wh.dim_professional p ON f.professional_key = p.professional_key
        WHERE f.created_at < p.valid_from OR f.created_at >= p.valid_to
    """), "Incorrect SCD2 association")
    assert spark.sql("""
        SELECT COUNT(DISTINCT professional_key) AS versions
        FROM wh.fact_appointment WHERE clinic_id = '00000000-0000-0000-0000-000000000001'
    """).first().versions == 2
    # These are verification queries for the manually calculated fixture.
    groups = spark.sql("""
        SELECT clinic_id, scheduled_month,
               SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) /
                 NULLIF(SUM(CASE WHEN status IN ('attended', 'no_show') THEN 1 ELSE 0 END), 0) AS absence_rate,
               SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) /
                 NULLIF(SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END), 0) AS cancellation_rate,
               AVG(CASE WHEN status <> 'rescheduled' THEN lead_hours END) AS lead_hours,
               MAX(loaded_at) AS updated_at
        FROM wh.v_appointment_detail GROUP BY clinic_id, scheduled_month
    """).collect()
    assert len(groups) == expected["clinic_month_groups"]
    for row in groups:
        assert math.isclose(row.absence_rate, expected["absence_rate"])
        assert math.isclose(row.cancellation_rate, expected["cancellation_rate"])
        lead = expected["lead_hours_default"]
        if row.clinic_id.endswith("000001") and row.scheduled_month == "2026-11":
            lead = expected["lead_hours_clinic_1_november"]
        assert math.isclose(row.lead_hours, lead)
        assert row.updated_at is not None
    counts = spark.sql("""
        SELECT clinic_id, scheduled_month, status, COUNT(*) AS total
        FROM wh.v_appointment_detail GROUP BY clinic_id, scheduled_month, status
    """).collect()
    assert len(counts) == 30
    for row in counts:
        assert row.total == expected["counts"][row.status]
    empty = spark.sql("""
        SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) /
          NULLIF(SUM(CASE WHEN status IN ('attended', 'no_show') THEN 1 ELSE 0 END), 0) AS rate,
          AVG(lead_hours) AS lead_hours
        FROM wh.v_appointment_detail WHERE scheduled_month = '1900-01'
    """).first()
    assert empty.total == 0 and empty.rate is None and empty.lead_hours is None
    zero = spark.sql("""
        SELECT SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) /
          NULLIF(SUM(CASE WHEN status IN ('attended', 'no_show') THEN 1 ELSE 0 END), 0) AS rate
        FROM wh.v_appointment_detail WHERE status = 'booked'
    """).first()
    assert zero.rate is None
    forbidden = {"patient_id", "identification", "phone", "email", "address", "cancel_reason"}
    for name in ("dim_date", "dim_clinic", "dim_service", "dim_professional", "fact_appointment"):
        assert not forbidden.intersection(spark.table(f"wh.{name}").columns)
    for name, column in (("dim_date", "date_key"), ("dim_clinic", "clinic_key"),
                         ("dim_service", "service_key"), ("dim_professional", "professional_key")):
        require_unique(spark.table(f"wh.{name}"), [column], name)
    print("PASS fresh-session catalog, 36 facts, dimensional joins, SCD2, states, rates and NULL results (E2-7, E2-9)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()
    verify_privacy(args.batch)
    if not args.preflight_only:
        spark = session()
        try:
            verify(spark, json.loads((args.batch / "expected.json").read_text(encoding="utf-8")))
        finally:
            spark.stop()
