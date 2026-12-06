# Warehouse de citas

[English](warehouse.md) · **Español**

El warehouse es un esquema estrella en Parquet, registrado en Hive Metastore como la base `wh` y
consultado a través de Spark Thrift Server. Lo define `olap/warehouse/schema.sql`; `warehouse-init`
lo aplica al arrancar la pila, y cada corrida del DAG lo vuelve a aplicar antes de cargar.

## Modelo

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    dim_clinic ||--o{ fact_appointment : "clinic_key"
    dim_service ||--o{ fact_appointment : "service_key"
    dim_professional ||--o{ fact_appointment : "professional_key (SCD2)"
    dim_date ||--o{ fact_appointment : "scheduled / created"
    fact_appointment |o..o| fact_appointment : "reprogramada"
    etl_run ||..o{ fact_appointment : "batch_id"
    etl_run ||..o{ quarantine_appointment : "batch_id"

    fact_appointment {
        string clinic_id
        string appointment_id
        string clinic_key FK
        string professional_key FK
        string service_key FK
        int created_date_key FK
        int scheduled_date_key FK
        timestamp created_at
        timestamp starts_at
        timestamp ends_at
        timestamp status_changed_at
        timestamp updated_at
        string status
        int duration_minutes
        double lead_hours
        string rescheduled_from_id
        string rescheduled_to_id
        bigint source_version
        string batch_id FK
        timestamp loaded_at
        string scheduled_month "PARTICIÓN"
    }
    dim_clinic {
        string clinic_key PK "SHA-256"
        string clinic_id
        string identifier
        string name
        string time_zone
        boolean is_active
    }
    dim_service {
        string service_key PK "SHA-256"
        string clinic_id
        string service_id
        string specialty_id
        string name
        string specialty_name
        int duration_minutes
        boolean is_active
    }
    dim_professional {
        string professional_key PK "SHA-256"
        string clinic_id
        string professional_id
        string full_name
        boolean is_active
        string_array specialty_ids
        timestamp valid_from
        timestamp valid_to
        boolean is_current
    }
    dim_date {
        int date_key PK "yyyyMMdd"
        date calendar_date
        int calendar_year
        int calendar_month
    }
    quarantine_appointment {
        string batch_id FK
        string clinic_id
        string appointment_id
        bigint source_version
        bigint change_seq
        string reason
        string record
        timestamp rejected_at
    }
    etl_run {
        string run_id PK
        string dag_id
        string mode
        string batch_id
        int attempt_number
        string status
        timestamp started_at
        timestamp finished_at
        double duration_seconds
        bigint window_after
        bigint window_cut
        string date_range_start
        string date_range_end
        bigint rows_extracted
        bigint rows_loaded
        string error_message
    }
```

Las tablas Hive/Parquet no exigen llaves primarias ni foráneas físicas; `PK` y `FK` indican claves dimensionales lógicas.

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
| `v_kpi_appointment_status`, `v_kpi_absence`, `v_kpi_cancellation`, `v_kpi_lead_time` | Los cuatro indicadores por clínica, fecha, profesional y servicio, con numeradores y denominadores ([indicadores](indicadores.es.md)) |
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
- Hive 4.2.1 fallaba con `Invalid method name: 'get_table'` (log en
  `test-results/warehouse-remote.log`); por eso la pila usa Hive 3.1.3 con su propio catálogo
  `metastore_spark35`.
- Logs de las corridas exitosas: `test-results/catalog-fixed-load.log` y
  `test-results/catalog-fixed-restart.log`.
