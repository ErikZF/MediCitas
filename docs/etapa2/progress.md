# Stage 2 (OLAP) — Progress Tracker

**English** · [Español](progress.es.md)

Source of truth: [PY-Etapa2-OLAP.pdf](../../PY-Etapa2-OLAP.pdf) (3-person team — SCD Type 2 mandatory).
Status legend: `[x]` Done · `[~]` Partial / needs E2E evidence · `[ ]` Not started.

## 1. Rubric Summary (100 pts)

| ID | Criterion | Pts | Status | Primary Gaps |
| --- | --- | ---: | :---: | --- |
| R1 | Batch extraction (`E2-1`–`E2-3`) | 12 | `[x]` | — |
| R2 | Spark ETL (`E2-4`, `E2-5`) | 15 | `[x]` | — |
| R3 | Airflow orchestration (`E2-6`) | 11 | `[~]` | Capture live DAG run + failure/retry recovery evidence |
| R4 | Warehouse & KPIs (`E2-7`–`E2-9`) | 15 | `[x]` | — |
| R5 | Quality, security & tests (`E2-10`, `CA7`–`CA8`) | 7 | `[x]` | — |
| R6 | Measured optimization (`E2-12`) | 5 | `[x]` | — |
| R7 | SCD Type 2 (`dim_professional`) | 5 | `[x]` | — |
| R8 | Argumentation & defense | 15 | `[~]` | Each member rehearses the individual defense |
| R9 | Professionalism & delivery (`E2-11`, Deliverables) | 15 | `[~]` | Clean install with measured resources, git tags, video |

## 2. Requirements (`E2-1` – `E2-12` + SCD2)

