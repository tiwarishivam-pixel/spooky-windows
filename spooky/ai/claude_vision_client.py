"""
Claude vision client with streaming. Port of ClaudeAPI.swift, using the
official Anthropic Python SDK instead of hand-written HTTP + SSE parsing.

In proxy mode the SDK's base_url points at the Cloudflare Worker, which
swaps in the real API key before forwarding to api.anthropic.com. Each
request then also carries the user's session token and says what kind of
request it is, because only voice questions use up the user's credits.
"""

import base64
import dataclasses
import datetime
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable

import anthropic

from spooky.ai.dictation_cleanup import DICTATION_CLEANUP_SYSTEM_PROMPT
from spooky.ai.model_router import FAST_MODEL
from spooky.core.app_configuration import AppConfiguration
from spooky.core.spooky_account import SpookyAccount, account_error_from_worker_response, build_worker_request_headers

logger = logging.getLogger(__name__)

# Spoken replies are short, but adaptive thinking tokens also count toward
# max_tokens, so leave headroom so a reply is never cut off mid-sentence.
RESPONSE_MAX_TOKENS = 4096
# The zoomed pointing check answers with one short tag; the headroom is for thinking tokens.
LOCATE_ELEMENT_MAX_TOKENS = 1024
DICTATION_CLEANUP_MAX_TOKENS = 2048

# Offered on every question; Claude only uses it when facts may have changed. The basic version on
# purpose: measured on a real question, the first word took about 4 s, and 11.5 s and twice the
# tokens with the newer filtering version (web_search_20260209). Two searches are plenty for a voice answer.
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 2}

# How long the previous question's screenshot keeps being sent with new questions.
EARLIER_SCREEN_MAX_AGE_SECONDS = 600.0

# Models that support the server-side refusal fallback ("default" mode).
MODELS_WITH_SERVER_SIDE_FALLBACK = {"claude-sonnet-5-5"}
SERVER_SIDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# What the worker is told each request is (x-spooky-request-kind). Only a question uses a credit.
REQUEST_KIND_QUESTION = "question"
REQUEST_KIND_POINTING_CHECK = "pointing-check"
REQUEST_KIND_ONBOARDING_DEMO = "onboarding-demo"
REQUEST_KIND_WALKTHROUGH_STEP = "walkthrough-step"
REQUEST_KIND_WALKTHROUGH_TASK = "walkthrough-task"
REQUEST_KIND_DICTATION_CLEANUP = "dictation-cleanup"
REQUEST_KIND_AGENT_TASK = "agent-task"
REQUEST_KIND_AGENT_STEP = "agent-step"


@dataclass(frozen=True)
class LabeledImage:
    image_bytes: bytes
    label: str


@dataclass(frozen=True)
class ConversationExchange:
    user_transcript: str
    assistant_response: str
    # What the screen looked like when this was asked. Only the latest exchange keeps them,
    # so "the page I just left" works without every old screenshot riding along each time.
    screenshot_images: tuple[LabeledImage, ...] = ()


class ClaudeResponseCancelled(Exception):
    pass


class ClaudeRefusedError(Exception):
    pass


def detect_image_media_type(image_bytes: bytes) -> str:
    # PNG files start with 89 50 4E 47. Screenshots are JPEG, but pasted images may be PNG.
    if image_bytes[:4] == b"\x89PNG":
        return "image/png"
    return "image/jpeg"


def drop_stale_earlier_screens(
    conversation_history: list[ConversationExchange], seconds_since_last_exchange: float | None
) -> list[ConversationExchange]:
    """
    The previous question's screen is there for "the page I just left". After a
    long gap it is rarely what the user means, and it costs as much as a fresh
    screenshot on every question, so it stops being sent.
    """
    if seconds_since_last_exchange is None or seconds_since_last_exchange <= EARLIER_SCREEN_MAX_AGE_SECONDS:
        return list(conversation_history)
    return [dataclasses.replace(exchange, screenshot_images=()) for exchange in conversation_history]


