#!/usr/bin/env node
/**
 * Live End-to-End SCD Type 2 verification:
 * 1. Applies database/updates/users/upgrade-professional-scd2-history.sql to db_users (idempotent).
 * 2. Books Appointment 1 for Dr. Laura Mora via live API (holding original specialties).
 * 3. Adds specialty 019a0000-0000-7000-8000-000000000203 to Dr. Mora in db_users.professional_specialty,
 *    which fires trg_professional_specialty_scd2 to close v1 (valid_to = T1) and open v2 (valid_from = T1).
 * 4. Books Appointment 2 for Dr. Mora via live API (after T1).
 * 5. Triggers Airflow DAG medicitas_olap_pipeline.
 * 6. Verifies in Spark Warehouse that Appointment 1 preserves v1 (old specialties) and Appointment 2
 *    resolves to v2 (new specialties).
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

const GATEWAY_URL = (process.env.GATEWAY_URL || 'http://localhost:3000').replace(/\/+$/, '');
const KEYCLOAK_URL = (process.env.KEYCLOAK_URL || 'http://localhost:8080').replace(/\/+$/, '');
const REALM = process.env.REALM_NAME || 'Sistema_Clinico';
const CLIENT_ID = process.env.KEYCLOAK_TEST_CLIENT_ID || 'integration-tests';
const PASSWORD = process.env.KEYCLOAK_TEST_PASSWORD || 'your_test_password';
const REPO_ROOT = fileURLToPath(new URL('../../../', import.meta.url));

const SEED = {
  clinicId: '019a0000-0000-7000-8000-000000000101',
  serviceId: '019a0000-0000-7000-8000-000000000301',
  professionalId: '019a0000-0000-7000-8000-000000000501', // Dr. Laura Mora (originally specialties 201, 202)
  addedSpecialtyId: '019a0000-0000-7000-8000-000000000203', // Pediatrics
  patientId: '019a0000-0000-7000-8000-000000000601',
};

function runDocker(args, input) {
  return execFileSync('docker', ['compose', 'exec', '-T', ...args], {
    cwd: REPO_ROOT,
    encoding: 'utf8',
    input,
    stdio: ['pipe', 'pipe', 'pipe'],
  });
}

async function getToken(username) {
  const url = `${KEYCLOAK_URL}/realms/${encodeURIComponent(REALM)}/protocol/openid-connect/token`;
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      grant_type: 'password',
      client_id: CLIENT_ID,
      username,
      password: PASSWORD,
    }),
  });
  const text = await res.text();
  assert.equal(res.status, 200, `Keycloak token failed (${res.status}): ${text}`);
  return JSON.parse(text).access_token;
}

async function api(method, path, { token, body, expectedStatus } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(`${GATEWAY_URL}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  const parsed = text ? JSON.parse(text) : null;
  if (expectedStatus !== undefined) {
    assert.equal(res.status, expectedStatus, `${method} ${path} -> ${res.status}: ${text}`);
  }
  return parsed;
}

async function findFreeSlots(token, needed = 2) {
  for (let offset = 8; offset <= 60; offset += 1) {
    const d = new Date(Date.now() + offset * 86_400_000);
    const day = d.getUTCDay();
    if (day === 0 || day === 6) continue;
    const dateStr = d.toISOString().slice(0, 10);
    const res = await api(
      'GET',
      `/availability/professionals/${SEED.professionalId}?serviceId=${SEED.serviceId}&date=${dateStr}`,
      { token, expectedStatus: 200 },
    );
    const slots = res.slots || [];
    if (slots.length >= needed) {
      return { dateStr, slots: slots.slice(0, needed) };
    }
  }
  throw new Error('Could not find free slots for SCD2 E2E test');
}

async function main() {
  // 1. Apply SCD2 upgrade script idempotently to db_users
  const upgradeSql = readFileSync(
    new URL('../../../database/updates/users/upgrade-professional-scd2-history.sql', import.meta.url),
    'utf8',
  );
  runDocker(['db_users', 'sh', '-c', 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'], upgradeSql);
  console.log('Applied upgrade-professional-scd2-history.sql to db_users');

  // Ensure addedSpecialtyId is NOT present before booking Appointment 1
  runDocker([
    'db_users', 'sh', '-c',
    `psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DELETE FROM public.professional_specialty WHERE clinic_id='${SEED.clinicId}' AND professional_id='${SEED.professionalId}' AND specialty_id='${SEED.addedSpecialtyId}';"`,
  ]);

  const token = await getToken('reception.sj');
  const { dateStr, slots } = await findFreeSlots(token, 2);
  const slot1 = typeof slots[0] === 'string' ? slots[0] : slots[0].startsAt;
  const slot2 = typeof slots[1] === 'string' ? slots[1] : slots[1].startsAt;
  console.log(`Found 2 free slots on ${dateStr}: ${slot1}, ${slot2}`);

  // 2. Book Appointment 1 BEFORE specialty change
  await delay(100);
  const apptBefore = await api('POST', '/appointments', {
    token,
    expectedStatus: 201,
    body: {
      professionalId: SEED.professionalId,
      patientId: SEED.patientId,
      serviceId: SEED.serviceId,
      startsAt: slot1,
    },
  });
  console.log(`Booked BEFORE-change appointment: ${apptBefore.appointmentId} (createdAt=${apptBefore.createdAt})`);

  // 3. Add specialty 203 to Dr. Mora in db_users -> fires SCD2 trigger
  await delay(500);
  runDocker([
    'db_users', 'sh', '-c',
    `psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "INSERT INTO public.professional_specialty (clinic_id, professional_id, specialty_id) VALUES ('${SEED.clinicId}', '${SEED.professionalId}', '${SEED.addedSpecialtyId}') ON CONFLICT DO NOTHING;"`,
  ]);
  console.log(`Added specialty ${SEED.addedSpecialtyId} to Dr. Mora in users_db`);

  // 4. Book Appointment 2 AFTER specialty change
  await delay(500);
  const apptAfter = await api('POST', '/appointments', {
    token,
    expectedStatus: 201,
    body: {
      professionalId: SEED.professionalId,
      patientId: SEED.patientId,
      serviceId: SEED.serviceId,
      startsAt: slot2,
    },
  });
  console.log(`Booked AFTER-change appointment: ${apptAfter.appointmentId} (createdAt=${apptAfter.createdAt})`);

  // 5. Run Airflow DAG medicitas_olap_pipeline
  console.log('Running Airflow DAG medicitas_olap_pipeline...');
  runDocker(['airflow', 'airflow', 'dags', 'test', 'medicitas_olap_pipeline']);

  // 6. Verify SCD2 versions and point-in-time fact links in Spark Warehouse
  const verifyOut = runDocker([
    'airflow', 'bash', '-c',
    `PYTHONPATH=/opt/airflow/spark_jobs python /opt/airflow/spark_jobs/verify_professional_scd2.py `
    + `--professional-id ${SEED.professionalId} `
    + `--before-appointment-id ${apptBefore.appointmentId} `
    + `--after-appointment-id ${apptAfter.appointmentId} `
    + `--added-specialty-id ${SEED.addedSpecialtyId}`,
  ]);
  const lines = verifyOut.trim().split('\n').filter(Boolean);
  const result = JSON.parse(lines[lines.length - 1]);
  assert.equal(result.scd2_valid, true);
  console.log('PASS SCD2 E2E verification:', JSON.stringify(result, null, 2));
}

main().catch((err) => {
  console.error('FAIL SCD2 E2E:', err);
  process.exit(1);
});
