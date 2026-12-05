# Stage 2 (OLAP) — Progress Tracker

**English** · [Español](progress.es.md)

Source of truth: `PY-Etapa2-OLAP.pdf` (3-person team — SCD Type 2 mandatory).
Status legend: `[x]` Done · `[~]` Partial / needs E2E evidence · `[ ]` Not started.

## 1. Rubric Summary (100 pts)

| ID | Criterion | Pts | Status | Primary Gaps |
| --- | --- | ---: | :---: | --- |
| R1 | Batch extraction (`E2-1`–`E2-3`) | 12 | `[x]` | — |
| R2 | Spark ETL (`E2-4`, `E2-5`) | 15 | `[x]` | — |
| R3 | Airflow orchestration (`E2-6`) | 11 | `[~]` | Capture live DAG run + failure/retry recovery evidence |
| R4 | Warehouse & KPIs (`E2-7`–`E2-9`) | 15 | `[~]` | Live dashboard refresh after a batch; English `warehouse.md` |
| R5 | Quality, security & tests (`E2-10`, `CA7`–`CA8`) | 7 | `[~]` | Run `verify_isolation.py` on the live stack (`CA7`); `CA8` |
| R6 | Measured optimization (`E2-12`) | 5 | `[x]` | — |
| R7 | SCD Type 2 (`dim_professional`) | 5 | `[~]` | Run `verify_scd2_e2e.mjs` against live stack |
| R8 | Argumentation & defense | 15 | `[ ]` | Individual defense prep (trace, alternatives, failure effects, limits) |
| R9 | Professionalism & delivery (`E2-11`, Deliverables) | 15 | `[~]` | Clean-install check, Stage 1 git tag, Stage 2 README, video, Stage 2 AI declaration |

## 2. Requirements (`E2-1` – `E2-12` + SCD2)

