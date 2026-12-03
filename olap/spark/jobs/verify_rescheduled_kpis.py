from __future__ import annotations

import argparse
import json
import math
import sys

from medicitas_etl.spark_session import build_spark


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify CA2 rescheduled links and Cancellation Rate KPI in wh.*")
    parser.add_argument("--clinic-id", default=None, help="Optional clinic_id filter")
    parser.add_argument("--original-id", default=None, help="Original rescheduled appointment_id to assert")
    parser.add_argument("--replacement-id", default=None, help="Replacement appointment_id to assert")
    parser.add_argument("--cancelled-id", default=None, help="Cancelled appointment_id to assert")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    spark = build_spark("medicitas-verify-rescheduled-kpis", enable_hive=True)
    try:
        # 1. Verify global bidirectional consistency on wh.fact_appointment
        broken_links = spark.sql("""
            SELECT orig.appointment_id AS orig_id, orig.status AS orig_status,
                   orig.rescheduled_to_id, repl.appointment_id AS repl_id, repl.rescheduled_from_id
            FROM wh.fact_appointment repl
            LEFT JOIN wh.fact_appointment orig
              ON orig.clinic_id = repl.clinic_id AND orig.appointment_id = repl.rescheduled_from_id
            WHERE repl.rescheduled_from_id IS NOT NULL
              AND (orig.appointment_id IS NULL
                   OR orig.status <> 'rescheduled'
                   OR orig.rescheduled_to_id <> repl.appointment_id)
        """).collect()
        if broken_links:
            raise AssertionError(f"Broken bidirectional reschedule links found: {broken_links[:5]}")

        # 2. Verify specific API-created appointments when provided
        specific: dict[str, dict] = {}
        for label, appt_id in (
            ("original", args.original_id),
            ("replacement", args.replacement_id),
            ("cancelled", args.cancelled_id),
        ):
            if not appt_id:
                continue
            rows = spark.sql(
                f"SELECT appointment_id, status, rescheduled_from_id, rescheduled_to_id, scheduled_month "
                f"FROM wh.fact_appointment WHERE appointment_id = '{appt_id}'"
            ).collect()
            if len(rows) != 1:
                raise AssertionError(f"Expected 1 warehouse row for {label} ({appt_id}), found {len(rows)}")
            specific[label] = rows[0].asDict()

        if args.original_id and args.replacement_id:
            orig = specific["original"]
            repl = specific["replacement"]
            assert orig["status"] == "rescheduled", f"Original must be rescheduled, got {orig['status']}"
            assert orig["rescheduled_to_id"] == args.replacement_id, f"Original rescheduled_to_id mismatch: {orig}"
            assert repl["rescheduled_from_id"] == args.original_id, f"Replacement rescheduled_from_id mismatch: {repl}"
            assert repl["status"] == "booked", f"Replacement must be booked, got {repl['status']}"

        if args.cancelled_id:
            canc = specific["cancelled"]
            assert canc["status"] == "cancelled", f"Cancelled appt must be cancelled, got {canc['status']}"
            assert canc["rescheduled_from_id"] is None and canc["rescheduled_to_id"] is None

        # 3. Verify Cancellation Rate KPI formula (excludes rescheduled from numerator & denominator)
        where_clause = f"WHERE clinic_id = '{args.clinic_id}'" if args.clinic_id else ""
        kpi_rows = spark.sql(f"SELECT * FROM wh.v_cancellation_kpi {where_clause} ORDER BY clinic_id, scheduled_month").collect()
        assert kpi_rows, "wh.v_cancellation_kpi returned no rows"
        kpi_summary = []
        for row in kpi_rows:
            d = row.asDict()
            expected_denom = d["booked_count"] + d["attended_count"] + d["no_show_count"] + d["cancelled_count"]
            assert d["effective_denominator"] == expected_denom, f"Denominator mismatch: {d}"
            assert d["total_appointments"] == expected_denom + d["rescheduled_count"], f"Total mismatch: {d}"
            if expected_denom > 0:
                expected_rate = d["cancelled_count"] / expected_denom
                assert math.isclose(d["cancellation_rate"], expected_rate, rel_tol=1e-9), (
                    f"Cancellation rate mismatch: {d['cancellation_rate']} != {expected_rate}"
                )
            kpi_summary.append(d)

        print(json.dumps({
            "bidirectional_links_ok": True,
            "specific_appointments": specific,
            "kpi_groups_checked": len(kpi_summary),
            "kpis": kpi_summary,
        }, default=str))
    finally:
        spark.stop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"CA2 verification failed: {exc}", file=sys.stderr)
        sys.exit(1)
