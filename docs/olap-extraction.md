# Batch extraction from the OLTP (Etapa 2)

**English** · [Español](olap-extraction.es.md)

How appointments leave `appointments_db` for the raw zone with no gaps and no duplicates
(E2-1, E2-2 and the first part of E2-3). Incremental loading with a persisted checkpoint
and recovery of interrupted batches build on this.

## What the OLTP adds

| Object | Where | Purpose |
| --- | --- | --- |
| `appointment.version` | `database/appointments/init.sql` | Committed changes of **one** appointment: 1 on insert, +1 per update. The warehouse keeps the highest, so a late copy never reverts a newer state (E2-5, E2-8). |
| `appointment.change_seq` | same | **Global** order of every change, from the sequence `appointment_change_seq`. It is the extraction window (E2-2). Unique index `idx_appointment_change_seq`. |
| `trg_appointment_version` | same | `BEFORE INSERT OR UPDATE`: stamps both columns inside the business transaction and ignores any value sent by the writer. |
| `etl_freeze_cut()` | same | Returns the **cut**: waits for in-flight writes, then reads `max(change_seq)`. Only `olap_reader` may execute it (`olap-reader.sql`). |
| `upgrade-olap-versioning.sql` | `database/updates/appointments/` | Brings an existing database to the same state. Repeatable. |

Both columns are **not** in `services/appointments-service/db/schema.ts`: the application
neither reads nor writes them, and Drizzle always lists columns explicitly.

## Why not `updated_at`

`now()` is the start of the transaction, not its commit. A transaction that starts first and
commits last lands behind a checkpoint that already moved on:

```
10:00:00  T1 starts, changes A           -> A.updated_at = 10:00:00 (not committed)
10:00:01  T2 changes B and commits       -> B.updated_at = 10:00:01
10:00:02  ETL reads B, checkpoint = 10:00:01
10:00:03  T1 commits A (10:00:00 < checkpoint): no later extraction sees it
```

Pausing writes does not fix it either: a transaction started before the pause that touches
the table after it carries an old `now()`. A tie-breaker on the id solves ties, not late commits.

## The consistent cut

`etl_freeze_cut()` takes `LOCK TABLE appointment IN SHARE MODE`, which conflicts with the
writers' `ROW EXCLUSIVE`:

1. It **waits** for the transactions writing `appointment` to finish.
2. Once granted, every change with `change_seq <= max(change_seq)` is committed.
3. `nextval()` runs in the trigger, **after** the writer took its table lock: every change
   after the cut takes a larger value.

The window `after < change_seq <= cut` has no gaps. Writes pause only while the in-flight
ones finish, because the job calls the function alone in autocommit (`PostgresCutProvider`).
`lock_timeout = 5s` bounds it: if a long writer is in the way the cut fails (`55P03`)
instead of holding the write queue, and the run is retried.

**A window is stable while it is read.** A row changed during the read takes a `change_seq`
above the cut and leaves the whole window, even across parallel JDBC partitions. It is never
read twice, and it falls in the next window. The last committed state of each appointment is
kept, which is what E2-1 asks for.

## The job

`olap/spark/jobs/extract_appointments.py` (PySpark, in the `airflow` container):

| Piece | File | Responsibility |
| --- | --- | --- |
| `ExtractionWindow` | `extraction/window.py` | Validated `(after, cut]`; deterministic, sortable `batch_id`. |
| Contract | `extraction/appointment_schema.py` | Explicit 14-column schema. The query selects only those, so `patient_id`, `cancel_reason` and user ids never leave the OLTP (E2-10). `conform` fails on a missing column and drops new ones. |
| `PostgresCutProvider` | `extraction/postgres_source.py` | `SELECT etl_freeze_cut()` through psycopg2 in autocommit (control, not data). |
| `JdbcAppointmentReader` | same | Reads the window with Spark JDBC, partitioned by `change_seq`. |
| `RawBatchWriter` | `extraction/raw_batch_writer.py` | Writes to `_tmp/`, validates by re-reading, adds `manifest.json` and `_SUCCESS` and publishes with one atomic `rename`. |
| `RawBatchRegistry` | `extraction/batch_registry.py` | Table `olap_meta.public.raw_batch`: extraction checkpoint and warehouse application state. |
| `extract_appointments` | `extraction/extract_appointments.py` | The use case; depends only on its four ports. |

Raw zone:

```
/data/medicitas/raw/appointment/_tmp/<batch_id>.<random>/         (staging, never read)
/data/medicitas/raw/appointment/<after:19>-<cut:19>/data/*.parquet
/data/medicitas/raw/appointment/<after:19>-<cut:19>/manifest.json
/data/medicitas/raw/appointment/<after:19>-<cut:19>/_SUCCESS
```

The manifest holds the batch, the window, whether it is the initial load, the rows counted by
**re-reading** the Parquet, the schema and the time. Timestamps are stored as UTC instants
(`spark.sql.session.timeZone=UTC`).

## Atomic batches and checkpoint (E2-2, E2-3, CA4)

**Atomic publication.** The whole batch is written to `_tmp/`. Before publishing it is re-read:
the persisted schema must equal the extracted one and the rows are counted from disk. Then
`manifest.json` and `_SUCCESS` are written, and a single `rename` moves the folder to its final
name. On one file system that `rename` is atomic: a reader sees the whole batch or none of it.
If anything fails, the staging folder is removed and nothing is published.

**A complete batch is never overwritten.** Extracting a published window again returns its
manifest without touching the files, which are kept for audit. An old folder without
`_SUCCESS` is replaced.

