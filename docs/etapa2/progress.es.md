# Etapa 2 (OLAP) — Seguimiento de progreso

[English](progress.md) · **Español**

Fuente de verdad: `PY-Etapa2-OLAP.pdf` (grupo de tres integrantes — SCD tipo 2 obligatorio).
Leyenda: `[x]` Completo · `[~]` Parcial / falta evidencia E2E · `[ ]` Pendiente.

## 1. Resumen de rúbrica (100 pts)

| ID | Criterio | Pts | Estado | Brechas principales |
| --- | --- | ---: | :---: | --- |
| R1 | Extracción por lotes (`E2-1`–`E2-3`) | 12 | `[~]` | Ejecutar prueba E2E de versionado y desempates en PostgreSQL |
| R2 | ETL con Spark (`E2-4`, `E2-5`) | 15 | `[~]` | Persistir cuarentena con motivo de rechazo; carga incremental por partición afectada |
| R3 | Orquestación con Airflow (`E2-6`) | 11 | `[~]` | Registrar ejecución real del DAG con falla y reintento |
| R4 | Warehouse e indicadores (`E2-7`–`E2-9`) | 15 | `[~]` | Protocolo de staging/publicación con bloqueo de consultas ante fallas; `warehouse.md` en inglés |
| R5 | Calidad, seguridad y pruebas (`E2-10`, `CA7`–`CA8`) | 7 | `[~]` | Roles por clínica, reglas RLS en Superset y pruebas automatizadas de aislamiento (`CA7`) |
| R6 | Optimización medida (`E2-12`) | 5 | `[ ]` | Generador de rendimiento configurable, experimento (≥3 corridas por variante) e informe |
| R7 | SCD tipo 2 (`dim_professional`) | 5 | `[~]` | Ejecutar `verify_scd2_e2e.mjs` contra la pila activa |
| R8 | Argumentación y defensa | 15 | `[ ]` | Preparación individual de defensa (recorrido, alternativas, fallas, límites) |
| R9 | Profesionalidad y entrega (`E2-11`, Entregables) | 15 | `[~]` | Arranque automatizado Compose/Superset, tag de Etapa 1, README de Etapa 2, video y declaración de IA |

## 2. Requisitos (`E2-1` – `E2-12` + SCD2)

- `[x]` **E2-1 · Datos de origen**: Versionado OLTP (`database/appointments/init.sql`, `upgrade-olap-versioning.sql`), sin borrado físico, esquema de extracción documentado (`docs/olap-extraction.es.md`).
- `[~]` **E2-2 · Selección incremental y punto de control**: Límites de ventana y avance del punto de control tras persistir implementados (`window.py`, `extract_appointments.py`, `etl_run.py`). **Pendiente**: prueba de integración de versionado y desempates en PostgreSQL.
- `[x]` **E2-3 · Lotes recuperables**: Lotes validados por manifiesto, escrituras incompletas ignoradas y reprocesamiento probado (`raw_batch_writer.py`, `test_extract_appointments.py`).
- `[~]` **E2-4 · Carga inicial e incremental**: Corte y extracción incremental funcionan. **Pendiente**: evitar recargar todos los lotes y sobrescribir toda la tabla de hechos; reconstruir solo las particiones afectadas.
- `[~]` **E2-5 · Transformaciones PySpark y cuarentena**: Esquema explícito, normalización de zonas horarias, deduplicación entre ejecuciones y control de versiones funcionan (`transform_load.py`). **Pendiente**: guardar registros rechazados por separado con su motivo (cuarentena).
- `[~]` **E2-6 · DAG de Airflow**: DAGs de pipeline y backfill con reintentos, parámetros, bloqueo de concurrencia y métricas existen (`olap/airflow/dags/`). **Pendiente**: evidenciar ejecución programada, manual, backfill y falla/reintento en la pila activa.
- `[x]` **E2-7 · Warehouse dimensional**: Esquema estrella en Parquet catalogado en Hive Metastore, particionado por `scheduled_month` (`olap/warehouse/schema.sql`). **Pendiente**: agregar `docs/warehouse.md` en inglés.
- `[~]` **E2-8 · Actualizaciones idempotentes y publicación segura**: Deduplicación, monotonicidad de versión y vínculo de reprogramaciones funcionan (`test_transform_load.py`, `test_rescheduled_ca2.py`). **Pendiente**: zona de preparación (staging), reconstrucción solo de particiones afectadas, registro de publicación y bloqueo de consultas analíticas durante publicación/recuperación ante fallas.
- `[~]` **E2-9 · Cuatro indicadores y dashboard Superset**: Cuatro vistas Spark SQL + `v_last_successful_load` + conciliación con control (`test_control_dataset.py`) + dashboard Superset (`provision_kpi_dashboard.py`, `cache_timeout: -1`). **Pendiente**: verificar actualización del dashboard tras un nuevo lote y documentar caché/bloqueo de publicación.
- `[~]` **E2-10 · Aislamiento y privacidad**: Datos sintéticos, sin PII en extracción/warehouse, roles `olap-reader.sql` de permisos mínimos. **Pendiente**: cuentas restringidas por clínica en Superset, roles sin SQL Lab ni edición, reglas RLS sobre todos los datasets y prueba de aislamiento en gráficos, datasets, parámetros manipulados y caché.
- `[~]` **E2-11 · Ejecución local reproducible**: `olap/docker-compose.yml` existe con volúmenes persistentes. **Pendiente**: automatizar inicialización e importación de Superset (dashboard, roles y RLS) con `docker compose up --build -d`; documentar versiones, puertos, recursos de máquina y comandos completos.
- `[ ]` **E2-12 · Optimización medida**: Elegir una transformación Spark o consulta Spark SQL, identificar cuello de botella con plan/métricas, ejecutar ≥3 corridas controladas por variante con resultados equivalentes y documentar tiempos, volumen, caché/calentamiento, dispersión y límites.
- `[~]` **SCD2 · Historia de `dim_professional` (módulo de tres)**: Claves sustitutas, vigencias sin solapes, asociación por fecha de creación e idempotencia probados en Spark (`scd2.py`, `test_professional_scd2.py`). **Pendiente**: ejecutar verificación E2E en pila activa (`verify_scd2_e2e.mjs`).

