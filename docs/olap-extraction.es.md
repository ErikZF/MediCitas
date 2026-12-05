# Extracción por lotes del OLTP (Etapa 2)

[English](olap-extraction.md) · **Español**

Cómo salen las citas de `appointments_db` hacia la zona cruda sin huecos ni duplicados
(E2-1, E2-2 y la primera parte de E2-3). La carga incremental con punto de control
persistente y la recuperación de lotes interrumpidos se construyen sobre esto.

## Qué agrega el OLTP

| Objeto | Dónde | Para qué |
| --- | --- | --- |
| `appointment.version` | `database/appointments/init.sql` | Cambios confirmados de **una** cita: 1 al insertar, +1 por actualización. En el warehouse gana la versión mayor, así que una copia atrasada no revierte un estado más nuevo (E2-5, E2-8). |
| `appointment.change_seq` | ídem | Orden **global** de todos los cambios, tomado de la secuencia `appointment_change_seq`. Es la ventana de extracción (E2-2). Índice único `idx_appointment_change_seq`. |
| `trg_appointment_version` | ídem | `BEFORE INSERT OR UPDATE`: asigna ambas columnas dentro de la misma transacción de negocio e ignora cualquier valor enviado por quien escribe. |
| `etl_freeze_cut()` | ídem | Devuelve el **corte**: espera a que terminen las escrituras en curso y lee `max(change_seq)`. Solo `olap_reader` puede ejecutarla (`olap-reader.sql`). |
| `upgrade-olap-versioning.sql` | `database/updates/appointments/` | Lleva una base existente al mismo estado. Repetible. |

Las dos columnas **no** están en `services/appointments-service/db/schema.ts`: la aplicación
no las lee ni las escribe, y Drizzle siempre lista columnas explícitas.

## Por qué no `updated_at`

`now()` es el inicio de la transacción, no su confirmación. Una transacción que empieza
primero y confirma después queda detrás de un punto de control ya avanzado:

```
10:00:00  T1 empieza, modifica A         -> A.updated_at = 10:00:00 (sin confirmar)
10:00:01  T2 modifica B y confirma       -> B.updated_at = 10:00:01
10:00:02  ETL lee B, checkpoint = 10:00:01
10:00:03  T1 confirma A (10:00:00 < checkpoint): ninguna extracción futura la ve
```

Pausar escrituras tampoco lo arregla: una transacción iniciada antes de la pausa que toca
la tabla después trae un `now()` viejo. Desempatar por id resuelve empates, no confirmaciones tardías.

## El corte consistente

`etl_freeze_cut()` toma `LOCK TABLE appointment IN SHARE MODE`. Ese modo choca con el
`ROW EXCLUSIVE` de los escritores, así que:

1. **Espera** a que terminen las transacciones que están escribiendo `appointment`.
2. Con el lock concedido, todo cambio con `change_seq <= max(change_seq)` ya está confirmado.
3. `nextval()` corre en el trigger, **después** de que el escritor tomó su lock de tabla:
   todo cambio posterior al corte recibe un número mayor.

La ventana `after < change_seq <= cut` no tiene huecos. La pausa dura lo que tardan en
terminar las escrituras en curso, porque el job llama la función sola en autocommit
(`PostgresCutProvider`). `lock_timeout = 5s` la acota: si un escritor largo estorba, el
corte falla (`55P03`) en vez de dejar la cola de escrituras detenida, y la ejecución se reintenta.

**Una ventana es estable mientras se lee.** Si una fila cambia durante la lectura, su
`change_seq` pasa a ser mayor que el corte y sale de la ventana entera, aunque la lectura vaya
en varias particiones JDBC paralelas. Así no se lee dos veces, y el cambio entra en la
ventana siguiente. Se conserva el último estado confirmado de cada cita, que es lo que pide E2-1.

## El job

`olap/spark/jobs/extract_appointments.py` (PySpark, en el contenedor `airflow`):

