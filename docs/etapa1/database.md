# Database Architecture (Microservices)

**English** · [Español](database.es.md)

MediCitas stores its data in four PostgreSQL 18 databases, one per domain service.

See the [data dictionary](data-dictionary.md) for columns, keys and differences
between new and existing databases. The [normalization guide](normalization.md)
explains the steps to 3NF and the redundancies kept in the physical model.

---

## 1. Domain and Table Distribution

```mermaid
flowchart LR
    subgraph ClinicsDB["clinics_db · Port 5436"]
        direction TB
        clinic["<b>clinic</b><br/>PK: clinic_id<br/>UK: identifier"]
        specialty["<b>specialty</b><br/>PK: specialty_id<br/>UK: name"]
        service["<b>service</b><br/>PK: (clinic_id, service_id)<br/>FK: clinic_id, specialty_id"]
        clinic --> service
        specialty --> service
    end

    subgraph UsersDB["users_db · Port 5434"]
        direction TB
        role["<b>role</b><br/>PK: role_code"]
        app_user["<b>app_user</b><br/>PK: app_user_id<br/>FK: role_code<br/>LR: clinic_id"]
        professional["<b>professional</b><br/>PK: (clinic_id, professional_id)<br/>FK: app_user_id"]
        prof_spec["<b>professional_specialty</b><br/>PK: (clinic_id, professional_id, specialty_id)<br/>FK: (clinic_id, professional_id)"]
        prof_hist["<b>professional_history</b><br/>PK: history_id (SCD2)"]
        patient["<b>patient</b><br/>PK: (clinic_id, patient_id)<br/>UK: (clinic_id, identification)"]
        u_outbox["<b>outbox</b><br/>PK: (clinic_id, event_id)"]
        role --> app_user
        app_user --> professional
        professional --> prof_spec
        professional -.-> prof_hist
    end

    subgraph ApptDB["appointments_db · Port 5433"]
        direction TB
        working_hours["<b>working_hours</b><br/>PK: (clinic_id, working_hours_id)<br/>LR: professional_id"]
        schedule_block["<b>schedule_block</b><br/>PK: (clinic_id, schedule_block_id)<br/>LR: professional_id"]
        prof_serv["<b>professional_service</b><br/>PK: (clinic_id, professional_id, service_id)<br/>LR: professional_id, service_id"]
        appointment["<b>appointment</b><br/>PK: (clinic_id, appointment_id)<br/>FK: rescheduled_from_id"]
        clinical_note["<b>clinical_note</b><br/>PK: (clinic_id, clinical_note_id)<br/>FK: (clinic_id, appointment_id)"]
        a_outbox["<b>outbox</b><br/>PK: (clinic_id, event_id)"]
        idempotency["<b>idempotency_keys</b><br/>PK: (clinic_id, key)"]
        appointment --> clinical_note
    end

    subgraph LogsDB["logs_db · Port 5435"]
        direction TB
        audit_log["<b>audit_log</b><br/>PK: (clinic_id, audit_log_id)<br/>LR: clinic_id, app_user_id, patient_id<br/><i>append-only</i>"]
    end

    %% Cross-database logical references (per-table clinic_id -> clinic omitted)
    LogsDB -.->|"app_user_id, patient_id"| UsersDB
    LogsDB -.->|"clinic_id"| ClinicsDB
    ApptDB -.->|"patient_id, professional_id"| UsersDB
    ApptDB -.->|"clinic_id, service_id"| ClinicsDB
    UsersDB -.->|"clinic_id, specialty_id"| ClinicsDB

    linkStyle default stroke:#64748b,stroke-width:2px
    linkStyle 7,8,9,10,11 stroke:#3b82f6,stroke-width:2px,stroke-dasharray:6 4

    style ClinicsDB fill:none,stroke:#16a34a,stroke-width:2px
    style UsersDB fill:none,stroke:#2563eb,stroke-width:2px
    style ApptDB fill:none,stroke:#d97706,stroke-width:2px
    style LogsDB fill:none,stroke:#9333ea,stroke-width:2px

    classDef clinicTbl fill:#dcfce7,stroke:#15803d,stroke-width:1px,color:#052e16
    classDef userTbl fill:#dbeafe,stroke:#1d4ed8,stroke-width:1px,color:#1e3a8a
    classDef apptTbl fill:#fef3c7,stroke:#b45309,stroke-width:1px,color:#78350f
    classDef logTbl fill:#f3e8ff,stroke:#7e22ce,stroke-width:1px,color:#581c87

    class clinic,specialty,service clinicTbl
    class role,app_user,professional,prof_spec,prof_hist,patient,u_outbox userTbl
    class working_hours,schedule_block,prof_serv,appointment,clinical_note,a_outbox,idempotency apptTbl
    class audit_log logTbl
```

