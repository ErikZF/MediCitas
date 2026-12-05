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

GRANT SELECT (clinic_id, appointment_id, professional_id, service_id, status, starts_at, ends_at,
              duration_minutes, rescheduled_from_id, created_at, status_changed_at, updated_at,
              version, change_seq)
    ON public.appointment TO olap_reader;
GRANT EXECUTE ON FUNCTION public.etl_freeze_cut() TO olap_reader;

DROP POLICY IF EXISTS working_hours_olap_select_policy ON public.working_hours;
DROP POLICY IF EXISTS schedule_block_olap_select_policy ON public.schedule_block;
DROP POLICY IF EXISTS professional_service_olap_select_policy ON public.professional_service;
DROP POLICY IF EXISTS appointment_olap_select_policy ON public.appointment;
CREATE POLICY appointment_olap_select_policy ON public.appointment FOR SELECT TO olap_reader USING (true);
