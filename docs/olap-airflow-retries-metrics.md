# Airflow DAGs: Automatic Recovery, Range Backfills, Non-Overlapping Retries & `etl_run` Metrics

**English** · [Español](olap-airflow-retries-metrics.es.md)

Production hardening for MediCitas OLAP Airflow orchestration: automatic recovery after failures, date/sequence range reprocessing, non-overlapping retries, and persistent `etl_run` observability metrics.

## Key Capabilities

| Capability | Implementation |
| --- | --- |
| **Non-overlapping execution & retries** | Both DAGs set `max_active_runs=1` and acquire a PostgreSQL advisory-locked lease (`pg_advisory_xact_lock`) in `olap_meta.public.etl_run`, preventing overlaps between retries, scheduled runs, and backfills. |
| **Automatic recovery** | `prepare_and_recover_run` resumes from the last published batch in `raw_batch` ([olap-extraction](olap-extraction.md)), auto-expires stale crashed leases (>30 min), and removes incomplete raw directories lacking `manifest.json`. |
| **Exponential-backoff retries** | Defaults: pipeline `retries=3`, backfill `retries=2`; both start at 30 s, use exponential backoff and cap at 5 min. Pipeline preparation uses 1 retry with a 15 s delay. `on_failure_callback` records the error in `etl_run` and releases the run lease. |
| **Data range / backfill support** | Both `medicitas_olap_pipeline` and `medicitas_olap_backfill` accept `start_date`, `end_date` (`YYYY-MM-DD`), and `after_seq`, rebuilding only the affected `scheduled_month` partitions through the [publication protocol](olap-publication.md). |
| **`etl_run` metrics** | Persisted in `olap_meta.public.etl_run` and mirrored into `wh.etl_run` (Spark/Hive Parquet) with `run_id`, `dag_id`, `mode`, `batch_id`, `attempt_number`, `status`, `started_at`, `finished_at`, `duration_seconds`, `window_after`, `window_cut`, `date_range_start`, `date_range_end`, `rows_extracted`, `rows_loaded`, and `error_message`. |

## DAGs

1. **`medicitas_olap_pipeline`** (`olap/airflow/dags/medicitas_olap_pipeline.py`): Scheduled every 15 minutes (`*/15 * * * *`).
   `prepare_and_recover_run` → `[extract_appointments, extract_dimensions]` → `transform_and_load_warehouse` → `verify_warehouse_counts` → `finalize_etl_run_metrics`.
2. **`medicitas_olap_backfill`** (`olap/airflow/dags/medicitas_olap_backfill.py`): On-demand range backfill DAG with UI parameters (`start_date`, `end_date`, `after_seq`).

## Run & Verify

```bash
# Recreate airflow container so OLAP_META_* env vars are loaded
docker compose --profile olap up -d airflow

# Run the scheduled pipeline DAG
docker compose exec airflow airflow dags test medicitas_olap_pipeline

# Run a targeted date-range backfill
docker compose exec airflow airflow dags test medicitas_olap_backfill \
  --conf '{"start_date": "2026-11-01", "end_date": "2026-11-30", "after_seq": 0}'

# Inspect etl_run metrics
docker compose exec airflow bash -c "PYTHONPATH=/opt/airflow/spark_jobs python /opt/airflow/spark_jobs/etl_run_cli.py list"
```

## Shared volume permissions

The Metastore creates the table folders under `/data/medicitas/warehouse` as user `hive`
(uid `1000`) and Airflow overwrites them. So `airflow` runs with `user: "1000:0"` (the Airflow
image supports any uid with group `0`) and `olap-volume-init` gives the volume owner `1000:0`
before they start. Without it, `transform_and_load_warehouse` fails with
`Unable to clear output directory`. A `umask` does not help: Hadoop 3.3 sets folder permissions
without honoring `fs.permissions.umask-mask`.

```bash
docker compose exec -T airflow id -u                                 # 1000
docker compose exec -T airflow ls -ln /data/medicitas/warehouse/wh.db # owner 1000
```
