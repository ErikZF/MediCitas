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
| `RawBatchWriter` | `extraction/raw_batch_writer.py` | Parquet plus a `manifest.json` written last and atomically. |
| `extract_appointments` | `extraction/extract_appointments.py` | The use case; depends only on the three ports. |

Raw zone:

```
/data/medicitas/raw/appointment/<after:19>-<cut:19>/data/*.parquet
/data/medicitas/raw/appointment/<after:19>-<cut:19>/manifest.json
```

A batch is ready **if and only if** its manifest exists. The manifest holds the batch, the
window, whether it is the initial load, the rows counted by **re-reading** the Parquet, the
schema and the time. Extracting the same window again rewrites the same folder. Timestamps are
stored as UTC instants (`spark.sql.session.timeZone=UTC`).

Historical and incremental loads share one path: `--after 0` is the initial load, and its cut
is the boundary with the first incremental one (`--after <cut>`).

## Commands

```bash
# Existing database (initdb scripts only run on an empty volume)
docker compose exec -T db_appointments sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < database/updates/appointments/upgrade-olap-versioning.sql

# Historical load
docker compose exec airflow python /opt/airflow/spark_jobs/extract_appointments.py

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
| same: reception books with no privilege on the sequence or the cut | E2-10 |
| same: the upgrade backfills in `updated_at` order without touching it, and is repeatable | E2-11 |
| `olap/spark/tests`: window, contract, no patient data, UTC, identical rewrite, empty window, failed write leaves no manifest | E2-1, E2-3, E2-10, CA3 |

## Limits of this step

- The checkpoint is still passed by hand (`--after`). Persisting it after the batch is
  validated, writing to `_tmp` and resuming after a failure belong to the incremental-load card.
- Dimensions (`clinics_db`, `users_db`) are not extracted yet.
- `olap-reader.sql` grants whole tables, `patient` and `app_user` included, and keeps the
  password in the SQL: the "harden the ETL account" card fixes it.
