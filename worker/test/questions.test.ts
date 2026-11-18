import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { grantCredits } from "../src/credit-ledger.ts";
import {
  bearer,
  callWorker,
  claudeStreamResponse,
  createFakeMailbox,
  createTestEnv,
  installFakeFetch,
  questionBody,
  signIn,
} from "./test-support.ts";

let fakeFetch: ReturnType<typeof installFakeFetch> | null = null;

afterEach(() => {
  fakeFetch?.restore();
  fakeFetch = null;
  mock.restoreAll();
});

/** A fresh worker with one signed-in user, and Claude answering every request. */
async function setUpSignedInUser(envOverrides = {}, claudeHandler = () => claudeStreamResponse()) {
  const env = createTestEnv(envOverrides);
  const mailbox = createFakeMailbox();
  fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": mailbox.handler,
    "https://api.anthropic.com/v1/messages": claudeHandler,
    "https://api.elevenlabs.io/": () => Response.json({ audio_base64: "", alignment: null }),
    "https://streaming.assemblyai.com/v3/token": () => Response.json({ token: "assemblyai-temporary-token" }),
  });
  const sessionToken = await signIn(env, mailbox, "asker@example.com");
  return { env, sessionToken };
}

function anthropicRequests() {
  return fakeFetch!.recordedRequests.filter((recordedRequest) => recordedRequest.url.startsWith("https://api.anthropic.com"));
}

test("Claude, speech and transcription tokens all need a signed-in user", async () => {
  const { env } = await setUpSignedInUser();
  for (const path of ["/v1/messages", "/chat", "/tts-with-timestamps", "/transcribe-token"]) {
    const noTokenResponse = await callWorker(env, "POST", path, { body: questionBody() });
    assert.equal(noTokenResponse.status, 401, path);
    assert.equal(((await noTokenResponse.json()) as any).error.type, "spooky_sign_in_required");
    const junkTokenResponse = await callWorker(env, "POST", path, { body: questionBody(), headers: bearer("spooky1.junk.junk") });
    assert.equal(junkTokenResponse.status, 401, path);
  }
  assert.equal(anthropicRequests().length, 0);
});

test("successful Claude streams record token and estimated cost metadata without response content", async () => {
  const usageStream = [
    'event: message_start\ndata: {"type":"message_start","message":{"model":"claude-haiku-5-5","usage":{"input_tokens":100,"cache_creation_input_tokens":50,"cache_read_input_tokens":25}}}\n\n',
    'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Private answer text"}}\n\n',
    'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":200,"server_tool_use":{"web_search_requests":2}}}\n\n',
    'event: message_stop\ndata: {"type":"message_stop"}\n\n',
  ].join("");
  const { env, sessionToken } = await setUpSignedInUser({}, () => new Response(usageStream, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  }));
  const answer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  await answer.text();

  const usage = env.DB.sqlite.prepare(
    "SELECT provider, model, usage_kind, input_tokens, output_tokens, cache_write_tokens, cache_read_tokens, web_search_requests, cost_micros FROM provider_usage_events"
  ).get() as any;
  assert.deepEqual(JSON.parse(JSON.stringify(usage)), {
    provider: "anthropic", model: "claude-haiku-5-5", usage_kind: "tokens",
    input_tokens: 100, output_tokens: 200, cache_write_tokens: 50, cache_read_tokens: 25, web_search_requests: 2, cost_micros: 20_117,
  });
  assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM sqlite_master WHERE name='provider_usage_events'").get()?.count, 1);
});

