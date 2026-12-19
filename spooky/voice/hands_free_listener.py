"""
Hands-free listening: no key to hold, and Spooky only answers when it's
spoken to with "hey spooky".

The microphone stays open (echo-cancelled) and every chunk passes through
here, in three stages:

  WAITING   nobody is talking. The last 1.5 s is kept (the pre-roll).
  CHECKING  the SpeechTurnDetector heard someone talk. The audio stays on the
            PC for the offline WakeWordSpotter, starting with pre-roll. When
            enabled, the second local pass checks short unmatched turns for a
            complete wake phrase before allowing a question.
  IN_TURN   "hey spooky" was heard. The manager opens a transcription session
            and gets the last 2.5 s (the wake phrase and the words right
            after it) and then everything said until the speaker stops. Only
            the person who said it keeps the turn going: see
            SpeechTurnDetector.start_turn_at_level. As with Alexa, the
            question can come in the same breath ("hey spooky, what time is
            it") or after a pause: until they have talked for a moment after
            the phrase, silence doesn't end the turn for up to 8 s.

Talking over Spooky (through speakers) needs three things more:

  - The first chunk that sounds like someone talking over Spooky calls
    on_talking_over_spooky, and Spooky ducks (see SpeakerOutput) so the rest
    of what they say isn't buried under its echo.
  - The spotter hears the raw microphone from then on, not the echo-cancelled
    audio. While someone talks over Spooky, the canceller's suppressor
    garbles their voice ("hey spooky" came out as "he's a rookie"), but once
    Spooky has ducked the user is far louder than it in the raw microphone.
    The transcriber is still sent echo-cancelled audio, so Spooky's own words
    never end up in the question.
  - The spotter starts listening 0.5 s before the user's voice was first
    noticed, not 1.5 s. From further back, it heard Spooky's own last words
    run into the user's ("tiffany shows up a spooky where is ..."), which hid
    the wake phrase.

The spotter costs about 15 ms of CPU per 50 ms chunk, too much for the audio
callback, so chunks are handed to a worker thread (submit_chunk) and all of
the above runs there, in order. on_wake_word_heard and on_turn_ended are
called on that thread; the manager hands them to the main thread.
on_talking_over_spooky is called right there too: ducking can't wait.
"""

import enum
import logging
import os
import queue
import threading
from collections import deque
from typing import Callable, NamedTuple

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
# Talking over Spooky: the spotter starts this many chunks (0.5 s) before the first chunk
# that sounded like the user, which can come a little after their first word. (Simulated
# rooms: 0.1 and 0.3 s heard 12 of 18 talk-overs through speakers, 0.5 s heard 13.)
CHUNKS_BEFORE_TALK_OVER_ONSET = 10
# Chunks that sounded like someone over Spooky belong to the same stretch of talking if
# no further apart than this (0.5 s): between syllables some chunks don't pass.
MOST_CHUNKS_BETWEEN_TALK_OVER_CHUNKS = 10


class ListeningStage(enum.Enum):
    WAITING = "waiting"
    CHECKING = "checking"
    IN_TURN = "in_turn"


class _HeardChunk(NamedTuple):
    # What the transcriber is sent and the turn detector judges.
    echo_cancelled_audio: bytes
    # The microphone before echo cancelling (None if it wasn't passed in).
    raw_audio: bytes | None
    is_spooky_audible: bool
    # Sounded like someone's voice over Spooky (the duck check, one chunk at a time).
    sounded_like_voice_over_spooky: bool

    def audio_for_wake_word_spotter(self, is_talking_over_spooky: bool) -> bytes:
        if is_talking_over_spooky and self.is_spooky_audible and self.raw_audio is not None:
            return self.raw_audio
        return self.echo_cancelled_audio


