"""
Plays Spooky's voice, and turns it down while the user talks over it.

Ducking is what makes "hey spooky" work through laptop speakers, not only
with headphones. While Spooky plays at full volume, its echo in the
microphone is so loud that the echo canceller also mutes much of the user's
voice (12 to 25 dB of it), and the offline spotter can't make out the
phrase. So as soon as someone starts talking over Spooky, it drops to a
fifth of its volume, the way a smart speaker does when it hears its name,
and the rest of what they say comes through clearly. If no "hey spooky"
follows, Spooky comes back up on its own: DUCK_HANGOVER_SECONDS after the
last sign of them, and after LONGEST_DUCK_SECONDS at most. Talking that goes
on longer than that (a TV, someone on a call) is not for Spooky, so it then
stays up for as long before it can duck again. A short burst of echo that
the canceller lets slip only makes Spooky dip for a moment.

sounddevice.play can't change the volume of a clip that is already playing,
so each clip gets its own output stream. Its callback scales every block by
the volume the PlaybackReference holds for that moment. The echo canceller
reads the same volumes, so its reference always matches what was really
played.
"""

import logging
import threading
import time

import numpy
import sounddevice

from spooky.voice.playback_reference import VOLUME_RAMP_SECONDS, PlaybackReference

logger = logging.getLogger(__name__)

# How far Spooky drops while someone talks over it. At a fifth of its volume,
# Spooky's echo no longer drowns out the rest of "hey spooky".
DUCKED_VOLUME = 0.2
# Spooky stays down this long after the last sign of someone talking over it
# (between words some chunks don't pass) ...
DUCK_HANGOVER_SECONDS = 1.0
# ... but one duck lasts at most this long, and then Spooky stays up as long.
LONGEST_DUCK_SECONDS = 2.5


class _PlayingClip:
    def __init__(self, pcm_samples: numpy.ndarray, sample_rate: int, start_time: float) -> None:
        self.samples_as_float = pcm_samples.astype(numpy.float32) / 32768.0
        self.sample_rate = sample_rate
        # time.monotonic() that sample 0 is labelled with, here and in the PlaybackReference.
        self.start_time = start_time
        self.next_sample_index = 0


class SpeakerOutput:
    def __init__(self, playback_reference: PlaybackReference) -> None:
        self.playback_reference = playback_reference
        self.stream_lock = threading.Lock()
        self.output_stream: sounddevice.OutputStream | None = None
        # The moment (in the clips' time) up to which audio has been handed to the
        # sound card. Anything before it has been played as it was, so a duck can only
        # start from here.
        self.handed_to_sound_card_until_time = 0.0
        # The current duck, in the clips' time (0 when there is none). Its own lock:
        # opening a stream can take a while, and a duck mustn't wait for that.
        self.duck_lock = threading.Lock()
        self.duck_start_time = 0.0
        self.duck_end_time = 0.0
        self.next_duck_allowed_time = 0.0

    def play(self, pcm_samples: numpy.ndarray, sample_rate: int) -> float:
        """Starts playing an int16 mono clip (ending any other) and returns its start time.monotonic()."""
        with self.stream_lock:
            self._close_stream_locked()
            playing_clip = _PlayingClip(pcm_samples, sample_rate, start_time=time.monotonic())
            output_stream = sounddevice.OutputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="float32",
                callback=lambda output_block, frame_count, time_info, status_flags: self._fill_output_block(
                    playing_clip, output_block, frame_count
                ),
            )
            output_stream.start()
            self.output_stream = output_stream
        self.playback_reference.add_played_clip(playing_clip.start_time, pcm_samples, sample_rate)
        return playing_clip.start_time

    def stop(self) -> None:
        """Cuts playback off. Whatever plays next starts at full volume."""
        with self.stream_lock:
            self._close_stream_locked()
        with self.duck_lock:
            self.duck_end_time = 0.0
            self.next_duck_allowed_time = 0.0
        stop_time = time.monotonic()
        self.playback_reference.stop_playback_at(stop_time)
        self.playback_reference.change_volume_at(stop_time, 1.0)

    def duck(self) -> None:
        """
        It sounds like someone is talking over Spooky (call it for every chunk that
        does): turn Spooky down now, or keep it down a little longer.
        """
        with self.duck_lock:
            # Audio already handed to the sound card plays as it is: changes start after it.
            change_time = max(time.monotonic(), self.handed_to_sound_card_until_time)
            if change_time < self.next_duck_allowed_time:
                return
            is_new_duck = change_time >= self.duck_end_time
            if is_new_duck:
                self.duck_start_time = change_time
            longest_duck_end_time = self.duck_start_time + VOLUME_RAMP_SECONDS + LONGEST_DUCK_SECONDS
            duck_end_time = min(change_time + DUCK_HANGOVER_SECONDS, longest_duck_end_time)
            self.duck_end_time = duck_end_time
            if duck_end_time >= longest_duck_end_time:
                self.next_duck_allowed_time = longest_duck_end_time + LONGEST_DUCK_SECONDS
        # The first change drops the planned return to full volume (see change_volume_at).
        self.playback_reference.change_volume_at(change_time, DUCKED_VOLUME)
        self.playback_reference.change_volume_at(duck_end_time, 1.0)
        if is_new_duck:
            logger.info("Ducking: someone sounds like they're talking over Spooky")

    def _fill_output_block(self, playing_clip: _PlayingClip, output_block: numpy.ndarray, frame_count: int) -> None:
        # Runs on PortAudio's audio thread: keep it short.
        first_sample_index = playing_clip.next_sample_index
        clip_block = playing_clip.samples_as_float[first_sample_index : first_sample_index + frame_count]
        sample_times = playing_clip.start_time + (first_sample_index + numpy.arange(len(clip_block))) / playing_clip.sample_rate
        output_block[: len(clip_block), 0] = clip_block * self.playback_reference.volumes_at(sample_times)
        output_block[len(clip_block) :, 0] = 0.0
        playing_clip.next_sample_index = first_sample_index + frame_count
        self.handed_to_sound_card_until_time = playing_clip.start_time + playing_clip.next_sample_index / playing_clip.sample_rate
        if len(clip_block) < frame_count:
            raise sounddevice.CallbackStop

    def _close_stream_locked(self) -> None:
        if self.output_stream is None:
            return
        # abort, not stop: stop would wait for the queued audio to finish playing.
        # Both ignore PortAudio's complaints about a stream that already ended by itself.
        self.output_stream.abort(ignore_errors=True)
        self.output_stream.close(ignore_errors=True)
        self.output_stream = None
