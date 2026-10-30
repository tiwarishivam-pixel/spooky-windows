import spooky.voice.microphone_capture as microphone_module
from spooky.voice.microphone_capture import MICROPHONE_CHUNK_FRAME_COUNT, MicrophoneCapture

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
        on_audio_chunk=lambda chunk, capture_start_time, level: None,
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
