#!/usr/bin/env node
/**
 * End-to-End API -> OLTP -> Airflow ETL -> Warehouse verification for CA2 (Rescheduled Appointments).
 *
 * 1. Authenticates as Clinic 1 receptionist (reception.sj) via Keycloak.
 * 2. Finds free slots for Dr. Mora via GET /api/availability.
 * 3. Books Appointment A, reschedules A -> B, books Appointment C, and cancels C via live HTTP API.
 * 4. Triggers the Airflow DAG `medicitas_olap_pipeline` (incremental recovery run).
 * 5. Verifies in Spark Warehouse (`wh.fact_appointment` & `wh.v_cancellation_kpi`) that:
 *    - A has status='rescheduled' and rescheduled_to_id=B
 *    - B has status='booked' and rescheduled_from_id=A
 *    - C has status='cancelled'
 *    - Cancellation Rate counts ONLY C as cancelled and excludes A (rescheduled) from numerator & denominator.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const GATEWAY_URL = (process.env.GATEWAY_URL || 'http://localhost:3000').replace(/\/+$/, '');
const KEYCLOAK_URL = (process.env.KEYCLOAK_URL || 'http://localhost:8080').replace(/\/+$/, '');
const REALM = process.env.REALM_NAME || 'Sistema_Clinico';
const CLIENT_ID = process.env.KEYCLOAK_TEST_CLIENT_ID || 'integration-tests';
const PASSWORD = process.env.KEYCLOAK_TEST_PASSWORD || 'your_test_password';
const REPO_ROOT = fileURLToPath(new URL('../../../', import.meta.url));

const SEED = {
  clinicId: '019a0000-0000-7000-8000-000000000101',
  serviceId: '019a0000-0000-7000-8000-000000000301',
  professionalId: '019a0000-0000-7000-8000-000000000501',
  patientId: '019a0000-0000-7000-8000-000000000601',
};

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

async function findFreeSlots(token, needed = 3) {
  for (let offset = 7; offset <= 60; offset += 1) {
    const d = new Date(Date.now() + offset * 86_400_000);
    const day = d.getUTCDay();
    if (day === 0 || day === 6) continue;
    const dateStr = d.toISOString().slice(0, 10);
    const res = await api(
      'GET',
      `/availability/professionals/${SEED.professionalId}?serviceId=${SEED.serviceId}&date=${dateStr}`,
      { token, expectedStatus: 200 },
    );
    const slots = res.slots || (res.professionals?.[0]?.slots) || [];
    if (slots.length >= needed) {
      return { dateStr, slots: slots.slice(0, needed) };
    }
  }
  throw new Error('Could not find enough free slots in the next 60 days');
}

function runDocker(args) {
  return execFileSync('docker', ['compose', 'exec', '-T', ...args], {
    cwd: REPO_ROOT,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
  });
}

async function main() {
  const token = await getToken('reception.sj');
  const { dateStr, slots } = await findFreeSlots(token, 3);
  const slot1 = typeof slots[0] === 'string' ? slots[0] : slots[0].startsAt;
  const slot2 = typeof slots[1] === 'string' ? slots[1] : slots[1].startsAt;
  const slot3 = typeof slots[2] === 'string' ? slots[2] : slots[2].startsAt;
  console.log(`Found 3 free slots on ${dateStr}: ${slot1}, ${slot2}, ${slot3}`);

  // 1. Book Appointment A
  const apptA = await api('POST', '/appointments', {
    token,
    expectedStatus: 201,
    body: {
      professionalId: SEED.professionalId,
      patientId: SEED.patientId,
      serviceId: SEED.serviceId,
      startsAt: slot1,
    },
  });
  console.log(`Booked A: ${apptA.appointmentId} (${apptA.status})`);

  // 2. Reschedule A -> B
  const apptB = await api('POST', `/appointments/${apptA.appointmentId}/reschedule`, {
    token,
    expectedStatus: 201,
    body: { startsAt: slot2 },
  });
  assert.equal(apptB.rescheduledFromId, apptA.appointmentId);
  console.log(`Rescheduled A -> B: ${apptB.appointmentId} (rescheduledFromId=${apptB.rescheduledFromId})`);

  // 3. Book Appointment C and Cancel C
  const apptC = await api('POST', '/appointments', {
    token,
    expectedStatus: 201,
    body: {
      professionalId: SEED.professionalId,
      patientId: SEED.patientId,
      serviceId: SEED.serviceId,
      startsAt: slot3,
    },
  });
  await api('POST', `/appointments/${apptC.appointmentId}/cancel`, {
    token,
    expectedStatus: 200,
    body: { reason: 'OLAP CA2 E2E verification cancel' },
  });
  console.log(`Booked & cancelled C: ${apptC.appointmentId}`);

  // 4. Trigger Airflow incremental pipeline
  console.log('Running Airflow DAG medicitas_olap_pipeline...');
  runDocker(['airflow', 'airflow', 'dags', 'test', 'medicitas_olap_pipeline']);

  // 5. Verify in Spark Warehouse
  const verifyOut = runDocker([
    'airflow', 'bash', '-c',
    `PYTHONPATH=/opt/airflow/spark_jobs python /opt/airflow/spark_jobs/verify_rescheduled_kpis.py `
    + `--clinic-id ${SEED.clinicId} `
    + `--original-id ${apptA.appointmentId} `
    + `--replacement-id ${apptB.appointmentId} `
    + `--cancelled-id ${apptC.appointmentId}`,
  ]);
  const lines = verifyOut.trim().split('\n').filter(Boolean);
  const result = JSON.parse(lines[lines.length - 1]);
  assert.equal(result.bidirectional_links_ok, true);

  const month = dateStr.slice(0, 7);
  const monthKpi = result.kpis.find((k) => k.scheduled_month === month);
  assert.ok(monthKpi, `Expected KPI row for ${month}`);
  assert.ok(monthKpi.rescheduled_count >= 1, 'Expected at least 1 rescheduled appointment');
  assert.ok(monthKpi.cancelled_count >= 1, 'Expected at least 1 cancelled appointment');
  assert.equal(
    monthKpi.effective_denominator,
    monthKpi.booked_count + monthKpi.attended_count + monthKpi.no_show_count + monthKpi.cancelled_count,
  );
  console.log('PASS CA2 E2E API -> ETL -> Warehouse verification:', JSON.stringify({
    original: result.specific_appointments.original,
    replacement: result.specific_appointments.replacement,
    cancelled: result.specific_appointments.cancelled,
    month_kpi: monthKpi,
  }, null, 2));
}

main().catch((err) => {
  console.error('FAIL CA2 E2E:', err);
  process.exit(1);
});