test("a free user asks 30 questions, then is told they're out", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  let now = Date.now();
  mock.method(Date, "now", () => now);

  for (let questionNumber = 1; questionNumber <= 30; questionNumber++) {
    now += questionNumber > 1 && (questionNumber - 1) % 5 === 0 ? 86_400_000 : 0;
    const answer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
    assert.equal(answer.status, 200, `question ${questionNumber}`);
    assert.equal(answer.headers.get("x-spooky-questions-left"), String(30 - questionNumber));
  }

  const refusal = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(refusal.status, 402);
  assert.equal(refusal.headers.get("x-should-retry"), "false");
  const refusalBody = (await refusal.json()) as any;
  assert.equal(refusalBody.type, "error");
  assert.equal(refusalBody.error.type, "spooky_out_of_questions");
  assert.match(refusalBody.error.message, /free question credits/);

  // Claude saw exactly the 30 questions, each with the owner's key and none of the user's credentials.
  assert.equal(anthropicRequests().length, 30);
  for (const anthropicRequest of anthropicRequests()) {
    assert.equal(anthropicRequest.headers.get("x-api-key"), "anthropic-owner-key");
    assert.equal(anthropicRequest.headers.get("authorization"), null);
  }

  const account = (await (await callWorker(env, "GET", "/account", { headers: bearer(sessionToken) })).json()) as any;
  assert.equal(account.account.questions_left_this_month, 0);
});

test("a question Claude fails to answer is given back", async () => {
  const { env, sessionToken } = await setUpSignedInUser({}, () =>
    Response.json({ type: "error", error: { type: "overloaded_error", message: "Overloaded" } }, { status: 529 })
  );
  mock.method(console, "error", () => {});
  const failedAnswer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(failedAnswer.status, 529);
  const balance = env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type = 'question'").get() as { balance: number };
  assert.equal(balance.balance, 30);
  const operationalEvent = env.DB.sqlite.prepare(
    "SELECT provider, event_type, status_code, user_id FROM operational_events"
  ).get() as { provider: string; event_type: string; status_code: number; user_id: string };
  assert.equal(operationalEvent.provider, "anthropic");
  assert.equal(operationalEvent.event_type, "request_failed");
  assert.equal(operationalEvent.status_code, 529);
  assert.ok(operationalEvent.user_id);
});

test("a stream that closes before answer text refunds its reservation", async () => {
  const { env, sessionToken } = await setUpSignedInUser({}, () =>
    new Response("event: message_start\ndata: {\"type\":\"message_start\"}\n\n", {
      status: 200,
      headers: { "content-type": "text/event-stream" },
    })
  );
  const response = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(response.status, 200);
  await response.text();
  const balance = env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type='question'").get() as { balance: number };
  assert.equal(balance.balance, 30);
});

test("Pro Sonnet answers use three credits and Free Sonnet requests are refused", async () => {
  const free = await setUpSignedInUser();
  const forbidden = await callWorker(free.env, "POST", "/v1/messages", {
    body: questionBody("claude-sonnet-5-5"),
    headers: bearer(free.sessionToken),
  });
  assert.equal(forbidden.status, 403);
  assert.equal(anthropicRequests().length, 0);
  fakeFetch?.restore();
  fakeFetch = null;

  const pro = await setUpSignedInUser();
  const userId = pro.env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  pro.env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(pro.env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "weight-test", nowSeconds: start, reason: "test" });
  const answer = await callWorker(pro.env, "POST", "/v1/messages", {
    body: questionBody("claude-sonnet-5-5"),
    headers: bearer(pro.sessionToken),
  });
  assert.equal(answer.status, 200);
  const balance = pro.env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type='question' AND period_key = ?1").get(`pro:${start}`) as { balance: number };
  assert.equal(balance.balance, 147);
});

test("Pro Auto is charged three credits even when the router selects Haiku", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "auto-choice", nowSeconds: start, reason: "test" });

  const autoHaiku = await callWorker(env, "POST", "/v1/messages", {
    body: questionBody("claude-haiku-5-5"),
    headers: { ...bearer(sessionToken), "x-spooky-model-choice": "auto" },
  });
  assert.equal(autoHaiku.status, 200);
  await autoHaiku.text();
  assert.equal(env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type='question' AND period_key=?1").get(`pro:${start}`)?.balance, 147);

  const forcedHaiku = await callWorker(env, "POST", "/v1/messages", {
    body: questionBody("claude-haiku-5-5"),
    headers: { ...bearer(sessionToken), "x-spooky-model-choice": "claude-haiku-5-5" },
  });
  assert.equal(forcedHaiku.status, 200);
  await forcedHaiku.text();
  assert.equal(env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type='question' AND period_key=?1").get(`pro:${start}`)?.balance, 146);

  const mismatchedChoice = await callWorker(env, "POST", "/v1/messages", {
    body: questionBody("claude-sonnet-5-5"),
    headers: { ...bearer(sessionToken), "x-spooky-model-choice": "claude-haiku-5-5" },
  });
  assert.equal(mismatchedChoice.status, 400);
});

