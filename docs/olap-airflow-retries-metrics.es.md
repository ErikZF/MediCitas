# DAGs en Airflow: Recuperación Automática, Backfills por Rango, Reintentos sin Solapamiento y Métricas `etl_run`

[English](olap-airflow-retries-metrics.md) · **Español**

Endurecimiento productivo de la orquestación OLAP en Apache Airflow para MediCitas: recuperación automática ante fallos, procesamiento por rangos de fechas o secuencias, reintentos sin solapamiento y métricas persistentes en `etl_run`.

## Capacidades Clave

| Capacidad | Implementación |
| --- | --- |
| **Ejecución y reintentos sin solapamiento** | Ambos DAGs fijan `max_active_runs=1` y adquieren un candado transaccional (`pg_advisory_xact_lock`) en `olap_meta.public.etl_run`, evitando solapamientos entre reintentos, corridas programadas y backfills. |
| **Recuperación automática** | `prepare_and_recover_run` retoma desde el último lote publicado en `raw_batch` ([olap-extraction](olap-extraction.es.md)), libera automáticamente corridas colgadas (>30 min) y limpia carpetas `raw` incompletas sin `manifest.json`. |
| **Reintentos con backoff exponencial** | Predeterminados: pipeline `retries=3`, backfill `retries=2`; ambos con espera inicial de 30 s, backoff exponencial y máximo de 5 min. La preparación del pipeline usa 1 reintento con espera de 15 s. `on_failure_callback` registra el error en `etl_run` y libera la reserva de ejecución. |
| **Soporte de rangos / backfill** | Tanto `medicitas_olap_pipeline` como `medicitas_olap_backfill` aceptan `start_date`, `end_date` (`YYYY-MM-DD`) y `after_seq`, reconstruyendo solo las particiones `scheduled_month` afectadas mediante el [protocolo de publicación](olap-publication.es.md). |
| **Métricas `etl_run`** | Persistidas en `olap_meta.public.etl_run` y espejadas en `wh.etl_run` (Spark/Hive Parquet) con `run_id`, `dag_id`, `mode`, `batch_id`, `attempt_number`, `status`, `started_at`, `finished_at`, `duration_seconds`, `window_after`, `window_cut`, `date_range_start`, `date_range_end`, `rows_extracted`, `rows_loaded` y `error_message`. |

## DAGs

1. **`medicitas_olap_pipeline`** (`olap/airflow/dags/medicitas_olap_pipeline.py`): Programado cada 15 minutos (`*/15 * * * *`).
   `prepare_and_recover_run` → `[extract_appointments, extract_dimensions]` → `transform_and_load_warehouse` → `verify_warehouse_counts` → `finalize_etl_run_metrics`.
2. **`medicitas_olap_backfill`** (`olap/airflow/dags/medicitas_olap_backfill.py`): DAG bajo demanda para reprocesar rangos con parámetros (`start_date`, `end_date`, `after_seq`).

## Ejecución y Verificación

```bash
# Recrear el contenedor airflow para cargar las variables OLAP_META_*
docker compose --profile olap up -d airflow

# Ejecutar el DAG principal
docker compose exec airflow airflow dags test medicitas_olap_pipeline

# Ejecutar un backfill para un rango de fechas específico
docker compose exec airflow airflow dags test medicitas_olap_backfill \
  --conf '{"start_date": "2026-11-01", "end_date": "2026-11-30", "after_seq": 0}'

# Consultar las métricas etl_run
docker compose exec airflow bash -c "PYTHONPATH=/opt/airflow/spark_jobs python /opt/airflow/spark_jobs/etl_run_cli.py list"
```

## Permisos del volumen compartido

El Metastore crea las carpetas de las tablas en `/data/medicitas/warehouse` como el usuario `hive`
(uid `1000`) y Airflow las sobrescribe. Por eso `airflow` corre con `user: "1000:0"` (la imagen de
Airflow admite cualquier uid con grupo `0`) y `olap-volume-init` deja el volumen con dueño `1000:0`
antes de que arranquen. Sin esto, la tarea `transform_and_load_warehouse` falla con
`Unable to clear output directory`. Un `umask` no sirve: Hadoop 3.3 asigna los permisos de las
carpetas sin respetar `fs.permissions.umask-mask`.

```bash
docker compose exec -T airflow id -u                                 # 1000
docker compose exec -T airflow ls -ln /data/medicitas/warehouse/wh.db # dueño 1000
```
