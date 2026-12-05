from __future__ import annotations

import argparse
import json

from medicitas_etl.extraction.appointment_schema import SOURCE_TABLE
from medicitas_etl.extraction.batch_registry import RawBatchRegistry
from medicitas_etl.extraction.extract_appointments import extract_appointments
from medicitas_etl.extraction.postgres_source import JdbcAppointmentReader, PostgresCutProvider
from medicitas_etl.extraction.raw_batch_writer import RawBatchWriter
from medicitas_etl.settings import PostgresSource, raw_root
from medicitas_etl.spark_session import build_spark


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract changed appointments into the raw zone.")
    parser.add_argument("--after", type=int, default=None, help="explicit start change_seq (default: the extraction checkpoint in olap_meta.raw_batch)")
    parser.add_argument("--run-id", default=None, help="Airflow run that owns the batch")
    parser.add_argument("--raw-root", default=raw_root(), help="root of the raw zone (default: OLAP_RAW_ROOT or /data/medicitas/raw)")
    parser.add_argument("--partitions", type=int, default=4, help="parallel JDBC reads over change_seq")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    source = PostgresSource.appointments_from_env()
    registry = RawBatchRegistry(PostgresSource.olap_meta_from_env())
    registry.ensure_table()
    spark = build_spark("medicitas-extract-appointments")
    try:
        manifest = extract_appointments(
            cut=PostgresCutProvider(source),
            reader=JdbcAppointmentReader(spark, source, partitions=args.partitions),
            writer=RawBatchWriter(args.raw_root, dataset="appointment", source_table=SOURCE_TABLE),
            registry=registry,
            after=args.after,
            run_id=args.run_id,
        )
    finally:
        spark.stop()
    print(json.dumps(manifest or {"status": "empty"}, default=str))


if __name__ == "__main__":
    main()
