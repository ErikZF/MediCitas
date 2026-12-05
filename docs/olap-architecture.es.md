# Arquitectura de la Etapa 2: del OLTP al dashboard

[English](olap-architecture.md) · **Español**

La Etapa 2 agrega una capa analítica junto a los servicios de la Etapa 1 sin cambiar cómo
funcionan. Airflow extrae por lotes los cambios confirmados de las tres bases OLTP, PySpark los
convierte en un esquema estrella en Parquet, Hive Metastore guarda el catálogo y Superset lo lee a
través de Spark Thrift Server.

```mermaid
flowchart LR
    subgraph stage1["private_net · Etapa 1"]
        api["edge-gateway y servicios"]
        app[("appointments_db")]
        cli[("clinics_db")]
        usr[("users_db")]
        api --> app
        api --> cli
        api --> usr
    end
    subgraph stage2["olap_net · Etapa 2"]
        airflow["Airflow 3.4 + PySpark 3.5.10"]
        raw[/"zona cruda: Parquet + manifiesto"/]
        wh[/"warehouse: Parquet por scheduled_month"/]
        hms["Hive Metastore 3.1.3"]
        meta[("db_olap_meta")]
        thrift["Spark Thrift Server 3.5.10"]
        superset["Superset 6.1.0"]
    end
    app -->|"olap_reader, solo lectura"| airflow
    cli -->|"olap_reader, solo lectura"| airflow
    usr -->|"olap_reader, solo lectura"| airflow
    airflow --> raw
    raw --> airflow
    airflow --> wh
    airflow --> hms
    hms --> meta
    thrift --> hms
    thrift --> wh
    superset --> thrift
    superset --> meta
    viewer(["cuenta de clínica"]) --> superset
```

## Componentes

| Servicio | Imagen / versión | Puerto del host | Redes | Guarda |
| --- | --- | --- | --- | --- |
| `db_olap_meta` | `postgres:16-alpine` | — | `olap_net` | Bases `metastore_spark35`, `airflow`, `superset`, `olap_meta` (`etl_run`, `raw_batch`) |
| `hive-metastore` | `apache/hive:3.1.3` | — | `olap_net` | Tablas, particiones y ubicaciones, en `db_olap_meta` |
| `spark-thrift-server` | `apache/spark:3.5.10-python3` | 10000, UI 4040 | `olap_net` | Nada propio: lee el catálogo y los Parquet |
| `airflow` | `apache/airflow:slim-3.4.0-python3.11` + PySpark 3.5.10 | 8081 | `olap_net`, `private_net` | Ejecuciones de DAG en `db_olap_meta` |
| `superset` | `apache/superset:6.1.0` | 8088 | `olap_net` | Dashboards, roles, reglas RLS y cuentas en `db_olap_meta` |
| `olap-volume-init`, `olap-meta-init`, `warehouse-init`, `superset-init` | de una sola vez | — | `olap_net` | Permisos, bases de metadatos, esquema del warehouse, configuración de Superset |

Volúmenes: `olap_shared_data` (`/data/medicitas`: zona cruda, warehouse, registro de publicaciones)
y `pgdata_olap_meta`. Ambos sobreviven a `docker compose down`; `down -v` los borra.

## Un lote, de punta a punta

1. **Corte.** `etl_freeze_cut()` espera las escrituras de citas en curso y devuelve el
   `change_seq` más alto ([extracción](olap-extraction.es.md)).
2. **Extracción.** PySpark lee solo las columnas del contrato en `(punto de control, corte]` y las
   dimensiones de clínica, servicio y profesional, y publica un lote crudo con `_SUCCESS` y
   manifiesto. `olap_meta.raw_batch` lo registra.
3. **Transformación.** Deduplicación por versión, zonas horarias, cuarentena con motivo de las filas
   inválidas ([cuarentena](olap-quarantine.es.md)), historia de profesionales (SCD2) y enlaces de
   reprogramación.
4. **Publicación.** Solo los meses afectados se preparan, validan y cambian con
   `ALTER TABLE ... SET LOCATION` detrás de una vista compuerta, con recuperación tras una falla
   ([publicación](olap-publication.es.md)).
5. **Dashboard.** Superset consulta las vistas de indicadores a través de Spark Thrift Server; cada
   cuenta de clínica ve solo su clínica ([Superset](olap-superset-security.es.md)).

## Fronteras de confianza

- Solo Airflow entra a `private_net`, y solo con `olap_reader`, que lee columnas seleccionadas y no
  puede escribir.
- Superset y Spark Thrift Server no tienen ruta a las bases OLTP.
- El volumen del warehouse, el metastore y `db_olap_meta` no se publican a usuarios finales. Las
  consolas de Airflow, Spark y Superset son del evaluador.
- Los secretos vienen del `.env`, que git ignora.

## Arranque y limpieza

```bash
docker compose --profile olap up --build -d
docker compose --profile olap ps -a
docker compose exec airflow airflow dags test medicitas_olap_pipeline
docker compose --profile olap down        # conserva los volúmenes
docker compose --profile olap down -v     # también borra datos y catálogos
```