- `[x]` **E2-1 · Source data contract**: OLTP versioning (`database/appointments/init.sql`, `upgrade-olap-versioning.sql`), no physical deletes, extraction schema documented (`docs/olap-extraction.md`).
- `[x]` **E2-2 · Incremental selection & checkpoint**: Window bounds and checkpoint-after-persist (`window.py`, `extract_appointments.py`, `batch_registry.py`); PostgreSQL tests prove the cut waits for late commits and that 40 bookings racing 5 cuts land in exactly one window (`appointment-versioning.test.ts`).
- `[x]` **E2-3 · Recoverable raw batches**: Manifest-gated batches, incomplete writes ignored, replay tested (`raw_batch_writer.py`, `test_extract_appointments.py`).
- `[x]` **E2-4 · Initial & incremental load**: Cutoff and checkpointed extraction; each run applies only pending batches and rebuilds only the affected months ([publication](../olap-publication.md), `test_publication.py`).
- `[x]` **E2-5 · PySpark transformations & quarantine**: Explicit schema, TZ normalization, cross-run dedup, and version ordering (`transform_load.py`); rejected records with a reason in `wh.quarantine_appointment` ([quarantine](../olap-quarantine.md), `test_quarantine.py`).
- `[~]` **E2-6 · Airflow DAG**: Pipeline & backfill DAGs with retries, params, concurrency lock, and run metrics exist (`olap/airflow/dags/`). **Left**: verify scheduled, manual, backfill, and failure/retry runs on the live stack.
- `[x]` **E2-7 · Dimensional warehouse**: Star schema in Parquet registered in Hive Metastore, partitioned by `scheduled_month` (`olap/warehouse/schema.sql`). **Left**: add English `docs/warehouse.md` for bilingual parity.
- `[x]` **E2-8 · Idempotent updates & safe publication**: Dedup, version monotonicity, and reschedule lineage (`test_transform_load.py`, `test_rescheduled_ca2.py`); separate staging, validation, `_publications` log, `wh.v_publication_gate` gate and recovery ([publication](../olap-publication.md), `test_publication.py`).
- `[~]` **E2-9 · Four KPIs & Superset dashboard**: Four Spark SQL views + `v_last_successful_load` + control reconciliation (`test_control_dataset.py`) + Superset dashboard (`provision_kpi_dashboard.py`, published automatically); no data cache and the publication gate, so no stale or partial results ([Superset](../olap-superset-security.md#cache-and-freshness)). **Left**: verify live dashboard refresh after a new batch.
- `[~]` **E2-10 · Isolation & privacy**: Synthetic data, PII excluded/tested; ETL account `olap_reader` with column-level grants, no PII tables, read only, password from the environment ([ETL account](../olap-extraction.md#etl-account-olap_reader-e2-10), `olap-reader.test.ts`). Superset clinic accounts with a viewer role (no SQL Lab, Explore or editing), one role and RLS rule per clinic on all five datasets ([Superset](../olap-superset-security.md)). **Left**: run `verify_isolation.py` on the live stack.
- `[~]` **E2-11 · Reproducible local execution**: `olap/docker-compose.yml` with persistent volumes; `warehouse-init` and `superset-init` create the schema, dashboard, roles, RLS and accounts on `up` ([Superset](../olap-superset-security.md#startup-order)). **Left**: verify a clean install; document exact versions, ports, machine resources, and full start/load/test/clean commands.
- `[x]` **E2-12 · Measured optimization**: Dashboard KPI queries read every month; joining `dim_date` on `scheduled_month` enables dynamic partition pruning: identical results, 24× fewer bytes, median −12% to −15% over 2 processes × 5 runs on 200,000 generated appointments ([report](../olap-performance.md), `olap/perf/`).
- `[~]` **SCD2 · `dim_professional` history (3-person module)**: Surrogate keys, non-overlapping validity ranges, creation-time join, idempotency verified in Spark (`scd2.py`, `test_professional_scd2.py`). **Left**: run live API + DAG E2E verification (`verify_scd2_e2e.mjs`).

## 3. Acceptance Criteria (`CA1` – `CA8`)

- `[ ]` **CA1 · Clean install & persistence**: Fresh startup via documented commands, initial load + DAG + queries, restart Spark/Hive/Superset and confirm tables & dashboard persist.
- `[~]` **CA2 · Real OLTP → OLAP flow**: Spark reschedule tests pass (`test_rescheduled_ca2.py`). **Left**: run live API create/cancel/finish + reschedule E2E (`verify_reschedule_e2e.mjs`) through the DAG.
- `[~]` **CA3 · Replay / idempotency**: Batch replay and replay of the same published change verified in Spark (`test_extract_appointments.py`, `test_publication.py`). **Left**: verify full replay through the DAG against the published warehouse.
- `[x]` **CA4 · Failure & recovery**: Interrupted extraction, registration and run lock tested; a test interrupts a partition publication and proves queries stay blocked until recovery with untouched appointments intact (`test_extract_appointments.py`, `test_etl_run_metrics.py`, `test_publication.py`).
- `[x]` **CA5 · Quality & version ordering**: Out-of-order version protection & control CSV reconciliation pass; quarantine matches `expected_rejected.csv` exactly (`test_control_dataset.py`, `test_quarantine.py`).
- `[~]` **CA6 · KPI reconciliation**: All 4 views, empty periods, null denominators, and lead time pass in Spark (`test_control_dataset.py`). **Left**: verify all 4 charts & refresh after a new batch in Superset.
- `[~]` **CA7 · Clinic isolation**: `verify_isolation.py` checks restricted clinic accounts on datasets, tampered filters, `OR 1 = 1`, subqueries, cache keys, other dashboards and admin APIs; 67/67 locally on Superset 6.1.0, 20 failures with one RLS rule removed. **Left**: run it on the live stack.
- `[~]` **CA8 · Stage 1 regression & optimization**: `E2-12` benchmark reproduced in two processes ([report](../olap-performance.md)); concurrent bookings during the cut tested. **Left**: run `npm run test:all` with the OLAP stack running.

## 4. Deliverables (Section 7)

- `[~]` **D1 · Code & version tags**: Tag Stage 1 baseline commit and final Stage 2 commit; ensure delivery excludes `node_modules`, `.venv`, real secrets, and generated data volumes.
- `[~]` **D2 · Markdown documentation**: Update `README.md`/`README.es.md` for Stage 2, add Stage 2 architecture diagram, publish/recovery protocol doc, RLS security doc, English `docs/warehouse.md`, optimization report, and finalize `docs/etapa2/pruebas.md` matrix.
- `[~]` **D3 · Verifiable results**: Control dataset + expected CSVs exist (`olap/control-dataset/`); performance generator with seed and raw results (`olap/perf/`); add Stage 2 test reports/logs and automated Superset exports.
- `[ ]` **D4 · Demo video (≤ 10 min)**: Record OLTP operation → Superset KPI, dashboard filters, DAG run, duplicate-free replay, and interrupted-load recovery; link from README.
- `[~]` **D5 · AI usage declaration**: Update `README.md`/`README.es.md` declaration to cover Stage 2 tools, affected parts, and team verifications.

## 5. Recommended Execution Order (Highest Impact First)

1. **Quarantine (`E2-5` / `CA5`) + Partition Staging/Publish & Recovery (`E2-4`, `E2-8` / `CA4`)** — closes the biggest gaps in R2 (15 pts) and R4 (15 pts).
2. **Superset Clinic Roles, RLS & Automated Isolation Tests (`E2-10` / `CA7`)** — closes R5 (7 pts) and unblocks `E2-11` automated bootstrap.
3. **Performance Dataset Generator + Measured Optimization (`E2-12` / `CA8`)** — earns R6 (5 pts).
4. **Full Live E2E Verification (`CA1`–`CA8` + `SCD2`) + Stage 1 Regression (`npm run test:all`)** — turns `[~]` items into `[x]` with reproducible evidence.
5. **Delivery Polish (`R9`)**: Stage 1/2 git tags, Stage 2 README & docs sync, updated AI declaration, and ≤10 min demo video.
