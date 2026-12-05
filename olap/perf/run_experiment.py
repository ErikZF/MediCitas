from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from dataclasses import asdict
from pathlib import Path

from pyspark.sql import SparkSession

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "spark" / "jobs"))

from generate_perf_dataset import PerfParams, clinic_id, raw_frames  # noqa: E402
from medicitas_etl.warehouse.fact_merge import merge_fact_changes  # noqa: E402
from medicitas_etl.warehouse.publication import FACT_TABLE, WarehousePublisher  # noqa: E402
from medicitas_etl.warehouse.transform_load import build_warehouse_frames, ensure_warehouse_schema  # noqa: E402

DIMENSIONS = ("wh.dim_clinic", "wh.dim_service", "wh.dim_professional", "wh.dim_date", "wh.quarantine_appointment")
DETAIL = """
SELECT f.*, c.name AS clinic_name, p.professional_id, p.full_name AS professional_name,
       p.specialty_ids AS professional_specialty_ids,
       p.valid_from AS professional_valid_from,
       p.valid_to AS professional_valid_to,
       s.service_id, s.name AS service_name, d.calendar_date AS scheduled_date
FROM wh.fact_appointment f
JOIN wh.dim_clinic c ON f.clinic_key = c.clinic_key
JOIN wh.dim_professional p ON f.professional_key = p.professional_key
JOIN wh.dim_service s ON f.service_key = s.service_key
JOIN wh.dim_date d ON {date_join}
CROSS JOIN wh.v_publication_gate g
WHERE g.is_open
"""
VARIANTS = {
    "baseline": "f.scheduled_date_key = d.date_key",
    "month_pruning": "f.scheduled_date_key = d.date_key AND f.scheduled_month = date_format(d.calendar_date, 'yyyy-MM')",
}
GROUPING = "clinic_id, scheduled_date, scheduled_month, professional_id, professional_name, service_id, service_name"
KPI_VIEWS = {
    "status": f"SELECT {GROUPING}, status, COUNT(*) AS appointment_count FROM {{detail}} GROUP BY {GROUPING}, status",
    "absence": f"""SELECT {GROUPING}, COUNT_IF(status = 'no_show') AS no_show_count,
        COUNT_IF(status IN ('attended', 'no_show')) AS outcome_count FROM {{detail}} GROUP BY {GROUPING}""",
    "cancellation": f"""SELECT {GROUPING}, COUNT_IF(status = 'cancelled') AS cancelled_count,
        COUNT_IF(status IN ('booked', 'attended', 'no_show', 'cancelled')) AS effective_count
        FROM {{detail}} GROUP BY {GROUPING}""",
    "lead_time": f"""SELECT {GROUPING}, SUM(CASE WHEN status <> 'rescheduled' THEN lead_hours END) AS lead_hours_sum,
        COUNT(CASE WHEN status <> 'rescheduled' THEN lead_hours END) AS lead_hours_count
        FROM {{detail}} GROUP BY {GROUPING}""",
}
DASHBOARD = {
    "status": "SELECT status, SUM(appointment_count) AS value FROM {view} WHERE {where} GROUP BY status",
    "absence": "SELECT SUM(no_show_count) / NULLIF(SUM(outcome_count), 0) AS value FROM {view} WHERE {where}",
    "cancellation": "SELECT SUM(cancelled_count) / NULLIF(SUM(effective_count), 0) AS value FROM {view} WHERE {where}",
    "lead_time": "SELECT SUM(lead_hours_sum) / NULLIF(SUM(lead_hours_count), 0) AS value FROM {view} WHERE {where}",
}


