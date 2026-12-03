# Professional Archive & History (SCD Type 2)

**English** · [Español](olap-professional-scd2.es.md)

Slowly Changing Dimension Type 2 (SCD2) versioning for `wh.dim_professional`, tracking professional specialty and profile changes in `users_db` so every appointment preserves the exact specialties the professional held when the appointment was created.

## How It Works

1. **OLTP Change Archive (`users_db`)**:
   - Table `public.professional_history` stores immutable `[valid_from, valid_to)` intervals (`valid_to IS NULL` for the current version) with `full_name`, `is_active`, and sorted `specialty_ids`.
   - `SECURITY DEFINER` triggers on `public.professional` and `public.professional_specialty` automatically close the previous version (`valid_to = clock_timestamp()`) and open a new version whenever specialties, name, or active status change.
   - `database/updates/users/upgrade-professional-scd2-history.sql` upgrades existing databases idempotently and backfills existing professionals from `1970-01-01T00:00:00Z`.
   - `olap_reader` has read-only `SELECT` access via RLS policy (`USING (true)`).
2. **PySpark Extraction & SCD2 Validation**:
   - `extract_dimensions.py` extracts `public.professional_history` when available (falling back to snapshot diffing via `merge_professional_scd2` otherwise).
   - `medicitas_etl/warehouse/scd2.py` enforces SCD2 invariants (`valid_to > valid_from`, no overlapping intervals, at most one `is_current = true` row per professional).
3. **Point-in-Time Fact Association**:
   - `wh.fact_appointment` joins to `wh.dim_professional` using:
     `created_at >= valid_from AND (valid_to IS NULL OR created_at < valid_to)`.
   - `wh.v_appointment_detail` exposes `professional_specialty_ids`, `professional_valid_from`, and `professional_valid_to`.

## Verification

```bash
# 1. Apply idempotent SCD2 upgrade to an existing users_db
docker compose exec -T db_users sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < database/updates/users/upgrade-professional-scd2-history.sql

# 2. Run PySpark unit tests
docker run --rm -v "$PWD/olap/spark:/work" -w /work medicitas-airflow:latest \
  bash -c "pip install -q pytest && PYTHONPATH=jobs pytest -v tests/test_professional_scd2.py"

# 3. Run live End-to-End SCD2 verification (books before/after specialty change & verifies warehouse)
node olap/spark/scripts/verify_scd2_e2e.mjs
```