| Pieza | Archivo | Responsabilidad |
| --- | --- | --- |
| `ExtractionWindow` | `extraction/window.py` | `(after, cut]` validada; `batch_id` determinista y ordenable. |
| Contrato | `extraction/appointment_schema.py` | Esquema explícito de 14 columnas. La consulta selecciona solo esas, así que `patient_id`, `cancel_reason` y los ids de usuarios no salen del OLTP (E2-10). `conform` falla si falta una columna y descarta las nuevas. |
| `PostgresCutProvider` | `extraction/postgres_source.py` | `SELECT etl_freeze_cut()` con psycopg2 en autocommit (control, no datos). |
| `JdbcAppointmentReader` | ídem | Lee la ventana con Spark JDBC, particionada por `change_seq`. |
| `RawBatchWriter` | `extraction/raw_batch_writer.py` | Escribe en `_tmp/`, valida releyendo, agrega `manifest.json` y `_SUCCESS` y publica con un `rename` atómico. |
| `RawBatchRegistry` | `extraction/batch_registry.py` | Tabla `olap_meta.public.raw_batch`: punto de control de extracción y estado de aplicación al warehouse. |
| `extract_appointments` | `extraction/extract_appointments.py` | El caso de uso; depende solo de sus cuatro puertos. |

Zona cruda:

```
/data/medicitas/raw/appointment/_tmp/<batch_id>.<aleatorio>/      (preparación, nunca se lee)
/data/medicitas/raw/appointment/<after:19>-<cut:19>/data/*.parquet
/data/medicitas/raw/appointment/<after:19>-<cut:19>/manifest.json
/data/medicitas/raw/appointment/<after:19>-<cut:19>/_SUCCESS
```

El manifiesto guarda el lote, la ventana, si es la carga inicial, las filas contadas **releyendo**
el Parquet, el esquema y la hora. Los timestamps se guardan como instantes UTC
(`spark.sql.session.timeZone=UTC`).

## Lotes atómicos y punto de control (E2-2, E2-3, CA4)

**Publicación atómica.** El lote se escribe completo en `_tmp/`. Antes de publicarlo se relee:
el esquema persistido debe ser igual al extraído y las filas se cuentan desde el disco. Después
se escriben `manifest.json` y `_SUCCESS`, y un solo `rename` mueve la carpeta a su nombre final.
En un mismo sistema de archivos ese `rename` es atómico: un lector ve el lote entero o no lo ve.
Si algo falla, la preparación se borra y no queda nada publicado.

**Un lote completo no se sobrescribe.** Volver a extraer una ventana ya publicada devuelve su
manifiesto sin tocar los archivos, que se conservan para auditoría. Una carpeta vieja sin
`_SUCCESS` sí se reemplaza.

**Dos estados separados** en `olap_meta.public.raw_batch` (una fila por lote):

| Estado | Columna | Cuándo cambia |
| --- | --- | --- |
| Punto de control de extracción | `max(window_cut)` | Al registrar el lote, **después** de publicarlo y validarlo |
| Aplicación al warehouse | `applied_at`, `applied_run_id` | En `etl_run_cli.py complete`, cuando el DAG terminó de cargar |

Así una falla del warehouse no obliga a volver a extraer: el lote queda pendiente
(`applied_at IS NULL`) y la siguiente corrida lo aplica.

**Retomar.** Sin `--after`, el extractor empieza en el punto de control del registro. Un
reintento de Airflow retoma después del último lote publicado y no repite ventanas. El backfill
y `dag_run.conf.after_seq` pasan `--after` explícito. Si el corte resultara menor que el punto de
control (el OLTP se recreó y `olap_meta` no), la ventana es inválida y el job falla en vez de
omitir cambios.

| Falla | Qué queda | Qué hace el reintento |
| --- | --- | --- |
| Durante la escritura | Solo `_tmp/` (lo borra el escritor o `prepare_and_recover_run`) | Extrae otra vez desde el mismo punto de control |
| Entre `rename` y registro | Lote publicado, sin fila en `raw_batch` | Reextrae la misma ventana, encuentra el lote completo y lo registra |
| En la transformación o la carga | Lote registrado y pendiente | Extrae solo lo nuevo; la carga lee también el lote pendiente |

Carga histórica e incremental usan el mismo camino: la primera corrida parte de 0 y su corte es
la frontera con la primera incremental.

`etl_run_cli.py complete` toma la ventana y las filas de los lotes de **esa** corrida
(`run_id`), no del último lote por nombre.

## Comandos

