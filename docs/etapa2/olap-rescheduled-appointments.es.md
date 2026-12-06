# Soporte de Citas Reprogramadas (CA2) y KPI Tasa de Cancelación

[English](olap-rescheduled-appointments.md) · **Español**

Enlace bidireccional de citas reprogramadas (`rescheduled_from_id` / `rescheduled_to_id`) en `wh.fact_appointment` y cálculo exacto del KPI **Tasa de Cancelación** excluyendo las citas reprogramadas como canceladas.

## Modelo de Datos y Fórmula del KPI

- **`wh.fact_appointment`**:
  - `rescheduled_from_id`: presente en la cita **nueva**, apuntando a la cita original (desde `appointment.rescheduled_from_id` en OLTP).
  - `rescheduled_to_id`: calculado durante la transformación ETL en la cita **original** (`status = 'rescheduled'`), apuntando a su reemplazo. Soporta cadenas de reprogramación (`A → B → C`).
- **`wh.v_cancellation_kpi`** (agrupado por `clinic_id`, `clinic_name`, `scheduled_month`):
  - Excluye las citas `rescheduled` tanto del numerador como del denominador:

$$\text{cancellation\_rate} = \frac{\text{COUNT}(\text{status} = \text{'cancelled'})}{\text{COUNT}(\text{status} \in \{\text{'booked'}, \text{'attended'}, \text{'no\_show'}, \text{'cancelled'}\})}$$

## Verificación

```bash
# 1. Ejecutar pruebas unitarias de PySpark (enlaces bidireccionales + fórmula KPI)
docker run --rm -v "$PWD/olap/spark:/work" -w /work medicitas-airflow:latest \
  bash -c "pip install -q pytest && PYTHONPATH=jobs pytest -v tests/test_rescheduled_ca2.py"

# 2. Ejecutar prueba E2E real: API -> OLTP -> Airflow ETL -> Warehouse
node olap/spark/scripts/verify_reschedule_e2e.mjs
```

El script E2E reserva una cita con `POST /appointments`, la reprograma con `POST /appointments/:id/reschedule`, reserva y cancela otra cita con `POST /appointments/:id/cancel`, ejecuta `medicitas_olap_pipeline` y valida en `wh.v_cancellation_kpi` los enlaces `rescheduled_from_id`/`rescheduled_to_id` y el cálculo exacto de la tasa de cancelación.
