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

GRANT SELECT (clinic_id, identifier, name, time_zone, is_active) ON public.clinic TO olap_reader;
GRANT SELECT (specialty_id, name) ON public.specialty TO olap_reader;
GRANT SELECT (clinic_id, service_id, specialty_id, name, duration_minutes, is_active) ON public.service TO olap_reader;

DROP POLICY IF EXISTS clinic_olap_select_policy ON public.clinic;
CREATE POLICY clinic_olap_select_policy ON public.clinic FOR SELECT TO olap_reader USING (true);
DROP POLICY IF EXISTS specialty_olap_select_policy ON public.specialty;
CREATE POLICY specialty_olap_select_policy ON public.specialty FOR SELECT TO olap_reader USING (true);
DROP POLICY IF EXISTS service_olap_select_policy ON public.service;
CREATE POLICY service_olap_select_policy ON public.service FOR SELECT TO olap_reader USING (true);
