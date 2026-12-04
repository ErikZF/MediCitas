from __future__ import annotations

import json
import sys

from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.transform_load import FORBIDDEN_PII_COLUMNS


def main() -> None:
    spark = build_spark("medicitas-verify-status-counts", enable_hive=True)
    try:
        for table in ("dim_date", "dim_clinic", "dim_service", "dim_professional", "fact_appointment"):
            cols = set(spark.table(f"wh.{table}").columns)
            leaked = FORBIDDEN_PII_COLUMNS.intersection(cols)
            if leaked:
                raise AssertionError(f"Forbidden PII columns found in wh.{table}: {sorted(leaked)}")

        rows = spark.sql("""
            SELECT status, COUNT(*) AS total
            FROM wh.v_appointment_detail
            GROUP BY status
            ORDER BY total DESC, status ASC
        """).collect()

        counts = {row["status"]: int(row["total"]) for row in rows}
        total = sum(counts.values())
        if total == 0:
            raise AssertionError("wh.v_appointment_detail returned 0 rows after ETL load")

        result = {"total_appointments": total, "status_counts": counts}
        print(json.dumps(result))
    finally:
        spark.stop()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        sys.exit(1)
