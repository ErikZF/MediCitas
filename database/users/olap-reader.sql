DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'olap_reader') THEN
        CREATE ROLE olap_reader;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO olap_reader', current_database());
END
$$;

ALTER ROLE olap_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 10;
ALTER ROLE olap_reader SET default_transaction_read_only = on;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM olap_reader;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM olap_reader;
REVOKE CREATE ON SCHEMA public FROM olap_reader;
GRANT USAGE ON SCHEMA public TO olap_reader;

GRANT SELECT (clinic_id, professional_id, full_name, is_active) ON public.professional TO olap_reader;
GRANT SELECT (clinic_id, professional_id, specialty_id) ON public.professional_specialty TO olap_reader;

DROP POLICY IF EXISTS role_olap_select_policy ON public.role;
DROP POLICY IF EXISTS app_user_olap_select_policy ON public.app_user;
DROP POLICY IF EXISTS patient_olap_select_policy ON public.patient;
DROP POLICY IF EXISTS professional_olap_select_policy ON public.professional;
CREATE POLICY professional_olap_select_policy ON public.professional FOR SELECT TO olap_reader USING (true);
DROP POLICY IF EXISTS professional_specialty_olap_select_policy ON public.professional_specialty;
CREATE POLICY professional_specialty_olap_select_policy ON public.professional_specialty FOR SELECT TO olap_reader USING (true);

DO $$
BEGIN
    IF to_regclass('public.professional_history') IS NOT NULL THEN
        GRANT SELECT (clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to)
            ON public.professional_history TO olap_reader;
        DROP POLICY IF EXISTS professional_history_olap_select_policy ON public.professional_history;
        CREATE POLICY professional_history_olap_select_policy ON public.professional_history
            FOR SELECT TO olap_reader USING (true);
    END IF;
END
$$;
