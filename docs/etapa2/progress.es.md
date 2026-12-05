# Etapa 2 (OLAP) — Seguimiento de progreso

[English](progress.md) · **Español**

Fuente de verdad: `PY-Etapa2-OLAP.pdf` (grupo de tres integrantes — SCD tipo 2 obligatorio).
Leyenda: `[x]` Completo · `[~]` Parcial / falta evidencia E2E · `[ ]` Pendiente.

## 1. Resumen de rúbrica (100 pts)

| ID | Criterio | Pts | Estado | Brechas principales |
| --- | --- | ---: | :---: | --- |
| R1 | Extracción por lotes (`E2-1`–`E2-3`) | 12 | `[x]` | — |
| R2 | ETL con Spark (`E2-4`, `E2-5`) | 15 | `[x]` | — |
| R3 | Orquestación con Airflow (`E2-6`) | 11 | `[~]` | Registrar ejecución real del DAG con falla y reintento |
| R4 | Warehouse e indicadores (`E2-7`–`E2-9`) | 15 | `[~]` | Actualización del dashboard tras un lote en la pila; `warehouse.md` en inglés |
| R5 | Calidad, seguridad y pruebas (`E2-10`, `CA7`–`CA8`) | 7 | `[~]` | Ejecutar `verify_isolation.py` en la pila (`CA7`); `CA8` |
| R6 | Optimización medida (`E2-12`) | 5 | `[x]` | — |
| R7 | SCD tipo 2 (`dim_professional`) | 5 | `[~]` | Ejecutar `verify_scd2_e2e.mjs` contra la pila activa |
| R8 | Argumentación y defensa | 15 | `[ ]` | Preparación individual de defensa (recorrido, alternativas, fallas, límites) |
| R9 | Profesionalidad y entrega (`E2-11`, Entregables) | 15 | `[~]` | Verificar instalación limpia, tag de Etapa 1, README de Etapa 2, video y declaración de IA |

## 2. Requisitos (`E2-1` – `E2-12` + SCD2)