- `[x]` **E2-1 · Source data contract**: OLTP versioning (`database/appointments/init.sql`, `upgrade-olap-versioning.sql`), no physical deletes, extraction schema documented (`docs/olap-extraction.md`).
- `[x]` **E2-2 · Incremental selection & checkpoint**: Window bounds and checkpoint-after-persist (`window.py`, `extract_appointments.py`, `batch_registry.py`); PostgreSQL tests prove the cut waits for late commits and that 40 bookings racing 5 cuts land in exactly one window (`appointment-versioning.test.ts`).
- `[x]` **E2-3 · Recoverable raw batches**: Manifest-gated batches, incomplete writes ignored, replay tested (`raw_batch_writer.py`, `test_extract_appointments.py`).
- `[x]` **E2-4 · Initial & incremental load**: Cutoff and checkpointed extraction; each run applies only pending batches and rebuilds only the affected months ([publication](../olap-publication.md), `test_publication.py`).
- `[x]` **E2-5 · PySpark transformations & quarantine**: Explicit schema, TZ normalization, cross-run dedup, and version ordering (`transform_load.py`); rejected records with a reason in `wh.quarantine_appointment` ([quarantine](../olap-quarantine.md), `test_quarantine.py`).
- `[~]` **E2-6 · Airflow DAG**: Pipeline & backfill DAGs with retries, params, concurrency lock, and run metrics exist (`olap/airflow/dags/`). **Left**: verify scheduled, manual, backfill, and failure/retry runs on the live stack.
- `[x]` **E2-7 · Dimensional warehouse**: Star schema in Parquet registered in Hive Metastore, partitioned by `scheduled_month` (`olap/warehouse/schema.sql`, [warehouse](../warehouse.md)).
- `[x]` **E2-8 · Idempotent updates & safe publication**: Dedup, version monotonicity, and reschedule lineage (`test_transform_load.py`, `test_rescheduled_ca2.py`); separate staging, validation, `_publications` log, `wh.v_publication_gate` gate and recovery ([publication](../olap-publication.md), `test_publication.py`).
- `[x]` **E2-9 · Four KPIs & Superset dashboard**: Four Spark SQL views + `v_last_successful_load` + control reconciliation (`test_control_dataset.py`) + Superset dashboard (`provision_kpi_dashboard.py`, published automatically); no data cache and the publication gate, so no stale or partial results ([Superset](../olap-superset-security.md#cache-and-freshness)); a clinic account sees the four charts and the last load of the latest batch on the live stack ([screenshot](dashboard-clinic-sj.png)).
- `[x]` **E2-10 · Isolation & privacy**: Synthetic data, PII excluded/tested; ETL account `olap_reader` with column-level grants, no PII tables, read only, password from the environment ([ETL account](../olap-extraction.md#etl-account-olap_reader-e2-10), `olap-reader.test.ts`). Superset clinic accounts with a viewer role (no SQL Lab, Explore or editing), one role and RLS rule per clinic on all five datasets ([Superset](../olap-superset-security.md)); `verify_isolation.py` passed 67/67 on the live stack.
- `[~]` **E2-11 · Reproducible local execution**: `olap/docker-compose.yml` with persistent volumes; `warehouse-init` and `superset-init` create the schema, dashboard, roles, RLS and accounts on `up` ([Superset](../olap-superset-security.md#startup-order)); versions, ports and start/load/test/clean commands in the [README](../../README.md#stage-2--olap), including measured resources. **Left**: verify a clean install from empty volumes.
- `[x]` **E2-12 · Measured optimization**: Dashboard KPI queries read every month; joining `dim_date` on `scheduled_month` enables dynamic partition pruning: identical results, 24× fewer bytes, median −12% to −15% over 2 processes × 5 runs on 200,000 generated appointments ([report](../olap-performance.md), `olap/perf/`).
- `[x]` **SCD2 · `dim_professional` history (3-person module)**: Surrogate keys, non-overlapping validity ranges, creation-time join and idempotency verified in Spark (`scd2.py`, `test_professional_scd2.py`); `verify_scd2_e2e.mjs` passes on the live stack, and existing volumes get the history with `upgrade-professional-history.sql` ([live check](pruebas.md#live-stack-verification-2026-12-05)).

## 3. Acceptance Criteria (`CA1` – `CA8`)

- `[ ]` **CA1 · Clean install & persistence**: Fresh startup via documented commands, initial load + DAG + queries, restart Spark/Hive/Superset and confirm tables & dashboard persist.
- `[x]` **CA2 · Real OLTP → OLAP flow**: Spark reschedule tests pass (`test_rescheduled_ca2.py`); `verify_reschedule_e2e.mjs` books, reschedules and cancels through the API, runs the DAG and checks the links and the cancellation rate on the live stack ([live check](pruebas.md#live-stack-verification-2026-12-05)).
- `[x]` **CA3 · Replay / idempotency**: Batch replay and replay of the same published change verified in Spark (`test_extract_appointments.py`, `test_publication.py`); a full replay through the DAG (`after_seq = 0`) keeps 1,035 facts for 1,035 appointments ([live check](pruebas.md#live-stack-verification-2026-12-05)).
- `[x]` **CA4 · Failure & recovery**: Interrupted extraction, registration and run lock tested; a test interrupts a partition publication and proves queries stay blocked until recovery with untouched appointments intact (`test_extract_appointments.py`, `test_etl_run_metrics.py`, `test_publication.py`).
- `[x]` **CA5 · Quality & version ordering**: Out-of-order version protection & control CSV reconciliation pass; quarantine matches `expected_rejected.csv` exactly (`test_control_dataset.py`, `test_quarantine.py`).
- `[x]` **CA6 · KPI reconciliation**: All 4 views, empty periods, null denominators, and lead time pass in Spark (`test_control_dataset.py`); on the live stack the four charts show the appointments of the new batch and the last load time of that run ([live check](pruebas.md#live-stack-verification-2026-12-05)).
- `[x]` **CA7 · Clinic isolation**: `verify_isolation.py` checks restricted clinic accounts on datasets, tampered filters, `OR 1 = 1`, subqueries, cache keys, other dashboards and admin APIs: 67/67 on the live stack ([live check](pruebas.md#live-stack-verification-2026-12-05)).
- `[x]` **CA8 · Stage 1 regression & optimization**: `npm run test:all` passes with the OLAP stack running (525 tests); concurrent bookings during the cut tested; `E2-12` benchmark reproduced in two processes ([report](../olap-performance.md)).

## 4. Deliverables (Section 7)

- `[~]` **D1 · Code & version tags**: `.gitignore` keeps `node_modules`, `.venv`, `.env` and volumes out. Tag `etapa1-entrega` on the Stage 1 delivery commit. **Left**: tag the final Stage 2 commit.
- `[x]` **D2 · Markdown documentation**: Stage 2 README section and docs index, [architecture diagram](../olap-architecture.md), [warehouse](../warehouse.md), [publication](../olap-publication.md), [Superset RLS](../olap-superset-security.md), [performance](../olap-performance.md), [requirement–test matrix](pruebas.md).
- `[~]` **D3 · Verifiable results**: Control dataset + expected CSVs exist (`olap/control-dataset/`); performance generator with seed and raw results (`olap/perf/`); add Stage 2 test reports/logs and automated Superset exports.
- `[ ]` **D4 · Demo video (≤ 10 min)**: Record OLTP operation → Superset KPI, dashboard filters, DAG run, duplicate-free replay, and interrupted-load recovery; link from README.
- `[~]` **D5 · AI usage declaration**: Stage 2 paragraph in `README.md`/`README.es.md` (tool, parts, verifications). **Left**: add any other tool the team used.

## 5. What is left

1. Clean install from an empty volume and restart check (`CA1`, `E2-11`).
2. Scheduled, backfill and failure/retry evidence in Airflow (`E2-6`); the manual run is already recorded in the [matrix](pruebas.md).
3. Relevant test reports/logs and Superset exports (`D3`).
4. Stage 2 git tag (`D1`), video (`D4`) and defense rehearsal (`R8`).
5. Confirm that the AI declaration includes every tool used (`D5`).
