# Superset: cuentas por clínica, RLS y configuración automática (E2-9, E2-10, E2-11, CA7)

[English](olap-superset-security.md) · **Español**

`docker compose --profile olap up --build -d` deja Superset listo sin clics en la consola: la
conexión a Spark, el dashboard de indicadores, los roles por clínica, las reglas RLS y las cuentas
de prueba. Código: `olap/superset/provision.py`, `provision_kpi_dashboard.py`,
`provision_security.py` y `verify_isolation.py`.

## Orden de arranque

| Servicio | Qué hace | Cuándo |
| --- | --- | --- |
| `warehouse-init` | Aplica `olap/warehouse/schema.sql` con Spark (`init_warehouse.py`), así las tablas y vistas existen antes del primer DAG | Una vez por `up`; repetible |
| `superset` | `db upgrade`, cuenta admin, `superset init` y el servidor web | Siempre |
| `superset-init` | `provision.py`: conexión, cinco datasets, cinco gráficos, dashboard publicado, roles, reglas RLS y cuentas de clínica | Una vez por `up`, cuando `superset` está sano |

Para aplicar la configuración otra vez, por ejemplo al cambiar las cuentas:

```bash
docker compose --profile olap run --rm superset-init
```

## Cuentas y roles

Las cuentas salen del `.env`, nunca de git:

- `SUPERSET_CLINIC_ACCOUNTS`: pares `usuario:clinic_id` separados por comas. El ejemplo usa dos
  clínicas del seed.
- `SUPERSET_CLINIC_PASSWORD`: contraseña de esas cuentas de prueba.

Cada cuenta recibe dos roles:

| Rol | Permite |
| --- | --- |
| `MediCitas Clinic Viewer` | Leer dashboards y gráficos, guardar el estado de los filtros, leer su propio perfil. Sin SQL Lab, Explore, conexiones, edición de datasets o RLS, exportaciones ni gráficos nuevos. |
| `MediCitas clinic <clinic_id>` | `datasource_access` solo a los cinco datasets de indicadores, y el dashboard de indicadores (`DASHBOARD_RBAC`). |

Cada rol de clínica tiene una regla RLS, `clinic_id = '<uuid>'`, sobre los cinco datasets. El id se
valida como UUID antes de escribirlo en la cláusula. La cuenta `admin` es del evaluador.

## Por qué se mantiene el aislamiento

- **Un filtro del dashboard no es autorización.** Superset agrega la cláusula RLS a cada consulta del
  dataset y la combina con `AND`. Un `OR 1 = 1` enviado como filtro queda dentro de sus paréntesis.
- **Sin subconsultas.** `ALLOW_ADHOC_SUBQUERY` está apagado, así que una métrica SQL no puede leer
  otra tabla.
- **Sin tablas base.** `fact_appointment` y `v_appointment_detail` no son datasets otorgados.
- **Todo dataset expuesto tiene RLS.** `wh.v_last_successful_load` ahora devuelve una fila por
  clínica con la misma hora, así que también tiene `clinic_id`.
- **Sin ruta al OLTP.** Superset solo está en `olap_net`. El volumen del warehouse y el metastore no
  se publican a los usuarios.

## Caché y frescura

- La caché de datos es `NullCache`, y los gráficos y datasets usan `cache_timeout = -1`. Cada vista
  consulta Spark Thrift Server, así que una publicación se ve en la siguiente carga y no hay nada que
  invalidar.
- Durante una publicación o una recuperación, la vista compuerta hace fallar las consultas con
  `Warehouse publication ... in progress` en vez de devolver resultados parciales
  ([publicación](olap-publication.es.md)).
- La clave de caché incluye la cláusula RLS. Si más adelante se activa una caché, la respuesta de una
  clínica no se puede servir a otra. `verify_isolation.py` comprueba que las claves difieran.
- Costo: cada vista es una consulta Spark. Es aceptable con este volumen.

## Prueba CA7

Después de una corrida del DAG que cargó al menos dos clínicas:

```bash
docker compose --profile olap run --rm --entrypoint python superset-init /app/superset_bootstrap/verify_isolation.py
```

Inicia sesión con cada cuenta de clínica e imprime un reporte JSON; cualquier falla termina con
código 1.

| Intento con una cuenta de clínica | Esperado |
| --- | --- |
| Consultar cada uno de los cinco datasets | Solo su clínica |
| Filtro `clinic_id IN (<otras clínicas>)` | Sin filas |
| `WHERE ... OR 1 = 1` | Solo su clínica |
| La misma consulta que el admin | Clave de caché distinta |
| Métrica con subconsulta sobre `fact_appointment` | Rechazada (400) |
| Dataset no otorgado, otro dashboard | Denegado |
| SQL Lab, conexiones, edición de datasets, reglas RLS, roles, gráfico nuevo, edición de dashboard | Denegado (403) |

Corrida local contra Superset 6.1.0 con las mismas vistas en PostgreSQL: pasan 67 de 67 comprobaciones,
y al borrar la regla RLS de una clínica fallan 20.

## Límites

- Las cuentas son usuarios locales de Superset, no de Keycloak, como permite la Etapa 2.
- Las cuentas de prueba comparten una contraseña.
- Una clínica nueva necesita una entrada en `SUPERSET_CLINIC_ACCOUNTS` y otra corrida de
  `superset-init`.
