"""
The short rising tone hands-free plays when it hears "hey spooky", so the user
knows they were heard and can ask, the way Alexa answers its name.

It is made here rather than shipped as a file, and it plays on its own output
stream: sounddevice.play has one shared stream, which Spooky's voice uses.

It is deliberately not added to PlaybackReference. The manager drops microphone
audio while Spooky is audible, and the user may already be asking the question
while this plays. The tone is too short and too pure to transcribe as a word.
"""

import logging
import threading

import numpy
import sounddevice

logger = logging.getLogger(__name__)

CHIME_SAMPLE_RATE = 24_000
CHIME_NOTE_FREQUENCIES_HZ = (784.0, 1175.0)  # G5 up to D6
CHIME_NOTE_SECONDS = 0.07
# Each note fades in and out, so it doesn't click.
CHIME_NOTE_FADE_SECONDS = 0.012
CHIME_VOLUME = 0.16


def make_listening_chime_samples() -> numpy.ndarray:
    """Mono float32 samples, -1..1."""
    note_sample_count = int(CHIME_NOTE_SECONDS * CHIME_SAMPLE_RATE)
    fade_sample_count = int(CHIME_NOTE_FADE_SECONDS * CHIME_SAMPLE_RATE)
    sample_times = numpy.arange(note_sample_count) / CHIME_SAMPLE_RATE
    note_envelope = numpy.ones(note_sample_count)
    note_envelope[:fade_sample_count] = numpy.linspace(0.0, 1.0, fade_sample_count)
    note_envelope[-fade_sample_count:] = numpy.linspace(1.0, 0.0, fade_sample_count)
    notes = [
        numpy.sin(2 * numpy.pi * frequency_hz * sample_times) * note_envelope
        for frequency_hz in CHIME_NOTE_FREQUENCIES_HZ
    ]
    return (numpy.concatenate(notes) * CHIME_VOLUME).astype(numpy.float32)


def play_listening_chime_in_background() -> None:
    def play() -> None:
        try:
            with sounddevice.OutputStream(samplerate=CHIME_SAMPLE_RATE, channels=1, dtype="float32") as output_stream:
                output_stream.write(make_listening_chime_samples())
        except Exception as error:
            # The chime is only a courtesy: the turn goes on without it.
            logger.warning("Couldn't play the listening chime (%s)", type(error).__name__)

    threading.Thread(target=play, name="listening-chime", daemon=True).start()
