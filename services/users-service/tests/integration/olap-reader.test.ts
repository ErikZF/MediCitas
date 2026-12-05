import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import type pg from 'pg';
import { afterAll, beforeAll, describe, test } from 'vitest';
import { createTestDatabase } from '../helpers/test-database.ts';

type Owner = 'users' | 'clinics' | 'appointments';
type TestDatabase = Awaited<ReturnType<typeof createTestDatabase>>;

const url = process.env.TEST_DATABASE_URL;
const owners: Owner[] = ['appointments', 'clinics', 'users'];

function grantScript(owner: Owner) {
  return readFileSync(new URL(`../../../../database/${owner}/olap-reader.sql`, import.meta.url), 'utf8');
}

async function asReader(pool: pg.Pool, statement: string) {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    await client.query('SET LOCAL ROLE olap_reader');
    return await client.query(statement);
  } finally {
    await client.query('ROLLBACK');
    client.release();
  }
}

async function denied(pool: pg.Pool, statement: string) {
  await assert.rejects(asReader(pool, statement), (error: { code?: string }) => error.code === '42501', statement);
}

describe.skipIf(!url)('E2-10 olap_reader least privilege', () => {
  const databases = {} as Record<Owner, TestDatabase>;

  beforeAll(async () => {
    for (const owner of owners) {
      databases[owner] = await createTestDatabase(url!, owner);
      await databases[owner].pool.query(grantScript(owner));
      await databases[owner].pool.query(grantScript(owner));
    }
  });

  afterAll(async () => {
    for (const owner of owners) await databases[owner]?.drop();
  });

  test('role can log in but has no elevated attributes and a connection limit', async () => {
    const { rows } = await databases.users.pool.query(
      `SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolinherit, rolreplication, rolbypassrls, rolconnlimit, rolconfig
         FROM pg_roles WHERE rolname = 'olap_reader'`,
    );
    assert.deepEqual(rows, [{
      rolcanlogin: true,
      rolsuper: false,
      rolcreatedb: false,
      rolcreaterole: false,
      rolinherit: false,
      rolreplication: false,
      rolbypassrls: false,
      rolconnlimit: 10,
      rolconfig: ['default_transaction_read_only=on'],
    }]);
  });

  test('appointments exposes only the extraction contract and the freeze cut', async () => {
    const { pool } = databases.appointments;
    await asReader(pool, `SELECT clinic_id, appointment_id, professional_id, service_id, status, starts_at, ends_at,
      duration_minutes, rescheduled_from_id, created_at, status_changed_at, updated_at, version, change_seq
      FROM public.appointment`);
    const cut = await asReader(pool, 'SELECT public.etl_freeze_cut() AS cut');
    assert.equal(Number(cut.rows[0].cut), 0);
    for (const column of ['patient_id', 'cancel_reason', 'cancelled_by', 'created_by', 'status_changed_by']) {
      await denied(pool, `SELECT ${column} FROM public.appointment`);
    }
    await denied(pool, 'SELECT * FROM public.appointment');
    for (const table of ['clinical_note', 'outbox', 'idempotency_keys', 'working_hours', 'schedule_block', 'professional_service']) {
      await denied(pool, `SELECT 1 FROM public.${table}`);
    }
    await denied(pool, `UPDATE public.appointment SET status = status`);
    await denied(pool, 'DELETE FROM public.appointment');
  });

  test('clinics catalog is readable through RLS and read-only', async () => {
    const { pool } = databases.clinics;
    const clinicId = randomUUID();
    await pool.query(
      `INSERT INTO public.clinic (clinic_id, identifier, name, time_zone) VALUES ($1, $2, 'Clínica OLAP', 'America/Costa_Rica')`,
      [clinicId, `olap-${clinicId.slice(0, 8)}`],
    );
    const clinics = await asReader(pool, 'SELECT clinic_id, identifier, name, time_zone, is_active FROM public.clinic');
    assert.deepEqual(clinics.rows.map((row) => row.clinic_id), [clinicId]);
    await asReader(pool, 'SELECT specialty_id, name FROM public.specialty');
    await asReader(pool, 'SELECT clinic_id, service_id, specialty_id, name, duration_minutes, is_active FROM public.service');
    await denied(pool, `UPDATE public.clinic SET name = name`);
    await denied(pool, `INSERT INTO public.specialty (name) VALUES ('x')`);
    await denied(pool, 'CREATE TABLE public.olap_probe (id int)');
  });

  test('users exposes professionals and history but never patient or account data', async () => {
    const { pool } = databases.users;
    const clinicId = randomUUID();
    await pool.query(
      `INSERT INTO public.professional_history (clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from)
       VALUES ($1, $2, 'Dra. Ana', true, ARRAY[]::uuid[], now())`,
      [clinicId, randomUUID()],
    );
    const history = await asReader(pool, `SELECT clinic_id, professional_id, full_name, is_active, specialty_ids, valid_from, valid_to
      FROM public.professional_history`);
    assert.deepEqual(history.rows.map((row) => row.clinic_id), [clinicId]);
    await asReader(pool, 'SELECT clinic_id, professional_id, full_name, is_active FROM public.professional');
    await asReader(pool, 'SELECT clinic_id, professional_id, specialty_id FROM public.professional_specialty');
    await denied(pool, 'SELECT app_user_id FROM public.professional');
    await denied(pool, 'SELECT last_txid FROM public.professional_history');
    for (const table of ['patient', 'app_user', 'role', 'outbox']) {
      await denied(pool, `SELECT 1 FROM public.${table}`);
    }
    await denied(pool, `UPDATE public.professional SET full_name = full_name`);
  });
});
