# Database Architecture (Microservices)

**English** · [Español](database.es.md)

MediCitas stores its data in four PostgreSQL 18 databases, one per domain service.

See the [data dictionary](data-dictionary.md) for columns, keys and differences
between new and existing databases. The [normalization guide](normalization.md)
explains the steps to 3NF and the redundancies kept in the physical model.

---

## 1. Domain and Table Distribution

```mermaid
flowchart TD
    subgraph ClinicsService["Clinics DB (Port 5436)"]
        clinic[clinic]
        specialty[specialty]
        service[service]
        clinic --> service
        specialty --> service
    end

    subgraph UsersService["Users DB (Port 5434)"]
        role[role]
        app_user[app_user]
        professional[professional]
        prof_spec[professional_specialty]
        patient[patient]
        role --> app_user
        app_user --> professional
        professional --> prof_spec
    end

    subgraph AppointmentsService["Appointments DB (Port 5433)"]
        working_hours[working_hours]
        schedule_block[schedule_block]
        prof_serv[professional_service]
        appointment[appointment]
        clinical_note[clinical_note]
        appointment --> clinical_note
    end

    subgraph LogsService["Logs DB (Port 5435)"]
        audit_log[audit_log]
    end

    %% Logical References
    app_user -.->|logical clinic_id| clinic
    professional -.->|logical clinic_id| clinic
    prof_spec -.->|logical specialty_id| specialty
    patient -.->|logical clinic_id| clinic

    working_hours -.->|logical professional_id| professional
    schedule_block -.->|logical professional_id| professional
    prof_serv -.->|logical professional_id| professional
    prof_serv -.->|logical service_id| service
    appointment -.->|logical clinic_id| clinic
    appointment -.->|logical professional_id| professional
    appointment -.->|logical patient_id| patient
    appointment -.->|logical service_id| service

    audit_log -.->|logical clinic_id| clinic
    audit_log -.->|logical app_user_id| app_user
    audit_log -.->|logical patient_id| patient
```

### Entity-relationship diagram

[![MediCitas ER diagram](er-diagram.drawio.png)](er-diagram.drawio.png)

The diagrams represent Stage 1 through PR #51. They omit `version`, `change_seq`
and `professional_history`, added in Stage 2 and described in the
[current dictionary](data-dictionary.md). The ER source is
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
  - `patient`: Patient registry per clinic (identification, full name, birth date, contact details).
  - `outbox`: `AuditRecorded` events for patient contact writes; the application can insert and the audit relay can read and mark them published.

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

### 4. Logs Database (`logs_db`)
- **Container:** `postgre_logs_MediCitas`
- **Default External Port:** `5435` (internal `5432`)
- **Init Script:** `database/logs/init.sql`
- **Responsibility:** Traceability and auditing of access and changes to sensitive records (clinical notes and patient contact information).
- **Tables:**
  - `audit_log`: Immutable append-only audit trail (protected at the database engine level against `UPDATE`, `DELETE`, and `TRUNCATE`).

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

The [actor-role tests](../services/appointments-service/tests/integration/db-roles.test.ts)
check the privilege matrix and that revoking reception's `INSERT` stops its bookings
while an administrator can still book. Existing `users_db` volumes need the current
[patient outbox](../database/updates/users/upgrade-patient-audit-outbox.sql) and
[first-admin](../database/updates/users/upgrade-first-admin.sql) updates to grant the
actor roles access to those operations; new databases include them in `init.sql`.

---

## 5. Deployment with Docker Compose

After preparing the local `.env` as in the [README](../README.md#local-startup),
this command starts only the four databases. It does not start the HTTP services,
Keycloak or Redis:

```bash
# Start only the four databases
docker compose up -d db_clinics db_users db_appointments db_logs

# Verify container health status
docker compose ps
```
