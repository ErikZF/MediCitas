# Etapa 2 (OLAP) — Seguimiento de progreso

[English](progress.md) · **Español**

Fuente de verdad: [PY-Etapa2-OLAP.pdf](../../PY-Etapa2-OLAP.pdf) (grupo de tres integrantes — SCD tipo 2 obligatorio).
Leyenda: `[x]` Completo · `[~]` Parcial / falta evidencia E2E · `[ ]` Pendiente.

## 1. Resumen de rúbrica (100 pts)

| ID | Criterio | Pts | Estado | Brechas principales |
| --- | --- | ---: | :---: | --- |
| R1 | Extracción por lotes (`E2-1`–`E2-3`) | 12 | `[x]` | — |
| R2 | ETL con Spark (`E2-4`, `E2-5`) | 15 | `[x]` | — |
| R3 | Orquestación con Airflow (`E2-6`) | 11 | `[~]` | Registrar ejecución real del DAG con falla y reintento |
| R4 | Warehouse e indicadores (`E2-7`–`E2-9`) | 15 | `[x]` | — |
| R5 | Calidad, seguridad y pruebas (`E2-10`, `CA7`–`CA8`) | 7 | `[x]` | — |
| R6 | Optimización medida (`E2-12`) | 5 | `[x]` | — |
| R7 | SCD tipo 2 (`dim_professional`) | 5 | `[x]` | — |
| R8 | Argumentación y defensa | 15 | `[~]` | Cada integrante ensaya la defensa individual |
| R9 | Profesionalidad y entrega (`E2-11`, Entregables) | 15 | `[~]` | Instalación limpia con recursos medidos, tags de git, video |

## 2. Requisitos (`E2-1` – `E2-12` + SCD2)

