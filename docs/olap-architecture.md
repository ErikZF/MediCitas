# Stage 2 architecture: from OLTP to the dashboard

**English** · [Español](olap-architecture.es.md)

Stage 2 adds an analytical layer next to the Stage 1 services without touching how they work.
Airflow extracts committed changes from the three OLTP databases in batches, PySpark turns them
into a star schema in Parquet, Hive Metastore keeps the catalog, and Superset reads it through
Spark Thrift Server.

```mermaid
flowchart LR
    subgraph stage1["private_net · Stage 1"]
        api["edge-gateway and services"]
        app[("appointments_db")]
        cli[("clinics_db")]
        usr[("users_db")]
        api --> app
        api --> cli
        api --> usr
    end
    subgraph stage2["olap_net · Stage 2"]
        airflow["Airflow 3.4 + PySpark 3.5.10"]
        raw[/"raw zone: Parquet + manifest"/]
        wh[/"warehouse: Parquet by scheduled_month"/]
        hms["Hive Metastore 3.1.3"]
        meta[("db_olap_meta")]
        thrift["Spark Thrift Server 3.5.10"]
        superset["Superset 6.1.0"]
    end
    app -->|"olap_reader, read only"| airflow
    cli -->|"olap_reader, read only"| airflow
    usr -->|"olap_reader, read only"| airflow
    airflow --> raw
    raw --> airflow
    airflow --> wh
    airflow --> hms
    hms --> meta
    thrift --> hms
    thrift --> wh
    superset --> thrift
    superset --> meta
    viewer(["clinic account"]) --> superset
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
