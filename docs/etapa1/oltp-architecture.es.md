# Arquitectura de la Etapa 1: operación y reservas

[English](oltp-architecture.md) · **Español**

MediCitas es una API para gestionar clínicas, pacientes, profesionales y citas. La Etapa 1
resuelve la operación diaria: consultar disponibilidad, reservar, reprogramar, registrar la
atención y proteger la información de cada clínica.

Esta guía describe el código y la configuración de [`etapa1-entrega`](https://github.com/ErikZF/MediCitas/tree/64fb1508c676684375e105d4c399372762a08a1b),
commit `64fb1508c676684375e105d4c399372762a08a1b` (PR #51). Las incorporaciones analíticas
posteriores se explican en la [arquitectura de Etapa 2](../etapa2/olap-architecture.es.md).

## Componentes y responsabilidades

Los cinco servicios HTTP usan Node.js 22, TypeScript y Express. Comparten paquetes para
autenticación, acceso a datos con Drizzle y utilidades HTTP.

```mermaid
flowchart LR
    subgraph Entry["Entrada e identidad"]
        direction TB
        client(["Cliente API"])
        kc("Keycloak 26<br/>(OIDC)")
        gateway(["edge-gateway"])
        client -.->|"obtener token"| kc
        client ===>|"HTTPS + JWT"| gateway
    end

    subgraph private["private_net · Etapa 1 (OLTP)"]
        direction LR
        subgraph Services["Microservicios"]
            direction TB
            clinics("clinics-service")
            users("users-service")
            appointments("appointments-service")
            audit("audit-service")
        end

        subgraph Stores["Almacenes de datos"]
            direction TB
            cdb[("clinics_db")]
            udb[("users_db")]
            adb[("appointments_db")]
            redis[("Caché Redis")]
            ldb[("logs_db")]
        end

        clinics --> cdb
        users --> udb
        appointments ==> adb
        appointments --> redis
        audit --> ldb

        users <-->|"consulta clínica"| clinics
        appointments -->|"consulta paciente y médico"| users
        appointments -->|"consulta servicio"| clinics

        udb -.->|"outbox auditoría"| audit
        adb -.->|"outbox auditoría"| audit
    end

    gateway --> clinics
    gateway --> users
    gateway ==> appointments
    gateway --> audit
    users -.->|"alta de usuarios"| kc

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

Cada servicio de dominio verifica el JWT con las claves públicas de Keycloak. El gateway
conserva `Authorization` y enruta; la autorización se aplica dentro del servicio que recibe
la petición. El diagrama agrupa los servicios de dominio; gateway y Keycloak también están
conectados a `private_net`, además de `public_net`.

| Servicio | Responsabilidad | Base propia (PostgreSQL 18) |
| --- | --- | --- |
| `edge-gateway` | Entrada única de la API y proxy de rutas | Ninguna |
| `clinics-service` | Clínicas, zona horaria, especialidades y servicios con su duración | `clinics_db` |
| `users-service` | Usuarios de aplicación vinculados a Keycloak, roles, profesionales y pacientes por clínica | `users_db` |
| `appointments-service` | Asociaciones profesional-servicio, horarios, bloqueos, disponibilidad, citas, notas clínicas y consultas de agenda e historial | `appointments_db` |
| `audit-service` | Entrega de eventos sensibles a la bitácora y consulta por el administrador de clínica | `logs_db` |

Los servicios consultan otros dominios por HTTP; entre bases hay referencias UUID, sin
llaves foráneas cruzadas. Esas comprobaciones no forman una transacción distribuida.
La excepción de infraestructura es el relay de auditoría: lee y marca eventos de las
tablas `outbox` de citas y usuarios como `medicitas_relay`, sin consultar sus tablas de negocio.

## Qué ocurre al reservar

1. Recepción obtiene un token de Keycloak y envía `POST /appointments` por el gateway.
   `appointments-service` verifica identidad, clínica y permiso.
2. Consulta por HTTP el servicio de salud y la pertenencia del paciente a la clínica.
   La duración viene del catálogo; los horarios se interpretan en la zona horaria de la clínica.
3. Abre una transacción con el contexto del usuario, toma bloqueos de agenda y comprueba
   horario, bloqueos y asociación del profesional. Guarda los instantes como `TIMESTAMPTZ`
   y conserva la duración usada al reservar.
4. PostgreSQL impide solapes de citas `booked` por profesional y por paciente mediante
   restricciones `EXCLUDE`. Si dos recepcionistas compiten por el mismo espacio, una reserva
   responde `201` y la otra `409`. La garantía final está en la base.
5. Con la caché habilitada, la transacción también guarda `AgendaChanged` en `outbox`.
   Tras confirmar, invalida la disponibilidad afectada en Redis antes de responder.

Reprogramar cambia la cita original a `rescheduled` y crea su reemplazo en una misma
transacción. Si el nuevo espacio está ocupado, todo se revierte. Desde `booked` también
se puede pasar a `cancelled`, `attended` o `no_show`; el servicio y un trigger rechazan
transiciones inválidas. Véanse [concurrencia](concurrency.es.md) y [API](api.es.md).

## Aislamiento e información sensible

Las clínicas comparten tablas con `clinic_id` y políticas RLS en PostgreSQL. `@medicitas/auth`
obtiene el contexto de claims verificados; `@medicitas/db` lo instala solo durante la
transacción y usa `SET LOCAL ROLE` para elegir `db_admin`, `db_receptionist` o
`db_professional`. Los administradores de plataforma no pertenecen a una clínica y no
tienen acceso a pacientes, citas ni notas. Detalle: [bases y RLS](database.es.md).

Solo el profesional responsable puede leer o escribir la nota clínica; crearla exige una
cita atendida. Cada lectura o escritura exitosa de notas y las escrituras de contacto de
pacientes generan `AuditRecorded` en la misma transacción. El relay los copia a `logs_db`
con el identificador del evento para evitar duplicados al reintentar. La bitácora impide
`UPDATE`, `DELETE` y `TRUNCATE`; registra actor, recurso y momento, sin copiar el contenido
de la nota ni los valores de contacto.

## Caché y entrega de eventos

Redis guarda ventanas libres por clínica, profesional y día. Las claves versionadas y la
invalidación posterior al commit evitan reutilizar entradas anteriores a una invalidación
exitosa. Si Redis falla, las consultas recurren a PostgreSQL. Un relay dentro de
`appointments-service` reintenta los eventos `AgendaChanged` pendientes; ambos relays
sondean las tablas `outbox`, sin un intermediario de mensajería.

La entrega es asíncrona: puede haber retraso en auditoría y, si falla la invalidación,
otros procesos pueden leer disponibilidad vieja hasta su recuperación. Reservar vuelve
a validar en PostgreSQL. Los detalles y límites están en [caché](cache.es.md).

## Dónde revisar y cómo ejecutarlo

| Ruta | Qué revisar |
| --- | --- |
| [`services/`](../../services) | `server.ts` conecta dependencias; `app.ts` y `modules/` definen rutas y lógica; `adapters/` contiene llamadas HTTP |
| [`packages/`](../../packages) | `auth`: JWT y permisos; `db`: transacciones, roles y errores; `http`: servidor, logs y errores HTTP |
| [`database/`](../../database) | Esquemas `init.sql`, semillas por base, generador determinista y actualizaciones incrementales |
| [`docker-compose.yml`](../../docker-compose.yml), [`.env.example`](../../.env.example) | Servicios, dependencias, redes, volúmenes y configuración local |
| [`deploy/`](../../deploy/README.es.md), [`postman/`](../../postman/README.es.md) | Kubernetes local opcional y recorrido de la API |

Compose es el arranque de Etapa 1. Con los valores de ejemplo, el gateway publica `3000`
y Keycloak `8080`; cada servicio HTTP escucha en `3000` dentro de su contenedor. Las bases
publican `5433` (citas), `5434` (usuarios), `5435` (logs) y `5436` (clínicas); Redis publica
`6379`. `private_net` es interna, pero estos mapeos al host no se restringen a loopback.
Es una configuración local de desarrollo.

Las semillas SQL se aplican solo a volúmenes vacíos; una base existente necesita sus
actualizaciones explícitas. `/health` confirma que el servidor responde, sin comprobar
bases, Keycloak o Redis. Para preparar `.env` y arrancar, siga el [README](../../README.es.md).
Para verificar, consulte el [informe de pruebas](test-report.es.md): `npm run test:all`
prepara bases y Redis descartables y después ejecuta el recorrido de Compose, que modifica
los datos de demo. `npm test` puede omitir integraciones cuando faltan dependencias.
