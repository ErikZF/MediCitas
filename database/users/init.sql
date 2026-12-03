-- =====================================================================
-- MediCitas - Users Database - Microservice: Users
-- Engine: PostgreSQL 18
-- =====================================================================

-- --------------------------------------------------------------------
-- Context & RLS Helper Functions
-- --------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app_current_clinic_id() RETURNS uuid AS $$
BEGIN
    RETURN NULLIF(current_setting('app.current_clinic_id', true), '')::uuid;
EXCEPTION
    WHEN OTHERS THEN RETURN NULL;
END;
$$ LANGUAGE plpgsql STABLE;

CREATE OR REPLACE FUNCTION app_current_user_id() RETURNS uuid AS $$
BEGIN
    RETURN NULLIF(current_setting('app.current_user_id', true), '')::uuid;
EXCEPTION
    WHEN OTHERS THEN RETURN NULL;
END;
$$ LANGUAGE plpgsql STABLE;

CREATE OR REPLACE FUNCTION app_current_role() RETURNS text AS $$
BEGIN
    RETURN NULLIF(current_setting('app.current_role', true), '');
EXCEPTION
    WHEN OTHERS THEN RETURN NULL;
END;
$$ LANGUAGE plpgsql STABLE;

CREATE OR REPLACE FUNCTION app_current_professional_id() RETURNS uuid AS $$
BEGIN
    RETURN NULLIF(current_setting('app.current_professional_id', true), '')::uuid;
EXCEPTION
    WHEN OTHERS THEN RETURN NULL;
END;
$$ LANGUAGE plpgsql STABLE;

CREATE OR REPLACE FUNCTION app_is_platform_admin() RETURNS boolean AS $$
BEGIN
    RETURN COALESCE(current_setting('app.current_role', true) = 'platform_admin', false);
EXCEPTION
    WHEN OTHERS THEN RETURN false;
END;
$$ LANGUAGE plpgsql STABLE;

CREATE OR REPLACE FUNCTION app_set_session_context(
    p_clinic_id uuid,
    p_user_id uuid,
    p_role text,
    p_professional_id uuid DEFAULT NULL,
    p_is_local boolean DEFAULT true
) RETURNS void AS $$
BEGIN
    PERFORM set_config('app.current_clinic_id', COALESCE(p_clinic_id::text, ''), p_is_local);
    PERFORM set_config('app.current_user_id', COALESCE(p_user_id::text, ''), p_is_local);
    PERFORM set_config('app.current_role', COALESCE(p_role, ''), p_is_local);
    PERFORM set_config('app.current_professional_id', COALESCE(p_professional_id::text, ''), p_is_local);
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION app_reset_session_context() RETURNS void AS $$
BEGIN
    PERFORM set_config('app.current_clinic_id', '', false);
    PERFORM set_config('app.current_user_id', '', false);
    PERFORM set_config('app.current_role', '', false);
    PERFORM set_config('app.current_professional_id', '', false);
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------
-- role: system roles
-- ---------------------------------------------------------------------
CREATE TABLE role (
    role_code   VARCHAR(32)  PRIMARY KEY,
    description VARCHAR(128) NOT NULL
);

INSERT INTO role (role_code, description) VALUES
    ('platform_admin', 'Platform administrator: registers clinics, no access to clinical data'),
    ('clinic_admin',   'Clinic administrator: users, professionals, services and audit log'),
    ('receptionist',   'Reception: patients and appointment schedule'),
    ('professional',   'Health professional: own schedule and clinical notes');

-- ---------------------------------------------------------------------
-- app_user: link between the Keycloak identity and the domain
-- Credentials live in Keycloak. platform_admin is the only role without clinic.
-- clinic_id is a logical reference to the Clinics microservice.
-- ---------------------------------------------------------------------
CREATE TABLE app_user (
    app_user_id  UUID PRIMARY KEY DEFAULT uuidv7(),
    keycloak_sub TEXT        NOT NULL UNIQUE,                  -- "sub" claim of the token
    clinic_id    UUID,                                         -- Logical reference to Clinics Service (NULL only for platform_admin)
    role_code    VARCHAR(32) NOT NULL REFERENCES role (role_code),
    is_active    BOOLEAN     NOT NULL DEFAULT TRUE,            -- logical deletion
    CHECK ((role_code = 'platform_admin') = (clinic_id IS NULL))
);

CREATE INDEX idx_app_user_clinic_id ON app_user (clinic_id);

