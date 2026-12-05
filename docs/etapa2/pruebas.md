# Stage 2 tests

[Español](pruebas.es.md)

Run `npm run test:etapa2 -- --docker` from the repository root. The container
uses synthetic data and mounts the code read-only. If Java and the Python
dependencies from `olap/spark/requirements-dev.txt` are installed, run `npm run test:etapa2`.

## Requirements matrix

Python test paths are relative to `olap/spark/tests`. The command runs that
suite in local Spark. Links to guides, configuration, and scripts point to
evidence for checks outside the suite.

| Requirement | Test or available evidence | Pending |
|---|---|---|
| E2-1 · Contract and latest status | `test_window_and_schema.py` checks the contract columns. `test_transform_load.py` keeps the latest version in the fact table. | [Verified](#live-stack-verification-2026-12-05); clean installation is still pending under CA1. |
| E2-2 · Cutoff, window, and checkpoint | `test_window_and_schema.py` checks the window bounds. `test_etl_run_metrics.py` checks checkpoint progress with a simulated store. [`appointment-versioning.test.ts`](../../services/appointments-service/tests/integration/appointment-versioning.test.ts) checks that the cut waits for late commits and that 40 bookings racing 5 cuts land in exactly one window. | — |
| E2-3 · Raw batches | `test_extract_appointments.py` checks the manifest, replay, and a failed write. | Verify recovery with the deployed ingestion pipeline. |
| E2-4 · Initial and incremental loads | `test_extract_appointments.py` checks the historical window and starting from a checkpoint. `test_publication.py` publishes the initial load and rebuilds only the affected month. | [Verified](#live-stack-verification-2026-12-05); clean installation is still pending under CA1. |
| E2-5 · Transformations and quarantine | `test_transform_load.py` checks deduplication, dates and versions; `test_quarantine.py` checks rejection reasons and `test_control_dataset.py` reconciles expected CSVs. | — |
| E2-6 · Orchestration and replay | `test_etl_run_metrics.py` checks that runs do not overlap, recovery works, and date ranges filter the load. | Record scheduled, backfill and failure/retry runs; the manual run is documented below. |
| E2-7 · Dimensional model and SCD2 | `test_professional_scd2.py` checks validity periods and how facts link to them. | [Verified](#live-stack-verification-2026-12-05) |
| E2-8 · Idempotent updates and publication | `test_transform_load.py` selects the current version. `test_rescheduled_ca2.py` checks how rescheduled appointments link to each other. `test_publication.py` updates published appointments, moves one to another month, rejects older versions and an invalid staging. | — |
| E2-9 · KPIs | `test_control_dataset.py` runs all four views, compares them with the control dataset, and combines groups by summing their components. | [Verified](#live-stack-verification-2026-12-05) |
| E2-10 · Privacy and least privilege | `test_extract_appointments.py` and `test_transform_load.py` check that patient data is excluded or rejected. `olap-reader.test.ts` checks that the ETL account reads only the extracted columns, cannot read `patient`, `app_user` or `clinical_note`, and cannot write. | [Verified](#live-stack-verification-2026-12-05) |
| E2-11 · Automated setup | [OLAP Compose](../../olap/docker-compose.yml) with `warehouse-init` and `superset-init`, and the [versioning migration](../../database/updates/appointments/upgrade-olap-versioning.sql). | Verify clean installation and persistence (CA1). |
| E2-12 · Measured optimization | [`run_experiment.py`](../../olap/perf/run_experiment.py) compares both views with `exceptAll`, measures 5 alternating runs per variant and reads the scan metrics; [report](../olap-performance.md). | Measured in local Spark; Spark Thrift Server was not measured (report limitation). |
| CA1 · Setup and persistence | [Warehouse load and catalog guide](../warehouse.md), with a verification procedure outside this suite. | Installation from empty volumes and a restart check. |
| CA2 · Appointment workflow | `test_rescheduled_ca2.py` checks the links in Spark and that rescheduled appointments are excluded from the cancellation rate. | [Verified](#live-stack-verification-2026-12-05) |
| CA3 · Replay | `test_extract_appointments.py` replays the window without rewriting the batch. `test_publication.py` publishes the same change twice with identical facts. | [Verified](#live-stack-verification-2026-12-05) |
| CA4 · Failure and recovery | `test_extract_appointments.py` covers interrupted writing and registration. `test_etl_run_metrics.py` recovers the run lock. `test_publication.py` interrupts a partition publication: queries stay blocked until recovery or rollback. | — |
| CA5 · Quality and reconciliation | `test_control_dataset.py` compares facts with the control CSV and quarantine with `expected_rejected.csv` (appointment and reason). `test_quarantine.py` covers each reason and its precedence. | — |
| CA6 · KPIs | `test_control_dataset.py` checks each filter separately, empty periods, zero denominators, lead time for the replacement appointment, and the last successful load. | [Verified](#live-stack-verification-2026-12-05) |
| CA7 · Isolation | [`verify_isolation.py`](../olap-superset-security.md#ca7-check) signs in with two clinic accounts and tries other clinics through filters, `OR 1 = 1`, subqueries, the cache, other dashboards and admin APIs. | [Verified](#live-stack-verification-2026-12-05) |
| CA8 · Stage 1 regression | `npm run test:all` in [package.json](../../package.json); concurrent bookings during the cut in [`appointment-versioning.test.ts`](../../services/appointments-service/tests/integration/appointment-versioning.test.ts); [`E2-12` benchmark](../olap-performance.md). | [Verified](#live-stack-verification-2026-12-05) |

## Live stack verification (2026-12-05)

Metadata startup was also checked on separate empty volumes. The TCP healthcheck
in [OLAP Compose](../../olap/docker-compose.yml) kept `olap-meta-init` waiting for
the final PostgreSQL server: normal initialization and an initialization with an
extra 15-second SQL delay both exited with 0. On `06b87bf` (`origin/main`), both
cases exited with 2 (connection refused). This checks metadata readiness; CA1
still requires the remaining clean-install evidence below.

Run on the team machine with `docker compose --profile olap up --build -d`, over the Stage 1 seed
(1,035 appointments, 3 clinics).

| Check | Command | Result |
| --- | --- | --- |
| Setup services | `docker compose --profile olap ps -a` | `warehouse-init` and `superset-init` exited with 0 |
| ETL account on existing volumes | `olap-reader.sql` + `password-olap-reader.sql` | Applied; `olap_reader` gets `permission denied` on `patient` |
| Incremental DAG | `airflow dags test medicitas_olap_pipeline` | `success` in 75 s |
| Facts after the load | `count(*)`, distinct appointments, clinics | 1,035 / 1,035 / 3 |
| Full replay (CA3) | Same DAG with `after_seq = 0`, then the same count | 1,035 / 1,035 / 3: no duplicates |
| Clinic isolation (CA7) | `verify_isolation.py` | 67 of 67 checks passed |
| PySpark suite | `npm run test:etapa2 -- --docker` | 73 passed |
| Stage 1 regression (CA8) | `npm run test:all` | 525 passed, all tests passed |
| Reschedule through the API (CA2) | `node --env-file=.env olap/spark/scripts/verify_reschedule_e2e.mjs` | PASS: original and replacement linked both ways; December cancellation rate 2/40, reschedules excluded |
| Professional history through the API (SCD2) | `upgrade-professional-history.sql` on the existing volume, then `node --env-file=.env olap/spark/scripts/verify_scd2_e2e.mjs` | PASS: 3 versions; the appointment before the specialty change points to the version with 2 specialties, the one after to the version with 3 |
| Dashboard with a clinic account (CA6) | Sign in as `clinic_sj` after the SCD2 run | The four charts and the last load (`2026-12-05 10:01:29` UTC, the DAG run of the SCD2 check) show; the clinic filter offers only its own clinic; no SQL Lab in the menu ([screenshot](dashboard-clinic-sj.png)) |
