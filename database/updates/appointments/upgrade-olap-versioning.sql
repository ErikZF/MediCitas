BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE SEQUENCE IF NOT EXISTS public.appointment_change_seq AS BIGINT;

ALTER TABLE public.appointment ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;
ALTER TABLE public.appointment ALTER COLUMN version DROP DEFAULT;
ALTER TABLE public.appointment ADD COLUMN IF NOT EXISTS change_seq BIGINT;

ALTER TABLE public.appointment DISABLE TRIGGER USER;

WITH ordered AS (
    SELECT clinic_id, appointment_id,
           row_number() OVER (ORDER BY updated_at, clinic_id, appointment_id) AS rn
    FROM public.appointment
    WHERE change_seq IS NULL
), base AS (
    SELECT COALESCE(max(change_seq), 0) AS last FROM public.appointment
)
UPDATE public.appointment a
SET change_seq = base.last + ordered.rn
FROM ordered, base
WHERE a.clinic_id = ordered.clinic_id AND a.appointment_id = ordered.appointment_id;

ALTER TABLE public.appointment ENABLE TRIGGER USER;

SELECT setval('public.appointment_change_seq', m, true)
FROM (SELECT GREATEST(max(change_seq), pg_sequence_last_value('public.appointment_change_seq')) AS m
      FROM public.appointment) s
WHERE m IS NOT NULL;

ALTER TABLE public.appointment ALTER COLUMN change_seq SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_appointment_change_seq ON public.appointment (change_seq);

CREATE OR REPLACE FUNCTION public.stamp_appointment_version() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.version := 1;
    ELSE
        NEW.version := OLD.version + 1;
    END IF;
    NEW.change_seq := nextval('public.appointment_change_seq');
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_appointment_version ON public.appointment;
CREATE TRIGGER trg_appointment_version
BEFORE INSERT OR UPDATE ON public.appointment
FOR EACH ROW EXECUTE FUNCTION public.stamp_appointment_version();

CREATE OR REPLACE FUNCTION public.etl_freeze_cut() RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public SET lock_timeout = '5s' AS $$
DECLARE
    cut bigint;
BEGIN
    LOCK TABLE public.appointment IN SHARE MODE;
    SELECT COALESCE(max(change_seq), 0) INTO cut FROM public.appointment;
    RETURN cut;
END;
$$;

REVOKE ALL ON FUNCTION public.etl_freeze_cut() FROM PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'olap_reader') THEN
        GRANT EXECUTE ON FUNCTION public.etl_freeze_cut() TO olap_reader;
    END IF;
END
$$;

COMMIT;

ANALYZE public.appointment;