def describe_local_date_and_time(moment: datetime.datetime) -> str:
    """'Friday, 30 October 2026, 2:05 PM (India Standard Time, UTC+05:30)', for questions about today or deadlines."""
    utc_offset = moment.strftime("%z")
    utc_offset_text = f"UTC{utc_offset[:3]}:{utc_offset[3:]}" if utc_offset else "UTC offset unknown"
    hour_on_twelve_hour_clock = moment.hour % 12 or 12
    return (
        f"{moment.strftime('%A')}, {moment.day} {moment.strftime('%B %Y')}, "
        f"{hour_on_twelve_hour_clock}:{moment.strftime('%M %p')} ({moment.tzname() or 'local time'}, {utc_offset_text})"
    )


def _image_block(image_bytes: bytes) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": detect_image_media_type(image_bytes),
            "data": base64.standard_b64encode(image_bytes).decode("ascii"),
        },
    }


def build_request_messages(
    labeled_images: list[LabeledImage],
    conversation_history: list[ConversationExchange],
    user_prompt: str,
    local_date_and_time: str,
    context_notes: tuple[str, ...] = (),
) -> list[dict]:
    """The conversation so far, then the current screenshots, the date and time, and the question."""
    messages: list[dict] = []
    for exchange in conversation_history:
        if exchange.screenshot_images:
            earlier_screen_blocks: list[dict] = []
            for earlier_image in exchange.screenshot_images:
                earlier_screen_blocks.append(_image_block(earlier_image.image_bytes))
                earlier_screen_blocks.append(
                    {"type": "text", "text": f"earlier screen, when the user asked this: {earlier_image.label}"}
                )
            earlier_screen_blocks.append({"type": "text", "text": exchange.user_transcript})
            messages.append({"role": "user", "content": earlier_screen_blocks})
        else:
            messages.append({"role": "user", "content": exchange.user_transcript})
        messages.append({"role": "assistant", "content": exchange.assistant_response})

    current_message_content_blocks: list[dict] = []
    for labeled_image in labeled_images:
        current_message_content_blocks.append(_image_block(labeled_image.image_bytes))
        current_message_content_blocks.append({"type": "text", "text": labeled_image.label})
    current_message_content_blocks.append({"type": "text", "text": f"user's local date and time: {local_date_and_time}"})
    for context_note in context_notes:
        current_message_content_blocks.append({"type": "text", "text": context_note})
    current_message_content_blocks.append({"type": "text", "text": user_prompt})
    messages.append({"role": "user", "content": current_message_content_blocks})
    return messages


