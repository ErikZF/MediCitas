# Warehouse de citas

## Alcance y origen

Contrato provisional de la tarjeta «Definir tablas del warehouse + datos falsos»,
para revisión de Erik y Neithan. Cubre el diseño de E2-7 y prepara E2-5, E2-8,
E2-9, E2-10 y el módulo SCD2. El DDL está en `olap/warehouse/schema.sql` y
el contrato de columnas en `olap/warehouse/raw-contract.json`.

Una fila de `wh.fact_appointment` representa el último estado aplicado de
`(clinic_id, appointment_id)`. Las versiones actualizan esa identidad. Una
reprogramación conserva la cita original y agrega la nueva con `rescheduled_from_id`.
La clave primaria compuesta, las fechas y los estados proceden de
`database/appointments/init.sql`. El trigger `trg_appointment_status_transition`
mantiene `updated_at` y `status_changed_at` según corresponda. Aún faltan en main
`version`, `change_seq`, el corte consistente y el extractor de Erik.

La extracción acepta exclusivamente las columnas del contrato. Nunca selecciona
`patient_id`, datos personales de pacientes, notas clínicas, motivos libres de
cancelación ni identificadores de usuarios. Evitar `SELECT *` en JDBC. Rechazar
campos adicionales antes de leerlos con Spark y antes de escribir cualquier dato.
Los errores de privacidad deben señalar archivo y columna, sin imprimir valores.

## Acuerdo pendiente del lote

El lote sintético usa un JSON por línea, un archivo por entidad, fechas UTC ISO 8601
con sufijo `Z`, `manifest.json` con versión, id, indicador sintético y conteos,
y `_SUCCESS` escrito al final. La carga mínima solo acepta lotes sintéticos completos.
Erik debe confirmar formato, manifiesto, ventana, selección incremental y versión
monotónica antes de conectar JDBC. `change_seq` pertenece al protocolo de extracción,
no a la identidad del hecho. No se simula su existencia en P1.

`professional` es una interfaz histórica propuesta, derivada de `professional` y
`professional_specialty` del OLTP. `specialty_ids`, `valid_from` y `valid_to` son
atributos del contrato, pendientes de la implementación SCD2 de Neithan.
Los demás campos corresponden a tablas de `database/{clinics,users}/init.sql`.

## Diccionario y decisiones

| Tabla | Granularidad y atributos |
| --- | --- |
| dim_clinic | Una clínica. UUID de origen, nombre, identificador, zona y actividad. |
| dim_service | Un servicio dentro de una clínica. Incluye especialidad y duración actual del catálogo. |
| dim_professional | Una versión de profesional dentro de una clínica. Nombre sintético, actividad, especialidades y vigencia. |
| dim_date | Un día local. Clave entera YYYYMMDD, fecha, año y mes. |
| fact_appointment | Una cita por clínica. Claves dimensionales, fechas, estado, duración reservada, anticipación, vínculo, versión y trazabilidad de carga. |

Las claves sustitutas de clínica y servicio son SHA-256 de una tupla JSON con el
tipo y las claves de origen. Profesional añade el inicio de vigencia normalizado.
Son estables entre recargas y se valida su unicidad. Fecha usa YYYYMMDD como clave
determinista. Los UUID del origen se conservan para conciliar.

Las vigencias de profesional son intervalos UTC `[valid_from, valid_to)`, con fin
nulo para la versión actual. Se selecciona la versión vigente en `created_at`.
Un cambio de estado conserva esa asociación. No se permiten solapes. La carga
mínima requiere historia completa para los profesionales del lote. Las correcciones
retroactivas y la detección de cambios del OLTP quedan para la tarjeta SCD2.

`created_at`, `starts_at`, `ends_at`, `status_changed_at` y `updated_at` conservan
instantes UTC. Las claves de fecha usan `clinic.time_zone`. La partición
`scheduled_month` usa YYYY-MM del inicio programado local, acorde con el período
del dashboard. Una partición mensual evita fragmentación diaria por clínica.
Las futuras actualizaciones deben reconstruir solo particiones afectadas, conservar
filas ajenas al lote y publicar con preparación y recuperación según E2-8.

`duration_minutes` conserva el snapshot de la reserva. `lead_hours` mide
`(starts_at - created_at)` en horas. `source_version` impide aplicar versiones viejas.
`batch_id` identifica el lote y `loaded_at` registra su aplicación. Las referencias
faltantes se rechazan antes de publicar. La cuarentena persistente corresponde a
la siguiente tarjeta de calidad. Hive Metastore no impone claves ni referencias.

## Interfaz para indicadores

`wh.v_appointment_detail` es una vista persistente para Spark SQL. Incluye clínica,
fecha local de atención, profesional, servicio, estado, medidas y hora de carga.
Superset deberá aplicar RLS sobre cada dataset que exponga.

| Término de negocio | Valor real de P1 |
| --- | --- |
| reserved | booked |
| attended | attended |
| absent | no_show |
| canceled | cancelled |
| reprogrammed | rescheduled |
| scheduled_at | starts_at |

