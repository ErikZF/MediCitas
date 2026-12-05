---
name: sync-bilingual-docs
description: >-
  Keep MediCitas English (*.md) and Spanish (*.es.md) documentation concise,
  accurate, and synchronized. Activate when creating, editing, or auditing
  guides in README*, docs/, or deploy/.
---

# Bilingual Documentation Sync

Maintain EN (`*.md`) and ES (`*.es.md`) documentation in lockstep with minimal prose.

## Checklist

1. **Parity**: Every maintained guide has matching `name.md` and `name.es.md` files covering the same facts, tables, commands, and caveats.
2. **Top language links**:
   - In `*.md`: `**English** · [Español](<file>.es.md)` (or `[Español](<file>.es.md)`)
   - In `*.es.md`: `[English](<file>.md) · **Español**` (or `[English](<file>.md)`)
3. **Verify against the repo**:
   - Every referenced file path, script, env var, SQL view, and CLI command must exist in the repository.
   - Do not duplicate long explanations that already live in another doc—link to the authoritative guide instead.
4. **Conciseness**: Prefer short paragraphs, bullet lists, and tables over narrative filler.
5. **Index links**: If a new guide is added, add its EN and ES links to `README.md` and `README.es.md`.
