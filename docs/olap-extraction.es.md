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
| `RawBatchWriter` | `extraction/raw_batch_writer.py` | Parquet + `manifest.json` escrito al final y de forma atómica. |
| `extract_appointments` | `extraction/extract_appointments.py` | El caso de uso; depende solo de los tres puertos. |

Zona cruda:

```
/data/medicitas/raw/appointment/<after:19>-<cut:19>/data/*.parquet
/data/medicitas/raw/appointment/<after:19>-<cut:19>/manifest.json
```

Un lote está listo **si y solo si** existe su manifiesto. El manifiesto guarda el lote, la
ventana, si es la carga inicial, las filas contadas **releyendo** el Parquet, el esquema y la hora.
Volver a extraer la misma ventana reescribe la misma carpeta. Los timestamps se guardan
como instantes UTC (`spark.sql.session.timeZone=UTC`).

Carga histórica e incremental usan el mismo camino: `--after 0` es la carga inicial y su corte
es la frontera con la primera incremental (`--after <corte>`).

## Comandos

```bash
# Base existente (los scripts de initdb solo corren con el volumen vacío)
docker compose exec -T db_appointments sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < database/updates/appointments/upgrade-olap-versioning.sql

# Carga histórica
docker compose exec airflow python /opt/airflow/spark_jobs/extract_appointments.py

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
| ídem: recepción reserva sin privilegios sobre la secuencia ni sobre el corte | E2-10 |
| ídem: el upgrade rellena en orden de `updated_at`, sin tocarlo, y es repetible | E2-11 |
| `olap/spark/tests`: ventana, contrato, ausencia de datos de pacientes, UTC, reescritura idéntica, ventana vacía, escritura fallida sin manifiesto | E2-1, E2-3, E2-10, CA3 |

## Límites de esta etapa

- El punto de control todavía se pasa a mano (`--after`). Guardarlo después de validar el lote,
  escribir en `_tmp` y retomar tras una falla corresponde a la tarjeta de carga incremental.
- Las dimensiones (`clinics_db`, `users_db`) todavía no se extraen.
- `olap-reader.sql` otorga permisos por tabla, incluidos `patient` y `app_user`, y trae la
  contraseña en el SQL: lo corrige la tarjeta "Endurecer cuenta ETL".
