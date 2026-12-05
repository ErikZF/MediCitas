# Appointment warehouse

**English** · [Español](warehouse.es.md)

The warehouse is a star schema in Parquet, registered in Hive Metastore as database `wh` and
queried through Spark Thrift Server. `olap/warehouse/schema.sql` defines it; `warehouse-init`
applies it when the stack starts, and every DAG run applies it again before loading.

## Model

| Table | Grain | Notes |
| --- | --- | --- |
| `fact_appointment` | One row per appointment, in its latest version | Accumulating snapshot: status, dates, duration, lead time, reschedule links, `source_version`, `batch_id`. Partitioned by `scheduled_month`, the clinic's local month of the appointment |
| `dim_clinic` | One row per clinic | Surrogate key `clinic_key`, time zone |
| `dim_service` | One row per clinic service | Includes the specialty name |
| `dim_professional` | One row per professional version (SCD2) | `valid_from`, `valid_to`, `is_current`; the fact points to the version valid when the appointment was created ([SCD2](olap-professional-scd2.md)) |
| `dim_date` | One row per calendar date | `date_key` as `yyyyMMdd` |
| `quarantine_appointment` | One row per rejected appointment version and reason | Not shown in the dashboard ([quarantine](olap-quarantine.md)) |
| `etl_run` | One row per run attempt | Window, rows and status, mirrored from `olap_meta` |

Surrogate keys are SHA-256 hashes of the source keys, so they are stable across reloads.

## Views

| View | Use |
| --- | --- |
| `v_publication_gate` | `true` when queries may run; fails with `Warehouse publication ... in progress` while one is being published ([publication](olap-publication.md)) |
| `v_appointment_detail` | Fact joined to its four dimensions, behind the gate. Joins `dim_date` also on `scheduled_month` so a period filter prunes months ([performance](olap-performance.md)) |
| `v_kpi_appointment_status`, `v_kpi_absence`, `v_kpi_cancellation`, `v_kpi_lead_time` | The four indicators by clinic, date, professional and service, with their numerators and denominators ([indicators](etapa2/indicadores.md)) |
| `v_last_successful_load` | Time of the last successful run, one row per clinic so RLS applies to it |
| `v_cancellation_kpi` | Monthly cancellation and reschedule rates used by the reschedule check ([CA2](olap-rescheduled-appointments.md)) |

## Privacy

The extraction never reads `patient_id`, names, identifications, contacts, clinical notes or user
ids ([ETL account](olap-extraction.md#etl-account-olap_reader-e2-10)). The raw contract
(`olap/warehouse/raw-contract.json`) accepts only the listed columns and rejects any other field.
A quarantined row keeps the extracted record, which has no patient data.

## Bootstrap check with synthetic data

This check loads a synthetic batch into an empty warehouse and verifies it from another Spark
session. It is separate from the DAG.

- `olap/warehouse/generate.py` creates the batch and its expected results.
- `olap/spark/jobs/load_warehouse.py` transforms and loads it; `verify_warehouse.py` checks it.
- `olap/warehouse/verify.ps1` prepares the environment and runs both.

From PowerShell at the repository root, with Python 3.11 or later and Docker Desktop running, and
the root `.env` prepared from `.env.example`:

```powershell
python olap/warehouse/generate.py --output test-results/warehouse-control
python olap/warehouse/generate.py --output test-results/warehouse-control --check
./olap/warehouse/verify.ps1
```

`-VerifyOnly` checks without loading again, `-Python` sets the Python path and `-LocalCatalog`
uses a Derby catalog in a separate volume. The full load fails if the warehouse already has
appointments.

## Recorded results

- The load passed with Spark 3.5.10, Hive Metastore 3.1.3 and PostgreSQL 16, and the check passed
  from another session and after restarting the three services without loading again.
- Hive 4.2.1 failed with `Invalid method name: 'get_table'`, which is why the stack uses Hive 3.1.3 with its own
  `metastore_spark35` catalog.
- The logs `test-results/warehouse-remote.log`, `test-results/catalog-fixed-load.log` and
  `test-results/catalog-fixed-restart.log` are local results ignored by Git; they are not included
  in a clone. The commands above let you repeat the check.