-- ---------------------------------------------------------------------
-- professional: healthcare professionals linked to app_user
-- ---------------------------------------------------------------------
CREATE TABLE professional (
    professional_id UUID NOT NULL DEFAULT uuidv7(),
    clinic_id       UUID         NOT NULL,                     -- Logical reference to Clinics Service
    app_user_id     UUID         NOT NULL REFERENCES app_user (app_user_id),
    full_name       VARCHAR(128) NOT NULL,
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    PRIMARY KEY (clinic_id, professional_id),
    UNIQUE (clinic_id, app_user_id)
);

CREATE INDEX idx_professional_clinic_id ON professional (clinic_id);

-- ---------------------------------------------------------------------
-- professional_specialty: a professional may have several specialties (N:M)
-- specialty_id is a logical reference to the specialty catalog in Clinics Service
-- ---------------------------------------------------------------------
CREATE TABLE professional_specialty (
    professional_id UUID NOT NULL,
    specialty_id    UUID NOT NULL,                              -- Logical reference to Clinics Service
    clinic_id       UUID NOT NULL,                              -- Logical reference to Clinics Service
    PRIMARY KEY (clinic_id, professional_id, specialty_id),
    FOREIGN KEY (clinic_id, professional_id)
        REFERENCES professional (clinic_id, professional_id)
        ON DELETE CASCADE
);

CREATE INDEX idx_professional_specialty_specialty_id ON professional_specialty (specialty_id);
CREATE INDEX idx_professional_specialty_clinic_id ON professional_specialty (clinic_id);

-- ---------------------------------------------------------------------
-- patient: clinic patient registry
-- clinic_id is a logical reference to Clinics Service
-- ---------------------------------------------------------------------
CREATE TABLE patient (
    patient_id     UUID NOT NULL DEFAULT uuidv7(),
    clinic_id      UUID         NOT NULL,                      -- Logical reference to Clinics Service
    identification VARCHAR(32)  NOT NULL,                      -- national id / passport
    full_name      VARCHAR(128) NOT NULL,
    birth_date     DATE         NOT NULL,
    phone          VARCHAR(32),
    email          VARCHAR(128),
    PRIMARY KEY (clinic_id, patient_id),
    UNIQUE (clinic_id, identification)
);

CREATE INDEX idx_patient_clinic_id ON patient (clinic_id);

-- =====================================================================
-- Row Level Security (RLS) - Users Service
-- =====================================================================

-- 1. role (Global catalog)
ALTER TABLE role ENABLE ROW LEVEL SECURITY;
ALTER TABLE role FORCE ROW LEVEL SECURITY;

CREATE POLICY role_select_policy ON role
    FOR SELECT
    USING (true);

CREATE POLICY role_write_policy ON role
    FOR ALL
    USING (false)
    WITH CHECK (false);

-- 2. app_user
ALTER TABLE app_user ENABLE ROW LEVEL SECURITY;
ALTER TABLE app_user FORCE ROW LEVEL SECURITY;

CREATE POLICY app_user_select_policy ON app_user
    FOR SELECT
    USING (
        app_is_platform_admin()
        OR clinic_id = app_current_clinic_id()
        OR app_user_id = app_current_user_id()
    );

CREATE POLICY app_user_insert_policy ON app_user
    FOR INSERT
    WITH CHECK (
        (app_is_platform_admin() AND role_code = 'platform_admin' AND clinic_id IS NULL)
        OR (app_current_role() = 'clinic_admin' AND clinic_id = app_current_clinic_id() AND role_code <> 'platform_admin')
    );

CREATE POLICY app_user_update_policy ON app_user
    FOR UPDATE
    USING (
        app_is_platform_admin()
        OR (app_current_role() = 'clinic_admin' AND clinic_id = app_current_clinic_id() AND role_code <> 'platform_admin')
        OR app_user_id = app_current_user_id()
    )
    WITH CHECK (
        app_is_platform_admin()
        OR (app_current_role() = 'clinic_admin' AND clinic_id = app_current_clinic_id() AND role_code <> 'platform_admin')
    );

CREATE POLICY app_user_delete_policy ON app_user
    FOR DELETE
    USING (false);

-- 3. professional
ALTER TABLE professional ENABLE ROW LEVEL SECURITY;
ALTER TABLE professional FORCE ROW LEVEL SECURITY;

CREATE POLICY professional_select_policy ON professional
    FOR SELECT
    USING (app_is_platform_admin() OR clinic_id = app_current_clinic_id());

CREATE POLICY professional_insert_policy ON professional
    FOR INSERT
    WITH CHECK (
        app_is_platform_admin()
        OR (app_current_role() = 'clinic_admin' AND clinic_id = app_current_clinic_id())
    );

