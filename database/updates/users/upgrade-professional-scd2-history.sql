-- Idempotent upgrade: add SCD Type 2 change history for professional & professional_specialty in users_db.
-- Repeatable and transparent to users-service (triggers run SECURITY DEFINER).

BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS public.professional_history (
    history_id      BIGSERIAL PRIMARY KEY,
    clinic_id       UUID         NOT NULL,
    professional_id UUID         NOT NULL,
    full_name       VARCHAR(128) NOT NULL,
    is_active       BOOLEAN      NOT NULL,
    specialty_ids   UUID[]       NOT NULL,
    valid_from      TIMESTAMPTZ  NOT NULL,
    valid_to        TIMESTAMPTZ,
    CHECK (valid_to IS NULL OR valid_to > valid_from)
);

CREATE INDEX IF NOT EXISTS idx_professional_history_lookup
    ON public.professional_history (clinic_id, professional_id, valid_from);

CREATE UNIQUE INDEX IF NOT EXISTS idx_professional_history_current
    ON public.professional_history (clinic_id, professional_id)
    WHERE valid_to IS NULL;

ALTER TABLE public.professional_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.professional_history FORCE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION public.record_professional_version(
    p_clinic_id UUID,
    p_professional_id UUID
) RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_full_name     VARCHAR(128);
    v_is_active     BOOLEAN;
    v_specialty_ids UUID[];
    v_open          RECORD;
    v_now           TIMESTAMPTZ := clock_timestamp();
BEGIN
    SELECT p.full_name, p.is_active
      INTO v_full_name, v_is_active
      FROM public.professional p
     WHERE p.clinic_id = p_clinic_id AND p.professional_id = p_professional_id;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    SELECT COALESCE(array_agg(ps.specialty_id ORDER BY ps.specialty_id), ARRAY[]::uuid[])
      INTO v_specialty_ids
      FROM public.professional_specialty ps
     WHERE ps.clinic_id = p_clinic_id AND ps.professional_id = p_professional_id;

    SELECT history_id, full_name, is_active, specialty_ids, valid_from
      INTO v_open
      FROM public.professional_history
     WHERE clinic_id = p_clinic_id
       AND professional_id = p_professional_id
       AND valid_to IS NULL
     FOR UPDATE;

    IF NOT FOUND THEN
        INSERT INTO public.professional_history (
            clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to
        ) VALUES (
            p_clinic_id, p_professional_id, v_full_name, v_is_active, v_specialty_ids, v_now, NULL
        );
        RETURN;
    END IF;

    -- No-op when nothing changed
    IF v_open.full_name = v_full_name
       AND v_open.is_active = v_is_active
       AND v_open.specialty_ids = v_specialty_ids THEN
        RETURN;
    END IF;

    -- Coalesce multiple specialty inserts/deletes within the same millisecond/transaction
    IF v_now <= v_open.valid_from THEN
        UPDATE public.professional_history
           SET full_name = v_full_name,
               is_active = v_is_active,
               specialty_ids = v_specialty_ids
         WHERE history_id = v_open.history_id;
        RETURN;
    END IF;

    UPDATE public.professional_history
       SET valid_to = v_now
     WHERE history_id = v_open.history_id;

    INSERT INTO public.professional_history (
        clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to
    ) VALUES (
        p_clinic_id, p_professional_id, v_full_name, v_is_active, v_specialty_ids, v_now, NULL
    );
END;
$$;

CREATE OR REPLACE FUNCTION public.trg_fn_professional_scd2() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    PERFORM public.record_professional_version(NEW.clinic_id, NEW.professional_id);
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION public.trg_fn_professional_specialty_scd2() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM public.record_professional_version(OLD.clinic_id, OLD.professional_id);
        RETURN OLD;
    END IF;
    PERFORM public.record_professional_version(NEW.clinic_id, NEW.professional_id);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_professional_scd2 ON public.professional;
CREATE TRIGGER trg_professional_scd2
AFTER INSERT OR UPDATE ON public.professional
FOR EACH ROW EXECUTE FUNCTION public.trg_fn_professional_scd2();

DROP TRIGGER IF EXISTS trg_professional_specialty_scd2 ON public.professional_specialty;
CREATE TRIGGER trg_professional_specialty_scd2
AFTER INSERT OR UPDATE OR DELETE ON public.professional_specialty
FOR EACH ROW EXECUTE FUNCTION public.trg_fn_professional_specialty_scd2();

-- Backfill initial open version for existing professionals using epoch start so all historical facts match
INSERT INTO public.professional_history (
    clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to
)
SELECT
    p.clinic_id,
    p.professional_id,
    p.full_name,
    p.is_active,
    COALESCE(array_agg(ps.specialty_id ORDER BY ps.specialty_id) FILTER (WHERE ps.specialty_id IS NOT NULL), ARRAY[]::uuid[]),
    TIMESTAMPTZ '1970-01-01 00:00:00+00',
    NULL
FROM public.professional p
LEFT JOIN public.professional_specialty ps
  ON ps.clinic_id = p.clinic_id AND ps.professional_id = p.professional_id
WHERE NOT EXISTS (
    SELECT 1 FROM public.professional_history h
    WHERE h.clinic_id = p.clinic_id AND h.professional_id = p.professional_id
)
GROUP BY p.clinic_id, p.professional_id, p.full_name, p.is_active;

DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'olap_reader') THEN
        GRANT SELECT ON public.professional_history TO olap_reader;
        DROP POLICY IF EXISTS professional_history_olap_select_policy ON public.professional_history;
        CREATE POLICY professional_history_olap_select_policy ON public.professional_history
            FOR SELECT TO olap_reader USING (true);
    END IF;
END
$$;

COMMIT;
