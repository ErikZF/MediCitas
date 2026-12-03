"""Shared contract validation and persistent Spark catalog configuration."""
import json
from datetime import datetime
from pathlib import Path

from pyspark.sql import SparkSession, functions as F, types as T

WAREHOUSE = Path(__file__).resolve().parents[2] / "warehouse"
CONTRACT = json.loads((WAREHOUSE / "raw-contract.json").read_text(encoding="utf-8"))


def session():
    spark = (SparkSession.builder.appName("MediCitas warehouse")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.warehouse.dir", "/data/medicitas/warehouse")
             .enableHiveSupport().getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    return spark


def raw_schema(entity):
    types = {"string": T.StringType(), "timestamp": T.TimestampType(),
             "integer": T.IntegerType(), "long": T.LongType(),
             "boolean": T.BooleanType(), "array<string>": T.ArrayType(T.StringType(), False)}
    return T.StructType([T.StructField(name, types[kind.rstrip("?")], True)
                         for name, kind in CONTRACT["entities"][entity].items()])


def validate_batch(path):
    """Fail before Spark reads or logs data. Messages never contain field values."""
    if not (path / "_SUCCESS").is_file():
        raise ValueError("Incomplete batch: missing _SUCCESS")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if set(manifest) != set(CONTRACT["manifest_fields"]):
        raise ValueError("Unexpected manifest fields")
    if manifest["schema_version"] != 1 or manifest["synthetic"] is not True:
        raise ValueError("Minimal loader requires synthetic schema version 1")
    if manifest["batch_id"] != "synthetic-control-v1":
        raise ValueError("Minimal loader requires the control fixture")
    if set(manifest["record_counts"]) != set(CONTRACT["entities"]):
        raise ValueError("Unexpected manifest entities")
    for entity, fields in CONTRACT["entities"].items():
        count = 0
        with (path / f"{entity}.jsonl").open(encoding="utf-8") as source:
            for line in source:
                count += 1
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or set(row) != set(fields):
                        raise ValueError()
                    for name, kind in fields.items():
                        value = row[name]
                        if value is None and kind.endswith("?"):
                            continue
                        base = kind.rstrip("?")
                        expected = {"string": str, "timestamp": str, "integer": int,
                                    "long": int, "boolean": bool, "array<string>": list}[base]
                        if type(value) is not expected:
                            raise ValueError()
                        if base == "timestamp":
                            if not value.endswith("Z"):
                                raise ValueError()
                            datetime.fromisoformat(value.replace("Z", "+00:00"))
                        if base == "array<string>" and any(type(item) is not str for item in value):
                            raise ValueError()
                except (ValueError, TypeError, KeyError):
                    raise ValueError(f"Contract violation in {entity}.jsonl at line {count}") from None
        if count != manifest["record_counts"][entity]:
            raise ValueError(f"Manifest count mismatch for {entity}")
    return manifest


def key(*columns):
    return F.sha2(F.to_json(F.array(*columns)), 256)


def require_unique(frame, columns, label):
    if frame.groupBy(*columns).count().where("count > 1").limit(1).count():
        raise ValueError(f"Duplicate keys in {label}")


def require_no_rows(frame, label):
    if frame.limit(1).count():
        raise ValueError(label)
