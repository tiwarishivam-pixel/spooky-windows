"""
Hears when the user starts talking and when they've finished, for hands-free mode.

A plain energy detector with two checks that keep it from firing on every
sound: the chunk must be well above the room's background level (tracked as
it changes), and most of its energy must sit in the voice band (100 to
4000 Hz), which rules out hums, rumble and most clicks.

Talking starts once about 0.2 s of the last 0.3 s sounded like a voice.

While Spooky itself is talking, loudness says little: the echo canceller
removes 25 to 40 dB of Spooky's voice but lets much of the user's through.
So a chunk counts as the user when it lost less than 8 dB to cancelling, and
0.15 s of such chunks within 0.8 s mean the user is talking over Spooky.
(Measured on recorded voices in simulated rooms, once the canceller has heard
8 s of Spooky: 25 to 45% of chunks pass while the user talks over it, over
80% with headphones, and in most rooms no echo-only chunk. In one leaky room
short bursts of echo passed every few seconds; the spotter then only heard
Spooky's own words, which never hold the wake phrase.)

The first sign of someone talking over Spooky is looser: a chunk that lost
under 20 dB (is_someone_talking_over_spooky). It only ducks Spooky
for a moment, and it comes 0.1 to 1 s sooner, while "hey spooky" is still
being said.

Once "hey spooky" has been heard, start_turn_at_level remembers how loud the
person who said it was. For the rest of that turn only sound within 12 dB of
that counts as them still talking, so quieter voices further away (a TV,
people across the room) are treated as silence and can't keep the turn going.

Pure numpy, no audio devices, so it can be tested with made-up signals.
"""

import enum
from collections import deque

import numpy

SAMPLE_RATE = 16_000
INITIAL_NOISE_FLOOR_LEVEL = 0.0005  # Calibrate down during quiet frames before accepting faint speech.
SMALLEST_NOISE_FLOOR_LEVEL = 0.0001
# RMS levels on a -1..1 scale. Speech mostly has to stand out from the room's
# background (SPEECH_ABOVE_NOISE_RATIO); this floor only rules out near-silence.
# It is low on purpose: some laptop microphone arrays (Intel Smart Sound, at a
# low input volume) deliver speech at only about 0.001, with silence gated to 0;
# at 0.0008 such speech was only noticed 1.3 s in. Hands-free only sends what
# follows "hey spooky", so noticing other sounds too costs nothing but a check.
MINIMUM_SPEECH_LEVEL = 0.0003
SPEECH_ABOVE_NOISE_RATIO = 3.0  # about 10 dB over the background
MINIMUM_SPEECH_LEVEL_WHILE_SPOOKY_TALKS = 0.002  # -54 dBFS
# Chunks that lost less than this to echo cancelling are the user's voice, not Spooky's echo.
MOST_LOST_BY_THE_USERS_VOICE_DB = 8.0
# Enough to duck Spooky (see SpeakerOutput): a duck only turns it down for a moment,
# so it can follow a weaker hint, and the earlier it comes the more of "hey spooky" is clear.
MOST_LOST_BY_THE_USERS_VOICE_DB_TO_DUCK = 20.0
# How many chunks in a row must pass before Spooky ducks. One: in simulated rooms,
# waiting for two heard 10 of 18 talk-overs through speakers instead of 13, while
# saving only short dips (about 1 s each) in a room whose canceller let echo slip.
CHUNKS_IN_A_ROW_TO_DUCK = 1
MINIMUM_VOICE_BAND_FRACTION = 0.5
VOICE_BAND_LOWEST_HZ = 100
VOICE_BAND_HIGHEST_HZ = 4000
# Below this is rumble and DC offset; it doesn't count either way.
IGNORED_BELOW_HZ = 60

START_WINDOW_SECONDS = 0.3
START_VOICED_SECONDS = 0.2
START_WINDOW_SECONDS_WHILE_SPOOKY_TALKS = 0.8
START_VOICED_SECONDS_WHILE_SPOOKY_TALKS = 0.15
# A turn ends after this much silence, unless the transcriber ends it sooner.
DEFAULT_TURN_END_SILENCE_SECONDS = 1.4
MAXIMUM_TURN_SECONDS = 45.0
# After the wake phrase: still the same speaker if no more than 12 dB quieter than they said it.
NEAR_SPEAKER_LEVEL_FRACTION = 10 ** (-12 / 20)
MAXIMUM_SPOKEN_TO_TURN_SECONDS = 20.0


