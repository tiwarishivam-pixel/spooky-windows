import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { callWorker, createFakeMailbox, createTestEnv, installFakeFetch, signIn } from "./test-support.ts";

let fakeFetch: ReturnType<typeof installFakeFetch> | null = null;

afterEach(() => {
  fakeFetch?.restore();
  fakeFetch = null;
  mock.restoreAll();
});

function setUpMailbox() {
  const mailbox = createFakeMailbox();
  fakeFetch = installFakeFetch({ "https://api.resend.com/emails": mailbox.handler });
  return mailbox;
}

test("a new email gets a code, and the code signs in to a free account", async () => {
  const env = createTestEnv();
  const mailbox = setUpMailbox();

  const startResponse = await callWorker(env, "POST", "/auth/start", { body: { email: "  New.User@Example.com " } });
  assert.equal(startResponse.status, 200);
  const sentEmailRequest = fakeFetch!.recordedRequests[0];
  assert.equal(sentEmailRequest.headers.get("authorization"), "Bearer resend-key");
  assert.deepEqual(JSON.parse(sentEmailRequest.bodyText).to, ["new.user@example.com"]);

  const verifyResponse = await callWorker(env, "POST", "/auth/verify", {
    body: { email: "new.user@example.com", code: mailbox.lastCodeByEmail.get("new.user@example.com") },
  });
  assert.equal(verifyResponse.status, 200);
  const verifyBody = (await verifyResponse.json()) as any;
  assert.match(verifyBody.session_token, /^spooky1\./);
  assert.equal(verifyBody.account.email, "new.user@example.com");
  assert.equal(verifyBody.account.plan, "free");
  assert.equal(verifyBody.account.questions_left_this_month, 30);

  const accountResponse = await callWorker(env, "GET", "/account", {
    headers: { authorization: `Bearer ${verifyBody.session_token}` },
  });
  assert.equal(accountResponse.status, 200);
  assert.equal(((await accountResponse.json()) as any).account.questions_per_month, 30);
});

test("signing in again reuses the same account", async () => {
  const env = createTestEnv();
  const mailbox = setUpMailbox();
  await signIn(env, mailbox, "same@example.com");
  env.DB.sqlite.exec("DELETE FROM rate_limit_windows; UPDATE sign_in_codes SET sent_at = 0");
  await signIn(env, mailbox, "same@example.com");
  const userCount = env.DB.sqlite.prepare("SELECT COUNT(*) AS user_count FROM users").get() as { user_count: number };
  assert.equal(userCount.user_count, 1);
});

test("a wrong code is refused, and five wrong tries use the code up", async () => {
  const env = createTestEnv();
  const mailbox = setUpMailbox();
  await callWorker(env, "POST", "/auth/start", { body: { email: "guess@example.com" } });
  const rightCode = mailbox.lastCodeByEmail.get("guess@example.com")!;
  const wrongCode = rightCode === "000000" ? "111111" : "000000";

  for (let attemptNumber = 1; attemptNumber <= 5; attemptNumber++) {
    const wrongResponse = await callWorker(env, "POST", "/auth/verify", {
      body: { email: "guess@example.com", code: wrongCode },
    });
    assert.equal(wrongResponse.status, 400);
    const expectedErrorType = attemptNumber < 5 ? "spooky_sign_in_code_wrong" : "spooky_sign_in_code_expired";
    assert.equal(((await wrongResponse.json()) as any).error.type, expectedErrorType);
  }

  const rightResponse = await callWorker(env, "POST", "/auth/verify", { body: { email: "guess@example.com", code: rightCode } });
  assert.equal(rightResponse.status, 400);
  assert.equal(((await rightResponse.json()) as any).error.type, "spooky_sign_in_code_expired");
});

test("a code works only once", async () => {
  const env = createTestEnv();
  const mailbox = setUpMailbox();
  await signIn(env, mailbox, "once@example.com");
  const reusedResponse = await callWorker(env, "POST", "/auth/verify", {
    body: { email: "once@example.com", code: mailbox.lastCodeByEmail.get("once@example.com") },
  });
  assert.equal(reusedResponse.status, 400);
});

