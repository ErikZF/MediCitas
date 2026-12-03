from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

from medicitas_etl.metrics.etl_run import EtlRunStore, sync_etl_run_to_warehouse
from medicitas_etl.settings import PostgresSource, raw_root
from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.transform_load import ensure_warehouse_schema, list_completed_batches


def _latest_appointment_window(raw_dir: Path) -> tuple[str | None, int, int, int]:
    batches = list_completed_batches(raw_dir / "appointment")
    if not batches:
        return None, 0, 0, 0
    latest_manifest = json.loads((batches[-1] / "manifest.json").read_text(encoding="utf-8"))
    window = latest_manifest.get("window", {})
    return (
        latest_manifest.get("batch_id"),
        int(window.get("after_change_seq", 0)),
        int(window.get("cut_change_seq", 0)),
        int(latest_manifest.get("row_count", 0)),
    )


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

    args = parser.parse_args()
    store = EtlRunStore(PostgresSource.olap_meta_from_env())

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
        batch_id, window_after, window_cut, rows_extracted = _latest_appointment_window(Path(args.raw_root))
        rows_loaded = args.rows_loaded
        if not args.skip_warehouse_sync:
            spark = build_spark("medicitas-sync-etl-run", enable_hive=True)
            try:
                ensure_warehouse_schema(spark)
                if rows_loaded is None:
                    rows_loaded = int(spark.table("wh.fact_appointment").count())
                result = store.complete_run(
                    run_id=args.run_id,
                    batch_id=batch_id,
                    window_after=window_after,
                    window_cut=window_cut,
                    rows_extracted=rows_extracted,
                    rows_loaded=rows_loaded,
                )
                mirrored = sync_etl_run_to_warehouse(spark, store.fetch_all())
                result["warehouse_etl_run_rows"] = mirrored
            finally:
                spark.stop()
        else:
            result = store.complete_run(
                run_id=args.run_id,
                batch_id=batch_id,
                window_after=window_after,
                window_cut=window_cut,
                rows_extracted=rows_extracted,
                rows_loaded=rows_loaded or 0,
            )
        print(json.dumps(result, default=str))
        return

    if args.command == "fail":
        store.fail_run(args.run_id, args.error)
        print(json.dumps({"run_id": args.run_id, "status": "failed"}))
        return

    if args.command == "list":
        print(json.dumps(store.fetch_all(), default=str, indent=2))


if __name__ == "__main__":
    main()
