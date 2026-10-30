"""
Hands-free listening: no key to hold, and Spooky only answers when it's
spoken to with "hey spooky".

The microphone stays open (echo-cancelled) and every chunk passes through
here, in three stages:

  WAITING   nobody is talking. The last 1.5 s is kept (the pre-roll).
  CHECKING  the SpeechTurnDetector heard someone talk. The audio stays on the
            PC and goes only to the offline WakeWordSpotter, starting with the
            pre-roll. If the talking stops without "hey spooky" (a TV, people
            nearby), it is dropped and nothing is sent anywhere.
  IN_TURN   "hey spooky" was heard. The manager opens a transcription session
            and gets the last 2.5 s (the wake phrase and the words right
            after it) and then everything said until the speaker stops. Only
            the person who said it keeps the turn going: see
            SpeechTurnDetector.start_turn_at_level. As with Alexa, the
            question can come in the same breath ("hey spooky, what time is
            it") or after a pause: until they have talked for a moment after
            the phrase, silence doesn't end the turn for up to 8 s.

The spotter costs about 15 ms of CPU per 50 ms chunk, too much for the audio
callback, so chunks are handed to a worker thread (submit_chunk) and all of
the above runs there, in order. on_wake_word_heard and on_turn_ended are
called on that thread; the manager hands them to the main thread.
"""

import enum
import logging
import os
import queue
import threading
from collections import deque
from typing import Callable

import numpy

from spooky.voice.speech_turn_detector import DEFAULT_TURN_END_SILENCE_SECONDS, SpeechTurnDetector, TurnEvent
from spooky.voice.wake_word_spotter import WakeWordSpotter

logger = logging.getLogger(__name__)

# In 50 ms chunks.
# Talking over Spooky takes about a second to be sure of; its first words are still in here.
PRE_ROLL_CHUNK_COUNT = 30
# While checking, at most the last 6 s are kept: only the end can hold the wake phrase.
MOST_CHECKED_CHUNK_COUNT = 120
# Handed to the transcriber when the wake phrase is heard: the phrase and what follows it.
CHUNKS_BEFORE_WAKE_WORD_TO_SEND = 50
# The wake phrase's loudness is taken over this last stretch (it was just said).
WAKE_PHRASE_LEVEL_CHUNK_COUNT = 30
# If the worker falls this far behind (10 s), old chunks are dropped rather than piling up.
MOST_WAITING_CHUNKS = 200
# Only for diagnosing: the log then holds what was said nearby, which isn't kept otherwise.
SHOULD_LOG_WAKE_WORD_CHECKS = os.environ.get("SPOOKY_LOG_WAKE_WORD_CHECKS", "").lower() == "on"
# After a bare "hey spooky", how long Spooky waits for the question before going back to waiting.
WAIT_FOR_QUESTION_CHUNK_COUNT = 160
# This much of the speaker's voice after the phrase (0.4 s) means the question has started.
# Longer than what's left of the phrase when it is spotted, and voice rather than recognized
# words because the spotter only knows the phrase, and a noisy microphone has other words in it.
VOICED_CHUNKS_THAT_START_THE_QUESTION = 8


class ListeningStage(enum.Enum):
    WAITING = "waiting"
    CHECKING = "checking"
    IN_TURN = "in_turn"


def _chunk_level(pcm16_audio_bytes: bytes) -> float:
    samples = numpy.frombuffer(pcm16_audio_bytes, dtype=numpy.int16).astype(numpy.float32) / 32768.0
    return float(numpy.sqrt(numpy.mean(samples * samples))) if len(samples) else 0.0


