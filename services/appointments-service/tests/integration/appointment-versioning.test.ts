import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import pg from 'pg';
import { afterAll, beforeAll, beforeEach, describe, test } from 'vitest';
import { createTestDatabase } from '../helpers/test-database.ts';

const url = process.env.TEST_DATABASE_URL;
const upgradeSql = new URL('../../../../database/updates/appointments/upgrade-olap-versioning.sql', import.meta.url);

const CLINIC = '019a0000-0000-7000-8000-00000000aa01';
const USER = '019a0000-0000-7000-8000-0000000000a1';
const PROF = '019a0000-0000-7000-8000-0000000000a2';
const SERVICE = '019a0000-0000-7000-8000-0000000000d1';
const patient = (n: number) => `019a0000-0000-7000-8000-${String(n).padStart(12, '0')}`;

type Row = { appointment_id: string; version: string; change_seq: string; updated_at: Date };

describe.skipIf(!url)('appointment versioning for OLAP extraction (E2-1, E2-2)', () => {
  let db: Awaited<ReturnType<typeof createTestDatabase>>;
  let slot = 0;

  /** Books one appointment as the schema owner and returns its stamped columns. */
  async function book(client: pg.Pool | pg.PoolClient = db.pool, extra = ''): Promise<Row> {
    slot += 1;
    const startsAt = new Date(Date.UTC(2027, 0, 4, 8) + slot * 3_600_000);
    const { rows } = await client.query<Row>(
      `INSERT INTO appointment (clinic_id, professional_id, patient_id, service_id, starts_at, ends_at,
                                duration_minutes, created_by${extra ? ', version, change_seq' : ''})
       VALUES ($1, $2, $3, $4, $5, $5::timestamptz + interval '30 minutes', 30, $6${extra})
       RETURNING appointment_id, version, change_seq, updated_at`,
      [CLINIC, PROF, patient(slot), SERVICE, startsAt, USER],
    );
    return rows[0];
  }

  const setStatus = async (id: string, status: string, client: pg.Pool | pg.PoolClient = db.pool) =>
    (await client.query<Row>(
      `UPDATE appointment SET status = $2 WHERE clinic_id = $1 AND appointment_id = $3
       RETURNING appointment_id, version, change_seq, updated_at`,
      [CLINIC, status, id],
    )).rows[0];

  const freezeCut = async (client: pg.Pool | pg.PoolClient = db.pool) =>
    BigInt((await client.query<{ cut: string }>('SELECT etl_freeze_cut() AS cut')).rows[0].cut);

  beforeAll(async () => { db = await createTestDatabase(url as string, 'versioning', 6); });
  afterAll(async () => { await db?.drop(); });
  beforeEach(async () => {
    await db.pool.query('ALTER TABLE appointment DISABLE TRIGGER USER');
    await db.pool.query('DELETE FROM appointment');
    await db.pool.query('ALTER TABLE appointment ENABLE TRIGGER USER');
  });

  test('an insert starts at version 1 and takes the next change_seq', async () => {
    const first = await book();
    const second = await book();
    assert.equal(first.version, '1');
    assert.ok(BigInt(second.change_seq) > BigInt(first.change_seq));
  });

  test('the trigger ignores version and change_seq sent by the caller', async () => {
    const forged = await book(db.pool, ', 99, 1');
    assert.equal(forged.version, '1');
    assert.notEqual(forged.change_seq, '1');

    const { rows } = await db.pool.query<Row>(
      `UPDATE appointment SET version = 1, change_seq = 1 WHERE appointment_id = $1 RETURNING version, change_seq`,
      [forged.appointment_id],
    );
    assert.equal(rows[0].version, '2');
    assert.ok(BigInt(rows[0].change_seq) > BigInt(forged.change_seq));
  });

  test('each update adds one to version and moves change_seq forward', async () => {
    const booked = await book();
    const cancelled = await setStatus(booked.appointment_id, 'cancelled');
    assert.equal(cancelled.version, '2');
    assert.ok(BigInt(cancelled.change_seq) > BigInt(booked.change_seq));
  });

  test('a rejected status transition leaves version untouched', async () => {
    const { appointment_id } = await book();
    await setStatus(appointment_id, 'attended');
    await assert.rejects(setStatus(appointment_id, 'cancelled'), /Invalid status transition/);
    const { rows } = await db.pool.query<Row>('SELECT version FROM appointment WHERE appointment_id = $1', [appointment_id]);
    assert.equal(rows[0].version, '2');
  });

  test('reception books through RLS without any privilege on the sequence', async () => {
    const privileges = await db.pool.query<{ seq: boolean; cut: boolean }>(
      `SELECT has_sequence_privilege('db_receptionist', 'appointment_change_seq', 'USAGE') AS seq,
              has_function_privilege('db_receptionist', 'etl_freeze_cut()', 'EXECUTE') AS cut`,
    );
    assert.deepEqual(privileges.rows[0], { seq: false, cut: false });

    const client = await db.pool.connect();
    try {
      await client.query('BEGIN');
      await client.query(`SELECT app_set_session_context($1, $2, 'receptionist', NULL, true)`, [CLINIC, USER]);
      await client.query('SET LOCAL ROLE db_receptionist');
      const row = await book(client);
      assert.equal(row.version, '1');
      await assert.rejects(client.query('SELECT etl_freeze_cut()'), /permission denied/);
    } finally {
      await client.query('ROLLBACK');
      client.release();
    }
  });

  test('the cut waits for a late commit that updated_at would have missed', async () => {
    const a = await book();
    const b = await book();
    const checkpoint = await freezeCut();

    const t1 = await db.pool.connect();
    const cutter = await db.pool.connect();
    try {
      await t1.query('BEGIN');
      const aChanged = await setStatus(a.appointment_id, 'cancelled', t1);
      await new Promise((resolve) => setTimeout(resolve, 20));
      const bChanged = await setStatus(b.appointment_id, 'no_show');

      assert.ok(aChanged.updated_at < bChanged.updated_at);

      let settled = false;
      const pending = freezeCut(cutter).then((cut) => { settled = true; return cut; });
      await new Promise((resolve) => setTimeout(resolve, 300));
      assert.equal(settled, false, 'the cut must wait for the in-flight writer');

      await t1.query('COMMIT');
      const cut = await pending;

      const { rows } = await db.pool.query<Row>(
        `SELECT appointment_id, version, change_seq FROM appointment
         WHERE change_seq > $1 AND change_seq <= $2 ORDER BY change_seq`,
        [checkpoint.toString(), cut.toString()],
      );
      assert.deepEqual(rows.map((r) => [r.appointment_id, r.version]).sort(),
        [[a.appointment_id, '2'], [b.appointment_id, '2']].sort());
    } finally {
      await t1.query('ROLLBACK').catch(() => undefined);
      t1.release();
      cutter.release();
    }
  });

  test('bookings that race repeated cuts land in exactly one window (CA8)', async () => {
    const cutter = await db.pool.connect();
    const cuts: Array<{ cut: bigint; visible: number }> = [];
    try {
      const bookings = Promise.all(Array.from({ length: 40 }, () => book()));
      for (let i = 0; i < 5; i += 1) {
        const cut = await freezeCut(cutter);
        const { rows } = await cutter.query<{ n: string }>(
          'SELECT count(*) AS n FROM appointment WHERE change_seq <= $1', [cut.toString()]);
        cuts.push({ cut, visible: Number(rows[0].n) });
        await new Promise((resolve) => setTimeout(resolve, 5));
      }
      const booked = await bookings;
      cuts.push({ cut: await freezeCut(cutter), visible: booked.length });

      for (let i = 1; i < cuts.length; i += 1) assert.ok(cuts[i].cut >= cuts[i - 1].cut);
      for (const { cut, visible } of cuts) {
        const { rows } = await db.pool.query<{ n: string }>(
          'SELECT count(*) AS n FROM appointment WHERE change_seq <= $1', [cut.toString()]);
        assert.equal(Number(rows[0].n), visible, `a booking committed at or below cut ${cut} after it was taken`);
      }

      const windows = new Map<string, number>();
      const bounds = [0n, ...cuts.map(({ cut }) => cut)];
      for (let i = 1; i < bounds.length; i += 1) {
        const { rows } = await db.pool.query<Row>(
          'SELECT appointment_id FROM appointment WHERE change_seq > $1 AND change_seq <= $2',
          [bounds[i - 1].toString(), bounds[i].toString()],
        );
        for (const row of rows) windows.set(row.appointment_id, (windows.get(row.appointment_id) ?? 0) + 1);
      }
      assert.deepEqual([...windows.keys()].sort(), booked.map((row) => row.appointment_id).sort());
      assert.ok([...windows.values()].every((count) => count === 1));
    } finally {
      cutter.release();
    }
  });

  test('changes after the cut fall in the next window', async () => {
    const before = await book();
    const cut = await freezeCut();
    const after = await setStatus(before.appointment_id, 'attended');
    assert.equal(BigInt(before.change_seq) <= cut, true);
    assert.equal(BigInt(after.change_seq) > cut, true);
  });

  test('an empty table gives cut 0', async () => {
    assert.equal(await freezeCut(), 0n);
  });

  test('the cut gives up after lock_timeout instead of pausing writes indefinitely', { timeout: 15_000 }, async () => {
    const { appointment_id } = await book();
    const writer = await db.pool.connect();
    try {
      await writer.query('BEGIN');
      await setStatus(appointment_id, 'attended', writer);
      await assert.rejects(freezeCut(), (error: { code?: string }) => error.code === '55P03');
    } finally {
      await writer.query('ROLLBACK');
      writer.release();
    }
  });
});

