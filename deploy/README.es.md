[English](README.md) · **Español**

# Despliegue en Kubernetes de MediCitas

Despliegue local opcional con Kubernetes, Kustomize y Kind, con scripts Bash y
PowerShell. Compose es el arranque de Etapa 1.

Los scripts borran por defecto el clúster Kind existente `medicitas`, incluidos
sus datos. Úselos solo en un clúster local descartable. `--keep-cluster` (Bash)
o `-KeepCluster` (PowerShell) lo reutiliza y reaplica las cargas; sigue siendo
una modificación, no una comprobación de lectura.

## Arquitectura

Se conserva el diagrama original. Sus puertos de dominio 3001-3004 y la flecha
JWKS hacia el gateway están desactualizados: todos los servicios de dominio usan
3000 internamente y verifican sus tokens. Los prefijos del gateway tienen
excepciones para horarios, asociaciones e historial; vea la [API](../docs/etapa1/api.es.md).

```mermaid
flowchart LR
  Client(["Cliente<br/>:3000 / :8080"])

  subgraph auth["Auth · Identidad"]
    Keycloak("keycloak<br/>:8080 · mgmt :9000") -.->|"inicializado por"| SeedJob[["Job keycloak-seed<br/>única ejecución"]]
  end

  Gateway(["edge-gateway :3000"])
  Client -.->|"NodePort 30880"| Keycloak
  Client ===>|"NodePort 30080"| Gateway
  Keycloak -.->|"JWKS / OIDC"| Gateway

  subgraph cluster["Clúster · namespace medicitas"]
    Users("users-service :3002") --> DBUsers[("db-users · PG 18")]
    Clinics("clinics-service :3001") --> DBClinics[("db-clinics · PG 18")]

    Appts("appointments-service :3003")
    subgraph appts_data["Datos y caché de citas"]
      direction LR
      DBAppts[("db-appointments · PG 18")]
      Redis[("redis · Caché AOF")]
    end
    Appts ==> DBAppts
    Appts --> Redis

    Audit("audit-service :3004") --> DBLogs[("db-logs · PG 18")]
  end

  Gateway -->|"/users/*, /patients/*"| Users
  Gateway -->|"/clinics/*, /services/*"| Clinics
  Gateway ==>|"/appointments/*, /agenda"| Appts
  Gateway -->|"/audit"| Audit
  Users -.->|"Admin API"| Keycloak

  classDef actor fill:#f1f5f9,stroke:#475569,stroke-width:1.5px,color:#0f172a
  classDef gateway fill:#dbeafe,stroke:#1d4ed8,stroke-width:1.5px,color:#1e3a8a
  classDef auth fill:#ede9fe,stroke:#6d28d9,stroke-width:1.5px,color:#1e1b4b
  classDef svc fill:#eff6ff,stroke:#2563eb,stroke-width:1.5px,color:#0f172a
  classDef db fill:#dcfce7,stroke:#15803d,stroke-width:1.5px,color:#052e16
  classDef cache fill:#ffedd5,stroke:#c2410c,stroke-width:1.5px,color:#431407
  classDef auditdb fill:#fae8ff,stroke:#a21caf,stroke-width:1.5px,color:#4a044e
  classDef etl fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#042f2e

  class Client actor
  class Gateway gateway
  class Keycloak auth
  class Clinics,Users,Appts,Audit svc
  class DBClinics,DBUsers,DBAppts db
  class Redis cache
  class DBLogs auditdb
  class SeedJob etl
```

## Estructura de carpetas

```text
deploy/
├── .gitattributes                  # Fuerza LF en *.sh y CRLF en *.ps1 entre sistemas operativos
├── README.md / README.es.md        # Documentación del despliegue en Kubernetes (EN / ES)
├── docker/
│   └── assets.Dockerfile           # Imagen no-root que empaqueta database/ y keycloak/
├── kind/
│   └── kind-config.yaml            # Configuración de nodo Kind mapeando :3000/:8080/:80/:443
├── k8s/
│   ├── base/
│   │   ├── kustomization.yaml
│   │   ├── namespace.yaml          # Namespace medicitas (PodSecurity baseline/restricted)
│   │   ├── configmap-env.yaml      # Configuración no secreta del clúster
│   │   ├── network-policies.yaml   # Default-deny ingress + reglas explícitas por servicio
│   │   ├── ingress.yaml            # Ingress opcional por host (medicitas.local)
│   │   ├── databases/              # 4 StatefulSets PostgreSQL 18 aislados + PVCs
│   │   ├── redis/                  # StatefulSet Redis + PVC con contraseña y persistencia AOF
│   │   ├── keycloak/               # Deployment Keycloak + Job keycloak-seed
│   │   └── services/               # edge-gateway + 4 microservicios (Deployments, PDBs, HPAs)
│   └── overlays/
│       └── local/                  # Overlay Kind: NodePorts, ConfigMap/Secret, recursos locales
└── scripts/
    ├── deploy-local.sh             # Despliegue Bash multiplataforma (macOS / Linux / Git Bash & WSL)
    ├── deploy-local.ps1            # Despliegue nativo PowerShell en Windows
    ├── verify.sh                   # Verificación de pods y pruebas de humo multiplataforma
    ├── test-all-endpoints.mjs      # Suite E2E completa de 24 escenarios contra la API
    ├── teardown-local.sh           # Eliminación limpia del clúster (Bash)
    └── teardown-local.ps1          # Eliminación limpia del clúster (PowerShell)
```

