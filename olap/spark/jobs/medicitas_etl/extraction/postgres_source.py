from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pyspark.sql import DataFrame, SparkSession

from medicitas_etl.extraction.appointment_schema import window_query
from medicitas_etl.extraction.window import ExtractionWindow
from medicitas_etl.settings import PostgresSource

Connect = Callable[[PostgresSource], Any]


def _psycopg2_connect(source: PostgresSource) -> Any:
    import psycopg2

    return psycopg2.connect(
        host=source.host, port=source.port, dbname=source.database,
        user=source.user, password=source.password,
        application_name="medicitas-olap-extract",
    )


class PostgresCutProvider:
    def __init__(self, source: PostgresSource, connect: Connect = _psycopg2_connect) -> None:
        self._source = source
        self._connect = connect

    def freeze_cut(self) -> int:
        connection = self._connect(self._source)
        try:
            connection.autocommit = True
            with connection.cursor() as cursor:
                cursor.execute("SELECT public.etl_freeze_cut()")
                return int(cursor.fetchone()[0])
        finally:
            connection.close()


class JdbcAppointmentReader:
    def __init__(self, spark: SparkSession, source: PostgresSource, partitions: int = 4, fetch_size: int = 10_000) -> None:
        if partitions < 1:
            raise ValueError("partitions must be >= 1")
        self._spark = spark
        self._source = source
        self._partitions = partitions
        self._fetch_size = fetch_size

    def read(self, window: ExtractionWindow) -> DataFrame:
        partitions = max(1, min(self._partitions, window.cut - window.after))
        return (
            self._spark.read.format("jdbc")
            .option("url", self._source.jdbc_url)
            .option("driver", "org.postgresql.Driver")
            .option("user", self._source.user)
            .option("password", self._source.password)
            .option("dbtable", f"({window_query(window)}) AS appointment_window")
            .option("partitionColumn", "change_seq")
            .option("lowerBound", str(window.after + 1))
            .option("upperBound", str(window.cut + 1))
            .option("numPartitions", str(partitions))
            .option("fetchsize", str(self._fetch_size))
            .load()
        )
