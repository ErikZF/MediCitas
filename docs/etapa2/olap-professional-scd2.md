# Professional Archive & History (SCD Type 2)

**English** · [Español](olap-professional-scd2.es.md)

Slowly Changing Dimension Type 2 (SCD2) versioning for `wh.dim_professional`, tracking professional specialty and profile changes in `users_db` so every appointment preserves the exact specialties the professional held when the appointment was created.

## How It Works

1. **OLTP Change Archive (`users_db` default schema)**:
   - Table `public.professional_history` (defined directly in `database/users/init.sql`) stores immutable `[valid_from, valid_to)` intervals (`valid_to IS NULL` for the current version) with `full_name`, `is_active`, and sorted `specialty_ids`.
   - `SECURITY DEFINER` triggers on `public.professional` and `public.professional_specialty` automatically initialize v1 from `1970-01-01T00:00:00Z`, coalesce same-transaction specialty writes, and close the previous version (`valid_to = clock_timestamp()`) while opening a new version whenever specialties, name, or active status change.
   - `olap_reader` gets read-only `SELECT` access via RLS policy (`USING (true)`) directly in `database/users/olap-reader.sql`.
2. **PySpark Extraction & SCD2 Validation**:
   - `extract_dimensions.py` extracts `public.professional_history` when available (falling back to snapshot diffing via `merge_professional_scd2` otherwise).
   - `medicitas_etl/warehouse/scd2.py` enforces SCD2 invariants (`valid_to > valid_from`, no overlapping intervals, at most one `is_current = true` row per professional).
3. **Point-in-Time Fact Association**:
   - `wh.fact_appointment` joins to `wh.dim_professional` using:
     `created_at >= valid_from AND (valid_to IS NULL OR created_at < valid_to)`.
   - `wh.v_appointment_detail` exposes `professional_specialty_ids`, `professional_valid_from`, and `professional_valid_to`.

## Existing `users_db` volumes

`init.sql` only runs on an empty volume. A volume created before this change has no
`professional_history`, or has it empty for the seed professionals, so the first specialty change
creates a single version and the before/after appointments cannot point to different versions.
[`upgrade-professional-history.sql`](../../database/updates/users/upgrade-professional-history.sql)
creates the table, functions and triggers, and opens one initial version for each professional
that has none. It can run again without changes. Then apply `olap-reader.sql` so the ETL account
can read the table:

```powershell
foreach ($f in 'updates/users/upgrade-professional-history.sql', 'users/olap-reader.sql') {
  Get-Content "database/$f" -Raw | docker compose exec -T db_users sh -c 'psql -v ON_ERROR_STOP=1 -U $POSTGRES_USER -d $POSTGRES_DB'
}
```

## Verification

```bash
# 1. Run PySpark unit tests
docker run --rm -v "$PWD/olap/spark:/work" -w /work medicitas-airflow:latest \
  bash -c "pip install -q pytest && PYTHONPATH=jobs pytest -v tests/test_professional_scd2.py"

# 2. Run live End-to-End SCD2 verification (books before/after specialty change & verifies warehouse)
node olap/spark/scripts/verify_scd2_e2e.mjs
```