def _talk_over_onset_index(heard_chunks: list[_HeardChunk]) -> int | None:
    """
    If the talking just detected began over Spooky: the index of its first chunk, the
    earliest of the latest run of chunks that sounded like a voice over Spooky. None if
    the talking wasn't over Spooky (or Spooky stopped well before it).
    """
    onset_index = None
    for chunk_index in range(len(heard_chunks) - 1, -1, -1):
        if not heard_chunks[chunk_index].sounded_like_voice_over_spooky:
            continue
        later_index = onset_index if onset_index is not None else len(heard_chunks)
        if later_index - chunk_index > MOST_CHUNKS_BETWEEN_TALK_OVER_CHUNKS:
            break
        onset_index = chunk_index
    return onset_index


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
        on_talking_over_spooky: Callable[[], None] | None = None,
        on_unmatched_turn: Callable[[bytes], None] | None = None,
    ) -> None:
        self.wake_word_spotter = wake_word_spotter
        self.on_wake_word_heard = on_wake_word_heard
        self.on_turn_ended = on_turn_ended
        self.on_talking_over_spooky = on_talking_over_spooky
        self.on_unmatched_turn = on_unmatched_turn
        self.turn_detector = SpeechTurnDetector(turn_end_silence_seconds)
        self.state_lock = threading.Lock()
        self.stage = ListeningStage.WAITING
        self.pre_roll_chunks: deque[_HeardChunk] = deque(maxlen=PRE_ROLL_CHUNK_COUNT)
        self.checked_chunks: deque[_HeardChunk] = deque(maxlen=MOST_CHECKED_CHUNK_COUNT)
        # Whether the talking being checked began over Spooky (then the spotter hears the raw microphone).
        self.is_checking_talk_over_spooky = False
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

    def submit_chunk(
        self,
        pcm16_audio_bytes: bytes,
        is_spooky_audible: bool,
        level_before_echo_cancelling: float,
        raw_pcm16_audio_bytes: bytes | None = None,
    ) -> None:
        """Audio thread: queue one chunk for the worker thread (see process_chunk)."""
        if self.worker_thread is None:
            self.worker_thread = threading.Thread(target=self._process_waiting_chunks, name="hands-free", daemon=True)
            self.worker_thread.start()
        if self.waiting_chunks.qsize() >= MOST_WAITING_CHUNKS:
            logger.warning("Hands-free: falling behind, dropping old audio")
            try:
                self.waiting_chunks.get_nowait()
            except queue.Empty:
                pass
        self.waiting_chunks.put((pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling, raw_pcm16_audio_bytes))

    def _process_waiting_chunks(self) -> None:
        while True:
            pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling, raw_pcm16_audio_bytes = self.waiting_chunks.get()
            try:
                self.process_chunk(pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling, raw_pcm16_audio_bytes)
            except Exception:
                logger.exception("Hands-free: a chunk failed")

    def process_chunk(
        self,
        pcm16_audio_bytes: bytes,
        is_spooky_audible: bool,
        level_before_echo_cancelling: float,
        raw_pcm16_audio_bytes: bytes | None = None,
    ) -> None:
        """
        One echo-cancelled microphone chunk, how loud it was before cancelling, and
        (optionally) the raw chunk itself, for the spotter while Spooky talks. One thread only.
        """
        event_to_report = None
        unmatched_audio = None
        with self.state_lock:
            turn_event = self.turn_detector.process_chunk(pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling)
            heard_chunk = _HeardChunk(
                echo_cancelled_audio=pcm16_audio_bytes,
                raw_audio=raw_pcm16_audio_bytes,
                is_spooky_audible=is_spooky_audible,
                sounded_like_voice_over_spooky=self.turn_detector.voice_over_spooky_chunks_in_a_row > 0,
            )
            if self.turn_detector.is_someone_talking_over_spooky and self.on_talking_over_spooky is not None:
                # Called under the lock, before the spotter's work on this chunk, so Spooky
                # quietens as early as possible. It must not call back into this object.
                self.on_talking_over_spooky()
            if self.stage == ListeningStage.WAITING:
                self.pre_roll_chunks.append(heard_chunk)
                if turn_event == TurnEvent.SPEECH_STARTED:
                    event_to_report = self._start_checking()
            elif self.stage == ListeningStage.CHECKING:
                self.checked_chunks.append(heard_chunk)
                if self.wake_word_spotter.accept_chunk(heard_chunk.audio_for_wake_word_spotter(self.is_checking_talk_over_spooky)):
                    event_to_report = self._hear_wake_word()
                elif turn_event == TurnEvent.TURN_ENDED:
                    # Only whole, short utterances without speaker playback are eligible for a local retry.
                    if (self.on_unmatched_turn is not None and len(self.checked_chunks) < MOST_CHECKED_CHUNK_COUNT
                            and not any(chunk.is_spooky_audible for chunk in self.checked_chunks)):
                        unmatched_audio = b"".join(chunk.echo_cancelled_audio for chunk in self.checked_chunks)
                    if SHOULD_LOG_WAKE_WORD_CHECKS:
                        logger.info("Wake word check ended without the phrase")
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
        if unmatched_audio and self.on_unmatched_turn is not None:
            self.on_unmatched_turn(unmatched_audio)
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
        heard_chunks = list(self.pre_roll_chunks)
        self.pre_roll_chunks.clear()
        talk_over_onset_index = _talk_over_onset_index(heard_chunks)
        self.is_checking_talk_over_spooky = talk_over_onset_index is not None
        if talk_over_onset_index is not None:
            heard_chunks = heard_chunks[max(0, talk_over_onset_index - CHUNKS_BEFORE_TALK_OVER_ONSET) :]
        self.checked_chunks.clear()
        self.checked_chunks.extend(heard_chunks)
        audio_for_spotter = [chunk.audio_for_wake_word_spotter(self.is_checking_talk_over_spooky) for chunk in heard_chunks]
        # The pre-roll ends with the speech that was just detected: its loudest chunk tells
        # the spotter how much a quiet microphone needs boosting.
        self.wake_word_spotter.reset(speech_level_hint=max(_chunk_level(chunk) for chunk in audio_for_spotter))
        was_heard = False
        for spotter_chunk in audio_for_spotter:
            # Every chunk goes in, even after a hit, so the recognizer has the whole utterance.
            was_heard = self.wake_word_spotter.accept_chunk(spotter_chunk) or was_heard
        return self._hear_wake_word() if was_heard else None

    def _hear_wake_word(self) -> TurnEvent:
        chunks_to_send = [chunk.echo_cancelled_audio for chunk in self.checked_chunks][-CHUNKS_BEFORE_WAKE_WORD_TO_SEND:]
        wake_phrase_level = max(_chunk_level(chunk) for chunk in chunks_to_send[-WAKE_PHRASE_LEVEL_CHUNK_COUNT:])
        if SHOULD_LOG_WAKE_WORD_CHECKS:
            logger.info("Wake word phrase detected")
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
            self.pre_roll_chunks.clear()
            self._finish_turn()
            self.turn_detector.end_turn()
