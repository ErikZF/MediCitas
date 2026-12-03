from __future__ import annotations

import argparse
import json

from medicitas_etl.extraction.dimensions import extract_dimensions
from medicitas_etl.settings import PostgresSource, raw_root
from medicitas_etl.spark_session import build_spark


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract OLTP dimension snapshots into the raw zone.")
    parser.add_argument(
        "--raw-root",
        default=raw_root(),
        help="root of the raw zone (default: OLAP_RAW_ROOT or /data/medicitas/raw)",
    )
    parser.add_argument(
        "--snapshot-id",
        default=None,
        help="optional deterministic snapshot folder name (default: dims-YYYYMMDDTHHMMSSZ)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    clinics_source = PostgresSource.clinics_from_env()
    users_source = PostgresSource.users_from_env()
    spark = build_spark("medicitas-extract-dimensions")
    try:
        manifest = extract_dimensions(
            spark=spark,
            clinics_source=clinics_source,
            users_source=users_source,
            raw_root=args.raw_root,
            snapshot_id=args.snapshot_id,
        )
    finally:
        spark.stop()
    print(json.dumps(manifest, default=str))


if __name__ == "__main__":
    main()