test("the hidden Pro provider allowance is shared and customers receive only credit balances", async () => {
  const { env, sessionToken } = await setUpSignedInUser({ PRO_USER_PROVIDER_BUDGET_USD: "0.01" });
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "budget-test", nowSeconds: start, reason: "test" });

  const tts = await callWorker(env, "POST", "/tts", {
    body: { text: "x".repeat(200), model_id: "eleven_flash_v2_5" },
    headers: bearer(sessionToken),
  });
  assert.equal(tts.status, 200, await tts.clone().text());
  const blocked = await callWorker(env, "POST", "/v1/messages", {
    body: questionBody("claude-haiku-5-5"),
    headers: bearer(sessionToken),
  });
  assert.equal(blocked.status, 402);
  assert.match((await blocked.json() as any).error.message, /included Spooky usage/);
  assert.equal(anthropicRequests().length, 0);

  const account = await callWorker(env, "GET", "/account", { headers: bearer(sessionToken) });
  const accountText = JSON.stringify(await account.json());
  assert.doesNotMatch(accountText, /anthropic|elevenlabs|assemblyai|provider|budget|\\$0\\.01/i);
  assert.equal(env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE user_id=?1 AND credit_type='question' AND period_key=?2")
    .get(userId, `pro:${start}`)?.balance, 150);
  assert.equal(env.DB.sqlite.prepare("SELECT SUM(actual_cost_micros) AS used FROM provider_cost_reservations WHERE user_id=?1")
    .get(userId)?.used, 10_000);
});

test("a new month starts again from 30", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  env.DB.sqlite.exec("UPDATE users SET usage_month = '2000-01', questions_used = 30, helper_requests_used = 50");
  const answer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(answer.status, 200);
  assert.equal(answer.headers.get("x-spooky-questions-left"), "29");
});

test("Pro has no monthly limit", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  env.DB.sqlite.exec("UPDATE users SET plan = 'pro', billing_period_start = 1800000000, billing_period_end = 1802592000");
  await grantCredits(env.DB, {
    userId: env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string,
    creditType: "question",
    credits: 150,
    periodKey: "pro:1800000000",
    idempotencyKey: "test-pro-questions",
    nowSeconds: Math.floor(Date.now() / 1000),
    expiresAt: 1802592000,
    reason: "test",
  });
  const answer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(answer.status, 200);
  assert.equal(answer.headers.get("x-spooky-questions-left"), null);
  const account = (await (await callWorker(env, "GET", "/account", { headers: bearer(sessionToken) })).json()) as any;
  assert.equal(account.account.plan, "pro");
  assert.equal(account.account.questions_left_this_month, 149);
});

test("pointing checks use no question, but free users get only a few per question", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const pointingCheck = () =>
    callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken, "pointing-check") });

  // Before any question: three, for the onboarding demo.
  for (let checkNumber = 1; checkNumber <= 3; checkNumber++) {
    assert.equal((await pointingCheck()).status, 200);
  }
  assert.equal((await pointingCheck()).status, 402);

  // Each question allows five more (a walkthrough's steps count here too).
  await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  for (let checkNumber = 1; checkNumber <= 5; checkNumber++) {
    assert.equal((await pointingCheck()).status, 200);
  }
  assert.equal((await pointingCheck()).status, 402);

  const usage = env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type = 'question'").get() as { balance: number };
  assert.equal(usage.balance, 29);
});

