# AGENT.md

Operating guide for AI agents and contributors working in **MediCitas**.

## 1. Core Principle: Simplicity First

- Always choose the **simplest design and implementation** that delivers equal or higher quality.
- Solve the stated requirement directly; avoid speculative abstractions, premature generalization, and unneeded dependencies.
- Keep code, diffs, and documentation **concise**. Prefer clear names and small, focused functions over layers of indirection.
- Preserve existing architecture and conventions unless a change explicitly requires altering them.

## 2. Repository Map

- `packages/` — Shared TypeScript libraries (`@medicitas/auth`, `@medicitas/db`, `@medicitas/http`). Build before running services or typechecks.
- `services/` — Stage 1 (OLTP) Node.js (>=22.18) + TypeScript microservices:
  - `edge-gateway` (public HTTP entry; forwards routes and `Authorization` header)
  - `clinics-service` (`clinics_db`)
  - `users-service` (`users_db`)
  - `appointments-service` (`appointments_db`, Redis availability cache)
  - `audit-service` (`logs_db`, append-only)
- `database/` — PostgreSQL 18 schemas (`init.sql`), least-privilege OLAP readers (`olap-reader.sql`), deterministic seed generator (`seed/generate.mjs`), and incremental SQL migrations (`updates/`).
- `olap/` — Stage 2 (OLAP) stack: Airflow DAGs (`airflow/dags`), PySpark ETL & tests (`spark/`), Hive Metastore (`hive/`), warehouse schema (`warehouse/`), control dataset (`control-dataset/`), and Superset dashboards (`superset/`).
- `deploy/` — Local Kubernetes (Kustomize + Kind) manifests and scripts.
- `docs/` — Bilingual guides (`*.md` English and `*.es.md` Spanish), plus Stage 2 specs, progress (`docs/etapa2/progress.md`), and evidence matrix (`docs/etapa2/pruebas.md`).
- `.agents/skills/` — Repeatable workspace skills for Stage 2 features and bilingual doc sync.

## 3. Non-Negotiable Invariants

1. **Database-per-service**: Each domain owns its database; business requests between domains use HTTP. Infrastructure exceptions are the audit relay (source `outbox` tables only, as `medicitas_relay`) and OLAP extraction (selected columns through read-only `olap_reader` accounts).
2. **Multi-tenant isolation**: Tenant data is enforced with PostgreSQL Row-Level Security (RLS) and clinic claims from verified JWTs.
3. **Zero-trust gateway**: `edge-gateway` forwards tokens; every domain service verifies the JWT and roles itself.
4. **OLAP privacy & least privilege**: Patient PII is never extracted into or stored in the OLAP raw/warehouse layers; OLAP reads through dedicated `olap-reader` roles.
5. **Idempotent pipelines & seeds**: ETL extraction/loads must be replay-safe without duplicating facts; `database/seed/generate.mjs` must stay in sync with generated `seed.sql` files (`npm run seed:check`).
6. **No secrets in git**: Never commit `.env` files, real credentials, or populated Postman environments.

## 4. Feature Goals & Metrics

Every code or documentation change must meet the measurable targets below.

### Code Features

| Dimension | Goal | Metric / Gate |
| --- | --- | --- |
| Simplicity | Minimum complexity for the required behavior | No unused abstractions, dead code, or extra dependencies without explicit justification; small, focused diff. |
| Type safety | Zero type regressions in TS workspaces | `npm run typecheck` exits `0` with no new `any` or `@ts-ignore` unless justified. |
| Correctness | Behavior verified at the lowest sufficient test level | Unit tests cover new logic/edge cases; integration or Spark tests cover DB, RLS, cache, or ETL behavior; all relevant suites pass with `0` failures. |
| Stability | Existing workflows and contracts stay unbroken | No breaking API, schema, or contract changes without updating callers, migrations, and tests in the same change. |
| Seed & schema parity | Generated seeds match source data and init schemas | `npm run seed:check` exits `0`; schema changes update both `init.sql` and `database/updates/` when applicable. |

### Documentation Features

| Dimension | Goal | Metric / Gate |
| --- | --- | --- |
| Conciseness | High signal, zero filler | Direct language; tables/lists over long prose; no duplicating information already authoritative elsewhere (link instead). |
| Accuracy | Docs reflect actual code and commands | Every referenced file path, env var, and CLI command is verified against the repo. |
| Bilingual parity | Maintained guides stay synchronized | Update both `*.md` and `*.es.md` together and keep top-of-file language links working. |
| Actionability | Readers can execute and verify without guessing | Setup/verification guides state exact prerequisites, commands, and expected outputs. |

## 5. Standard Verification Commands

Run the narrowest set that covers your change, and always run the broader gate before finishing a feature:

```bash
# Stage 1 (OLTP) — fast checks
npm run build:packages
npm run typecheck
npm run seed:check
npm test

# Stage 1 (OLTP) — full integration + Compose E2E (requires Docker)
npm run test:all
npm run test:e2e

# Stage 2 (OLAP) — PySpark & ETL test suite
npm run test:etapa2            # local Python + Java
npm run test:etapa2 -- --docker # isolated Spark container
```

## 6. Workflow & Definition of Done

1. **Inspect before editing**: Read the relevant files, tests, and [docs/etapa2/progress.md](docs/etapa2/progress.md) first; check `git status` to avoid clobbering unrelated local work.
2. **Design simply**: If two designs give the same correctness, security, and maintainability, pick the smaller one.
3. **Implement cleanly**: Keep changes scoped to one vertical slice; avoid opportunistic refactors outside the task boundary.
4. **Verify**: Run the applicable commands from Section 5 and confirm passing results (report exact commands run and any skipped checks with reason).
5. **Sync docs & progress**: Only mark items `[x]` in `docs/etapa2/progress.md` (`.es.md`) once verified; update `docs/etapa2/pruebas.md` (`.es.md`) and any affected EN + ES docs in the same change.