CREATE POLICY professional_update_policy ON professional
    FOR UPDATE
    USING (
        app_is_platform_admin()
        OR (app_current_role() = 'clinic_admin' AND clinic_id = app_current_clinic_id())
        OR (app_current_role() = 'professional' AND clinic_id = app_current_clinic_id() AND app_user_id = app_current_user_id())
    )
    WITH CHECK (
        app_is_platform_admin()
        OR (app_current_role() = 'clinic_admin' AND clinic_id = app_current_clinic_id())
        OR (app_current_role() = 'professional' AND clinic_id = app_current_clinic_id() AND app_user_id = app_current_user_id())
    );

CREATE POLICY professional_delete_policy ON professional
    FOR DELETE
    USING (false);

-- 4. professional_specialty
ALTER TABLE professional_specialty ENABLE ROW LEVEL SECURITY;
ALTER TABLE professional_specialty FORCE ROW LEVEL SECURITY;

CREATE POLICY prof_spec_select_policy ON professional_specialty
    FOR SELECT
    USING (
        app_is_platform_admin()
        OR
        professional_specialty.clinic_id = app_current_clinic_id()
    );

CREATE POLICY prof_spec_modify_policy ON professional_specialty
    FOR ALL
    USING (
        app_is_platform_admin()
        OR (
            app_current_role() = 'clinic_admin'
            AND
            clinic_id = app_current_clinic_id()
        )
    )
    WITH CHECK (
        app_is_platform_admin()
        OR (
            app_current_role() = 'clinic_admin'
            AND
            clinic_id = app_current_clinic_id()
        )
    );

-- 5. patient (Sensitive domain data - Strict tenant isolation I5, platform_admin has NO access)
ALTER TABLE patient ENABLE ROW LEVEL SECURITY;
ALTER TABLE patient FORCE ROW LEVEL SECURITY;

CREATE POLICY patient_select_policy ON patient
    FOR SELECT
    USING (
        clinic_id = app_current_clinic_id()
        AND app_current_role() IN ('clinic_admin', 'receptionist', 'professional')
    );

CREATE POLICY patient_insert_policy ON patient
    FOR INSERT
    WITH CHECK (
        clinic_id = app_current_clinic_id()
        AND app_current_role() IN ('clinic_admin', 'receptionist')
    );

CREATE POLICY patient_update_policy ON patient
    FOR UPDATE
    USING (
        clinic_id = app_current_clinic_id()
        AND app_current_role() IN ('clinic_admin', 'receptionist')
    )
    WITH CHECK (
        clinic_id = app_current_clinic_id()
        AND app_current_role() IN ('clinic_admin', 'receptionist')
    );

CREATE POLICY patient_delete_policy ON patient
    FOR DELETE
    USING (false);

-- --------------------------------------------------------------------
-- Database Roles
-- --------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'db_admin') THEN
        CREATE ROLE db_admin;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'db_receptionist') THEN
        CREATE ROLE db_receptionist;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'db_professional') THEN
        CREATE ROLE db_professional;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'medicitas_app') THEN
        CREATE ROLE medicitas_app;
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT db_admin, db_receptionist, db_professional, medicitas_app TO %I', CURRENT_USER);
END
$$;

GRANT USAGE ON SCHEMA public TO db_admin, db_receptionist, db_professional, medicitas_app;

GRANT SELECT ON role TO db_admin, db_receptionist, db_professional, medicitas_app;
GRANT SELECT, INSERT, UPDATE ON app_user, professional, patient TO db_admin;
GRANT SELECT, INSERT, UPDATE, DELETE ON professional_specialty TO db_admin;

GRANT SELECT ON app_user, professional, professional_specialty TO db_receptionist;
GRANT SELECT, INSERT, UPDATE ON patient TO db_receptionist;

GRANT SELECT ON professional_specialty, patient TO db_professional;
GRANT SELECT, UPDATE ON app_user, professional TO db_professional;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO medicitas_app;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO db_admin, db_receptionist, db_professional, medicitas_app;

-- outbox: RF18 contact audit events for the new users database.
-- N10 owns relay delivery and its separate consumer permissions.

CREATE TABLE public.outbox (
    event_id UUID NOT NULL DEFAULT uuidv7(),
    clinic_id UUID NOT NULL,
    aggregate_id UUID NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    PRIMARY KEY (clinic_id, event_id)
);

ALTER TABLE public.outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.outbox FORCE ROW LEVEL SECURITY;

CREATE POLICY outbox_insert_policy ON public.outbox
    FOR INSERT TO medicitas_app, db_admin, db_receptionist, db_professional
    WITH CHECK (
        clinic_id = app_current_clinic_id()
        AND app_current_role()
            IN ('clinic_admin', 'receptionist', 'professional')
    );

