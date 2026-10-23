/**
 * What the worker accepts on /v1/messages, so it only serves Spooky's own
 * requests and can't be used as a general, free Claude proxy.
 *
 * The app labels each request with x-spooky-request-kind:
 *   question         a voice question (the default when the header is missing): uses one credit
 *   pointing-check   the zoomed-in second look that puts the pointer on the right control
 *   onboarding-demo  the one-off demo during onboarding
 * The last two use no credit, so they must look like what the app sends:
 * one message with at most one image.
 */

export type ClaudeRequestKind = "question" | "pointing-check" | "onboarding-demo";

export const ALLOWED_CLAUDE_MODELS = new Set(["claude-sonnet-5-5", "claude-haiku-5-5"]);
// The app asks for 4096 at most (spoken replies plus thinking headroom).
export const MAXIMUM_MAX_TOKENS = 4096;
// Ten earlier exchanges plus the question itself.
const MAXIMUM_MESSAGES_PER_QUESTION = 25;
// One screenshot per monitor.
const MAXIMUM_IMAGES_PER_QUESTION = 8;

export function parseClaudeRequestKind(headerValue: string | null): ClaudeRequestKind | null {
  if (headerValue === null || headerValue === "" || headerValue === "question") {
    return "question";
  }
  if (headerValue === "pointing-check" || headerValue === "onboarding-demo") {
    return headerValue;
  }
  return null;
}

/** Returns a message saying what is wrong with the request body, or null if it is fine. */
export function findClaudeRequestProblem(requestBodyText: string, requestKind: ClaudeRequestKind): string | null {
  let requestBody: { model?: unknown; max_tokens?: unknown; messages?: unknown };
  try {
    requestBody = JSON.parse(requestBodyText);
  } catch {
    return "The request body isn't valid JSON.";
  }
  if (typeof requestBody !== "object" || requestBody === null) {
    return "The request body must be a JSON object.";
  }
  if (typeof requestBody.model !== "string" || !ALLOWED_CLAUDE_MODELS.has(requestBody.model)) {
    return `Spooky only answers with ${[...ALLOWED_CLAUDE_MODELS].join(" or ")}.`;
  }
  if (typeof requestBody.max_tokens !== "number" || requestBody.max_tokens > MAXIMUM_MAX_TOKENS) {
    return `max_tokens must be ${MAXIMUM_MAX_TOKENS} or less.`;
  }
  if (!Array.isArray(requestBody.messages) || requestBody.messages.length === 0) {
    return "The request needs at least one message.";
  }

  const imageCount = requestBody.messages.reduce(
    (runningCount: number, message: { content?: unknown }) => runningCount + countImages(message?.content),
    0
  );
  if (requestKind === "question") {
    if (requestBody.messages.length > MAXIMUM_MESSAGES_PER_QUESTION) {
      return "The conversation is too long.";
    }
    if (imageCount > MAXIMUM_IMAGES_PER_QUESTION) {
      return "Too many images in one question.";
    }
    return null;
  }
  if (requestBody.messages.length !== 1 || imageCount > 1) {
    return "A pointing check or onboarding demo is one message with at most one image.";
  }
  return null;
}

function countImages(messageContent: unknown): number {
  if (!Array.isArray(messageContent)) {
    return 0;
  }
  return messageContent.filter((contentBlock) => contentBlock?.type === "image").length;
}
