# Cuarentena de citas (E2-5, CA5)

[English](olap-quarantine.md) · **Español**

La transformación no descarta en silencio: cada cita que no puede llegar al hecho queda en
`wh.quarantine_appointment` con un motivo. Código: `olap/spark/jobs/medicitas_etl/warehouse/quarantine.py`.

## Flujo

1. Se deduplica por `(clinic_id, appointment_id)`: gana la `version` más alta.
2. Esa última versión se valida. Si falla, va a cuarentena y la cita **no** llega al hecho; nunca se
   publica una versión anterior en su lugar (E2-8).
3. Las válidas se enlazan con sus dimensiones. Las que no encuentran clínica, servicio o versión del
   profesional vigente al crearse también van a cuarentena.

## Motivos

Se asigna el primero que falle, en este orden:

| Motivo | Regla |
| --- | --- |
| `missing_required_field` | Falta alguno de: clínica, cita, profesional, servicio, estado, inicio, fin, duración, creación o versión |
| `invalid_status` | Estado fuera de `booked`, `attended`, `no_show`, `cancelled`, `rescheduled` |
| `invalid_version` | `version < 1` |
| `invalid_duration` | Duración `<= 0` o `> 1440` minutos |
| `duration_mismatch` | `ends_at - starts_at` distinto de la duración |
| `created_after_start` | Creada después de su inicio |
| `unknown_clinic` | La clínica no está en `dim_clinic` |
| `unknown_service` | El servicio no está en `dim_service` para esa clínica |
| `unknown_professional_version` | Ninguna versión de `dim_professional` vigente en `created_at` |

## Tabla

| Columna | Contenido |
| --- | --- |
| `batch_id` | Lote que se estaba aplicando |
| `clinic_id`, `appointment_id`, `source_version`, `change_seq` | Identifican la versión rechazada |
| `reason` | Motivo de la tabla anterior |
| `record` | Registro crudo completo en JSON (contrato sin datos de pacientes, E2-10) |
| `rejected_at` | Momento del rechazo |

Una misma versión rechazada aparece una sola vez aunque llegue repetida.

```sql
SELECT reason, COUNT(*) FROM wh.quarantine_appointment GROUP BY reason;
```

## Pruebas

| Prueba | Cubre |
| --- | --- |
| `olap/spark/tests/test_quarantine.py` | Un caso por motivo, precedencia, última versión inválida fuera del hecho, registro completo sin duplicados |
| `olap/spark/tests/test_control_dataset.py` | La cuarentena coincide exactamente con `olap/control-dataset/data/expected/expected_rejected.csv` |
