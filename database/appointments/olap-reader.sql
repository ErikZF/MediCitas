-- Least-privilege read-only role for OLAP batch extraction (Airflow / PySpark).
-- Runs after init.sql (alphabetical order in /docker-entrypoint-initdb.d/).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'olap_reader') THEN
        CREATE ROLE olap_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
            PASSWORD 'olap_reader_password';
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO olap_reader', current_database());
END
$$;

GRANT USAGE ON SCHEMA public TO olap_reader;

-- Analytical tables only (explicitly excludes clinical_note, outbox, idempotency_keys)
GRANT SELECT ON public.working_hours, public.schedule_block, public.professional_service, public.appointment TO olap_reader;

DROP POLICY IF EXISTS working_hours_olap_select_policy ON public.working_hours;
CREATE POLICY working_hours_olap_select_policy ON public.working_hours
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS schedule_block_olap_select_policy ON public.schedule_block;
CREATE POLICY schedule_block_olap_select_policy ON public.schedule_block
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS professional_service_olap_select_policy ON public.professional_service;
CREATE POLICY professional_service_olap_select_policy ON public.professional_service
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS appointment_olap_select_policy ON public.appointment;
CREATE POLICY appointment_olap_select_policy ON public.appointment
    FOR SELECT TO olap_reader USING (true);

GRANT EXECUTE ON FUNCTION public.etl_freeze_cut() TO olap_reader;
