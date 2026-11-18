"""
Removes Spooky's own voice from the microphone, so the user can talk over it.

HeyClicky's always-on mode lets you interrupt it mid-sentence, even over
speakers, thanks to echo cancellation. We use the same echo canceller as
Chrome and most video calls (WebRTC's AEC3), through LiveKit's Python
package, which runs it locally: no audio leaves the PC for this.

For every 10 ms of microphone audio, the canceller is first shown what the
speakers were playing at that moment (from PlaybackReference), then cleans
the microphone frame. It finds the delay between the two by itself. We label
each chunk with when its callback ran, a little later than the sound was
really captured, so the reference always arrives before its echo, as the
canceller needs.

If the package is missing, chunks pass through unchanged and hands-free mode
stops listening while Spooky talks instead of letting the user talk over it.
The same happens until the canceller has heard about 8 s of Spooky: while it
learns the room it leaks some echo (which would sound like the user) and also
mutes the user's voice, even with headphones on. After that, in simulated
rooms, no echo got through and the user's voice did.
"""

import logging

import numpy

from spooky.voice.playback_reference import REFERENCE_SAMPLE_RATE, PlaybackReference

logger = logging.getLogger(__name__)

FRAME_SAMPLE_COUNT = REFERENCE_SAMPLE_RATE // 100  # the canceller works in 10 ms frames
# A starting guess for speaker + microphone latency; AEC3 refines it itself.
ESTIMATED_ECHO_DELAY_MILLISECONDS = 120
# How much of Spooky's voice the canceller must hear before it reliably removes it.
SECONDS_TO_LEARN_THE_ROOM = 8.0
# Reference frames quieter than this (RMS, int16 scale) are silence and teach nothing.
AUDIBLE_REFERENCE_LEVEL = 100.0


class EchoCanceller:
    """Call clean_chunk from one thread only (the microphone's audio thread)."""

    def __init__(self, playback_reference: PlaybackReference, enabled: bool = True) -> None:
        self.playback_reference = playback_reference
        self.seconds_of_spooky_heard = 0.0
        self.audio_processing = None
        self.audio_frame_class = None
        if not enabled:
            logger.info("Echo cancellation: off (SPOOKY_ECHO_CANCELLATION)")
            return
        try:
            from livekit import rtc

            # Noise suppression stays off: it can blur quiet words, and AssemblyAI copes with noise fine.
            self.audio_processing = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)
            self.audio_frame_class = rtc.AudioFrame
            logger.info("Echo cancellation: WebRTC AEC3 ready")
        except Exception as error:
            logger.warning("Echo cancellation unavailable (%s); hands-free mode won't hear you over Spooky", type(error).__name__)

    @property
    def is_available(self) -> bool:
        return self.audio_processing is not None

    @property
    def can_hear_the_user_over_spooky(self) -> bool:
        return self.is_available and self.seconds_of_spooky_heard >= SECONDS_TO_LEARN_THE_ROOM

    def clean_chunk(self, pcm16_audio_bytes: bytes, capture_start_time: float) -> bytes:
        """Returns the chunk with Spooky's voice removed. capture_start_time is time.monotonic() for its first sample."""
        if self.audio_processing is None:
            return pcm16_audio_bytes
        microphone_samples = numpy.frombuffer(pcm16_audio_bytes, dtype=numpy.int16)
        whole_frame_count = len(microphone_samples) // FRAME_SAMPLE_COUNT
        if whole_frame_count == 0:
            return pcm16_audio_bytes
        cleaned_samples = microphone_samples.copy()
        try:
            for frame_index in range(whole_frame_count):
                first_sample_index = frame_index * FRAME_SAMPLE_COUNT
                frame_start_time = capture_start_time + first_sample_index / REFERENCE_SAMPLE_RATE
                speaker_frame = self.playback_reference.samples_for(frame_start_time, FRAME_SAMPLE_COUNT)
                if numpy.sqrt(numpy.mean(speaker_frame.astype(numpy.float32) ** 2)) > AUDIBLE_REFERENCE_LEVEL:
                    self.seconds_of_spooky_heard += FRAME_SAMPLE_COUNT / REFERENCE_SAMPLE_RATE
                self.audio_processing.process_reverse_stream(
                    self.audio_frame_class(speaker_frame.tobytes(), REFERENCE_SAMPLE_RATE, 1, FRAME_SAMPLE_COUNT)
                )
                self.audio_processing.set_stream_delay_ms(ESTIMATED_ECHO_DELAY_MILLISECONDS)
                microphone_frame = self.audio_frame_class(
                    microphone_samples[first_sample_index : first_sample_index + FRAME_SAMPLE_COUNT].tobytes(),
                    REFERENCE_SAMPLE_RATE,
                    1,
                    FRAME_SAMPLE_COUNT,
                )
                # Cleaned in place.
                self.audio_processing.process_stream(microphone_frame)
                cleaned_samples[first_sample_index : first_sample_index + FRAME_SAMPLE_COUNT] = numpy.frombuffer(
                    bytes(microphone_frame.data), dtype=numpy.int16
                )
        except Exception:
            logger.exception("Echo cancellation failed; passing the microphone audio through from now on")
            self.audio_processing = None
            return pcm16_audio_bytes
        return cleaned_samples.tobytes()
