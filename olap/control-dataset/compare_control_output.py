"""Run the production PySpark ETL transformation on the control dataset and compare against independent expected CSVs."""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

from pyspark.sql import DataFrame, SparkSession

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.extraction.dimensions import (
    CLINIC_SCHEMA,
    PROFESSIONAL_SCD2_SCHEMA,
    SERVICE_SCHEMA,
    SPECIALTY_SCHEMA,
)
from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.transform_load import build_warehouse_frames


def _load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def control_warehouse_frames(spark: SparkSession, data_dir: Path) -> dict[str, DataFrame]:
    raw_dir = data_dir / "raw"

    appts_raw = spark.read.schema(RAW_APPOINTMENT_SCHEMA).json(str(raw_dir / "appointment.jsonl"))
    clinics_raw = spark.read.schema(CLINIC_SCHEMA).json(str(raw_dir / "clinic.jsonl"))
    specs_raw = spark.read.schema(SPECIALTY_SCHEMA).json(str(raw_dir / "specialty.jsonl"))
    services_raw = spark.read.schema(SERVICE_SCHEMA).json(str(raw_dir / "service.jsonl"))
    profs_raw = spark.read.schema(PROFESSIONAL_SCD2_SCHEMA).json(str(raw_dir / "professional.jsonl"))

    return build_warehouse_frames(
        appointments_raw=appts_raw,
        clinics_raw=clinics_raw,
        specialties_raw=specs_raw,
        services_raw=services_raw,
        professionals_raw=profs_raw,
        batch_id="control-dataset-v1",
    )