Los cuatro KPI se filtran por clínica y período local de atención programada y
admiten desglose por profesional o servicio. Citas por estado incluye `rescheduled`.
Ausentismo es `no_show / (attended + no_show)`. Cancelación es
`cancelled / (booked + attended + no_show + cancelled)`. Anticipación promedia
`lead_hours` excluyendo `rescheduled`; el reemplazo usa su propio `created_at`.
Denominador cero o período vacío produce NULL en tasas y promedio. El conteo de
un período vacío es cero. La última actualización se consulta por separado con
`MAX(loaded_at)` del hecho para que un filtro vacío no oculte la hora de carga.
Las consultas de los cuatro KPI y el dashboard corresponden a tarjetas posteriores.

## Datos falsos y revisión

Desde la raíz del repo, con Python 3.11 o posterior:

```bash
python olap/warehouse/generate.py --output test-results/warehouse-control
python olap/warehouse/generate.py --output test-results/warehouse-control --check
```

El generador es determinista y sigue el modo `--check` de la semilla del proyecto.
Requiere un directorio nuevo para proteger lotes completos. Produce 36 citas de tres
clínicas, dos meses y seis versiones de profesional. Cada grupo clínica/mes tiene
seis citas: una reservada, dos atendidas, una ausente, una cancelada y una reprogramada.
Se esperan ausentismo 1/3, cancelación 1/5 y anticipación 76,8 horas. Clínica 1 en
noviembre tiene anticipación 100,8 horas por el caso anterior al cambio SCD2.
`expected.json` contiene los valores manuales. `quality-cases.json` guarda duplicado,
versión atrasada e inválido separados del lote válido para las tarjetas de calidad.
Los archivos generados quedan en `test-results/`, ignorado por Git.

Revisar con Erik el contrato crudo y con Neithan las vigencias, claves, vista y rutas.
Las pruebas de carga, sesión nueva, integridad y privacidad acompañan la segunda
tarjeta. El generador no conecta a PostgreSQL ni modifica la semilla de P1.

## Carga mínima y sesión nueva

Requiere Python, Docker Desktop activo y `.env` raíz preparado desde el ejemplo.
Ejecutar desde PowerShell en la raíz:

```powershell
./olap/warehouse/verify.ps1
# Después de reiniciar servicios o para inspeccionar una carga completada:
./olap/warehouse/verify.ps1 -VerifyOnly
```

El comando levanta solo metadatos, Hive Metastore y Spark Thrift Server. Copia el
código al contenedor y ejecuta dos procesos Spark independientes: carga y verificación.
Ambos usan la configuración y el volumen compartidos de Neithan. El segundo abre
las tablas por nombre sin ejecutar DDL. El volumen conserva Parquet y el catálogo
remoto se respalda en PostgreSQL. `CREATE TABLE USING PARQUET` se ejecuta con Spark
SQL y registra tablas permanentes en Hive Metastore.

La carga mínima valida contrato, tipos, campos obligatorios, estados, duración,
versiones positivas, claves únicas, referencias, vínculos de reprogramación e
intervalos de profesional. Rechaza el lote completo ante un error. Usa joins y
expresiones de PySpark para transformar. La inspección JSON previa protege privacidad
y formato antes de que Spark pueda registrar valores de filas inválidas.

Este comando requiere un warehouse vacío y uso exclusivo del evaluador durante
la carga inicial. Una segunda carga sobre hechos existentes falla para protegerlos.
Los lectores se habilitan después de completar la verificación. La implementación
incremental, cuarentena persistente y publicación recuperable de E2-8 pertenecen
a las siguientes tarjetas. La prueba SCD2 usa historia sintética y prepara la
interfaz para la implementación de cambios reales de Neithan.

Si la infraestructura remota está bloqueada, `./olap/warehouse/verify.ps1 -LocalCatalog`
prueba las mismas transformaciones en Spark 3.5.10 con un Hive Metastore embebido
Derby y el volumen de prueba `medicitas_warehouse_smoke`. Permite verificar dos
procesos independientes y Parquet persistente. La aceptación del catálogo remoto
con PostgreSQL se comprueba con el modo por defecto. Conservar los volúmenes para
inspección. Para repetir desde cero, usar un entorno de prueba vacío.
`-Python` permite indicar el ejecutable de Python si no está en PATH.

## Evidencia de esta carga mínima

Se ejecutaron carga y verificación en contenedores separados de Spark 3.5.10 con
el catálogo local persistente. Pasaron 36 hechos únicos, joins dimensionales,
seis versiones profesionales, asociación a ambos lados del cambio SCD2, conteos
por estado, tasas y anticipación manuales. También pasaron período vacío,
denominador cero, rechazo de columna `patient_id` y rechazo sin `_SUCCESS`.
Los logs locales están en `test-results/warehouse-local-{load,verify}.log`.

La prueba con la infraestructura de main arrancó PostgreSQL 16, Hive Metastore
4.2.1 y Spark Thrift Server 3.5.10. Los tres servicios alcanzaron estado saludable.
La carga falló al consultar la definición de `dim_date`, durante la aplicación
del DDL, con `AnalysisException ... Invalid method name: 'get_table'`.
El error aparece en `test-results/warehouse-remote.log`. El cliente de catálogo de
Spark y el servicio remoto requieren revisar su compatibilidad RPC. El ajuste
`hive.metastore.schema.verification=false` no resolvió esta operación.
Neithan debe alinear las versiones/configuración de cliente y servidor con el
entorno base del docente. La carga remota quedó bloqueada antes de escribir datos
de negocio. La prueba local permite revisar el ETL mientras se resuelve el catálogo.
La persistencia remota tras reinicio queda pendiente de resolver ese bloqueo.
