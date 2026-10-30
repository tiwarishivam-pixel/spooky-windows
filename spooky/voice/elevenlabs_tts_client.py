"""
Text-to-speech through ElevenLabs. Port of ElevenLabsTTSClient.swift.

We ask ElevenLabs for raw 16-bit PCM instead of MP3 so we can play it with
sounddevice directly, with no MP3 decoder (ffmpeg) to install on Windows.

The request goes to the "with timestamps" endpoint, which also returns when
each character is spoken. Drawings use that to appear exactly as their words
are said.

Everything played is also registered with the PlaybackReference, so the echo
canceller can take Spooky's voice back out of the microphone.
"""

import base64
import bisect
import logging
import queue
import threading
import time
from dataclasses import dataclass

import httpx
import numpy
import sounddevice

from spooky.core.app_configuration import AppConfiguration
from spooky.core.spooky_account import (
    SpookyAccount,
    account_error_from_worker_response,
    build_worker_request_headers,
    read_response_body,
)
from spooky.voice.playback_reference import PlaybackReference

logger = logging.getLogger(__name__)

ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
PCM_SAMPLE_RATE = 22050
PCM_OUTPUT_FORMAT = f"pcm_{PCM_SAMPLE_RATE}"
# Pooled connections stay open this long, so a connection warmed while the user
# is still talking is still there when the answer is ready to be spoken.
CONNECTION_KEEPALIVE_SECONDS = 60.0


class ElevenLabsTTSError(Exception):
    pass


@dataclass(frozen=True)
class SpeechTiming:
    # time.monotonic() when the audio started playing.
    playback_start_time: float
    duration_seconds: float
    text_length: int
    # Seconds from the start of the audio at which each character of the text
    # begins. Empty if ElevenLabs sent no timings; positions are then estimated.
    character_start_seconds: tuple[float, ...]

    @property
    def playback_end_time(self) -> float:
        return self.playback_start_time + self.duration_seconds

    def seconds_into_speech_for_character(self, character_offset: int) -> float:
        if character_offset <= 0:
            return 0.0
        if self.character_start_seconds:
            if character_offset < len(self.character_start_seconds):
                return self.character_start_seconds[character_offset]
            return self.duration_seconds
        # No timings: assume the words are spread evenly over the clip.
        return self.duration_seconds * min(1.0, character_offset / max(1, self.text_length))

    def character_offset_at(self, current_time: float) -> int:
        """How far through the text the voice has got at this moment, for captions."""
        seconds_into_speech = current_time - self.playback_start_time
        if seconds_into_speech <= 0:
            return 0
        if seconds_into_speech >= self.duration_seconds:
            return self.text_length
        if self.character_start_seconds:
            return bisect.bisect_right(self.character_start_seconds, seconds_into_speech)
        return int(self.text_length * seconds_into_speech / self.duration_seconds)


