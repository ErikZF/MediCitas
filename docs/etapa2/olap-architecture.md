# Stage 2 architecture: from OLTP to the dashboard

**English** · [Español](olap-architecture.es.md)

Stage 2 adds an analytical layer next to the Stage 1 services without touching how they work.
Airflow extracts committed changes from the three OLTP databases in batches, PySpark turns them
into a star schema in Parquet, Hive Metastore keeps the catalog, and Superset reads it through
Spark Thrift Server.

```mermaid
flowchart LR
    subgraph stage1["private_net · Stage 1 (OLTP)"]
        direction TB
        api("OLTP Services")
        app[("appointments_db")]
        cli[("clinics_db")]
        usr[("users_db")]
        api --> app
        api --> cli
        api --> usr
    end

    subgraph stage2["olap_net · Stage 2 (OLAP)"]
        airflow[["Airflow + PySpark<br/>(ETL Pipeline)"]]

        subgraph vol["Shared Storage"]
            raw[("Raw Zone<br/>(Parquet)")]
            wh[("Warehouse<br/>(Star Schema)")]
        end

        subgraph cat["Catalog & Metadata"]
            hms("Hive Metastore")
            meta[("Metadata DB<br/>(PostgreSQL)")]
            hms <-->|"catalog"| meta
        end

        thrift("Spark Thrift Server")
        superset("Apache Superset")
        viewer(["Clinic User (RLS)"])

        airflow <-->|"extract & read"| raw
        airflow ==>|"atomic publish"| wh
        airflow -.->|"register partitions"| hms
        airflow <-.->|"checkpoints & runs"| meta
        wh ==>|"read Parquet"| thrift
        hms <-.->|"schema lookup"| thrift
        thrift ==>|"Spark SQL"| superset
        meta <-.->|"dashboards & RLS"| superset
        superset ==> viewer
    end

    app ==>|"read-only ETL"| airflow
    cli ==>|"read-only ETL"| airflow
    usr ==>|"read-only ETL"| airflow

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

## Components

| Service | Image / version | Host port | Networks | Keeps |
| --- | --- | --- | --- | --- |
| `db_olap_meta` | `postgres:16-alpine` | — | `olap_net` | Databases `metastore_spark35`, `airflow`, `superset`, `olap_meta` (`etl_run`, `raw_batch`) |
| `hive-metastore` | `apache/hive:3.1.3` | — | `olap_net` | Tables, partitions and locations, in `db_olap_meta` |
| `spark-thrift-server` | `apache/spark:3.5.10-python3` | 10000, UI 4040 | `olap_net` | Nothing of its own: reads the catalog and the Parquet files |
| `airflow` | `apache/airflow:slim-3.4.0-python3.11` + PySpark 3.5.10 | 8081 | `olap_net`, `private_net` | DAG runs in `db_olap_meta` |
| `superset` | `apache/superset:6.1.0` | 8088 | `olap_net` | Dashboards, roles, RLS rules and accounts in `db_olap_meta` |
| `olap-volume-init`, `olap-meta-init`, `warehouse-init`, `superset-init` | one-shot | — | `olap_net` | Permissions, metadata databases, warehouse schema, Superset setup |

Volumes: `olap_shared_data` (`/data/medicitas`: raw zone, warehouse, publication log) and
`pgdata_olap_meta`. Both survive `docker compose down`; `down -v` deletes them.

## One batch, end to end

1. **Cut.** `etl_freeze_cut()` waits for in-flight appointment writes and returns the highest
   `change_seq` ([extraction](olap-extraction.md)).
2. **Extraction.** PySpark reads only the contract columns in `(checkpoint, cut]` and the clinic,
   service and professional dimensions, and publishes a raw batch with `_SUCCESS` and a manifest.
   `olap_meta.raw_batch` records it.
3. **Transformation.** Deduplication by version, time zones, quarantine of invalid rows with a
   reason ([quarantine](olap-quarantine.md)), professional history (SCD2) and reschedule links.
4. **Publication.** Only the affected months are staged, validated and switched with
   `ALTER TABLE ... SET LOCATION` behind a gate view, with recovery after a failure
   ([publication](olap-publication.md)).
5. **Dashboard.** Superset queries the KPI views through Spark Thrift Server; each clinic account
   sees only its clinic ([Superset](olap-superset-security.md)).

## Trust boundaries

- Only Airflow joins `private_net`, and only with `olap_reader`, which reads selected columns and
  cannot write.
- Superset and Spark Thrift Server have no route to the OLTP databases.
- The warehouse volume, the metastore and `db_olap_meta` are not published to end users. The
  Airflow, Spark and Superset admin consoles are for the evaluator.
- Secrets come from `.env`, which git ignores.

## Startup and cleanup

```bash
docker compose --profile olap up --build -d
docker compose --profile olap ps -a
docker compose exec airflow airflow dags test medicitas_olap_pipeline
docker compose --profile olap down        # keeps the volumes
docker compose --profile olap down -v     # also deletes data and catalogs
```