test("a pointing check must look like one", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const conversation = {
    ...questionBody(),
    messages: [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
      { role: "user", content: "a free question in disguise" },
    ],
  };
  const response = await callWorker(env, "POST", "/v1/messages", { body: conversation, headers: bearer(sessionToken, "onboarding-demo") });
  assert.equal(response.status, 400);
  const unknownKind = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken, "free-please") });
  assert.equal(unknownKind.status, 400);
  assert.equal(anthropicRequests().length, 0);
});

test("only Spooky's models and output sizes are accepted", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const otherModel = await callWorker(env, "POST", "/v1/messages", { body: questionBody("claude-opus-5-5"), headers: bearer(sessionToken) });
  assert.equal(otherModel.status, 400);
  const longAnswer = await callWorker(env, "POST", "/v1/messages", {
    body: { ...questionBody(), max_tokens: 32_000 },
    headers: bearer(sessionToken),
  });
  assert.equal(longAnswer.status, 400);
  assert.equal(anthropicRequests().length, 0);
  const usage = env.DB.sqlite.prepare("SELECT questions_used FROM users").get() as { questions_used: number };
  assert.equal(usage.questions_used, 0);
});

test("asking too fast is rate limited, even on Pro", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  env.DB.sqlite.exec("UPDATE users SET plan = 'pro', billing_period_start = strftime('%s','now') - 3600, billing_period_end = strftime('%s','now') + 2500000");
  const start = env.DB.sqlite.prepare("SELECT billing_period_start FROM users").get()?.billing_period_start as number;
  await grantCredits(env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "test-pro-daily-limit", nowSeconds: Math.floor(Date.now() / 1000), reason: "test" });
  for (let credit = 0; credit < 20; credit += 1) {
    const answer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
    assert.equal(answer.status, 200);
  }
  const dailyLimit = await callWorker(env, "POST", "/v1/messages", { body: questionBody("claude-sonnet-5-5"), headers: bearer(sessionToken) });
  assert.equal(dailyLimit.status, 402);
  assert.equal(anthropicRequests().length, 20);
});

test("speech and transcription tokens work without credits, with the owner's keys", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  env.DB.sqlite.exec("UPDATE users SET questions_used = 30");

  const speech = await callWorker(env, "POST", "/tts-with-timestamps?output_format=pcm_22050", {
    body: { text: "you're out of questions", model_id: "eleven_flash_v2_5" },
    headers: bearer(sessionToken),
  });
  assert.equal(speech.status, 200);
  const speechUsage = env.DB.sqlite.prepare(
    "SELECT provider, usage_kind, quantity, cost_micros FROM provider_usage_events WHERE provider='elevenlabs'"
  ).get() as any;
  assert.equal(speechUsage.provider, "elevenlabs");
  assert.equal(speechUsage.usage_kind, "characters");
  assert.equal(speechUsage.quantity, Array.from("you're out of questions").length);
  assert.equal(speechUsage.cost_micros, Array.from("you're out of questions").length * 50);
  const speechRequest = fakeFetch!.recordedRequests.find((recordedRequest) => recordedRequest.url.startsWith("https://api.elevenlabs.io"))!;
  assert.equal(speechRequest.url, "https://api.elevenlabs.io/v1/text-to-speech/voice-id/with-timestamps?output_format=pcm_22050");
  assert.equal(speechRequest.headers.get("xi-api-key"), "elevenlabs-owner-key");

  const tokenResponse = await callWorker(env, "POST", "/transcribe-token", { headers: bearer(sessionToken) });
  const tokenBody = await tokenResponse.json() as any;
  assert.equal(tokenBody.token, "assemblyai-temporary-token");
  assert.match(tokenBody.usage_session_id, /^[0-9a-f-]{36}$/);
  const usageReport = await callWorker(env, "POST", "/usage/assemblyai", {
    headers: bearer(sessionToken),
    body: { usage_session_id: tokenBody.usage_session_id, session_duration_seconds: 5 },
  });
  assert.equal(usageReport.status, 200);
  const usageEvent = env.DB.sqlite.prepare(
    "SELECT provider, quantity, cost_micros, usage_status FROM provider_usage_events WHERE provider='assemblyai'"
  ).get() as any;
  assert.equal(usageEvent.provider, "assemblyai");
  assert.equal(usageEvent.quantity, 5);
  assert.equal(usageEvent.cost_micros, 625);
  assert.equal(usageEvent.usage_status, "complete");
  const duplicateReport = await callWorker(env, "POST", "/usage/assemblyai", {
    headers: bearer(sessionToken),
    body: { usage_session_id: tokenBody.usage_session_id, session_duration_seconds: 5 },
  });
  assert.equal(duplicateReport.status, 200);
  const conflictReport = await callWorker(env, "POST", "/usage/assemblyai", {
    headers: bearer(sessionToken),
    body: { usage_session_id: tokenBody.usage_session_id, session_duration_seconds: 6 },
  });
  assert.equal(conflictReport.status, 409);
});