describe.skipIf(!url)('upgrade-olap-versioning.sql on an existing database', () => {
  let db: Awaited<ReturnType<typeof createTestDatabase>>;

  beforeAll(async () => {
    db = await createTestDatabase(url as string, 'versioning_upgrade');
    await db.pool.query(`
      DROP TRIGGER trg_appointment_version ON appointment;
      DROP FUNCTION stamp_appointment_version(), etl_freeze_cut();
      ALTER TABLE appointment DROP COLUMN version, DROP COLUMN change_seq;
      DROP SEQUENCE appointment_change_seq;
    `);
    for (const [n, updatedAt] of [[1, '2026-11-03T10:00:00Z'], [2, '2026-11-01T10:00:00Z'], [3, '2026-11-02T10:00:00Z']] as const) {
      await db.pool.query(
        `INSERT INTO appointment (clinic_id, professional_id, patient_id, service_id, starts_at, ends_at,
                                  duration_minutes, created_by, updated_at)
         VALUES ($1, $2, $3, $4, $5, $5::timestamptz + interval '30 minutes', 30, $6, $7)`,
        [CLINIC, PROF, patient(n), SERVICE, `2027-02-0${n}T08:00:00Z`, USER, updatedAt],
      );
    }
  });

  afterAll(async () => { await db?.drop(); });

  const snapshot = async () => (await db.pool.query<{ patient_id: string; version: string; change_seq: string; updated_at: Date }>(
    'SELECT patient_id, version, change_seq, updated_at FROM appointment ORDER BY change_seq',
  )).rows;

  test('backfills in updated_at order without touching updated_at, and is repeatable', async () => {
    const sql = readFileSync(upgradeSql, 'utf8');
    await db.pool.query(sql);
    const first = await snapshot();

    assert.deepEqual(first.map((r) => [r.patient_id, r.version, r.change_seq]),
      [[patient(2), '1', '1'], [patient(3), '1', '2'], [patient(1), '1', '3']]);
    assert.deepEqual(first.map((r) => r.updated_at.toISOString()),
      ['2026-11-01T10:00:00.000Z', '2026-11-02T10:00:00.000Z', '2026-11-03T10:00:00.000Z']);

    await db.pool.query(sql);
    assert.deepEqual(await snapshot(), first);
  });

  test('after the upgrade the trigger and the cut behave as in a new database', async () => {
    const { rows } = await db.pool.query<{ version: string; change_seq: string }>(
      `UPDATE appointment SET status = 'cancelled' WHERE patient_id = $1 RETURNING version, change_seq`,
      [patient(2)],
    );
    assert.deepEqual(rows[0], { version: '2', change_seq: '4' });
    const cut = await db.pool.query<{ cut: string }>('SELECT etl_freeze_cut() AS cut');
    assert.equal(cut.rows[0].cut, '4');
  });
});
