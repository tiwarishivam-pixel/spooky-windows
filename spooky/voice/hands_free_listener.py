"""
Hands-free listening, HeyClicky's always-on mode: no key to hold.

The microphone stays open (echo-cancelled) and every chunk comes through
here on the audio thread. Nothing is sent anywhere until the user actually
talks: the SpeechTurnDetector spots the start of speech, and only then does
the manager open a transcription session for that turn.

Opening the session takes a moment, so the audio is never lost: the second
and a half before speech was detected (the pre-roll, which holds the
first words) and everything said since are buffered until the session is
attached, then handed over in order, and later chunks go straight to it.

on_speech_started and on_turn_ended run on the audio thread; the manager
hands them to the main thread.
"""

import threading
from collections import deque
from typing import Callable

from spooky.voice.speech_turn_detector import DEFAULT_TURN_END_SILENCE_SECONDS, SpeechTurnDetector, TurnEvent

# 1.5 s of 50 ms chunks: talking over Spooky takes about a second to be sure of,
# and the words said meanwhile must still reach the transcriber.
PRE_ROLL_CHUNK_COUNT = 30


class HandsFreeListener:
    def __init__(
        self,
        on_speech_started: Callable[[], None],
        on_turn_ended: Callable[[], None],
        turn_end_silence_seconds: float = DEFAULT_TURN_END_SILENCE_SECONDS,
    ) -> None:
        self.on_speech_started = on_speech_started
        self.on_turn_ended = on_turn_ended
        self.turn_detector = SpeechTurnDetector(turn_end_silence_seconds)
        self.state_lock = threading.Lock()
        self.pre_roll_chunks: deque[bytes] = deque(maxlen=PRE_ROLL_CHUNK_COUNT)
        self.is_in_turn = False
        # This turn's audio, held until a session is attached.
        self.buffered_turn_chunks: list[bytes] = []
        self.turn_audio_sink: Callable[[bytes], None] | None = None

    def process_chunk(self, pcm16_audio_bytes: bytes, is_spooky_audible: bool, level_before_echo_cancelling: float) -> None:
        """Audio thread: one echo-cancelled microphone chunk, and how loud it was before cancelling."""
        event_to_report = None
        with self.state_lock:
            turn_event = self.turn_detector.process_chunk(pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling)
            if not self.is_in_turn:
                self.pre_roll_chunks.append(pcm16_audio_bytes)
                if turn_event == TurnEvent.SPEECH_STARTED:
                    self.is_in_turn = True
                    self.buffered_turn_chunks = list(self.pre_roll_chunks)
                    self.pre_roll_chunks.clear()
                    event_to_report = TurnEvent.SPEECH_STARTED
            else:
                if self.turn_audio_sink is not None:
                    self.turn_audio_sink(pcm16_audio_bytes)
                else:
                    self.buffered_turn_chunks.append(pcm16_audio_bytes)
                if turn_event == TurnEvent.TURN_ENDED:
                    self._finish_turn()
                    event_to_report = TurnEvent.TURN_ENDED
        # Reported outside the lock, so a callback can call back into this object.
        if event_to_report == TurnEvent.SPEECH_STARTED:
            self.on_speech_started()
        elif event_to_report == TurnEvent.TURN_ENDED:
            self.on_turn_ended()

    def attach_turn_audio_sink(self, turn_audio_sink: Callable[[bytes], None]) -> None:
        """Hands the turn so far to the sink, then sends it every new chunk until the turn ends."""
        with self.state_lock:
            if not self.is_in_turn:
                return
            for buffered_chunk in self.buffered_turn_chunks:
                turn_audio_sink(buffered_chunk)
            self.buffered_turn_chunks = []
            self.turn_audio_sink = turn_audio_sink

    def take_hearing_report(self) -> tuple[float, float, float]:
        """See SpeechTurnDetector.take_hearing_report; safe from any thread."""
        with self.state_lock:
            return self.turn_detector.take_hearing_report()

    def end_turn(self) -> None:
        """The turn is over (the transcriber decided, or it was cancelled): listen for the next one."""
        with self.state_lock:
            self._finish_turn()
            self.turn_detector.end_turn()

    def _finish_turn(self) -> None:
        self.is_in_turn = False
        self.buffered_turn_chunks = []
        self.turn_audio_sink = None
