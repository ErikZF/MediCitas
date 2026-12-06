# Appointment warehouse

**English** · [Español](warehouse.es.md)

The warehouse is a star schema in Parquet, registered in Hive Metastore as database `wh` and
queried through Spark Thrift Server. `olap/warehouse/schema.sql` defines it; `warehouse-init`
applies it when the stack starts, and every DAG run applies it again before loading.

## Model

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    dim_clinic ||--o{ fact_appointment : "clinic_key"
    dim_service ||--o{ fact_appointment : "service_key"
    dim_professional ||--o{ fact_appointment : "professional_key (SCD2)"
    dim_date ||--o{ fact_appointment : "scheduled / created"
    fact_appointment |o..o| fact_appointment : "rescheduled"
    etl_run ||..o{ fact_appointment : "batch_id"
    etl_run ||..o{ quarantine_appointment : "batch_id"

    fact_appointment {
        string clinic_id
        string appointment_id
        string clinic_key FK
        string professional_key FK
        string service_key FK
        int created_date_key FK
        int scheduled_date_key FK
        timestamp created_at
        timestamp starts_at
        timestamp ends_at
        timestamp status_changed_at
        timestamp updated_at
        string status
        int duration_minutes
        double lead_hours
        string rescheduled_from_id
        string rescheduled_to_id
        bigint source_version
        string batch_id FK
        timestamp loaded_at
        string scheduled_month "PARTITION"
    }
    dim_clinic {
        string clinic_key PK "SHA-256"
        string clinic_id
        string identifier
        string name
        string time_zone
        boolean is_active
    }
    dim_service {
        string service_key PK "SHA-256"
        string clinic_id
        string service_id
        string specialty_id
        string name
        string specialty_name
        int duration_minutes
        boolean is_active
    }
    dim_professional {
        string professional_key PK "SHA-256"
        string clinic_id
        string professional_id
        string full_name
        boolean is_active
        string_array specialty_ids
        timestamp valid_from
        timestamp valid_to
        boolean is_current
    }
    dim_date {
        int date_key PK "yyyyMMdd"
        date calendar_date
        int calendar_year
        int calendar_month
    }
    quarantine_appointment {
        string batch_id FK
        string clinic_id
        string appointment_id
        bigint source_version
        bigint change_seq
        string reason
        string record
        timestamp rejected_at
    }
    etl_run {
        string run_id PK
        string dag_id
        string mode
        string batch_id
        int attempt_number
        string status
        timestamp started_at
        timestamp finished_at
        double duration_seconds
        bigint window_after
        bigint window_cut
        string date_range_start
        string date_range_end
        bigint rows_extracted
        bigint rows_loaded
        string error_message
    }
```

Hive/Parquet tables do not enforce physical primary or foreign keys; `PK` and `FK` mark logical dimensional keys.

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
| `v_kpi_appointment_status`, `v_kpi_absence`, `v_kpi_cancellation`, `v_kpi_lead_time` | The four indicators by clinic, date, professional and service, with their numerators and denominators ([indicators](indicadores.md)) |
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
- Hive 4.2.1 failed with `Invalid method name: 'get_table'` (log in
  `test-results/warehouse-remote.log`), which is why the stack uses Hive 3.1.3 with its own
  `metastore_spark35` catalog.
- Logs of the passing runs: `test-results/catalog-fixed-load.log` and
  `test-results/catalog-fixed-restart.log`.
