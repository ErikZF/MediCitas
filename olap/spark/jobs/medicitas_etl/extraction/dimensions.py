from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (
    ArrayType,
    BooleanType,
    IntegerType,
    StringType,
    StructField,
    StructType,
)

from medicitas_etl.settings import PostgresSource

MANIFEST_NAME = "manifest.json"

CLINIC_SCHEMA = StructType([
    StructField("clinic_id", StringType()),
    StructField("identifier", StringType()),
    StructField("name", StringType()),
    StructField("time_zone", StringType()),
    StructField("is_active", BooleanType()),
])

SPECIALTY_SCHEMA = StructType([
    StructField("specialty_id", StringType()),
    StructField("name", StringType()),
])

SERVICE_SCHEMA = StructType([
    StructField("clinic_id", StringType()),
    StructField("service_id", StringType()),
    StructField("specialty_id", StringType()),
    StructField("name", StringType()),
    StructField("duration_minutes", IntegerType()),
    StructField("is_active", BooleanType()),
])

PROFESSIONAL_SCHEMA = StructType([
    StructField("clinic_id", StringType()),
    StructField("professional_id", StringType()),
    StructField("full_name", StringType()),
    StructField("is_active", BooleanType()),
    StructField("specialty_ids", ArrayType(StringType(), True)),
])

DIMENSION_SCHEMAS: dict[str, StructType] = {
    "clinic": CLINIC_SCHEMA,
    "specialty": SPECIALTY_SCHEMA,
    "service": SERVICE_SCHEMA,
    "professional": PROFESSIONAL_SCHEMA,
}

# Explicit privacy-safe SQL projections (never touches patient, app_user, clinical_note, or outbox)
CLINIC_QUERY = (
    "SELECT clinic_id::text, identifier, name, time_zone, is_active "
    "FROM public.clinic"
)

SPECIALTY_QUERY = (
    "SELECT specialty_id::text, name "
    "FROM public.specialty"
)

SERVICE_QUERY = (
    "SELECT clinic_id::text, service_id::text, specialty_id::text, "
    "name, duration_minutes, is_active "
    "FROM public.service"
)

PROFESSIONAL_QUERY = (
    "SELECT p.clinic_id::text, p.professional_id::text, p.full_name, p.is_active, "
    "COALESCE(array_agg(ps.specialty_id::text ORDER BY ps.specialty_id::text) "
    "FILTER (WHERE ps.specialty_id IS NOT NULL), ARRAY[]::text[]) AS specialty_ids "
    "FROM public.professional p "
    "LEFT JOIN public.professional_specialty ps "
    "  ON ps.clinic_id = p.clinic_id AND ps.professional_id = p.professional_id "
    "GROUP BY p.clinic_id, p.professional_id, p.full_name, p.is_active"
)


def conform_dimension(entity: str, frame: DataFrame) -> DataFrame:
    schema = DIMENSION_SCHEMAS[entity]
    expected = [f.name for f in schema.fields]
    missing = [name for name in expected if name not in frame.columns]
    if missing:
        raise ValueError(f"Dimension '{entity}' is missing contract columns: {missing}")
    return frame.select([F.col(f.name).cast(f.dataType).alias(f.name) for f in schema.fields])


def _read_jdbc_query(spark: SparkSession, source: PostgresSource, query: str) -> DataFrame:
    return (
        spark.read.format("jdbc")
        .option("url", source.jdbc_url)
        .option("user", source.user)
        .option("password", source.password)
        .option("driver", "org.postgresql.Driver")
        .option("dbtable", f"({query}) AS src")
        .load()
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _write_atomically(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def extract_dimensions(
    spark: SparkSession,
    clinics_source: PostgresSource,
    users_source: PostgresSource,
    raw_root: str | Path,
    snapshot_id: str | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    now = clock()
    batch_id = snapshot_id or now.strftime("dims-%Y%m%dT%H%M%SZ")
    batch_dir = Path(raw_root) / "dimensions" / batch_id
    manifest_path = batch_dir / MANIFEST_NAME
    manifest_path.unlink(missing_ok=True)

    sources: dict[str, tuple[PostgresSource, str]] = {
        "clinic": (clinics_source, CLINIC_QUERY),
        "specialty": (clinics_source, SPECIALTY_QUERY),
        "service": (clinics_source, SERVICE_QUERY),
        "professional": (users_source, PROFESSIONAL_QUERY),
    }

    record_counts: dict[str, int] = {}
    for entity, (source, query) in sources.items():
        frame = conform_dimension(entity, _read_jdbc_query(spark, source, query))
        data_dir = batch_dir / entity / "data"
        frame.write.mode("overwrite").parquet(str(data_dir))
        record_counts[entity] = spark.read.parquet(str(data_dir)).count()

    manifest = {
        "batch_id": batch_id,
        "dataset": "dimensions",
        "entities": list(sources.keys()),
        "record_counts": record_counts,
        "extracted_at": now.isoformat(),
        "status": "complete",
    }
    _write_atomically(manifest_path, json.dumps(manifest, indent=2))
    return manifest
