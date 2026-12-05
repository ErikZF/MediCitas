---
name: etapa2-feature
description: >-
  End-to-end workflow for implementing, verifying, and recording progress on a
  Stage 2 (OLAP) requirement or acceptance criterion in MediCitas. Activate when
  working on any E2-*, CA*, SCD2, or OLAP deliverable.
---

# Stage 2 Feature Workflow

Follow [AGENT.md](../../../AGENT.md) and keep every change small, simple, and evidence-backed.

## 1. Scope the Slice

1. Read `docs/etapa2/progress.md` and `docs/etapa2/pruebas.md` to confirm the target requirement (`E2-*`, `CA*`, or `SCD2`) and its current status.
2. Confirm the simplest design that satisfies the requirement without violating MediCitas invariants (no PII in OLAP, Parquet + Hive Metastore warehouse, idempotent replay, Stage 1 OLTP unbroken).

## 2. Implement

1. Keep the change focused on a single requirement/gap (one vertical slice).
2. Add or update automated tests alongside the code:
   - PySpark/ETL logic → `olap/spark/tests/`
   - OLTP/E2E or Superset checks → `olap/spark/scripts/` or service tests
3. Never hardcode credentials or commit generated data volumes.

## 3. Verify (Evidence Gate)

Run the narrowest relevant test suite first, then the broader Stage 2 / Stage 1 gate:

```bash
# Stage 2 (OLAP)
npm run test:etapa2            # or: npm run test:etapa2 -- --docker

# If any OLTP / shared package / SQL schema changed
npm run typecheck
npm run seed:check
npm test
```

Capture exact command(s) run and pass/fail counts. If a live-stack check could not run, state why explicitly.

## 4. Update Progress & Evidence in the Same Change

1. Flip an item to `[x]` in **both** `docs/etapa2/progress.md` and `docs/etapa2/progress.es.md` **only** when the verification gate passed; otherwise use `[~]` and note what remains.
2. Update the requirement–test–evidence row in **both** `docs/etapa2/pruebas.md` and `docs/etapa2/pruebas.es.md` with the exact test file or script path.
3. Keep any new or edited documentation concise and bilingual (use the `sync-bilingual-docs` skill if docs changed substantially).
