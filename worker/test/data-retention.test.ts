import assert from "node:assert/strict";
import test from "node:test";
import { deleteExpiredRows } from "../src/rate-limits.ts";
import { createTestEnv } from "./test-support.ts";

test("daily cleanup removes expired sessions and request metadata after twelve months", async () => {
  const { DB } = createTestEnv();
  const userId = "retention-user";
  const now = 2_000_000_000;
  DB.sqlite.prepare("INSERT INTO users (id, email, created_at, usage_month) VALUES (?1, 'retention@example.com', ?2, '2033-05')")
    .run(userId, now - 500 * 86_400);
  DB.sqlite.prepare("INSERT INTO account_sessions (id, user_id, token_hash, issued_at, expires_at) VALUES ('expired', ?1, 'expired-hash', ?2, ?3)")
    .run(userId, now - 200 * 86_400, now - 1);
  DB.sqlite.prepare("INSERT INTO credit_ledger (id, user_id, credit_type, event_type, amount_delta, idempotency_key, created_at) VALUES ('usage-old', ?1, 'question', 'reserve', -1, 'usage-old-key', ?2), ('usage-new', ?1, 'question', 'reserve', -1, 'usage-new-key', ?3), ('grant-old', ?1, 'question', 'grant', 30, 'grant-old-key', ?2)")
    .run(userId, now - 400 * 86_400, now - 10);
  DB.sqlite.prepare("INSERT INTO paid_tasks (id, user_id, task_kind, period_key, created_at, updated_at) VALUES ('task-old', ?1, 'walkthrough', 'pro:1', ?2, ?2), ('task-new', ?1, 'walkthrough', 'pro:1', ?3, ?3)")
    .run(userId, now - 400 * 86_400, now - 10);
  DB.sqlite.prepare(
    `INSERT INTO paid_tasks (id, user_id, task_kind, period_key, status, created_at, updated_at)
     VALUES ('task-stale-active', ?1, 'computer_use', 'pro:1', 'active', ?2, ?2),
       ('task-current-active', ?1, 'background_agent', 'pro:1', 'active', ?3, ?3)`
  ).run(userId, now - 2 * 86_400, now - 3_600);
  DB.sqlite.prepare("INSERT INTO operational_events (id, user_id, provider, event_type, status_code, created_at) VALUES ('op-old', ?1, 'worker', 'unhandled_error', 500, ?2), ('op-new', ?1, 'worker', 'unhandled_error', 500, ?3)")
    .run(userId, now - 400 * 86_400, now - 10);
  DB.sqlite.prepare(
    `INSERT INTO provider_usage_events
      (id, user_id, provider, request_id, usage_kind, cost_micros, usage_status, created_at)
     VALUES ('provider-old', ?1, 'anthropic', 'old-request', 'tokens', 100, 'complete', ?2),
       ('provider-new', ?1, 'anthropic', 'new-request', 'tokens', 100, 'complete', ?3)`
  ).run(userId, now - 400 * 86_400, now - 10);
  DB.sqlite.prepare(
    `INSERT INTO provider_usage_sessions (id, user_id, issued_at, reported_at) VALUES
      ('session-orphan', ?1, ?2, NULL), ('session-recent', ?1, ?3, NULL), ('session-old', ?1, ?4, ?4)`
  ).run(userId, now - 2 * 86_400, now - 3_600, now - 400 * 86_400);
  DB.sqlite.prepare(
    `INSERT INTO provider_cost_reservations
      (id, user_id, period_start, provider, request_id, reserved_cost_micros, status, created_at, updated_at)
     VALUES ('budget-old', ?1, 1, 'anthropic', 'budget-old', 100, 'settled', ?2, ?2),
       ('budget-new', ?1, 1, 'anthropic', 'budget-new', 100, 'reserved', ?3, ?3)`
  ).run(userId, now - 400 * 86_400, now - 10);

  await deleteExpiredRows(DB, now);

  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM account_sessions").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger WHERE id = 'usage-old'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger WHERE id = 'usage-new'").get()?.count, 1);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger WHERE id = 'grant-old'").get()?.count, 1);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM paid_tasks WHERE id = 'task-old'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM paid_tasks WHERE id = 'task-new'").get()?.count, 1);
  assert.equal(DB.sqlite.prepare("SELECT status FROM paid_tasks WHERE id = 'task-stale-active'").get()?.status, "paused");
  assert.equal(DB.sqlite.prepare("SELECT status FROM paid_tasks WHERE id = 'task-current-active'").get()?.status, "active");
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM operational_events WHERE id = 'op-old'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM operational_events WHERE id = 'op-new'").get()?.count, 1);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_usage_events WHERE id = 'provider-old'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_usage_events WHERE id = 'provider-new'").get()?.count, 1);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_usage_sessions WHERE id = 'session-orphan'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_usage_sessions WHERE id = 'session-recent'").get()?.count, 1);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_usage_sessions WHERE id = 'session-old'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_cost_reservations WHERE id = 'budget-old'").get()?.count, 0);
  assert.equal(DB.sqlite.prepare("SELECT COUNT(*) AS count FROM provider_cost_reservations WHERE id = 'budget-new'").get()?.count, 1);
});