def session(work: Path, cores: int) -> SparkSession:
    spark = (SparkSession.builder.appName("medicitas-perf").master(f"local[{cores}]")
             .config("spark.sql.warehouse.dir", str(work / "warehouse"))
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.ui.enabled", "false")
             .config("spark.driver.memory", "2g")
             .config("javax.jdo.option.ConnectionURL", f"jdbc:derby:;databaseName={work / 'metastore'};create=true")
             .enableHiveSupport().getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    return spark


def load(spark: SparkSession, work: Path, params: PerfParams) -> dict:
    started = time.perf_counter()
    raw = raw_frames(spark, params)
    frames = build_warehouse_frames(appointments_raw=raw["appointment"], clinics_raw=raw["clinic"],
                                    specialties_raw=raw["specialty"], services_raw=raw["service"],
                                    professionals_raw=raw["professional"], batch_id=f"perf-{params.seed}")
    ensure_warehouse_schema(spark)
    publisher = WarehousePublisher(spark, work)
    merged, affected = merge_fact_changes(spark.table(FACT_TABLE), frames["fact_appointment"])
    publisher.publish(publisher.stage("perf", {name: frames[name.split(".")[1]] for name in DIMENSIONS},
                                      merged, affected))
    files = list(work.rglob("fact_appointment/scheduled_month=*/*.parquet"))
    return {
        "params": asdict(params),
        "load_seconds": round(time.perf_counter() - started, 2),
        "facts": spark.table(FACT_TABLE).count(),
        "quarantined": spark.table("wh.quarantine_appointment").count(),
        "months": len(affected),
        "fact_files": len(files),
        "fact_bytes": sum(path.stat().st_size for path in files),
    }


def create_views(spark: SparkSession) -> None:
    for variant, date_join in VARIANTS.items():
        spark.sql(f"CREATE OR REPLACE VIEW wh.perf_detail_{variant} AS {DETAIL.format(date_join=date_join)}")
        for name, sql in KPI_VIEWS.items():
            spark.sql(f"CREATE OR REPLACE VIEW wh.perf_{name}_{variant} AS {sql.format(detail=f'wh.perf_detail_{variant}')}")


def _children(node) -> list:
    nodes = []
    for accessor in ("children", "innerChildren"):
        seq = getattr(node, accessor)()
        nodes.extend(seq.apply(i) for i in range(seq.size()))
    if node.nodeName().endswith("QueryStage"):
        nodes.append(node.plan())
    return nodes


def fact_scan_metrics(frame) -> dict:
    plan = frame._jdf.queryExecution().executedPlan()
    if plan.nodeName() == "AdaptiveSparkPlan":
        plan = plan.finalPhysicalPlan()
    stack, metrics, seen = [plan], {"files": 0, "partitions": 0, "bytes": 0}, set()
    while stack:
        node = stack.pop()
        if node.hashCode() in seen:
            continue
        seen.add(node.hashCode())
        if node.nodeName().startswith("Scan parquet") and "fact_appointment" in node.toString():
            values = node.metrics()
            for key, name in (("files", "numFiles"), ("partitions", "numPartitions"), ("bytes", "filesSize")):
                if values.contains(name):
                    metrics[key] += int(values.apply(name).value())
        stack.extend(_children(node))
    return metrics


def where_clause(clinic: str, month: str) -> str:
    year, number = map(int, month.split("-"))
    following = f"{year + number // 12:04d}-{number % 12 + 1:02d}-01"
    return f"clinic_id = '{clinic}' AND scheduled_date >= DATE '{month}-01' AND scheduled_date < DATE '{following}'"


def measure(spark: SparkSession, runs: int, clinic: str, month: str) -> dict:
    create_views(spark)
    where = where_clause(clinic, month)
    equal_views = all(
        spark.table(f"wh.perf_{name}_baseline").exceptAll(spark.table(f"wh.perf_{name}_month_pruning")).isEmpty()
        and spark.table(f"wh.perf_{name}_month_pruning").exceptAll(spark.table(f"wh.perf_{name}_baseline")).isEmpty()
        for name in KPI_VIEWS)

    def dashboard(variant: str) -> tuple[float, list, dict]:
        started = time.perf_counter()
        results, scans = [], {"files": 0, "partitions": 0, "bytes": 0}
        for name, sql in DASHBOARD.items():
            frame = spark.sql(sql.format(view=f"wh.perf_{name}_{variant}", where=where))
            results.append(sorted(tuple(row) for row in frame.collect()))
            for key, value in fact_scan_metrics(frame).items():
                scans[key] += value
        return time.perf_counter() - started, results, scans

    warmup = {variant: round(dashboard(variant)[0], 3) for variant in VARIANTS}
    timings = {variant: [] for variant in VARIANTS}
    answers, scans = {}, {}
    for _ in range(runs):
        for variant in VARIANTS:
            elapsed, answer, scan = dashboard(variant)
            timings[variant].append(round(elapsed, 3))
            answers[variant], scans[variant] = answer, scan
    summary = {variant: {
        "runs": values,
        "median": round(statistics.median(values), 3),
        "mean": round(statistics.mean(values), 3),
        "stdev": round(statistics.stdev(values), 3) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
        "fact_scan": scans[variant],
    } for variant, values in timings.items()}
    return {
        "clinic": clinic,
        "month": month,
        "where": where,
        "warmup_seconds": warmup,
        "variants": summary,
        "same_dashboard_results": answers["baseline"] == answers["month_pruning"],
        "same_kpi_views": equal_views,
        "dashboard_results": answers["baseline"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="E2-12: month pruning for the KPI dashboard queries")
    parser.add_argument("step", choices=("load", "measure"))
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--appointments", type=int, default=PerfParams.appointments)
    parser.add_argument("--seed", type=int, default=PerfParams.seed)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--cores", type=int, default=4)
    parser.add_argument("--month", default="2026-11")
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    spark = session(args.work, args.cores)
    try:
        if args.step == "load":
            result = load(spark, args.work, PerfParams(appointments=args.appointments, seed=args.seed))
        else:
            result = measure(spark, args.runs, clinic_id(0), args.month)
    finally:
        spark.stop()
    result["environment"] = {
        "cores": args.cores,
        "machine_cpus": os.cpu_count(),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    output = args.work / f"{args.step}.json"
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
