from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from urllib.parse import quote

from provision_first_chart import SupersetClient

VIEWER_ROLE = "MediCitas Clinic Viewer"
CLINIC_ROLE_PREFIX = "MediCitas clinic "
RLS_PREFIX = "MediCitas clinic isolation "
VIEWER_PERMISSIONS = (
    ("can_read", "Dashboard"),
    ("can_read", "Chart"),
    ("can_read", "Dataset"),
    ("can_dashboard", "Superset"),
    ("can_read", "DashboardFilterStateRestApi"),
    ("can_write", "DashboardFilterStateRestApi"),
    ("can_read", "CurrentUserRestApi"),
    ("can_read", "SecurityRestApi"),
    ("can_time_range", "Api"),
    ("can_get", "MenuApi"),
    ("can_recent_activity", "Log"),
    ("can_log", "Superset"),
    ("can_language_pack", "Superset"),
    ("can_read", "Theme"),
    ("menu_access", "Dashboards"),
    ("menu_access", "Home"),
)


@dataclass(frozen=True)
class ClinicAccount:
    username: str
    clinic_id: str


def parse_accounts(raw: str) -> list[ClinicAccount]:
    accounts = []
    for item in filter(None, (part.strip() for part in raw.split(","))):
        username, separator, clinic_id = item.partition(":")
        if not separator or not username.strip():
            raise ValueError(f"Expected username:clinic_id, got {item!r}")
        accounts.append(ClinicAccount(username.strip(), str(uuid.UUID(clinic_id.strip()))))
    return accounts


def clinic_clause(clinic_id: str) -> str:
    return f"clinic_id = '{uuid.UUID(clinic_id)}'"


def _filter(column: str, value: str) -> str:
    return quote(json.dumps({"filters": [{"col": column, "opr": "eq", "value": value}], "page_size": 100}))


class SecurityProvisioner:
    def __init__(self, client: SupersetClient) -> None:
        self._client = client
        self._permissions: dict[tuple[str, str], int] | None = None

    def provision(self, accounts: list[ClinicAccount], password: str, dataset_ids: list[int],
                  dashboard_id: int) -> dict[str, int]:
        if not password:
            raise ValueError("SUPERSET_CLINIC_PASSWORD is required for clinic accounts")
        viewer = self.ensure_role(VIEWER_ROLE, [self.permission(*pair) for pair in VIEWER_PERMISSIONS])
        access = [self.dataset_access(dataset_id) for dataset_id in dataset_ids]
        roles = {}
        for clinic_id in sorted({account.clinic_id for account in accounts}):
            role = self.ensure_role(f"{CLINIC_ROLE_PREFIX}{clinic_id}", access)
            self.ensure_rls(f"{RLS_PREFIX}{clinic_id}", role, dataset_ids, clinic_clause(clinic_id))
            roles[clinic_id] = role
        for account in accounts:
            self.ensure_user(account.username, password, [viewer, roles[account.clinic_id]])
        self._client.request("PUT", f"/api/v1/dashboard/{dashboard_id}", {"roles": sorted(roles.values())})
        return roles

    def permission(self, name: str, view: str) -> int:
        if self._permissions is None:
            self._permissions = self._load_permissions()
        try:
            return self._permissions[(name, view)]
        except KeyError:
            raise ValueError(f"Superset has no permission {name} on {view}") from None

    def dataset_access(self, dataset_id: int) -> int:
        self._permissions = self._load_permissions()
        suffix = f"(id:{dataset_id})"
        matches = [pid for (name, view), pid in self._permissions.items()
                   if name == "datasource_access" and view.endswith(suffix)]
        if len(matches) != 1:
            raise ValueError(f"Expected one datasource_access permission for dataset {dataset_id}")
        return matches[0]

    def ensure_role(self, name: str, permission_ids: list[int]) -> int:
        role = self._find("security/roles", "name", name)
        if role is None:
            role = int(self._client.request("POST", "/api/v1/security/roles/", {"name": name})["id"])
        self._client.request("POST", f"/api/v1/security/roles/{role}/permissions",
                             {"permission_view_menu_ids": sorted(set(permission_ids))})
        return role

    def ensure_user(self, username: str, password: str, role_ids: list[int]) -> int:
        payload = {
            "username": username,
            "first_name": username,
            "last_name": "MediCitas",
            "email": f"{username}@medicitas.local",
            "active": True,
            "password": password,
            "roles": role_ids,
        }
        user = self._find("security/users", "username", username)
        if user is None:
            return int(self._client.request("POST", "/api/v1/security/users/", payload)["id"])
        self._client.request("PUT", f"/api/v1/security/users/{user}", payload)
        return user

    def ensure_rls(self, name: str, role_id: int, dataset_ids: list[int], clause: str) -> int:
        payload = {
            "name": name,
            "filter_type": "Regular",
            "tables": dataset_ids,
            "roles": [role_id],
            "group_key": "clinic_id",
            "clause": clause,
            "description": "Clinic accounts only see rows of their own clinic.",
        }
        rule = self._find("rowlevelsecurity", "name", name)
        if rule is None:
            return int(self._client.request("POST", "/api/v1/rowlevelsecurity/", payload)["id"])
        self._client.request("PUT", f"/api/v1/rowlevelsecurity/{rule}", payload)
        return rule

    def _find(self, resource: str, column: str, value: str) -> int | None:
        rows = self._client.request("GET", f"/api/v1/{resource}/?q={_filter(column, value)}").get("result", [])
        exact = [row for row in rows if row.get(column) == value]
        if len(exact) > 1:
            raise ValueError(f"Multiple {resource} entries named {value!r}")
        return int(exact[0]["id"]) if exact else None

    def _load_permissions(self) -> dict[tuple[str, str], int]:
        permissions = {}
        page = 0
        while True:
            query = quote(json.dumps({"page": page, "page_size": 100}))
            rows = self._client.request("GET", f"/api/v1/security/permissions-resources/?q={query}").get("result", [])
            for row in rows:
                permissions[(row["permission"]["name"], row["view_menu"]["name"])] = int(row["id"])
            if len(rows) < 100:
                return permissions
            page += 1


def accounts_from_env() -> tuple[list[ClinicAccount], str]:
    return parse_accounts(os.environ.get("SUPERSET_CLINIC_ACCOUNTS", "")), os.environ.get("SUPERSET_CLINIC_PASSWORD", "")
