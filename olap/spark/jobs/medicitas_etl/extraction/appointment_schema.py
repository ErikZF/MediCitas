from __future__ import annotations

from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql.types import IntegerType, LongType, StringType, StructField, StructType, TimestampType

from medicitas_etl.extraction.window import ExtractionWindow

SOURCE_TABLE = "public.appointment"

RAW_APPOINTMENT_SCHEMA = StructType([
    StructField("clinic_id", StringType()),
    StructField("appointment_id", StringType()),
    StructField("professional_id", StringType()),
    StructField("service_id", StringType()),
    StructField("status", StringType()),
    StructField("starts_at", TimestampType()),
    StructField("ends_at", TimestampType()),
    StructField("duration_minutes", IntegerType()),
    StructField("rescheduled_from_id", StringType()),
    StructField("created_at", TimestampType()),
    StructField("status_changed_at", TimestampType()),
    StructField("updated_at", TimestampType()),
    StructField("version", LongType()),
    StructField("change_seq", LongType()),
])

EXTRACTED_COLUMNS: tuple[str, ...] = tuple(field.name for field in RAW_APPOINTMENT_SCHEMA.fields)


def window_query(window: ExtractionWindow) -> str:
    columns = ", ".join(EXTRACTED_COLUMNS)
    return (
        f"SELECT {columns} FROM {SOURCE_TABLE} "
        f"WHERE change_seq > {int(window.after)} AND change_seq <= {int(window.cut)}"
    )


def conform(frame: DataFrame) -> DataFrame:
    missing = [name for name in EXTRACTED_COLUMNS if name not in frame.columns]
    if missing:
        raise ValueError(f"Source is missing contract columns: {missing}")
    return frame.select([F.col(f.name).cast(f.dataType).alias(f.name) for f in RAW_APPOINTMENT_SCHEMA.fields])
