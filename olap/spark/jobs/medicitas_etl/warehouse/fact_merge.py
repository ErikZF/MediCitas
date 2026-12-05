from __future__ import annotations

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

from medicitas_etl.warehouse.publication import FACT_KEY, PARTITION_COLUMN


def merge_fact_changes(published: DataFrame, changes: DataFrame) -> tuple[DataFrame, list[str]]:
    key = list(FACT_KEY)
    columns = published.columns
    changes = changes.select(*columns)
    previous_months = published.join(changes.select(*key).distinct(), key, "left_semi").select(PARTITION_COLUMN)
    affected = sorted(
        row[PARTITION_COLUMN]
        for row in previous_months.union(changes.select(PARTITION_COLUMN)).distinct().collect()
    )

    candidates = (
        published.where(F.col(PARTITION_COLUMN).isin(*affected)).withColumn("_incoming", F.lit(0))
        .unionByName(changes.withColumn("_incoming", F.lit(1)))
    )
    newest_first = Window.partitionBy(*key).orderBy(F.col("source_version").desc(), F.col("_incoming").desc())
    merged = (
        candidates.withColumn("_rank", F.row_number().over(newest_first))
        .where(F.col("_rank") == 1)
        .drop("_rank", "_incoming")
    )
    return merged, affected
