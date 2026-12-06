# Primer DAG OLAP en Airflow y Primer Gráfico en Superset

[English](olap-first-dag-superset.md) · **Español**

Orquestación de punta a punta del primer flujo OLAP de MediCitas en Apache Airflow (`Extracción → Transformación → Carga → Verificación`) y aprovisionamiento automático del primer gráfico en Apache Superset (**Appointments by Status**).

## Flujo del Pipeline

```text
PostgreSQL OLTP (olap_reader, solo lectura)
  ├── appointments_db ──► extract_appointments.py ──► /data/medicitas/raw/appointment/<batch>/
  └── clinics_db y users_db ──► extract_dimensions.py ──► /data/medicitas/raw/dimensions/<snapshot>/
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
                                                       Gráfico "Appointments by Status"
```

## Componentes

| Archivo | Propósito |
| --- | --- |
| `olap/spark/jobs/extract_dimensions.py` | Extrae instantáneas sin PII de `clinic`, `specialty`, `service` y `professional` (nunca lee `patient`, `app_user` ni `clinical_note`). |
| `olap/spark/jobs/medicitas_etl/warehouse/transform_load.py` | Deduplica citas conservando la mayor `version`, convierte fechas a la `time_zone` local de cada clínica, genera llaves subrogadas y carga las tablas Parquet `wh.*`. |
| `olap/spark/jobs/transform_load_warehouse.py` | Punto de entrada CLI para la transformación y carga con PySpark. |
| `olap/spark/jobs/verify_warehouse_status_counts.py` | Verifica ausencia de columnas PII prohibidas e imprime el conteo de citas por `status`. |
| `olap/airflow/dags/medicitas_olap_pipeline.py` | DAG de Airflow `medicitas_olap_pipeline` que encadena extracción, transformación/carga y verificación. |
| `olap/superset/provision_first_chart.py` | Registra de forma idempotente la conexión a Spark Thrift Server, el dataset `wh.v_appointment_detail`, el gráfico **Appointments by Status** y el dashboard **MediCitas OLAP Overview** en Superset. |

## Ejecución y Verificación

```bash
# 1. Levantar la pila OLTP + OLAP
docker compose --profile olap up -d --build

# 2. Ejecutar el DAG en Airflow (o desde la UI en http://localhost:8081)
docker compose exec airflow airflow dags unpause medicitas_olap_pipeline
docker compose exec airflow airflow dags test medicitas_olap_pipeline

# 3. Aprovisionar y verificar el primer gráfico en Superset (http://localhost:8088)
docker compose exec superset python /app/superset_bootstrap/provision_first_chart.py --verify

# 4. Ejecutar pruebas unitarias de PySpark dentro del contenedor Airflow
docker compose exec airflow bash -c "cd /opt/airflow/spark_jobs && PYTHONPATH=. pytest"
```

Tras el paso 3, abre `http://localhost:8088/superset/dashboard/medicitas-olap-overview/` (credenciales por defecto en `.env`: `admin` / `admin`) para ver el gráfico **Appointments by Status** con las cantidades exactas por estado (`booked`, `attended`, `no_show`, `cancelled`, `rescheduled`).