**Two separate states** in `olap_meta.public.raw_batch` (one row per batch):

| State | Column | When it changes |
| --- | --- | --- |
| Extraction checkpoint | `max(window_cut)` | When the batch is registered, **after** it is published and validated |
| Warehouse application | `applied_at`, `applied_run_id` | In `etl_run_cli.py complete`, once the DAG finished loading |

A warehouse failure therefore never forces a new extraction: the batch stays pending
(`applied_at IS NULL`) and the next run applies it.

**Resuming.** Without `--after`, the extractor starts at the registry checkpoint. An Airflow
retry resumes after the last published batch and never repeats windows. The backfill and
`dag_run.conf.after_seq` pass an explicit `--after`. If the cut were below the checkpoint (the
OLTP was recreated and `olap_meta` was not), the window is invalid and the job fails instead of
skipping changes.

| Failure | What is left | What the retry does |
| --- | --- | --- |
| While writing | Only `_tmp/` (removed by the writer or `prepare_and_recover_run`) | Extracts again from the same checkpoint |
| Between `rename` and registration | Published batch, no `raw_batch` row | Re-extracts the same window, finds the complete batch and registers it |
| In transformation or load | Batch registered and pending | Extracts only what is new; the load also reads the pending batch |

Historical and incremental loads share one path: the first run starts at 0 and its cut is the
boundary with the first incremental one.

`etl_run_cli.py complete` takes the window and rows from the batches of **that** run
(`run_id`), not from the last batch by name.

## Commands

```bash
# Existing database (initdb scripts only run on an empty volume)
docker compose exec -T db_appointments sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < database/updates/appointments/upgrade-olap-versioning.sql

# Existing databases: re-apply the ETL account (same OLAP_READER_PASSWORD as the root .env)
docker compose up -d db_appointments db_clinics db_users
for db in appointments clinics users; do
  docker compose exec -T db_$db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -f /docker-entrypoint-initdb.d/olap-reader.sql -f /docker-entrypoint-initdb.d/password-olap-reader.sql'
done

# Extract from the checkpoint (the first time, the historical load)
docker compose exec airflow python /opt/airflow/spark_jobs/extract_appointments.py

# Extracted batches and whether the warehouse applied them
docker compose exec airflow python /opt/airflow/spark_jobs/etl_run_cli.py batches

# Job tests (Spark local, Java 11 or 17)
cd olap/spark && pip install -r requirements-dev.txt && python -m pytest

# Trigger and cut tests (throwaway PostgreSQL 18)
npm run test:all -- --no-e2e
```

## Tests

| Test | Covers |
| --- | --- |
| `appointment-versioning.test.ts`: version 1 on insert, +1 per change; forged values ignored | E2-1 |
| same: the cut waits for the late commit `updated_at` would miss | E2-2, CA4 (concurrency) |
| same: changes after the cut fall in the next window; empty table = 0; `lock_timeout` | E2-2 |
| same: 40 bookings racing 5 cuts: no commit lands at or below a cut already taken, and each booking is in exactly one window | E2-2, CA8 |
| same: reception books with no privilege on the sequence or the cut | E2-10 |
| same: the upgrade backfills in `updated_at` order without touching it, and is repeatable | E2-11 |
| `olap/spark/tests`: window, contract, no patient data, UTC, empty window | E2-1, E2-10 |
| `test_extract_appointments.py`: publication with `_SUCCESS`, failed write or `rename` leaves no batch and no progress, retry without loss, published but unregistered batch, complete batch never overwritten | E2-3, CA3, CA4 |
| `test_batch_registry.py` and `test_etl_run_metrics.py`: checkpoint from `raw_batch`, separate extraction and application, window of the run | E2-2, E2-3 |
| `users-service/tests/integration/olap-reader.test.ts`: role attributes, granted columns, denied PII columns and tables, no writes, idempotent script | E2-10 |

## ETL account `olap_reader` (E2-10)

The extraction uses one login, `olap_reader`, created in each OLTP database by
`database/<db>/olap-reader.sql`, which runs after `init.sql`.

| Database | Can read | Cannot read |
| --- | --- | --- |
| `appointments_db` | The 14 contract columns of `appointment` and `etl_freeze_cut()` | `patient_id`, `cancel_reason`, the `*_by` user ids, `clinical_note`, `outbox`, `idempotency_keys`, schedules |
| `clinics_db` | The extracted columns of `clinic`, `specialty` and `service` | Nothing else exists there; it has no writes |
| `users_db` | `professional` without `app_user_id`, `professional_specialty`, `professional_history` | `patient`, `app_user`, `role`, `outbox` |

- **Grants per column.** `SELECT *` fails, and a new column in the OLTP is not visible until
  someone grants it. The extraction already lists its columns, so it does not change.
- **The script is the desired state.** It starts with `REVOKE ALL` on every table and then
  grants the list above. Running it again on an old volume removes the earlier whole-table
  grants, `patient` included.
- **Read only twice.** Without `INSERT`, `UPDATE`, `DELETE` or `CREATE`, and with
  `default_transaction_read_only = on` for the role. The `SHARE` lock of the cut is allowed in a
  read-only transaction.
- **No elevated attributes.** `NOSUPERUSER`, `NOBYPASSRLS`, `NOINHERIT` and `CONNECTION LIMIT 10`.
  RLS stays on: each granted table has a `SELECT` policy for this role only.
- **No password in git.** `password-olap-reader.sql` reads `OLAP_READER_PASSWORD` from the
  container environment, which `docker-compose.yml` passes. If it is empty, the password does not
  change. On a new volume the role then cannot log in.
