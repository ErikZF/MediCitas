"""First MediCitas OLAP Airflow DAG: Extract -> Transform -> Load -> Verify."""
from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG

try:
    from airflow.providers.standard.operators.bash import BashOperator
except ImportError:  # Airflow 2.x fallback
    from airflow.operators.bash import BashOperator  # type: ignore[no-redef]

SPARK_JOBS_DIR = "/opt/airflow/spark_jobs"

default_args = {
    "owner": "medicitas-olap",
    "depends_on_past": False,
    "retries": 1,
    "retry_delay": timedelta(minutes=1),
}

with DAG(
    dag_id="medicitas_olap_pipeline",
    description="Extract OLTP appointments & dimensions, transform into Parquet star schema, and verify status counts.",
    default_args=default_args,
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["medicitas", "olap", "etl"],
) as dag:
    extract_appointments = BashOperator(
        task_id="extract_appointments",
        bash_command=(
            f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/extract_appointments.py "
            "--after {{ dag_run.conf.get('after', 0) if dag_run and dag_run.conf else 0 }}"
        ),
    )

    extract_dimensions = BashOperator(
        task_id="extract_dimensions",
        bash_command=f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/extract_dimensions.py",
    )

    transform_and_load_warehouse = BashOperator(
        task_id="transform_and_load_warehouse",
        bash_command=f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/transform_load_warehouse.py",
    )

    verify_warehouse_counts = BashOperator(
        task_id="verify_warehouse_counts",
        bash_command=f"PYTHONPATH={SPARK_JOBS_DIR} python {SPARK_JOBS_DIR}/verify_warehouse_status_counts.py",
    )

    [extract_appointments, extract_dimensions] >> transform_and_load_warehouse >> verify_warehouse_counts
