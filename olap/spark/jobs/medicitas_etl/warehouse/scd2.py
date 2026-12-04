from __future__ import annotations

from datetime import datetime, timezone

from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql.types import TimestampType


def _surrogate_key() -> F.Column:
    return F.sha2(
        F.to_json(
            F.array(
                F.lit("professional"),
                F.col("clinic_id"),
                F.col("professional_id"),
                F.col("valid_from").cast("string"),
            )
        ),
        256,
    )


def validate_scd2_intervals(dim_professional: DataFrame) -> None:
    """Enforce SCD Type 2 invariants: valid_to > valid_from, no overlaps, <=1 current row per professional."""
    invalid_bounds = dim_professional.where(
        F.col("valid_to").isNotNull() & (F.col("valid_to") <= F.col("valid_from"))
    )
    if invalid_bounds.limit(1).count():
        raise ValueError("SCD2 violation: professional version has valid_to <= valid_from")

    p = dim_professional.alias("p")
    q = dim_professional.alias("q")
    overlaps = p.join(
        q,
        (F.col("p.clinic_id") == F.col("q.clinic_id"))
        & (F.col("p.professional_id") == F.col("q.professional_id"))
        & (F.col("p.valid_from") < F.col("q.valid_from"))
        & (F.col("p.valid_to").isNull() | (F.col("p.valid_to") > F.col("q.valid_from"))),
        "inner",
    )
    if overlaps.limit(1).count():
        raise ValueError("SCD2 violation: overlapping validity intervals in dim_professional")

    multi_current = (
        dim_professional.where(F.col("is_current"))
        .groupBy("clinic_id", "professional_id")
        .count()
        .where("count > 1")
    )
    if multi_current.limit(1).count():
        raise ValueError("SCD2 violation: multiple current versions for the same professional")


def merge_professional_scd2(
    existing_dim: DataFrame | None,
    incoming_snapshot: DataFrame,
    effective_at: datetime | None = None,
) -> DataFrame:
    """Merge an incoming current-state professional snapshot into an existing SCD Type 2 dim_professional.

    - Unchanged professionals keep their existing open row untouched.
    - Changed professionals (full_name, is_active, or sorted specialty_ids) have their previous open
      row closed with valid_to = effective_at, is_current = False, and a new version opened with
      valid_from = effective_at, valid_to = NULL, is_current = True.
    - New professionals receive an initial open version starting at effective_at.
    """
    ts = effective_at or datetime.now(timezone.utc)
    ts_col = F.lit(ts).cast(TimestampType())

    normalized_incoming = (
        incoming_snapshot.dropDuplicates(["clinic_id", "professional_id"])
        .withColumn("specialty_ids", F.array_sort(F.coalesce(F.col("specialty_ids"), F.array().cast("array<string>"))))
        .select("clinic_id", "professional_id", "full_name", "is_active", "specialty_ids")
    )

    if existing_dim is None or existing_dim.limit(1).count() == 0:
        result = (
            normalized_incoming.withColumn("valid_from", ts_col)
            .withColumn("valid_to", F.lit(None).cast(TimestampType()))
            .withColumn("is_current", F.lit(True))
            .withColumn("professional_key", _surrogate_key())
        )
        validate_scd2_intervals(result)
        return result

    historical = existing_dim.where(~F.col("is_current"))
    current = existing_dim.where(F.col("is_current")).withColumn(
        "specialty_ids", F.array_sort(F.coalesce(F.col("specialty_ids"), F.array().cast("array<string>")))
    )

    joined = current.alias("cur").join(
        normalized_incoming.alias("inc"),
        ["clinic_id", "professional_id"],
        "full_outer",
    )

    changed_cond = (
        F.col("cur.professional_key").isNotNull()
        & F.col("inc.clinic_id").isNotNull()
        & (
            (F.col("cur.full_name") != F.col("inc.full_name"))
            | (F.col("cur.is_active") != F.col("inc.is_active"))
            | (F.col("cur.specialty_ids") != F.col("inc.specialty_ids"))
        )
    )

    # 1. Unchanged current rows (or rows missing from incoming snapshot)
    unchanged = joined.where(
        F.col("cur.professional_key").isNotNull() & (~changed_cond)
    ).select(
        F.col("cur.professional_key"),
        F.col("clinic_id"),
        F.col("professional_id"),
        F.col("cur.full_name"),
        F.col("cur.is_active"),
        F.col("cur.specialty_ids"),
        F.col("cur.valid_from"),
        F.col("cur.valid_to"),
        F.col("cur.is_current"),
    )

    # 2. Closed previous versions of changed professionals
    closed = joined.where(changed_cond).select(
        F.col("cur.professional_key"),
        F.col("clinic_id"),
        F.col("professional_id"),
        F.col("cur.full_name"),
        F.col("cur.is_active"),
        F.col("cur.specialty_ids"),
        F.col("cur.valid_from"),
        ts_col.alias("valid_to"),
        F.lit(False).alias("is_current"),
    )

    # 3. Newly opened versions (both changed professionals and brand-new professionals)
    new_or_changed = joined.where(
        changed_cond | F.col("cur.professional_key").isNull()
    ).select(
        F.col("clinic_id"),
        F.col("professional_id"),
        F.col("inc.full_name").alias("full_name"),
        F.col("inc.is_active").alias("is_active"),
        F.col("inc.specialty_ids").alias("specialty_ids"),
        ts_col.alias("valid_from"),
        F.lit(None).cast(TimestampType()).alias("valid_to"),
        F.lit(True).alias("is_current"),
    ).withColumn("professional_key", _surrogate_key())

    cols = [
        "professional_key",
        "clinic_id",
        "professional_id",
        "full_name",
        "is_active",
        "specialty_ids",
        "valid_from",
        "valid_to",
        "is_current",
    ]
    result = (
        historical.select(*cols)
        .unionByName(unchanged.select(*cols))
        .unionByName(closed.select(*cols))
        .unionByName(new_or_changed.select(*cols))
    )
    validate_scd2_intervals(result)
    return result