Solid lines inside a database are enforced foreign keys (`FK`); dashed lines are logical references (`LR`) checked across services. Each per-database schema diagram in [section 2](#2-database-breakdown) shows the full columns and Crow's Foot cardinalities.

### Entity-relationship diagram

[![MediCitas ER diagram](er-diagram.drawio.png)](er-diagram.drawio.png)

The full physical model: every table of the four databases with its columns, types,
keys and the constraints the engine enforces. The source is
[`er-diagram.drawio`](er-diagram.drawio); open it in [draw.io](https://app.diagrams.net)
(it has an English and a Spanish page) and export each page again as PNG after a change.

- **Solid lines** are foreign keys inside one database.
- **Dashed blue lines** are logical references across databases: there is no foreign
  key between services, so the service that writes the row checks that the id exists
  (see [section 3](#3-referential-integrity-in-microservices)).
- Most tenant tables use composite keys starting with `clinic_id`. Exceptions include
  `clinic` itself and `app_user`, whose clinic is nullable for platform users.
  Global catalogs `role` and `specialty` have their own keys. Clinic references
  are omitted from the picture for readability.

---

## 2. Database Breakdown

### 1. Clinics Database (`clinics_db`)
- **Container:** `postgre_clinics_MediCitas`
- **Default External Port:** `5436` (internal `5432`)
- **Init Script:** `database/clinics/init.sql`
- **Responsibility:** Clinic branches, medical specialties catalog, and healthcare services catalog offered by each clinic.
- **Tables:**
  - `clinic`: Branch or clinic metadata (identifier, name, time zone, active status).
  - `specialty`: Global catalog of medical specialties (Cardiology, Pediatrics, etc.).
  - `service`: Healthcare service catalog per clinic with duration in minutes, associated with a specialty.

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    direction LR
    clinic ||--o{ service : "offers"
    specialty ||--o{ service : "categorizes"

    clinic {
        uuid clinic_id PK "uuidv7()"
        varchar identifier UK "unique"
        varchar name
        text time_zone "IANA"
        boolean is_active
        uuid bootstrap_admin_id "LR -> app_user"
        varchar bootstrap_username
    }
    specialty {
        uuid specialty_id PK "uuidv7()"
        varchar name UK "unique"
    }
    service {
        uuid clinic_id PK,FK
        uuid service_id PK "uuidv7()"
        uuid specialty_id FK
        varchar name UK "per clinic"
        int duration_minutes "> 0"
        boolean is_active
    }
```

### 2. Users Database (`users_db`)
- **Container:** `postgre_users_MediCitas`
- **Default External Port:** `5434` (internal `5432`)
- **Init Script:** `database/users/init.sql`
- **Responsibility:** Identity mapping, domain roles, healthcare professional profiles, and patient registry.
- **Tables:**
  - `role`: System roles (`platform_admin`, `clinic_admin`, `receptionist`, `professional`).
  - `app_user`: Link between Keycloak identity (`keycloak_sub`) and the domain role/clinic.
  - `professional`: Healthcare professional profile (physicians, therapists) linked 1:1 with an application user.
  - `professional_specialty`: Many-to-many (N:M) relationship between professionals and specialties.
  - `professional_history`: SCD Type 2 archive of professional names, active flags, and specialties (`valid_from`, `valid_to`), maintained by triggers for the Stage 2 warehouse ([SCD2](../etapa2/olap-professional-scd2.md)).
  - `patient`: Patient registry per clinic (identification, full name, birth date, contact details).
  - `outbox`: `AuditRecorded` events for patient contact writes; the application can insert and the audit relay can read and mark them published.

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    role ||--o{ app_user : "assigned to"
    app_user ||--o| professional : "profile"
    professional ||--o{ professional_specialty : "holds"
    professional ||..o{ professional_history : "SCD2 archive"
    patient ||..o{ outbox : "AuditRecorded"

    role {
        varchar role_code PK
        varchar description
    }
    app_user {
        uuid app_user_id PK "uuidv7()"
        text keycloak_sub UK
        uuid clinic_id "LR -> clinic (NULL if platform_admin)"
        varchar role_code FK
        boolean is_active
        boolean is_first_admin
    }
    professional {
        uuid clinic_id PK "LR -> clinic"
        uuid professional_id PK "uuidv7()"
        uuid app_user_id FK,UK "unique per clinic"
        varchar full_name
        boolean is_active
    }
    professional_specialty {
        uuid clinic_id PK,FK
        uuid professional_id PK,FK "ON DELETE CASCADE"
        uuid specialty_id PK "LR -> specialty"
    }
    professional_history {
        bigint history_id PK "BIGSERIAL"
        uuid clinic_id "LR -> clinic"
        uuid professional_id "LR -> professional"
        varchar full_name
        boolean is_active
        uuid_array specialty_ids
        timestamptz valid_from
        timestamptz valid_to "NULL if current"
        bigint last_txid
    }
    patient {
        uuid clinic_id PK "LR -> clinic"
        uuid patient_id PK "uuidv7()"
        varchar identification UK "per clinic"
        varchar full_name
        date birth_date
        varchar phone
        varchar email
    }
    outbox {
        uuid clinic_id PK "LR -> clinic"
        uuid event_id PK "uuidv7()"
        uuid aggregate_id "LR -> patient"
        varchar event_type "AuditRecorded"
        jsonb payload
        timestamptz created_at
        timestamptz published_at "NULL while pending"
    }
```

### 3. Appointments Database (`appointments_db`)
- **Container:** `postgre_appointments_MediCitas`
- **Default External Port:** `5433` (internal `5432`)
- **Init Script:** `database/appointments/init.sql`
- **Responsibility:** Appointment scheduling, availability management (weekly working hours and schedule leaves/blocks), and clinical notes.
- **Tables:**
  - `working_hours`: Weekly recurring schedules per professional (prevents internal overlapping via the `btree_gist` extension).
  - `schedule_block`: Vacation or leave intervals per professional.
  - `professional_service`: Mapping of which services each professional is eligible to perform.
  - `appointment`: Booked medical appointments. Features `EXCLUDE USING gist` constraints to prevent concurrent double-booking for both professionals and patients, as well as status transition triggers.
  - `clinical_note`: Highly sensitive medical consultation records (1:1 with attended appointments).
  - `outbox`: Transactional outbox for domain events (`AgendaChanged`, `AuditRecorded`) with a partial index on pending rows (`published_at IS NULL`). App roles can only `INSERT` per clinic; `medicitas_relay` has `SELECT` and `UPDATE` across all clinics.
  - `idempotency_keys`: Schema reserved for per-clinic idempotency responses. The API does not read or write it; `Idempotency-Key` is not implemented.

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    appointment ||--o| clinical_note : "attended note"
    appointment |o--o| appointment : "rescheduled_from"
    clinical_note ||..o{ outbox : "AuditRecorded"

    working_hours {
        uuid clinic_id PK "LR -> clinic"
        uuid working_hours_id PK "uuidv7()"
        uuid professional_id "LR -> professional"
        smallint weekday "0..6 (no overlap)"
        time start_time
        time end_time
    }
    schedule_block {
        uuid clinic_id PK "LR -> clinic"
        uuid schedule_block_id PK "uuidv7()"
        uuid professional_id "LR -> professional"
        timestamptz starts_at
        timestamptz ends_at
        varchar reason
    }
    professional_service {
        uuid clinic_id PK "LR -> clinic"
        uuid professional_id PK "LR -> professional"
        uuid service_id PK "LR -> service"
        uuid specialty_id "LR -> specialty"
    }
    appointment {
        uuid clinic_id PK "LR -> clinic"
        uuid appointment_id PK "uuidv7()"
        uuid professional_id "LR -> professional"
        uuid patient_id "LR -> patient"
        uuid service_id "LR -> service"
        timestamptz starts_at
        timestamptz ends_at
        int duration_minutes "1..1440"
        varchar status "booked|attended|no_show|cancelled|rescheduled"
        varchar cancel_reason
        uuid cancelled_by "LR -> app_user"
        uuid rescheduled_from_id FK,UK "self FK per clinic"
        uuid created_by "LR -> app_user"
        timestamptz created_at
        timestamptz status_changed_at
        uuid status_changed_by "LR -> app_user"
        timestamptz updated_at
        bigint version
        bigint change_seq
    }
    clinical_note {
        uuid clinic_id PK,FK
        uuid clinical_note_id PK "uuidv7()"
        uuid appointment_id FK,UK "1:1 per clinic"
        uuid professional_id "LR -> professional"
        varchar appointment_status "CHECK = attended"
        text content
        timestamptz created_at
        timestamptz updated_at
    }
    outbox {
        uuid clinic_id PK "LR -> clinic"
        uuid event_id PK "uuidv7()"
        uuid aggregate_id "note or professional"
        varchar event_type "AgendaChanged|AuditRecorded"
        jsonb payload
        timestamptz created_at
        timestamptz published_at "NULL while pending"
    }
    idempotency_keys {
        uuid clinic_id PK "LR -> clinic"
        varchar key PK
        varchar request_hash
        smallint response_status
        jsonb response_body
        timestamptz created_at
        timestamptz expires_at
    }
```

### 4. Logs Database (`logs_db`)
- **Container:** `postgre_logs_MediCitas`
- **Default External Port:** `5435` (internal `5432`)
- **Init Script:** `database/logs/init.sql`
- **Responsibility:** Traceability and auditing of access and changes to sensitive records (clinical notes and patient contact information).
- **Tables:**
  - `audit_log`: Immutable append-only audit trail (protected at the database engine level against `UPDATE`, `DELETE`, and `TRUNCATE`).

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    direction LR
    audit_log {
        uuid clinic_id PK "LR -> clinic"
        uuid audit_log_id PK "uuidv7()"
        uuid app_user_id "LR -> app_user"
        uuid patient_id "LR -> patient"
        varchar action "read|create|update"
        varchar resource "clinical_note|patient_contact"
        uuid resource_id "note_id or patient_id"
        timestamptz occurred_at
    }
```

---

## 3. Referential Integrity in Microservices

In a microservices architecture with isolated databases:
1. **No Cross-Database Foreign Keys:** Foreign key constraints across different service databases are replaced with logical references (`UUID`). Entity identifiers default to RFC 9562 **UUID v7** via native `uuidv7()` for time-ordered B-tree locality.
2. **Indexes on logical references:** Cross-reference columns (e.g., `clinic_id`, `professional_id`, `patient_id`) are covered by composite B-tree indexes that start with `clinic_id`, one per query they serve. Each one is justified by its execution plan in [indexes.md](indexes.md).
3. **Composite tenant keys:** Most tenant tables include `clinic_id` in their keys and local references. This supports a future distribution by clinic; partitioning and sharding are not configured.
4. **Integrity validation:** HTTP adapters validate the catalog, patient membership and professional assignments. These calls and the owning databases do not share a transaction: a later change in another service can invalidate an earlier check. Outbox relays deliver events; they do not provide cross-database foreign keys.

---

## 4. Row-Level Security (RLS) & Multi-Tenancy

To enforce strict clinic isolation (**Invariant I5**) and least-privilege role-based access control (**RF15**, **RF17**, **RF18**, **RF19**), MediCitas implements **Row-Level Security (RLS)** natively within PostgreSQL 18.

### Multi-tenancy strategy

The service databases share tenant tables with a `clinic_id` discriminator and RLS.
The [strategy comparison](database-comparison.md) explains the alternatives and costs.

---

### Session Context Protocol (GUCs)

The application layer or authentication middleware injects the verified identity claims from the JWT token into PostgreSQL transaction-local configuration parameters:

```sql
-- Executed inside a transaction block (SET LOCAL or via the helper function):
SELECT app_set_session_context(
    p_clinic_id        := 'clinic-uuid',
    p_user_id          := 'user-uuid',
    p_role             := 'receptionist',         -- platform_admin | clinic_admin | receptionist | professional
    p_professional_id  := NULL,                   -- professional uuid (only when role = professional)
    p_is_local         := true                    -- applies only to the current transaction
);
```

#### Helper Functions Available in All Databases:
- `app_current_clinic_id()`: Returns the UUID of the active clinic (or `NULL` for `platform_admin`).
- `app_current_user_id()`: Returns the UUID of the authenticated application user.
- `app_current_role()`: Returns the active domain role code (`platform_admin`, `clinic_admin`, `receptionist`, `professional`).
- `app_current_professional_id()`: Returns the healthcare professional UUID if applicable.
- `app_is_platform_admin()`: Returns `true` if the current role is `platform_admin`.

Without context, identity helpers return `NULL` and `app_is_platform_admin()` returns
`false`. Tenant equality policies hide rows. Global catalogs intentionally allow
reads without clinic context, so this is not a blanket rule for every table.

---

### RLS Policy Matrix by Entity and Role

Domain tables enable and force RLS. `FORCE` includes ordinary owners, but superusers
and roles with `BYPASSRLS` bypass it. The matrix combines SQL policies with the
actor-role grants below. HTTP actions are in the [API contract](api.md).

| Database | Table | platform_admin | clinic_admin | receptionist | professional |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Clinics DB** | `clinic` | Full CRUD | Read/update own clinic | Read own clinic | Read own clinic |
| | `specialty` | Full CRUD | Read-only | Read-only | Read-only |
| | `service` | SQL CRUD | SQL CRUD in own clinic | Read-only for own clinic | Read-only for own clinic |
| **Users DB** | `role` | Read-only | Read-only | Read-only | Read-only |
| | `app_user` | Read/insert/update; first-admin bootstrap | Read/insert/update own clinic (non-platform admins) | Read clinic | Read clinic |
| | `professional`| Global read/insert/update | Read/insert/update own clinic | Read-only for own clinic | Read clinic / Update own profile |
| | `patient` | **No access** | Read/insert/update own clinic | Read/insert/update own clinic | Read-only for own clinic |
| **Appointments DB** | `working_hours` | **No access** | CRUD for own clinic | Read-only for own clinic | CRUD for own schedule |
| | `schedule_block`| **No access** | CRUD for own clinic | Read-only for own clinic | CRUD for own leaves/blocks |
| | `appointment` | **No access** | Read/insert/update own clinic | Read/insert/update own clinic | Read clinic / Update own appointments |
| | `clinical_note` | **No access** | **No access** | **No access** | Read/insert/update own notes; API requires an attended appointment to create |
| **Logs DB** | `audit_log` | No access | Read own clinic | No access | No access |

The audit relay inserts under `medicitas_app`; HTTP exposes only the clinic-admin
query. The service API retires services with `is_active`; the `db_admin` SQL grant
still allows DELETE. SQL denies deletion of users, professionals, patients,
appointments and notes.
`app_user` also has a self-read exception by `app_user_id`; domain handlers add clinic
predicates for managed targets. RLS does not replace field-level business validation.

---

### Least-privilege database roles

Domain handlers pass `MEDICITAS_DB_ROLES` to `withTenantTx`, which runs
`SET LOCAL ROLE` according to the verified token:

| Actor (token) | Database role |
| --- | --- |
| `clinic_admin`, `platform_admin` | `db_admin` |
| `receptionist` | `db_receptionist` |
| `professional` | `db_professional` |

These roles have no `BYPASSRLS` and do not own the schema. Grants limit the allowed
commands; RLS limits the rows, as summarized in the matrix above. In particular,
`db_admin` and `db_receptionist` cannot read clinical notes. Domain roles only insert
into the outboxes; `medicitas_relay` reads and marks their events. The audit relay
uses `medicitas_app` to append to `logs_db.audit_log`.

Compose connects with each database's privileged `POSTGRES_USER`, then handlers
switch role. The login must be allowed to assume the required roles; the init
scripts grant them to their owner. A separate login needs membership grants for
the roles it uses. `SET LOCAL ROLE` and identity context end with the transaction.

The [actor-role tests](../../services/appointments-service/tests/integration/db-roles.test.ts)
check the privilege matrix and that revoking reception's `INSERT` stops its bookings
while an administrator can still book. Existing `users_db` volumes need the current
[patient outbox](../../database/updates/users/upgrade-patient-audit-outbox.sql) and
[first-admin](../../database/updates/users/upgrade-first-admin.sql) updates to grant the
actor roles access to those operations; new databases include them in `init.sql`.

---

## 5. Deployment with Docker Compose

After preparing the local `.env` as in the [README](../../README.md#local-startup),
this command starts only the four databases. It does not start the HTTP services,
Keycloak or Redis:

```bash
# Start only the four databases
docker compose up -d db_clinics db_users db_appointments db_logs

# Verify container health status
docker compose ps
```
