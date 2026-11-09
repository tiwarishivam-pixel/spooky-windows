import numpy
import pytest

import spooky.voice.microphone_capture as microphone_module
from spooky.voice.microphone_capture import MICROPHONE_CHUNK_FRAME_COUNT, MicrophoneCapture
from spooky.voice.raw_microphone_conditioner import RawMicrophoneConditioner

SILENT_CHUNK = bytes(MICROPHONE_CHUNK_FRAME_COUNT * 2)


class FakeClock:
    def __init__(self) -> None:
        self.current_time = 100.0

    def monotonic(self) -> float:
        return self.current_time


def make_capture(monkeypatch):
    fake_clock = FakeClock()
    monkeypatch.setattr(microphone_module, "time", fake_clock)
    pauses = []
    capture = MicrophoneCapture(
        on_audio_chunk=lambda chunk, capture_start_time, level, raw_chunk: None,
        on_audio_power_level=lambda level: None,
        on_audio_paused=pauses.append,
    )
    return capture, fake_clock, pauses


def test_steady_audio_is_not_a_pause(monkeypatch):
    capture, fake_clock, pauses = make_capture(monkeypatch)
    for _ in range(100):
        capture._handle_audio_block(SILENT_CHUNK, MICROPHONE_CHUNK_FRAME_COUNT, None, None)
        fake_clock.current_time += 0.05
    assert pauses == []


def test_audio_resuming_after_sleep_is_reported(monkeypatch):
    capture, fake_clock, pauses = make_capture(monkeypatch)
    capture._handle_audio_block(SILENT_CHUNK, MICROPHONE_CHUNK_FRAME_COUNT, None, None)
    # The laptop slept: the next chunk comes much later.
    fake_clock.current_time += 3600
    capture._handle_audio_block(SILENT_CHUNK, MICROPHONE_CHUNK_FRAME_COUNT, None, None)
    assert len(pauses) == 1 and pauses[0] == 3600


def test_a_chosen_microphone_that_wont_open_falls_back_to_the_default(monkeypatch):
    import sounddevice

    from spooky.voice import microphone_capture as capture_module

    opened_devices = []

    class FakeStream:
        def __init__(self, device, **kwargs):
            opened_devices.append(device)
            if device is not None:
                raise sounddevice.PortAudioError("device unavailable")

        def start(self):
            pass

    monkeypatch.setattr(capture_module.sounddevice, "RawInputStream", FakeStream)
    monkeypatch.setattr(capture_module, "find_input_device_index", lambda name: 7)
    capture = capture_module.MicrophoneCapture(on_audio_chunk=lambda *args: None, on_audio_power_level=lambda level: None)
    capture.selected_microphone_name = "Broken headset"
    capture.start()
    assert opened_devices == [7, None]
    assert capture.is_running


def test_raw_audio_reaches_the_listener_as_normal_chunks():
    received_chunks = []
    capture = MicrophoneCapture(
        on_audio_chunk=lambda chunk, capture_start_time, level, raw_chunk: received_chunks.append((chunk, level)),
        on_audio_power_level=lambda level: None,
    )
    capture.raw_microphone_conditioner = RawMicrophoneConditioner(48_000)
    sample_times = numpy.arange(2400) / 48_000
    voice_channel = 0.2 * numpy.sin(2 * numpy.pi * 1000 * sample_times)
    block = numpy.column_stack((numpy.zeros(2400), voice_channel)).astype(numpy.float32)
    for _ in range(20):
        capture._handle_raw_audio_block(block, 2400, None, None)
    assert len(received_chunks) >= 18
    assert all(len(chunk) == MICROPHONE_CHUNK_FRAME_COUNT * 2 for chunk, _ in received_chunks)
    # The voice was on the second channel only, and still arrives (at half level, from the mix).
    assert received_chunks[-1][1] == pytest.approx(0.1 / numpy.sqrt(2), rel=0.15)


def make_raw_capture():
    return MicrophoneCapture(
        on_audio_chunk=lambda chunk, capture_start_time, level, raw_chunk: None,
        on_audio_power_level=lambda level: None,
        use_raw_microphone=True,
    )


def test_a_pc_without_wasapi_uses_the_normal_route(monkeypatch):
    opened_devices = []
    monkeypatch.setattr(microphone_module.sounddevice, "query_hostapis", lambda: [{"name": "MME", "default_input_device": 1}])
    monkeypatch.setattr(MicrophoneCapture, "_open_stream", lambda self, device_index: opened_devices.append(device_index))
    make_raw_capture().start()
    assert opened_devices == [None]


def test_raw_mode_failing_to_open_falls_back_to_the_normal_route(monkeypatch):
    def refuse_to_open(*arguments, **keyword_arguments):
        raise microphone_module.sounddevice.PortAudioError("Invalid device")

    opened_devices = []
    monkeypatch.setattr(
        microphone_module.sounddevice, "query_hostapis", lambda: [{"name": "Windows WASAPI", "default_input_device": 9}]
    )
    monkeypatch.setattr(
        microphone_module.sounddevice,
        "query_devices",
        lambda device_index=None: {"name": "Mic", "default_samplerate": 48000.0, "max_input_channels": 2},
    )
    monkeypatch.setattr(microphone_module.sounddevice, "InputStream", refuse_to_open)
    monkeypatch.setattr(MicrophoneCapture, "_open_stream", lambda self, device_index: opened_devices.append(device_index))
    make_raw_capture().start()
    assert opened_devices == [None]


def test_a_chosen_microphone_skips_raw_mode(monkeypatch):
    opened_devices = []
    monkeypatch.setattr(microphone_module, "find_input_device_index", lambda microphone_name: 4)
    monkeypatch.setattr(MicrophoneCapture, "_open_raw_stream", lambda self: pytest.fail("raw mode is for the default microphone"))
    monkeypatch.setattr(MicrophoneCapture, "_open_stream", lambda self, device_index: opened_devices.append(device_index))
    capture = make_raw_capture()
    capture.selected_microphone_name = "USB headset"
    capture.start()
    assert opened_devices == [4]
