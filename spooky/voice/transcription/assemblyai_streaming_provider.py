"""
Streaming speech-to-text over AssemblyAI's v3 websocket.
Port of AssemblyAIStreamingTranscriptionProvider.swift.

Flow for one push-to-talk press:
  key down  -> start(): fetch a short-lived token, open the websocket
  holding   -> append_audio_chunk() for every 50 ms of microphone audio
  key up    -> request_final_transcript(): send ForceEndpoint, wait up to
               1.4 s for the final turn, then deliver whatever we have
"""

import json
import logging
import queue
import threading
from typing import Callable
from urllib.parse import urlencode

import httpx
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect as connect_websocket

from spooky.core.app_configuration import AppConfiguration

logger = logging.getLogger(__name__)

WEBSOCKET_BASE_URL = "wss://streaming.assemblyai.com/v3/ws"
DIRECT_TOKEN_URL = "https://streaming.assemblyai.com/v3/token?expires_in_seconds=480"
TARGET_SAMPLE_RATE = 16_000
EXPLICIT_FINAL_TRANSCRIPT_GRACE_PERIOD_SECONDS = 1.4

# Marker placed on the outgoing queue to stop the sender thread.
_STOP_SENDING = object()


class AssemblyAITranscriptionError(Exception):
    pass


def fetch_temporary_assemblyai_token(app_configuration: AppConfiguration) -> str:
    if app_configuration.is_using_worker_proxy:
        request_headers = {}
        if app_configuration.worker_app_secret:
            request_headers["x-spooky-app-secret"] = app_configuration.worker_app_secret
        response = httpx.post(
            f"{app_configuration.worker_base_url}/transcribe-token", headers=request_headers, timeout=15
        )
    else:
        response = httpx.get(
            DIRECT_TOKEN_URL,
            headers={"authorization": app_configuration.assemblyai_api_key},
            timeout=15,
        )

    if response.status_code >= 300:
        raise AssemblyAITranscriptionError(
            f"Failed to fetch AssemblyAI token (HTTP {response.status_code}): {response.text[:300]}"
        )
    token = response.json().get("token")
    if not token:
        raise AssemblyAITranscriptionError("Invalid token response from AssemblyAI.")
    return token


def build_websocket_url(temporary_token: str, keyterms: list[str]) -> str:
    query_parameters = {
        "sample_rate": str(TARGET_SAMPLE_RATE),
        "encoding": "pcm_s16le",
        "format_turns": "true",
        "speech_model": "u3-rt-pro",
        "token": temporary_token,
    }
    if keyterms:
        query_parameters["keyterms_prompt"] = json.dumps(keyterms)
    return f"{WEBSOCKET_BASE_URL}?{urlencode(query_parameters)}"


