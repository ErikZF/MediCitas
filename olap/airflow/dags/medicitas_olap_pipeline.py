"""MediCitas OLAP Airflow DAG: scheduled incremental ETL with recovery, non-overlapping retries, and etl_run metrics."""
from __future__ import annotations

import json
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
    cmd = ["python", f"{SPARK_JOBS_DIR}/etl_run_cli.py", *args]
    proc = subprocess.run(
        cmd,
        env={**__import__("os").environ, "PYTHONPATH": SPARK_JOBS_DIR},
        capture_output=True,
        text=True,
        check=True,
    )
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1]) if lines else {}


def _prepare_and_recover(**context: Any) -> dict[str, Any]:
    dag_run = context["dag_run"]
    conf = (dag_run.conf or {}) if dag_run else {}
    args = [
        "prepare",
        "--run-id", dag_run.run_id,
        "--dag-id", dag_run.dag_id,
        "--mode", str(conf.get("mode", "incremental")),
    ]
    if conf.get("after_seq") is not None:
        args.extend(["--after-seq", str(int(conf["after_seq"]))])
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
    msg = f"task={getattr(ti, 'task_id', 'unknown')} error={exc}"
    try:
        _run_etl_cli(["fail", "--run-id", dag_run.run_id, "--error", msg])
    except Exception:
        pass


default_args = {
    "owner": "medicitas-olap",
    "depends_on_past": False,
    "retries": 3,
    "retry_delay": timedelta(seconds=30),
    "retry_exponential_backoff": True,
    "max_retry_delay": timedelta(minutes=5),
    "execution_timeout": timedelta(minutes=15),
    "on_failure_callback": _record_failure,
}

with DAG(
    dag_id="medicitas_olap_pipeline",
    description=(
        "Scheduled MediCitas OLAP ETL with automatic checkpoint recovery, "
        "non-overlapping retries, date-range support, and etl_run metrics."
    ),
    default_args=default_args,
    start_date=datetime(2026, 1, 1),
    schedule="*/15 * * * *",
    catchup=False,
    max_active_runs=1,
    max_active_tasks=2,
    params={
        "mode": Param("incremental", type="string", enum=["incremental", "full", "backfill"]),
        "after_seq": Param(None, type=["null", "integer"]),
        "start_date": Param(None, type=["null", "string"]),
        "end_date": Param(None, type=["null", "string"]),
    },
    tags=["medicitas", "olap", "etl", "metrics"],
) as dag:
    prepare_and_recover = PythonOperator(
        task_id="prepare_and_recover_run",
        python_callable=_prepare_and_recover,
        retries=1,
        retry_delay=timedelta(seconds=15),
    )

    extract_appointments = BashOperator(
        task_id="extract_appointments",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/extract_appointments.py "
            "--run-id '{{ run_id }}'"
            "{% set prep = ti.xcom_pull(task_ids='prepare_and_recover_run') %}"
            "{% if dag_run.conf and dag_run.conf.get('after_seq') is not none %} --after {{ prep['after_seq'] }}{% endif %}"
        ),
    )

    extract_dimensions = BashOperator(
        task_id="extract_dimensions",
        bash_command=f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/extract_dimensions.py",
    )

    transform_and_load_warehouse = BashOperator(
        task_id="transform_and_load_warehouse",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/transform_load_warehouse.py"
            "{% set prep = ti.xcom_pull(task_ids='prepare_and_recover_run') %}"
            "{% if prep.get('date_range_start') %} --start-date {{ prep['date_range_start'] }}{% endif %}"
            "{% if prep.get('date_range_end') %} --end-date {{ prep['date_range_end'] }}{% endif %}"
        ),
    )

    verify_warehouse_counts = BashOperator(
        task_id="verify_warehouse_counts",
        bash_command=f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/verify_warehouse_status_counts.py",
    )

    finalize_etl_run_metrics = BashOperator(
        task_id="finalize_etl_run_metrics",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/etl_run_cli.py complete "
            "--run-id '{{ run_id }}'"
        ),
    )

    (
        prepare_and_recover
        >> [extract_appointments, extract_dimensions]
        >> transform_and_load_warehouse
        >> verify_warehouse_counts
        >> finalize_etl_run_metrics
    )
