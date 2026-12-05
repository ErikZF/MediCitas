# Warehouse de citas

[English](warehouse.md) · **Español**

El warehouse es un esquema estrella en Parquet, registrado en Hive Metastore como la base `wh` y
consultado a través de Spark Thrift Server. Lo define `olap/warehouse/schema.sql`; `warehouse-init`
lo aplica al arrancar la pila, y cada corrida del DAG lo vuelve a aplicar antes de cargar.

## Modelo

| Tabla | Granularidad | Notas |
| --- | --- | --- |
| `fact_appointment` | Una fila por cita, en su última versión | Snapshot acumulativo: estado, fechas, duración, anticipación, enlaces de reprogramación, `source_version`, `batch_id`. Particionada por `scheduled_month`, el mes local de la cita en su clínica |
| `dim_clinic` | Una fila por clínica | Clave sustituta `clinic_key`, zona horaria |
| `dim_service` | Una fila por servicio de clínica | Incluye el nombre de la especialidad |
| `dim_professional` | Una fila por versión del profesional (SCD2) | `valid_from`, `valid_to`, `is_current`; el hecho apunta a la versión vigente al crear la cita ([SCD2](olap-professional-scd2.es.md)) |
| `dim_date` | Una fila por fecha | `date_key` como `yyyyMMdd` |
| `quarantine_appointment` | Una fila por versión rechazada y motivo | No aparece en el dashboard ([cuarentena](olap-quarantine.es.md)) |
| `etl_run` | Una fila por intento de corrida | Ventana, filas y estado, copiados de `olap_meta` |

Las claves sustitutas son hashes SHA-256 de las claves de origen, así que no cambian entre cargas.

## Vistas

| Vista | Uso |
| --- | --- |
| `v_publication_gate` | `true` cuando se puede consultar; falla con `Warehouse publication ... in progress` mientras se publica ([publicación](olap-publication.es.md)) |
| `v_appointment_detail` | Hecho unido a sus cuatro dimensiones, detrás de la compuerta. Une `dim_date` también por `scheduled_month` para que un filtro de periodo pode meses ([rendimiento](olap-performance.es.md)) |
| `v_kpi_appointment_status`, `v_kpi_absence`, `v_kpi_cancellation`, `v_kpi_lead_time` | Los cuatro indicadores por clínica, fecha, profesional y servicio, con numeradores y denominadores ([indicadores](etapa2/indicadores.es.md)) |
| `v_last_successful_load` | Hora de la última corrida exitosa, una fila por clínica para que le aplique RLS |
| `v_cancellation_kpi` | Tasas mensuales de cancelación y reprogramación que usa la prueba de reprogramación ([CA2](olap-rescheduled-appointments.es.md)) |

## Privacidad

La extracción nunca lee `patient_id`, nombres, identificaciones, contactos, notas clínicas ni ids de
usuarios ([cuenta ETL](olap-extraction.es.md#cuenta-etl-olap_reader-e2-10)). El contrato crudo
(`olap/warehouse/raw-contract.json`) acepta solo las columnas enumeradas y rechaza cualquier otro
campo. Una fila en cuarentena conserva el registro extraído, que no tiene datos de pacientes.

## Prueba de arranque con datos sintéticos

Esta prueba carga un lote sintético en un warehouse vacío y lo verifica desde otra sesión Spark. Va
aparte del DAG.

- `olap/warehouse/generate.py` genera el lote y sus resultados esperados.
- `olap/spark/jobs/load_warehouse.py` lo transforma y carga; `verify_warehouse.py` lo comprueba.
- `olap/warehouse/verify.ps1` prepara el entorno y ejecuta ambos.

Desde PowerShell en la raíz del repositorio, con Python 3.11 o posterior, Docker Desktop activo y el
`.env` raíz preparado desde `.env.example`:

```powershell
python olap/warehouse/generate.py --output test-results/warehouse-control
python olap/warehouse/generate.py --output test-results/warehouse-control --check
./olap/warehouse/verify.ps1
```

`-VerifyOnly` comprueba sin volver a cargar, `-Python` indica la ruta de Python y `-LocalCatalog`
usa un catálogo Derby en un volumen separado. La carga completa falla si el warehouse ya tiene
citas.

## Resultados registrados

- La carga pasó con Spark 3.5.10, Hive Metastore 3.1.3 y PostgreSQL 16, y la verificación pasó
  desde otra sesión y tras reiniciar los tres servicios sin volver a cargar.
- Hive 4.2.1 fallaba con `Invalid method name: 'get_table'`; por eso la pila usa Hive 3.1.3 con su propio catálogo
  `metastore_spark35`.
- Los logs `test-results/warehouse-remote.log`, `test-results/catalog-fixed-load.log` y
  `test-results/catalog-fixed-restart.log` son resultados locales ignorados por Git; no se incluyen
  en un clon. Los comandos anteriores permiten repetir la comprobación.