class AssemblyAIStreamingTranscriptionProvider:
    display_name = "AssemblyAI"

    def __init__(self, app_configuration: AppConfiguration) -> None:
        self.app_configuration = app_configuration

    def create_session(
        self,
        keyterms: list[str],
        on_transcript_update: Callable[[str], None],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> "AssemblyAIStreamingTranscriptionSession":
        return AssemblyAIStreamingTranscriptionSession(
            self.app_configuration, keyterms, on_transcript_update, on_final_transcript_ready, on_error
        )


class AssemblyAIStreamingTranscriptionSession:
    def __init__(
        self,
        app_configuration: AppConfiguration,
        keyterms: list[str],
        on_transcript_update: Callable[[str], None],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self.app_configuration = app_configuration
        self.keyterms = keyterms
        self.on_transcript_update = on_transcript_update
        self.on_final_transcript_ready = on_final_transcript_ready
        self.on_error = on_error

        self.state_lock = threading.Lock()
        # Audio and control messages share one queue so ForceEndpoint is
        # always sent after the last audio chunk, never before it.
        self.outgoing_message_queue: queue.Queue = queue.Queue()
        self.websocket_ready_event = threading.Event()
        self.websocket_connection = None

        self.has_delivered_final_transcript = False
        self.is_awaiting_explicit_final_transcript = False
        self.is_cancelled = False
        self.latest_transcript_text = ""
        self.active_turn_order: int | None = None
        self.active_turn_transcript_text = ""
        # turn_order -> (transcript_text, is_formatted)
        self.stored_turn_transcripts_by_order: dict[int, tuple[str, bool]] = {}
        self.explicit_final_transcript_deadline_timer: threading.Timer | None = None

    # MARK: - Public

    def start(self) -> None:
        """Opens the websocket on a background thread. Audio sent before it is ready is buffered."""
        threading.Thread(target=self._connect_and_receive, name="assemblyai-receive", daemon=True).start()
        threading.Thread(target=self._send_queued_messages, name="assemblyai-send", daemon=True).start()

    def append_audio_chunk(self, pcm16_audio_bytes: bytes) -> None:
        if not self.is_cancelled:
            self.outgoing_message_queue.put(pcm16_audio_bytes)

    def request_final_transcript(self) -> None:
        with self.state_lock:
            if self.has_delivered_final_transcript:
                return
            self.is_awaiting_explicit_final_transcript = True
            self._schedule_explicit_final_transcript_deadline()
        self.outgoing_message_queue.put(json.dumps({"type": "ForceEndpoint"}))

    def cancel(self) -> None:
        with self.state_lock:
            self.is_cancelled = True
            self._cancel_deadline_timer()
        self.outgoing_message_queue.put(json.dumps({"type": "Terminate"}))
        self.outgoing_message_queue.put(_STOP_SENDING)
        self._close_websocket()

    # MARK: - Websocket threads

    def _connect_and_receive(self) -> None:
        try:
            temporary_token = fetch_temporary_assemblyai_token(self.app_configuration)
            if self.is_cancelled:
                return
            self.websocket_connection = connect_websocket(
                build_websocket_url(temporary_token, self.keyterms), open_timeout=10
            )
            while True:
                incoming_message = self.websocket_connection.recv()
                if isinstance(incoming_message, bytes):
                    incoming_message = incoming_message.decode("utf-8", errors="replace")
                self._handle_incoming_text_message(incoming_message)
        except ConnectionClosed:
            with self.state_lock:
                if self.is_awaiting_explicit_final_transcript and not self.has_delivered_final_transcript:
                    self._deliver_final_transcript_if_needed(self._best_available_transcript_text())
        except Exception as error:
            self._fail_session(error)
        finally:
            self.websocket_ready_event.set()
            self.outgoing_message_queue.put(_STOP_SENDING)

    def _send_queued_messages(self) -> None:
        self.websocket_ready_event.wait()
        while True:
            outgoing_message = self.outgoing_message_queue.get()
            if outgoing_message is _STOP_SENDING:
                return
            websocket_connection = self.websocket_connection
            if websocket_connection is None:
                return
            try:
                websocket_connection.send(outgoing_message)
            except ConnectionClosed:
                return
            except Exception as error:
                self._fail_session(error)
                return

    # MARK: - Message handling

    def _handle_incoming_text_message(self, message_text: str) -> None:
        message_payload = json.loads(message_text)
        message_type = str(message_payload.get("type", "")).lower()

        if message_type == "begin":
            self.websocket_ready_event.set()
        elif message_type == "turn":
            self._handle_turn_message(message_payload)
        elif message_type == "termination":
            with self.state_lock:
                if self.is_awaiting_explicit_final_transcript and not self.has_delivered_final_transcript:
                    self._deliver_final_transcript_if_needed(self._best_available_transcript_text())
        elif message_type == "error":
            error_text = message_payload.get("error") or message_payload.get("message") or "AssemblyAI returned an error."
            self._fail_session(AssemblyAITranscriptionError(error_text))

    def _handle_turn_message(self, turn_message: dict) -> None:
        transcript_text = (turn_message.get("transcript") or "").strip()
        is_end_of_turn = turn_message.get("end_of_turn") is True
        is_turn_formatted = turn_message.get("turn_is_formatted") is True

        with self.state_lock:
            turn_order = turn_message.get("turn_order")
            if turn_order is None:
                turn_order = self.active_turn_order
            if turn_order is None:
                turn_order = max(self.stored_turn_transcripts_by_order, default=-1) + 1

            if is_end_of_turn or is_turn_formatted:
                self.active_turn_order = None
                self.active_turn_transcript_text = ""
                self._store_turn_transcript(transcript_text, turn_order, is_turn_formatted)
            else:
                self.active_turn_order = turn_order
                self.active_turn_transcript_text = transcript_text

            full_transcript_text = self._compose_full_transcript()
            self.latest_transcript_text = full_transcript_text

            if self.is_awaiting_explicit_final_transcript and (is_end_of_turn or is_turn_formatted):
                self._deliver_final_transcript_if_needed(self._best_available_transcript_text())

        if full_transcript_text:
            self.on_transcript_update(full_transcript_text)

    def _store_turn_transcript(self, transcript_text: str, turn_order: int, is_formatted: bool) -> None:
        if not transcript_text:
            return
        existing_turn_transcript = self.stored_turn_transcripts_by_order.get(turn_order)
        # Never replace a formatted turn with an unformatted copy of the same turn.
        if existing_turn_transcript is not None and existing_turn_transcript[1] and not is_formatted:
            return
        self.stored_turn_transcripts_by_order[turn_order] = (transcript_text, is_formatted)

    def _compose_full_transcript(self) -> str:
        transcript_segments = [
            transcript_text
            for _, (transcript_text, _) in sorted(self.stored_turn_transcripts_by_order.items())
            if transcript_text
        ]
        if self.active_turn_transcript_text.strip():
            transcript_segments.append(self.active_turn_transcript_text.strip())
        return " ".join(transcript_segments)

    def _best_available_transcript_text(self) -> str:
        return self._compose_full_transcript().strip() or self.latest_transcript_text.strip()

    # MARK: - Final transcript delivery (call with state_lock held)

    def _schedule_explicit_final_transcript_deadline(self) -> None:
        self._cancel_deadline_timer()

        def deliver_when_deadline_passes() -> None:
            with self.state_lock:
                self._deliver_final_transcript_if_needed(self._best_available_transcript_text())

        self.explicit_final_transcript_deadline_timer = threading.Timer(
            EXPLICIT_FINAL_TRANSCRIPT_GRACE_PERIOD_SECONDS, deliver_when_deadline_passes
        )
        self.explicit_final_transcript_deadline_timer.daemon = True
        self.explicit_final_transcript_deadline_timer.start()

    def _cancel_deadline_timer(self) -> None:
        if self.explicit_final_transcript_deadline_timer is not None:
            self.explicit_final_transcript_deadline_timer.cancel()
            self.explicit_final_transcript_deadline_timer = None

    def _deliver_final_transcript_if_needed(self, transcript_text: str) -> None:
        if self.has_delivered_final_transcript or self.is_cancelled:
            return
        self.has_delivered_final_transcript = True
        self._cancel_deadline_timer()
        self.outgoing_message_queue.put(json.dumps({"type": "Terminate"}))
        self.outgoing_message_queue.put(_STOP_SENDING)
        # Hand off on a fresh thread so the callback never runs while we hold state_lock.
        threading.Thread(
            target=self.on_final_transcript_ready, args=(transcript_text,), daemon=True
        ).start()

    def _fail_session(self, error: Exception) -> None:
        with self.state_lock:
            if self.is_cancelled:
                return
            latest_transcript_text = self._best_available_transcript_text()
            if (
                self.is_awaiting_explicit_final_transcript
                and not self.has_delivered_final_transcript
                and latest_transcript_text
            ):
                logger.warning("AssemblyAI error during active session, using partial transcript: %s", error)
                self._deliver_final_transcript_if_needed(latest_transcript_text)
                return
            if self.has_delivered_final_transcript:
                return
        logger.error("AssemblyAI session failed: %s", error)
        self.on_error(error)

    def _close_websocket(self) -> None:
        websocket_connection = self.websocket_connection
        if websocket_connection is not None:
            try:
                websocket_connection.close()
            except Exception:
                pass