test("speech is only for Spooky's short pieces in its own voice model", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const longSpeech = await callWorker(env, "POST", "/tts-with-timestamps", {
    body: { text: "word ".repeat(1000) },
    headers: bearer(sessionToken),
  });
  assert.equal(longSpeech.status, 400);
  const otherModel = await callWorker(env, "POST", "/tts", {
    body: { text: "hi", model_id: "eleven_multilingual_v2" },
    headers: bearer(sessionToken),
  });
  assert.equal(otherModel.status, 400);
});

test("with SPOOKY_APP_SECRET set, app requests also need the secret", async () => {
  const { env, sessionToken } = await setUpSignedInUser({ SPOOKY_APP_SECRET: "app-secret" });
  const withoutSecret = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(withoutSecret.status, 401);
  const withSecret = await callWorker(env, "POST", "/v1/messages", {
    body: questionBody(),
    headers: { ...bearer(sessionToken), "x-spooky-app-secret": "app-secret" },
  });
  assert.equal(withSecret.status, 200);
  const signInWithoutSecret = await callWorker(env, "POST", "/auth/start", { body: { email: "someone@example.com" } });
  assert.equal(signInWithoutSecret.status, 401);
});

test("unknown routes and methods behave as before", async () => {
  const { env } = await setUpSignedInUser();
  assert.equal((await callWorker(env, "GET", "/v1/models")).status, 405);
  assert.equal((await callWorker(env, "POST", "/nothing-here")).status, 404);
});

function helperBody(overrides: Record<string, unknown> = {}): string {
  return JSON.stringify({
    model: "claude-sonnet-5-5",
    max_tokens: 1024,
    messages: [{ role: "user", content: "hello" }],
    ...overrides,
  });
}

function postClaude(env: ReturnType<typeof createTestEnv>, token: string, kind: string, bodyText: string): Promise<Response> {
  return callWorker(env, "POST", "/v1/messages", {
    headers: {
      ...bearer(token, kind),
      ...(kind === "agent-task" || kind === "agent-step" || kind === "walkthrough-task" || kind === "walkthrough-step"
        ? {
            "x-spooky-task-id": "task_test_1",
            ...(kind === "agent-task" ? { "x-spooky-task-kind": "background_agent" } : {}),
          }
        : {}),
    },
    bodyText,
  });
}

const IMAGE_BLOCK = { type: "image", source: { type: "base64", media_type: "image/jpeg", data: "x" } };

