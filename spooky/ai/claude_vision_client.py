"""
Claude vision client with streaming. Port of ClaudeAPI.swift, using the
official Anthropic Python SDK instead of hand-written HTTP + SSE parsing.

In proxy mode the SDK's base_url points at the Cloudflare Worker, which
swaps in the real API key before forwarding to api.anthropic.com. Each
request then also carries the user's session token and says what kind of
request it is, because only voice questions use up the user's credits.
"""

import base64
import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable

import anthropic

from spooky.core.app_configuration import AppConfiguration
from spooky.core.spooky_account import SpookyAccount, account_error_from_worker_response, build_worker_request_headers

logger = logging.getLogger(__name__)

# Spoken replies are short, but adaptive thinking tokens also count toward
# max_tokens, so leave headroom so a reply is never cut off mid-sentence.
RESPONSE_MAX_TOKENS = 4096
# The zoomed pointing check answers with one short tag; the headroom is for thinking tokens.
LOCATE_ELEMENT_MAX_TOKENS = 1024

# Models that support the server-side refusal fallback ("default" mode).
MODELS_WITH_SERVER_SIDE_FALLBACK = {"claude-sonnet-5-5"}
SERVER_SIDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# What the worker is told each request is (x-spooky-request-kind). Only a question uses a credit.
REQUEST_KIND_QUESTION = "question"
REQUEST_KIND_POINTING_CHECK = "pointing-check"
REQUEST_KIND_ONBOARDING_DEMO = "onboarding-demo"


@dataclass(frozen=True)
class LabeledImage:
    image_bytes: bytes
    label: str


@dataclass(frozen=True)
class ConversationExchange:
    user_transcript: str
    assistant_response: str


class ClaudeResponseCancelled(Exception):
    pass


class ClaudeRefusedError(Exception):
    pass


def detect_image_media_type(image_bytes: bytes) -> str:
    # PNG files start with 89 50 4E 47. Screenshots are JPEG, but pasted images may be PNG.
    if image_bytes[:4] == b"\x89PNG":
        return "image/png"
    return "image/jpeg"


