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

GRANT SELECT ON public.clinic, public.specialty, public.service TO olap_reader;

DROP POLICY IF EXISTS clinic_olap_select_policy ON public.clinic;
CREATE POLICY clinic_olap_select_policy ON public.clinic
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS specialty_olap_select_policy ON public.specialty;
CREATE POLICY specialty_olap_select_policy ON public.specialty
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS service_olap_select_policy ON public.service;
CREATE POLICY service_olap_select_policy ON public.service
    FOR SELECT TO olap_reader USING (true);
