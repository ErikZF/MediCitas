"""Bootstrap an empty warehouse from the synthetic contract fixture."""
import argparse
from pathlib import Path

from pyspark.sql import functions as F
from warehouse_common import (CONTRACT, WAREHOUSE, key, raw_schema, require_no_rows,
                              require_unique, session, validate_batch)


def load(spark, path):
    manifest = validate_batch(path)
    for statement in (WAREHOUSE / "schema.sql").read_text(encoding="utf-8").split(";"):
        if statement.strip():
            spark.sql(statement)
    if spark.table("wh.fact_appointment").limit(1).count():
        raise ValueError("Bootstrap requires an empty fact table; use the incremental publisher for later batches")
    raw = {name: spark.read.schema(raw_schema(name)).json(str(path / f"{name}.jsonl"))
           for name in CONTRACT["entities"]}
    for name, frame in raw.items():
        required = [F.col(field).isNull() for field, kind in CONTRACT["entities"][name].items()
                    if not kind.endswith("?")]
        condition = required[0]
        for item in required[1:]:
            condition = condition | item
        require_no_rows(frame.where(condition), f"Required fields missing in {name}")
    appointments = raw["appointment"]
    require_unique(appointments, ["clinic_id", "appointment_id"], "appointment")
    require_no_rows(appointments.where(
        ~F.col("status").isin(CONTRACT["statuses"]) | (F.col("version") < 1)
        | (F.col("duration_minutes") <= 0) | (F.col("duration_minutes") > 1440)
        | (F.col("ends_at").cast("long") - F.col("starts_at").cast("long") != F.col("duration_minutes") * 60)
        | (F.col("created_at") > F.col("starts_at"))
        | (F.col("updated_at") < F.col("created_at"))), "Invalid appointment values")
    clinics = raw["clinic"].withColumn("clinic_key", key(F.lit("clinic"), F.col("clinic_id")))
    require_unique(clinics, ["clinic_id"], "clinic")
    require_unique(raw["specialty"], ["specialty_id"], "specialty")
    require_no_rows(raw["service"].join(raw["specialty"], "specialty_id", "left_anti"), "Missing specialty")
    require_no_rows(raw["service"].join(clinics, "clinic_id", "left_anti"), "Missing service clinic")
    services = (raw["service"].join(raw["specialty"].withColumnRenamed("name", "specialty_name"), "specialty_id")
                .withColumn("service_key", key(F.lit("service"), F.col("clinic_id"), F.col("service_id"))))
    require_unique(services, ["clinic_id", "service_id"], "service")
    professionals = (raw["professional"].withColumn("is_current", F.col("valid_to").isNull())
                     .withColumn("professional_key", key(F.lit("professional"), F.col("clinic_id"),
                                                         F.col("professional_id"), F.col("valid_from").cast("string"))))
    require_unique(professionals, ["professional_key"], "professional")
    require_no_rows(professionals.where(F.col("valid_to") <= F.col("valid_from")), "Invalid professional interval")
    p, q = professionals.alias("p"), professionals.alias("q")
    require_no_rows(p.join(q, (F.col("p.clinic_id") == F.col("q.clinic_id"))
        & (F.col("p.professional_id") == F.col("q.professional_id"))
        & (F.col("p.valid_from") < F.col("q.valid_from"))
        & (F.col("p.valid_to").isNull() | (F.col("p.valid_to") > F.col("q.valid_from")))), "Overlapping professional intervals")
    require_no_rows(professionals.join(clinics, "clinic_id", "left_anti"), "Missing professional clinic")
    require_no_rows(professionals.select(F.explode("specialty_ids").alias("specialty_id"))
                    .join(raw["specialty"], "specialty_id", "left_anti"), "Missing professional specialty")
    linked = (appointments.join(clinics.select("clinic_id", "clinic_key", "time_zone"), "clinic_id")
              .join(services.select("clinic_id", "service_id", "service_key"), ["clinic_id", "service_id"]))
    linked = linked.join(professionals.select("clinic_id", "professional_id", "professional_key", "valid_from", "valid_to"),
                         ["clinic_id", "professional_id"]).where(
        (F.col("created_at") >= F.col("valid_from"))
        & (F.col("valid_to").isNull() | (F.col("created_at") < F.col("valid_to"))))
    if linked.count() != appointments.count():
        raise ValueError("Missing or ambiguous dimensional references")
    require_unique(linked, ["clinic_id", "appointment_id"], "joined appointment")
    parents = appointments.select("clinic_id", F.col("appointment_id").alias("rescheduled_from_id"),
                                  F.col("status").alias("parent_status"))
    require_no_rows(appointments.where("rescheduled_from_id IS NOT NULL").join(
        parents, ["clinic_id", "rescheduled_from_id"], "left").where(
        F.col("parent_status").isNull() | (F.col("parent_status") != "rescheduled")), "Missing reprogrammed parent")
    reschedule_links = appointments.where("rescheduled_from_id IS NOT NULL").select(
        "clinic_id", F.col("rescheduled_from_id").alias("appointment_id"),
        F.col("appointment_id").alias("rescheduled_to_id"),
    )
    linked = linked.join(reschedule_links, ["clinic_id", "appointment_id"], "left")
    linked = (linked.withColumn("created_date", F.to_date(F.from_utc_timestamp("created_at", F.col("time_zone"))))
              .withColumn("scheduled_date", F.to_date(F.from_utc_timestamp("starts_at", F.col("time_zone")))))
    dates = (linked.select(F.col("created_date").alias("calendar_date"))
             .union(linked.select(F.col("scheduled_date").alias("calendar_date"))).distinct()
             .withColumn("date_key", F.date_format("calendar_date", "yyyyMMdd").cast("int"))
             .withColumn("calendar_year", F.year("calendar_date"))
             .withColumn("calendar_month", F.month("calendar_date")))
    facts = (linked.withColumn("created_date_key", F.date_format("created_date", "yyyyMMdd").cast("int"))
             .withColumn("scheduled_date_key", F.date_format("scheduled_date", "yyyyMMdd").cast("int"))
             .withColumn("scheduled_month", F.date_format("scheduled_date", "yyyy-MM"))
             .withColumn("lead_hours", (F.col("starts_at").cast("double") - F.col("created_at").cast("double")) / 3600)
             .withColumnRenamed("version", "source_version")
             .withColumn("batch_id", F.lit(manifest["batch_id"]))
             .withColumn("loaded_at", F.current_timestamp()))
    # Materialize validation and joins before any business data is written.
    facts = facts.select(*spark.table("wh.fact_appointment").columns).cache()
    count = facts.count()
    for name, frame in (("dim_clinic", clinics), ("dim_service", services),
                        ("dim_professional", professionals), ("dim_date", dates),
                        ("fact_appointment", facts)):
        frame.select(*spark.table(f"wh.{name}").columns).write.mode("overwrite").insertInto(f"wh.{name}")
    facts.unpersist()
    print(f"Loaded {count} synthetic appointments into wh.fact_appointment")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    args = parser.parse_args()
    spark = session()
    try:
        load(spark, args.batch)
    finally:
        spark.stop()