test("a walkthrough step, a clean-up and a task's later steps use no question", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  const end = start + 2_592_000;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, end);
  await grantCredits(env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "step-test-q", nowSeconds: start, reason: "test" });
  await grantCredits(env.DB, { userId, creditType: "task", credits: 5, periodKey: `pro:${start}`, idempotencyKey: "step-test-t", nowSeconds: start, reason: "test" });
  env.DB.sqlite.prepare("INSERT INTO paid_tasks (id,user_id,task_kind,period_key,created_at,updated_at) VALUES ('task_test_1',?1,'background_agent',?2,?3,?3)").run(userId, `pro:${start}`, start);
  const account = async () => ((await (await callWorker(env, "GET", "/account", { headers: bearer(token) })).json()) as any).account;
  const before = (await account()).questions_left_this_month;

  assert.equal((await postClaude(env, token, "walkthrough-step", helperBody())).status, 200);
  assert.equal((await postClaude(env, token, "dictation-cleanup", helperBody({ model: "claude-haiku-5-5" }))).status, 200);
  const taskMessages = [
    { role: "user", content: "the task" },
    { role: "assistant", content: "ok" },
  ];
  assert.equal((await postClaude(env, token, "agent-step", helperBody({ messages: taskMessages }))).status, 200);
  assert.equal((await account()).questions_left_this_month, before);
});

test("starting a task uses one task credit, not a question credit", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "task-test-q", nowSeconds: start, reason: "test" });
  await grantCredits(env.DB, { userId, creditType: "task", credits: 5, periodKey: `pro:${start}`, idempotencyKey: "task-test-t", nowSeconds: start, reason: "test" });
  const account = async () => ((await (await callWorker(env, "GET", "/account", { headers: bearer(token) })).json()) as any).account;
  const before = (await account()).questions_left_this_month;
  assert.equal((await postClaude(env, token, "agent-task", helperBody({ tools: [{ type: "computer_toolset_20260801", max_uses: 10 }] }))).status, 200);
  assert.equal((await account()).questions_left_this_month, before);
  assert.equal((await account()).task_credits_left, 4);
});

test("task start and continuation tool-use events charge and count as steps without text", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser({}, () => new Response(
    [
      'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"tool_1","name":"web_search","input":{}}}',
      'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{}"}}',
      'event: message_stop\ndata: {"type":"message_stop"}',
    ].join("\n\n") + "\n\n",
    { status: 200, headers: { "content-type": "text/event-stream" } }
  ));
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(env.DB, { userId, creditType: "task", credits: 5, periodKey: `pro:${start}`, idempotencyKey: "tool-task-credits", nowSeconds: start, reason: "test" });
  const taskId = "tool-use-task";
  const started = await callWorker(env, "POST", "/v1/messages", {
    bodyText: helperBody({ tools: [{ type: "web_search_20250305", name: "web_search", max_uses: 8 }] }),
    headers: { ...bearer(token, "agent-task"), "x-spooky-task-id": taskId, "x-spooky-task-kind": "background_agent" },
  });
  assert.equal(started.status, 200);
  await started.text();
  assert.equal(env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type='task' AND period_key=?1").get(`pro:${start}`)?.balance, 4);
  assert.equal(env.DB.sqlite.prepare("SELECT steps_used FROM paid_tasks WHERE id=?1").get(taskId)?.steps_used, 1);

  const continued = await callWorker(env, "POST", "/v1/messages", {
    bodyText: helperBody({ messages: [{ role: "user", content: "task" }, { role: "assistant", content: [{ type: "tool_use", id: "tool_1", name: "web_search", input: {} }] }, { role: "user", content: [{ type: "tool_result", tool_use_id: "tool_1", content: "results" }] }] }),
    headers: { ...bearer(token, "agent-step"), "x-spooky-task-id": taskId },
  });
  assert.equal(continued.status, 200);
  await continued.text();
  assert.equal(env.DB.sqlite.prepare("SELECT steps_used FROM paid_tasks WHERE id=?1").get(taskId)?.steps_used, 2);
});

