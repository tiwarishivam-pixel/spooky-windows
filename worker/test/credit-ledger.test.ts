import assert from "node:assert/strict";
import test from "node:test";
import {
  commitCreditReservation,
  ensureFreeQuestionGrant,
  getCreditBalance,
  getCreditsSpentToday,
  grantCredits,
  refundCreditReservation,
  reserveCredits,
} from "../src/credit-ledger.ts";
import { createTestEnv } from "./test-support.ts";

const NOW_SECONDS = Date.UTC(2026, 10, 17, 12, 0, 0) / 1000;

async function createSignedInUser() {
  const env = createTestEnv();
  const userId = crypto.randomUUID();
  env.DB.sqlite
    .prepare("INSERT INTO users (id, email, created_at, usage_month) VALUES (?1, ?2, ?3, ?4)")
    .run(userId, "credits@example.com", NOW_SECONDS, "2026-11");
  return { env, userId };
}

test("Free allowance grants once per UTC calendar month", async () => {
  const { env, userId } = await createSignedInUser();
  const thisPeriod = await ensureFreeQuestionGrant(env.DB, userId, 30, NOW_SECONDS);
  await ensureFreeQuestionGrant(env.DB, userId, 30, NOW_SECONDS);
  const nextPeriod = await ensureFreeQuestionGrant(env.DB, userId, 30, Date.UTC(2026, 11, 1) / 1000);

  assert.equal(thisPeriod, "free:2026-11");
  assert.equal(nextPeriod, "free:2026-12");
  assert.equal(await getCreditBalance(env.DB, userId, "question", thisPeriod, NOW_SECONDS), 30);
  assert.equal(await getCreditBalance(env.DB, userId, "question", nextPeriod, Date.UTC(2026, 11, 1) / 1000), 30);
  assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger WHERE event_type = 'grant'").get()?.count, 2);
});

test("first ledger grant preserves current-month usage from the legacy counter", async () => {
  const { env, userId } = await createSignedInUser();
  env.DB.sqlite.prepare("UPDATE users SET questions_used = 17 WHERE id = ?1").run(userId);
  const periodKey = await ensureFreeQuestionGrant(env.DB, userId, 30, NOW_SECONDS);
  assert.equal(await getCreditBalance(env.DB, userId, "question", periodKey, NOW_SECONDS), 13);
});

test("reservations enforce the balance and UTC daily credit allowance", async () => {
  const { env, userId } = await createSignedInUser();
  const periodKey = "pro:2026-11-17";
  await grantCredits(env.DB, {
    userId,
    creditType: "question",
    credits: 10,
    periodKey,
    idempotencyKey: "invoice:invoice_1:question",
    nowSeconds: NOW_SECONDS,
    reason: "paid-period-allowance",
  });

  const reserve = (requestId: string, credits: number) =>
    reserveCredits(env.DB, {
      userId,
      creditType: "question",
      credits,
      periodKey,
      requestId,
      requestKind: "question",
      dailyLimit: 5,
      nowSeconds: NOW_SECONDS,
    });
  const first = await reserve("question_1", 3);
  const replay = await reserve("question_1", 3);
  const exceedsDaily = await reserve("question_2", 3);
  const exceedsBalance = await reserve("question_3", 8);

  assert.equal(first.reserved, true);
  assert.equal(first.alreadyReserved, false);
  assert.equal(replay.reserved, true);
  assert.equal(replay.alreadyReserved, true);
  assert.equal(exceedsDaily.reserved, false);
  assert.equal(exceedsBalance.reserved, false);
  assert.equal(await getCreditBalance(env.DB, userId, "question", periodKey, NOW_SECONDS), 7);
  assert.equal(await getCreditsSpentToday(env.DB, userId, "question", NOW_SECONDS), 3);
});

test("refund restores reserved credits and a pre-output failure is idempotent", async () => {
  const { env, userId } = await createSignedInUser();
  const periodKey = "pro:2026-11-17";
  await grantCredits(env.DB, {
    userId,
    creditType: "task",
    credits: 2,
    periodKey,
    idempotencyKey: "invoice:invoice_2:task",
    nowSeconds: NOW_SECONDS,
    reason: "paid-period-allowance",
  });
  await reserveCredits(env.DB, {
    userId,
    creditType: "task",
    credits: 1,
    periodKey,
    requestId: "task_1",
    requestKind: "agent-task",
    dailyLimit: 1,
    nowSeconds: NOW_SECONDS,
  });

  assert.equal(await refundCreditReservation(env.DB, "task_1", "task", NOW_SECONDS, "upstream-failed-before-work"), true);
  assert.equal(await refundCreditReservation(env.DB, "task_1", "task", NOW_SECONDS, "duplicate"), false);
  assert.equal(await commitCreditReservation(env.DB, "task_1", "task", NOW_SECONDS), false);
  assert.equal(await getCreditBalance(env.DB, userId, "task", periodKey, NOW_SECONDS), 2);
  assert.equal(await getCreditsSpentToday(env.DB, userId, "task", NOW_SECONDS), 0);
});