## 3. Criterios de aceptación (`CA1` – `CA8`)

- `[ ]` **CA1 · Instalación limpia y persistencia**: Arranque limpio con comandos documentados, carga inicial + DAG + consultas, reinicio de Spark/Hive/Superset verificando persistencia de tablas y dashboard.
- `[~]` **CA2 · Recorrido real OLTP → OLAP**: Pruebas de reprogramación en Spark pasan (`test_rescheduled_ca2.py`). **Pendiente**: recorrido E2E con API (crear/cancelar/finalizar y reprogramar) + DAG (`verify_reschedule_e2e.mjs`).
- `[~]` **CA3 · Repetición / idempotencia**: Repetición de lote verificada en Spark (`test_extract_appointments.py`, `test_transform_load.py`). **Pendiente**: repetir carga completa vía DAG sobre el warehouse publicado.
- `[~]` **CA4 · Recuperación ante fallas**: Interrupción de extracción y recuperación de lock probadas. **Pendiente**: prueba automatizada que interrumpa publicación de partición Parquet, manteniendo consultas bloqueadas hasta recuperar sin perder citas ajenas al lote.
- `[~]` **CA5 · Calidad y orden**: Control de versiones atrasadas y conciliación con CSV de control pasan (`test_control_dataset.py`). **Pendiente**: verificar almacenamiento de rechazados en cuarentena con motivo.
- `[~]` **CA6 · Conciliación de KPIs**: Cuatro vistas, periodos vacíos, denominadores nulos y anticipación pasan en Spark (`test_control_dataset.py`). **Pendiente**: verificar los cuatro gráficos y su actualización tras un lote en Superset.
- `[ ]` **CA7 · Aislamiento por clínica**: Prueba automatizada con cuentas restringidas de Superset sobre gráficos, consultas de datasets, manipulación de parámetros y respuestas cacheadas.
- `[ ]` **CA8 · Regresión Etapa 1 y medición**: Ejecutar `npm run test:all` (concurrencia, autenticación, RLS y caché) y reproducir el experimento de optimización `E2-12`.

## 4. Entregables (Sección 7)

- `[~]` **D1 · Código y versiones**: Crear tag de Etapa 1 y tag final de Etapa 2; asegurar paquete limpio sin `node_modules`, `.venv`, secretos reales ni volúmenes generados.
- `[~]` **D2 · Documentación Markdown**: Actualizar `README.md`/`README.es.md` para Etapa 2, agregar diagrama de arquitectura de Etapa 2, protocolo de publicación/recuperación, política RLS, `docs/warehouse.md` en inglés, informe de rendimiento y cerrar matriz en `docs/etapa2/pruebas.es.md`.
- `[~]` **D3 · Resultados verificables**: Conjunto de control + CSV esperados listos (`olap/control-dataset/`); agregar parámetros/semilla del generador de rendimiento, reportes/logs de pruebas de Etapa 2 y exportaciones automatizadas de Superset.
- `[ ]` **D4 · Video (≤ 10 min)**: Mostrar operación OLTP → KPI en Superset, filtros, DAG, repetición sin duplicados y recuperación de carga interrumpida; enlazar desde el README.
- `[~]` **D5 · Declaración de uso de IA**: Actualizar la declaración en `README.md`/`README.es.md` incluyendo herramientas, partes trabajadas y verificaciones de Etapa 2.

## 5. Orden recomendado de ejecución (mayor impacto primero)

1. **Cuarentena (`E2-5` / `CA5`) + Staging/Publicación por partición y recuperación (`E2-4`, `E2-8` / `CA4`)** — cierra las brechas principales de R2 (15 pts) y R4 (15 pts).
2. **Roles por clínica, RLS en Superset y pruebas automatizadas de aislamiento (`E2-10` / `CA7`)** — cierra R5 (7 pts) y habilita el arranque automatizado de `E2-11`.
3. **Generador de rendimiento + Optimización medida (`E2-12` / `CA8`)** — asegura R6 (5 pts).
4. **Verificación E2E completa (`CA1`–`CA8` + `SCD2`) + Regresión Etapa 1 (`npm run test:all`)** — convierte los `[~]` en `[x]` con evidencia reproducible.
5. **Cierre de entrega (`R9`)**: tags de Etapa 1/2, sincronización de README/docs de Etapa 2, declaración de IA actualizada y video ≤10 min.
