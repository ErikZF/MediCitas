from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql.types import TimestampType

from medicitas_etl.extraction.appointment_schema import RAW_APPOINTMENT_SCHEMA
from medicitas_etl.warehouse.fact_merge import merge_fact_changes
from medicitas_etl.warehouse.publication import FACT_TABLE, WarehousePublisher
from medicitas_etl.warehouse.quarantine import classify_relations, classify_values, quarantine_rows
from medicitas_etl.warehouse.scd2 import merge_professional_scd2, validate_scd2_intervals

DEFAULT_VALID_FROM = "1970-01-01 00:00:00"
FORBIDDEN_PII_COLUMNS = frozenset({
    "patient_id",
    "identification",
    "phone",
    "email",
    "address",
    "cancel_reason",
    "content",
    "keycloak_sub",
})


def resolve_schema_sql(explicit_path: str | Path | None = None) -> Path:
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_path = os.environ.get("OLAP_WAREHOUSE_SQL")
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend([
        Path("/opt/airflow/warehouse/schema.sql"),
        Path(__file__).resolve().parents[4] / "warehouse" / "schema.sql",
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Could not find schema.sql in any of: {[str(c) for c in candidates]}")


def ensure_warehouse_schema(spark: SparkSession, schema_sql_path: str | Path | None = None) -> None:
    sql_path = resolve_schema_sql(schema_sql_path)
    # One-time schema migration if wh.fact_appointment or wh.v_appointment_detail predates rescheduled_to_id
    if spark.catalog.tableExists("wh.fact_appointment"):
        if "rescheduled_to_id" not in set(spark.table("wh.fact_appointment").columns):
            spark.sql("DROP VIEW IF EXISTS wh.v_cancellation_kpi")
            spark.sql("DROP VIEW IF EXISTS wh.v_appointment_detail")
            spark.sql("DROP TABLE IF EXISTS wh.fact_appointment")
    if spark.catalog.tableExists("wh.v_appointment_detail"):
        view_cols = set(spark.table("wh.v_appointment_detail").columns)
        if "rescheduled_to_id" not in view_cols or "professional_specialty_ids" not in view_cols:
            spark.sql("DROP VIEW IF EXISTS wh.v_cancellation_kpi")
            spark.sql("DROP VIEW IF EXISTS wh.v_appointment_detail")
    for statement in sql_path.read_text(encoding="utf-8").split(";"):
        stmt = statement.strip()
        if stmt:
            spark.sql(stmt)


def key(*columns: Any) -> Any:
    return F.sha2(F.to_json(F.array(*columns)), 256)


def list_completed_batches(dataset_dir: Path) -> list[Path]:
    if not dataset_dir.is_dir():
        return []
    completed = [
        entry
        for entry in sorted(dataset_dir.iterdir(), key=lambda p: p.name)
        if entry.is_dir() and (entry / "manifest.json").is_file()
    ]
    return completed


def latest_completed_batch(dataset_dir: Path) -> Path:
    batches = list_completed_batches(dataset_dir)
    if not batches:
        raise FileNotFoundError(f"No completed batches with manifest.json found under {dataset_dir}")
    return batches[-1]


def deduplicate_appointments(frame: DataFrame) -> DataFrame:
    """Keep the highest committed version (tie-breaking on change_seq) per (clinic_id, appointment_id)."""
    order_cols = [F.col("version").desc()]
    if "change_seq" in frame.columns:
        order_cols.append(F.col("change_seq").desc())
    order_cols.append(F.col("updated_at").desc())
    window = Window.partitionBy("clinic_id", "appointment_id").orderBy(*order_cols)
    return (
        frame.withColumn("_rn", F.row_number().over(window))
        .where(F.col("_rn") == 1)
        .drop("_rn")
    )


def assert_no_pii(frame: DataFrame, label: str) -> None:
    leaked = FORBIDDEN_PII_COLUMNS.intersection(frame.columns)
    if leaked:
        raise ValueError(f"Forbidden PII columns detected in {label}: {sorted(leaked)}")


def build_warehouse_frames(
    appointments_raw: DataFrame,
    clinics_raw: DataFrame,
    specialties_raw: DataFrame,
    services_raw: DataFrame,
    professionals_raw: DataFrame,
    batch_id: str,
    start_date: str | None = None,
    end_date: str | None = None,
    existing_dim_professional: DataFrame | None = None,
) -> dict[str, DataFrame]:
    for label, df in (
        ("appointment", appointments_raw),
        ("clinic", clinics_raw),
        ("specialty", specialties_raw),
        ("service", services_raw),
        ("professional", professionals_raw),
    ):
        assert_no_pii(df, label)

    appointments, rejected_values = classify_values(deduplicate_appointments(appointments_raw))

    # CA2: Link each original rescheduled appointment to its replacement (rescheduled_to_id)
    reschedule_links = (
        appointments.where(F.col("rescheduled_from_id").isNotNull())
        .select(
            F.col("clinic_id"),
            F.col("rescheduled_from_id").alias("appointment_id"),
            F.col("appointment_id").alias("rescheduled_to_id"),
        )
        .dropDuplicates(["clinic_id", "appointment_id"])
    )
    appointments = appointments.join(reschedule_links, ["clinic_id", "appointment_id"], "left")

    dim_clinic = clinics_raw.dropDuplicates(["clinic_id"]).withColumn(
        "clinic_key", key(F.lit("clinic"), F.col("clinic_id"))
    )

    specialties = specialties_raw.dropDuplicates(["specialty_id"]).withColumnRenamed(
        "name", "specialty_name"
    )
    dim_service = (
        services_raw.dropDuplicates(["clinic_id", "service_id"])
        .join(specialties, "specialty_id", "left")
        .withColumn("service_key", key(F.lit("service"), F.col("clinic_id"), F.col("service_id")))
    )

    if "valid_from" in professionals_raw.columns:
        dim_professional = (
            professionals_raw.withColumn("is_current", F.col("valid_to").isNull())
            .withColumn(
                "professional_key",
                key(
                    F.lit("professional"),
                    F.col("clinic_id"),
                    F.col("professional_id"),
                    F.col("valid_from").cast("string"),
                ),
            )
        )
        validate_scd2_intervals(dim_professional)
    elif existing_dim_professional is not None and existing_dim_professional.limit(1).count() > 0:
        dim_professional = merge_professional_scd2(existing_dim_professional, professionals_raw)
    else:
        dim_professional = (
            professionals_raw.dropDuplicates(["clinic_id", "professional_id"])
            .withColumn("valid_from", F.to_timestamp(F.lit(DEFAULT_VALID_FROM)))
            .withColumn("valid_to", F.lit(None).cast(TimestampType()))
            .withColumn("is_current", F.lit(True))
            .withColumn(
                "professional_key",
                key(
                    F.lit("professional"),
                    F.col("clinic_id"),
                    F.col("professional_id"),
                    F.col("valid_from").cast("string"),
                ),
            )
        )
        validate_scd2_intervals(dim_professional)

    linked = (
        appointments.join(
            dim_clinic.select("clinic_id", "clinic_key", "time_zone"),
            "clinic_id",
            "inner",
        )
        .join(
            dim_service.select("clinic_id", "service_id", "service_key"),
            ["clinic_id", "service_id"],
            "inner",
        )
        .join(
            dim_professional.select(
                "clinic_id", "professional_id", "professional_key", "valid_from", "valid_to"
            ),
            ["clinic_id", "professional_id"],
            "inner",
        )
        .where(
            (F.col("created_at") >= F.col("valid_from"))
            & (F.col("valid_to").isNull() | (F.col("created_at") < F.col("valid_to")))
        )
    )

    unlinked = appointments.join(
        linked.select("clinic_id", "appointment_id"), ["clinic_id", "appointment_id"], "left_anti"
    )
    quarantine = quarantine_rows(rejected_values, appointments_raw.columns, batch_id).unionByName(
        quarantine_rows(classify_relations(unlinked, dim_clinic, dim_service), appointments_raw.columns, batch_id)
    )

    linked = linked.withColumn(
        "created_date", F.to_date(F.from_utc_timestamp(F.col("created_at"), F.col("time_zone")))
    ).withColumn(
        "scheduled_date", F.to_date(F.from_utc_timestamp(F.col("starts_at"), F.col("time_zone")))
    )

    if start_date:
        linked = linked.where(F.col("scheduled_date") >= F.to_date(F.lit(start_date)))
    if end_date:
        linked = linked.where(F.col("scheduled_date") <= F.to_date(F.lit(end_date)))

    dim_date = (
        linked.select(F.col("created_date").alias("calendar_date"))
        .union(linked.select(F.col("scheduled_date").alias("calendar_date")))
        .distinct()
        .where(F.col("calendar_date").isNotNull())
        .withColumn("date_key", F.date_format("calendar_date", "yyyyMMdd").cast("int"))
        .withColumn("calendar_year", F.year("calendar_date"))
        .withColumn("calendar_month", F.month("calendar_date"))
    )

    fact_appointment = (
        linked.withColumn("created_date_key", F.date_format("created_date", "yyyyMMdd").cast("int"))
        .withColumn("scheduled_date_key", F.date_format("scheduled_date", "yyyyMMdd").cast("int"))
        .withColumn("scheduled_month", F.date_format("scheduled_date", "yyyy-MM"))
        .withColumn(
            "lead_hours",
            (F.col("starts_at").cast("double") - F.col("created_at").cast("double")) / 3600.0,
        )
        .withColumn("source_version", F.col("version").cast("bigint"))
        .withColumn("batch_id", F.lit(batch_id))
        .withColumn("loaded_at", F.current_timestamp())
    )

    return {
        "dim_clinic": dim_clinic,
        "dim_service": dim_service,
        "dim_professional": dim_professional,
        "dim_date": dim_date,
        "fact_appointment": fact_appointment,
        "quarantine_appointment": quarantine,
    }


def _keep_existing(spark: SparkSession, table: str, new_rows: DataFrame, keys: list[str]) -> DataFrame:
    existing = spark.table(table)
    return existing.unionByName(new_rows.select(*existing.columns)).dropDuplicates(keys)


def transform_and_load(
    spark: SparkSession,
    raw_root: str | Path,
    appointment_batches: list[str] | None = None,
    dimensions_batch: str | None = None,
    schema_sql_path: str | Path | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    publisher: WarehousePublisher | None = None,
) -> dict[str, Any]:
    raw_path = Path(raw_root)
    ensure_warehouse_schema(spark, schema_sql_path=schema_sql_path)
    publisher = publisher or WarehousePublisher(spark, spark.conf.get("spark.sql.warehouse.dir"))
    recovered = publisher.recover()

    appt_root = raw_path / "appointment"
    if appointment_batches is None:
        appt_batches = list_completed_batches(appt_root)
    else:
        appt_batches = [appt_root / name for name in appointment_batches]

    dims_root = raw_path / "dimensions"
    dims_dir = (dims_root / dimensions_batch) if dimensions_batch else latest_completed_batch(dims_root)
    if not (dims_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"Dimensions batch is incomplete (missing manifest.json): {dims_dir}")

    appt_data_paths = [str(batch / "data") for batch in appt_batches if (batch / "data").exists()]
    appointments_raw = (
        spark.read.parquet(*appt_data_paths) if appt_data_paths
        else spark.createDataFrame([], RAW_APPOINTMENT_SCHEMA)
    )

    clinics_raw = spark.read.parquet(str(dims_dir / "clinic" / "data"))
    specialties_raw = spark.read.parquet(str(dims_dir / "specialty" / "data"))
    services_raw = spark.read.parquet(str(dims_dir / "service" / "data"))
    professionals_raw = spark.read.parquet(str(dims_dir / "professional" / "data"))

    batch_id = (
        json.loads((appt_batches[-1] / "manifest.json").read_text(encoding="utf-8"))["batch_id"]
        if appt_batches else dims_dir.name
    )

    existing_dim_prof = (
        spark.table("wh.dim_professional").cache()
        if spark.catalog.tableExists("wh.dim_professional") and "valid_from" not in professionals_raw.columns
        else None
    )

    frames = build_warehouse_frames(
        appointments_raw=appointments_raw,
        clinics_raw=clinics_raw,
        specialties_raw=specialties_raw,
        services_raw=services_raw,
        professionals_raw=professionals_raw,
        batch_id=batch_id,
        start_date=start_date,
        end_date=end_date,
        existing_dim_professional=existing_dim_prof,
    )

    changes = frames["fact_appointment"].cache()
    rows_changed = changes.count()
    merged, affected = merge_fact_changes(spark.table(FACT_TABLE), changes)
    quarantine = frames["quarantine_appointment"].cache()
    rows_quarantined = quarantine.count()

    tables = {
        "wh.dim_clinic": frames["dim_clinic"],
        "wh.dim_service": frames["dim_service"],
        "wh.dim_professional": frames["dim_professional"],
        "wh.dim_date": _keep_existing(spark, "wh.dim_date", frames["dim_date"], ["date_key"]),
        "wh.quarantine_appointment": _keep_existing(
            spark, "wh.quarantine_appointment", quarantine,
            ["clinic_id", "appointment_id", "source_version", "reason"],
        ),
    }
    publication = publisher.publish(publisher.stage(batch_id, tables, merged, affected))
    changes.unpersist()
    quarantine.unpersist()

    return {
        "batch_id": batch_id,
        "dimensions_batch": dims_dir.name,
        "appointment_batches_read": len(appt_batches),
        "rows_changed": rows_changed,
        "rows_quarantined": rows_quarantined,
        "partitions_published": affected,
        "publication_id": publication.publication_id,
        "recovered_publication": recovered.publication_id if recovered else None,
    }