class TaskClaudeClient:
    """
    What a computer-use session or background job calls instead of the SDK: the same
    messages.create, with the task's labels on it and the worker's refusals as account errors.
    """

    def __init__(self, vision_client: "ClaudeVisionClient", task_kind: str = "background_agent") -> None:
        self.vision_client = vision_client
        self.task_kind = task_kind
        self.has_started = False
        self.task_id = str(uuid.uuid4())
        self.messages = self

    def create(self, **request_arguments):
        request_kind = REQUEST_KIND_AGENT_STEP if self.has_started else REQUEST_KIND_AGENT_TASK
        try:
            response = self.vision_client.anthropic_client.messages.create(
                **request_arguments,
                extra_headers=self.vision_client._worker_request_headers(request_kind, self.task_id, self.task_kind),
            )
            self.has_started = True
            return response
        except anthropic.APIStatusError as error:
            self.vision_client._raise_account_error_if_any(error)
            raise

    def report_status(self, status: str) -> None:
        """Update content-free server task history after the local task ends."""
        if not self.has_started or not self.vision_client.app_configuration.is_using_worker_proxy:
            return
        account = self.vision_client.spooky_account
        if account is None:
            return
        try:
            account.report_task_status(self.task_id, status)
        except Exception as error:
            logger.info("Could not update task status (%s)", type(error).__name__)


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

    def _worker_request_headers(
        self, request_kind: str, task_id: str | None = None, task_kind: str | None = None, model_choice: str | None = None
    ) -> dict:
        """Empty in direct mode, so requests to api.anthropic.com are exactly as before."""
        if not self.app_configuration.is_using_worker_proxy:
            return {}
        request_headers = build_worker_request_headers(self.app_configuration, self.spooky_account)
        request_headers["x-spooky-request-kind"] = request_kind
        request_headers["x-spooky-request-id"] = str(uuid.uuid4())
        if task_id:
            request_headers["x-spooky-task-id"] = task_id
        if task_kind:
            request_headers["x-spooky-task-kind"] = task_kind
        if model_choice:
            request_headers["x-spooky-model-choice"] = model_choice
        return request_headers

    def new_task_client(self, task_kind: str = "background_agent") -> "TaskClaudeClient":
        """For one task: its first request reserves a task credit, and later requests use its step budget."""
        return TaskClaudeClient(self, task_kind)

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
                logger.debug("Claude connection warmup failed (%s)", type(error).__name__)

        threading.Thread(target=send_warmup_request, name="claude-warmup", daemon=True).start()

    def analyze_images_streaming(
        self,
        labeled_images: list[LabeledImage],
        system_prompt: str,
        conversation_history: list[ConversationExchange],
        user_prompt: str,
        on_text_chunk: Callable[[str], None],
        cancellation_event: threading.Event,
        model: str | None = None,
        effort: str | None = None,
        context_notes: tuple[str, ...] = (),
        allow_web_search: bool = False,
        request_kind: str = REQUEST_KIND_QUESTION,
        task_id: str | None = None,
        model_choice: str | None = None,
    ) -> str:
        """
        Sends the screenshots + transcript to Claude and streams the reply.
        Calls on_text_chunk with the accumulated text so far after every chunk.
        Returns the full reply text. model and effort default to the client's own
        (the router in ai/model_router.py picks them per question). Raises an account
        error (core/spooky_account.py) when the worker refuses the request.
        """
        request_start_time = time.monotonic()
        model = model or self.model
        effort = effort or self.claude_effort

        messages = build_request_messages(
            labeled_images,
            conversation_history,
            user_prompt,
            describe_local_date_and_time(datetime.datetime.now().astimezone()),
            context_notes,
        )

        earlier_screen_images = [image for exchange in conversation_history for image in exchange.screenshot_images]
        payload_megabytes = sum(len(image.image_bytes) for image in labeled_images + earlier_screen_images) / 1_048_576
        logger.info(
            "Claude streaming request: model=%s, effort=%s, %.1fMB, %d image(s) + %d earlier screen(s)",
            model,
            effort,
            payload_megabytes,
            len(labeled_images),
            len(earlier_screen_images),
        )

        stream_arguments: dict = {
            "model": model,
            "max_tokens": RESPONSE_MAX_TOKENS,
            # The system prompt (about 3,700 tokens) is the same every turn, so it is
            # cached: later questions within 5 minutes read it at a tenth of the price.
            "system": [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
            "messages": messages,
            # Low effort keeps voice replies fast; raise it in .env if pointing feels inaccurate.
            "output_config": {"effort": effort},
            "extra_headers": self._worker_request_headers(request_kind, task_id, model_choice=model_choice),
        }
        if allow_web_search:
            stream_arguments["tools"] = [WEB_SEARCH_TOOL]
        if model in MODELS_WITH_SERVER_SIDE_FALLBACK:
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
            "Claude reply in %.1fs (%d input + %d cached / %d output tokens)",
            time.monotonic() - request_start_time,
            final_message.usage.input_tokens,
            final_message.usage.cache_read_input_tokens or 0,
            final_message.usage.output_tokens,
        )
        return accumulated_response_text

    def clean_up_dictation(self, dictated_text: str) -> str:
        """One short request on the fast model: a clean-up doesn't need more, and the user is waiting to see their words."""
        response_message = self.anthropic_client.beta.messages.create(
            model=FAST_MODEL,
            max_tokens=DICTATION_CLEANUP_MAX_TOKENS,
            system=DICTATION_CLEANUP_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"<dictation>{dictated_text}</dictation>"}],
            output_config={"effort": "low"},
            extra_headers=self._worker_request_headers(REQUEST_KIND_DICTATION_CLEANUP),
        )
        return "".join(block.text for block in response_message.content if block.type == "text").strip()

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