- `[x]` **E2-1 · Datos de origen**: Versionado OLTP (`database/appointments/init.sql`, `upgrade-olap-versioning.sql`), sin borrado físico, esquema de extracción documentado (`docs/olap-extraction.es.md`).
- `[x]` **E2-2 · Selección incremental y punto de control**: Límites de ventana y avance del punto de control tras persistir (`window.py`, `extract_appointments.py`, `batch_registry.py`); pruebas en PostgreSQL demuestran que el corte espera los commits tardíos y que 40 reservas que compiten con 5 cortes caen en exactamente una ventana (`appointment-versioning.test.ts`).
- `[x]` **E2-3 · Lotes recuperables**: Lotes validados por manifiesto, escrituras incompletas ignoradas y reprocesamiento probado (`raw_batch_writer.py`, `test_extract_appointments.py`).
- `[x]` **E2-4 · Carga inicial e incremental**: Corte y extracción incremental; cada ejecución aplica solo los lotes pendientes y reconstruye solo los meses afectados ([publicación](../olap-publication.es.md), `test_publication.py`).
- `[x]` **E2-5 · Transformaciones PySpark y cuarentena**: Esquema explícito, normalización de zonas horarias, deduplicación entre ejecuciones y control de versiones (`transform_load.py`); rechazados con motivo en `wh.quarantine_appointment` ([cuarentena](../olap-quarantine.es.md), `test_quarantine.py`).
- `[~]` **E2-6 · DAG de Airflow**: DAGs de pipeline y backfill con reintentos, parámetros, bloqueo de concurrencia y métricas existen (`olap/airflow/dags/`). **Pendiente**: evidenciar ejecución programada, manual, backfill y falla/reintento en la pila activa.
- `[x]` **E2-7 · Warehouse dimensional**: Esquema estrella en Parquet catalogado en Hive Metastore, particionado por `scheduled_month` (`olap/warehouse/schema.sql`, [warehouse](../warehouse.es.md)).
- `[x]` **E2-8 · Actualizaciones idempotentes y publicación segura**: Deduplicación, monotonicidad de versión y vínculo de reprogramaciones (`test_transform_load.py`, `test_rescheduled_ca2.py`); staging separado, validación, registro `_publications`, compuerta `wh.v_publication_gate` y recuperación ([publicación](../olap-publication.es.md), `test_publication.py`).
- `[x]` **E2-9 · Cuatro indicadores y dashboard Superset**: Cuatro vistas Spark SQL + `v_last_successful_load` + conciliación con control (`test_control_dataset.py`) + dashboard Superset (`provision_kpi_dashboard.py`, publicado automáticamente); sin caché de datos y con la compuerta de publicación, así que no hay resultados viejos ni parciales ([Superset](../olap-superset-security.es.md#caché-y-frescura)); una cuenta de clínica ve los cuatro gráficos y la última carga del lote más reciente en la pila ([captura](dashboard-clinic-sj.png)).
- `[x]` **E2-10 · Aislamiento y privacidad**: Datos sintéticos, sin PII en extracción/warehouse; cuenta ETL `olap_reader` con permisos por columna, sin tablas con PII, de solo lectura y con contraseña desde el entorno ([cuenta ETL](../olap-extraction.es.md#cuenta-etl-olap_reader-e2-10), `olap-reader.test.ts`). Cuentas de clínica en Superset con un rol de lectura (sin SQL Lab, Explore ni edición), un rol y una regla RLS por clínica sobre los cinco datasets ([Superset](../olap-superset-security.es.md)); `verify_isolation.py` pasó 67/67 en la pila.
- `[~]` **E2-11 · Ejecución local reproducible**: `olap/docker-compose.yml` con volúmenes persistentes; `warehouse-init` y `superset-init` crean el esquema, el dashboard, los roles, las reglas RLS y las cuentas al hacer `up` ([Superset](../olap-superset-security.es.md#orden-de-arranque)); versiones, puertos y comandos de arranque, carga, pruebas y limpieza en el [README](../../README.es.md#etapa-2--olap), incluidos los recursos medidos. **Pendiente**: verificar una instalación limpia desde volúmenes vacíos.
- `[x]` **E2-12 · Optimización medida**: Las consultas del dashboard leían todos los meses; unir `dim_date` también por `scheduled_month` activa la poda dinámica de particiones: mismos resultados, 24 veces menos bytes y mediana entre 12 y 15 % menor en 2 procesos × 5 corridas sobre 200 000 citas generadas ([informe](../olap-performance.es.md), `olap/perf/`).
- `[x]` **SCD2 · Historia de `dim_professional` (módulo de tres)**: Claves sustitutas, vigencias sin solapes, asociación por fecha de creación e idempotencia probadas en Spark (`scd2.py`, `test_professional_scd2.py`); `verify_scd2_e2e.mjs` pasa en la pila, y los volúmenes existentes obtienen la historia con `upgrade-professional-history.sql` ([verificación](pruebas.es.md#verificación-en-la-pila-2026-12-05)).

## 3. Criterios de aceptación (`CA1` – `CA8`)

- `[ ]` **CA1 · Instalación limpia y persistencia**: Arranque limpio con comandos documentados, carga inicial + DAG + consultas, reinicio de Spark/Hive/Superset verificando persistencia de tablas y dashboard.
- `[x]` **CA2 · Recorrido real OLTP → OLAP**: Pruebas de reprogramación en Spark pasan (`test_rescheduled_ca2.py`); `verify_reschedule_e2e.mjs` reserva, reprograma y cancela por la API, corre el DAG y comprueba enlaces y tasa de cancelación en la pila ([verificación](pruebas.es.md#verificación-en-la-pila-2026-12-05)).
- `[x]` **CA3 · Repetición / idempotencia**: Repetición de lote y del mismo cambio publicado verificada en Spark (`test_extract_appointments.py`, `test_publication.py`); una repetición completa por el DAG (`after_seq = 0`) mantiene 1035 hechos para 1035 citas ([verificación](pruebas.es.md#verificación-en-la-pila-2026-12-05)).
- `[x]` **CA4 · Recuperación ante fallas**: Interrupción de extracción, de registro y del lock probadas; una prueba interrumpe la publicación de una partición y verifica consultas bloqueadas hasta recuperar sin perder citas ajenas al lote (`test_extract_appointments.py`, `test_etl_run_metrics.py`, `test_publication.py`).
- `[x]` **CA5 · Calidad y orden**: Control de versiones atrasadas y conciliación con CSV de control pasan; la cuarentena coincide exactamente con `expected_rejected.csv` (`test_control_dataset.py`, `test_quarantine.py`).
- `[x]` **CA6 · Conciliación de KPIs**: Cuatro vistas, periodos vacíos, denominadores nulos y anticipación pasan en Spark (`test_control_dataset.py`); en la pila los cuatro gráficos muestran las citas del lote nuevo y la hora de la última carga de esa corrida ([verificación](pruebas.es.md#verificación-en-la-pila-2026-12-05)).
- `[x]` **CA7 · Aislamiento por clínica**: `verify_isolation.py` prueba cuentas de clínica restringidas sobre datasets, filtros manipulados, `OR 1 = 1`, subconsultas, claves de caché, otros dashboards y APIs de administración: 67/67 en la pila ([verificación](pruebas.es.md#verificación-en-la-pila-2026-12-05)).
- `[x]` **CA8 · Regresión Etapa 1 y medición**: `npm run test:all` pasa con la pila OLAP encendida (525 pruebas); reservas concurrentes durante el corte probadas; experimento `E2-12` reproducido en dos procesos ([informe](../olap-performance.es.md)).

## 4. Entregables (Sección 7)

- `[~]` **D1 · Código y versiones**: `.gitignore` deja fuera `node_modules`, `.venv`, `.env` y volúmenes. Tag `etapa1-entrega` en el commit de entrega de la Etapa 1. **Pendiente**: tag del commit final de la Etapa 2.
- `[x]` **D2 · Documentación Markdown**: Sección de Etapa 2 e índice en el README, [diagrama de arquitectura](../olap-architecture.es.md), [warehouse](../warehouse.es.md), [publicación](../olap-publication.es.md), [RLS en Superset](../olap-superset-security.es.md), [rendimiento](../olap-performance.es.md), [matriz requisito–prueba](pruebas.es.md).
- `[~]` **D3 · Resultados verificables**: Conjunto de control + CSV esperados listos (`olap/control-dataset/`); generador de rendimiento con semilla y resultados crudos (`olap/perf/`); agregar reportes/logs de pruebas de Etapa 2 y exportaciones automatizadas de Superset.
- `[ ]` **D4 · Video (≤ 10 min)**: Mostrar operación OLTP → KPI en Superset, filtros, DAG, repetición sin duplicados y recuperación de carga interrumpida; enlazar desde el README.
- `[~]` **D5 · Declaración de uso de IA**: Párrafo de Etapa 2 en `README.md`/`README.es.md` (herramienta, partes, verificaciones). **Pendiente**: agregar cualquier otra herramienta que haya usado el equipo.

## 5. Lo que falta

1. Instalación limpia desde un volumen vacío y prueba de reinicio (`CA1`, `E2-11`).
2. Evidencia de ejecución programada, backfill y falla/reintento en Airflow (`E2-6`); la corrida manual ya está registrada en la [matriz](pruebas.es.md).
3. Reportes/logs relevantes y exportaciones de Superset (`D3`).
4. Tag de git para la Etapa 2 (`D1`), video (`D4`) y ensayo de defensa (`R8`).
5. Confirmar que la declaración de IA incluye todas las herramientas usadas (`D5`).