-- Each database role of the matrix (db_admin, db_receptionist, db_professional)
-- records the audit events of what it does; none of them can read or change the queue.
REVOKE ALL ON public.outbox FROM PUBLIC, medicitas_app, db_admin, db_receptionist, db_professional;
GRANT INSERT ON public.outbox TO medicitas_app, db_admin, db_receptionist, db_professional;

-- The audit relay (audit-service) reads and marks the events of every clinic.
-- It only ever runs as medicitas_relay, which cannot touch any other table.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'medicitas_relay') THEN
        CREATE ROLE medicitas_relay;
    END IF;
    EXECUTE format('GRANT medicitas_relay TO %I', CURRENT_USER);
END
$$;

GRANT USAGE ON SCHEMA public TO medicitas_relay;
GRANT SELECT, UPDATE (published_at) ON public.outbox TO medicitas_relay;

CREATE POLICY outbox_relay_select_policy ON public.outbox
    FOR SELECT TO medicitas_relay
    USING (true);

CREATE POLICY outbox_relay_update_policy ON public.outbox
    FOR UPDATE TO medicitas_relay
    USING (true)
    WITH CHECK (true);
BEGIN;
-- Existing rows keep their original ownership and roles.
ALTER TABLE public.app_user ADD COLUMN IF NOT EXISTS is_first_admin boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS app_user_first_admin_per_clinic
    ON public.app_user (clinic_id) WHERE is_first_admin;

CREATE OR REPLACE FUNCTION public.app_clinic_has_users(target uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog, public AS $$
    SELECT EXISTS (SELECT 1 FROM public.app_user WHERE clinic_id = target);
$$;

DROP POLICY IF EXISTS app_user_first_admin_insert ON public.app_user;
CREATE POLICY app_user_first_admin_insert ON public.app_user FOR INSERT TO medicitas_app, db_admin
WITH CHECK (app_is_platform_admin() AND app_current_clinic_id() IS NULL
    AND clinic_id IS NOT NULL AND role_code = 'clinic_admin' AND is_first_admin
    AND NOT public.app_clinic_has_users(clinic_id));
COMMIT;

-- ---------------------------------------------------------------------
-- professional_history: SCD Type 2 archive for OLAP dim_professional
-- Tracks specialty, full_name, and is_active changes transparently.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.professional_history (
    history_id      BIGSERIAL PRIMARY KEY,
    clinic_id       UUID         NOT NULL,
    professional_id UUID         NOT NULL,
    full_name       VARCHAR(128) NOT NULL,
    is_active       BOOLEAN      NOT NULL,
    specialty_ids   UUID[]       NOT NULL,
    valid_from      TIMESTAMPTZ  NOT NULL,
    valid_to        TIMESTAMPTZ,
    last_txid       BIGINT       NOT NULL DEFAULT pg_current_xact_id()::text::bigint,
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
    v_txid          BIGINT      := pg_current_xact_id()::text::bigint;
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

    SELECT history_id, full_name, is_active, specialty_ids, valid_from, last_txid
      INTO v_open
      FROM public.professional_history
     WHERE clinic_id = p_clinic_id
       AND professional_id = p_professional_id
       AND valid_to IS NULL
     FOR UPDATE;

    -- Initial version starts at epoch so historical/seeded appointments created before the first change always match v1
    IF NOT FOUND THEN
        INSERT INTO public.professional_history (
            clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to, last_txid
        ) VALUES (
            p_clinic_id, p_professional_id, v_full_name, v_is_active, v_specialty_ids,
            TIMESTAMPTZ '1970-01-01 00:00:00+00', NULL, v_txid
        );
        RETURN;
    END IF;

    IF v_open.full_name = v_full_name
       AND v_open.is_active = v_is_active
       AND v_open.specialty_ids = v_specialty_ids THEN
        RETURN;
    END IF;

    -- Coalesce multiple inserts/updates within the same transaction or initial empty-specialty bootstrap
    IF v_open.last_txid = v_txid
       OR v_now <= v_open.valid_from
       OR (v_open.valid_from = TIMESTAMPTZ '1970-01-01 00:00:00+00' AND cardinality(v_open.specialty_ids) = 0) THEN
        UPDATE public.professional_history
           SET full_name = v_full_name,
               is_active = v_is_active,
               specialty_ids = v_specialty_ids,
               last_txid = v_txid
         WHERE history_id = v_open.history_id;
        RETURN;
    END IF;

    UPDATE public.professional_history
       SET valid_to = v_now
     WHERE history_id = v_open.history_id;

    INSERT INTO public.professional_history (
        clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to, last_txid
    ) VALUES (
        p_clinic_id, p_professional_id, v_full_name, v_is_active, v_specialty_ids, v_now, NULL, v_txid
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
