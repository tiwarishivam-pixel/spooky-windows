import assert from "node:assert/strict";
import test from "node:test";
import { anthropicCostMicros, elevenLabsCostMicros } from "../src/provider-usage.ts";

test("Anthropic provider costs use the selected model's published token rates", () => {
  assert.equal(anthropicCostMicros({
    model: "claude-sonnet-5-5", inputTokens: 1000, outputTokens: 1000, cacheWriteTokens: 0, cacheReadTokens: 0,
  }), 12_000);
  assert.equal(anthropicCostMicros({
    model: "claude-haiku-5-5", inputTokens: 1000, outputTokens: 1000, cacheWriteTokens: 0, cacheReadTokens: 0,
  }), 600);
  assert.equal(anthropicCostMicros({
    model: "claude-haiku-5-5", inputTokens: 100_001, outputTokens: 0, cacheWriteTokens: 0, cacheReadTokens: 0,
  }), 50_001);
  assert.equal(anthropicCostMicros({
    model: "claude-sonnet-5-5", inputTokens: 1000, outputTokens: 1000,
    cacheWriteTokens: 0, cacheReadTokens: 0, webSearchRequests: 2,
  }), 32_000);
});

test("ElevenLabs Flash usage cost is based on billed input characters", () => {
  assert.equal(elevenLabsCostMicros(1000), 50_000);
  assert.equal(elevenLabsCostMicros(0), 0);
});
