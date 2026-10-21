/**
 * Spooky Proxy Worker
 *
 * Proxies requests to Claude, ElevenLabs and AssemblyAI so the app never
 * ships with raw API keys. Keys are stored as Cloudflare secrets.
 *
 * Routes:
 *   POST /v1/messages        → Anthropic Messages API (streaming). This is the
 *                              path the official Anthropic SDK calls when its
 *                              base_url points at this worker.
 *   POST /chat               → same as /v1/messages (kept from the macOS version)
 *   POST /tts                → ElevenLabs TTS API (query string such as
 *                              ?output_format=pcm_22050 is forwarded)
 *   POST /tts-with-timestamps → ElevenLabs TTS with per-character timings, which
 *                              the app uses to time its on-screen drawings
 *   POST /transcribe-token   → short-lived AssemblyAI streaming token
 *
 * Changes from the original worker:
 *   - /v1/messages route and anthropic-beta header forwarding (for the SDK)
 *   - TTS query string forwarding (Windows app asks for raw PCM, not MP3)
 *   - optional SPOOKY_APP_SECRET: when set, requests must send a matching
 *     x-spooky-app-secret header, so strangers can't spend your API credits
 */

interface Env {
  ANTHROPIC_API_KEY: string;
  ELEVENLABS_API_KEY: string;
  ELEVENLABS_VOICE_ID: string;
  ASSEMBLYAI_API_KEY: string;
  SPOOKY_APP_SECRET?: string;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (request.method !== "POST") {
      return new Response("Method not allowed", { status: 405 });
    }

    if (env.SPOOKY_APP_SECRET && request.headers.get("x-spooky-app-secret") !== env.SPOOKY_APP_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    try {
      if (url.pathname === "/v1/messages" || url.pathname === "/chat") {
        return await handleChat(request, env);
      }

      if (url.pathname === "/tts") {
        return await handleTTS(request, url, env, "");
      }

      if (url.pathname === "/tts-with-timestamps") {
        return await handleTTS(request, url, env, "/with-timestamps");
      }

      if (url.pathname === "/transcribe-token") {
        return await handleTranscribeToken(env);
      }
    } catch (error) {
      console.error(`[${url.pathname}] Unhandled error:`, error);
      return new Response(
        JSON.stringify({ error: String(error) }),
        { status: 500, headers: { "content-type": "application/json" } }
      );
    }

    return new Response("Not found", { status: 404 });
  },
};

async function handleChat(request: Request, env: Env): Promise<Response> {
  const body = await request.text();

  const upstreamHeaders: Record<string, string> = {
    "x-api-key": env.ANTHROPIC_API_KEY,
    "anthropic-version": request.headers.get("anthropic-version") || "2023-06-01",
    "content-type": "application/json",
  };
  // The SDK sends beta flags (for example the refusal-fallback beta) in this header.
  const anthropicBetaHeader = request.headers.get("anthropic-beta");
  if (anthropicBetaHeader) {
    upstreamHeaders["anthropic-beta"] = anthropicBetaHeader;
  }

  const response = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: upstreamHeaders,
    body,
  });

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/chat] Anthropic API error ${response.status}: ${errorBody}`);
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

async function handleTranscribeToken(env: Env): Promise<Response> {
  const response = await fetch(
    "https://streaming.assemblyai.com/v3/token?expires_in_seconds=480",
    {
      method: "GET",
      headers: {
        authorization: env.ASSEMBLYAI_API_KEY,
      },
    }
  );

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[/transcribe-token] AssemblyAI token error ${response.status}: ${errorBody}`);
    return new Response(errorBody, {
      status: response.status,
      headers: { "content-type": "application/json" },
    });
  }

  const data = await response.text();
  return new Response(data, {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

async function handleTTS(request: Request, url: URL, env: Env, endpointSuffix: string): Promise<Response> {
  const body = await request.text();
  const voiceId = env.ELEVENLABS_VOICE_ID;

  const response = await fetch(
    `https://api.elevenlabs.io/v1/text-to-speech/${voiceId}${endpointSuffix}${url.search}`,
    {
      method: "POST",
      headers: {
        "xi-api-key": env.ELEVENLABS_API_KEY,
        "content-type": "application/json",
      },
      body,
    }
  );

  if (!response.ok) {
    const errorBody = await response.text();
    console.error(`[${url.pathname}] ElevenLabs API error ${response.status}: ${errorBody}`);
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