test("an expired code is refused", async () => {
  const env = createTestEnv();
  const mailbox = setUpMailbox();
  await callWorker(env, "POST", "/auth/start", { body: { email: "late@example.com" } });
  env.DB.sqlite.exec("UPDATE sign_in_codes SET expires_at = 0");
  const lateResponse = await callWorker(env, "POST", "/auth/verify", {
    body: { email: "late@example.com", code: mailbox.lastCodeByEmail.get("late@example.com") },
  });
  assert.equal(((await lateResponse.json()) as any).error.type, "spooky_sign_in_code_expired");
});

test("asking for codes too fast is rate limited", async () => {
  const env = createTestEnv();
  setUpMailbox();
  assert.equal((await callWorker(env, "POST", "/auth/start", { body: { email: "fast@example.com" } })).status, 200);
  const secondResponse = await callWorker(env, "POST", "/auth/start", { body: { email: "fast@example.com" } });
  assert.equal(secondResponse.status, 429);
  assert.ok(Number(secondResponse.headers.get("retry-after")) > 0);

  // Each email can ask five times an hour, however long it waits between them
  // (the refused request above counts as one of the five).
  for (let requestNumber = 3; requestNumber <= 5; requestNumber++) {
    env.DB.sqlite.exec("UPDATE sign_in_codes SET sent_at = 0");
    assert.equal((await callWorker(env, "POST", "/auth/start", { body: { email: "fast@example.com" } })).status, 200);
  }
  env.DB.sqlite.exec("UPDATE sign_in_codes SET sent_at = 0");
  assert.equal((await callWorker(env, "POST", "/auth/start", { body: { email: "fast@example.com" } })).status, 429);
});

test("an address that isn't an email is refused without sending anything", async () => {
  const env = createTestEnv();
  setUpMailbox();
  const response = await callWorker(env, "POST", "/auth/start", { body: { email: "not an email" } });
  assert.equal(response.status, 400);
  assert.equal(fakeFetch!.recordedRequests.length, 0);
});

test("local runs can print the code instead of emailing it", async () => {
  const env = createTestEnv({ SIGN_IN_CODE_DELIVERY: "log", RESEND_API_KEY: undefined });
  fakeFetch = installFakeFetch({});
  const consoleLog = mock.method(console, "log", () => {});
  const response = await callWorker(env, "POST", "/auth/start", { body: { email: "dev@example.com" } });
  assert.equal(response.status, 200);
  assert.match(String(consoleLog.mock.calls[0].arguments[0]), /code for dev@example\.com: \d{6}/);
});

test("without an email service the worker says so instead of pretending to send", async () => {
  const env = createTestEnv({ RESEND_API_KEY: undefined });
  fakeFetch = installFakeFetch({});
  mock.method(console, "error", () => {});
  const response = await callWorker(env, "POST", "/auth/start", { body: { email: "nobody@example.com" } });
  assert.equal(response.status, 503);
  const codeCount = env.DB.sqlite.prepare("SELECT COUNT(*) AS code_count FROM sign_in_codes").get() as { code_count: number };
  assert.equal(codeCount.code_count, 0);
});

test("sign-in delivery logs omit recipient addresses and provider response bodies", async () => {
  const env = createTestEnv();
  fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": () => new Response("private-provider-detail", { status: 500 }),
  });
  const errorLog = mock.method(console, "error", () => {});

  const response = await callWorker(env, "POST", "/auth/start", { body: { email: "private.person@example.com" } });
  assert.equal(response.status, 502);
  const loggedText = errorLog.mock.calls.flatMap((call) => call.arguments).join(" ");
  assert.doesNotMatch(loggedText, /private\.person@example\.com|private-provider-detail/);
  assert.match(loggedText, /Error/);
});
