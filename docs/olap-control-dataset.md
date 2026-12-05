# OLAP Control Dataset & Independent CSV Comparator

**English** · [Español](olap-control-dataset.es.md)

Small, deterministic control dataset designed to verify MediCitas OLAP transformations against **SQL-independent expected CSVs** computed purely in Python (`zoneinfo`, standard library only).

## Edge Cases Covered

| Edge Case | Fixture Record(s) | Expected Behavior |
| --- | --- | --- |
| **Time zone crossing backward (UTC-6)** | `appt-tz-cr` (`2026-12-01T02:00:00Z`, `America/Costa_Rica`) | Assigned to local `20261130` (`2026-11`), not `2026-12`. |
| **Time zone crossing forward (UTC+1)** | `appt-tz-es` (`2026-11-30T23:30:00Z`, `Europe/Madrid`) | Assigned to local `20261201` (`2026-12`), not `2026-11`. |
| **Exact duplicate row** | `appt-dup-exact` (2 identical rows) | Deduplicated to 1 fact row. |
| **Out-of-order multi-version duplicate** | `appt-dup-ver` (`v2 attended` before `v1 booked`) | Keeps highest version (`v2`, `attended`). |
| **SCD Type 2 specialty change** | `appt-scd2-v1` (before `2026-11-15`), `appt-scd2-v2` (after) | `v1` keeps `sp-gen`; `v2` gets `sp-card\|sp-gen`. |
| **Rescheduled appointments (CA2)** | `appt-resched-orig` → `appt-resched-new` | Linked via `rescheduled_to_id`/`rescheduled_from_id`; excluded from Cancellation Rate. |
| **Data quality errors** | `appt-err-neg-duration`, `appt-err-bad-status`, `appt-err-duration-math`, `appt-err-created-after-start` | Rejected and excluded from `fact_appointment` and KPIs. |

## Files

- `olap/control-dataset/generate_control_dataset.py`: pure-Python generator (zero Spark/SQL) producing `data/raw/*.jsonl` and `data/expected/*.csv`.
- `olap/control-dataset/data/expected/expected_facts.csv`: expected fact rows, dates, links, and SCD2 specialties.
- `olap/control-dataset/data/expected/expected_kpis.csv`: expected status counts, Cancellation Rate, and Absence Rate per `(clinic_id, scheduled_month)`.
- `olap/control-dataset/data/expected/expected_rejected.csv`: expected rejected invalid appointments.
- `olap/control-dataset/compare_control_output.py`: runs the production PySpark ETL on `data/raw/` and diffs every row and metric against `data/expected/*.csv`.

## Run & Verify

Run from the repository root. The comparator uses `medicitas-airflow:local`, built by `docker compose --profile olap build airflow`.

```bash
# 1. Verify committed raw JSONL & expected CSVs are deterministic and up-to-date
python3 olap/control-dataset/generate_control_dataset.py --check

# 2. Run Spark comparator against the independent expected CSVs
docker run --rm --entrypoint python -v "$PWD/olap:/olap:ro" -w /tmp \
  -e PYTHONPATH=/olap/spark/jobs medicitas-airflow:local \
  /olap/control-dataset/compare_control_output.py

# 3. Run full PySpark test suite including test_control_dataset.py
npm run test:etapa2 -- --docker
```
