from __future__ import annotations

import argparse
import json
import sys

from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.scd2 import validate_scd2_intervals


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify SCD Type 2 dim_professional versions and fact associations.")
    parser.add_argument("--professional-id", required=True)
    parser.add_argument("--before-appointment-id", required=True)
    parser.add_argument("--after-appointment-id", required=True)
    parser.add_argument("--added-specialty-id", required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    spark = build_spark("medicitas-verify-scd2", enable_hive=True)
    try:
        dim_prof = spark.table("wh.dim_professional")
        validate_scd2_intervals(dim_prof)

        versions = spark.sql(f"""
            SELECT professional_key, full_name, specialty_ids, valid_from, valid_to, is_current
            FROM wh.dim_professional
            WHERE professional_id = '{args.professional_id}'
            ORDER BY valid_from ASC
        """).collect()
        assert len(versions) >= 2, f"Expected >=2 SCD2 versions for {args.professional_id}, found {len(versions)}"

        before_rows = spark.sql(f"""
            SELECT appointment_id, professional_key, professional_specialty_ids,
                   created_at, professional_valid_from, professional_valid_to
            FROM wh.v_appointment_detail
            WHERE appointment_id = '{args.before_appointment_id}'
        """).collect()
        after_rows = spark.sql(f"""
            SELECT appointment_id, professional_key, professional_specialty_ids,
                   created_at, professional_valid_from, professional_valid_to
            FROM wh.v_appointment_detail
            WHERE appointment_id = '{args.after_appointment_id}'
        """).collect()

        assert len(before_rows) == 1, f"Missing before-appointment {args.before_appointment_id}"
        assert len(after_rows) == 1, f"Missing after-appointment {args.after_appointment_id}"

        before = before_rows[0].asDict()
        after = after_rows[0].asDict()

        assert before["professional_key"] != after["professional_key"], (
            "Before and after appointments must point to different SCD2 professional_key versions!"
        )
        assert args.added_specialty_id not in (before["professional_specialty_ids"] or []), (
            f"Before appointment must NOT have newly added specialty {args.added_specialty_id}: {before}"
        )
        assert args.added_specialty_id in (after["professional_specialty_ids"] or []), (
            f"After appointment MUST have newly added specialty {args.added_specialty_id}: {after}"
        )
        assert before["professional_valid_to"] is not None, "Old version must have a closed valid_to date"
        assert before["created_at"] < before["professional_valid_to"]
        assert after["created_at"] >= after["professional_valid_from"]

        print(json.dumps({
            "scd2_valid": True,
            "versions_count": len(versions),
            "before_appointment": before,
            "after_appointment": after,
        }, default=str))
    finally:
        spark.stop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"SCD2 verification failed: {exc}", file=sys.stderr)
        sys.exit(1)
