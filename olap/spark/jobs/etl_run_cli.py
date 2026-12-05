from __future__ import annotations

import argparse
import dataclasses
import json

from medicitas_etl.extraction.batch_registry import RawBatchRegistry, summarize_run
from medicitas_etl.metrics.etl_run import EtlRunStore, sync_etl_run_to_warehouse
from medicitas_etl.settings import PostgresSource, raw_root
from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.transform_load import ensure_warehouse_schema


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage etl_run metrics, recovery checkpoints, and non-overlap leases.")
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="Acquire non-overlap lease, clean incomplete raw dirs, and return checkpoint.")
    prep.add_argument("--run-id", required=True)
    prep.add_argument("--dag-id", required=True)
    prep.add_argument("--mode", default="incremental")
    prep.add_argument("--after-seq", type=int, default=None)
    prep.add_argument("--start-date", default=None)
    prep.add_argument("--end-date", default=None)
    prep.add_argument("--raw-root", default=raw_root())

    comp = sub.add_parser("complete", help="Mark etl_run as success and mirror metrics into wh.etl_run.")
    comp.add_argument("--run-id", required=True)
    comp.add_argument("--raw-root", default=raw_root())
    comp.add_argument("--rows-loaded", type=int, default=None)
    comp.add_argument("--skip-warehouse-sync", action="store_true")

    fail = sub.add_parser("fail", help="Mark etl_run as failed.")
    fail.add_argument("--run-id", required=True)
    fail.add_argument("--error", required=True)

    sub.add_parser("list", help="List recent etl_run rows as JSON.")
    sub.add_parser("batches", help="List extracted raw batches, their windows and whether the warehouse applied them.")

    args = parser.parse_args()
    meta = PostgresSource.olap_meta_from_env()
    store = EtlRunStore(meta)
    registry = RawBatchRegistry(meta)

    if args.command == "prepare":
        prepared = store.prepare_run(
            run_id=args.run_id,
            dag_id=args.dag_id,
            mode=args.mode,
            explicit_after_seq=args.after_seq,
            date_range_start=args.start_date,
            date_range_end=args.end_date,
            raw_root=args.raw_root,
        )
        print(json.dumps(dataclasses.asdict(prepared)))
        return

    if args.command == "complete":
        run = summarize_run(registry.batches_for_run(args.run_id), registry.checkpoint())
        rows_loaded = args.rows_loaded
        if not args.skip_warehouse_sync:
            spark = build_spark("medicitas-sync-etl-run", enable_hive=True)
            try:
                ensure_warehouse_schema(spark)
                if rows_loaded is None:
                    rows_loaded = int(spark.table("wh.fact_appointment").count())
                result = store.complete_run(
                    run_id=args.run_id,
                    batch_id=run.batch_id,
                    window_after=run.window_after,
                    window_cut=run.window_cut,
                    rows_extracted=run.rows_extracted,
                    rows_loaded=rows_loaded,
                )
                mirrored = sync_etl_run_to_warehouse(spark, store.fetch_all())
                result["warehouse_etl_run_rows"] = mirrored
            finally:
                spark.stop()
        else:
            result = store.complete_run(
                run_id=args.run_id,
                batch_id=run.batch_id,
                window_after=run.window_after,
                window_cut=run.window_cut,
                rows_extracted=run.rows_extracted,
                rows_loaded=rows_loaded or 0,
            )
        result["raw_batches_applied"] = registry.mark_applied(args.run_id)
        print(json.dumps(result, default=str))
        return

    if args.command == "fail":
        store.fail_run(args.run_id, args.error)
        print(json.dumps({"run_id": args.run_id, "status": "failed"}))
        return

    if args.command == "list":
        print(json.dumps(store.fetch_all(), default=str, indent=2))
        return

    if args.command == "batches":
        registry.ensure_table()
        print(json.dumps(registry.fetch_all(), default=str, indent=2))


if __name__ == "__main__":
    main()
