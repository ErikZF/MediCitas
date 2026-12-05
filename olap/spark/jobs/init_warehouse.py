from __future__ import annotations

from medicitas_etl.spark_session import build_spark
from medicitas_etl.warehouse.transform_load import ensure_warehouse_schema


def main() -> None:
    spark = build_spark("medicitas-init-warehouse", enable_hive=True)
    try:
        ensure_warehouse_schema(spark)
        print(sorted(table.name for table in spark.catalog.listTables("wh")))
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
