from __future__ import annotations

import importlib.util
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from medicitas_etl.warehouse.transform_load import ensure_warehouse_schema

CONTROL_DIR = Path(__file__).resolve().parents[2] / "control-dataset"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_control_dataset_matches_independent_expected_csvs(spark) -> None:
    gen = _load_module("generate_control_dataset", CONTROL_DIR / "generate_control_dataset.py")
    cmp_mod = _load_module("compare_control_output", CONTROL_DIR / "compare_control_output.py")

    data_dir = CONTROL_DIR / "data"
    # Verify committed CSVs & raw JSONL are deterministic and up-to-date
    for rel_path, expected_content in gen.render_outputs().items():
        assert (data_dir / rel_path).read_text(encoding="utf-8") == expected_content

    result = cmp_mod.compare_control_dataset(spark, data_dir)
    assert result["status"] == "PASS"
    assert result["facts_verified"] == 8
    assert result["rejected_verified"] == 4
    assert result["kpi_groups_verified"] == 2


def _query_kpis(spark, where):
    statuses = spark.sql(f"""
        SELECT status, SUM(appointment_count) AS total
        FROM wh.v_kpi_appointment_status WHERE {where} GROUP BY status
    """).collect()
    absence = spark.sql(f"""
        SELECT SUM(no_show_count) / NULLIF(SUM(outcome_count), 0) AS rate
        FROM wh.v_kpi_absence WHERE {where}
    """).first().rate
    cancellation = spark.sql(f"""
        SELECT SUM(cancelled_count) / NULLIF(SUM(effective_count), 0) AS rate
        FROM wh.v_kpi_cancellation WHERE {where}
    """).first().rate
    lead = spark.sql(f"""
        SELECT SUM(lead_hours_sum) / NULLIF(SUM(lead_hours_count), 0) AS hours
        FROM wh.v_kpi_lead_time WHERE {where}
    """).first().hours
    return {row.status: row.total for row in statuses}, (absence, cancellation, lead)


@pytest.fixture(scope="module")
def control_warehouse(spark):
    cmp_mod = _load_module("compare_control_output", CONTROL_DIR / "compare_control_output.py")
    ensure_warehouse_schema(spark)
    frames = cmp_mod.control_warehouse_frames(spark, CONTROL_DIR / "data")
    for name in ("dim_clinic", "dim_service", "dim_professional", "dim_date", "fact_appointment"):
        target = f"wh.{name}"
        frames[name].select(*spark.table(target).columns).write.mode("overwrite").insertInto(target)
    return cmp_mod


def test_persistent_kpis_match_control_and_handle_empty_periods(spark, control_warehouse) -> None:
    for expected in control_warehouse._load_csv(CONTROL_DIR / "data/expected/expected_kpis.csv"):
        period = f"clinic_id = '{expected['clinic_id']}' AND scheduled_month = '{expected['scheduled_month']}'"
        counts, (absence, cancellation, lead) = _query_kpis(spark, period)
        for status in ("booked", "attended", "no_show", "cancelled", "rescheduled"):
            assert counts.get(status, 0) == int(expected[f"{status}_count"])
        assert absence == pytest.approx(float(expected["absence_rate"]), abs=1e-6)
        assert cancellation == pytest.approx(float(expected["cancellation_rate"]), abs=1e-6)
        assert lead == pytest.approx(549 / 6 if expected["clinic_id"] == "c-cr" else 37.5)

    for view in ("appointment_status", "absence", "cancellation", "lead_time"):
        assert spark.sql(f"SELECT * FROM wh.v_kpi_{view} WHERE scheduled_month = '1900-01'").count() == 0
    rescheduled = "clinic_id = 'c-cr' AND scheduled_date = DATE '2026-11-23'"
    assert spark.sql(f"SELECT absence_rate FROM wh.v_kpi_absence WHERE {rescheduled}").first().absence_rate is None
    assert spark.sql(f"""
        SELECT cancellation_rate FROM wh.v_kpi_cancellation WHERE {rescheduled}
    """).first().cancellation_rate is None
    assert spark.sql(f"""
        SELECT average_lead_hours FROM wh.v_kpi_lead_time WHERE {rescheduled}
    """).first().average_lead_hours is None
    assert spark.sql("""
        SELECT average_lead_hours FROM wh.v_kpi_lead_time
        WHERE clinic_id = 'c-cr' AND scheduled_date = DATE '2026-11-24'
          AND professional_id = 'p-cr-1' AND service_id = 'sv-cr-1'
    """).first().average_lead_hours == 147

    spark.sql("TRUNCATE TABLE wh.etl_run")
    assert spark.table("wh.v_last_successful_load").first().last_successful_load_at is None
    spark.sql("""
        INSERT INTO wh.etl_run (run_id, status, finished_at) VALUES
            ('completed', 'success', TIMESTAMP '2026-12-01 15:00:00'),
            ('failed', 'failed', TIMESTAMP '2026-12-01 16:00:00')
    """)
    assert spark.table("wh.v_last_successful_load").first().last_successful_load_at == datetime(2026, 12, 1, 15)


def test_rollup_weights_groups_by_their_denominators(spark, control_warehouse) -> None:
    counts, rates = _query_kpis(spark, "TRUE")
    assert sum(counts.values()) == 8
    # Costa Rica and Spain contribute different numbers of outcomes and appointments.
    assert rates == pytest.approx((1 / 4, 1 / 7, (549 + 37.5) / 7))


@pytest.mark.parametrize("where", [
    "clinic_id = 'c-es'",
    "scheduled_date >= DATE '2026-12-01' AND scheduled_date < DATE '2027-01-01'",
    "professional_id = 'p-es-1'",
    "service_id = 'sv-es-1'",
])
def test_each_filter_selects_the_expected_rows_in_all_four_views(spark, control_warehouse, where) -> None:
    counts, rates = _query_kpis(spark, where)
    assert counts == {"attended": 1}
    assert rates == pytest.approx((0, 0, 37.5))


def test_rescheduled_replacement_uses_its_own_creation_time(spark, tmp_path) -> None:
    cmp_mod = _load_module("compare_control_output", CONTROL_DIR / "compare_control_output.py")
    shutil.copytree(CONTROL_DIR / "data" / "raw", tmp_path / "raw")
    appointments = tmp_path / "raw" / "appointment.jsonl"
    rows = [json.loads(line) for line in appointments.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        if row["appointment_id"] == "appt-resched-new":
            row["created_at"] = "2026-11-18T10:00:00Z"
    appointments.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    facts = cmp_mod.control_warehouse_frames(spark, tmp_path)["fact_appointment"]
    linked = facts.where("appointment_id IN ('appt-resched-orig', 'appt-resched-new')").collect()
    assert {row.appointment_id: row.lead_hours for row in linked} == {
        "appt-resched-orig": 147,
        "appt-resched-new": 149,
    }