test("task status updates are session-bound and visible in stored task history", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  env.DB.sqlite.prepare(
    "INSERT INTO paid_tasks (id, user_id, task_kind, period_key, status, maximum_steps, created_at, updated_at) VALUES ('task-status', ?1, 'computer_use', 'pro:test', 'active', 10, 100, 100)"
  ).run(userId);

  const paused = await callWorker(env, "POST", "/tasks/status", {
    headers: bearer(sessionToken), body: { task_id: "task-status", status: "paused" },
  });
  assert.equal(paused.status, 200);
  const completed = await callWorker(env, "POST", "/tasks/status", {
    headers: bearer(sessionToken), body: { task_id: "task-status", status: "completed" },
  });
  assert.equal(completed.status, 200);
  const storedTask = env.DB.sqlite.prepare("SELECT status, finished_at FROM paid_tasks WHERE id = 'task-status'").get() as any;
  assert.equal(storedTask.status, "completed");
  assert.ok(storedTask.finished_at);
  const invalid = await callWorker(env, "POST", "/tasks/status", {
    headers: bearer(sessionToken), body: { task_id: "task-status", status: "anything" },
  });
  assert.equal(invalid.status, 400);
});

test("an explicit walkthrough starts on the task allowance and later steps keep the same task", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(env.DB, { userId, creditType: "question", credits: 150, periodKey: `pro:${start}`, idempotencyKey: "walkthrough-q", nowSeconds: start, reason: "test" });
  await grantCredits(env.DB, { userId, creditType: "task", credits: 5, periodKey: `pro:${start}`, idempotencyKey: "walkthrough-t", nowSeconds: start, reason: "test" });
  const taskId = "task_walkthrough_1";
  const started = await callWorker(env, "POST", "/v1/messages", {
    bodyText: helperBody(),
    headers: { ...bearer(token, "walkthrough-task"), "x-spooky-task-id": taskId },
  });
  assert.equal(started.status, 200);
  await started.text();
  const step = await callWorker(env, "POST", "/v1/messages", {
    bodyText: helperBody(),
    headers: { ...bearer(token, "walkthrough-step"), "x-spooky-task-id": taskId },
  });
  assert.equal(step.status, 200);
  await step.text();
  const task = { ...env.DB.sqlite.prepare("SELECT task_kind, steps_used FROM paid_tasks WHERE id=?1").get(taskId) } as { task_kind: string; steps_used: number };
  assert.deepEqual(task, { task_kind: "walkthrough", steps_used: 2 });
  assert.equal(env.DB.sqlite.prepare("SELECT SUM(amount_delta) AS balance FROM credit_ledger WHERE credit_type='task' AND period_key=?1").get(`pro:${start}`)?.balance, 4);
});

test("a paid task pauses after ten model steps and cannot run an eleventh", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const userId = env.DB.sqlite.prepare("SELECT id FROM users").get()?.id as string;
  const start = Math.floor(Date.now() / 1000) - 60;
  env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2").run(start, start + 2_592_000);
  await grantCredits(env.DB, { userId, creditType: "task", credits: 5, periodKey: `pro:${start}`, idempotencyKey: "ten-step-task", nowSeconds: start, reason: "test" });
  const taskId = "task_ten_steps";
  const startResponse = await callWorker(env, "POST", "/v1/messages", {
    bodyText: helperBody(),
    headers: { ...bearer(token, "agent-task"), "x-spooky-task-id": taskId, "x-spooky-task-kind": "background_agent" },
  });
  assert.equal(startResponse.status, 200, await startResponse.text());
  const continuedMessages = [{ role: "user", content: "task" }, { role: "assistant", content: "next" }];
  for (let step = 1; step < 10; step += 1) {
    const response = await callWorker(env, "POST", "/v1/messages", {
      bodyText: helperBody({ messages: continuedMessages }),
      headers: { ...bearer(token, "agent-step"), "x-spooky-task-id": taskId },
    });
    assert.equal(response.status, 200, `step ${step + 1}`);
    await response.text();
  }
  const task = { ...env.DB.sqlite.prepare("SELECT status, steps_used FROM paid_tasks WHERE id = ?1").get(taskId) } as { status: string; steps_used: number };
  assert.deepEqual(task, { status: "paused", steps_used: 10 });
  const tooMany = await callWorker(env, "POST", "/v1/messages", {
    bodyText: helperBody({ messages: continuedMessages }),
    headers: { ...bearer(token, "agent-step"), "x-spooky-task-id": taskId },
  });
  assert.equal(tooMany.status, 402);
});

