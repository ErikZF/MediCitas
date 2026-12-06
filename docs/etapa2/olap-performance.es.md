# Optimización medida: poda por mes en el dashboard (E2-12)

[English](olap-performance.md) · **Español**

El dashboard de indicadores filtra por clínica y periodo, pero Spark leía todos los meses de
`wh.fact_appointment` para responderlo. Una condición más en el join de `wh.v_appointment_detail`
permite que Spark lea solo los meses del periodo. Los resultados son idénticos y los datos leídos
por dashboard bajan 24 veces.

## Qué se midió

| Elemento | Valor |
| --- | --- |
| Consulta | Las cuatro consultas de indicadores que ejecuta el dashboard para una clínica y un mes (clínica `…0001`, noviembre de 2026), a través de las vistas de indicadores y `wh.v_appointment_detail` |
| Datos | `olap/perf/generate_perf_dataset.py`, semilla `42`: 200 000 citas, 3 clínicas, 8 profesionales y 6 servicios por clínica, 4 especialidades, 24 meses (enero de 2025 a diciembre de 2026) |
| Carga | Con la transformación y el publicador reales (`run_experiment.py load`): 24 particiones, 96 archivos Parquet, 5,3 MB, 0 filas en cuarentena, 78 s |
| Máquina | VM Linux, 4 vCPU, 3 GB de RAM; Spark 3.5.10 `local[4]`, driver de 2 GB; Python 3.10 |

Por qué 200 000: unas 2800 citas por clínica y mes es una clínica con mucho movimiento, dos años dan
24 particiones sobre las que podar, y la carga tarda menos de dos minutos en esta máquina.

## El cuello de botella, según el plan

En el plan original, el escaneo de `fact_appointment` no tiene filtro de partición. El filtro de
periodo llega a `dim_date` (`calendar_date >= …`) y se aplica recién después del join, así que las
cuatro consultas leen **96 particiones, 384 archivos y 21,1 MB**: los 24 meses, cuatro veces.

La columna de partición, `scheduled_month`, no participa en el join con `dim_date`. Ni la poda
estática ni la dinámica pueden usar el periodo.

## El cambio

```sql
JOIN wh.dim_date d ON f.scheduled_date_key = d.date_key
  AND f.scheduled_month = date_format(d.calendar_date, 'yyyy-MM')
```

La condición no cambia el resultado: la transformación calcula `scheduled_month` y
`scheduled_date_key` a partir de la misma fecha local. Sí cambia el plan: la clave del join del lado
de los hechos ahora es la columna de partición, así que Spark aplica **poda dinámica de
particiones**. Primero filtra `dim_date` y lee solo los meses que quedan.

## Protocolo

- `run_experiment.py measure` crea las dos versiones de las vistas sobre las mismas tablas.
- Primero comprueba la igualdad: cada una de las cuatro vistas de indicadores se compara en ambos
  sentidos con `exceptAll` sobre todos los datos, y las respuestas del dashboard se comparan valor a
  valor.
- Un calentamiento descartado por variante y luego cinco rondas que alternan original y cambio en la
  misma JVM. Cada tiempo es el reloj de pared de las cuatro consultas, incluido `collect`.
- La medición completa se ejecutó dos veces, en dos procesos separados. Resultados crudos:
  [`olap/perf/results/`](../../olap/perf/results).

## Resultados

| | Original | Poda por mes |
| --- | ---: | ---: |
| Particiones / archivos / bytes leídos por dashboard | 96 / 384 / 21,1 MB | 4 / 16 / 0,88 MB |
| Proceso 1: mediana (desviación estándar) | 3,239 s (0,278) | 2,749 s (0,375) |
| Proceso 2: mediana (desviación estándar) | 3,246 s (0,395) | 2,860 s (0,282) |
| Proceso 1 / 2: rango | 3,035–3,755 s / 2,853–3,698 s | 2,357–3,306 s / 2,458–3,104 s |
| Calentamiento descartado | 5,18 s / 5,11 s | 3,66 s / 3,71 s |
| Mismos resultados | — | Sí, en ambos procesos |

La mediana baja entre 12 y 15 %, y los datos leídos bajan 24 veces.

## Cómo leer los números

- **El tiempo baja menos que los bytes.** Con 5 MB, cada consulta está dominada por costos fijos:
  planificar, difundir cuatro dimensiones, programar trabajos y la subconsulta de poda. Las lecturas
  del original crecen con cada mes de historia, mientras que el cambio sigue leyendo un mes.
- **Calentamiento.** La primera ejecución es más lenta en las dos variantes por la compilación JIT y
  el listado de archivos. El original corre primero, así que su calentamiento también paga la JVM
  fría. Por eso se descartan ambos calentamientos y las rondas se alternan.
- **Cachés.** No se cachea nada en Spark (no se usa `cache()`). Después de la primera ejecución el
  sistema operativo mantiene los Parquet en memoria, así que son tiempos con disco caliente. Con
  disco frío, la diferencia de bytes debería pesar más. Ese caso no se midió.
- **Dispersión.** La desviación estándar es de 0,28 a 0,40 s, y las ejecuciones más lentas del
  cambio se solapan con las más rápidas del original. La mejora se sostiene en las medianas de ambos
  procesos, no en cada ejecución por separado.

## Límites

- Se midió con Spark local en una VM de desarrollo, no a través de Spark Thrift Server en Docker. El
  motor es la misma versión; Thrift suma la red y JDBC.
- Un solo tamaño de datos y un solo mes. Sin filtro de periodo, ambas variantes leen todo.

## Reproducir

```bash
cd olap/spark && pip install -r requirements-dev.txt && cd ../perf
python run_experiment.py load --work /tmp/medicitas-perf --appointments 200000 --seed 42
python run_experiment.py measure --work /tmp/medicitas-perf --runs 5
```

Cada paso escribe `load.json` o `measure.json` en `--work`. Cambia `--appointments` y `--seed` para
probar otros tamaños.
