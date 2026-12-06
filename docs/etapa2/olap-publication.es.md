# Publicación por particiones y recuperación (E2-4, E2-8, CA3, CA4)

[English](olap-publication.md) · **Español**

Cada ejecución aplica solo los lotes pendientes y reconstruye solo los meses afectados de
`wh.fact_appointment`. Nada visible se sobrescribe: publicar es cambiar ubicaciones en el Metastore.
Código: `olap/spark/jobs/medicitas_etl/warehouse/publication.py` y `fact_merge.py`.

## Qué se aplica

| Modo | Lotes de citas | Cuándo |
| --- | --- | --- |
| Incremental (por defecto) | Pendientes en `olap_meta.public.raw_batch` (`applied_at IS NULL`) | DAG programado |
| Periodo | Todos los completos, filtrados por `--start-date`/`--end-date` | DAG `medicitas_olap_backfill` |
| Explícito | `--appointment-batch` (repetible) | Manual |

`merge_fact_changes` une lo publicado en los meses afectados con los cambios y conserva por cita la
`source_version` mayor (empate: gana el cambio). Meses afectados = meses nuevos de los cambios ∪
meses donde esas citas estaban publicadas, así una cita que cambia de mes sale de su partición anterior.
Las citas que no cambiaron se conservan. Las dimensiones se reconstruyen completas con claves
sustitutas estables; `dim_date` y `wh.quarantine_appointment` agregan a lo existente.

## Protocolo

```
warehouse/_staging/<publicación>/fact_appointment/scheduled_month=AAAA-MM/   particiones afectadas
warehouse/_staging/<publicación>/dim_clinic/ ... quarantine_appointment/     tablas pequeñas
warehouse/_publications/<publicación>.json                                   registro
```

1. **Preparar**: escribir todo en `_staging`, nunca sobre una ubicación visible.
2. **Validar** antes de publicar: filas releídas por destino, cita única, campos obligatorios, toda
   clave del hecho existe en su dimensión y ninguna cita sigue publicada en un mes no afectado.
   Si falla: se borra la preparación y lo visible no cambia.
3. **Registrar** la publicación (`staged`) con cada destino: tabla, partición, ubicación, filas esperadas.
4. **Cerrar la compuerta** (`publishing`): `wh.v_publication_gate` pasa a lanzar
   `Warehouse publication <id> in progress`. `wh.v_appointment_detail` y `wh.v_last_successful_load`
   la cruzan, así que toda vista de indicadores y Superset fallan en vez de leer datos parciales.
5. **Publicar** destino por destino con `ALTER TABLE ... [PARTITION ...] SET LOCATION`, guardando antes
   la ubicación anterior y después `published: true`.
6. **Verificar** las filas leídas desde las tablas contra las esperadas.
7. **Completar** (`completed`), **abrir la compuerta** y podar ubicaciones viejas: se conservan las
   actuales y las reemplazadas por la última publicación.

El OLTP no participa: solo se bloquean las consultas analíticas.

## Recuperación

Toda ejecución de `transform_and_load` llama primero a `WarehousePublisher.recover()`:

| Estado encontrado | Acción |
| --- | --- |
| Publicación `staged`/`publishing` con todos sus archivos | Termina la publicación (los `SET LOCATION` son idempotentes) y abre la compuerta |
| Publicación sin terminar a la que le faltan archivos | Revierte los destinos ya publicados a su ubicación anterior (`rolled_back`) y abre la compuerta |
| Ninguna pendiente y compuerta cerrada | Abre la compuerta |

Mientras no se completa o revierte, las consultas siguen bloqueadas.

## Caché

- Spark en Airflow usa una sesión nueva por tarea: siempre lee las ubicaciones actuales.
- Las particiones se resuelven en el Metastore en cada consulta, así que un `SET LOCATION` de partición
  se ve al instante. Para tablas sin particiones, Spark Thrift Server refresca sus metadatos cada 30 s
  (`spark.sql.metadataCacheTTLSeconds=30`) y la ubicación anterior se conserva hasta la publicación
  siguiente, de modo que una lectura atrasada ve la versión previa completa, nunca archivos borrados.
- La caché de Superset se trata en la guía del dashboard.

## Pruebas (`olap/spark/tests/test_publication.py`)

| Prueba | Cubre |
| --- | --- |
| Carga inicial visible y compuerta abierta | E2-4 |
| Un cambio reconstruye solo su mes y conserva el resto (ubicación de otros meses intacta) | E2-4, E2-8 |
| Cita que cambia de mes sale de la partición anterior | E2-8 |
| Versión antigua no revierte una nueva | E2-8, CA5 |
| Repetir el mismo cambio deja los hechos iguales | CA3 |
| Preparación inválida no toca lo visible | E2-8 |
| Publicación interrumpida: consultas bloqueadas hasta recuperar, ninguna cita ajena desaparece | CA4 |
| Recuperación revierte si faltan archivos preparados | CA4 |
| Poda conserva ubicaciones actuales y anteriores | E2-8 |

```bash
docker compose exec -T airflow ls /data/medicitas/warehouse/_publications
docker compose exec -T airflow cat /data/medicitas/warehouse/_publications/<publicación>.json
```