class ElevenLabsTTSClient:
    def __init__(
        self,
        app_configuration: AppConfiguration,
        playback_reference: PlaybackReference | None = None,
        spooky_account: SpookyAccount | None = None,
    ) -> None:
        self.app_configuration = app_configuration
        self.spooky_account = spooky_account
        self.is_using_worker_proxy = app_configuration.is_using_worker_proxy
        self.default_voice_id = app_configuration.elevenlabs_voice_id
        # Chosen in the panel; empty means the default voice.
        self.selected_voice_id = ""
        self.voice_speed = 1.0
        if app_configuration.is_using_worker_proxy:
            self.worker_tts_url = f"{app_configuration.worker_base_url}/tts-with-timestamps"
            # Any request to the worker opens the connection; it has no cheap route of its own.
            self.warm_up_url = f"{app_configuration.worker_base_url}/"
            # Built per request (request_headers below): the session token arrives when the user signs in.
            self.direct_request_headers = {}
        else:
            self.worker_tts_url = None
            self.warm_up_url = "https://api.elevenlabs.io/v1/models"
            self.direct_request_headers = {"xi-api-key": app_configuration.elevenlabs_api_key}

        self.http_client = httpx.Client(
            timeout=httpx.Timeout(30.0, read=60.0), limits=httpx.Limits(keepalive_expiry=CONNECTION_KEEPALIVE_SECONDS)
        )
        self.playback_reference = playback_reference or PlaybackReference()
        # sounddevice.play is non-blocking, so we track when the clip should end ourselves.
        self.playback_expected_end_time = 0.0
        self.active_streaming_speech: StreamingSpeech | None = None

    @property
    def tts_url(self) -> str:
        if self.worker_tts_url is not None:
            return self.worker_tts_url
        voice_id = self.selected_voice_id or self.default_voice_id
        return f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps"

    @property
    def voice_identity(self) -> str:
        """Tells apart clips made with different voices, whichever way the request is sent."""
        return f"{self.tts_url}|{self.selected_voice_id}"

    @property
    def request_headers(self) -> dict:
        if self.app_configuration.is_using_worker_proxy:
            return build_worker_request_headers(self.app_configuration, self.spooky_account)
        return self.direct_request_headers

    def warm_up_connection_in_background(self) -> None:
        """
        Opens the HTTPS connection while the user is still talking (HeyClicky warms
        its paths before you speak), so the first piece of the answer skips the handshake.
        """

        def send_warmup_request() -> None:
            try:
                self.http_client.get(self.warm_up_url, headers=self.request_headers, timeout=10)
            except Exception as error:
                logger.debug("ElevenLabs connection warmup: %s", error)

        threading.Thread(target=send_warmup_request, name="elevenlabs-warmup", daemon=True).start()

    def speak_text(self, text: str) -> SpeechTiming:
        """Fetches the audio and starts playing it. Returns as soon as playback begins."""
        synthesized_speech = self.synthesize(text)
        sounddevice.play(synthesized_speech.pcm_samples, samplerate=PCM_SAMPLE_RATE)
        playback_start_time = time.monotonic()
        self.playback_reference.add_played_clip(playback_start_time, synthesized_speech.pcm_samples, PCM_SAMPLE_RATE)
        self.playback_expected_end_time = playback_start_time + synthesized_speech.duration_seconds
        logger.info(
            "ElevenLabs TTS: playing %.1f s of audio (%d character timings)",
            synthesized_speech.duration_seconds,
            len(synthesized_speech.character_start_seconds),
        )
        return synthesized_speech.timing_from(playback_start_time)

    def start_streaming_speech(self, on_speech_error) -> "StreamingSpeech":
        """Speech fed one piece at a time while the reply is still being written (see StreamingSpeech)."""
        self.stop_playback()
        self.active_streaming_speech = StreamingSpeech(self, on_speech_error)
        return self.active_streaming_speech

    def synthesize(self, text: str) -> "SynthesizedSpeech":
        """Fetches the audio and per-character timings for the text, without playing it."""
        request_headers = dict(self.request_headers)
        if self.is_using_worker_proxy and self.selected_voice_id:
            # The worker holds the voice setting, so it is asked for this one by name.
            request_headers["x-spooky-voice-id"] = self.selected_voice_id
        response = self.http_client.post(
            self.tts_url,
            params={"output_format": PCM_OUTPUT_FORMAT},
            headers=request_headers,
            json={
                "text": text,
                "model_id": ELEVENLABS_MODEL_ID,
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "speed": self.voice_speed},
            },
        )
        if response.status_code >= 300:
            if self.app_configuration.is_using_worker_proxy:
                account_error = account_error_from_worker_response(response.status_code, read_response_body(response))
                if account_error is not None:
                    if self.spooky_account is not None:
                        self.spooky_account.handle_worker_error(account_error)
                    raise account_error
            raise ElevenLabsTTSError(f"TTS API error ({response.status_code}): {response.text[:500]}")

        response_body = response.json()
        pcm_samples = numpy.frombuffer(base64.b64decode(response_body["audio_base64"]), dtype=numpy.int16)
        alignment = response_body.get("alignment") or {}
        return SynthesizedSpeech(
            pcm_samples=pcm_samples,
            text_length=len(text),
            character_start_seconds=tuple(alignment.get("character_start_times_seconds") or ()),
        )

    @property
    def is_playing(self) -> bool:
        if self.active_streaming_speech is not None and self.active_streaming_speech.is_active:
            return True
        return time.monotonic() < self.playback_expected_end_time

    def stop_playback(self) -> None:
        if self.active_streaming_speech is not None:
            self.active_streaming_speech.stop()
            self.active_streaming_speech = None
        if time.monotonic() < self.playback_expected_end_time:
            sounddevice.stop()
            self.playback_reference.stop_playback_at(time.monotonic())
        self.playback_expected_end_time = 0.0


@dataclass(frozen=True)
class SynthesizedSpeech:
    pcm_samples: numpy.ndarray
    text_length: int
    character_start_seconds: tuple[float, ...]

    @property
    def duration_seconds(self) -> float:
        return len(self.pcm_samples) / PCM_SAMPLE_RATE

    def timing_from(self, playback_start_time: float) -> SpeechTiming:
        return SpeechTiming(
            playback_start_time=playback_start_time,
            duration_seconds=self.duration_seconds,
            text_length=self.text_length,
            character_start_seconds=self.character_start_seconds,
        )


