# First OLAP Airflow DAG & Superset Chart

**English** · [Español](olap-first-dag-superset.es.md)

End-to-end orchestration of the first MediCitas OLAP pipeline in Apache Airflow (`Extract → Transform → Load → Verify`) and automated provisioning of the first chart in Apache Superset (**Appointments by Status**).

## Pipeline Flow

```text
OLTP Postgres (olap_reader, read-only)
  ├── appointments_db ──► extract_appointments.py ──► /data/medicitas/raw/appointment/<batch>/
  └── clinics_db & users_db ──► extract_dimensions.py ──► /data/medicitas/raw/dimensions/<snapshot>/
                                        │
                                        ▼
                         transform_load_warehouse.py (PySpark + Hive Metastore)
                                        │
                                        ▼
                    wh.dim_date, wh.dim_clinic, wh.dim_service,
                    wh.dim_professional, wh.fact_appointment,
                    wh.v_appointment_detail (Parquet)
                                        │
                                        ▼
                      Spark Thrift Server (:10000) ──► Apache Superset (:8088)
                                                       "Appointments by Status" chart
```

## Components

| File | Purpose |
| --- | --- |
| `olap/spark/jobs/extract_dimensions.py` | Extracts privacy-safe `clinic`, `specialty`, `service`, and `professional` snapshots (never reads `patient`, `app_user`, or `clinical_note`). |
| `olap/spark/jobs/medicitas_etl/warehouse/transform_load.py` | Deduplicates appointments by highest `version`, converts timestamps to each clinic's local `time_zone`, builds surrogate keys, and loads `wh.*` Parquet tables. |
| `olap/spark/jobs/transform_load_warehouse.py` | CLI entrypoint for the PySpark transform-and-load step. |
| `olap/spark/jobs/verify_warehouse_status_counts.py` | Verifies zero forbidden PII columns and prints appointment counts grouped by `status`. |
| `olap/airflow/dags/medicitas_olap_pipeline.py` | Airflow DAG `medicitas_olap_pipeline` chaining extraction, transformation/load, and verification. |
| `olap/superset/provision_first_chart.py` | Idempotently registers the Spark Thrift Server connection, `wh.v_appointment_detail` dataset, **Appointments by Status** chart, and **MediCitas OLAP Overview** dashboard in Superset. |

## Run & Verify

```bash
# 1. Start the OLTP + OLAP stack
docker compose --profile olap up -d --build

# 2. Trigger the Airflow DAG (or click Trigger DAG in http://localhost:8081)
docker compose exec airflow airflow dags unpause medicitas_olap_pipeline
docker compose exec airflow airflow dags test medicitas_olap_pipeline

# 3. Provision and verify the first Superset chart (http://localhost:8088)
docker compose exec superset python /app/superset_bootstrap/provision_first_chart.py --verify

# 4. Run PySpark unit tests inside the Airflow container
docker compose exec airflow bash -c "cd /opt/airflow/spark_jobs && PYTHONPATH=. pytest"
```

After running step 3, open `http://localhost:8088/superset/dashboard/medicitas-olap-overview/` (default credentials in `.env`: `admin` / `admin`) to view the **Appointments by Status** chart showing exact totals per status (`booked`, `attended`, `no_show`, `cancelled`, `rescheduled`).
