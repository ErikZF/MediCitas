import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def test_provision_is_repeatable_publishes_and_scopes_kpi_filters(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "superset"))
    from provision_kpi_dashboard import DB_NAME, provision

    class FakeSuperset:
        def __init__(self):
            self.resources = {
                "database": {1: {"database_name": DB_NAME}},
                "chart": {},
                "dashboard": {},
                "dataset": {},
            }
            self.next_id = 2

        def ensure_dataset(self, database_id, schema, view):
            assert database_id == 1 and schema == "wh"
            existing = next(
                (key for key, row in self.resources["dataset"].items() if row["view"] == view), None
            )
            if existing is not None:
                return existing
            self.next_id += 1
            self.resources["dataset"][self.next_id] = {"view": view}
            return self.next_id

        def request(self, method, path, payload=None):
            url = urlsplit(path)
            resource, _, item = url.path.removeprefix("/api/v1/").partition("/")
            records = self.resources[resource]
            if method == "GET":
                condition = json.loads(parse_qs(url.query)["q"][0])["filters"][0]
                return {"result": [
                    {"id": key} for key, row in records.items()
                    if row[condition["col"]] == condition["value"]
                ]}
            if method == "POST":
                self.next_id += 1
                records[self.next_id] = payload.copy()
                return {"id": self.next_id}
            records[int(item)].update(payload)
            return {}

    client = FakeSuperset()
    dashboard_id, datasets = provision(client)
    assert provision(client) == (dashboard_id, datasets)
    assert set(datasets) == {row["view"] for row in client.resources["dataset"].values()}
    assert len(client.resources["chart"]) == 5
    assert len(client.resources["dataset"]) == 5
    for chart in client.resources["chart"].values():
        assert chart["cache_timeout"] == -1
        assert chart["dashboards"] == [dashboard_id]
        if chart["viz_type"] == "echarts_timeseries_bar":
            form = json.loads(chart["params"])
            assert form["granularity_sqla"] == "scheduled_date"
            assert form["x_axis"] == ("status" if chart["slice_name"].endswith("Citas por estado")
                                      else "scheduled_month")
    dashboard = client.resources["dashboard"][dashboard_id]
    assert dashboard["published"] is True
    filters = json.loads(dashboard["json_metadata"])["native_filter_configuration"]
    assert [item["filterType"] for item in filters] == ["filter_time"] + ["filter_select"] * 3
    load = next(key for key, chart in client.resources["chart"].items() if chart["viz_type"] == "table")
    assert all(item["scope"]["excluded"] == [load] for item in filters)
    layout = json.loads(dashboard["position_json"])
    assert layout[f"CHART-{load}"]["meta"]["height"] == 24
