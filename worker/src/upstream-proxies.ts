/**
 * Forwards requests to Claude, ElevenLabs and AssemblyAI with the owner's
 * keys, which never leave the worker. Callers have already checked who is
 * asking and whether they may.
 */

import type { Env } from "./environment.ts";

export async function forwardToAnthropic(requestBodyText: string, incomingHeaders: Headers, env: Env): Promise<Response> {
  const upstreamHeaders: Record<string, string> = {
    "x-api-key": env.ANTHROPIC_API_KEY,
    "anthropic-version": incomingHeaders.get("anthropic-version") || "2023-06-01",
    "content-type": "application/json",
  };
  // The SDK sends beta flags (for example the refusal-fallback beta) in this header.
  const anthropicBetaHeader = incomingHeaders.get("anthropic-beta");
  if (anthropicBetaHeader) {
    upstreamHeaders["anthropic-beta"] = anthropicBetaHeader;
  }

  const response = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: upstreamHeaders,
    body: requestBodyText,
  });

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/v1/messages] Anthropic API error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  return new Response(response.body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") || "text/event-stream",
      "cache-control": "no-cache",
    },
  });
}

export async function fetchAssemblyAIToken(env: Env): Promise<Response> {
  const response = await fetch("https://streaming.assemblyai.com/v3/token?expires_in_seconds=480", {
    method: "GET",
    headers: { authorization: env.ASSEMBLYAI_API_KEY },
  });

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/transcribe-token] AssemblyAI token error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  return new Response(await response.text(), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

export async function forwardToElevenLabs(
  requestBodyText: string,
  requestUrl: URL,
  env: Env,
  endpointSuffix: string,
  voiceId: string
): Promise<Response> {
  const response = await fetch(
    `https://api.elevenlabs.io/v1/text-to-speech/${voiceId}${endpointSuffix}${requestUrl.search}`,
    {
      method: "POST",
      headers: {
        "xi-api-key": env.ELEVENLABS_API_KEY,
        "content-type": "application/json",
      },
      body: requestBodyText,
    }
  );

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[${requestUrl.pathname}] ElevenLabs API error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  return new Response(response.body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") || "application/octet-stream",
    },
  });
}
