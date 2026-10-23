import assert from "node:assert/strict";
import { test } from "node:test";
import { SESSION_TOKEN_LIFETIME_SECONDS, createSessionToken, verifySessionToken } from "../src/session-tokens.ts";

const NOW_SECONDS = 1_790_000_000;

test("a token verifies with the secret it was signed with", async () => {
  const sessionToken = await createSessionToken("user-1", "secret", NOW_SECONDS);
  const claims = await verifySessionToken(sessionToken, "secret", NOW_SECONDS + 60);
  assert.deepEqual(claims, {
    userId: "user-1",
    issuedAt: NOW_SECONDS,
    expiresAt: NOW_SECONDS + SESSION_TOKEN_LIFETIME_SECONDS,
  });
});

test("another secret, a changed payload or junk is rejected", async () => {
  const sessionToken = await createSessionToken("user-1", "secret", NOW_SECONDS);
  assert.equal(await verifySessionToken(sessionToken, "other-secret", NOW_SECONDS), null);

  const [prefix, , signature] = sessionToken.split(".");
  const forgedPayload = Buffer.from(JSON.stringify({ sub: "user-2", iat: NOW_SECONDS, exp: NOW_SECONDS + 999 })).toString(
    "base64url"
  );
  assert.equal(await verifySessionToken(`${prefix}.${forgedPayload}.${signature}`, "secret", NOW_SECONDS), null);

  assert.equal(await verifySessionToken("not-a-token", "secret", NOW_SECONDS), null);
  assert.equal(await verifySessionToken("", "secret", NOW_SECONDS), null);
});

test("an expired token is rejected", async () => {
  const sessionToken = await createSessionToken("user-1", "secret", NOW_SECONDS);
  assert.equal(await verifySessionToken(sessionToken, "secret", NOW_SECONDS + SESSION_TOKEN_LIFETIME_SECONDS), null);
});
