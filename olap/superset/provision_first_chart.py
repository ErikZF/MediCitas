"""Provision and verify the first MediCitas Superset connection, dataset, chart, and dashboard.

Uses only the Python standard library so it can run inside the Superset container or on the host.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from typing import Any

DB_NAME = "MediCitas Spark Warehouse"
DB_URI = "hive://spark-thrift-server:10000/wh"
SCHEMA_NAME = "wh"
TABLE_NAME = "v_appointment_detail"
CHART_NAME = "Appointments by Status"
DASHBOARD_TITLE = "MediCitas OLAP Overview"
DASHBOARD_SLUG = "medicitas-olap-overview"


class SupersetClient:
    def __init__(self, base_url: str, username: str, password: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.cookies = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.access_token = self._login(username, password)
        self.csrf_token = self._fetch_csrf()

    def _raw_request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with self.opener.open(req, timeout=60) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Superset API {method} {path} failed ({exc.code}): {err_body}") from exc

    def _login(self, username: str, password: str) -> str:
        res = self._raw_request(
            "POST",
            "/api/v1/security/login",
            {"username": username, "password": password, "provider": "db", "refresh": True},
        )
        return res["access_token"]

    def _fetch_csrf(self) -> str:
        res = self._raw_request(
            "GET",
            "/api/v1/security/csrf_token/",
            headers={"Authorization": f"Bearer {self.access_token}"},
        )
        return res["result"]

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "X-CSRFToken": self.csrf_token,
            "Referer": self.base_url,
        }
        return self._raw_request(method, path, payload=payload, headers=headers)

    def status(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        try:
            return 200, self.request(method, path, payload)
        except RuntimeError as exc:
            cause = exc.__cause__
            if isinstance(cause, urllib.error.HTTPError):
                return cause.code, {"error": str(exc)}
            raise

    def ensure_database(self, name: str, sqlalchemy_uri: str) -> int:
        q = urllib.parse.quote(json.dumps({"filters": [{"col": "database_name", "opr": "eq", "value": name}]}))
        existing = self.request("GET", f"/api/v1/database/?q={q}").get("result", [])
        if existing:
            db_id = int(existing[0]["id"])
            self.request("PUT", f"/api/v1/database/{db_id}", {
                "database_name": name,
                "sqlalchemy_uri": sqlalchemy_uri,
                "expose_in_sqllab": True,
                "allow_run_async": False,
            })
            return db_id
        created = self.request("POST", "/api/v1/database/", {
            "database_name": name,
            "sqlalchemy_uri": sqlalchemy_uri,
            "expose_in_sqllab": True,
            "allow_run_async": False,
        })
        return int(created["id"])

    def ensure_dataset(self, database_id: int, schema: str, table_name: str) -> int:
        q = urllib.parse.quote(json.dumps({
            "filters": [
                {"col": "table_name", "opr": "eq", "value": table_name},
                {"col": "schema", "opr": "eq", "value": schema},
            ]
        }))
        existing = self.request("GET", f"/api/v1/dataset/?q={q}").get("result", [])
        if existing:
            dataset_id = int(existing[0]["id"])
            self.request("PUT", f"/api/v1/dataset/{dataset_id}/refresh")
            return dataset_id
        created = self.request("POST", "/api/v1/dataset/", {
            "database": database_id,
            "schema": schema,
            "table_name": table_name,
        })
        return int(created["id"])

    def ensure_status_chart(self, dataset_id: int, chart_name: str) -> int:
        q = urllib.parse.quote(json.dumps({"filters": [{"col": "slice_name", "opr": "eq", "value": chart_name}]}))
        existing = self.request("GET", f"/api/v1/chart/?q={q}").get("result", [])

        params = {
            "datasource": f"{dataset_id}__table",
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "status",
            "x_axis_sort_asc": True,
            "metrics": [{
                "expressionType": "SIMPLE",
                "column": {"column_name": "appointment_id"},
                "aggregate": "COUNT",
                "label": "Appointments",
            }],
            "groupby": [],
            "adhoc_filters": [],
            "row_limit": 50,
            "show_value": True,
            "show_legend": False,
            "rich_tooltip": True,
            "x_axis_title": "Appointment Status",
            "y_axis_title": "Total Appointments",
            "color_scheme": "supersetColors",
        }
        query_context = {
            "datasource": {"id": dataset_id, "type": "table"},
            "force": False,
            "queries": [{
                "columns": ["status"],
                "metrics": [{
                    "expressionType": "SIMPLE",
                    "column": {"column_name": "appointment_id"},
                    "aggregate": "COUNT",
                    "label": "Appointments",
                }],
                "orderby": [[{"expressionType": "SIMPLE", "column": {"column_name": "appointment_id"}, "aggregate": "COUNT", "label": "Appointments"}, False]],
                "row_limit": 50,
            }],
            "result_format": "json",
            "result_type": "full",
        }
        payload = {
            "slice_name": chart_name,
            "viz_type": "echarts_timeseries_bar",
            "datasource_id": dataset_id,
            "datasource_type": "table",
            "params": json.dumps(params),
            "query_context": json.dumps(query_context),
        }

        if existing:
            chart_id = int(existing[0]["id"])
            self.request("PUT", f"/api/v1/chart/{chart_id}", payload)
            return chart_id
        created = self.request("POST", "/api/v1/chart/", payload)
        return int(created["id"])

    def ensure_dashboard(self, title: str, slug: str, chart_id: int, chart_name: str) -> int:
        q = urllib.parse.quote(json.dumps({"filters": [{"col": "slug", "opr": "eq", "value": slug}]}))
        existing = self.request("GET", f"/api/v1/dashboard/?q={q}").get("result", [])

        chart_key = f"CHART-{chart_id}"
        position_json = {
            "DASHBOARD_VERSION_KEY": "v2",
            "ROOT_ID": {"children": ["GRID_ID"], "id": "ROOT_ID", "type": "ROOT"},
            "GRID_ID": {
                "children": ["ROW-1"],
                "id": "GRID_ID",
                "parents": ["ROOT_ID"],
                "type": "GRID",
            },
            "HEADER_ID": {"id": "HEADER_ID", "meta": {"text": title}, "type": "HEADER"},
            "ROW-1": {
                "children": [chart_key],
                "id": "ROW-1",
                "meta": {"background": "BACKGROUND_TRANSPARENT"},
                "parents": ["ROOT_ID", "GRID_ID"],
                "type": "ROW",
            },
            chart_key: {
                "children": [],
                "id": chart_key,
                "meta": {
                    "chartId": chart_id,
                    "height": 55,
                    "sliceName": chart_name,
                    "width": 12,
                },
                "parents": ["ROOT_ID", "GRID_ID", "ROW-1"],
                "type": "CHART",
            },
        }
        payload = {
            "dashboard_title": title,
            "slug": slug,
            "published": True,
            "position_json": json.dumps(position_json),
        }

        if existing:
            dash_id = int(existing[0]["id"])
            self.request("PUT", f"/api/v1/dashboard/{dash_id}", payload)
        else:
            dash_id = int(self.request("POST", "/api/v1/dashboard/", payload)["id"])

        # Associate chart with dashboard
        self.request("PUT", f"/api/v1/chart/{chart_id}", {"dashboards": [dash_id]})
        return dash_id

    def query_chart_data(self, dataset_id: int) -> dict[str, int]:
        res = self.request("POST", "/api/v1/chart/data", {
            "datasource": {"id": dataset_id, "type": "table"},
            "force": True,
            "queries": [{
                "columns": ["status"],
                "metrics": [{
                    "expressionType": "SIMPLE",
                    "column": {"column_name": "appointment_id"},
                    "aggregate": "COUNT",
                    "label": "Appointments",
                }],
                "row_limit": 50,
            }],
            "result_format": "json",
            "result_type": "full",
        })
        rows = res["result"][0]["data"]
        return {str(row["status"]): int(row["Appointments"]) for row in rows}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("SUPERSET_URL", "http://127.0.0.1:8088"))
    parser.add_argument("--username", default=os.environ.get("SUPERSET_ADMIN_USERNAME", "admin"))
    parser.add_argument("--password", default=os.environ.get("SUPERSET_ADMIN_PASSWORD", "admin"))
    parser.add_argument("--db-uri", default=os.environ.get("SUPERSET_SPARK_URI", DB_URI))
    parser.add_argument("--verify", action="store_true", help="Also execute chart data query and assert non-empty counts")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    client = SupersetClient(args.url, args.username, args.password)
    db_id = client.ensure_database(DB_NAME, args.db_uri)
    dataset_id = client.ensure_dataset(db_id, SCHEMA_NAME, TABLE_NAME)
    chart_id = client.ensure_status_chart(dataset_id, CHART_NAME)
    dashboard_id = client.ensure_dashboard(DASHBOARD_TITLE, DASHBOARD_SLUG, chart_id, CHART_NAME)

    summary: dict[str, Any] = {
        "database_id": db_id,
        "dataset_id": dataset_id,
        "chart_id": chart_id,
        "dashboard_id": dashboard_id,
        "dashboard_url": f"{args.url.rstrip('/')}/superset/dashboard/{DASHBOARD_SLUG}/",
    }
    if args.verify:
        counts = client.query_chart_data(dataset_id)
        if not counts or sum(counts.values()) == 0:
            raise AssertionError("Superset chart query returned 0 appointments")
        summary["status_counts"] = counts
        summary["total_appointments"] = sum(counts.values())

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Superset provisioning failed: {exc}", file=sys.stderr)
        sys.exit(1)
