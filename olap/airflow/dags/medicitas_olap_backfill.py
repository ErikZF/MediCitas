"""MediCitas OLAP Backfill DAG: reprocess arbitrary date or change_seq ranges without overlapping live ETL."""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta
from typing import Any

from airflow import DAG

try:
    from airflow.sdk import Param
except ImportError:
    from airflow.models.param import Param  # type: ignore[no-redef]

try:
    from airflow.providers.standard.operators.bash import BashOperator
    from airflow.providers.standard.operators.python import PythonOperator
except ImportError:  # Airflow 2.x fallback
    from airflow.operators.bash import BashOperator  # type: ignore[no-redef]
    from airflow.operators.python import PythonOperator  # type: ignore[no-redef]

SPARK_JOBS_DIR = "/opt/airflow/spark_jobs"


def _run_etl_cli(args: list[str]) -> dict[str, Any]:
    proc = subprocess.run(
        ["python", f"{SPARK_JOBS_DIR}/etl_run_cli.py", *args],
        env={**os.environ, "PYTHONPATH": SPARK_JOBS_DIR},
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


def _prepare_backfill(**context: Any) -> dict[str, Any]:
    dag_run = context["dag_run"]
    conf = (dag_run.conf or {}) if dag_run else {}
    args = [
        "prepare",
        "--run-id", dag_run.run_id,
        "--dag-id", dag_run.dag_id,
        "--mode", "backfill",
        "--after-seq", str(int(conf.get("after_seq", 0))),
    ]
    if conf.get("start_date"):
        args.extend(["--start-date", str(conf["start_date"])])
    if conf.get("end_date"):
        args.extend(["--end-date", str(conf["end_date"])])
    return _run_etl_cli(args)


def _record_failure(context: dict[str, Any]) -> None:
    dag_run = context.get("dag_run")
    if not dag_run:
        return
    exc = context.get("exception")
    ti = context.get("task_instance")
    try:
        _run_etl_cli(["fail", "--run-id", dag_run.run_id, "--error", f"task={getattr(ti, 'task_id', 'unknown')} error={exc}"])
    except Exception:
        pass


default_args = {
    "owner": "medicitas-olap",
    "depends_on_past": False,
    "retries": 2,
    "retry_delay": timedelta(seconds=30),
    "retry_exponential_backoff": True,
    "max_retry_delay": timedelta(minutes=5),
    "execution_timeout": timedelta(minutes=20),
    "on_failure_callback": _record_failure,
}

with DAG(
    dag_id="medicitas_olap_backfill",
    description="On-demand date/sequence range backfill DAG sharing the etl_run non-overlap lease.",
    default_args=default_args,
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    max_active_tasks=2,
    params={
        "start_date": Param("2026-01-01", type="string", description="Inclusive YYYY-MM-DD local scheduled_date"),
        "end_date": Param("2026-12-31", type="string", description="Inclusive YYYY-MM-DD local scheduled_date"),
        "after_seq": Param(0, type="integer", description="Starting change_seq (0 = full historical extract)"),
    },
    tags=["medicitas", "olap", "backfill", "metrics"],
) as dag:
    prepare_backfill = PythonOperator(
        task_id="prepare_backfill_run",
        python_callable=_prepare_backfill,
    )

    extract_appointments = BashOperator(
        task_id="extract_appointments",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/extract_appointments.py "
            "--after {{ ti.xcom_pull(task_ids='prepare_backfill_run')['after_seq'] }} --run-id '{{ run_id }}'"
        ),
    )

    extract_dimensions = BashOperator(
        task_id="extract_dimensions",
        bash_command=f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/extract_dimensions.py",
    )

    transform_and_load_range = BashOperator(
        task_id="transform_and_load_range",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/transform_load_warehouse.py"
            "{% set prep = ti.xcom_pull(task_ids='prepare_backfill_run') %}"
            "{% if prep.get('date_range_start') %} --start-date {{ prep['date_range_start'] }}{% endif %}"
            "{% if prep.get('date_range_end') %} --end-date {{ prep['date_range_end'] }}{% endif %}"
        ),
    )

    finalize_backfill_metrics = BashOperator(
        task_id="finalize_backfill_metrics",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/etl_run_cli.py complete "
            "--run-id '{{ run_id }}'"
        ),
    )

    (
        prepare_backfill
        >> [extract_appointments, extract_dimensions]
        >> transform_and_load_range
        >> finalize_backfill_metrics
    )
