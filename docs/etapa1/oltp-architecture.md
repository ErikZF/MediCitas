# Stage 1 architecture: operations and booking

**English** · [Español](oltp-architecture.es.md)

MediCitas is an API for managing clinics, patients, professionals and appointments. Stage 1
handles daily operations: checking availability, booking, rescheduling, recording attendance
and protecting each clinic's information.

This guide describes the code and configuration at [`etapa1-entrega`](https://github.com/ErikZF/MediCitas/tree/64fb1508c676684375e105d4c399372762a08a1b),
commit `64fb1508c676684375e105d4c399372762a08a1b` (PR #51). Later analytical additions
are covered in the [Stage 2 architecture](../etapa2/olap-architecture.md).

## Components and responsibilities

The five HTTP services use Node.js 22, TypeScript and Express. They share packages for
authentication, data access with Drizzle and HTTP utilities.

```mermaid
flowchart LR
    subgraph Entry["Entry & Identity"]
        direction TB
        client(["API Client"])
        kc("Keycloak 26<br/>(OIDC)")
        gateway(["edge-gateway"])
        client -.->|"obtain token"| kc
        client ===>|"HTTPS + JWT"| gateway
    end

    subgraph private["private_net · Stage 1 (OLTP)"]
        direction LR
        subgraph Services["Microservices"]
            direction TB
            clinics("clinics-service")
            users("users-service")
            appointments("appointments-service")
            audit("audit-service")
        end

        subgraph Stores["Data Stores"]
            direction TB
            cdb[("clinics_db")]
            udb[("users_db")]
            adb[("appointments_db")]
            redis[("Redis Cache")]
            ldb[("logs_db")]
        end

        clinics --> cdb
        users --> udb
        appointments ==> adb
        appointments --> redis
        audit --> ldb

        users <-->|"clinic checks"| clinics
        appointments -->|"patient & staff checks"| users
        appointments -->|"service checks"| clinics

        udb -.->|"audit outbox"| audit
        adb -.->|"audit outbox"| audit
    end

    gateway --> clinics
    gateway --> users
    gateway ==> appointments
    gateway --> audit
    users -.->|"user provisioning"| kc

    linkStyle default stroke:#3b82f6,stroke-width:2px

    style Entry fill:none,stroke:#94a3b8,stroke-width:1.5px
    style private fill:none,stroke:#64748b,stroke-width:1.5px
    style Services fill:none,stroke:#93c5fd,stroke-width:1px
    style Stores fill:none,stroke:#86efac,stroke-width:1px

    classDef actor fill:#f1f5f9,stroke:#475569,stroke-width:1.5px,color:#0f172a
    classDef auth fill:#ede9fe,stroke:#6d28d9,stroke-width:1.5px,color:#1e1b4b
    classDef gateway fill:#dbeafe,stroke:#1d4ed8,stroke-width:1.5px,color:#1e3a8a
    classDef svc fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#0f172a
    classDef db fill:#dcfce7,stroke:#15803d,stroke-width:1.5px,color:#052e16
    classDef cache fill:#ffedd5,stroke:#c2410c,stroke-width:1.5px,color:#431407
    classDef auditdb fill:#fae8ff,stroke:#a21caf,stroke-width:1.5px,color:#4a044e

    class client actor
    class kc auth
    class gateway gateway
    class clinics,users,appointments,audit svc
    class cdb,udb,adb db
    class redis cache
    class ldb auditdb
```

Each domain service verifies the JWT using Keycloak's public keys. The gateway preserves
`Authorization` and routes requests; authorization happens inside the receiving service.
The diagram groups the domain services; the gateway and Keycloak also connect to
`private_net`, as well as `public_net`.

| Service | Responsibility | Own database (PostgreSQL 18) |
| --- | --- | --- |
| `edge-gateway` | Single API entry point and route proxy | None |
| `clinics-service` | Clinics, time zone, specialties and health services with their duration | `clinics_db` |
| `users-service` | Application users linked to Keycloak, roles, professionals and patients per clinic | `users_db` |
| `appointments-service` | Professional-service associations, working hours, blocks, availability, appointments, clinical notes, agenda and history queries | `appointments_db` |
| `audit-service` | Delivery of sensitive-access events to the log and queries by the clinic administrator | `logs_db` |

Services query other domains over HTTP; databases use UUID references without cross-database
foreign keys. These checks do not form a distributed transaction. The infrastructure
exception is the audit relay: it reads and marks events in the appointments and users
`outbox` tables as `medicitas_relay`, without querying their business tables.

## What happens when booking

1. Reception obtains a Keycloak token and sends `POST /appointments` through the gateway.
   `appointments-service` verifies identity, clinic and permission.
2. It checks the health service and the patient's clinic membership over HTTP.
   Duration comes from the catalog; schedules use the clinic's time zone.
3. It opens a transaction with the user's context, takes agenda locks and checks working
   hours, blocks and the professional's service association. It stores instants as
   `TIMESTAMPTZ` and keeps the duration used at booking time.
4. PostgreSQL prevents overlapping `booked` appointments for professionals and patients
   through `EXCLUDE` constraints. If two receptionists compete for the same slot, one
   booking returns `201` and the other `409`. The final guarantee lives in the database.
5. With caching enabled, the transaction also writes `AgendaChanged` to `outbox`.
   After commit, it invalidates the affected Redis availability before responding.

Rescheduling changes the original appointment to `rescheduled` and creates its replacement
in one transaction. If the new slot is occupied, everything rolls back. From `booked`, an
appointment can also become `cancelled`, `attended` or `no_show`; the service and a trigger
reject invalid transitions. See [concurrency](concurrency.md) and the [API](api.md).

## Isolation and sensitive information

Clinics share tables with `clinic_id` and PostgreSQL RLS policies. `@medicitas/auth`
builds context from verified claims; `@medicitas/db` installs it only for the transaction
and uses `SET LOCAL ROLE` to select `db_admin`, `db_receptionist` or `db_professional`.
Platform administrators do not belong to a clinic and cannot access patients, appointments
or notes. Details: [databases and RLS](database.md).

Only the responsible professional can read or write a clinical note; creating one requires
an attended appointment. Every successful note read or write and patient contact writes
produce `AuditRecorded` in the same transaction. The relay copies these events to `logs_db`
using the event identifier to prevent duplicates on retry. The log blocks `UPDATE`,
`DELETE` and `TRUNCATE`; it records actor, resource and time without copying note content
or contact values.

## Cache and event delivery

Redis stores free windows by clinic, professional and day. Versioned keys and invalidation
after commit prevent reuse of entries from before a successful invalidation. If Redis
fails, queries fall back to PostgreSQL. A relay inside `appointments-service` retries
pending `AgendaChanged` events; both relays poll `outbox` tables without a message broker.

Delivery is asynchronous: audit events may be delayed and, if invalidation fails, other
processes may read stale availability until recovery. Booking validates against PostgreSQL
again. Details and limits are in the [cache guide](cache.md).

## Where to look and how to run it

| Path | What to review |
| --- | --- |
| [`services/`](../../services) | `server.ts` wires dependencies; `app.ts` and `modules/` define routes and logic; `adapters/` contains HTTP calls |
| [`packages/`](../../packages) | `auth`: JWT and permissions; `db`: transactions, roles and errors; `http`: server, logs and HTTP errors |
| [`database/`](../../database) | `init.sql` schemas, per-database seeds, deterministic generator and incremental updates |
| [`docker-compose.yml`](../../docker-compose.yml), [`.env.example`](../../.env.example) | Services, dependencies, networks, volumes and local configuration |
| [`deploy/`](../../deploy/README.md), [`postman/`](../../postman/README.md) | Optional local Kubernetes deployment and API walkthrough |

Compose is the Stage 1 startup path. With the example values, the gateway publishes `3000`
and Keycloak `8080`; each HTTP service listens on `3000` inside its container. Databases
publish `5433` (appointments), `5434` (users), `5435` (logs) and `5436` (clinics); Redis
publishes `6379`. `private_net` is internal, but these host mappings are not restricted to
loopback. This is a local development configuration.

SQL seeds run only on empty volumes; an existing database needs explicit updates.
`/health` confirms the server responds, without checking databases, Keycloak or Redis.
Follow the [README](../../README.md) to prepare `.env` and start the stack. For verification,
see the [test report](test-report.md): `npm run test:all` prepares disposable databases and
Redis, then runs the Compose walkthrough, which changes demo data. `npm test` may skip
integrations when dependencies are missing.