## Configuración Kubernetes declarada

| Práctica | Implementación |
| --- | --- |
| **Base de datos por microservicio** | StatefulSets y PVCs separados para `db-clinics`, `db-users`, `db-appointments` y `db-logs` (`postgres:18-alpine`, `PGDATA=/var/lib/postgresql/18/pgdata`). |
| **Mínimo privilegio y Pod Security** | El namespace aplica Pod Security `baseline` (`warn: restricted`). Todos los pods usan `runAsNonRoot: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, `seccompProfile: RuntimeDefault`; los servicios y Redis usan `readOnlyRootFilesystem: true`. |
| **Segmentación de red** | `network-policies.yaml` declara ingress denegado por defecto con reglas permitidas. Su aplicación depende del plugin de red; los scripts no instalan ni verifican uno que imponga estas políticas. |
| **Esperas de arranque** | Los servicios usan `initContainers` (`wait-for-deps`) para esperar a PostgreSQL, Redis o Keycloak antes de arrancar; las bases copian los esquemas SQL mediante `copy-init-sql` desde `medicitas/assets`. |
| **Salud y resiliencia** | Probes de arranque/readiness/liveness en cargas persistentes, PDB, HPA y distribución de pods. `/health` de la aplicación solo comprueba liveness, no bases/identidad/caché. Los Jobs usan estado de finalización; HPA necesita API de métricas. |
| **Cero duplicación de SQL/Realm** | `deploy/docker/assets.Dockerfile` empaqueta `database/` y `keycloak/` directo desde la raíz del repo sin duplicar scripts ni realms. |
| **Iteraciones limpias** | `deploy-local.sh` y `deploy-local.ps1` eliminan cualquier clúster Kind previo llamado `medicitas` antes de crear uno nuevo para evitar conflictos de volúmenes, imágenes o puertos. |

## Prerrequisitos

Instale las siguientes herramientas y asegúrese de que Docker esté en ejecución:

- **Docker** (Docker Desktop en macOS/Windows, o Docker Engine/Desktop en Linux)
- **Kind** (`kind` CLI v0.20+)
- **kubectl** (con soporte integrado de `kubectl apply -k`)
- **Node.js >=22.18** (requerido para `test-all-endpoints.mjs` y cálculo portable de fechas en `verify.sh`)
- **curl** (usado por `verify.sh`)

> [!IMPORTANT]
> Libere los puertos locales **`3000`** y **`8080`** antes de desplegar (por ejemplo, detenga su propia pila Compose si está activa con `docker compose stop`). Kind expone estos puertos del host directamente hacia los NodePorts del clúster.

## Inicio rápido (macOS, Linux, Windows)

Ejecute desde la raíz contra un clúster descartable. Kubernetes usa
`deploy/k8s/base/configmap-env.yaml` y `deploy/k8s/overlays/local/secrets.env`;
copiar el `.env` raíz no lo configura. Los secretos versionados son ejemplos
locales, no credenciales de producción. Revise sus valores juntos, en especial
contraseña/URL de Redis y secreto administrativo de Keycloak.

Los comandos predeterminados de abajo recrean el clúster. Use las opciones de
conservación solo cuando quiera retener sus datos; no migran esquemas de base.

### macOS y Linux

```bash
chmod +x deploy/scripts/*.sh
./deploy/scripts/deploy-local.sh
```

### Windows (Git Bash o WSL2)

Asegúrese de que Docker Desktop esté iniciado:

```bash
./deploy/scripts/deploy-local.sh
```

> `deploy-local.sh` exporta automáticamente `MSYS_NO_PATHCONV=1` para que Git Bash / MSYS2 en Windows no reescriba rutas internas de contenedores al ejecutar `docker` o `kubectl`, y usa comandos portables compatibles con `bash` 3.2+ de macOS.

### Windows (PowerShell nativo)

```powershell
.\deploy\scripts\deploy-local.ps1
```

Si PowerShell bloquea la ejecución de scripts en la sesión actual:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\deploy\scripts\deploy-local.ps1
```

## Qué hace `deploy-local`

1. Verifica los CLI requeridos (`docker`, `kind`, `kubectl`) y comprueba que el daemon de Docker responda.
2. Elimina cualquier clúster Kind previo llamado `medicitas` (`kind delete cluster --name medicitas`) para garantizar una iteración limpia.
3. Crea un nuevo clúster Kind con `deploy/kind/kind-config.yaml`.
4. Construye las 6 imágenes locales:
   - `medicitas/assets:local`
   - `medicitas/edge-gateway:local`
   - `medicitas/clinics-service:local`
   - `medicitas/users-service:local`
   - `medicitas/appointments-service:local`
   - `medicitas/audit-service:local`
5. Carga las imágenes locales dentro del nodo Kind (`kind load docker-image`), e intenta precargar las imágenes base de Postgres/Redis/Keycloak si el almacenamiento de Docker local lo permite.
6. Aplica `deploy/k8s/overlays/local` mediante `kubectl apply -k`.
7. Espera a que estén listos los 4 StatefulSets de PostgreSQL, Redis, Keycloak, el Job `keycloak-seed` y los 5 Deployments de microservicios.

## Endpoints locales

| Componente | URL local | Mapeo en Kind |
| --- | --- | --- |
| **Edge Gateway (API)** | `http://localhost:3000` | Host `3000` → NodePort `30080` → `edge-gateway:3000` |
| **Salud del Gateway** | `http://localhost:3000/health` | Igual que arriba |
| **Keycloak** | `http://localhost:8080` | Host `8080` → NodePort `30880` → `keycloak:8080` |
| **OIDC Discovery** | `http://localhost:8080/realms/Sistema_Clinico/.well-known/openid-configuration` | Igual que arriba |

Los nombres DNS internos permanecen aislados dentro del namespace `medicitas` (`clinics-service:3000`, `users-service:3000`, `appointments-service:3000`, `audit-service:3000`, `db-clinics:5432`, `db-users:5432`, `db-appointments:5432`, `db-logs:5432`, `redis:6379`, `keycloak:8080`).

## Verificación

### 1. Verificación de infraestructura y smoke test

```bash
./deploy/scripts/verify.sh
```

Valida:
- Estado de todos los pods en `medicitas` (`1/1 Running` y `keycloak-seed` `Completed`)
- `/health` del Gateway, configuración OIDC de Keycloak y rechazo `401` sin token
- Login contra Keycloak para usuarios de demo (`admin.sj` y `reception.sj`)
- RBAC y enrutamiento entre microservicios (`/audit/logs` `200`/`403`, `/services/:id`, `/professionals/:id` y `/availability`)
- Claves `avail:*` en la caché de Redis

### 2. Recorrido de API (25 pasos)

```bash
node deploy/scripts/test-all-endpoints.mjs
```

El script tiene 25 pasos por el gateway. Su modo Kubernetes predeterminado usa
`kubectl exec` para salud interna y caché, y requiere contexto y namespace. El
modo Compose usa `docker compose exec`.
Obtiene tokens semilla y ejercita altas de clínica, usuario y profesional,
registro/actualización de pacientes, servicios, horarios, disponibilidad, reserva,
conflicto/validación, reprogramación/cancelación, desenlace/notas, consultas y
entrega de auditoría. Los catálogos requieren autenticación. No hay CRUD completo
para toda entidad.

Consume una reserva ya iniciada de dr.mora (804 primero; si no, busca una en los
últimos 45 días), registra su desenlace y crea una nota. Repetirlo requiere
reservas semilla elegibles; no se puede ejecutar indefinidamente. Reserva/cancelación y desenlace usan
citas distintas. No sustituye la carrera simultánea automatizada ni acredita
todas las rutas/invariantes.
Valores predeterminados: gateway 3000, Keycloak 8080, realm `Sistema_Clinico`,
cliente `integration-tests`, namespace `medicitas`; la contraseña de pruebas se
toma del entorno o del archivo de secretos del overlay.

> [!NOTE]
> `test-all-endpoints.mjs` crea usuarios, servicios, horarios y citas. Recrear el
> clúster descarta sus datos; no use el script para reiniciar un clúster compartido.

El mismo script corre contra Docker Compose con `E2E_RUNTIME=compose` (usa entonces
`docker compose exec` en vez de `kubectl exec`); `npm run test:e2e` lo hace por usted.

## Eliminación del clúster

Elimine el clúster local Kind y todos sus PVCs:

- **macOS / Linux / Git Bash / WSL**:
  ```bash
  ./deploy/scripts/teardown-local.sh
  ```
- **Windows PowerShell**:
  ```powershell
  .\deploy\scripts\teardown-local.ps1
  ```

## Solución de problemas

- **Puertos `3000` u `8080` ocupados**: Detenga sus propios procesos locales o use `docker compose stop` antes de ejecutar `deploy-local`.
- **Inspección de logs y pods**:
  ```bash
  kubectl -n medicitas get pods
  kubectl -n medicitas logs deploy/edge-gateway
  kubectl -n medicitas logs job/keycloak-seed
  ```
- **Fin de línea en Windows (errores `\r` en `.sh`)**: `deploy/.gitattributes` fuerza LF para `*.sh`. Si algún editor los convirtió a CRLF, convierta solo los scripts afectados con `dos2unix` después de revisar sus cambios; no descarte trabajo sin commit.
- **Advertencias de `kind load` con imágenes multiplataforma**: `deploy-local` muestra avisos no fatales si Docker Desktop usa índices OCI para Postgres/Redis/Keycloak; Kind descarga esas imágenes base directamente si hace falta.
