# Measured optimization: month pruning in the dashboard (E2-12)

**English** · [Español](olap-performance.es.md)

The KPI dashboard filters by clinic and period, but Spark read every month of
`wh.fact_appointment` to answer it. One extra join condition in `wh.v_appointment_detail` lets
Spark read only the months in the period. The results are identical, and the data read per
dashboard is 24 times smaller.

## What was measured

| Item | Value |
| --- | --- |
| Query | The four KPI queries the dashboard runs for one clinic and one month (clinic `…0001`, November 2026), through the KPI views and `wh.v_appointment_detail` |
| Data | `olap/perf/generate_perf_dataset.py`, seed `42`: 200,000 appointments, 3 clinics, 8 professionals and 6 services per clinic, 4 specialties, 24 months (January 2025 to December 2026) |
| Load | Through the real transformation and publisher (`run_experiment.py load`): 24 partitions, 96 Parquet files, 5.3 MB, 0 rows in quarantine, 78 s |
| Machine | Linux VM, 4 vCPU, 3 GB RAM; Spark 3.5.10 `local[4]`, 2 GB driver; Python 3.10 |

Why 200,000: about 2,800 appointments per clinic and month is a busy clinic, two years give 24
partitions for pruning to act on, and the load fits in under two minutes on this machine.

## The bottleneck, from the plan

In the original plan the scan of `fact_appointment` has no partition filter. The period filter
reaches `dim_date` (`calendar_date >= …`) and is applied only after the join, so the four queries
read **96 partitions, 384 files and 21.1 MB**: all 24 months, four times.

The partition column, `scheduled_month`, does not take part in the join with `dim_date`. Neither
static nor dynamic partition pruning can use the period.

## The change

```sql
JOIN wh.dim_date d ON f.scheduled_date_key = d.date_key
  AND f.scheduled_month = date_format(d.calendar_date, 'yyyy-MM')
```

The condition does not change the result: the transformation computes `scheduled_month` and
`scheduled_date_key` from the same local date. It changes the plan: the join key on the fact side
is now the partition column, so Spark applies **dynamic partition pruning**. It filters `dim_date`
first and reads only the months that remain.

## Protocol

- `run_experiment.py measure` creates both versions of the views over the same tables.
- First it checks equality: each of the four KPI views is compared in both directions with
  `exceptAll` over all the data, and the dashboard answers are compared value by value.
- One discarded warm-up per variant, then five rounds that alternate baseline and change in the same
  JVM. Each time is the wall clock of the four queries, `collect` included.
- The whole measurement ran twice, in two separate processes. Raw results:
  [`olap/perf/results/`](../../olap/perf/results).

## Results

| | Baseline | Month pruning |
| --- | ---: | ---: |
| Partitions / files / bytes read per dashboard | 96 / 384 / 21.1 MB | 4 / 16 / 0.88 MB |
| Process 1: median (standard deviation) | 3.239 s (0.278) | 2.749 s (0.375) |
| Process 2: median (standard deviation) | 3.246 s (0.395) | 2.860 s (0.282) |
| Process 1 / 2: range | 3.035–3.755 s / 2.853–3.698 s | 2.357–3.306 s / 2.458–3.104 s |
| Discarded warm-up | 5.18 s / 5.11 s | 3.66 s / 3.71 s |
| Same results | — | Yes, in both processes |

The median drops by 12 to 15%, and the data read drops by a factor of 24.

## Reading the numbers

- **Time drops less than bytes.** With 5 MB, each query is dominated by fixed costs: planning,
  broadcasting four dimensions, scheduling jobs and the pruning subquery. The baseline's reads grow
  with every month of history, while the change keeps reading one month.
- **Warm-up.** The first run is slower in both variants because of JIT compilation and file
  listing. The baseline runs first, so its warm-up also pays for the cold JVM. That is why both
  warm-ups are discarded and the rounds alternate.
- **Caches.** Nothing is cached in Spark (`cache()` is not used). After the first run the operating
  system keeps the Parquet files in memory, so these are warm-disk times. With a cold disk, the
  difference in bytes should weigh more. That case was not measured.
- **Dispersion.** The standard deviation is 0.28 to 0.40 s, and the slowest runs of the change
  overlap the fastest runs of the baseline. The improvement holds for the medians of both processes,
  not for every single run.

## Limits

- Measured with local Spark on a development VM, not through Spark Thrift Server in Docker. The
  engine is the same version; Thrift adds the network and JDBC on top.
- One data size and one month. Without a period filter, both variants read everything.

## Reproduce

```bash
cd olap/spark && pip install -r requirements-dev.txt && cd ../perf
python run_experiment.py load --work /tmp/medicitas-perf --appointments 200000 --seed 42
python run_experiment.py measure --work /tmp/medicitas-perf --runs 5
```

Each step writes `load.json` or `measure.json` in `--work`. Change `--appointments` and `--seed` to
try other sizes.
