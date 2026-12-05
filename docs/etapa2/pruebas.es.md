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
| E2-1 · Contrato y último estado | `test_window_and_schema.py` comprueba las columnas del contrato. `test_transform_load.py` conserva la versión más nueva en el hecho. | Conciliar la extracción y la API en el mismo recorrido. |
| E2-2 · Corte, ventana y registro de avance | `test_window_and_schema.py` prueba los límites y `test_etl_run_metrics.py` prueba el avance con un almacén simulado. [`appointment-versioning.test.ts`](../../services/appointments-service/tests/integration/appointment-versioning.test.ts) comprueba que el corte espera los commits tardíos y que 40 reservas que compiten con 5 cortes caen en exactamente una ventana. | — |
| E2-3 · Lotes crudos | `test_extract_appointments.py` comprueba el manifiesto, la repetición y una escritura fallida. | Verificar recuperación con la ingesta desplegada. |
| E2-4 · Carga inicial e incremental | `test_extract_appointments.py` comprueba la ventana histórica y el arranque desde el punto de control. `test_publication.py` publica la carga inicial y reconstruye solo el mes afectado. | Conciliar en el stack una carga histórica seguida de una incremental. |
| E2-5 · Idempotencia | `test_extract_appointments.py` repite la ventana y `test_transform_load.py` deduplica hechos por versión. | Repetir el lote en el warehouse publicado mediante el DAG. |
| E2-6 · Orquestación y reproceso | `test_etl_run_metrics.py` prueba exclusión de ejecuciones simultáneas, recuperación y filtrado por rango. | Ejecutar los DAG según la [guía de Airflow](../olap-airflow-retries-metrics.es.md). |
| E2-7 · Modelo dimensional y SCD2 | `test_professional_scd2.py` comprueba vigencias y asociación al hecho. | Ejecutar la [prueba SCD2 por API y DAG](../../olap/spark/scripts/verify_scd2_e2e.mjs). |
| E2-8 · Cambios de estado | `test_transform_load.py` elige la versión vigente y `test_rescheduled_ca2.py` comprueba el vínculo entre citas. `test_publication.py` actualiza citas publicadas, mueve una de mes, rechaza versiones antiguas y una preparación inválida. | — |
| E2-9 · Indicadores | `test_control_dataset.py` ejecuta las cuatro vistas, concilia el control y combina grupos sumando sus componentes. | Repetir la conciliación con cuentas de clínica en Superset. |
| E2-10 · Privacidad y mínimo privilegio | `test_extract_appointments.py` y `test_transform_load.py` comprueban exclusión o rechazo de datos de pacientes. `olap-reader.test.ts` comprueba que la cuenta ETL lee solo las columnas extraídas, no puede leer `patient`, `app_user` ni `clinical_note` y no puede escribir. | RLS de Superset por clínica en la pila completa. |
| E2-11 · Automatización de instalación | [Compose OLAP](../../olap/docker-compose.yml) con `warehouse-init` y `superset-init`, y [migración de versionado](../../database/updates/appointments/upgrade-olap-versioning.sql). | Verificar instalación limpia y con volúmenes antiguos. |
| E2-12 · Optimización medida | [`run_experiment.py`](../../olap/perf/run_experiment.py) compara ambas vistas con `exceptAll`, mide 5 corridas alternadas por variante y lee las métricas del escaneo; [informe](../olap-performance.es.md). | Repetirlo a través de Spark Thrift Server. |
| CA1 · Instalación y persistencia | [Guía de carga y catálogo](../warehouse.es.md), con un procedimiento de verificación separado de esta suite. | Probar instalación y reinicio en otra máquina. |
| CA2 · Recorrido de la cita | `test_rescheduled_ca2.py` comprueba en Spark los vínculos y la exclusión de reprogramadas de la tasa de cancelación. | Ejecutar el [recorrido por API y DAG](../../olap/spark/scripts/verify_reschedule_e2e.mjs). |
| CA3 · Repetición | `test_extract_appointments.py` repite la ventana sin reescribir el lote. `test_publication.py` publica dos veces el mismo cambio con hechos idénticos. | Repetir la carga completa mediante el DAG. |
| CA4 · Fallas y recuperación | `test_extract_appointments.py` cubre escritura y registro interrumpidos. `test_etl_run_metrics.py` recupera el bloqueo de ejecución. `test_publication.py` interrumpe la publicación de una partición: consultas bloqueadas hasta recuperar o revertir. | — |
| CA5 · Calidad y conciliación | `test_control_dataset.py` compara los hechos con el CSV de control y la cuarentena con `expected_rejected.csv` (cita y motivo). `test_quarantine.py` cubre cada motivo y su precedencia. | — |
| CA6 · KPI | `test_control_dataset.py` comprueba los cuatro filtros por separado, los vacíos, los divisores cero, la anticipación de la nueva cita y la última carga exitosa. | Verificar los cuatro gráficos con roles de clínica en #117. |
| CA7 · Aislamiento | [`verify_isolation.py`](../olap-superset-security.es.md#prueba-ca7) inicia sesión con dos cuentas de clínica e intenta ver otras clínicas con filtros, `OR 1 = 1`, subconsultas, la caché, otros dashboards y APIs de administración. | Ejecutarlo en la pila después del DAG. |
| CA8 · Regresión de Etapa 1 | `npm run test:all` en [package.json](../../package.json); reservas concurrentes durante el corte en [`appointment-versioning.test.ts`](../../services/appointments-service/tests/integration/appointment-versioning.test.ts); [experimento `E2-12`](../olap-performance.es.md). | Ejecutar la suite con la pila OLAP encendida y comparar con la línea base de Etapa 1. |
