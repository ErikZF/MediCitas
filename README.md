# MediCitas

**English** · [Español](README.es.md)

[![CI](https://github.com/ErikZF/MediCitas/actions/workflows/ci.yml/badge.svg)](https://github.com/ErikZF/MediCitas/actions/workflows/ci.yml)

Multi-tenant SaaS platform for medical appointments (semester project: Stage 1 · OLTP and Stage 2 · OLAP), built as Node.js + TypeScript microservices.

## Architecture

```mermaid
flowchart LR
    client(["API client"]) ===>|"HTTP + Bearer JWT"| gw(["edge-gateway :3000"])
    client -.->|"JWT"| kc("Keycloak :8080")

    subgraph oltp["Stage 1 · OLTP (private_net)"]
        clinics("clinics-service") --> cdb[("clinics_db · PG 18")]
        users("users-service") --> udb[("users_db · PG 18")]
        appt("appointments-service")
        subgraph appt_data["Appointments data & cache"]
            direction LR
            adb[("appointments_db · PG 18")]
            redis[("Redis :6379")]
        end
        appt --> adb
        appt --> redis
        audit("audit-service + relay") --> ldb[("logs_db · PG 18")]
    end

    gw --> clinics
    gw --> users
    gw ==> appt
    gw --> audit

    subgraph olap["Stage 2 · OLAP (olap_net)"]
        airflow[["Airflow 3.4 + PySpark 3.5.10<br/>:8081"]]

        subgraph vol["Shared volume · /data/medicitas"]
            raw[("Raw zone<br/>Parquet + manifest")]
            wh[("Warehouse<br/>Parquet · scheduled_month")]
        end

        subgraph cat["Catalog & metadata"]
            hms("Hive Metastore 3.1.3")
            meta[("db_olap_meta · PG 16")]
        end

        thrift("Spark Thrift Server :10000")
        superset("Superset 6.1.0 :8088")
        viewer(["Clinic account · RLS"])

        airflow <-->|"extract & read"| raw
        airflow ==>|"publish"| wh
        airflow -.->|"register"| hms
        airflow -.->|"checkpoints"| meta
        wh ==> thrift
        hms -.-> thrift
        hms -.-> meta
        thrift ==>|"Spark SQL"| superset
        meta -.-> superset
        superset ==> viewer
    end

    cdb ==>|"olap_reader · read-only"| airflow
    udb ==>|"olap_reader · read-only"| airflow
    adb ==>|"olap_reader · read-only"| airflow

    classDef actor fill:#f1f5f9,stroke:#475569,stroke-width:1.5px,color:#0f172a
    classDef auth fill:#ede9fe,stroke:#6d28d9,stroke-width:1.5px,color:#1e1b4b
    classDef gateway fill:#dbeafe,stroke:#1d4ed8,stroke-width:1.5px,color:#1e3a8a
    classDef svc fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#0f172a
    classDef db fill:#dcfce7,stroke:#15803d,stroke-width:1.5px,color:#052e16
    classDef cache fill:#ffedd5,stroke:#c2410c,stroke-width:1.5px,color:#431407
    classDef auditdb fill:#fae8ff,stroke:#a21caf,stroke-width:1.5px,color:#4a044e
    classDef etl fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#042f2e
    classDef storage fill:#fef3c7,stroke:#b45309,stroke-width:1.5px,color:#451a03
    classDef bi fill:#e0e7ff,stroke:#4338ca,stroke-width:1.5px,color:#1e1b4b

    class client,viewer actor
    class kc auth
    class gw gateway
    class clinics,users,appt,audit svc
    class cdb,udb,adb,meta db
    class redis cache
    class ldb auditdb
    class airflow,hms,thrift etl
    class raw,wh storage
    class superset bi
```

Detailed breakdowns: [Stage 1 · OLTP architecture](docs/etapa1/oltp-architecture.md) · [Stage 2 · OLAP architecture](docs/etapa2/olap-architecture.md).

## Layout

```
services/
  edge-gateway/          single public entry; forwards each path to its service
  clinics-service/       clinics, specialties and services       → clinics_db
  users-service/         users, professionals and patients       → users_db
  appointments-service/  schedules, appointments, clinical notes → appointments_db
  audit-service/         append-only audit log                   → logs_db
  Dockerfile             image for any service (--build-arg SERVICE=...)
packages/                shared libraries the services import by name,
                         for example @medicitas/http, @medicitas/auth and @medicitas/db
database/                schema of each database
deploy/                  Kubernetes (Kustomize + Kind) manifests and deploy scripts
keycloak/                versioned realm
olap/                    Stage 2: Airflow DAGs, Spark jobs, warehouse schema, Superset setup, experiments
docs/                    documentation
postman/                 demo collection and safe environment template
requests/                REST Client walkthrough and local environment example
```

It is an npm workspace: a single `npm install` at the root installs everything.

## Commands

```bash
npm install
npm run build        # shared packages, then services
npm run typecheck
npm test             # unit tests; integration tests skip without a database
npm run test:all     # workspace suites and Compose E2E (needs Docker; see limits)
npm run dev -w services/edge-gateway
```

Host commands require Node.js **>=22.18** and npm. Run `npm run build:packages`
before starting a service in development. Each service loads the root `.env`;
the gateway command starts only the gateway, not the other services.

## Local startup

Install Docker Engine/Desktop with Compose v2 (Linux containers). From the repository
root, copy `.env.example` to `.env` **only if `.env` does not already exist**
(`Copy-Item .env.example .env` in PowerShell, `cp .env.example .env` in Bash).
Keep credentials in that ignored local file. Review the database and Keycloak
credentials, `KEYCLOAK_TEST_PASSWORD`, `KEYCLOAK_USER_ADMIN_SECRET` and Redis
password/`REDIS_URL` together. Keep the service-name hosts and internal URLs for
Compose; `KEYCLOAK_ISSUER` must match the URL used to obtain tokens on the host.

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps -a
docker compose logs --tail=50 keycloak-seed
curl http://localhost:3000/health
```

The default host port is `API_PORT=3000`; PowerShell can also use
`Invoke-RestMethod http://localhost:3000/health`. Expected: `{"status":"ok"}`.
Compose starts four PostgreSQL **18** databases, Keycloak, its one-shot user seed,
Redis and all five HTTP services. SQL schema/seeds run only on **empty database
volumes**; existing volumes are preserved and are not migrated automatically.
The seed job should exit with code 0; it does not remain running. Use
`docker compose logs --tail=50 <service>` to investigate startup failures.

Only the gateway publishes an HTTP application port by default. Keycloak is on
8080; PostgreSQL appointments/users/logs/clinics are on 5433/5434/5435/5436, and
Redis is on 6379. These mappings are not restricted to loopback in Compose; use
this development setup on a trusted machine. `private_net` is internal; only
Keycloak and the gateway also join `public_net`. The gateway forwards domain routes to the
service that owns it, Authorization included, so the whole API is at
`http://localhost:3000` (for example `GET /availability?...`, `POST /appointments`,
`GET /audit/logs`). Every service still verifies the token itself. An unreachable upstream produces 502
`upstream_unavailable`; a 15-second socket timeout produces 504 `upstream_timeout`,
and a missing upstream URL produces 503 `upstream_not_configured`. The gateway
forwards tokens; domain services authenticate them. Check a private service inside Compose:

```bash
docker compose exec clinics-service node -e "fetch('http://127.0.0.1:' + process.env.API_INTERNAL_PORT + '/health').then(r => r.json()).then(console.log)"
```

To call a service directly from the host instead (optional), create an ignored `.env.compose-demo.yaml` locally:

```yaml
services:
  clinics-service:
    ports: ["127.0.0.1:3001:3000"]
    networks: [private_net, public_net]
  users-service:
    ports: ["127.0.0.1:3002:3000"]
    networks: [private_net, public_net]
  appointments-service:
    ports: ["127.0.0.1:3003:3000"]
    networks: [private_net, public_net]
  audit-service:
    ports: ["127.0.0.1:3004:3000"]
    networks: [private_net, public_net]
```

```bash
docker compose -f docker-compose.yml -f .env.compose-demo.yaml up -d --build
```

These mappings assume `API_INTERNAL_PORT=3000` and free host ports. Use the same
`-f` options with subsequent Compose commands. Direct host URLs are then
`http://localhost:3001` through `http://localhost:3004`, respectively; internal
service URLs stay unchanged. The override keeps `private_net` for service-to-service
traffic and adds `public_net` because `private_net` is internal; port mappings alone
are insufficient for host access. `/health` is a liveness response, not a database,
identity or cache readiness test. Authenticated domain calls need fresh Keycloak
tokens with matching clinic/role claims; see the [API contract](docs/etapa1/api.md).
Stop the stack with `docker compose stop` (with the same `-f` options if used).

`npm test` can skip integrations when PostgreSQL, Redis or Keycloak configuration
is absent. See [test requirements and CI coverage](docs/ci-cd.md) and the
[Postman walkthrough](postman/README.md) for demo prerequisites.

## Tests

```bash
npm run test:all
```

The runner starts disposable PostgreSQL 18 and Redis for workspace suites, then
runs the Compose end-to-end walkthrough. Prepare `.env` as above and install npm
dependencies first. Stage 2 rebuilds and changes the demo stack; it preserves
existing database volumes. The temporary-realm Keycloak tests still need separate
configuration and can skip. Default stage-1 cleanup removes its test containers
and volumes. Options, recorded results and limits: [test report](docs/etapa1/test-report.md).

## Stage 2 · OLAP

An analytical layer next to the services: Airflow extracts committed changes from the three OLTP
databases in batches, PySpark builds a star schema in Parquet, Hive Metastore keeps the catalog and
Superset shows the indicators through Spark Thrift Server, with one RLS rule per clinic. See the
[architecture](docs/etapa2/olap-architecture.md).

```bash
docker compose --profile olap up --build -d
docker compose --profile olap ps -a        # warehouse-init and superset-init exit with code 0
docker compose exec airflow airflow dags unpause medicitas_olap_pipeline
docker compose exec airflow airflow dags test medicitas_olap_pipeline
```

The first command also creates the warehouse schema, the Superset connection, the dashboard, the
clinic roles, the RLS rules and the clinic accounts listed in `SUPERSET_CLINIC_ACCOUNTS`. Airflow is
on <http://localhost:8081> and Superset on <http://localhost:8088>. Spark Thrift Server listens on
10000 and the Spark UI on 4040.

Airflow creates the DAG paused. `dags unpause` turns on the scheduled load every 15 minutes (runs
named `scheduled__...`); `dags test` starts one manual run right away. Check the state with
`docker compose exec airflow airflow dags list`.

Local sign-in:

- **Superset:** the administrator is `SUPERSET_ADMIN_USERNAME` / `SUPERSET_ADMIN_PASSWORD`, and the clinic
  accounts are the users in `SUPERSET_CLINIC_ACCOUNTS` with `SUPERSET_CLINIC_PASSWORD`, all from `.env`.
  After changing the clinic accounts, run `docker compose --profile olap run --rm superset-init`.
- **Airflow:** user `admin`. Airflow `standalone` generates the password when the container is created:
  `docker compose exec airflow cat /opt/airflow/simple_auth_manager_passwords.json.generated`.

| Component | Version |
| --- | --- |
| PostgreSQL (OLTP / OLAP metadata) | 18 / 16 |
| Spark and PySpark | 3.5.10 |
| Hive Metastore | 3.1.3 |
| Airflow | 3.4.0 (Python 3.11) |
| Superset | 6.1.0 |

Measured with `docker stats --no-stream` on the team machine (15.49 GiB available to Docker), idle
after a DAG run and the test suites:

| Container | Memory | CPU |
| --- | ---: | ---: |
| `airflow` (Airflow + local PySpark) | 1.18 GiB | 5.9% |
| `spark-thrift-server` | 1.02 GiB | 0.2% |
| `hive-metastore` | 346 MiB | 0.1% |
| `superset` | 235 MiB | 0.0% |
| `db_olap_meta` | 180 MiB | 4.8% |
| OLAP stack total | 2.94 GiB | |
| Whole stack, Stage 1 included (16 containers) | 3.92 GiB | |

```bash
cd olap/spark && pip install -r requirements-dev.txt && python -m pytest   # PySpark suite
npm run test:all                                                           # Stage 1 regression, versioning, ETL account
docker compose --profile olap run --rm --entrypoint python superset-init /app/superset_bootstrap/verify_isolation.py
docker compose --profile olap down        # stop and keep the volumes; add -v to delete them
```

Status and evidence: [progress](docs/etapa2/progress.md) and the [requirement–test matrix](docs/etapa2/pruebas.md).

## Documentation

| Topic | English | Español |
| --- | --- | --- |
| Stage 1 architecture (OLTP) | [docs/etapa1/oltp-architecture.md](docs/etapa1/oltp-architecture.md) | [docs/etapa1/oltp-architecture.es.md](docs/etapa1/oltp-architecture.es.md) |
| API contract | [docs/etapa1/api.md](docs/etapa1/api.md) | [docs/etapa1/api.es.md](docs/etapa1/api.es.md) |
| Postman demo | [postman/README.md](postman/README.md) | [postman/README.es.md](postman/README.es.md) |
| Databases and RLS | [docs/etapa1/database.md](docs/etapa1/database.md) | [docs/etapa1/database.es.md](docs/etapa1/database.es.md) |
| Data dictionary | [docs/etapa1/data-dictionary.md](docs/etapa1/data-dictionary.md) | [docs/etapa1/data-dictionary.es.md](docs/etapa1/data-dictionary.es.md) |
| Normalization to 3NF | [docs/etapa1/normalization.md](docs/etapa1/normalization.md) | [docs/etapa1/normalization.es.md](docs/etapa1/normalization.es.md) |
| Multi-tenancy architecture | [docs/etapa1/multitenancy.md](docs/etapa1/multitenancy.md) | [docs/etapa1/multitenancy.es.md](docs/etapa1/multitenancy.es.md) |
| Multi-tenancy comparison | [docs/etapa1/database-comparison.md](docs/etapa1/database-comparison.md) | [docs/etapa1/database-comparison.es.md](docs/etapa1/database-comparison.es.md) |
| RLS against the discriminator column, measured | [docs/etapa1/rls-comparison.md](docs/etapa1/rls-comparison.md) | [docs/etapa1/rls-comparison.es.md](docs/etapa1/rls-comparison.es.md) |
| Identity with Keycloak | [docs/etapa1/keycloak.md](docs/etapa1/keycloak.md) | [docs/etapa1/keycloak.es.md](docs/etapa1/keycloak.es.md) |
| Demo seed data | [docs/etapa1/seed-data.md](docs/etapa1/seed-data.md) | [docs/etapa1/seed-data.es.md](docs/etapa1/seed-data.es.md) |
| Concurrency: the last slot | [docs/etapa1/concurrency.md](docs/etapa1/concurrency.md) | [docs/etapa1/concurrency.es.md](docs/etapa1/concurrency.es.md) |
| Availability cache | [docs/etapa1/cache.md](docs/etapa1/cache.md) | [docs/etapa1/cache.es.md](docs/etapa1/cache.es.md) |
| Indexes and their plans | [docs/etapa1/indexes.md](docs/etapa1/indexes.md) | [docs/etapa1/indexes.es.md](docs/etapa1/indexes.es.md) |
| Test report | [docs/etapa1/test-report.md](docs/etapa1/test-report.md) | [docs/etapa1/test-report.es.md](docs/etapa1/test-report.es.md) |
| CI/CD | [docs/ci-cd.md](docs/ci-cd.md) | [docs/ci-cd.es.md](docs/ci-cd.es.md) |
| Stage 2 architecture | [docs/etapa2/olap-architecture.md](docs/etapa2/olap-architecture.md) | [docs/etapa2/olap-architecture.es.md](docs/etapa2/olap-architecture.es.md) |
| Batch extraction and ETL account (Stage 2) | [docs/etapa2/olap-extraction.md](docs/etapa2/olap-extraction.md) | [docs/etapa2/olap-extraction.es.md](docs/etapa2/olap-extraction.es.md) |
| Airflow DAGs and run metrics (Stage 2) | [docs/etapa2/olap-airflow-retries-metrics.md](docs/etapa2/olap-airflow-retries-metrics.md) | [docs/etapa2/olap-airflow-retries-metrics.es.md](docs/etapa2/olap-airflow-retries-metrics.es.md) |
| Appointment warehouse (Stage 2) | [docs/etapa2/warehouse.md](docs/etapa2/warehouse.md) | [docs/etapa2/warehouse.es.md](docs/etapa2/warehouse.es.md) |
| Professional history, SCD2 (Stage 2) | [docs/etapa2/olap-professional-scd2.md](docs/etapa2/olap-professional-scd2.md) | [docs/etapa2/olap-professional-scd2.es.md](docs/etapa2/olap-professional-scd2.es.md) |
| Rescheduled appointments (Stage 2) | [docs/etapa2/olap-rescheduled-appointments.md](docs/etapa2/olap-rescheduled-appointments.md) | [docs/etapa2/olap-rescheduled-appointments.es.md](docs/etapa2/olap-rescheduled-appointments.es.md) |
| Indicators and dashboard (Stage 2) | [docs/etapa2/indicadores.md](docs/etapa2/indicadores.md) | [docs/etapa2/indicadores.es.md](docs/etapa2/indicadores.es.md) |
| Control dataset (Stage 2) | [docs/etapa2/olap-control-dataset.md](docs/etapa2/olap-control-dataset.md) | [docs/etapa2/olap-control-dataset.es.md](docs/etapa2/olap-control-dataset.es.md) |
| First DAG and chart (Stage 2) | [docs/etapa2/olap-first-dag-superset.md](docs/etapa2/olap-first-dag-superset.md) | [docs/etapa2/olap-first-dag-superset.es.md](docs/etapa2/olap-first-dag-superset.es.md) |
| Appointment quarantine (Stage 2) | [docs/etapa2/olap-quarantine.md](docs/etapa2/olap-quarantine.md) | [docs/etapa2/olap-quarantine.es.md](docs/etapa2/olap-quarantine.es.md) |
| Partition publication (Stage 2) | [docs/etapa2/olap-publication.md](docs/etapa2/olap-publication.md) | [docs/etapa2/olap-publication.es.md](docs/etapa2/olap-publication.es.md) |
| Measured optimization (Stage 2) | [docs/etapa2/olap-performance.md](docs/etapa2/olap-performance.md) | [docs/etapa2/olap-performance.es.md](docs/etapa2/olap-performance.es.md) |
| Superset clinic accounts and RLS (Stage 2) | [docs/etapa2/olap-superset-security.md](docs/etapa2/olap-superset-security.md) | [docs/etapa2/olap-superset-security.es.md](docs/etapa2/olap-superset-security.es.md) |
| Kubernetes deployment | [deploy/README.md](deploy/README.md) | [deploy/README.es.md](deploy/README.es.md) |
| Data layer `@medicitas/db` | [packages/db/README.md](packages/db/README.md) | [packages/db/README.es.md](packages/db/README.es.md) |

Maintained guides have English and Spanish versions linked at the top. Update
both together. The historical [index-plan capture](docs/etapa1/indexes-plans.md) is kept
in its original language. The deployment guide covers an optional local setup;
Compose remains the Stage 1 startup path.

## AI usage declaration

We used artificial intelligence to implement a substantial part of the MediCitas
code and to create tests. The submission combines code we wrote ourselves with
code generated by AI from our instructions.

The three of us planned the project and worked on its design together, taking
our consultation with the professor as a starting point. Following that discussion,
we decided to use a microservices architecture and researched how to implement it.
From there, we worked out which technologies to use, how to approach each problem
and which good practices to follow. Those decisions guided our requests to AI:
we specified what it should implement, which technologies to use and the conditions
the implementation had to meet.

We also used AI to speed up writing tests, given the amount of work they required.
We specified the types of tests, the cases we wanted to cover, the expected
behavior and the tools to use. With those instructions, AI helped us produce
the test code.
We also used AI to refine the wording of the documentation, organize the
explanations and give them a clearer, more presentable format. It helped us polish
the text and keep a consistent style across the guides, making the work easier
to read and consult. We also used AI to translate the documentation between
Spanish and English.

We reviewed the generated code to check that it made sense, followed the agreed
design and addressed the problem. We believe AI can speed up much of the
implementation when the team understands what it wants to build and guides that
work. We remain responsible for the decisions, the review and the final content
of this submission.

In Stage 2 we used Claude (Anthropic) as a coding agent inside our repository. It
implemented, on separate branches, the OLTP versioning and batch extraction, the
quarantine, the partition publication and its recovery, the hardening of the ETL
account, the Superset roles, RLS rules and isolation check, the performance
experiment, and drafts and translations of the Stage 2 guides. We set the scope of
each task and the rules it had to follow (no patient data in the analytical layer,
least privilege, repeatable pipelines, secrets outside git). Before merging each
branch we reviewed the change and ran `npm run test:all`, the PySpark suite and the
DAG on our own stack.