```bash
# Base existente (los scripts de initdb solo corren con el volumen vacío)
docker compose exec -T db_appointments sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < database/updates/appointments/upgrade-olap-versioning.sql

# Bases existentes: volver a aplicar la cuenta ETL (misma OLAP_READER_PASSWORD que el .env raíz)
docker compose up -d db_appointments db_clinics db_users
for db in appointments clinics users; do
  docker compose exec -T db_$db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -f /docker-entrypoint-initdb.d/olap-reader.sql -f /docker-entrypoint-initdb.d/password-olap-reader.sql'
done

# Extracción desde el punto de control (la primera vez, carga histórica)
docker compose exec airflow python /opt/airflow/spark_jobs/extract_appointments.py

# Lotes extraídos y si el warehouse ya los aplicó
docker compose exec airflow python /opt/airflow/spark_jobs/etl_run_cli.py batches

# Pruebas del job (Spark local, Java 11 o 17)
cd olap/spark && pip install -r requirements-dev.txt && python -m pytest

# Pruebas del trigger y del corte (PostgreSQL 18 desechable)
npm run test:all -- --no-e2e
```

## Pruebas

| Prueba | Cubre |
| --- | --- |
| `appointment-versioning.test.ts`: versión 1 al insertar, +1 por cambio; valores falsificados ignorados | E2-1 |
| ídem: el corte espera a la confirmación tardía que `updated_at` perdería | E2-2, CA4 (concurrencia) |
| ídem: cambios después del corte caen en la ventana siguiente; tabla vacía = 0; `lock_timeout` | E2-2 |
| ídem: 40 reservas compiten con 5 cortes: ningún commit cae en o bajo un corte ya tomado, y cada reserva está en exactamente una ventana | E2-2, CA8 |
| ídem: recepción reserva sin privilegios sobre la secuencia ni sobre el corte | E2-10 |
| ídem: el upgrade rellena en orden de `updated_at`, sin tocarlo, y es repetible | E2-11 |
| `olap/spark/tests`: ventana, contrato, ausencia de datos de pacientes, UTC, ventana vacía | E2-1, E2-10 |
| `test_extract_appointments.py`: publicación con `_SUCCESS`, falla de escritura o de `rename` sin lote ni avance, reintento sin pérdidas, lote publicado y no registrado, lote completo no sobrescrito | E2-3, CA3, CA4 |
| `test_batch_registry.py` y `test_etl_run_metrics.py`: punto de control desde `raw_batch`, extracción y aplicación separadas, ventana de la corrida | E2-2, E2-3 |
| `users-service/tests/integration/olap-reader.test.ts`: atributos del rol, columnas otorgadas, columnas y tablas con PII denegadas, sin escrituras, script idempotente | E2-10 |

## Cuenta ETL `olap_reader` (E2-10)

La extracción usa un solo login, `olap_reader`, que crea en cada base OLTP
`database/<db>/olap-reader.sql`, después de `init.sql`.

| Base | Puede leer | No puede leer |
| --- | --- | --- |
| `appointments_db` | Las 14 columnas del contrato de `appointment` y `etl_freeze_cut()` | `patient_id`, `cancel_reason`, los ids de usuario `*_by`, `clinical_note`, `outbox`, `idempotency_keys`, agendas |
| `clinics_db` | Las columnas extraídas de `clinic`, `specialty` y `service` | No hay más tablas; no escribe |
| `users_db` | `professional` sin `app_user_id`, `professional_specialty`, `professional_history` | `patient`, `app_user`, `role`, `outbox` |

- **Permisos por columna.** `SELECT *` falla, y una columna nueva del OLTP no se ve hasta que
  alguien la otorgue. La extracción ya nombra sus columnas, así que no cambia.
- **El script es el estado deseado.** Empieza con `REVOKE ALL` sobre todas las tablas y luego
  otorga la lista de arriba. Ejecutarlo de nuevo sobre un volumen viejo quita los permisos por
  tabla anteriores, incluido `patient`.
- **Solo lectura por partida doble.** Sin `INSERT`, `UPDATE`, `DELETE` ni `CREATE`, y con
  `default_transaction_read_only = on` para el rol. El bloqueo `SHARE` del corte se permite en una
  transacción de solo lectura.
- **Sin atributos elevados.** `NOSUPERUSER`, `NOBYPASSRLS`, `NOINHERIT` y `CONNECTION LIMIT 10`.
  RLS sigue activo: cada tabla otorgada tiene una política `SELECT` solo para este rol.
- **Sin contraseña en git.** `password-olap-reader.sql` lee `OLAP_READER_PASSWORD` del entorno del
  contenedor, que pasa `docker-compose.yml`. Si está vacía, la contraseña no cambia. En un volumen
  nuevo el rol entonces no puede iniciar sesión.
