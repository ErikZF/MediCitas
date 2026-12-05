from __future__ import annotations

from collections.abc import Sequence

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

ALLOWED_STATUSES = ("booked", "attended", "no_show", "cancelled", "rescheduled")
REQUIRED_COLUMNS = (
    "clinic_id", "appointment_id", "professional_id", "service_id", "status",
    "starts_at", "ends_at", "duration_minutes", "created_at", "version",
)


def _value_rules() -> list[tuple[str, Column]]:
    missing = F.lit(False)
    for name in REQUIRED_COLUMNS:
        missing = missing | F.col(name).isNull()
    return [
        ("missing_required_field", missing),
        ("invalid_status", ~F.col("status").isin(*ALLOWED_STATUSES)),
        ("invalid_version", F.col("version") < 1),
        ("invalid_duration", (F.col("duration_minutes") <= 0) | (F.col("duration_minutes") > 1440)),
        ("duration_mismatch",
         (F.col("ends_at").cast("long") - F.col("starts_at").cast("long")) != F.col("duration_minutes") * 60),
        ("created_after_start", F.col("created_at") > F.col("starts_at")),
    ]


def classify_values(appointments: DataFrame) -> tuple[DataFrame, DataFrame]:
    rules = _value_rules()
    reason = F.when(rules[0][1], F.lit(rules[0][0]))
    for name, condition in rules[1:]:
        reason = reason.when(condition, F.lit(name))
    classified = appointments.withColumn("reason", reason)
    valid = classified.where(F.col("reason").isNull()).drop("reason")
    rejected = classified.where(F.col("reason").isNotNull())
    return valid, rejected


def classify_relations(unlinked: DataFrame, dim_clinic: DataFrame, dim_service: DataFrame) -> DataFrame:
    clinics = dim_clinic.select("clinic_id").distinct().withColumn("_clinic", F.lit(True))
    services = dim_service.select("clinic_id", "service_id").distinct().withColumn("_service", F.lit(True))
    return (
        unlinked.join(clinics, "clinic_id", "left")
        .join(services, ["clinic_id", "service_id"], "left")
        .withColumn(
            "reason",
            F.when(F.col("_clinic").isNull(), F.lit("unknown_clinic"))
            .when(F.col("_service").isNull(), F.lit("unknown_service"))
            .otherwise(F.lit("unknown_professional_version")),
        )
        .drop("_clinic", "_service")
    )


def quarantine_rows(rejected: DataFrame, record_columns: Sequence[str], batch_id: str) -> DataFrame:
    return (
        rejected.select(
            F.lit(batch_id).alias("batch_id"),
            "clinic_id",
            "appointment_id",
            F.col("version").cast("bigint").alias("source_version"),
            F.col("change_seq").cast("bigint").alias("change_seq"),
            "reason",
            F.to_json(F.struct(*record_columns), {"ignoreNullFields": "false"}).alias("record"),
            F.current_timestamp().alias("rejected_at"),
        )
        .dropDuplicates(["clinic_id", "appointment_id", "source_version", "reason"])
    )
