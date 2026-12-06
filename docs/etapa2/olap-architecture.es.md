# Arquitectura de la Etapa 2: del OLTP al dashboard

[English](olap-architecture.md) · **Español**

La Etapa 2 agrega una capa analítica junto a los servicios de la Etapa 1 sin cambiar cómo
funcionan. Airflow extrae por lotes los cambios confirmados de las tres bases OLTP, PySpark los
convierte en un esquema estrella en Parquet, Hive Metastore guarda el catálogo y Superset lo lee a
través de Spark Thrift Server.

```mermaid
flowchart LR
    subgraph stage1["private_net · Etapa 1 (OLTP)"]
        direction TB
        api("Servicios OLTP")
        app[("appointments_db")]
        cli[("clinics_db")]
        usr[("users_db")]
        api --> app
        api --> cli
        api --> usr
    end

    subgraph stage2["olap_net · Etapa 2 (OLAP)"]
        airflow[["Airflow + PySpark<br/>(Pipeline ETL)"]]

        subgraph vol["Almacenamiento compartido"]
            raw[("Zona cruda<br/>(Parquet)")]
            wh[("Warehouse<br/>(Esquema estrella)")]
        end

        subgraph cat["Catálogo y metadatos"]
            hms("Hive Metastore")
            meta[("BD de metadatos<br/>(PostgreSQL)")]
            hms <-->|"catálogo"| meta
        end

        thrift("Spark Thrift Server")
        superset("Apache Superset")
        viewer(["Usuario de clínica (RLS)"])

        airflow <-->|"extrae y lee"| raw
        airflow ==>|"publicación atómica"| wh
        airflow -.->|"registra particiones"| hms
        airflow <-.->|"checkpoints y corridas"| meta
        wh ==>|"lee Parquet"| thrift
        hms <-.->|"consulta esquema"| thrift
        thrift ==>|"Spark SQL"| superset
        meta <-.->|"dashboards y RLS"| superset
        superset ==> viewer
    end

    app ==>|"ETL solo lectura"| airflow
    cli ==>|"ETL solo lectura"| airflow
    usr ==>|"ETL solo lectura"| airflow

    linkStyle default stroke:#3b82f6,stroke-width:2px

    style stage1 fill:none,stroke:#94a3b8,stroke-width:1.5px
    style stage2 fill:none,stroke:#0d9488,stroke-width:1.5px
    style vol fill:none,stroke:#d97706,stroke-width:1px
    style cat fill:none,stroke:#16a34a,stroke-width:1px

    classDef actor fill:#f1f5f9,stroke:#475569,stroke-width:1.5px,color:#0f172a
    classDef svc fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#0f172a
    classDef db fill:#dcfce7,stroke:#15803d,stroke-width:1.5px,color:#052e16
    classDef etl fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#042f2e
    classDef storage fill:#fef3c7,stroke:#b45309,stroke-width:1.5px,color:#451a03
    classDef bi fill:#e0e7ff,stroke:#4338ca,stroke-width:1.5px,color:#1e1b4b

    class viewer actor
    class api svc
    class app,cli,usr,meta db
    class airflow,hms,thrift etl
    class raw,wh storage
    class superset bi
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
