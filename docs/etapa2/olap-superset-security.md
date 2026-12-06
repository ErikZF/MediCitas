# Superset: clinic accounts, RLS and automatic setup (E2-9, E2-10, E2-11, CA7)

**English** · [Español](olap-superset-security.es.md)

`docker compose --profile olap up --build -d` leaves Superset ready without console clicks: the
Spark connection, the KPI dashboard, the clinic roles, the RLS rules and the test accounts.
Code: `olap/superset/provision.py`, `provision_kpi_dashboard.py`, `provision_security.py` and
`verify_isolation.py`.

## Startup order

| Service | What it does | When |
| --- | --- | --- |
| `warehouse-init` | Applies `olap/warehouse/schema.sql` with Spark (`init_warehouse.py`), so the tables and views exist before the first DAG run | Once per `up`; repeatable |
| `superset` | `db upgrade`, admin account, `superset init` and the web server | Always |
| `superset-init` | `provision.py`: connection, five datasets, five charts, published dashboard, roles, RLS rules and clinic accounts | Once per `up`, after `superset` is healthy |

To apply the setup again, for example after changing the accounts:

```bash
docker compose --profile olap run --rm superset-init
```

## Accounts and roles

The accounts come from `.env`, never from git:

- `SUPERSET_CLINIC_ACCOUNTS`: `user:clinic_id` pairs separated by commas. The example uses two seed
  clinics.
- `SUPERSET_CLINIC_PASSWORD`: password of those test accounts.

Each account gets two roles:

| Role | Grants |
| --- | --- |
| `MediCitas Clinic Viewer` | Read dashboards and charts, keep filter state, read its own profile. No SQL Lab, Explore, connections, dataset or RLS editing, exports or new charts. |
| `MediCitas clinic <clinic_id>` | `datasource_access` to the five KPI datasets only, and the KPI dashboard (`DASHBOARD_RBAC`). |

Each clinic role has one RLS rule, `clinic_id = '<uuid>'`, on the five datasets. The clinic id is
validated as a UUID before it is written into the clause. The `admin` account is the evaluator's.

## Why isolation holds

- **A dashboard filter is not authorization.** Superset adds the RLS clause to every query of the
  dataset and combines it with `AND`. An `OR 1 = 1` sent as a filter stays inside its own parentheses.
- **No subqueries.** `ALLOW_ADHOC_SUBQUERY` is off, so a custom SQL metric cannot read another table.
- **No base tables.** `fact_appointment` and `v_appointment_detail` are not granted datasets.
- **Every exposed dataset has RLS.** `wh.v_last_successful_load` now returns one row per clinic with
  the same time, so it also has `clinic_id`.
- **No route to the OLTP.** Superset is only on `olap_net`. The warehouse volume and the metastore
  are not published to users.

## Cache and freshness

- The data cache is `NullCache`, and charts and datasets use `cache_timeout = -1`. Each view queries
  Spark Thrift Server, so a publication is visible on the next load and there is nothing to invalidate.
- During a publication or a recovery, the gate view makes the queries fail with
  `Warehouse publication ... in progress` instead of returning partial results
  ([publication](olap-publication.md)).
- The cache key includes the RLS clause. If a cache is enabled later, one clinic's response cannot
  be served to another. `verify_isolation.py` checks that the keys differ.
- Cost: every view is a Spark query. That is acceptable for this volume.

## CA7 check

After a DAG run that loaded at least two clinics:

```bash
docker compose --profile olap run --rm --entrypoint python superset-init /app/superset_bootstrap/verify_isolation.py
```

It signs in with each clinic account and prints a JSON report; any failure exits with code 1.

| Attempt with a clinic account | Expected |
| --- | --- |
| Query each of the five datasets | Only its own clinic |
| Filter `clinic_id IN (<other clinics>)` | No rows |
| `WHERE ... OR 1 = 1` | Only its own clinic |
| Same query as the admin | Different cache key |
| Metric with a subquery on `fact_appointment` | Rejected (400) |
| Ungranted dataset, other dashboard | Denied |
| SQL Lab, connections, dataset editing, RLS rules, roles, new chart, dashboard editing | Denied (403) |

Local run against Superset 6.1.0 with the same views in PostgreSQL: 67 of 67 checks pass, and after
deleting one clinic's RLS rule 20 checks fail.

## Limits

- Accounts are local Superset users, not Keycloak users, as Stage 2 allows.
- The test accounts share one password.
- A new clinic needs an entry in `SUPERSET_CLINIC_ACCOUNTS` and another `superset-init` run.
