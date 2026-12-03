from __future__ import annotations

import argparse
import json

from medicitas_etl.extraction.appointment_schema import SOURCE_TABLE
from medicitas_etl.extraction.extract_appointments import extract_appointments
from medicitas_etl.extraction.postgres_source import JdbcAppointmentReader, PostgresCutProvider
from medicitas_etl.extraction.raw_batch_writer import RawBatchWriter
from medicitas_etl.settings import PostgresSource, raw_root
from medicitas_etl.spark_session import build_spark


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract changed appointments into the raw zone.")
    parser.add_argument("--after", type=int, default=0, help="last change_seq already extracted (0 = historical load)")
    parser.add_argument("--raw-root", default=raw_root(), help="root of the raw zone (default: OLAP_RAW_ROOT or /data/medicitas/raw)")
    parser.add_argument("--partitions", type=int, default=4, help="parallel JDBC reads over change_seq")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    source = PostgresSource.appointments_from_env()
    spark = build_spark("medicitas-extract-appointments")
    try:
        manifest = extract_appointments(
            after=args.after,
            cut=PostgresCutProvider(source),
            reader=JdbcAppointmentReader(spark, source, partitions=args.partitions),
            writer=RawBatchWriter(args.raw_root, dataset="appointment", source_table=SOURCE_TABLE),
        )
    finally:
        spark.stop()
    print(json.dumps(manifest or {"status": "empty"}, default=str))


if __name__ == "__main__":
    main()
