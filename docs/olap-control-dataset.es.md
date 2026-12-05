# Dataset de Control OLAP y Comparador con CSVs Independientes

[English](olap-control-dataset.md) · **Español**

Dataset de control pequeño y determinista para validar las transformaciones OLAP de MediCitas contra **CSVs esperados independientes del SQL**, calculados puramente en Python (solo librería estándar y `zoneinfo`).

## Casos Borde Cubiertos

| Caso Borde | Registro(s) del Fixture | Comportamiento Esperado |
| --- | --- | --- |
| **Zona horaria hacia atrás (UTC-6)** | `appt-tz-cr` (`2026-12-01T02:00:00Z`, `America/Costa_Rica`) | Queda en fecha local `20261130` (`2026-11`), no `2026-12`. |
| **Zona horaria hacia adelante (UTC+1)** | `appt-tz-es` (`2026-11-30T23:30:00Z`, `Europe/Madrid`) | Queda en fecha local `20261201` (`2026-12`), no `2026-11`. |
| **Duplicado exacto** | `appt-dup-exact` (2 filas idénticas) | Se deduplica a 1 sola fila de hechos. |
| **Duplicado multiversión desordenado** | `appt-dup-ver` (`v2 attended` antes de `v1 booked`) | Conserva la mayor versión (`v2`, `attended`). |
| **Cambio de especialidad SCD Tipo 2** | `appt-scd2-v1` (antes de `2026-11-15`), `appt-scd2-v2` (después) | `v1` conserva `sp-gen`; `v2` obtiene `sp-card\|sp-gen`. |
| **Citas reprogramadas (CA2)** | `appt-resched-orig` → `appt-resched-new` | Enlazadas por `rescheduled_to_id`/`rescheduled_from_id`; excluidas de la Tasa de Cancelación. |
| **Errores de calidad de datos** | `appt-err-neg-duration`, `appt-err-bad-status`, `appt-err-duration-math`, `appt-err-created-after-start` | Rechazadas y excluidas de `fact_appointment` y KPIs. |

## Archivos

- `olap/control-dataset/generate_control_dataset.py`: generador puro en Python (sin Spark ni SQL) que produce `data/raw/*.jsonl` y `data/expected/*.csv`.
- `olap/control-dataset/data/expected/expected_facts.csv`: filas de hechos, fechas locales, enlaces y especialidades SCD2 esperadas.
- `olap/control-dataset/data/expected/expected_kpis.csv`: conteos por estado, Tasa de Cancelación y Tasa de Ausentismo por `(clinic_id, scheduled_month)`.
- `olap/control-dataset/data/expected/expected_rejected.csv`: citas inválidas que deben ser rechazadas.
- `olap/control-dataset/compare_control_output.py`: ejecuta el ETL real en PySpark sobre `data/raw/` y compara cada fila y métrica contra `data/expected/*.csv`.

## Ejecución y Verificación

Ejecute desde la raíz. El comparador usa la imagen `medicitas-airflow:local`, construida por `docker compose --profile olap build airflow`.

```bash
# 1. Verificar que los JSONL y CSVs esperados coinciden con el generador determinista
python3 olap/control-dataset/generate_control_dataset.py --check

# 2. Ejecutar el comparador Spark contra los CSVs independientes
docker run --rm --entrypoint python -v "$PWD/olap:/olap:ro" -w /tmp \
  -e PYTHONPATH=/olap/spark/jobs medicitas-airflow:local \
  /olap/control-dataset/compare_control_output.py

# 3. Ejecutar toda la suite de pruebas PySpark incluyendo test_control_dataset.py
npm run test:etapa2 -- --docker
```
