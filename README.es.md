# MediCitas

[English](README.md) · **Español**

[![CI](https://github.com/ErikZF/MediCitas/actions/workflows/ci.yml/badge.svg)](https://github.com/ErikZF/MediCitas/actions/workflows/ci.yml)

Plataforma SaaS multi-tenant de citas médicas (Proyecto Semestral: Etapa 1 · OLTP y Etapa 2 · OLAP), construida como microservicios en Node.js + TypeScript.

## Arquitectura

```mermaid
flowchart LR
    client(["Cliente API"]) ===>|"HTTP + Bearer JWT"| gw(["edge-gateway :3000"])
    client -.->|"JWT"| kc("Keycloak :8080")

    subgraph oltp["Etapa 1 · OLTP (private_net)"]
        clinics("clinics-service") --> cdb[("clinics_db · PG 18")]
        users("users-service") --> udb[("users_db · PG 18")]
        appt("appointments-service")
        subgraph appt_data["Datos y caché de citas"]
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

    subgraph olap["Etapa 2 · OLAP (olap_net)"]
        airflow[["Airflow 3.4 + PySpark 3.5.10<br/>:8081"]]

        subgraph vol["Volumen compartido · /data/medicitas"]
            raw[("Zona cruda<br/>Parquet + manifiesto")]
            wh[("Warehouse<br/>Parquet · scheduled_month")]
        end

        subgraph cat["Catálogo y metadatos"]
            hms("Hive Metastore 3.1.3")
            meta[("db_olap_meta · PG 16")]
        end

        thrift("Spark Thrift Server :10000")
        superset("Superset 6.1.0 :8088")
        viewer(["Cuenta de clínica · RLS"])

        airflow <-->|"extrae y lee"| raw
        airflow ==>|"publica"| wh
        airflow -.->|"registra"| hms
        airflow -.->|"checkpoints"| meta
        wh ==> thrift
        hms -.-> thrift
        hms -.-> meta
        thrift ==>|"Spark SQL"| superset
        meta -.-> superset
        superset ==> viewer
    end

    cdb ==>|"olap_reader · solo lectura"| airflow
    udb ==>|"olap_reader · solo lectura"| airflow
    adb ==>|"olap_reader · solo lectura"| airflow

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

Detalles por etapa: [Arquitectura Etapa 1 · OLTP](docs/etapa1/oltp-architecture.es.md) · [Arquitectura Etapa 2 · OLAP](docs/etapa2/olap-architecture.es.md).

## Estructura

```
services/
  edge-gateway/          única entrada pública; reenvía cada ruta a su servicio
  clinics-service/       clínicas, especialidades y servicios   → clinics_db
  users-service/         usuarios, profesionales y pacientes    → users_db
  appointments-service/  agenda, citas y notas clínicas         → appointments_db
  audit-service/         bitácora append-only                   → logs_db
  Dockerfile             imagen de cualquier servicio (--build-arg SERVICE=...)
packages/                librerías compartidas que los servicios importan por nombre,
                         por ejemplo @medicitas/http, @medicitas/auth y @medicitas/db
database/                esquema de cada base
deploy/                  manifiestos Kubernetes (Kustomize + Kind) y scripts de despliegue
keycloak/                realm versionado
olap/                    Etapa 2: DAGs de Airflow, jobs Spark, esquema del warehouse, configuración de Superset, experimentos
docs/                    documentación
postman/                 colección de demo y plantilla segura de entorno
requests/                recorrido REST Client y ejemplo de entorno local
```

Es un workspace de npm: un solo `npm install` en la raíz instala todo.

## Comandos

```bash
npm install
npm run build        # paquetes compartidos y luego servicios
npm run typecheck
npm test             # pruebas unitarias; las de integración se saltan sin base de datos
npm run test:all     # suites y E2E Compose (requiere Docker; vea límites)
npm run dev -w services/edge-gateway
```

Los comandos en el host requieren Node.js **>=22.18** y npm. Ejecute
`npm run build:packages` antes de arrancar un servicio en desarrollo. Cada servicio
carga el `.env` raíz; el comando del gateway arranca solo el gateway.

## Arranque local

Instale Docker Engine/Desktop con Compose v2 (contenedores Linux). Desde la raíz,
copie `.env.example` a `.env` **solo si `.env` todavía no existe**
(`Copy-Item .env.example .env` en PowerShell, `cp .env.example .env` en Bash).
Guarde las credenciales en ese archivo local ignorado. Revise las credenciales de
bases y Keycloak, `KEYCLOAK_TEST_PASSWORD`, `KEYCLOAK_USER_ADMIN_SECRET` y la
contraseña de Redis junto con `REDIS_URL`. Conserve los hosts por nombre de servicio
y las URL internas para Compose; `KEYCLOAK_ISSUER` debe coincidir con la URL usada
para obtener tokens desde el host.

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps -a
docker compose logs --tail=50 keycloak-seed
curl http://localhost:3000/health
```

El puerto del host predeterminado es `API_PORT=3000`; en PowerShell también sirve
`Invoke-RestMethod http://localhost:3000/health`. Se espera `{"status":"ok"}`.
Compose arranca cuatro bases PostgreSQL **18**, Keycloak, su carga de usuarios de
una sola ejecución, Redis y los cinco servicios HTTP. El esquema y las semillas SQL
se ejecutan solo sobre **volúmenes de base vacíos**; los existentes se conservan y
no se migran automáticamente. El job de semillas debe terminar con código 0; no
queda corriendo. Para investigar fallas use `docker compose logs --tail=50 <servicio>`.

Solo el gateway publica un puerto HTTP de la aplicación por defecto. Keycloak usa
8080; PostgreSQL appointments/users/logs/clinics usa 5433/5434/5435/5436 y Redis,
6379. Compose no restringe estos mapeos a loopback; use este entorno de desarrollo
en una máquina de confianza. `private_net` es interna; solo Keycloak y el gateway
se conectan también a `public_net`. El gateway reenvía las rutas de dominio al servicio que
la atiende, con el header Authorization incluido, así que toda la API queda en
`http://localhost:3000` (por ejemplo `GET /availability?...`, `POST /appointments`,
`GET /audit/logs`). Cada servicio sigue verificando el token por su cuenta. Un upstream
inalcanzable produce 502 `upstream_unavailable`; un timeout de socket de 15 segundos,
504 `upstream_timeout`; y una URL de upstream ausente, 503 `upstream_not_configured`.
El gateway reenvía tokens y los servicios de dominio los autentican. Compruebe un servicio privado dentro de Compose:

```bash
docker compose exec clinics-service node -e "fetch('http://127.0.0.1:' + process.env.API_INTERNAL_PORT + '/health').then(r => r.json()).then(console.log)"
```

Para llamar a un servicio directamente desde el host (opcional), cree localmente `.env.compose-demo.yaml`, ignorado:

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

Estos mapeos suponen `API_INTERNAL_PORT=3000` y puertos del host libres. Use las
mismas opciones `-f` con los comandos posteriores de Compose. Las URL directas son
`http://localhost:3001` a `http://localhost:3004`, respectivamente; las URL internas
no cambian. El override conserva `private_net` para tráfico entre servicios y añade
`public_net` porque `private_net` es interna; publicar puertos por sí solo no basta
para acceder desde el host. `/health` indica que el servidor responde; no comprueba
bases, identidad ni caché. Las llamadas de dominio necesitan tokens vigentes de
Keycloak con clínica y rol correctos; vea el [contrato de la API](docs/etapa1/api.es.md).
Detenga la pila con `docker compose stop` (con las mismas opciones `-f` si las usó).

`npm test` puede omitir integraciones si faltan PostgreSQL, Redis o la configuración
de Keycloak. Vea [requisitos de pruebas y cobertura de CI](docs/ci-cd.es.md) y el
[recorrido de Postman](postman/README.es.md) para preparar la demo.

## Pruebas

```bash
npm run test:all
```

El runner levanta PostgreSQL 18 y Redis descartables para las suites y luego
ejecuta el recorrido de Compose. Prepare `.env` como se indicó e instale antes
las dependencias npm. La etapa 2 recompila y modifica la pila de demo, conservando
los volúmenes existentes. Las pruebas de Keycloak con realm temporal aún necesitan
configuración aparte y pueden omitirse. La limpieza predeterminada de la etapa 1
elimina sus contenedores y volúmenes. Opciones, resultados registrados y límites:
[informe de pruebas](docs/etapa1/test-report.es.md).

## Etapa 2 · OLAP

Una capa analítica junto a los servicios: Airflow extrae por lotes los cambios confirmados de las
tres bases OLTP, PySpark arma un esquema estrella en Parquet, Hive Metastore guarda el catálogo y
Superset muestra los indicadores a través de Spark Thrift Server, con una regla RLS por clínica. Ver
la [arquitectura](docs/etapa2/olap-architecture.es.md).

```bash
docker compose --profile olap up --build -d
docker compose --profile olap ps -a        # warehouse-init y superset-init terminan con código 0
docker compose exec airflow airflow dags unpause medicitas_olap_pipeline
docker compose exec airflow airflow dags test medicitas_olap_pipeline
```

El primer comando también crea el esquema del warehouse, la conexión de Superset, el dashboard, los
roles por clínica, las reglas RLS y las cuentas de clínica de `SUPERSET_CLINIC_ACCOUNTS`. Airflow está
en <http://localhost:8081> y Superset en <http://localhost:8088>. Spark Thrift Server escucha en 10000
y la interfaz de Spark en 4040.

Airflow crea el DAG pausado. `dags unpause` activa la carga programada cada 15 minutos (corridas
`scheduled__...`); `dags test` lanza una corrida manual inmediata. El estado se revisa con
`docker compose exec airflow airflow dags list`.

Acceso local:

- **Superset:** el administrador es `SUPERSET_ADMIN_USERNAME` / `SUPERSET_ADMIN_PASSWORD`, y las cuentas de
  clínica son los usuarios de `SUPERSET_CLINIC_ACCOUNTS` con `SUPERSET_CLINIC_PASSWORD`, todo desde `.env`.
  Después de cambiar las cuentas de clínica, ejecuta `docker compose --profile olap run --rm superset-init`.
- **Airflow:** usuario `admin`. Airflow `standalone` genera la contraseña al crear el contenedor:
  `docker compose exec airflow cat /opt/airflow/simple_auth_manager_passwords.json.generated`.

| Componente | Versión |
| --- | --- |
| PostgreSQL (OLTP / metadatos OLAP) | 18 / 16 |
| Spark y PySpark | 3.5.10 |
| Hive Metastore | 3.1.3 |
| Airflow | 3.4.0 (Python 3.11) |
| Superset | 6.1.0 |

Medido con `docker stats --no-stream` en la máquina del equipo (15,49 GiB disponibles para Docker),
en reposo después de una corrida del DAG y de las suites de pruebas:

| Contenedor | Memoria | CPU |
| --- | ---: | ---: |
| `airflow` (Airflow + PySpark local) | 1,18 GiB | 5,9 % |
| `spark-thrift-server` | 1,02 GiB | 0,2 % |
| `hive-metastore` | 346 MiB | 0,1 % |
| `superset` | 235 MiB | 0,0 % |
| `db_olap_meta` | 180 MiB | 4,8 % |
| Total de la pila OLAP | 2,94 GiB | |
| Pila completa, con la Etapa 1 (16 contenedores) | 3,92 GiB | |

```bash
cd olap/spark && pip install -r requirements-dev.txt && python -m pytest   # suite PySpark
npm run test:all                                                           # regresión de Etapa 1, versionado, cuenta ETL
docker compose --profile olap run --rm --entrypoint python superset-init /app/superset_bootstrap/verify_isolation.py
docker compose --profile olap down        # detiene y conserva los volúmenes; agrega -v para borrarlos
```

Estado y evidencia: [avance](docs/etapa2/progress.es.md) y la [matriz requisito–prueba](docs/etapa2/pruebas.es.md).

## Documentación

| Tema | Español | English |
| --- | --- | --- |
| Arquitectura de la Etapa 1 (OLTP) | [docs/etapa1/oltp-architecture.es.md](docs/etapa1/oltp-architecture.es.md) | [docs/etapa1/oltp-architecture.md](docs/etapa1/oltp-architecture.md) |
| Contrato de la API | [docs/etapa1/api.es.md](docs/etapa1/api.es.md) | [docs/etapa1/api.md](docs/etapa1/api.md) |
| Demo Postman | [postman/README.es.md](postman/README.es.md) | [postman/README.md](postman/README.md) |
| Bases de datos y RLS | [docs/etapa1/database.es.md](docs/etapa1/database.es.md) | [docs/etapa1/database.md](docs/etapa1/database.md) |
| Diccionario de datos | [docs/etapa1/data-dictionary.es.md](docs/etapa1/data-dictionary.es.md) | [docs/etapa1/data-dictionary.md](docs/etapa1/data-dictionary.md) |
| Normalización hasta 3FN | [docs/etapa1/normalization.es.md](docs/etapa1/normalization.es.md) | [docs/etapa1/normalization.md](docs/etapa1/normalization.md) |
| Arquitectura multi-tenancy | [docs/etapa1/multitenancy.es.md](docs/etapa1/multitenancy.es.md) | [docs/etapa1/multitenancy.md](docs/etapa1/multitenancy.md) |
| Comparación de multi-tenancy | [docs/etapa1/database-comparison.es.md](docs/etapa1/database-comparison.es.md) | [docs/etapa1/database-comparison.md](docs/etapa1/database-comparison.md) |
| RLS frente a la columna discriminadora, medido | [docs/etapa1/rls-comparison.es.md](docs/etapa1/rls-comparison.es.md) | [docs/etapa1/rls-comparison.md](docs/etapa1/rls-comparison.md) |
| Identidad con Keycloak | [docs/etapa1/keycloak.es.md](docs/etapa1/keycloak.es.md) | [docs/etapa1/keycloak.md](docs/etapa1/keycloak.md) |
| Datos semilla de demo | [docs/etapa1/seed-data.es.md](docs/etapa1/seed-data.es.md) | [docs/etapa1/seed-data.md](docs/etapa1/seed-data.md) |
| Concurrencia: el último espacio | [docs/etapa1/concurrency.es.md](docs/etapa1/concurrency.es.md) | [docs/etapa1/concurrency.md](docs/etapa1/concurrency.md) |
| Caché de disponibilidad | [docs/etapa1/cache.es.md](docs/etapa1/cache.es.md) | [docs/etapa1/cache.md](docs/etapa1/cache.md) |
| Índices y sus planes | [docs/etapa1/indexes.es.md](docs/etapa1/indexes.es.md) | [docs/etapa1/indexes.md](docs/etapa1/indexes.md) |
| Informe de pruebas | [docs/etapa1/test-report.es.md](docs/etapa1/test-report.es.md) | [docs/etapa1/test-report.md](docs/etapa1/test-report.md) |
| CI/CD | [docs/ci-cd.es.md](docs/ci-cd.es.md) | [docs/ci-cd.md](docs/ci-cd.md) |
| Arquitectura de la Etapa 2 | [docs/etapa2/olap-architecture.es.md](docs/etapa2/olap-architecture.es.md) | [docs/etapa2/olap-architecture.md](docs/etapa2/olap-architecture.md) |
| Extracción por lotes y cuenta ETL (Etapa 2) | [docs/etapa2/olap-extraction.es.md](docs/etapa2/olap-extraction.es.md) | [docs/etapa2/olap-extraction.md](docs/etapa2/olap-extraction.md) |
| DAGs de Airflow y métricas (Etapa 2) | [docs/etapa2/olap-airflow-retries-metrics.es.md](docs/etapa2/olap-airflow-retries-metrics.es.md) | [docs/etapa2/olap-airflow-retries-metrics.md](docs/etapa2/olap-airflow-retries-metrics.md) |
| Warehouse de citas (Etapa 2) | [docs/etapa2/warehouse.es.md](docs/etapa2/warehouse.es.md) | [docs/etapa2/warehouse.md](docs/etapa2/warehouse.md) |
| Historia de profesionales, SCD2 (Etapa 2) | [docs/etapa2/olap-professional-scd2.es.md](docs/etapa2/olap-professional-scd2.es.md) | [docs/etapa2/olap-professional-scd2.md](docs/etapa2/olap-professional-scd2.md) |
| Citas reprogramadas (Etapa 2) | [docs/etapa2/olap-rescheduled-appointments.es.md](docs/etapa2/olap-rescheduled-appointments.es.md) | [docs/etapa2/olap-rescheduled-appointments.md](docs/etapa2/olap-rescheduled-appointments.md) |
| Indicadores y dashboard (Etapa 2) | [docs/etapa2/indicadores.es.md](docs/etapa2/indicadores.es.md) | [docs/etapa2/indicadores.md](docs/etapa2/indicadores.md) |
| Conjunto de control (Etapa 2) | [docs/etapa2/olap-control-dataset.es.md](docs/etapa2/olap-control-dataset.es.md) | [docs/etapa2/olap-control-dataset.md](docs/etapa2/olap-control-dataset.md) |
| Primer DAG y gráfico (Etapa 2) | [docs/etapa2/olap-first-dag-superset.es.md](docs/etapa2/olap-first-dag-superset.es.md) | [docs/etapa2/olap-first-dag-superset.md](docs/etapa2/olap-first-dag-superset.md) |
| Cuarentena de citas (Etapa 2) | [docs/etapa2/olap-quarantine.es.md](docs/etapa2/olap-quarantine.es.md) | [docs/etapa2/olap-quarantine.md](docs/etapa2/olap-quarantine.md) |
| Publicación por particiones (Etapa 2) | [docs/etapa2/olap-publication.es.md](docs/etapa2/olap-publication.es.md) | [docs/etapa2/olap-publication.md](docs/etapa2/olap-publication.md) |
| Optimización medida (Etapa 2) | [docs/etapa2/olap-performance.es.md](docs/etapa2/olap-performance.es.md) | [docs/etapa2/olap-performance.md](docs/etapa2/olap-performance.md) |
| Cuentas por clínica y RLS en Superset (Etapa 2) | [docs/etapa2/olap-superset-security.es.md](docs/etapa2/olap-superset-security.es.md) | [docs/etapa2/olap-superset-security.md](docs/etapa2/olap-superset-security.md) |
| Despliegue en Kubernetes | [deploy/README.es.md](deploy/README.es.md) | [deploy/README.md](deploy/README.md) |
| Capa de datos `@medicitas/db` | [packages/db/README.es.md](packages/db/README.es.md) | [packages/db/README.md](packages/db/README.md) |

Las guías mantenidas tienen versiones en inglés y español enlazadas al inicio.
Actualice ambas juntas. La [captura histórica de planes](docs/etapa1/indexes-plans.md)
se conserva en su idioma original. La guía de despliegue cubre un entorno local
opcional; Compose sigue siendo el arranque de la Etapa 1.

## Declaración de uso de IA

Usamos inteligencia artificial para implementar buena parte del código de
MediCitas y para crear pruebas. La entrega combina código escrito por nosotros
con código generado con IA a partir de nuestras indicaciones.

Planeamos el proyecto y trabajamos su diseño entre los tres integrantes del
equipo, tomando como punto de partida la consulta que hicimos al profesor. A partir
de esa conversación decidimos trabajar con una arquitectura de microservicios e
investigamos cómo implementarla. Con esa base, fuimos definiendo las tecnologías
que usaríamos, cómo abordar cada problema y qué buenas prácticas seguir. Esas
decisiones orientaban las solicitudes a la IA: le indicábamos qué debía implementar,
con qué tecnologías y bajo qué condiciones.

También recurrimos a la IA para agilizar la escritura de pruebas, dado el volumen
de trabajo que requerían. Nosotros especificábamos los tipos de pruebas, los
casos que queríamos cubrir, el comportamiento esperado y las herramientas con
las que debían implementarse. Con esas indicaciones, la IA nos ayudaba a producir
el código de las pruebas.
En la documentación también usamos IA para afinar la redacción, ordenar las
explicaciones y darles un formato más claro y presentable. Nos ayudó a pulir los
textos y mantener un estilo uniforme entre las guías, para que el trabajo fuera
más fácil de leer y consultar. Además, usamos IA para las traducciones de la
documentación entre español e inglés.

Revisábamos el código generado para comprobar que tuviera sentido, respetara el
diseño acordado y resolviera el problema planteado. Consideramos que la IA puede
acelerar buena parte de la implementación cuando el equipo tiene claro qué quiere
construir y guía ese trabajo. La responsabilidad por las decisiones, la revisión
y el contenido final de esta entrega sigue siendo nuestra.

En la Etapa 2 usamos Claude (Anthropic) como agente de programación dentro de
nuestro repositorio. Implementó, en ramas separadas, el versionado OLTP y la
extracción por lotes, la cuarentena, la publicación por particiones y su
recuperación, el endurecimiento de la cuenta ETL, los roles, reglas RLS y prueba
de aislamiento de Superset, el experimento de rendimiento, y borradores y
traducciones de las guías de la Etapa 2. Definimos el alcance de cada tarea y las
reglas que debía cumplir (sin datos de pacientes en la capa analítica, mínimo
privilegio, pipelines repetibles, secretos fuera de git). Antes de unir cada rama
revisamos el cambio y ejecutamos `npm run test:all`, la suite PySpark y el DAG en
nuestra propia pila.
