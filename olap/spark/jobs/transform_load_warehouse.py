from __future__ import annotations

import argparse
import json

from medicitas_etl.extraction.batch_registry import RawBatchRegistry
from medicitas_etl.settings import PostgresSource, raw_root
from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.transform_load import transform_and_load


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Transform raw Parquet batches and load MediCitas warehouse tables (wh.*)."
    )
    parser.add_argument(
        "--raw-root",
        default=raw_root(),
        help="root of the raw zone (default: OLAP_RAW_ROOT or /data/medicitas/raw)",
    )
    parser.add_argument(
        "--appointment-batch",
        action="append",
        default=None,
        help="appointment batch folder to apply, repeatable (default: pending batches in olap_meta.raw_batch; "
        "all completed batches when a date range is given)",
    )
    parser.add_argument(
        "--dimensions-batch",
        default=None,
        help="optional specific dimensions snapshot folder name (default: latest completed)",
    )
    parser.add_argument(
        "--schema-sql",
        default=None,
        help="optional path to warehouse schema.sql",
    )
    parser.add_argument(
        "--start-date",
        default=None,
        help="optional inclusive YYYY-MM-DD local scheduled_date lower bound for range processing",
    )
    parser.add_argument(
        "--end-date",
        default=None,
        help="optional inclusive YYYY-MM-DD local scheduled_date upper bound for range processing",
    )
    return parser.parse_args()


def appointment_batches(args: argparse.Namespace) -> list[str] | None:
    if args.appointment_batch is not None:
        return args.appointment_batch
    if args.start_date or args.end_date:
        return None
    return RawBatchRegistry(PostgresSource.olap_meta_from_env()).pending()


def main() -> None:
    args = parse_args()
    batches = appointment_batches(args)
    spark = build_spark("medicitas-transform-load-warehouse", enable_hive=True)
    try:
        summary = transform_and_load(
            spark=spark,
            raw_root=args.raw_root,
            appointment_batches=batches,
            dimensions_batch=args.dimensions_batch,
            schema_sql_path=args.schema_sql,
            start_date=args.start_date,
            end_date=args.end_date,
        )
    finally:
        spark.stop()
    print(json.dumps(summary, default=str))


if __name__ == "__main__":
    main()
