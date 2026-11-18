import json
import threading
from types import SimpleNamespace

from spooky.voice.transcription.assemblyai_streaming_provider import (
    LATE_CONNECTION_GRACE_PERIOD_SECONDS,
    AssemblyAIStreamingTranscriptionSession,
)


def make_session():
    delivered = []
    delivered_event = threading.Event()

    def on_final_transcript_ready(transcript_text: str) -> None:
        delivered.append(transcript_text)
        delivered_event.set()

    session = AssemblyAIStreamingTranscriptionSession(
        app_configuration=None,  # only used to fetch tokens, which take_token replaces
        keyterms=[],
        on_transcript_update=lambda transcript_text: None,
        on_final_transcript_ready=on_final_transcript_ready,
        on_error=lambda error: None,
        take_token=lambda: ("unused", None),
    )
    return session, delivered, delivered_event


def test_termination_reports_transcription_duration_to_the_worker(monkeypatch):
    import httpx

    from spooky.voice.transcription import assemblyai_streaming_provider

    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(assemblyai_streaming_provider.httpx, "post", fake_post)
    session = AssemblyAIStreamingTranscriptionSession(
        app_configuration=SimpleNamespace(
            is_using_worker_proxy=True,
            worker_base_url="https://worker.example",
            worker_app_secret="app-secret",
        ),
        keyterms=[],
        on_transcript_update=lambda transcript_text: None,
        on_final_transcript_ready=lambda transcript_text: None,
        on_error=lambda error: None,
        take_token=lambda: ("temporary", "usage-session-123"),
    )
    session.usage_session_id = "usage-session-123"
    session._handle_incoming_text_message(json.dumps({"type": "Termination", "session_duration_seconds": 12.5}))

    assert calls == [(
        "https://worker.example/usage/assemblyai",
        {"x-spooky-app-secret": "app-secret"},
        {"usage_session_id": "usage-session-123", "session_duration_seconds": 12.5},
        5,
    )]


def turn(turn_order: int, transcript: str, end_of_turn: bool, formatted: bool, last_word_end: int) -> str:
    return json.dumps(
        {
            "type": "Turn",
            "turn_order": turn_order,
            "transcript": transcript,
            "end_of_turn": end_of_turn,
            "turn_is_formatted": formatted,
            "words": [{"text": "word", "start": last_word_end - 200, "end": last_word_end}],
        }
    )


def send_seconds_of_audio(session, seconds: float) -> None:
    session.append_audio_chunk(bytes(int(seconds * 16000 * 2)))


def test_a_formatted_preview_is_not_the_end_of_the_turn():
    session, delivered, delivered_event = make_session()
    session._handle_incoming_text_message(json.dumps({"type": "Begin"}))
    send_seconds_of_audio(session, 3.0)
    session.request_final_transcript()
    session._handle_incoming_text_message(turn(0, "Hey Spooky, where is the", end_of_turn=False, formatted=True, last_word_end=1800))
    assert not delivered_event.wait(0.2)
    session._handle_incoming_text_message(turn(0, "Hey Spooky, where is the clock?", end_of_turn=True, formatted=True, last_word_end=2600))
    assert delivered_event.wait(2)
    assert delivered == ["Hey Spooky, where is the clock?"]
    session.cancel()


def test_a_late_end_of_an_earlier_pause_waits_for_the_rest():
    session, delivered, delivered_event = make_session()
    session._handle_incoming_text_message(json.dumps({"type": "Begin"}))
    send_seconds_of_audio(session, 6.0)
    session.request_final_transcript()
    # AssemblyAI is still catching up: this turn ended at the pause after "hey spooky".
    session._handle_incoming_text_message(turn(0, "Hey Spooky,", end_of_turn=True, formatted=True, last_word_end=2000))
    assert not delivered_event.wait(0.2)
    session._handle_incoming_text_message(turn(1, "where is the settings button?", end_of_turn=True, formatted=True, last_word_end=5200))
    assert delivered_event.wait(2)
    assert delivered == ["Hey Spooky, where is the settings button?"]
    session.cancel()


def test_the_grace_period_starts_once_assemblyai_is_listening():
    session, delivered, delivered_event = make_session()
    send_seconds_of_audio(session, 2.0)
    session.request_final_transcript()
    # Still connecting: no deadline yet, so nothing is delivered early.
    assert session.explicit_final_transcript_deadline_timer is None
    session._handle_incoming_text_message(json.dumps({"type": "Begin"}))
    # And it is longer: everything said so far is still to be transcribed.
    assert session.explicit_final_transcript_deadline_timer.interval == LATE_CONNECTION_GRACE_PERIOD_SECONDS
    session.cancel()


def test_a_turn_that_already_ended_is_delivered_without_waiting():
    session, delivered, delivered_event = make_session()
    session._handle_incoming_text_message(json.dumps({"type": "Begin"}))
    send_seconds_of_audio(session, 4.0)
    session._handle_incoming_text_message(turn(0, "Where is the clock?", end_of_turn=True, formatted=True, last_word_end=3200))
    session.request_final_transcript()
    assert delivered_event.wait(0.2)
    assert delivered == ["Where is the clock?"]
    session.cancel()


def test_an_old_turn_end_is_not_delivered_while_more_was_said_since():
    session, delivered, delivered_event = make_session()
    session._handle_incoming_text_message(json.dumps({"type": "Begin"}))
    send_seconds_of_audio(session, 7.0)
    # Ended at 2 s, but the user went on talking and AssemblyAI hasn't caught up yet.
    session._handle_incoming_text_message(turn(0, "Hey Spooky,", end_of_turn=True, formatted=True, last_word_end=2000))
    session.request_final_transcript()
    assert not delivered_event.wait(0.2)
    session.cancel()
