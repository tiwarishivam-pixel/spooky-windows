/**
 * What the worker accepts on /v1/messages, so it only serves Spooky's own
 * requests and can't be used as a general, free Claude proxy.
 *
 * The app labels each request with x-spooky-request-kind:
 *   question           a normal question: spends weighted question credits
 *   agent-task         the first request of a computer/background task: spends one task credit
 *   walkthrough-task   the first request of an explicit walkthrough: spends one task credit
 *   agent-step         the later requests of that task: no credit, counted as a helper
 *   walkthrough-step   the next step of a guided walkthrough: one of the task's ten steps
 *   dictation-cleanup  tidying dictated words: no credit, counted as a helper
 *   pointing-check     the zoomed-in second look that puts the pointer on the right control
 *   onboarding-demo    the one-off demo during onboarding
 * The ones without a credit must look like what the app sends, and every kind
 * may only use the tools that kind needs.
 */

export type ClaudeRequestKind =
  | "question"
  | "agent-task"
  | "agent-step"
  | "walkthrough-task"
  | "walkthrough-step"
  | "dictation-cleanup"
  | "pointing-check"
  | "onboarding-demo";

const REQUEST_KINDS: ReadonlySet<string> = new Set<ClaudeRequestKind>([
  "question",
  "agent-task",
  "agent-step",
  "walkthrough-task",
  "walkthrough-step",
  "dictation-cleanup",
  "pointing-check",
  "onboarding-demo",
]);

export const ALLOWED_CLAUDE_MODELS = new Set(["claude-sonnet-5-5", "claude-haiku-5-5"]);
// The app asks for 4096 at most (spoken replies plus thinking headroom).
export const MAXIMUM_MAX_TOKENS = 4096;
// Ten earlier exchanges plus the question itself.
const MAXIMUM_MESSAGES_PER_QUESTION = 25;
// One screenshot per monitor, for this question and the one before it.
const MAXIMUM_IMAGES_PER_QUESTION = 8;
// Ten model steps, each a request and its results.
const MAXIMUM_MESSAGES_PER_AGENT_STEP = 60;
const MAXIMUM_IMAGES_PER_AGENT_STEP = 20;
// The basic web tools only: the filtering versions cost twice the tokens.
const MAXIMUM_SEARCHES_PER_QUESTION = 2;
const MAXIMUM_SEARCHES_PER_AGENT_REQUEST = 8;
const MAXIMUM_FETCHES_PER_AGENT_REQUEST = 6;

export function parseClaudeRequestKind(headerValue: string | null): ClaudeRequestKind | null {
  if (headerValue === null || headerValue === "") {
    return "question";
  }
  return REQUEST_KINDS.has(headerValue) ? (headerValue as ClaudeRequestKind) : null;
}

/** Whether this request consumes question credits (task starts use task credits). */
export function usesAQuestion(requestKind: ClaudeRequestKind): boolean {
  return requestKind === "question";
}

/** Returns a message saying what is wrong with the request body, or null if it is fine. */
export function findClaudeRequestProblem(requestBodyText: string, requestKind: ClaudeRequestKind): string | null {
  let requestBody: { model?: unknown; max_tokens?: unknown; messages?: unknown; tools?: unknown };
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
  if (
    (requestKind === "agent-task" || requestKind === "agent-step" || requestKind === "walkthrough-task" || requestKind === "walkthrough-step") &&
    requestBody.model !== "claude-sonnet-5-5"
  ) {
    return "Tasks and walkthroughs always use Sonnet.";
  }
  if (typeof requestBody.max_tokens !== "number" || requestBody.max_tokens > MAXIMUM_MAX_TOKENS) {
    return `max_tokens must be ${MAXIMUM_MAX_TOKENS} or less.`;
  }
  if (!Array.isArray(requestBody.messages) || requestBody.messages.length === 0) {
    return "The request needs at least one message.";
  }
  const toolProblem = findToolProblem(requestBody.tools, requestKind);
  if (toolProblem) {
    return toolProblem;
  }

  const messageCount = requestBody.messages.length;
  const imageCount = requestBody.messages.reduce(
    (runningCount: number, message: { content?: unknown }) => runningCount + countImages(message?.content),
    0
  );
  switch (requestKind) {
    case "question":
      if (messageCount > MAXIMUM_MESSAGES_PER_QUESTION) {
        return "The conversation is too long.";
      }
      return imageCount > MAXIMUM_IMAGES_PER_QUESTION ? "Too many images in one question." : null;
    case "agent-task":
      return messageCount !== 1 || imageCount > 0 ? "A task starts with one message and no images." : null;
    case "walkthrough-task":
      if (messageCount > MAXIMUM_MESSAGES_PER_QUESTION) {
        return "The conversation is too long for a walkthrough start.";
      }
      return imageCount > MAXIMUM_IMAGES_PER_QUESTION ? "Too many images in one walkthrough start." : null;
    case "agent-step":
      if (messageCount < 2 || messageCount > MAXIMUM_MESSAGES_PER_AGENT_STEP) {
        return "A task step continues a task, and a task can only be so long.";
      }
      return imageCount > MAXIMUM_IMAGES_PER_AGENT_STEP ? "Too many images in one task." : null;
    case "walkthrough-step":
      return messageCount !== 1 || imageCount > MAXIMUM_IMAGES_PER_QUESTION
        ? "A walkthrough step is one message with one screenshot per monitor."
        : null;
    case "dictation-cleanup":
      if (requestBody.model !== "claude-haiku-5-5") {
        return "Dictation is cleaned up by the fast model.";
      }
      return messageCount !== 1 || imageCount > 0 ? "A dictation clean-up is one message with no images." : null;
    default:
      return messageCount !== 1 || imageCount > 1
        ? "A pointing check or onboarding demo is one message with at most one image."
        : null;
  }
}

function findToolProblem(tools: unknown, requestKind: ClaudeRequestKind): string | null {
  if (tools === undefined) {
    return null;
  }
  if (!Array.isArray(tools)) {
    return "tools must be a list.";
  }
  const isAgentRequest = requestKind === "agent-task" || requestKind === "agent-step";
  for (const tool of tools as { type?: unknown; max_uses?: unknown }[]) {
    if (isAllowedTool(tool, requestKind, isAgentRequest)) {
      continue;
    }
    return "That tool isn't available for this kind of request.";
  }
  return null;
}

function isAllowedTool(tool: { type?: unknown; max_uses?: unknown }, requestKind: ClaudeRequestKind, isAgentRequest: boolean): boolean {
  const useLimit = typeof tool?.max_uses === "number" ? tool.max_uses : Infinity;
  if (tool?.type === "web_search_20250305") {
    if (requestKind === "question" || requestKind === "walkthrough-task") {
      return useLimit <= MAXIMUM_SEARCHES_PER_QUESTION;
    }
    return isAgentRequest && useLimit <= MAXIMUM_SEARCHES_PER_AGENT_REQUEST;
  }
  if (tool?.type === "web_fetch_20250910") {
    return isAgentRequest && useLimit <= MAXIMUM_FETCHES_PER_AGENT_REQUEST;
  }
  return tool?.type === "computer_toolset_20260801" && isAgentRequest && useLimit <= 10;
}

// Screenshots in a task come back inside its tool results, so those are counted too.
function countImages(messageContent: unknown): number {
  if (!Array.isArray(messageContent)) {
    return 0;
  }
  return messageContent.reduce((runningCount: number, contentBlock: { type?: unknown; content?: unknown }) => {
    if (contentBlock?.type === "image") {
      return runningCount + 1;
    }
    return contentBlock?.type === "tool_result" ? runningCount + countImages(contentBlock.content) : runningCount;
  }, 0);
}
