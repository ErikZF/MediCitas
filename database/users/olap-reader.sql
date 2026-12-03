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

-- Analytical tables only (explicitly excludes outbox)
GRANT SELECT ON public.role, public.app_user, public.professional, public.professional_specialty, public.patient TO olap_reader;

DROP POLICY IF EXISTS role_olap_select_policy ON public.role;
CREATE POLICY role_olap_select_policy ON public.role
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS app_user_olap_select_policy ON public.app_user;
CREATE POLICY app_user_olap_select_policy ON public.app_user
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS professional_olap_select_policy ON public.professional;
CREATE POLICY professional_olap_select_policy ON public.professional
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS professional_specialty_olap_select_policy ON public.professional_specialty;
CREATE POLICY professional_specialty_olap_select_policy ON public.professional_specialty
    FOR SELECT TO olap_reader USING (true);

DROP POLICY IF EXISTS patient_olap_select_policy ON public.patient;
CREATE POLICY patient_olap_select_policy ON public.patient
    FOR SELECT TO olap_reader USING (true);

DO $$
BEGIN
    IF to_regclass('public.professional_history') IS NOT NULL THEN
        GRANT SELECT ON public.professional_history TO olap_reader;
        DROP POLICY IF EXISTS professional_history_olap_select_policy ON public.professional_history;
        CREATE POLICY professional_history_olap_select_policy ON public.professional_history
            FOR SELECT TO olap_reader USING (true);
    END IF;
END
$$;
