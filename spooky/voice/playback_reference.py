"""
What Spooky's speakers are playing, kept for the echo canceller.

When Spooky talks over loudspeakers, the microphone hears Spooky too. To tell
the user's voice apart from that echo, the echo canceller needs the exact
audio that was played and when. Every clip Spooky plays is registered here,
resampled to the microphone's 16 kHz, and the microphone thread asks for the
slice that was playing while each chunk was recorded.

It also holds how loud Spooky plays at each moment: ducking turns Spooky down
while the user talks over it (see SpeakerOutput). The speaker output scales
every block it plays by volumes_at, and samples_for scales the reference by
the same values, so the echo canceller always sees exactly what came out of
the speakers. If it went on expecting Spooky at full volume, the room's echo
path it has learned would stop fitting.

Thread-safe: clips are added from the playback thread and read from the audio thread.
"""

import threading
import time
from dataclasses import dataclass

import numpy

REFERENCE_SAMPLE_RATE = 16_000
# Finished clips are kept a little while, since the microphone asks about a
# moment slightly in the past.
FINISHED_CLIP_RETENTION_SECONDS = 5.0
# Volume changes glide over this long: an instant jump would click.
VOLUME_RAMP_SECONDS = 0.02


@dataclass
class _PlayedClip:
    start_time: float
    # 16 kHz int16 samples.
    samples: numpy.ndarray

    @property
    def end_time(self) -> float:
        return self.start_time + len(self.samples) / REFERENCE_SAMPLE_RATE


def resample_to_reference_rate(pcm_samples: numpy.ndarray, sample_rate: int) -> numpy.ndarray:
    """Linear resampling is plenty here: the echo canceller only needs the reference roughly right."""
    if sample_rate == REFERENCE_SAMPLE_RATE or len(pcm_samples) == 0:
        return pcm_samples.astype(numpy.int16)
    duration_seconds = len(pcm_samples) / sample_rate
    output_sample_count = int(round(duration_seconds * REFERENCE_SAMPLE_RATE))
    output_times = numpy.arange(output_sample_count) / REFERENCE_SAMPLE_RATE
    input_times = numpy.arange(len(pcm_samples)) / sample_rate
    return numpy.interp(output_times, input_times, pcm_samples.astype(numpy.float32)).astype(numpy.int16)


@dataclass(frozen=True)
class _VolumeChange:
    start_time: float
    from_volume: float
    to_volume: float


class PlaybackReference:
    def __init__(self) -> None:
        self.state_lock = threading.Lock()
        self.played_clips: list[_PlayedClip] = []
        # In time order. Before the first change (and with none) Spooky plays at full volume.
        self.volume_changes: list[_VolumeChange] = []

    def add_played_clip(self, start_time: float, pcm_samples: numpy.ndarray, sample_rate: int) -> None:
        """Called right after a clip starts playing; start_time is time.monotonic() at that moment."""
        clip = _PlayedClip(start_time=start_time, samples=resample_to_reference_rate(pcm_samples, sample_rate))
        with self.state_lock:
            oldest_kept_end_time = time.monotonic() - FINISHED_CLIP_RETENTION_SECONDS
            self.played_clips = [kept for kept in self.played_clips if kept.end_time > oldest_kept_end_time]
            self.played_clips.append(clip)

    def stop_playback_at(self, stop_time: float) -> None:
        """Playback was cut off: whatever was still to come never reached the speakers."""
        with self.state_lock:
            for clip in self.played_clips:
                if clip.end_time > stop_time:
                    played_sample_count = max(0, int((stop_time - clip.start_time) * REFERENCE_SAMPLE_RATE))
                    clip.samples = clip.samples[:played_sample_count]

    def change_volume_at(self, start_time: float, to_volume: float) -> None:
        """
        From start_time on, Spooky plays at to_volume (1.0 is full), gliding there.
        Changes planned for start_time or later are dropped, so stretching a duck
        replaces its pending return to full volume instead of being undone by it.
        """
        with self.state_lock:
            from_volume = float(self._volumes_at_locked(numpy.array([start_time]))[0])
            self.volume_changes = [change for change in self.volume_changes if change.start_time < start_time]
            # Already at that volume: nothing to add. A duck is stretched many times a
            # second, and the echo canceller reads these 100 times a second.
            if abs(from_volume - to_volume) > 1e-4:
                self.volume_changes.append(_VolumeChange(start_time, from_volume, to_volume))
            if not self.volume_changes:
                return
            # Changes long past no longer matter, but the latest one always does.
            oldest_kept_time = time.monotonic() - FINISHED_CLIP_RETENTION_SECONDS
            last_change = self.volume_changes[-1]
            self.volume_changes = [
                change for change in self.volume_changes if change.start_time > oldest_kept_time or change is last_change
            ]

    def volumes_at(self, times: numpy.ndarray) -> numpy.ndarray:
        """Spooky's volume (0..1) at each time.monotonic() moment."""
        with self.state_lock:
            return self._volumes_at_locked(times)

    def _volumes_at_locked(self, times: numpy.ndarray) -> numpy.ndarray:
        volumes = numpy.ones(len(times), dtype=numpy.float32)
        # Each change holds until the next one starts, so later changes overwrite earlier ones.
        for change in self.volume_changes:
            is_after_change = times >= change.start_time
            if not is_after_change.any():
                break
            ramp_progress = numpy.clip((times[is_after_change] - change.start_time) / VOLUME_RAMP_SECONDS, 0.0, 1.0)
            volumes[is_after_change] = change.from_volume + (change.to_volume - change.from_volume) * ramp_progress
        return volumes

    def samples_for(self, window_start_time: float, sample_count: int) -> numpy.ndarray:
        """The int16 audio playing during the window, at the volume it played (silence where nothing played)."""
        window_samples = numpy.zeros(sample_count, dtype=numpy.int16)
        window_end_time = window_start_time + sample_count / REFERENCE_SAMPLE_RATE
        with self.state_lock:
            for clip in self.played_clips:
                if clip.end_time <= window_start_time or clip.start_time >= window_end_time:
                    continue
                offset_into_clip = int(round((window_start_time - clip.start_time) * REFERENCE_SAMPLE_RATE))
                first_window_index = max(0, -offset_into_clip)
                first_clip_index = max(0, offset_into_clip)
                copy_count = min(sample_count - first_window_index, len(clip.samples) - first_clip_index)
                if copy_count > 0:
                    window_samples[first_window_index : first_window_index + copy_count] = clip.samples[
                        first_clip_index : first_clip_index + copy_count
                    ]
            if self.volume_changes:
                sample_times = window_start_time + numpy.arange(sample_count) / REFERENCE_SAMPLE_RATE
                window_samples = (window_samples * self._volumes_at_locked(sample_times)).astype(numpy.int16)
        return window_samples

    def is_playing_during(self, window_start_time: float, window_end_time: float) -> bool:
        with self.state_lock:
            return any(
                clip.start_time < window_end_time and clip.end_time > window_start_time and len(clip.samples) > 0
                for clip in self.played_clips
            )