def compare_control_dataset(spark: SparkSession, data_dir: Path) -> dict[str, Any]:
    exp_dir = data_dir / "expected"
    frames = control_warehouse_frames(spark, data_dir)

    # 1. Compare fact rows against expected_facts.csv
    actual_facts_df = (
        frames["fact_appointment"]
        .join(frames["dim_professional"].select("professional_key", "specialty_ids"), "professional_key")
        .select(
            "clinic_id",
            "appointment_id",
            "status",
            "source_version",
            "scheduled_date_key",
            "scheduled_month",
            "rescheduled_from_id",
            "rescheduled_to_id",
            "specialty_ids",
            "lead_hours",
        )
        .orderBy("clinic_id", "appointment_id")
    )
    actual_facts = {r["appointment_id"]: r.asDict() for r in actual_facts_df.collect()}
    expected_facts = _load_csv(exp_dir / "expected_facts.csv")

    diffs: list[str] = []
    exp_ids = {r["appointment_id"] for r in expected_facts}
    act_ids = set(actual_facts.keys())
    if exp_ids != act_ids:
        diffs.append(f"Fact ID mismatch: missing={sorted(exp_ids - act_ids)} extra={sorted(act_ids - exp_ids)}")

    for exp in expected_facts:
        aid = exp["appointment_id"]
        act = actual_facts.get(aid)
        if not act:
            continue
        checks = [
            ("clinic_id", exp["clinic_id"], act["clinic_id"]),
            ("status", exp["status"], act["status"]),
            ("source_version", int(exp["source_version"]), int(act["source_version"])),
            ("scheduled_date_key", int(exp["scheduled_date_key"]), int(act["scheduled_date_key"])),
            ("scheduled_month", exp["scheduled_month"], act["scheduled_month"]),
            ("rescheduled_from_id", exp["rescheduled_from_id"], act["rescheduled_from_id"] or ""),
            ("rescheduled_to_id", exp["rescheduled_to_id"], act["rescheduled_to_id"] or ""),
            ("professional_specialty_ids", exp["professional_specialty_ids"], "|".join(sorted(act["specialty_ids"] or []))),
        ]
        for field, e_val, a_val in checks:
            if e_val != a_val:
                diffs.append(f"Fact {aid}.{field}: expected={e_val!r} actual={a_val!r}")
        if not math.isclose(float(exp["lead_hours"]), float(act["lead_hours"]), rel_tol=1e-6, abs_tol=1e-6):
            diffs.append(f"Fact {aid}.lead_hours: expected={exp['lead_hours']} actual={act['lead_hours']}")

    # 2. Verify rejected/error rows are absent from facts
    expected_rejected = _load_csv(exp_dir / "expected_rejected.csv")
    for rej in expected_rejected:
        if rej["appointment_id"] in actual_facts:
            diffs.append(f"Error row {rej['appointment_id']} ({rej['reason']}) leaked into fact_appointment")
    expected_pairs = {(rej["appointment_id"], rej["reason"]) for rej in expected_rejected}
    quarantined = {
        (row["appointment_id"], row["reason"])
        for row in frames["quarantine_appointment"].select("appointment_id", "reason").collect()
    }
    if quarantined != expected_pairs:
        diffs.append(
            f"Quarantine mismatch: missing={sorted(expected_pairs - quarantined)} extra={sorted(quarantined - expected_pairs)}"
        )

    # 3. Compare Spark SQL KPIs against expected_kpis.csv
    frames["fact_appointment"].createOrReplaceTempView("ctrl_fact_appointment")
    actual_kpis_rows = spark.sql("""
        SELECT
            clinic_id,
            scheduled_month,
            COUNT(*) AS total_appointments,
            SUM(CASE WHEN status = 'booked' THEN 1 ELSE 0 END) AS booked_count,
            SUM(CASE WHEN status = 'attended' THEN 1 ELSE 0 END) AS attended_count,
            SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) AS no_show_count,
            SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
            SUM(CASE WHEN status = 'rescheduled' THEN 1 ELSE 0 END) AS rescheduled_count,
            SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END) AS effective_denominator,
            CAST(SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS DOUBLE)
              / NULLIF(SUM(CASE WHEN status IN ('booked', 'attended', 'no_show', 'cancelled') THEN 1 ELSE 0 END), 0) AS cancellation_rate,
            CAST(SUM(CASE WHEN status = 'no_show' THEN 1 ELSE 0 END) AS DOUBLE)
              / NULLIF(SUM(CASE WHEN status IN ('attended', 'no_show') THEN 1 ELSE 0 END), 0) AS absence_rate
        FROM ctrl_fact_appointment
        GROUP BY clinic_id, scheduled_month
        ORDER BY clinic_id, scheduled_month
    """).collect()
    actual_kpis = {(r["clinic_id"], r["scheduled_month"]): r.asDict() for r in actual_kpis_rows}
    expected_kpis = _load_csv(exp_dir / "expected_kpis.csv")

    if len(actual_kpis) != len(expected_kpis):
        diffs.append(f"KPI group count mismatch: expected={len(expected_kpis)} actual={len(actual_kpis)}")

    for exp in expected_kpis:
        key = (exp["clinic_id"], exp["scheduled_month"])
        act = actual_kpis.get(key)
        if not act:
            diffs.append(f"Missing KPI group {key}")
            continue
        for int_field in (
            "total_appointments", "booked_count", "attended_count", "no_show_count",
            "cancelled_count", "rescheduled_count", "effective_denominator",
        ):
            if int(exp[int_field]) != int(act[int_field]):
                diffs.append(f"KPI {key}.{int_field}: expected={exp[int_field]} actual={act[int_field]}")
        for float_field in ("cancellation_rate", "absence_rate"):
            if exp[float_field] == "":
                if act[float_field] is not None:
                    diffs.append(f"KPI {key}.{float_field}: expected=NULL actual={act[float_field]}")
            else:
                if act[float_field] is None or not math.isclose(
                    float(exp[float_field]), float(act[float_field]), rel_tol=1e-6, abs_tol=1e-6
                ):
                    diffs.append(f"KPI {key}.{float_field}: expected={exp[float_field]} actual={act[float_field]}")

    if diffs:
        raise AssertionError("Control dataset comparison FAILED:\n  - " + "\n  - ".join(diffs))

    return {
        "status": "PASS",
        "facts_verified": len(expected_facts),
        "rejected_verified": len(expected_rejected),
        "kpi_groups_verified": len(expected_kpis),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "data",
        help="Path to control dataset directory containing raw/ and expected/",
    )
    args = parser.parse_args()
    spark = build_spark("medicitas-compare-control-dataset")
    try:
        result = compare_control_dataset(spark, args.data_dir)
        print(json.dumps(result, indent=2))
    finally:
        spark.stop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