class TurnEvent(enum.Enum):
    SPEECH_STARTED = "speech_started"
    TURN_ENDED = "turn_ended"


def voice_band_fraction(samples: numpy.ndarray) -> float:
    """Share of the chunk's energy that lies where voices are."""
    spectrum_power = numpy.abs(numpy.fft.rfft(samples)) ** 2
    frequencies = numpy.fft.rfftfreq(len(samples), 1 / SAMPLE_RATE)
    counted_power = spectrum_power[frequencies >= IGNORED_BELOW_HZ].sum()
    if counted_power <= 0:
        return 0.0
    voice_band = (frequencies >= VOICE_BAND_LOWEST_HZ) & (frequencies <= VOICE_BAND_HIGHEST_HZ)
    return float(spectrum_power[voice_band].sum() / counted_power)


class SpeechTurnDetector:
    """Not thread-safe: feed it from one thread (the microphone's audio thread)."""

    def __init__(self, turn_end_silence_seconds: float = DEFAULT_TURN_END_SILENCE_SECONDS) -> None:
        self.turn_end_silence_seconds = turn_end_silence_seconds
        self.noise_floor_level = INITIAL_NOISE_FLOOR_LEVEL
        # (seconds, sounded like a voice) for the chunks just before talking starts.
        self.recent_chunks: deque[tuple[float, bool]] = deque()
        self.is_in_speech = False
        self.silence_seconds_in_turn = 0.0
        self.turn_seconds = 0.0
        self.turn_limit_seconds = MAXIMUM_TURN_SECONDS
        # Set by start_turn_at_level: how loud the person who said the wake phrase was.
        self.near_speaker_level: float | None = None
        self.did_last_chunk_sound_like_voice = False
        # For the log: the loudest chunk since the last report.
        self.loudest_level_since_report = 0.0
        # Chunks in a row, up to the last one, that sounded like someone's voice over Spooky
        # (before any turn started). Enough of them is the first sign that the user is talking
        # over Spooky, which is when it ducks: see is_someone_talking_over_spooky.
        self.voice_over_spooky_chunks_in_a_row = 0

    @property
    def is_someone_talking_over_spooky(self) -> bool:
        return self.voice_over_spooky_chunks_in_a_row >= CHUNKS_IN_A_ROW_TO_DUCK

    def start_turn_at_level(self, near_speaker_level: float) -> None:
        """The wake phrase was just said at this level: a new turn, which only that speaker keeps going."""
        self.is_in_speech = True
        self.recent_chunks.clear()
        self.silence_seconds_in_turn = 0.0
        self.turn_seconds = 0.0
        self.turn_limit_seconds = MAXIMUM_SPOKEN_TO_TURN_SECONDS
        self.near_speaker_level = near_speaker_level

    def take_hearing_report(self) -> tuple[float, float, float]:
        """(loudest level heard since the last report, level speech needs, room background), all RMS -1..1."""
        speech_threshold = max(MINIMUM_SPEECH_LEVEL, self.noise_floor_level * SPEECH_ABOVE_NOISE_RATIO)
        report = (self.loudest_level_since_report, speech_threshold, self.noise_floor_level)
        self.loudest_level_since_report = 0.0
        return report

    def process_chunk(
        self, pcm16_audio_bytes: bytes, is_spooky_audible: bool = False, level_before_echo_cancelling: float | None = None
    ) -> TurnEvent | None:
        """
        pcm16_audio_bytes is the echo-cancelled chunk. While Spooky is audible,
        level_before_echo_cancelling (RMS, -1..1 scale) says how loud the chunk was before.
        """
        samples = numpy.frombuffer(pcm16_audio_bytes, dtype=numpy.int16).astype(numpy.float32) / 32768.0
        if len(samples) == 0:
            return None
        chunk_seconds = len(samples) / SAMPLE_RATE
        level = float(numpy.sqrt(numpy.mean(samples * samples)))
        self.loudest_level_since_report = max(self.loudest_level_since_report, level)
        if is_spooky_audible and not self.is_in_speech:
            sounds_like_voice = self._sounds_like_voice_over_spooky(
                samples, level, level_before_echo_cancelling, MOST_LOST_BY_THE_USERS_VOICE_DB
            )
            if sounds_like_voice or self._sounds_like_voice_over_spooky(
                samples, level, level_before_echo_cancelling, MOST_LOST_BY_THE_USERS_VOICE_DB_TO_DUCK
            ):
                self.voice_over_spooky_chunks_in_a_row += 1
            else:
                self.voice_over_spooky_chunks_in_a_row = 0
        else:
            sounds_like_voice = self._sounds_like_voice(samples, level)
            self.voice_over_spooky_chunks_in_a_row = 0
        if self.is_in_speech and self.near_speaker_level is not None:
            sounds_like_voice = sounds_like_voice and level >= self.near_speaker_level * NEAR_SPEAKER_LEVEL_FRACTION
        self.did_last_chunk_sound_like_voice = sounds_like_voice

        if not self.is_in_speech:
            if not is_spooky_audible:
                # What's left of Spooky's echo is not the room's background.
                self._update_noise_floor(level, sounds_like_voice)
            window_seconds, needed_voiced_seconds = (
                (START_WINDOW_SECONDS_WHILE_SPOOKY_TALKS, START_VOICED_SECONDS_WHILE_SPOOKY_TALKS)
                if is_spooky_audible
                else (START_WINDOW_SECONDS, START_VOICED_SECONDS)
            )
            self.recent_chunks.append((chunk_seconds, sounds_like_voice))
            while sum(seconds for seconds, _ in self.recent_chunks) > window_seconds + 1e-9:
                self.recent_chunks.popleft()
            voiced_seconds = sum(seconds for seconds, is_voiced in self.recent_chunks if is_voiced)
            if sounds_like_voice and voiced_seconds >= needed_voiced_seconds - 1e-9:
                self.is_in_speech = True
                self.silence_seconds_in_turn = 0.0
                self.turn_seconds = sum(seconds for seconds, _ in self.recent_chunks)
                self.recent_chunks.clear()
                return TurnEvent.SPEECH_STARTED
            return None

        if self.near_speaker_level is None and not is_spooky_audible:
            # Not spoken to yet. A noisy raw microphone sounds like talking from the first chunk,
            # so unless the background is still learned here, this "talking" would never end.
            self._update_noise_floor(level, sounds_like_voice)
        self.turn_seconds += chunk_seconds
        self.silence_seconds_in_turn = 0.0 if sounds_like_voice else self.silence_seconds_in_turn + chunk_seconds
        if self.silence_seconds_in_turn >= self.turn_end_silence_seconds - 1e-9 or self.turn_seconds >= self.turn_limit_seconds:
            self.end_turn()
            return TurnEvent.TURN_ENDED
        return None

    def end_turn(self) -> None:
        """Back to waiting for the next time the user talks (also when the transcriber ended the turn first)."""
        self.is_in_speech = False
        self.recent_chunks.clear()
        self.silence_seconds_in_turn = 0.0
        self.turn_seconds = 0.0
        self.turn_limit_seconds = MAXIMUM_TURN_SECONDS
        self.near_speaker_level = None

    def _sounds_like_voice(self, samples: numpy.ndarray, level: float) -> bool:
        if level < max(MINIMUM_SPEECH_LEVEL, self.noise_floor_level * SPEECH_ABOVE_NOISE_RATIO):
            return False
        return voice_band_fraction(samples) >= MINIMUM_VOICE_BAND_FRACTION

    def _sounds_like_voice_over_spooky(
        self, samples: numpy.ndarray, level: float, level_before_echo_cancelling: float | None, most_decibels_lost: float
    ) -> bool:
        if level < max(MINIMUM_SPEECH_LEVEL_WHILE_SPOOKY_TALKS, self.noise_floor_level * SPEECH_ABOVE_NOISE_RATIO):
            return False
        if level_before_echo_cancelling is None or level_before_echo_cancelling <= 0:
            return False
        decibels_lost = 20 * numpy.log10(level_before_echo_cancelling / max(level, 1e-9))
        if decibels_lost > most_decibels_lost:
            return False
        return voice_band_fraction(samples) >= MINIMUM_VOICE_BAND_FRACTION

    def _update_noise_floor(self, level: float, sounds_like_voice: bool) -> None:
        if level < self.noise_floor_level:
            # Quiet again: follow it down quickly.
            self.noise_floor_level = 0.7 * self.noise_floor_level + 0.3 * level
        elif not sounds_like_voice:
            self.noise_floor_level = 0.97 * self.noise_floor_level + 0.03 * level
        else:
            # A steady sound that never stops (a fan, music) slowly becomes the new background.
            self.noise_floor_level = 0.995 * self.noise_floor_level + 0.005 * level
        self.noise_floor_level = max(SMALLEST_NOISE_FLOOR_LEVEL, self.noise_floor_level)
