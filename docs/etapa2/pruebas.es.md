# Pruebas de la Etapa 2

[English](pruebas.md)

Ejecuta `npm run test:etapa2 -- --docker` desde la raíz. El contenedor usa datos
sintéticos y monta el código en solo lectura. Si ya tienes Java y el entorno
Python con `olap/spark/requirements-dev.txt`, ejecuta `npm run test:etapa2`.

## Matriz de requisitos

Las rutas de pruebas Python son relativas a `olap/spark/tests`. El comando
ejecuta esa suite en Spark local. Los enlaces a guías, configuración y scripts
identifican evidencia disponible para comprobaciones fuera de la suite.

| Requisito | Prueba o evidencia disponible | Pendiente |
|---|---|---|
| E2-1 · Contrato y último estado | `test_window_and_schema.py` comprueba las columnas del contrato. `test_transform_load.py` conserva la versión más nueva en el hecho. | [Verificado](#verificación-en-la-pila-2026-12-05); la instalación limpia sigue pendiente en CA1. |
| E2-2 · Corte, ventana y registro de avance | `test_window_and_schema.py` prueba los límites y `test_etl_run_metrics.py` prueba el avance con un almacén simulado. [`appointment-versioning.test.ts`](../../services/appointments-service/tests/integration/appointment-versioning.test.ts) comprueba que el corte espera los commits tardíos y que 40 reservas que compiten con 5 cortes caen en exactamente una ventana. | — |
| E2-3 · Lotes crudos | `test_extract_appointments.py` comprueba el manifiesto, la repetición y una escritura fallida. | Verificar recuperación con la ingesta desplegada. |
| E2-4 · Carga inicial e incremental | `test_extract_appointments.py` comprueba la ventana histórica y el arranque desde el punto de control. `test_publication.py` publica la carga inicial y reconstruye solo el mes afectado. | [Verificado](#verificación-en-la-pila-2026-12-05); la instalación limpia sigue pendiente en CA1. |
| E2-5 · Transformaciones y cuarentena | `test_transform_load.py` comprueba deduplicación, fechas y versiones; `test_quarantine.py` valida motivos de rechazo y `test_control_dataset.py` concilia los CSV esperados. | — |
| E2-6 · Orquestación y reproceso | `test_etl_run_metrics.py` prueba exclusión de ejecuciones simultáneas, recuperación y filtrado por rango. | Registrar ejecución programada, backfill y falla/reintento; la corrida manual está documentada abajo. |
| E2-7 · Modelo dimensional y SCD2 | `test_professional_scd2.py` comprueba vigencias y asociación al hecho. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| E2-8 · Actualizaciones idempotentes y publicación | `test_transform_load.py` elige la versión vigente y `test_rescheduled_ca2.py` comprueba el vínculo entre citas. `test_publication.py` actualiza citas publicadas, mueve una de mes, rechaza versiones antiguas y una preparación inválida. | — |
| E2-9 · Indicadores | `test_control_dataset.py` ejecuta las cuatro vistas, concilia el control y combina grupos sumando sus componentes. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| E2-10 · Privacidad y mínimo privilegio | `test_extract_appointments.py` y `test_transform_load.py` comprueban exclusión o rechazo de datos de pacientes. `olap-reader.test.ts` comprueba que la cuenta ETL lee solo las columnas extraídas, no puede leer `patient`, `app_user` ni `clinical_note` y no puede escribir. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| E2-11 · Automatización de instalación | [Compose OLAP](../../olap/docker-compose.yml) con `warehouse-init` y `superset-init`, y [migración de versionado](../../database/updates/appointments/upgrade-olap-versioning.sql). | Verificar instalación limpia y persistencia (CA1). |
| E2-12 · Optimización medida | [`run_experiment.py`](../../olap/perf/run_experiment.py) compara ambas vistas con `exceptAll`, mide 5 corridas alternadas por variante y lee las métricas del escaneo; [informe](../olap-performance.es.md). | Medido en Spark local; no se midió a través de Spark Thrift Server (límite del informe). |
| CA1 · Instalación y persistencia | [Guía de carga y catálogo](../warehouse.es.md), con un procedimiento de verificación separado de esta suite. | Instalación desde volúmenes vacíos y prueba de reinicio. |
| CA2 · Recorrido de la cita | `test_rescheduled_ca2.py` comprueba en Spark los vínculos y la exclusión de reprogramadas de la tasa de cancelación. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| CA3 · Repetición | `test_extract_appointments.py` repite la ventana sin reescribir el lote. `test_publication.py` publica dos veces el mismo cambio con hechos idénticos. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| CA4 · Fallas y recuperación | `test_extract_appointments.py` cubre escritura y registro interrumpidos. `test_etl_run_metrics.py` recupera el bloqueo de ejecución. `test_publication.py` interrumpe la publicación de una partición: consultas bloqueadas hasta recuperar o revertir. | — |
| CA5 · Calidad y conciliación | `test_control_dataset.py` compara los hechos con el CSV de control y la cuarentena con `expected_rejected.csv` (cita y motivo). `test_quarantine.py` cubre cada motivo y su precedencia. | — |
| CA6 · KPI | `test_control_dataset.py` comprueba los cuatro filtros por separado, los vacíos, los divisores cero, la anticipación de la nueva cita y la última carga exitosa. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| CA7 · Aislamiento | [`verify_isolation.py`](../olap-superset-security.es.md#prueba-ca7) inicia sesión con dos cuentas de clínica e intenta ver otras clínicas con filtros, `OR 1 = 1`, subconsultas, la caché, otros dashboards y APIs de administración. | [Verificado](#verificación-en-la-pila-2026-12-05) |
| CA8 · Regresión de Etapa 1 | `npm run test:all` en [package.json](../../package.json); reservas concurrentes durante el corte en [`appointment-versioning.test.ts`](../../services/appointments-service/tests/integration/appointment-versioning.test.ts); [experimento `E2-12`](../olap-performance.es.md). | [Verificado](#verificación-en-la-pila-2026-12-05) |

## Verificación en la pila (2026-12-05)

También se comprobó el arranque de metadatos con volúmenes vacíos y separados.
El healthcheck TCP de [Compose OLAP](../../olap/docker-compose.yml) mantuvo
`olap-meta-init` esperando al servidor PostgreSQL definitivo: tanto el arranque
normal como uno con 15 segundos adicionales de inicialización SQL terminaron
con código 0. En `06b87bf` (`origin/main`), ambos terminaron con código 2
(conexión rechazada). Esto verifica la disponibilidad de metadatos; CA1 todavía
requiere la evidencia restante de instalación limpia indicada abajo.

Ejecutada en la máquina del equipo con `docker compose --profile olap up --build -d`, sobre el seed de
la Etapa 1 (1035 citas, 3 clínicas).

| Comprobación | Comando | Resultado |
| --- | --- | --- |
| Servicios de inicio | `docker compose --profile olap ps -a` | `warehouse-init` y `superset-init` terminaron con 0 |
| Cuenta ETL en volúmenes existentes | `olap-reader.sql` + `password-olap-reader.sql` | Aplicada; `olap_reader` recibe `permission denied` en `patient` |
| DAG incremental | `airflow dags test medicitas_olap_pipeline` | `success` en 75 s |
| Hechos tras la carga | `count(*)`, citas distintas, clínicas | 1035 / 1035 / 3 |
| Repetición completa (CA3) | El mismo DAG con `after_seq = 0` y el mismo conteo | 1035 / 1035 / 3: sin duplicados |
| Aislamiento por clínica (CA7) | `verify_isolation.py` | 67 de 67 comprobaciones pasan |
| Suite PySpark | `npm run test:etapa2 -- --docker` | 73 passed |
| Regresión de Etapa 1 (CA8) | `npm run test:all` | 525 passed, todas las pruebas pasan |
| Reprogramación por la API (CA2) | `node --env-file=.env olap/spark/scripts/verify_reschedule_e2e.mjs` | PASS: original y reemplazo enlazados en ambos sentidos; cancelación de diciembre 2/40, sin contar reprogramadas |
| Historia de profesionales por la API (SCD2) | `upgrade-professional-history.sql` en el volumen existente y luego `node --env-file=.env olap/spark/scripts/verify_scd2_e2e.mjs` | PASS: 3 versiones; la cita anterior al cambio de especialidad apunta a la versión con 2 especialidades y la posterior a la versión con 3 |
| Dashboard con una cuenta de clínica (CA6) | Iniciar sesión como `clinic_sj` después de la prueba SCD2 | Se ven los cuatro gráficos y la última carga (`2026-12-05 10:01:29` UTC, la corrida del DAG de la prueba SCD2); el filtro de clínica ofrece solo la suya; sin SQL Lab en el menú ([captura](dashboard-clinic-sj.png)) |
