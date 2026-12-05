from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
from pyspark.sql import functions as F

from medicitas_etl.warehouse.fact_merge import merge_fact_changes
from medicitas_etl.warehouse.publication import (
    FACT_TABLE,
    GATE_VIEW,
    PublicationError,
    WarehousePublisher,
    gate_is_open,
    local_path,
)
from medicitas_etl.warehouse.transform_load import ensure_warehouse_schema

CONTROL_DIR = Path(__file__).resolve().parents[2] / "control-dataset"
DIMENSIONS = ("wh.dim_clinic", "wh.dim_service", "wh.dim_professional", "wh.dim_date", "wh.quarantine_appointment")


def _control_frames(spark):
    spec = importlib.util.spec_from_file_location("compare_control_output", CONTROL_DIR / "compare_control_output.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.control_warehouse_frames(spark, CONTROL_DIR / "data")


def _apply(publisher, spark, frames, changes):
    merged, affected = merge_fact_changes(spark.table(FACT_TABLE), changes)
    tables = {name: frames[name.split(".")[1]] for name in DIMENSIONS}
    return publisher.publish(publisher.stage("test-batch", tables, merged, affected))


def _facts(spark):
    return {r.appointment_id: (r.status, r.scheduled_month, r.source_version) for r in spark.table(FACT_TABLE).collect()}


def _location(spark, month):
    rows = spark.sql(f"DESCRIBE TABLE EXTENDED {FACT_TABLE} PARTITION (scheduled_month = '{month}')").collect()
    return next(row[1] for row in rows if row[0] == "Location")


def _changed(spark, appointment_id, **columns):
    row = spark.table(FACT_TABLE).where(F.col("appointment_id") == appointment_id)
    for name, value in columns.items():
        row = row.withColumn(name, value if hasattr(value, "alias") else F.lit(value))
    return row


@pytest.fixture
def warehouse(spark, tmp_path):
    spark.sql("DROP DATABASE IF EXISTS wh CASCADE")
    ensure_warehouse_schema(spark)
    frames = _control_frames(spark)
    publisher = WarehousePublisher(spark, tmp_path)
    _apply(publisher, spark, frames, frames["fact_appointment"])
    return publisher, frames


def test_the_initial_publication_makes_every_fact_visible_and_reopens_queries(spark, warehouse) -> None:
    publisher, frames = warehouse
    assert spark.table(FACT_TABLE).count() == frames["fact_appointment"].count() == 8
    assert gate_is_open(spark)
    assert spark.table("wh.v_kpi_appointment_status").count() > 0
    assert [p.status for p in publisher.log.all()] == ["completed"]


def test_a_change_rebuilds_only_its_partition_and_keeps_the_other_appointments(spark, warehouse) -> None:
    publisher, frames = warehouse
    december = _location(spark, "2026-12")
    before = _facts(spark)

    publication = _apply(publisher, spark, frames, _changed(spark, "appt-tz-cr", status="cancelled", source_version=5))

    assert [t.partition for t in publication.targets if t.table == FACT_TABLE] == ["2026-11"]
    assert _location(spark, "2026-12") == december
    after = _facts(spark)
    assert after["appt-tz-cr"] == ("cancelled", "2026-11", 5)
    assert {k: v for k, v in after.items() if k != "appt-tz-cr"} == {k: v for k, v in before.items() if k != "appt-tz-cr"}


def test_an_appointment_that_changes_month_leaves_its_old_partition(spark, warehouse) -> None:
    publisher, frames = warehouse
    december_key = spark.table(FACT_TABLE).where("scheduled_month = '2026-12'").first().scheduled_date_key
    change = _changed(spark, "appt-tz-cr", scheduled_month="2026-12", scheduled_date_key=december_key, source_version=5)

    publication = _apply(publisher, spark, frames, change)

    assert sorted(t.partition for t in publication.targets if t.table == FACT_TABLE) == ["2026-11", "2026-12"]
    assert _facts(spark)["appt-tz-cr"][1] == "2026-12"
    assert spark.table(FACT_TABLE).where("appointment_id = 'appt-tz-cr'").count() == 1
    assert spark.table(FACT_TABLE).count() == 8


def test_an_older_version_never_reverts_a_newer_one(spark, warehouse) -> None:
    publisher, frames = warehouse
    before = _facts(spark)
    _apply(publisher, spark, frames, _changed(spark, "appt-dup-ver", status="booked", source_version=1))
    assert _facts(spark) == before


def test_repeating_the_same_change_leaves_facts_identical(spark, warehouse) -> None:
    publisher, frames = warehouse
    change = _changed(spark, "appt-tz-cr", status="cancelled", source_version=5).cache()
    change.count()
    _apply(publisher, spark, frames, change)
    once = sorted(spark.table(FACT_TABLE).drop("loaded_at").collect())
    _apply(publisher, spark, frames, change)
    assert sorted(spark.table(FACT_TABLE).drop("loaded_at").collect()) == once


def test_a_staging_that_fails_validation_never_touches_visible_data(spark, warehouse) -> None:
    publisher, frames = warehouse
    before = _facts(spark)
    orphan = _changed(spark, "appt-tz-cr", service_key="no-such-service", source_version=5)

    with pytest.raises(PublicationError, match="service_key"):
        _apply(publisher, spark, frames, orphan)

    assert gate_is_open(spark)
    assert _facts(spark) == before
    assert len(publisher.log.all()) == 1


def test_an_interrupted_publication_keeps_queries_blocked_until_it_is_completed(spark, warehouse, tmp_path) -> None:
    publisher, frames = warehouse
    december_key = spark.table(FACT_TABLE).where("scheduled_month = '2026-12'").first().scheduled_date_key
    change = _changed(spark, "appt-tz-cr", scheduled_month="2026-12", scheduled_date_key=december_key, source_version=5)

    def crash_on_december(target):
        if target.partition == "2026-12":
            raise RuntimeError("container killed while publishing")

    interrupted = WarehousePublisher(spark, tmp_path, before_target=crash_on_december)
    with pytest.raises(RuntimeError):
        _apply(interrupted, spark, frames, change)

    assert not gate_is_open(spark)
    with pytest.raises(Exception, match="in progress"):
        spark.table("wh.v_kpi_appointment_status").collect()
    with pytest.raises(Exception, match="in progress"):
        spark.table("wh.v_last_successful_load").collect()

    recovered = WarehousePublisher(spark, tmp_path).recover()

    assert recovered.status == "completed"
    assert gate_is_open(spark)
    facts = _facts(spark)
    assert len(facts) == 8 and facts["appt-tz-cr"][1] == "2026-12"
    assert spark.table("wh.v_kpi_appointment_status").groupBy().sum("appointment_count").first()[0] == 8


def test_recovery_rolls_back_when_staged_files_are_lost(spark, warehouse, tmp_path) -> None:
    publisher, frames = warehouse
    before = _facts(spark)
    december_key = spark.table(FACT_TABLE).where("scheduled_month = '2026-12'").first().scheduled_date_key
    change = _changed(spark, "appt-tz-cr", scheduled_month="2026-12", scheduled_date_key=december_key, source_version=5)

    def crash_on_december(target):
        if target.partition == "2026-12":
            shutil.rmtree(local_path(target.location))
            raise RuntimeError("disk lost the staged partition")

    with pytest.raises(RuntimeError):
        _apply(WarehousePublisher(spark, tmp_path, before_target=crash_on_december), spark, frames, change)

    recovered = WarehousePublisher(spark, tmp_path).recover()

    assert recovered.status == "rolled_back"
    assert gate_is_open(spark)
    assert _facts(spark) == before


def test_old_locations_are_pruned_but_current_and_previous_ones_are_kept(spark, warehouse, tmp_path) -> None:
    publisher, frames = warehouse
    for version in (5, 6, 7):
        _apply(publisher, spark, frames, _changed(spark, "appt-tz-cr", source_version=version))

    staged = {p for p in (tmp_path / "_staging").rglob("scheduled_month=2026-11")}
    current = local_path(_location(spark, "2026-11"))
    assert current in staged
    assert len(staged) == 2
    assert spark.table(FACT_TABLE).count() == 8


def test_the_gate_view_reports_its_state(spark, warehouse) -> None:
    assert spark.table(GATE_VIEW).first().is_open is True
