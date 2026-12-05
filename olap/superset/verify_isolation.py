from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

from provision_first_chart import (CHART_NAME, DASHBOARD_SLUG as OTHER_DASHBOARD_SLUG, DASHBOARD_TITLE as OTHER_TITLE,
                                   DB_NAME, SCHEMA_NAME, TABLE_NAME as BASE_VIEW, SupersetClient)
from provision_kpi_dashboard import CHARTS, DASHBOARD_SLUG, find_id
from provision_security import ClinicAccount, accounts_from_env

DENIED = {401, 403, 404}
COUNT = {"expressionType": "SQL", "sqlExpression": "COUNT(*)", "label": "rows"}


@dataclass
class Report:
    checks: list[dict[str, Any]] = field(default_factory=list)

    def check(self, account: str, name: str, passed: bool, detail: Any = None) -> None:
        self.checks.append({"account": account, "check": name, "passed": bool(passed), "detail": detail})

    @property
    def failed(self) -> list[dict[str, Any]]:
        return [item for item in self.checks if not item["passed"]]


def data_query(dataset_id: int, *, filters: list | None = None, where: str = "",
               metric: dict | None = None) -> dict:
    query: dict[str, Any] = {"columns": ["clinic_id"], "metrics": [metric or COUNT], "row_limit": 10000}
    if filters:
        query["filters"] = filters
    if where:
        query["extras"] = {"where": where}
    return {
        "datasource": {"id": dataset_id, "type": "table"},
        "force": False,
        "queries": [query],
        "result_format": "json",
        "result_type": "full",
    }


def clinics_in(body: dict) -> tuple[set[str], str | None]:
    result = body["result"][0]
    return {str(row["clinic_id"]) for row in result["data"]}, result.get("cache_key")


def kpi_datasets(admin: SupersetClient) -> dict[str, int]:
    datasets = {}
    for _, view, *_ in CHARTS:
        dataset = find_id(admin, "dataset", "table_name", view)
        if dataset is None:
            raise ValueError(f"Dataset {view} is missing; run provision.py first")
        datasets[view] = dataset
    return datasets


def ungranted_resources(admin: SupersetClient) -> tuple[int, int]:
    database = find_id(admin, "database", "database_name", DB_NAME)
    if database is None:
        raise ValueError(f"Database {DB_NAME!r} is missing; run provision.py first")
    dataset = admin.ensure_dataset(database, SCHEMA_NAME, BASE_VIEW)
    chart = admin.ensure_status_chart(dataset, CHART_NAME)
    dashboard = admin.ensure_dashboard(OTHER_TITLE, OTHER_DASHBOARD_SLUG, chart, CHART_NAME)
    return dataset, dashboard


