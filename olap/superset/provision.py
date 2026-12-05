from __future__ import annotations

import json
import os
import sys
import time

from provision_first_chart import DB_NAME, DB_URI, SupersetClient
from provision_kpi_dashboard import provision as provision_dashboard
from provision_security import SecurityProvisioner, accounts_from_env


def connect(url: str, attempts: int = 30, delay: float = 5.0) -> SupersetClient:
    for attempt in range(1, attempts + 1):
        try:
            return SupersetClient(url, os.environ["SUPERSET_ADMIN_USERNAME"], os.environ["SUPERSET_ADMIN_PASSWORD"])
        except (OSError, RuntimeError):
            if attempt == attempts:
                raise
            time.sleep(delay)
    raise AssertionError("unreachable")


def main() -> None:
    url = os.environ.get("SUPERSET_URL", "http://127.0.0.1:8088")
    client = connect(url)
    database = client.ensure_database(DB_NAME, os.environ.get("SUPERSET_SPARK_URI", DB_URI))
    dashboard, datasets = provision_dashboard(client)
    accounts, password = accounts_from_env()
    roles = SecurityProvisioner(client).provision(accounts, password, sorted(datasets.values()), dashboard)
    print(json.dumps({
        "database_id": database,
        "dashboard_id": dashboard,
        "datasets": datasets,
        "clinic_roles": roles,
        "clinic_accounts": [account.username for account in accounts],
    }, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Superset provisioning failed: {exc}", file=sys.stderr)
        sys.exit(1)
