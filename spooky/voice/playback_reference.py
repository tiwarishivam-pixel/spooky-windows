"""
What Spooky's speakers are playing, kept for the echo canceller.

When Spooky talks over loudspeakers, the microphone hears Spooky too. To tell
the user's voice apart from that echo, the echo canceller needs the exact
audio that was played and when. Every clip Spooky plays is registered here,
resampled to the microphone's 16 kHz, and the microphone thread asks for the
slice that was playing while each chunk was recorded.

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


class PlaybackReference:
    def __init__(self) -> None:
        self.state_lock = threading.Lock()
        self.played_clips: list[_PlayedClip] = []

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

    def samples_for(self, window_start_time: float, sample_count: int) -> numpy.ndarray:
        """The int16 audio playing during the window (silence where nothing played)."""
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
        return window_samples

    def is_playing_during(self, window_start_time: float, window_end_time: float) -> bool:
        with self.state_lock:
            return any(
                clip.start_time < window_end_time and clip.end_time > window_start_time and len(clip.samples) > 0
                for clip in self.played_clips
            )