def verify_account(report: Report, url: str, account: ClinicAccount, password: str, others: set[str],
                   datasets: dict[str, int], admin_rows: dict[str, tuple[set[str], str | None]],
                   base_dataset: int, other_dashboard: int, database: int) -> None:
    name = account.username
    client = SupersetClient(url, name, password)
    own = {account.clinic_id}
    foreign = sorted(others)

    code, body = client.status("GET", "/api/v1/dashboard/")
    slugs = sorted(item.get("slug") for item in body.get("result", [])) if code == 200 else []
    report.check(name, "only the KPI dashboard is listed", code == 200 and slugs == [DASHBOARD_SLUG], slugs)
    code, _ = client.status("GET", f"/api/v1/dashboard/{DASHBOARD_SLUG}")
    report.check(name, "KPI dashboard opens", code == 200, code)
    code, _ = client.status("GET", f"/api/v1/dashboard/{other_dashboard}")
    report.check(name, "another dashboard is denied", code in DENIED, code)

    for view, dataset in datasets.items():
        code, body = client.status("POST", "/api/v1/chart/data", data_query(dataset))
        seen, cache_key = clinics_in(body) if code == 200 else (set(), None)
        expected = admin_rows[view][0] & own
        report.check(name, f"{view}: only own clinic", code == 200 and seen == expected, sorted(seen))
        report.check(name, f"{view}: cache key differs from admin", cache_key != admin_rows[view][1], cache_key)

        tampered = [{"col": "clinic_id", "op": "IN", "val": foreign}]
        code, body = client.status("POST", "/api/v1/chart/data", data_query(dataset, filters=tampered))
        seen = clinics_in(body)[0] if code == 200 else set()
        report.check(name, f"{view}: filter for other clinics returns nothing", not seen & others, sorted(seen))

        bypass = " OR ".join([f"clinic_id = '{clinic}'" for clinic in foreign] + ["1 = 1"])
        code, body = client.status("POST", "/api/v1/chart/data", data_query(dataset, where=bypass))
        seen = clinics_in(body)[0] if code == 200 else set()
        report.check(name, f"{view}: OR in the where clause cannot widen RLS", not seen & others, sorted(seen))

    status_dataset = datasets["v_kpi_appointment_status"]
    subquery = {"expressionType": "SQL", "label": "rows",
                "sqlExpression": f"(SELECT COUNT(*) FROM {SCHEMA_NAME}.fact_appointment)"}
    code, _ = client.status("POST", "/api/v1/chart/data", data_query(status_dataset, metric=subquery))
    report.check(name, "subquery to a base table is rejected", code != 200, code)

    denied = (
        ("ungranted dataset data", "POST", "/api/v1/chart/data", data_query(base_dataset)),
        ("SQL Lab", "POST", "/api/v1/sqllab/execute/",
         {"database_id": database, "sql": f"SELECT * FROM {SCHEMA_NAME}.fact_appointment", "runAsync": False}),
        ("list connections", "GET", "/api/v1/database/", None),
        ("edit connection", "PUT", f"/api/v1/database/{database}", {"expose_in_sqllab": True}),
        ("edit dataset", "PUT", f"/api/v1/dataset/{status_dataset}", {"sql": "SELECT 1"}),
        ("read RLS rules", "GET", "/api/v1/rowlevelsecurity/", None),
        ("create chart", "POST", "/api/v1/chart/",
         {"slice_name": "probe", "viz_type": "table", "datasource_id": status_dataset, "datasource_type": "table"}),
        ("edit dashboard", "PUT", f"/api/v1/dashboard/{other_dashboard}", {"dashboard_title": "probe"}),
        ("list roles", "GET", "/api/v1/security/roles/", None),
    )
    for label, method, path, payload in denied:
        code, _ = client.status(method, path, payload)
        report.check(name, f"{label} is denied", code in DENIED, code)


def main() -> None:
    url = os.environ.get("SUPERSET_URL", "http://127.0.0.1:8088")
    accounts, password = accounts_from_env()
    if len({account.clinic_id for account in accounts}) < 2:
        raise ValueError("SUPERSET_CLINIC_ACCOUNTS needs accounts for at least two clinics")
    admin = SupersetClient(url, os.environ["SUPERSET_ADMIN_USERNAME"], os.environ["SUPERSET_ADMIN_PASSWORD"])
    datasets = kpi_datasets(admin)
    base_dataset, other_dashboard = ungranted_resources(admin)
    database = find_id(admin, "database", "database_name", DB_NAME)
    admin_rows = {view: clinics_in(admin.request("POST", "/api/v1/chart/data", data_query(dataset)))
                  for view, dataset in datasets.items()}
    report = Report()
    clinics = {account.clinic_id for account in accounts}
    report.check("admin", "admin sees more than one clinic", len(admin_rows["v_kpi_appointment_status"][0] & clinics) > 1,
                 sorted(admin_rows["v_kpi_appointment_status"][0]))
    for account in accounts:
        verify_account(report, url, account, password, clinics - {account.clinic_id}, datasets, admin_rows,
                       base_dataset, other_dashboard, database)
    print(json.dumps({"passed": not report.failed, "checks": len(report.checks), "failed": report.failed,
                      "results": report.checks}, indent=2, default=str))
    if report.failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
