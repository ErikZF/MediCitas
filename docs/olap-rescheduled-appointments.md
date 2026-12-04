# Rescheduled Appointments (CA2) & Cancellation Rate KPI

**English** · [Español](olap-rescheduled-appointments.es.md)

Bidirectional linking of rescheduled appointments (`rescheduled_from_id` / `rescheduled_to_id`) in `wh.fact_appointment` and accurate **Cancellation Rate** KPI calculation that excludes rescheduled appointments from cancellations.

## Data Model & KPI Formula

- **`wh.fact_appointment`**:
  - `rescheduled_from_id`: populated on the **new** appointment pointing to the original appointment (from OLTP `appointment.rescheduled_from_id`).
  - `rescheduled_to_id`: derived during ETL self-join on the **original** (`status = 'rescheduled'`) appointment pointing to its replacement. Supports multi-hop reschedule chains (`A → B → C`).
- **`wh.v_cancellation_kpi`** (grouped by `clinic_id`, `clinic_name`, `scheduled_month`):
  - Excludes `rescheduled` appointments from both numerator and denominator:

$$\text{cancellation\_rate} = \frac{\text{COUNT}(\text{status} = \text{'cancelled'})}{\text{COUNT}(\text{status} \in \{\text{'booked'}, \text{'attended'}, \text{'no\_show'}, \text{'cancelled'}\})}$$

## Verification

```bash
# 1. Run PySpark unit tests (bidirectional chain + KPI math)
docker run --rm -v "$PWD/olap/spark:/work" -w /work medicitas-airflow:latest \
  bash -c "pip install -q pytest && PYTHONPATH=jobs pytest -v tests/test_rescheduled_ca2.py"

# 2. Run live End-to-End API -> OLTP -> Airflow ETL -> Warehouse verification
node olap/spark/scripts/verify_reschedule_e2e.mjs
```

The E2E script books an appointment via `POST /appointments`, reschedules it via `POST /appointments/:id/reschedule`, books and cancels another appointment via `POST /appointments/:id/cancel`, runs `medicitas_olap_pipeline`, and asserts exact `rescheduled_from_id`/`rescheduled_to_id` links and exact Cancellation Rate math in `wh.v_cancellation_kpi`.