class ClaudeVisionClient:
    def __init__(
        self, app_configuration: AppConfiguration, model: str, spooky_account: SpookyAccount | None = None
    ) -> None:
        self.model = model
        self.claude_effort = app_configuration.claude_effort
        self.app_configuration = app_configuration
        self.spooky_account = spooky_account

        if app_configuration.is_using_worker_proxy:
            # The worker overwrites x-api-key with the real secret, so this value is a placeholder.
            # The worker's own headers (session token) are added per request: the user may sign in later.
            self.anthropic_client = anthropic.Anthropic(
                api_key="key-lives-on-the-worker",
                base_url=app_configuration.worker_base_url,
                timeout=120.0,
            )
        else:
            self.anthropic_client = anthropic.Anthropic(
                api_key=app_configuration.anthropic_api_key,
                timeout=120.0,
            )

    def _worker_request_headers(self, request_kind: str) -> dict:
        """Empty in direct mode, so requests to api.anthropic.com are exactly as before."""
        if not self.app_configuration.is_using_worker_proxy:
            return {}
        request_headers = build_worker_request_headers(self.app_configuration, self.spooky_account)
        request_headers["x-spooky-request-kind"] = request_kind
        return request_headers

    def _raise_account_error_if_any(self, error: anthropic.APIStatusError) -> None:
        """Out of questions, signed out, too fast: the worker's own refusals, raised as account errors."""
        if not self.app_configuration.is_using_worker_proxy:
            return
        account_error = account_error_from_worker_response(error.status_code, error.body)
        if account_error is None:
            return
        if self.spooky_account is not None:
            self.spooky_account.handle_worker_error(account_error)
        raise account_error from error

    def warm_up_connection_in_background(self) -> None:
        """
        Opens the HTTPS connection early (the original's TLS warmup), so the first
        real request, which carries megabytes of screenshots, skips the cold handshake.
        """

        def send_warmup_request() -> None:
            try:
                self.anthropic_client.models.list(limit=1)
            except Exception as error:
                # Expected through the worker (it has no /v1/models route); the handshake is what matters.
                logger.debug("Claude connection warmup: %s", error)

        threading.Thread(target=send_warmup_request, name="claude-warmup", daemon=True).start()

    def analyze_images_streaming(
        self,
        labeled_images: list[LabeledImage],
        system_prompt: str,
        conversation_history: list[ConversationExchange],
        user_prompt: str,
        on_text_chunk: Callable[[str], None],
        cancellation_event: threading.Event,
        request_kind: str = REQUEST_KIND_QUESTION,
    ) -> str:
        """
        Sends the screenshots + transcript to Claude and streams the reply.
        Calls on_text_chunk with the accumulated text so far after every chunk.
        Returns the full reply text. Raises an account error (core/spooky_account.py)
        when the worker refuses the request.
        """
        request_start_time = time.monotonic()

        messages: list[dict] = []
        for exchange in conversation_history:
            messages.append({"role": "user", "content": exchange.user_transcript})
            messages.append({"role": "assistant", "content": exchange.assistant_response})

        current_message_content_blocks: list[dict] = []
        for labeled_image in labeled_images:
            current_message_content_blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": detect_image_media_type(labeled_image.image_bytes),
                        "data": base64.standard_b64encode(labeled_image.image_bytes).decode("ascii"),
                    },
                }
            )
            current_message_content_blocks.append({"type": "text", "text": labeled_image.label})
        current_message_content_blocks.append({"type": "text", "text": user_prompt})
        messages.append({"role": "user", "content": current_message_content_blocks})

        payload_megabytes = sum(len(image.image_bytes) for image in labeled_images) / 1_048_576
        logger.info(
            "Claude streaming request: model=%s, %.1fMB, %d image(s)",
            self.model,
            payload_megabytes,
            len(labeled_images),
        )

        stream_arguments: dict = {
            "model": self.model,
            "max_tokens": RESPONSE_MAX_TOKENS,
            "system": system_prompt,
            "messages": messages,
            # Low effort keeps voice replies fast; raise it in .env if pointing feels inaccurate.
            "output_config": {"effort": self.claude_effort},
            "extra_headers": self._worker_request_headers(request_kind),
        }
        if self.model in MODELS_WITH_SERVER_SIDE_FALLBACK:
            # If a safety classifier declines, the API retries on a fallback model in the same call.
            stream_arguments["betas"] = [SERVER_SIDE_FALLBACK_BETA]
            stream_arguments["fallbacks"] = "default"

        accumulated_response_text = ""
        try:
            with self.anthropic_client.beta.messages.stream(**stream_arguments) as response_stream:
                for text_chunk in response_stream.text_stream:
                    if cancellation_event.is_set():
                        raise ClaudeResponseCancelled()
                    accumulated_response_text += text_chunk
                    on_text_chunk(accumulated_response_text)
                final_message = response_stream.get_final_message()
        except anthropic.APIStatusError as error:
            self._raise_account_error_if_any(error)
            raise

        if final_message.stop_reason == "refusal":
            raise ClaudeRefusedError(f"Claude declined the request: {final_message.stop_details}")

        logger.info(
            "Claude reply in %.1fs (%d input / %d output tokens)",
            time.monotonic() - request_start_time,
            final_message.usage.input_tokens,
            final_message.usage.output_tokens,
        )
        return accumulated_response_text

    def locate_element_in_image(self, image_bytes: bytes, system_prompt: str, user_prompt: str) -> str:
        """
        One short, non-streaming request about a single image, used for the
        zoomed-in pointing check. Returns the reply text (a [POINT] tag).
        """
        request_start_time = time.monotonic()
        try:
            response_message = self._create_pointing_check_message(image_bytes, system_prompt, user_prompt)
        except anthropic.APIStatusError as error:
            self._raise_account_error_if_any(error)
            raise
        reply_text = "".join(block.text for block in response_message.content if block.type == "text")
        logger.info(
            "Zoomed pointing check in %.1fs (%d input / %d output tokens): %s",
            time.monotonic() - request_start_time,
            response_message.usage.input_tokens,
            response_message.usage.output_tokens,
            reply_text.strip()[:60],
        )
        return reply_text

    def _create_pointing_check_message(self, image_bytes: bytes, system_prompt: str, user_prompt: str):
        return self.anthropic_client.beta.messages.create(
            model=self.model,
            max_tokens=LOCATE_ELEMENT_MAX_TOKENS,
            system=system_prompt,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": detect_image_media_type(image_bytes),
                                "data": base64.standard_b64encode(image_bytes).decode("ascii"),
                            },
                        },
                        {"type": "text", "text": user_prompt},
                    ],
                }
            ],
            # Finding one element in a close-up is a quick look, not a reasoning task.
            output_config={"effort": "low"},
            # Uses no question credit (the worker caps how many a question may have).
            extra_headers=self._worker_request_headers(REQUEST_KIND_POINTING_CHECK),
        )
