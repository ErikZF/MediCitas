from __future__ import annotations

import os

from pyspark.sql import SparkSession


def build_spark(app_name: str, enable_hive: bool = False) -> SparkSession:
    builder = (
        SparkSession.builder.appName(app_name)
        .master(os.environ.get("SPARK_MASTER", "local[*]"))
        .config("spark.sql.session.timeZone", "UTC")
    )
    if enable_hive:
        warehouse_dir = os.environ.get("OLAP_WAREHOUSE_DIR", "/data/medicitas/warehouse")
        builder = (
            builder.config("spark.sql.warehouse.dir", warehouse_dir)
            .config("spark.sql.sources.partitionOverwriteMode", "dynamic")
            .enableHiveSupport()
        )
    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark
