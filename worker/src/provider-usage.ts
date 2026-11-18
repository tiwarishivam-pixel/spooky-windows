import type { D1Database } from "./environment.ts";

export interface ProviderUsageInput {
  userId: string;
  provider: "anthropic" | "elevenlabs" | "assemblyai";
  requestId: string;
  requestKind: string | null;
  model: string | null;
  usageKind: "tokens" | "characters" | "seconds";
  inputTokens?: number;
  outputTokens?: number;
  cacheWriteTokens?: number;
  cacheReadTokens?: number;
  webSearchRequests?: number;
  quantity?: number;
  costMicros: number;
  usageStatus: "complete" | "partial";
  nowSeconds: number;
}

export async function recordProviderUsage(db: D1Database, usage: ProviderUsageInput): Promise<boolean> {
  try {
    await db.prepare(
      `INSERT INTO provider_usage_events
        (id, user_id, provider, request_id, request_kind, model, usage_kind,
         input_tokens, output_tokens, cache_write_tokens, cache_read_tokens, web_search_requests,
         quantity, cost_micros, usage_status, created_at)
       VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16)
       ON CONFLICT(provider, request_id) DO UPDATE SET
         request_kind = excluded.request_kind, model = excluded.model, usage_kind = excluded.usage_kind,
         input_tokens = excluded.input_tokens, output_tokens = excluded.output_tokens,
         cache_write_tokens = excluded.cache_write_tokens, cache_read_tokens = excluded.cache_read_tokens,
         web_search_requests = excluded.web_search_requests,
         quantity = excluded.quantity, cost_micros = excluded.cost_micros,
         usage_status = excluded.usage_status`
    ).bind(
      crypto.randomUUID(), usage.userId, usage.provider, usage.requestId, usage.requestKind, usage.model,
      usage.usageKind, usage.inputTokens ?? 0, usage.outputTokens ?? 0, usage.cacheWriteTokens ?? 0,
      usage.cacheReadTokens ?? 0, usage.webSearchRequests ?? 0, usage.quantity ?? 0,
      usage.costMicros, usage.usageStatus, usage.nowSeconds
    ).run();
    return true;
  } catch {
    // Billing telemetry must not interrupt the customer's answer or audio.
    console.error(`Provider usage write failed (${usage.provider})`);
    return false;
  }
}

const MICROS_PER_DOLLAR = 1_000_000;

export function anthropicCostMicros(usage: {
  model: string;
  inputTokens: number;
  outputTokens: number;
  cacheWriteTokens: number;
  cacheReadTokens: number;
  webSearchRequests?: number;
}): number {
  // USD per million tokens. These are the standard Claude API rates as of 2026-11;
  // recheck the provider pricing page when changing models or deployment channel.
  const isHaiku = usage.model.includes("haiku-5-5");
  const promptTokens = usage.inputTokens + usage.cacheWriteTokens + usage.cacheReadTokens;
  const highContextHaiku = isHaiku && promptTokens > 100_000;
  const inputRate = isHaiku ? (highContextHaiku ? 0.5 : 0.1) : 2;
  const outputRate = isHaiku ? (highContextHaiku ? 2.5 : 0.5) : 10;
  const cacheWriteRate = isHaiku ? (highContextHaiku ? 0.625 : 0.125) : 2.5;
  const cacheReadRate = isHaiku ? (highContextHaiku ? 0.05 : 0.01) : 0.1;
  const dollars = (
    usage.inputTokens * inputRate + usage.outputTokens * outputRate +
    usage.cacheWriteTokens * cacheWriteRate + usage.cacheReadTokens * cacheReadRate
  ) / 1_000_000;
  return Math.round(dollars * MICROS_PER_DOLLAR + (usage.webSearchRequests ?? 0) * 10_000);
}

/** Tracks token counts from the upstream event stream without retaining its content. */
export function trackAnthropicUsageStream(
  source: ReadableStream<Uint8Array> | null,
  db: D1Database,
  userId: string,
  requestId: string,
  requestKind: string,
  nowSeconds: number,
  onUsageRecorded?: (costMicros: number) => Promise<void>
): ReadableStream<Uint8Array> | null {
  if (!source) return source;
  const reader = source.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  let model = "";
  let inputTokens = 0;
  let outputTokens = 0;
  let cacheWriteTokens = 0;
  let cacheReadTokens = 0;
  let webSearchRequests = 0;
  let hasUsage = false;
  let recorded = false;

  const collect = (chunk: string) => {
    pending += chunk;
    const events = pending.split(/\r?\n\r?\n/);
    pending = events.pop() ?? "";
    for (const event of events) {
      const data = event.split(/\r?\n/).filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim()).join("\n");
      if (!data || data === "[DONE]") continue;
      let parsed: any;
      try { parsed = JSON.parse(data); } catch { continue; }
      if (parsed?.type === "message_start") {
        model = typeof parsed.message?.model === "string" ? parsed.message.model : model;
        const usage = parsed.message?.usage;
        if (usage) {
          inputTokens = finiteTokenCount(usage.input_tokens);
          cacheWriteTokens = finiteTokenCount(usage.cache_creation_input_tokens);
          cacheReadTokens = finiteTokenCount(usage.cache_read_input_tokens);
          webSearchRequests = finiteTokenCount(usage.server_tool_use?.web_search_requests);
          hasUsage = true;
        }
      } else if (parsed?.type === "message_delta" && parsed.usage) {
        outputTokens = finiteTokenCount(parsed.usage.output_tokens);
        webSearchRequests = Math.max(webSearchRequests, finiteTokenCount(parsed.usage.server_tool_use?.web_search_requests));
        hasUsage = true;
      }
    }
  };

  const save = async (status: "complete" | "partial") => {
    if (recorded || !hasUsage || !model) return;
    recorded = true;
    const costMicros = anthropicCostMicros({ model, inputTokens, outputTokens, cacheWriteTokens, cacheReadTokens, webSearchRequests });
    await onUsageRecorded?.(costMicros);
    await recordProviderUsage(db, {
      userId, provider: "anthropic", requestId, requestKind, model, usageKind: "tokens",
      inputTokens, outputTokens, cacheWriteTokens, cacheReadTokens,
      webSearchRequests,
      costMicros,
      usageStatus: status, nowSeconds,
    });
  };

  return new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const result = await reader.read();
        if (result.done) {
          collect(decoder.decode() + "\n\n");
          await save("complete");
          controller.close();
          return;
        }
        collect(decoder.decode(result.value, { stream: true }));
        controller.enqueue(result.value);
      } catch (error) {
        await save("partial");
        controller.error(error);
      }
    },
    async cancel(reason) {
      try { await reader.cancel(reason); } finally { await save("partial"); }
    },
  });
}

function finiteTokenCount(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

export function elevenLabsCostMicros(characters: number): number {
  // Flash/Turbo is listed at $0.05 per 1,000 characters.
  return Math.round(Math.max(0, characters) * 50);
}

export function assemblyAICostMicros(durationSeconds: number): number {
  // u3-rt-pro is listed at $0.45/hour, billed by WebSocket session duration.
  return Math.round(Math.max(0, durationSeconds) * 125);
}
