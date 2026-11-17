/**
 * Every error the worker itself returns uses the Anthropic error shape
 * ({"type": "error", "error": {"type", "message"}}), so the Anthropic SDK in
 * the app parses it like any API error, and the app can tell from
 * error.type what happened. The message is written to be shown to the user.
 */

export const SpookyErrorType = {
  signInRequired: "spooky_sign_in_required",
  outOfQuestions: "spooky_out_of_questions",
  rateLimited: "spooky_rate_limited",
  invalidRequest: "spooky_invalid_request",
  signInCodeWrong: "spooky_sign_in_code_wrong",
  signInCodeExpired: "spooky_sign_in_code_expired",
  alreadyPro: "spooky_already_pro",
  notConfigured: "spooky_not_configured",
  servicePaused: "spooky_service_paused",
  upstreamFailed: "spooky_upstream_failed",
} as const;

export function jsonResponse(body: unknown, status = 200, extraHeaders: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...extraHeaders },
  });
}

export function spookyErrorResponse(
  status: number,
  errorType: string,
  message: string,
  extraHeaders: Record<string, string> = {}
): Response {
  return jsonResponse({ type: "error", error: { type: errorType, message } }, status, {
    // The Anthropic SDK retries some statuses (429 among them) unless told not to.
    // Retrying an out-of-questions or rate-limited request can't succeed.
    "x-should-retry": "false",
    ...extraHeaders,
  });
}

export function rateLimitedResponse(retryAfterSeconds: number): Response {
  return spookyErrorResponse(
    429,
    SpookyErrorType.rateLimited,
    "Spooky is getting a lot of requests from you. Give it a minute and try again.",
    { "retry-after": String(retryAfterSeconds) }
  );
}

export function htmlPageResponse(title: string, message: string): Response {
  const page = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title}</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #18181B;
         color: #E4E4E7; font: 16px/1.5 "Segoe UI", system-ui, sans-serif; }
  main { max-width: 420px; padding: 32px 24px; text-align: center; }
  h1 { color: #FFFFFF; font-size: 24px; margin: 0 0 12px; }
  p { color: #A1A1AA; margin: 0; }
</style>
</head>
<body><main><h1>${title}</h1><p>${message}</p></main></body>
</html>`;
  return new Response(page, { status: 200, headers: { "content-type": "text/html; charset=utf-8" } });
}
