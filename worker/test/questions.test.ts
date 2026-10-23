import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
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

test("a free user asks 30 questions, then is told they're out", async () => {
  const { env, sessionToken } = await setUpSignedInUser();

  for (let questionNumber = 1; questionNumber <= 30; questionNumber++) {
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
  assert.match(refusalBody.error.message, /30 free questions/);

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
  const usage = env.DB.sqlite.prepare("SELECT questions_used FROM users").get() as { questions_used: number };
  assert.equal(usage.questions_used, 0);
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
  env.DB.sqlite.exec("UPDATE users SET plan = 'pro', questions_used = 500");
  const answer = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(answer.status, 200);
  assert.equal(answer.headers.get("x-spooky-questions-left"), null);
  const account = (await (await callWorker(env, "GET", "/account", { headers: bearer(sessionToken) })).json()) as any;
  assert.equal(account.account.plan, "pro");
  assert.equal(account.account.questions_left_this_month, null);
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

  // Each question allows three more.
  await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  for (let checkNumber = 1; checkNumber <= 3; checkNumber++) {
    assert.equal((await pointingCheck()).status, 200);
  }
  assert.equal((await pointingCheck()).status, 402);

  const usage = env.DB.sqlite.prepare("SELECT questions_used FROM users").get() as { questions_used: number };
  assert.equal(usage.questions_used, 1);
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
  env.DB.sqlite.exec("UPDATE users SET plan = 'pro'");
  for (let questionNumber = 1; questionNumber <= 40; questionNumber++) {
    await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  }
  const tooFast = await callWorker(env, "POST", "/v1/messages", { body: questionBody(), headers: bearer(sessionToken) });
  assert.equal(tooFast.status, 429);
  assert.equal(((await tooFast.json()) as any).error.type, "spooky_rate_limited");
  assert.equal(tooFast.headers.get("x-should-retry"), "false");
  assert.equal(anthropicRequests().length, 40);
});

test("speech and transcription tokens work without credits, with the owner's keys", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  env.DB.sqlite.exec("UPDATE users SET questions_used = 30");

  const speech = await callWorker(env, "POST", "/tts-with-timestamps?output_format=pcm_22050", {
    body: { text: "you're out of questions", model_id: "eleven_flash_v2_5" },
    headers: bearer(sessionToken),
  });
  assert.equal(speech.status, 200);
  const speechRequest = fakeFetch!.recordedRequests.find((recordedRequest) => recordedRequest.url.startsWith("https://api.elevenlabs.io"))!;
  assert.equal(speechRequest.url, "https://api.elevenlabs.io/v1/text-to-speech/voice-id/with-timestamps?output_format=pcm_22050");
  assert.equal(speechRequest.headers.get("xi-api-key"), "elevenlabs-owner-key");

  const tokenResponse = await callWorker(env, "POST", "/transcribe-token", { headers: bearer(sessionToken) });
  assert.deepEqual(await tokenResponse.json(), { token: "assemblyai-temporary-token" });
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
