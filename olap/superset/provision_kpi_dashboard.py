"""Provision the final KPI dashboard as a draft on the existing Spark connection."""

from __future__ import annotations

import argparse
import json
import os
from urllib.parse import quote

from provision_first_chart import DB_NAME, SCHEMA_NAME, SupersetClient

DASHBOARD_TITLE = "MediCitas · Indicadores de citas"
DASHBOARD_SLUG = "medicitas-kpis"
CHARTS = (
    ("Citas por estado", "v_kpi_appointment_status", "status", "SUM(appointment_count)", "Citas"),
    ("Ausentismo", "v_kpi_absence", "scheduled_month",
     "SUM(no_show_count) / NULLIF(SUM(outcome_count), 0)", "Ausentismo"),
    ("Cancelación", "v_kpi_cancellation", "scheduled_month",
     "SUM(cancelled_count) / NULLIF(SUM(effective_count), 0)", "Cancelación"),
    ("Anticipación promedio", "v_kpi_lead_time", "scheduled_month",
     "SUM(lead_hours_sum) / NULLIF(SUM(lead_hours_count), 0)", "Horas"),
    ("Última carga exitosa", "v_last_successful_load", None,
     "MAX(last_successful_load_at)", "Última carga (UTC)"),
)


def find_id(client: SupersetClient, resource: str, field: str, value: str) -> int | None:
    search = quote(json.dumps({"filters": [{"col": field, "opr": "eq", "value": value}]}))
    matches = client.request("GET", f"/api/v1/{resource}/?q={search}").get("result", [])
    if len(matches) > 1:
        raise ValueError(f"Multiple {resource} entries match {value!r}")
    return int(matches[0]["id"]) if matches else None


def save(client: SupersetClient, resource: str, object_id: int | None, payload: dict) -> int:
    if object_id is None:
        return int(client.request("POST", f"/api/v1/{resource}/", payload)["id"])
    client.request("PUT", f"/api/v1/{resource}/{object_id}", payload)
    return object_id


def chart_payload(dataset_id: int, name: str, axis: str | None, sql: str, label: str) -> dict:
    metric = {"expressionType": "SQL", "sqlExpression": sql, "label": label, "optionName": "kpi_value"}
    dimensions = ["professional_name", "service_name"] if axis else []
    viz = "echarts_timeseries_bar" if axis else "table"
    having = f"({sql}) IS NOT NULL" if axis == "scheduled_month" else ""
    form = {
        "datasource": f"{dataset_id}__table",
        "viz_type": viz,
        "metrics": [metric],
        "groupby": dimensions,
        "row_limit": 10000,
        "adhoc_filters": [{"expressionType": "SQL", "clause": "HAVING", "sqlExpression": having}]
        if having else [],
    }
    query = {"metrics": [metric], "columns": ([axis] if axis else []) + dimensions, "row_limit": 10000}
    if having:
        query["extras"] = {"having": having}
    if axis:
        form.update(
            x_axis=axis, granularity_sqla="scheduled_date", show_legend=True, show_value=True,
            y_axis_title=label,
        )
    else:
        form.update(query_mode="aggregate", show_cell_bars=False)
    if label in {"Ausentismo", "Cancelación"}:
        form["y_axis_format"] = ".1%"
    return {
        "slice_name": f"MediCitas · {name}",
        "viz_type": viz,
        "datasource_id": dataset_id,
        "datasource_type": "table",
        "cache_timeout": -1,
        "params": json.dumps(form),
        "query_context": json.dumps({
            "datasource": {"id": dataset_id, "type": "table"},
            "queries": [query],
            "result_format": "json",
            "result_type": "full",
        }),
    }


def dashboard_layout(charts: list[tuple[int, str]]) -> dict:
    layout = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"id": "ROOT_ID", "type": "ROOT", "children": ["GRID_ID"]},
        "GRID_ID": {"id": "GRID_ID", "type": "GRID", "parents": ["ROOT_ID"], "children": []},
        "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": DASHBOARD_TITLE}},
    }
    for slot, (chart_id, title) in enumerate(charts):
        row = f"ROW-{slot // 2}"
        chart = f"CHART-{chart_id}"
        if row not in layout:
            layout["GRID_ID"]["children"].append(row)
            layout[row] = {
                "id": row, "type": "ROW", "parents": ["ROOT_ID", "GRID_ID"], "children": [],
                "meta": {"background": "BACKGROUND_TRANSPARENT"},
            }
        layout[row]["children"].append(chart)
        layout[chart] = {
            "id": chart, "type": "CHART", "children": [], "parents": ["ROOT_ID", "GRID_ID", row],
            "meta": {"chartId": chart_id, "sliceName": title, "width": 6 if slot < 4 else 12,
                     "height": 42 if slot < 4 else 24},
        }
    return layout


def native_filters(dataset_id: int, load_chart_id: int) -> list[dict]:
    filters = []
    for key, name, column in (
        ("period", "Período de las citas", None),
        ("clinic", "Clínica", "clinic_name"),
        ("professional", "Profesional", "professional_name"),
        ("service", "Servicio", "service_name"),
    ):
        target = {"datasetId": dataset_id, "column": {"name": column}} if column else {}
        filters.append({
            "id": f"NATIVE_FILTER-medicitas-{key}",
            "type": "NATIVE_FILTER",
            "name": name,
            "filterType": "filter_select" if column else "filter_time",
            "targets": [target],
            "scope": {"rootPath": ["ROOT_ID"], "excluded": [load_chart_id]},
            "controlValues": {"multiSelect": True, "enableEmptyFilter": False} if column else {},
            "defaultDataMask": {"extraFormData": {}, "filterState": {}},
            "cascadeParentIds": [],
        })
    return filters


def provision(client: SupersetClient) -> tuple[int, dict[str, int]]:
    database_id = find_id(client, "database", "database_name", DB_NAME)
    if database_id is None:
        raise ValueError(f"Set up the existing {DB_NAME!r} connection first")

    charts = []
    datasets = {}
    for name, view, axis, sql, label in CHARTS:
        dataset = client.ensure_dataset(database_id, SCHEMA_NAME, view)
        datasets[view] = dataset
        client.request("PUT", f"/api/v1/dataset/{dataset}", {"cache_timeout": -1})
        payload = chart_payload(dataset, name, axis, sql, label)
        chart = save(client, "chart", find_id(client, "chart", "slice_name", payload["slice_name"]), payload)
        charts.append((chart, name))

    current = find_id(client, "dashboard", "slug", DASHBOARD_SLUG)
    payload = {
        "dashboard_title": DASHBOARD_TITLE,
        "slug": DASHBOARD_SLUG,
        "position_json": json.dumps(dashboard_layout(charts)),
        "json_metadata": json.dumps({
            "native_filter_configuration": native_filters(datasets["v_kpi_appointment_status"], charts[-1][0]),
        }),
        "published": True,
    }
    dashboard = save(client, "dashboard", current, payload)
    for chart, _ in charts:
        client.request("PUT", f"/api/v1/chart/{chart}", {"dashboards": [dashboard]})
    return dashboard, datasets


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SUPERSET_URL", "http://127.0.0.1:8088"))
    args = parser.parse_args()
    client = SupersetClient(args.url, os.environ["SUPERSET_ADMIN_USERNAME"], os.environ["SUPERSET_ADMIN_PASSWORD"])
    dashboard, _ = provision(client)
    print(f"{args.url.rstrip('/')}/superset/dashboard/{dashboard}/")