test("each kind of request may only use its own tools", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const computer = { type: "computer_toolset_20260801" };
  const search = { type: "web_search_20250305", name: "web_search", max_uses: 2 };
  assert.equal((await postClaude(env, token, "question", helperBody({ model: "claude-haiku-5-5", tools: [search] }))).status, 200);
  assert.equal((await postClaude(env, token, "question", helperBody({ tools: [computer] }))).status, 400);
  assert.equal((await postClaude(env, token, "question", helperBody({ tools: [{ ...search, max_uses: 50 }] }))).status, 400);
  assert.equal((await postClaude(env, token, "question", helperBody({ tools: [{ type: "web_search_20260209", name: "web_search" }] }))).status, 400);
  assert.equal((await postClaude(env, token, "walkthrough-step", helperBody({ tools: [search] }))).status, 400);
  assert.equal((await postClaude(env, token, "pointing-check", helperBody({ tools: [search] }))).status, 400);
  assert.equal((await postClaude(env, token, "agent-task", helperBody({ tools: [{ name: "anything", input_schema: {} }] }))).status, 400);
});

test("the free kinds must look like what the app sends", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const longChat = Array.from({ length: 5 }, () => ({ role: "user", content: "hi" }));
  assert.equal((await postClaude(env, token, "walkthrough-step", helperBody({ messages: longChat }))).status, 400);
  assert.equal((await postClaude(env, token, "dictation-cleanup", helperBody())).status, 400, "only the fast model");
  const withImage = [{ role: "user", content: [IMAGE_BLOCK] }];
  assert.equal((await postClaude(env, token, "dictation-cleanup", helperBody({ model: "claude-haiku-5-5", messages: withImage }))).status, 400);
  assert.equal((await postClaude(env, token, "agent-step", helperBody())).status, 400, "a step continues a task");
  assert.equal((await postClaude(env, token, "agent-task", helperBody({ messages: withImage }))).status, 400);
});

test("screenshots inside a task's tool results count towards its limit", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const tooManyScreenshots = [
    { role: "user", content: "the task" },
    { role: "assistant", content: "ok" },
    { role: "user", content: [{ type: "tool_result", tool_use_id: "1", content: Array.from({ length: 21 }, () => IMAGE_BLOCK) }] },
  ];
  assert.equal((await postClaude(env, token, "agent-step", helperBody({ messages: tooManyScreenshots }))).status, 400);
});

test("a free user can't run tasks forever on helper requests", async () => {
  const { env, sessionToken: token } = await setUpSignedInUser();
  const taskMessages = [
    { role: "user", content: "the task" },
    { role: "assistant", content: "ok" },
  ];
  let lastStatus = 200;
  for (let attempt = 0; attempt < 10 && lastStatus === 200; attempt += 1) {
    lastStatus = (await postClaude(env, token, "agent-step", helperBody({ messages: taskMessages }))).status;
  }
  assert.equal(lastStatus, 402);
});

test("speech uses a voice from the panel's list, and only those", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const speak = (voiceId?: string) =>
    callWorker(env, "POST", "/tts-with-timestamps", {
      headers: { ...bearer(sessionToken), ...(voiceId ? { "x-spooky-voice-id": voiceId } : {}) },
      body: { text: "hello", model_id: "eleven_flash_v2_5" },
    });
  await speak("Xb7hH8MSUJpSbSDYk0k2");
  await speak("someExpensiveLibraryVoice");
  await speak();
  const voiceUrls = fakeFetch!.recordedRequests
    .map((recordedRequest) => recordedRequest.url)
    .filter((url) => url.includes("text-to-speech"));
  assert.ok(voiceUrls[0].includes("/Xb7hH8MSUJpSbSDYk0k2/"));
  assert.ok(voiceUrls[1].includes(`/${env.ELEVENLABS_VOICE_ID}/`));
  assert.ok(voiceUrls[2].includes(`/${env.ELEVENLABS_VOICE_ID}/`));
});