class HandsFreeListener:
    def __init__(
        self,
        wake_word_spotter: WakeWordSpotter,
        on_wake_word_heard: Callable[[], None],
        on_turn_ended: Callable[[], None],
        turn_end_silence_seconds: float = DEFAULT_TURN_END_SILENCE_SECONDS,
    ) -> None:
        self.wake_word_spotter = wake_word_spotter
        self.on_wake_word_heard = on_wake_word_heard
        self.on_turn_ended = on_turn_ended
        self.turn_detector = SpeechTurnDetector(turn_end_silence_seconds)
        self.state_lock = threading.Lock()
        self.stage = ListeningStage.WAITING
        self.pre_roll_chunks: deque[bytes] = deque(maxlen=PRE_ROLL_CHUNK_COUNT)
        self.checked_chunks: deque[bytes] = deque(maxlen=MOST_CHECKED_CHUNK_COUNT)
        # The turn's audio, held until a session is attached.
        self.buffered_turn_chunks: list[bytes] = []
        self.turn_audio_sink: Callable[[bytes], None] | None = None
        # After the wake phrase: True until the question has started.
        self.is_waiting_for_question = False
        self.voiced_chunks_since_wake_word = 0
        self.chunks_since_wake_word = 0
        self.wake_phrase_level = 0.0
        self.waiting_chunks: queue.Queue = queue.Queue()
        self.worker_thread: threading.Thread | None = None

    # MARK: Feeding audio

    def submit_chunk(self, pcm16_audio_bytes: bytes, is_spooky_audible: bool, level_before_echo_cancelling: float) -> None:
        """Audio thread: queue one echo-cancelled chunk for the worker thread."""
        if self.worker_thread is None:
            self.worker_thread = threading.Thread(target=self._process_waiting_chunks, name="hands-free", daemon=True)
            self.worker_thread.start()
        if self.waiting_chunks.qsize() >= MOST_WAITING_CHUNKS:
            logger.warning("Hands-free: falling behind, dropping old audio")
            try:
                self.waiting_chunks.get_nowait()
            except queue.Empty:
                pass
        self.waiting_chunks.put((pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling))

    def _process_waiting_chunks(self) -> None:
        while True:
            pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling = self.waiting_chunks.get()
            try:
                self.process_chunk(pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling)
            except Exception:
                logger.exception("Hands-free: a chunk failed")

    def process_chunk(self, pcm16_audio_bytes: bytes, is_spooky_audible: bool, level_before_echo_cancelling: float) -> None:
        """One echo-cancelled microphone chunk, and how loud it was before cancelling. One thread only."""
        event_to_report = None
        with self.state_lock:
            turn_event = self.turn_detector.process_chunk(pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling)
            if self.stage == ListeningStage.WAITING:
                self.pre_roll_chunks.append(pcm16_audio_bytes)
                if turn_event == TurnEvent.SPEECH_STARTED:
                    event_to_report = self._start_checking()
            elif self.stage == ListeningStage.CHECKING:
                self.checked_chunks.append(pcm16_audio_bytes)
                if self.wake_word_spotter.accept_chunk(pcm16_audio_bytes):
                    event_to_report = self._hear_wake_word()
                elif turn_event == TurnEvent.TURN_ENDED:
                    # Talking stopped and nobody said "hey spooky": forget it.
                    if SHOULD_LOG_WAKE_WORD_CHECKS:
                        logger.info("Wake word check, no phrase: %r", self.wake_word_spotter.text_heard_since_reset)
                    self.stage = ListeningStage.WAITING
                    self.checked_chunks.clear()
            else:
                if self.turn_audio_sink is not None:
                    self.turn_audio_sink(pcm16_audio_bytes)
                else:
                    self.buffered_turn_chunks.append(pcm16_audio_bytes)
                self.chunks_since_wake_word += 1
                if self.turn_detector.did_last_chunk_sound_like_voice:
                    self.voiced_chunks_since_wake_word += 1
                    if self.voiced_chunks_since_wake_word >= VOICED_CHUNKS_THAT_START_THE_QUESTION:
                        self.is_waiting_for_question = False
                if turn_event == TurnEvent.TURN_ENDED:
                    if self.is_waiting_for_question and self.chunks_since_wake_word < WAIT_FOR_QUESTION_CHUNK_COUNT:
                        # Only "hey spooky" so far: they're about to ask, so keep listening.
                        self.turn_detector.start_turn_at_level(self.wake_phrase_level)
                    else:
                        self._finish_turn()
                        event_to_report = TurnEvent.TURN_ENDED
        # Reported outside the lock, so a callback can call back into this object.
        if event_to_report == TurnEvent.SPEECH_STARTED:
            self.on_wake_word_heard()
        elif event_to_report == TurnEvent.TURN_ENDED:
            self.on_turn_ended()

    # MARK: Stages (call with state_lock held)

    def _start_checking(self) -> TurnEvent | None:
        if not self.wake_word_spotter.is_ready:
            # The "hey spooky" model is still downloading or loading: nobody can start a turn yet.
            self.turn_detector.end_turn()
            return None
        self.stage = ListeningStage.CHECKING
        self.checked_chunks.clear()
        self.checked_chunks.extend(self.pre_roll_chunks)
        self.pre_roll_chunks.clear()
        # The pre-roll ends with the speech that was just detected: its loudest chunk tells
        # the spotter how much a quiet microphone needs boosting.
        self.wake_word_spotter.reset(speech_level_hint=max(_chunk_level(chunk) for chunk in self.checked_chunks))
        was_heard = False
        for checked_chunk in self.checked_chunks:
            # Every chunk goes in, even after a hit, so the recognizer has the whole utterance.
            was_heard = self.wake_word_spotter.accept_chunk(checked_chunk) or was_heard
        return self._hear_wake_word() if was_heard else None

    def _hear_wake_word(self) -> TurnEvent:
        chunks_to_send = list(self.checked_chunks)[-CHUNKS_BEFORE_WAKE_WORD_TO_SEND:]
        wake_phrase_level = max(_chunk_level(chunk) for chunk in chunks_to_send[-WAKE_PHRASE_LEVEL_CHUNK_COUNT:])
        if SHOULD_LOG_WAKE_WORD_CHECKS:
            logger.info("Wake word check, heard it: %r", self.wake_word_spotter.text_heard_since_reset)
        self.turn_detector.start_turn_at_level(wake_phrase_level)
        self.stage = ListeningStage.IN_TURN
        self.buffered_turn_chunks = chunks_to_send
        self.checked_chunks.clear()
        self.is_waiting_for_question = True
        self.voiced_chunks_since_wake_word = 0
        self.chunks_since_wake_word = 0
        self.wake_phrase_level = wake_phrase_level
        return TurnEvent.SPEECH_STARTED

    def _finish_turn(self) -> None:
        self.stage = ListeningStage.WAITING
        self.checked_chunks.clear()
        self.buffered_turn_chunks = []
        self.turn_audio_sink = None
        self.is_waiting_for_question = False

    # MARK: Manager side

    def attach_turn_audio_sink(self, turn_audio_sink: Callable[[bytes], None]) -> None:
        """Hands the turn so far to the sink, then sends it every new chunk until the turn ends."""
        with self.state_lock:
            if self.stage != ListeningStage.IN_TURN:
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
