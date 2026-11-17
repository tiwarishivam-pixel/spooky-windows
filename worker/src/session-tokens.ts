/**
 * Session tokens the app keeps on the PC after signing in.
 *
 * Format: spooky1.<payload>.<signature>, where payload is base64url JSON
 * {"sub": userId, "iat": issuedAt, "exp": expiresAt} and signature is the
 * base64url HMAC-SHA256 of "spooky1.<payload>" with SESSION_SIGNING_SECRET.
 * Checking a token needs no database lookup. Rotating the secret signs
 * everyone out.
 */

const TOKEN_PREFIX = "spooky1";
export const SESSION_TOKEN_LIFETIME_SECONDS = 180 * 24 * 60 * 60;

/** Stores only a one-way digest of bearer tokens in D1. */
export async function hashSessionToken(token: string): Promise<string> {
  return bytesToHex(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token))));
}

export interface SessionTokenClaims {
  userId: string;
  issuedAt: number;
  expiresAt: number;
}

export async function createSessionToken(userId: string, signingSecret: string, nowSeconds: number): Promise<string> {
  const payloadJson = JSON.stringify({ sub: userId, iat: nowSeconds, exp: nowSeconds + SESSION_TOKEN_LIFETIME_SECONDS, jti: crypto.randomUUID() });
  const encodedPayload = encodeBase64Url(new TextEncoder().encode(payloadJson));
  const signedPart = `${TOKEN_PREFIX}.${encodedPayload}`;
  const signature = await hmacSha256(signingSecret, signedPart);
  return `${signedPart}.${encodeBase64Url(signature)}`;
}

/** Returns the token's claims, or null if it is malformed, tampered with or expired. */
export async function verifySessionToken(
  token: string,
  signingSecret: string,
  nowSeconds: number
): Promise<SessionTokenClaims | null> {
  const tokenParts = token.split(".");
  if (tokenParts.length !== 3 || tokenParts[0] !== TOKEN_PREFIX) {
    return null;
  }
  const [, encodedPayload, encodedSignature] = tokenParts;
  const expectedSignature = encodeBase64Url(await hmacSha256(signingSecret, `${TOKEN_PREFIX}.${encodedPayload}`));
  if (!constantTimeEqual(encodedSignature, expectedSignature)) {
    return null;
  }

  let payload: { sub?: unknown; iat?: unknown; exp?: unknown };
  try {
    payload = JSON.parse(new TextDecoder().decode(decodeBase64Url(encodedPayload)));
  } catch {
    return null;
  }
  if (typeof payload.sub !== "string" || typeof payload.iat !== "number" || typeof payload.exp !== "number") {
    return null;
  }
  if (payload.exp <= nowSeconds) {
    return null;
  }
  return { userId: payload.sub, issuedAt: payload.iat, expiresAt: payload.exp };
}

export async function hmacSha256(secret: string, message: string): Promise<Uint8Array> {
  const signingKey = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  return new Uint8Array(await crypto.subtle.sign("HMAC", signingKey, new TextEncoder().encode(message)));
}

export function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (byteValue) => byteValue.toString(16).padStart(2, "0")).join("");
}

/** Compares secrets in time that doesn't depend on where they first differ. */
export function constantTimeEqual(firstText: string, secondText: string): boolean {
  if (firstText.length !== secondText.length) {
    return false;
  }
  let differenceBits = 0;
  for (let characterIndex = 0; characterIndex < firstText.length; characterIndex++) {
    differenceBits |= firstText.charCodeAt(characterIndex) ^ secondText.charCodeAt(characterIndex);
  }
  return differenceBits === 0;
}

function encodeBase64Url(bytes: Uint8Array): string {
  let binaryText = "";
  for (const byteValue of bytes) {
    binaryText += String.fromCharCode(byteValue);
  }
  return btoa(binaryText).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function decodeBase64Url(encodedText: string): Uint8Array {
  const base64Text = encodedText.replace(/-/g, "+").replace(/_/g, "/");
  const binaryText = atob(base64Text + "=".repeat((4 - (base64Text.length % 4)) % 4));
  return Uint8Array.from(binaryText, (character) => character.charCodeAt(0));
}
