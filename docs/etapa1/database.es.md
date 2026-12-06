# Arquitectura de bases de datos (microservicios)

[English](database.md) · **Español**

MediCitas guarda sus datos en cuatro bases PostgreSQL 18, una por servicio de dominio.

Vea el [diccionario de datos](data-dictionary.es.md) para columnas, claves y
diferencias entre bases nuevas y existentes. La [guía de normalización](normalization.es.md)
explica los pasos hasta 3FN y las redundancias conservadas en el modelo físico.

---

## 1. Distribución de dominios y tablas

```mermaid
flowchart LR
    subgraph ClinicsDB["clinics_db · Puerto 5436"]
        direction TB
        clinic["<b>clinic</b><br/>PK: clinic_id<br/>UK: identifier"]
        specialty["<b>specialty</b><br/>PK: specialty_id<br/>UK: name"]
        service["<b>service</b><br/>PK: (clinic_id, service_id)<br/>FK: clinic_id, specialty_id"]
        clinic --> service
        specialty --> service
    end

    subgraph UsersDB["users_db · Puerto 5434"]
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

    subgraph ApptDB["appointments_db · Puerto 5433"]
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

    subgraph LogsDB["logs_db · Puerto 5435"]
        direction TB
        audit_log["<b>audit_log</b><br/>PK: (clinic_id, audit_log_id)<br/>LR: clinic_id, app_user_id, patient_id<br/><i>solo inserción</i>"]
    end

    %% Referencias lógicas entre bases (se omite clinic_id -> clinic por tabla)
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

Las líneas continuas dentro de una base son llaves foráneas (`FK`) exigidas por el motor; las líneas punteadas son referencias lógicas (`LR`) validadas entre servicios. Los diagramas por base en la [sección 2](#2-detalle-de-cada-base) muestran todas las columnas y cardinalidades.

### Diagrama entidad-relación

[![Diagrama ER de MediCitas](er-diagram.es.drawio.png)](er-diagram.es.drawio.png)

El modelo físico completo: cada tabla de las cuatro bases con sus columnas, tipos,
llaves y las restricciones que hace cumplir el motor. La fuente es
[`er-diagram.drawio`](er-diagram.drawio); se abre en [draw.io](https://app.diagrams.net)
(tiene una página en inglés y otra en español) y, después de un cambio, se exporta
otra vez cada página como PNG.

- **Las líneas continuas** son llaves foráneas dentro de una misma base.
- **Las líneas azules punteadas** son referencias lógicas entre bases: no hay llaves
  foráneas entre servicios, así que el servicio que escribe la fila valida que el id
  exista (ver la [sección 3](#3-integridad-referencial-entre-microservicios)).
- La mayoría de las tablas por clínica usa llaves compuestas que empiezan con
  `clinic_id`. Hay excepciones: `clinic` y `app_user`, cuya clínica es nula para
  usuarios de plataforma. Los catálogos globales `role` y `specialty` tienen llaves
  propias. Las referencias a `clinic` se omiten para facilitar la lectura.

---

## 2. Detalle de cada base

### 1. Base de clinics (`clinics_db`)
- **Contenedor:** `postgre_clinics_MediCitas`
- **Puerto externo por defecto:** `5436` (interno `5432`)
- **Script de inicio:** `database/clinics/init.sql`
- **Responsabilidad:** sedes o clínicas, catálogo de especialidades médicas y catálogo de servicios de salud que ofrece cada clínica.
- **Tablas:**
  - `clinic`: datos de la sede o clínica (identificador, nombre, zona horaria, estado activo).
  - `specialty`: catálogo global de especialidades médicas (Cardiología, Pediatría, etc.).
  - `service`: catálogo de servicios de salud por clínica, con su duración en minutos y su especialidad.

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    direction LR
    clinic ||--o{ service : "ofrece"
    specialty ||--o{ service : "agrupa"

    clinic {
        uuid clinic_id PK "uuidv7()"
        varchar identifier UK "único"
        varchar name
        text time_zone "IANA"
        boolean is_active
        uuid bootstrap_admin_id "LR -> app_user"
        varchar bootstrap_username
    }
    specialty {
        uuid specialty_id PK "uuidv7()"
        varchar name UK "único"
    }
    service {
        uuid clinic_id PK,FK
        uuid service_id PK "uuidv7()"
        uuid specialty_id FK
        varchar name UK "por clínica"
        int duration_minutes "> 0"
        boolean is_active
    }
```

