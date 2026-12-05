# Partition publication and recovery (E2-4, E2-8, CA3, CA4)

**English** · [Español](olap-publication.es.md)

Each run applies only pending batches and rebuilds only the affected months of
`wh.fact_appointment`. Nothing visible is overwritten: publishing changes locations in the Metastore.
Code: `olap/spark/jobs/medicitas_etl/warehouse/publication.py` and `fact_merge.py`.

## What is applied

| Mode | Appointment batches | When |
| --- | --- | --- |
| Incremental (default) | Pending in `olap_meta.public.raw_batch` (`applied_at IS NULL`) | Scheduled DAG |
| Period | Every complete batch, filtered by `--start-date`/`--end-date` | `medicitas_olap_backfill` DAG |
| Explicit | `--appointment-batch` (repeatable) | Manual |

`merge_fact_changes` combines what is published in the affected months with the changes and keeps the
highest `source_version` per appointment (tie: the change wins). Affected months = new months of the
changes ∪ months where those appointments were published, so an appointment that changes month leaves
its previous partition. Unchanged appointments are kept. Dimensions are rebuilt whole with stable
surrogate keys; `dim_date` and `wh.quarantine_appointment` add to what exists.

## Protocol

```
warehouse/_staging/<publication>/fact_appointment/scheduled_month=YYYY-MM/   affected partitions
warehouse/_staging/<publication>/dim_clinic/ ... quarantine_appointment/     small tables
warehouse/_publications/<publication>.json                                   log
```

1. **Stage**: write everything under `_staging`, never over a visible location.
2. **Validate** before publishing: rows re-read per target, unique appointment, required fields, every
   fact key exists in its dimension and no appointment is still published in an unaffected month.
   On failure the staging is removed and nothing visible changes.
3. **Log** the publication (`staged`) with each target: table, partition, location, expected rows.
4. **Close the gate** (`publishing`): `wh.v_publication_gate` starts raising
   `Warehouse publication <id> in progress`. `wh.v_appointment_detail` and `wh.v_last_successful_load`
   cross it, so every KPI view and Superset fail instead of reading partial data.
5. **Publish** target by target with `ALTER TABLE ... [PARTITION ...] SET LOCATION`, saving the previous
   location first and `published: true` afterwards.
6. **Verify** the rows read through the tables against the expected ones.
7. **Complete** (`completed`), **open the gate** and prune old locations: current ones and those replaced
   by the latest publication are kept.

The OLTP is not involved: only analytical queries are blocked.

## Recovery

Every `transform_and_load` run first calls `WarehousePublisher.recover()`:

| Found | Action |
| --- | --- |
| `staged`/`publishing` publication with all its files | Finishes it (the `SET LOCATION`s are idempotent) and opens the gate |
| Unfinished publication missing files | Points published targets back to their previous location (`rolled_back`) and opens the gate |
| None pending and gate closed | Opens the gate |

Until it is completed or rolled back, queries stay blocked.

## Caching

- Spark in Airflow uses a new session per task: it always reads the current locations.
- Partitions are resolved in the Metastore on every query, so a partition `SET LOCATION` is seen at
  once. For unpartitioned tables, Spark Thrift Server refreshes its metadata every 30 s
  (`spark.sql.metadataCacheTTLSeconds=30`) and the previous location is kept until the next
  publication, so a late read sees the whole previous version, never deleted files.
- Superset caching is covered in the dashboard guide.

## Tests (`olap/spark/tests/test_publication.py`)

| Test | Covers |
| --- | --- |
| Initial load visible and gate open | E2-4 |
| A change rebuilds only its month and keeps the rest (other months' location untouched) | E2-4, E2-8 |
| An appointment that changes month leaves the previous partition | E2-8 |
| An older version never reverts a newer one | E2-8, CA5 |
| Repeating the same change leaves facts identical | CA3 |
| Invalid staging never touches visible data | E2-8 |
| Interrupted publication: queries blocked until recovery, no unrelated appointment disappears | CA4 |
| Recovery rolls back when staged files are missing | CA4 |
| Pruning keeps current and previous locations | E2-8 |

```bash
docker compose exec -T airflow ls /data/medicitas/warehouse/_publications
docker compose exec -T airflow cat /data/medicitas/warehouse/_publications/<publication>.json
```