- `[x]` **E2-1 · Datos de origen**: Versionado OLTP (`database/appointments/init.sql`, `upgrade-olap-versioning.sql`), sin borrado físico, esquema de extracción documentado (`docs/olap-extraction.es.md`).
- `[x]` **E2-2 · Selección incremental y punto de control**: Límites de ventana y avance del punto de control tras persistir (`window.py`, `extract_appointments.py`, `batch_registry.py`); pruebas en PostgreSQL demuestran que el corte espera los commits tardíos y que 40 reservas que compiten con 5 cortes caen en exactamente una ventana (`appointment-versioning.test.ts`).
- `[x]` **E2-3 · Lotes recuperables**: Lotes validados por manifiesto, escrituras incompletas ignoradas y reprocesamiento probado (`raw_batch_writer.py`, `test_extract_appointments.py`).
- `[x]` **E2-4 · Carga inicial e incremental**: Corte y extracción incremental; cada ejecución aplica solo los lotes pendientes y reconstruye solo los meses afectados ([publicación](../olap-publication.es.md), `test_publication.py`).
- `[x]` **E2-5 · Transformaciones PySpark y cuarentena**: Esquema explícito, normalización de zonas horarias, deduplicación entre ejecuciones y control de versiones (`transform_load.py`); rechazados con motivo en `wh.quarantine_appointment` ([cuarentena](../olap-quarantine.es.md), `test_quarantine.py`).
- `[~]` **E2-6 · DAG de Airflow**: DAGs de pipeline y backfill con reintentos, parámetros, bloqueo de concurrencia y métricas existen (`olap/airflow/dags/`). **Pendiente**: evidenciar ejecución programada, manual, backfill y falla/reintento en la pila activa.
- `[x]` **E2-7 · Warehouse dimensional**: Esquema estrella en Parquet catalogado en Hive Metastore, particionado por `scheduled_month` (`olap/warehouse/schema.sql`). **Pendiente**: agregar `docs/warehouse.md` en inglés.
- `[x]` **E2-8 · Actualizaciones idempotentes y publicación segura**: Deduplicación, monotonicidad de versión y vínculo de reprogramaciones (`test_transform_load.py`, `test_rescheduled_ca2.py`); staging separado, validación, registro `_publications`, compuerta `wh.v_publication_gate` y recuperación ([publicación](../olap-publication.es.md), `test_publication.py`).
- `[~]` **E2-9 · Cuatro indicadores y dashboard Superset**: Cuatro vistas Spark SQL + `v_last_successful_load` + conciliación con control (`test_control_dataset.py`) + dashboard Superset (`provision_kpi_dashboard.py`, publicado automáticamente); sin caché de datos y con la compuerta de publicación, así que no hay resultados viejos ni parciales ([Superset](../olap-superset-security.es.md#caché-y-frescura)). **Pendiente**: verificar la actualización del dashboard tras un nuevo lote.
- `[~]` **E2-10 · Aislamiento y privacidad**: Datos sintéticos, sin PII en extracción/warehouse; cuenta ETL `olap_reader` con permisos por columna, sin tablas con PII, de solo lectura y con contraseña desde el entorno ([cuenta ETL](../olap-extraction.es.md#cuenta-etl-olap_reader-e2-10), `olap-reader.test.ts`). Cuentas de clínica en Superset con un rol de lectura (sin SQL Lab, Explore ni edición), un rol y una regla RLS por clínica sobre los cinco datasets ([Superset](../olap-superset-security.es.md)). **Pendiente**: ejecutar `verify_isolation.py` en la pila.
- `[~]` **E2-11 · Ejecución local reproducible**: `olap/docker-compose.yml` con volúmenes persistentes; `warehouse-init` y `superset-init` crean el esquema, el dashboard, los roles, las reglas RLS y las cuentas al hacer `up` ([Superset](../olap-superset-security.es.md#orden-de-arranque)). **Pendiente**: verificar una instalación limpia; documentar versiones, puertos, recursos de máquina y comandos completos.
- `[x]` **E2-12 · Optimización medida**: Las consultas del dashboard leían todos los meses; unir `dim_date` también por `scheduled_month` activa la poda dinámica de particiones: mismos resultados, 24 veces menos bytes y mediana entre 12 y 15 % menor en 2 procesos × 5 corridas sobre 200 000 citas generadas ([informe](../olap-performance.es.md), `olap/perf/`).
- `[~]` **SCD2 · Historia de `dim_professional` (módulo de tres)**: Claves sustitutas, vigencias sin solapes, asociación por fecha de creación e idempotencia probados en Spark (`scd2.py`, `test_professional_scd2.py`). **Pendiente**: ejecutar verificación E2E en pila activa (`verify_scd2_e2e.mjs`).

## 3. Criterios de aceptación (`CA1` – `CA8`)

- `[ ]` **CA1 · Instalación limpia y persistencia**: Arranque limpio con comandos documentados, carga inicial + DAG + consultas, reinicio de Spark/Hive/Superset verificando persistencia de tablas y dashboard.
- `[~]` **CA2 · Recorrido real OLTP → OLAP**: Pruebas de reprogramación en Spark pasan (`test_rescheduled_ca2.py`). **Pendiente**: recorrido E2E con API (crear/cancelar/finalizar y reprogramar) + DAG (`verify_reschedule_e2e.mjs`).
- `[~]` **CA3 · Repetición / idempotencia**: Repetición de lote y del mismo cambio publicado verificada en Spark (`test_extract_appointments.py`, `test_publication.py`). **Pendiente**: repetir carga completa vía DAG sobre el warehouse publicado.
- `[x]` **CA4 · Recuperación ante fallas**: Interrupción de extracción, de registro y del lock probadas; una prueba interrumpe la publicación de una partición y verifica consultas bloqueadas hasta recuperar sin perder citas ajenas al lote (`test_extract_appointments.py`, `test_etl_run_metrics.py`, `test_publication.py`).
- `[x]` **CA5 · Calidad y orden**: Control de versiones atrasadas y conciliación con CSV de control pasan; la cuarentena coincide exactamente con `expected_rejected.csv` (`test_control_dataset.py`, `test_quarantine.py`).
- `[~]` **CA6 · Conciliación de KPIs**: Cuatro vistas, periodos vacíos, denominadores nulos y anticipación pasan en Spark (`test_control_dataset.py`). **Pendiente**: verificar los cuatro gráficos y su actualización tras un lote en Superset.
- `[~]` **CA7 · Aislamiento por clínica**: `verify_isolation.py` prueba cuentas de clínica restringidas sobre datasets, filtros manipulados, `OR 1 = 1`, subconsultas, claves de caché, otros dashboards y APIs de administración; 67/67 en local con Superset 6.1.0 y 20 fallas al quitar una regla RLS. **Pendiente**: ejecutarlo en la pila.
- `[~]` **CA8 · Regresión Etapa 1 y medición**: Experimento `E2-12` reproducido en dos procesos ([informe](../olap-performance.es.md)); reservas concurrentes durante el corte probadas. **Pendiente**: ejecutar `npm run test:all` con la pila OLAP encendida.

## 4. Entregables (Sección 7)

- `[~]` **D1 · Código y versiones**: Crear tag de Etapa 1 y tag final de Etapa 2; asegurar paquete limpio sin `node_modules`, `.venv`, secretos reales ni volúmenes generados.
- `[~]` **D2 · Documentación Markdown**: Actualizar `README.md`/`README.es.md` para Etapa 2, agregar diagrama de arquitectura de Etapa 2, protocolo de publicación/recuperación, política RLS, `docs/warehouse.md` en inglés, informe de rendimiento y cerrar matriz en `docs/etapa2/pruebas.es.md`.
- `[~]` **D3 · Resultados verificables**: Conjunto de control + CSV esperados listos (`olap/control-dataset/`); generador de rendimiento con semilla y resultados crudos (`olap/perf/`); agregar reportes/logs de pruebas de Etapa 2 y exportaciones automatizadas de Superset.
- `[ ]` **D4 · Video (≤ 10 min)**: Mostrar operación OLTP → KPI en Superset, filtros, DAG, repetición sin duplicados y recuperación de carga interrumpida; enlazar desde el README.
- `[~]` **D5 · Declaración de uso de IA**: Actualizar la declaración en `README.md`/`README.es.md` incluyendo herramientas, partes trabajadas y verificaciones de Etapa 2.

## 5. Orden recomendado de ejecución (mayor impacto primero)

1. **Cuarentena (`E2-5` / `CA5`) + Staging/Publicación por partición y recuperación (`E2-4`, `E2-8` / `CA4`)** — cierra las brechas principales de R2 (15 pts) y R4 (15 pts).
2. **Roles por clínica, RLS en Superset y pruebas automatizadas de aislamiento (`E2-10` / `CA7`)** — cierra R5 (7 pts) y habilita el arranque automatizado de `E2-11`.
3. **Generador de rendimiento + Optimización medida (`E2-12` / `CA8`)** — asegura R6 (5 pts).
4. **Verificación E2E completa (`CA1`–`CA8` + `SCD2`) + Regresión Etapa 1 (`npm run test:all`)** — convierte los `[~]` en `[x]` con evidencia reproducible.
5. **Cierre de entrega (`R9`)**: tags de Etapa 1/2, sincronización de README/docs de Etapa 2, declaración de IA actualizada y video ≤10 min.