### 2. Base de users (`users_db`)
- **Contenedor:** `postgre_users_MediCitas`
- **Puerto externo por defecto:** `5434` (interno `5432`)
- **Script de inicio:** `database/users/init.sql`
- **Responsabilidad:** asociación de identidades, roles de dominio, perfiles de profesionales de salud y registro de pacientes.
- **Tablas:**
  - `role`: roles del sistema (`platform_admin`, `clinic_admin`, `receptionist`, `professional`).
  - `app_user`: enlace entre la identidad de Keycloak (`keycloak_sub`) y el rol y la clínica del dominio.
  - `professional`: perfil del profesional de salud (médicos, terapeutas), enlazado 1:1 con un usuario de la aplicación.
  - `professional_specialty`: relación muchos a muchos (N:M) entre profesionales y especialidades.
  - `professional_history`: historial SCD Tipo 2 de nombres, estado activo y especialidades de cada profesional (`valid_from`, `valid_to`), mantenido por triggers para el warehouse de Etapa 2 ([SCD2](../etapa2/olap-professional-scd2.es.md)).
  - `patient`: registro de pacientes por clínica (identificación, nombre completo, fecha de nacimiento, datos de contacto).
  - `outbox`: eventos `AuditRecorded` de escrituras de contacto; la aplicación inserta y el relay de auditoría lee y marca como publicados.

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    role ||--o{ app_user : "asignado a"
    app_user ||--o| professional : "perfil"
    professional ||--o{ professional_specialty : "tiene"
    professional ||..o{ professional_history : "archivo SCD2"
    patient ||..o{ outbox : "AuditRecorded"

    role {
        varchar role_code PK
        varchar description
    }
    app_user {
        uuid app_user_id PK "uuidv7()"
        text keycloak_sub UK
        uuid clinic_id "LR -> clinic (NULL si platform_admin)"
        varchar role_code FK
        boolean is_active
        boolean is_first_admin
    }
    professional {
        uuid clinic_id PK "LR -> clinic"
        uuid professional_id PK "uuidv7()"
        uuid app_user_id FK,UK "único por clínica"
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
        timestamptz valid_to "NULL si vigente"
        bigint last_txid
    }
    patient {
        uuid clinic_id PK "LR -> clinic"
        uuid patient_id PK "uuidv7()"
        varchar identification UK "por clínica"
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
        timestamptz published_at "NULL si pendiente"
    }
```

### 3. Base de appointments (`appointments_db`)
- **Contenedor:** `postgre_appointments_MediCitas`
- **Puerto externo por defecto:** `5433` (interno `5432`)
- **Script de inicio:** `database/appointments/init.sql`
- **Responsabilidad:** agendamiento de citas, gestión de la disponibilidad (horarios semanales y bloqueos o permisos) y notas clínicas.
- **Tablas:**
  - `working_hours`: horarios semanales recurrentes por profesional (la extensión `btree_gist` impide solapes internos).
  - `schedule_block`: intervalos de vacaciones o permisos por profesional.
  - `professional_service`: qué servicios puede atender cada profesional.
  - `appointment`: citas médicas reservadas. Tiene restricciones `EXCLUDE USING gist` que impiden reservas dobles concurrentes, tanto por profesional como por paciente, y triggers para las transiciones de estado.
  - `clinical_note`: registros de consulta médica altamente sensibles (1:1 con citas atendidas).
  - `outbox`: outbox transaccional para eventos de dominio (`AgendaChanged`, `AuditRecorded`) con un índice parcial sobre las filas pendientes (`published_at IS NULL`). Los roles de la aplicación solo pueden hacer `INSERT` en su clínica; `medicitas_relay` tiene `SELECT` y `UPDATE` sobre todas las clínicas.
  - `idempotency_keys`: esquema reservado para respuestas de idempotencia por clínica. La API no lo lee ni escribe; `Idempotency-Key` no está implementado.

```mermaid
%%{init: {'themeVariables': {'lineColor': '#3b82f6'}}}%%
erDiagram
    appointment ||--o| clinical_note : "nota si atendida"
    appointment |o--o| appointment : "rescheduled_from"
    clinical_note ||..o{ outbox : "AuditRecorded"

    working_hours {
        uuid clinic_id PK "LR -> clinic"
        uuid working_hours_id PK "uuidv7()"
        uuid professional_id "LR -> professional"
        smallint weekday "0..6 (sin solape)"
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
        uuid rescheduled_from_id FK,UK "auto-FK por clínica"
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
        uuid appointment_id FK,UK "1:1 por clínica"
        uuid professional_id "LR -> professional"
        varchar appointment_status "CHECK = attended"
        text content
        timestamptz created_at
        timestamptz updated_at
    }
    outbox {
        uuid clinic_id PK "LR -> clinic"
        uuid event_id PK "uuidv7()"
        uuid aggregate_id "nota o profesional"
        varchar event_type "AgendaChanged|AuditRecorded"
        jsonb payload
        timestamptz created_at
        timestamptz published_at "NULL si pendiente"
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

### 4. Base de logs (`logs_db`)
- **Contenedor:** `postgre_logs_MediCitas`
- **Puerto externo por defecto:** `5435` (interno `5432`)
- **Script de inicio:** `database/logs/init.sql`
- **Responsabilidad:** trazabilidad y auditoría de los accesos y cambios a registros sensibles (notas clínicas y datos de contacto de pacientes).
- **Tablas:**
  - `audit_log`: bitácora inmutable de solo inserción (protegida a nivel del motor contra `UPDATE`, `DELETE` y `TRUNCATE`).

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
        uuid resource_id "id de nota o paciente"
        timestamptz occurred_at
    }
```

---

## 3. Integridad referencial entre microservicios

En una arquitectura de microservicios con bases aisladas:
1. **Sin llaves foráneas entre bases:** las restricciones de llave foránea entre bases de distintos servicios se reemplazan por referencias lógicas (`UUID`). Los identificadores generados usan **UUID v7** (RFC 9562) mediante `uuidv7()` nativo para mantener localidad temporal en índices B-tree.
2. **Índices sobre las referencias lógicas:** las columnas que referencian a otro servicio (por ejemplo `clinic_id`, `professional_id`, `patient_id`) están cubiertas por índices B-tree compuestos que empiezan con `clinic_id`, uno por cada consulta a la que sirven. Cada uno se justifica con su plan de ejecución en [indexes.es.md](indexes.es.md).
3. **Llaves compuestas por clínica:** la mayoría de las tablas por tenant incluye `clinic_id` en sus llaves y referencias locales. Esto facilita una distribución futura por clínica; no hay particionamiento ni sharding configurados.
4. **Validación de integridad:** los adaptadores HTTP verifican catálogo, pertenencia del paciente y asociaciones del profesional. Estas llamadas y las bases dueñas no comparten transacción: un cambio posterior en otro servicio puede invalidar una comprobación previa. Los relays entregan eventos; no equivalen a llaves foráneas entre bases.

---

## 4. Row-Level Security (RLS) y multi-tenancy

Para imponer un aislamiento estricto entre clínicas (**invariante I5**) y un control de acceso por rol con el menor privilegio (**RF15**, **RF17**, **RF18**, **RF19**), MediCitas implementa **Row-Level Security (RLS)** de forma nativa en PostgreSQL 18.

### Estrategia de multi-tenancy

Las bases de servicio comparten tablas por tenant con discriminador `clinic_id` y RLS.
La [comparación de estrategias](database-comparison.es.md) explica las alternativas y costos.

---

### Protocolo de contexto de sesión (GUCs)

La capa de aplicación o el middleware de autenticación inyecta los claims verificados del token JWT en parámetros de configuración locales a la transacción de PostgreSQL:

```sql
-- Se ejecuta dentro de un bloque de transacción (SET LOCAL o con la función auxiliar):
SELECT app_set_session_context(
    p_clinic_id        := 'clinic-uuid',
    p_user_id          := 'user-uuid',
    p_role             := 'receptionist',         -- platform_admin | clinic_admin | receptionist | professional
    p_professional_id  := NULL,                   -- uuid del profesional (solo si role = professional)
    p_is_local         := true                    -- aplica solo a la transacción actual
);
```

#### Funciones auxiliares disponibles en todas las bases:
- `app_current_clinic_id()`: devuelve el UUID de la clínica activa (o `NULL` para `platform_admin`).
- `app_current_user_id()`: devuelve el UUID del usuario autenticado de la aplicación.
- `app_current_role()`: devuelve el código del rol de dominio activo (`platform_admin`, `clinic_admin`, `receptionist`, `professional`).
- `app_current_professional_id()`: devuelve el UUID del profesional de salud, si aplica.
- `app_is_platform_admin()`: devuelve `true` si el rol actual es `platform_admin`.

Sin contexto, las funciones de identidad devuelven `NULL` y `app_is_platform_admin()`
devuelve `false`. Las políticas de igualdad por clínica ocultan filas. Los catálogos
globales permiten lecturas sin contexto de clínica; no es una regla para toda tabla.

---

### Matriz de políticas RLS por entidad y rol

Las tablas de dominio habilitan y fuerzan RLS. `FORCE` incluye a los dueños ordinarios,
pero superusuarios y roles con `BYPASSRLS` lo omiten. La matriz combina políticas SQL
con los permisos de los roles de actor indicados abajo. Las acciones HTTP están en el
[contrato de API](api.es.md).

| Base | Tabla | platform_admin | clinic_admin | receptionist | professional |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Clinics DB** | `clinic` | CRUD completo | Lee/actualiza su clínica | Lee su clínica | Lee su clínica |
| | `specialty` | CRUD completo | Solo lectura | Solo lectura | Solo lectura |
| | `service` | CRUD SQL | CRUD SQL en su clínica | Solo lectura de su clínica | Solo lectura de su clínica |
| **Users DB** | `role` | Solo lectura | Solo lectura | Solo lectura | Solo lectura |
| | `app_user` | Lee/inserta/actualiza; bootstrap de primer administrador | Lee/inserta/actualiza en su clínica (sin administradores de plataforma) | Lee la clínica | Lee la clínica |
| | `professional`| Lectura/inserción/actualización global | Lee/inserta/actualiza en su clínica | Solo lectura de su clínica | Lee la clínica / actualiza su propio perfil |
| | `patient` | **Sin acceso** | Lee/inserta/actualiza en su clínica | Lee/inserta/actualiza en su clínica | Solo lectura de su clínica |
| **Appointments DB** | `working_hours` | **Sin acceso** | CRUD de su clínica | Solo lectura de su clínica | CRUD de su propio horario |
| | `schedule_block`| **Sin acceso** | CRUD de su clínica | Solo lectura de su clínica | CRUD de sus propios permisos y bloqueos |
| | `appointment` | **Sin acceso** | Lee/inserta/actualiza en su clínica | Lee/inserta/actualiza en su clínica | Lee la clínica / actualiza sus propias citas |
| | `clinical_note` | **Sin acceso** | **Sin acceso** | **Sin acceso** | Lee/inserta/actualiza sus notas; la API exige cita atendida al crear |
| **Logs DB** | `audit_log` | Sin acceso | Lee su clínica | Sin acceso | Sin acceso |

El relay de auditoría inserta como `medicitas_app`; HTTP solo expone la consulta del
administrador de clínica. La API retira servicios con `is_active`; el permiso SQL de
`db_admin` todavía permite DELETE. SQL impide borrar usuarios, profesionales, pacientes,
citas y notas. `app_user` permite además leerse por `app_user_id`; los
handlers agregan filtros de clínica para gestionar usuarios. RLS no reemplaza las
validaciones de campos y reglas de negocio.

---

### Roles de base con menor privilegio

Los handlers de dominio pasan `MEDICITAS_DB_ROLES` a `withTenantTx`, que ejecuta
`SET LOCAL ROLE` según el token verificado:

| Actor (token) | Rol de base |
| --- | --- |
| `clinic_admin`, `platform_admin` | `db_admin` |
| `receptionist` | `db_receptionist` |
| `professional` | `db_professional` |

Estos roles no tienen `BYPASSRLS` ni son dueños del esquema. Los permisos limitan los
comandos y RLS limita las filas, como resume la matriz anterior. En particular,
`db_admin` y `db_receptionist` no pueden leer notas clínicas. Los roles de dominio solo
insertan en los outbox; `medicitas_relay` lee y marca sus eventos. El relay de auditoría
usa `medicitas_app` para agregar filas a `logs_db.audit_log`.

Compose conecta con el `POSTGRES_USER` privilegiado de cada base y luego los handlers
cambian de rol. El login debe poder asumir los roles requeridos; los scripts de inicio
se los otorgan a su dueño. Un login aparte necesita que se le otorgue pertenencia a
los roles que use. `SET LOCAL ROLE` y el contexto de identidad terminan con la transacción.

Las [pruebas de roles por actor](../../services/appointments-service/tests/integration/db-roles.test.ts)
comprueban la matriz de permisos y que retirar el `INSERT` de recepción detenga sus
reservas mientras un administrador todavía puede reservar. Los volúmenes existentes
de `users_db` necesitan las versiones actuales de los upgrades de
[outbox de pacientes](../../database/updates/users/upgrade-patient-audit-outbox.sql) y
[primer administrador](../../database/updates/users/upgrade-first-admin.sql) para dar acceso
a los roles de actor; las bases nuevas ya los incluyen en `init.sql`.

---

## 5. Despliegue con Docker Compose

Después de preparar el `.env` local como indica el [README](../../README.es.md#arranque-local),
este comando levanta solo las cuatro bases. No arranca los servicios HTTP, Keycloak ni Redis:

```bash
# Levantar solo las cuatro bases
docker compose up -d db_clinics db_users db_appointments db_logs

# Verificar el estado de salud de los contenedores
docker compose ps
```
