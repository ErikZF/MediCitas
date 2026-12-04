# Archivo e Historial de Profesionales (SCD Tipo 2)

[English](olap-professional-scd2.md) · **Español**

Versionamiento Slowly Changing Dimension Tipo 2 (SCD2) para `wh.dim_professional`, siguiendo cambios de especialidad y perfil en `users_db` para conservar las especialidades exactas que tenía cada profesional al momento en que se creó cada cita.

## Cómo Funciona

1. **Archivo de Cambios en OLTP (esquema por defecto de `users_db`)**:
   - La tabla `public.professional_history` (definida directamente en `database/users/init.sql`) guarda intervalos inmutables `[valid_from, valid_to)` (`valid_to IS NULL` para la versión vigente) con `full_name`, `is_active` y `specialty_ids` ordenados.
   - Triggers `SECURITY DEFINER` sobre `public.professional` y `public.professional_specialty` inicializan automáticamente la v1 desde `1970-01-01T00:00:00Z`, consolidan escrituras dentro de la misma transacción y cierran la versión anterior (`valid_to = clock_timestamp()`) abriendo una nueva ante cualquier cambio de especialidades, nombre o estado activo.
   - `olap_reader` recibe acceso `SELECT` de solo lectura mediante política RLS (`USING (true)`) directamente en `database/users/olap-reader.sql`.
2. **Extracción y Validación SCD2 en PySpark**:
   - `extract_dimensions.py` extrae `public.professional_history` cuando existe (con respaldo por comparación de snapshots mediante `merge_professional_scd2`).
   - `medicitas_etl/warehouse/scd2.py` valida las invariantes SCD2 (`valid_to > valid_from`, sin traslapes de vigencias y como máximo una versión `is_current = true` por profesional).
3. **Asociación Histórica en Hechos**:
   - `wh.fact_appointment` se enlaza con `wh.dim_professional` mediante:
     `created_at >= valid_from AND (valid_to IS NULL OR created_at < valid_to)`.
   - `wh.v_appointment_detail` expone `professional_specialty_ids`, `professional_valid_from` y `professional_valid_to`.

## Verificación

```bash
# 1. Ejecutar pruebas unitarias de PySpark
docker run --rm -v "$PWD/olap/spark:/work" -w /work medicitas-airflow:latest \
  bash -c "pip install -q pytest && PYTHONPATH=jobs pytest -v tests/test_professional_scd2.py"

# 2. Ejecutar verificación E2E en vivo (reserva antes/después del cambio de especialidad y valida el warehouse)
node olap/spark/scripts/verify_scd2_e2e.mjs
```