class StreamingSpeech:
    """
    Speaks a reply piece by piece while Claude is still writing it.

    Two background threads: one fetches the audio for each piece as soon as it
    is added, the other plays the pieces in order, back to back. While a piece
    plays, the next one is already being fetched, so there is no wait between
    them. When a piece starts playing, its callback gets the piece's timing,
    which is what its drawings are scheduled against.

    While nothing has been queued yet, a short spoken acknowledgement can be
    slipped in ahead ("okay, one sec"), so a slow answer doesn't start in silence.
    """

    def __init__(self, tts_client: ElevenLabsTTSClient, on_speech_error) -> None:
        self.tts_client = tts_client
        self.on_speech_error = on_speech_error
        self.texts_to_synthesize: queue.Queue = queue.Queue()
        self.speech_ready_to_play: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.has_reported_error = False
        self.is_active = True
        # Guards the play queue, so an acknowledgement can never land behind the first piece.
        self.play_queue_lock = threading.Lock()
        self.has_queued_any_piece = False
        threading.Thread(target=self._synthesize_pieces, name="speech-synthesis", daemon=True).start()
        threading.Thread(target=self._play_pieces, name="speech-playback", daemon=True).start()

    def add_piece(self, text: str, on_piece_started) -> None:
        """
        Queues a piece of text; on_piece_started(SpeechTiming) runs (on the
        playback thread) as it starts. An empty text is a silent piece: it takes
        no time, but its callback still waits its turn behind the pieces before
        it, so drawings with nothing to say alongside appear after the words
        that came before them, not ahead of them.
        """
        self.texts_to_synthesize.put((text, on_piece_started))

    def play_acknowledgement_if_nothing_queued(self, acknowledgement_speech: "SynthesizedSpeech") -> bool:
        """Plays the clip now if the answer hasn't started; returns whether it was queued."""
        with self.play_queue_lock:
            if self.has_queued_any_piece or self.stop_event.is_set():
                return False
            self.speech_ready_to_play.put((acknowledgement_speech, None))
            return True

    def finish(self) -> None:
        """No more pieces are coming; playback ends after the last one."""
        self.texts_to_synthesize.put(None)

    def stop(self) -> None:
        self.stop_event.set()
        self.texts_to_synthesize.put(None)
        self.speech_ready_to_play.put(None)
        self.tts_client.playback_reference.stop_playback_at(time.monotonic())

    def _queue_for_playback(self, queued_item) -> None:
        with self.play_queue_lock:
            self.has_queued_any_piece = True
            self.speech_ready_to_play.put(queued_item)

    def _synthesize_pieces(self) -> None:
        while True:
            queued_item = self.texts_to_synthesize.get()
            if queued_item is None or self.stop_event.is_set():
                self.speech_ready_to_play.put(None)
                return
            text, on_piece_started = queued_item
            if not text.strip():
                silence = SynthesizedSpeech(pcm_samples=numpy.zeros(0, dtype=numpy.int16), text_length=0, character_start_seconds=())
                self._queue_for_playback((silence, on_piece_started))
                continue
            try:
                self._queue_for_playback((self.tts_client.synthesize(text), on_piece_started))
            except Exception as error:
                logger.error("ElevenLabs TTS error: %s", error)
                if not self.has_reported_error:
                    self.has_reported_error = True
                    self.on_speech_error(error)

    def _play_pieces(self) -> None:
        try:
            while True:
                queued_item = self.speech_ready_to_play.get()
                if queued_item is None or self.stop_event.is_set():
                    return
                synthesized_speech, on_piece_started = queued_item
                is_silent_piece = synthesized_speech.duration_seconds == 0
                if not is_silent_piece:
                    sounddevice.play(synthesized_speech.pcm_samples, samplerate=PCM_SAMPLE_RATE)
                playback_start_time = time.monotonic()
                piece_end_time = playback_start_time + synthesized_speech.duration_seconds
                if not is_silent_piece:
                    self.tts_client.playback_reference.add_played_clip(
                        playback_start_time, synthesized_speech.pcm_samples, PCM_SAMPLE_RATE
                    )
                    self.tts_client.playback_expected_end_time = piece_end_time
                    logger.info(
                        "ElevenLabs TTS: playing a %.1f s piece (%d character timings)",
                        synthesized_speech.duration_seconds,
                        len(synthesized_speech.character_start_seconds),
                    )
                try:
                    # An acknowledgement has no callback: nothing is drawn with it.
                    if on_piece_started is not None:
                        on_piece_started(synthesized_speech.timing_from(playback_start_time))
                except Exception:
                    logger.exception("Starting a speech piece's visuals failed")
                while time.monotonic() < piece_end_time:
                    if self.stop_event.wait(0.02):
                        sounddevice.stop()
                        return
        finally:
            self.is_active = False
