"""
The app's side of accounts: signing in, keeping the session token on this PC,
sending it with every worker request (and never in direct mode), and turning
the worker's refusals into errors Spooky can explain out loud.
"""

import dataclasses
import json

import anthropic
import httpx
import httpx2
import pytest

from spooky.ai.claude_vision_client import ClaudeVisionClient
from spooky.core.app_configuration import AppConfiguration
from spooky.core.spooky_account import (
    OutOfQuestionsError,
    SignInRequiredError,
    SpookyAccount,
    SpookyAccountError,
    WorkerRateLimitedError,
    account_error_from_worker_response,
)
from spooky.voice.elevenlabs_tts_client import ElevenLabsTTSClient
from spooky.voice.transcription import assemblyai_streaming_provider

DIRECT_CONFIGURATION = AppConfiguration(
    worker_base_url=None,
    anthropic_api_key="direct-anthropic-key",
    assemblyai_api_key="direct-assemblyai-key",
    elevenlabs_api_key="direct-elevenlabs-key",
    elevenlabs_voice_id="voice",
    worker_app_secret=None,
    claude_effort="low",
    push_to_talk_modifier_keys=("ctrl", "alt"),
    preferred_transcription_provider="assemblyai",
    openai_api_key=None,
    openai_transcription_model="gpt-4o-transcribe",
    onboarding_music_file_path=None,
    email_signup_url=None,
    feedback_url=None,
    posthog_api_key=None,
    posthog_host="https://us.i.posthog.com",
)
PROXY_CONFIGURATION = dataclasses.replace(
    DIRECT_CONFIGURATION,
    worker_base_url="http://worker.test",
    worker_app_secret="app-secret",
    anthropic_api_key=None,
    elevenlabs_api_key=None,
    assemblyai_api_key=None,
)

FREE_ACCOUNT_JSON = {
    "email": "asker@example.com",
    "plan": "free",
    "questions_used_this_month": 3,
    "questions_per_month": 30,
    "questions_left_this_month": 27,
    "usage_resets_at": "2026-11-01T00:00:00.000Z",
}


def worker_error(status_code: int, error_type: str, message: str = "explained") -> httpx.Response:
    return httpx.Response(status_code, json={"type": "error", "error": {"type": error_type, "message": message}})


class FakeWorker:
    """Answers the account routes like the worker does and remembers what the app sent."""

    def __init__(self) -> None:
        self.received_requests: list[httpx.Request] = []
        self.account_response = httpx.Response(200, json={"account": FREE_ACCOUNT_JSON, "can_upgrade": True})

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.received_requests.append(request)
        if request.url.path == "/auth/start":
            return httpx.Response(200, json={"sent": True, "expires_in_seconds": 600})
        if request.url.path == "/auth/verify":
            if json.loads(request.content)["code"] != "123456":
                return worker_error(400, "spooky_sign_in_code_wrong", "That code isn't right.")
            return httpx.Response(200, json={"session_token": "spooky1.payload.signature", "account": FREE_ACCOUNT_JSON})
        if request.url.path == "/account":
            return self.account_response
        if request.url.path == "/account/sessions":
            return httpx.Response(200, json={"sessions": [{"id": "session-1", "current": True}]})
        if request.url.path == "/account/sessions/revoke":
            return httpx.Response(200, json={"revoked": True})
        if request.url.path == "/account/sessions/revoke-others":
            return httpx.Response(200, json={"revoked_count": 2})
        if request.url.path == "/account/delete":
            return httpx.Response(200, json={"deleted": True})
        if request.url.path == "/billing/checkout":
            return httpx.Response(200, json={"url": "https://checkout.stripe.com/c/pay/cs_test_1"})
        return httpx.Response(404)


def make_account(tmp_path, fake_worker: FakeWorker, configuration: AppConfiguration = PROXY_CONFIGURATION) -> SpookyAccount:
    return SpookyAccount(
        configuration,
        account_file_path=tmp_path / "account.json",
        http_client=httpx.Client(transport=httpx.MockTransport(fake_worker.handle)),
    )


def signed_in_account(tmp_path, fake_worker: FakeWorker | None = None) -> SpookyAccount:
    spooky_account = make_account(tmp_path, fake_worker or FakeWorker())
    spooky_account.verify_sign_in_code("asker@example.com", "123456")
    return spooky_account


# MARK: - Signing in and the saved session


def test_signing_in_stores_the_token_encrypted_and_the_next_launch_reads_it(tmp_path):
    fake_worker = FakeWorker()
    spooky_account = make_account(tmp_path, fake_worker)
    assert not spooky_account.is_signed_in
    assert spooky_account.worker_request_headers() == {"x-spooky-app-secret": "app-secret"}

    spooky_account.request_sign_in_code("  asker@example.com ")
    assert json.loads(fake_worker.received_requests[0].content) == {"email": "asker@example.com"}

    account_status = spooky_account.verify_sign_in_code("asker@example.com", "123456")
    assert json.loads(fake_worker.received_requests[-1].content)["device_label"] == "Spooky for Windows"
    assert account_status.questions_left_this_month == 27
    assert spooky_account.worker_request_headers() == {
        "x-spooky-app-secret": "app-secret",
        "authorization": "Bearer spooky1.payload.signature",
    }

    saved_file_text = (tmp_path / "account.json").read_text("utf-8")
    assert "spooky1.payload.signature" not in saved_file_text
    next_launch_account = make_account(tmp_path, FakeWorker())
    assert next_launch_account.session_token == "spooky1.payload.signature"
    assert next_launch_account.signed_in_email == "asker@example.com"


def test_signed_in_users_can_manage_sessions_and_delete_their_account(tmp_path):
    fake_worker = FakeWorker()
    spooky_account = signed_in_account(tmp_path, fake_worker)
    assert spooky_account.list_sessions() == [{"id": "session-1", "current": True}]
    assert spooky_account.revoke_session("another-session")
    assert json.loads(fake_worker.received_requests[-1].content) == {"session_id": "another-session"}
    assert spooky_account.revoke_other_sessions() == 2

    result = spooky_account.delete_account()
    assert result["deleted"] is True
    assert not spooky_account.is_signed_in
    assert not (tmp_path / "account.json").exists()
    assert fake_worker.received_requests[-1].url.path == "/account/delete"


def test_a_wrong_code_explains_itself_and_signs_nobody_in(tmp_path):
    spooky_account = make_account(tmp_path, FakeWorker())
    with pytest.raises(SpookyAccountError, match="isn't right"):
        spooky_account.verify_sign_in_code("asker@example.com", "000000")
    assert not spooky_account.is_signed_in
    assert not (tmp_path / "account.json").exists()


def test_a_token_from_another_worker_is_never_sent_to_this_one(tmp_path):
    signed_in_account(tmp_path)
    other_worker_configuration = dataclasses.replace(PROXY_CONFIGURATION, worker_base_url="https://spooky.example.workers.dev")
    other_worker_account = make_account(tmp_path, FakeWorker(), other_worker_configuration)
    assert not other_worker_account.is_signed_in
    assert "authorization" not in other_worker_account.worker_request_headers()


def test_direct_mode_has_no_account(tmp_path):
    signed_in_account(tmp_path)
    direct_account = make_account(tmp_path, FakeWorker(), DIRECT_CONFIGURATION)
    assert not direct_account.is_required
    assert not direct_account.is_signed_in


def test_a_session_the_worker_rejects_is_forgotten(tmp_path):
    fake_worker = FakeWorker()
    spooky_account = signed_in_account(tmp_path, fake_worker)
    change_count = []
    spooky_account.add_change_listener(lambda: change_count.append(1))

    fake_worker.account_response = worker_error(401, "spooky_sign_in_required", "Sign in to Spooky")
    with pytest.raises(SignInRequiredError):
        spooky_account.refresh_status()
    assert not spooky_account.is_signed_in
    assert not (tmp_path / "account.json").exists()
    assert change_count


def test_refresh_reads_plan_and_whether_upgrading_is_set_up(tmp_path):
    fake_worker = FakeWorker()
    spooky_account = signed_in_account(tmp_path, fake_worker)
    fake_worker.account_response = httpx.Response(
        200,
        json={
            "account": {**FREE_ACCOUNT_JSON, "plan": "pro", "questions_per_month": None, "questions_left_this_month": None},
            "can_upgrade": False,
        },
    )
    account_status = spooky_account.refresh_status()
    assert account_status.is_pro
    assert not account_status.is_out_of_questions
    assert account_status.can_upgrade is False
    assert fake_worker.received_requests[-1].headers["authorization"] == "Bearer spooky1.payload.signature"


def test_an_unreachable_worker_is_a_readable_error(tmp_path):
    def refuse_connection(request):
        raise httpx.ConnectError("connection refused")

    spooky_account = SpookyAccount(
        PROXY_CONFIGURATION,
        account_file_path=tmp_path / "account.json",
        http_client=httpx.Client(transport=httpx.MockTransport(refuse_connection)),
    )
    with pytest.raises(SpookyAccountError, match="Couldn't reach"):
        spooky_account.request_sign_in_code("asker@example.com")


def test_only_the_workers_own_errors_become_account_errors():
    assert isinstance(account_error_from_worker_response(402, {"type": "error", "error": {"type": "spooky_out_of_questions", "message": "m"}}), OutOfQuestionsError)
    assert isinstance(account_error_from_worker_response(401, {"type": "error", "error": {"type": "spooky_sign_in_required", "message": "m"}}), SignInRequiredError)
    assert isinstance(account_error_from_worker_response(429, {"type": "error", "error": {"type": "spooky_rate_limited", "message": "m"}}), WorkerRateLimitedError)
    # Claude's own errors (forwarded by the worker) stay Claude's errors.
    assert account_error_from_worker_response(529, {"type": "error", "error": {"type": "overloaded_error", "message": "m"}}) is None
    assert account_error_from_worker_response(401, "Unauthorized") is None


# MARK: - The token on every worker request


class RecordingAnthropicTransport:
    def __init__(self, response_status: int, response_json: dict) -> None:
        self.received_requests: list[httpx2.Request] = []
        self.response_status = response_status
        self.response_json = response_json

    def handle(self, request):
        self.received_requests.append(request)
        return httpx2.Response(self.response_status, json=self.response_json, headers={"x-should-retry": "false"})


def make_claude_client(configuration, spooky_account, recording_transport) -> ClaudeVisionClient:
    claude_client = ClaudeVisionClient(configuration, model="claude-haiku-5-5", spooky_account=spooky_account)
    claude_client.anthropic_client = anthropic.Anthropic(
        api_key=configuration.anthropic_api_key or "key-lives-on-the-worker",
        base_url=configuration.worker_base_url or "https://api.anthropic.com",
        http_client=httpx2.Client(transport=httpx2.MockTransport(recording_transport.handle)),
    )
    return claude_client


POINT_REPLY_JSON = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-5-5",
    "content": [{"type": "text", "text": "[POINT:10,20:save]"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}


def test_a_question_carries_the_token_and_out_of_questions_is_its_own_error(tmp_path):
    import threading

    spooky_account = signed_in_account(tmp_path)
    recording_transport = RecordingAnthropicTransport(
        402, {"type": "error", "error": {"type": "spooky_out_of_questions", "message": "You've used all 30 free questions"}}
    )
    claude_client = make_claude_client(PROXY_CONFIGURATION, spooky_account, recording_transport)

    with pytest.raises(OutOfQuestionsError, match="30 free questions"):
        claude_client.analyze_images_streaming(
            labeled_images=[],
            system_prompt="system",
            conversation_history=[],
            user_prompt="what is this?",
            on_text_chunk=lambda accumulated_text: None,
            cancellation_event=threading.Event(),
            model_choice="auto",
        )
    question_request = recording_transport.received_requests[0]
    assert question_request.headers["authorization"] == "Bearer spooky1.payload.signature"
    assert question_request.headers["x-spooky-app-secret"] == "app-secret"
    assert question_request.headers["x-spooky-request-kind"] == "question"
    assert question_request.headers["x-spooky-model-choice"] == "auto"
    # The panel now shows none left, without waiting for the next refresh.
    assert spooky_account.account_status.questions_left_this_month == 0
    assert spooky_account.account_status.is_out_of_questions


def test_a_pointing_check_says_so_and_uses_no_question(tmp_path):
    spooky_account = signed_in_account(tmp_path)
    recording_transport = RecordingAnthropicTransport(200, POINT_REPLY_JSON)
    claude_client = make_claude_client(PROXY_CONFIGURATION, spooky_account, recording_transport)
    assert claude_client.locate_element_in_image(b"\xff\xd8jpeg", "system", "find save") == "[POINT:10,20:save]"
    assert recording_transport.received_requests[0].headers["x-spooky-request-kind"] == "pointing-check"


def test_direct_mode_sends_nothing_of_spookys_own_to_anthropic(tmp_path):
    recording_transport = RecordingAnthropicTransport(200, POINT_REPLY_JSON)
    claude_client = make_claude_client(DIRECT_CONFIGURATION, None, recording_transport)
    claude_client.locate_element_in_image(b"\xff\xd8jpeg", "system", "find save")
    sent_headers = recording_transport.received_requests[0].headers
    # The SDK sends the developer's key itself; none of Spooky's worker headers go to Anthropic.
    assert "direct-anthropic-key" in sent_headers.get("authorization", "") + sent_headers.get("x-api-key", "")
    assert not any(header_name.startswith("x-spooky") for header_name in sent_headers)


def test_speech_through_the_worker_carries_the_token(tmp_path):
    spooky_account = signed_in_account(tmp_path)
    received_requests = []

    def answer_speech(request):
        received_requests.append(request)
        # Two silent 16-bit samples.
        return httpx.Response(200, json={"audio_base64": "AAAAAA==", "alignment": None})

    tts_client = ElevenLabsTTSClient(PROXY_CONFIGURATION, spooky_account=spooky_account)
    tts_client.http_client = httpx.Client(transport=httpx.MockTransport(answer_speech))
    tts_client.synthesize("hello")
    assert received_requests[0].url.path == "/tts-with-timestamps"
    assert received_requests[0].headers["authorization"] == "Bearer spooky1.payload.signature"
    assert "xi-api-key" not in received_requests[0].headers

    spooky_account.sign_out()
    tts_client.http_client = httpx.Client(
        transport=httpx.MockTransport(lambda request: worker_error(401, "spooky_sign_in_required"))
    )
    with pytest.raises(SignInRequiredError):
        tts_client.synthesize("hello")


def test_direct_speech_uses_the_developers_key():
    tts_client = ElevenLabsTTSClient(DIRECT_CONFIGURATION)
    assert tts_client.request_headers == {"xi-api-key": "direct-elevenlabs-key"}
    assert tts_client.tts_url.startswith("https://api.elevenlabs.io/")


def test_transcription_tokens_through_the_worker_carry_the_session(tmp_path, monkeypatch):
    spooky_account = signed_in_account(tmp_path)
    sent_headers = {}

    def fake_post(url, headers, timeout):
        sent_headers.update(headers)
        return httpx.Response(200, json={"token": "assemblyai-temporary-token", "usage_session_id": "usage-session-1"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(assemblyai_streaming_provider.httpx, "post", fake_post)
    token = assemblyai_streaming_provider.fetch_temporary_assemblyai_token(PROXY_CONFIGURATION, spooky_account)
    assert token == ("assemblyai-temporary-token", "usage-session-1")
    assert sent_headers["authorization"] == "Bearer spooky1.payload.signature"


def test_the_panels_voices_are_all_allowed_by_the_worker():
    from pathlib import Path

    from spooky.core.app_configuration import AVAILABLE_VOICES

    worker_source = (Path(__file__).parent.parent / "worker" / "src" / "index.ts").read_text("utf-8")
    for voice_id in AVAILABLE_VOICES:
        assert not voice_id or voice_id in worker_source


def test_a_task_labels_its_first_request_and_the_rest_differently():
    from types import SimpleNamespace

    from spooky.ai.claude_vision_client import REQUEST_KIND_AGENT_STEP, REQUEST_KIND_AGENT_TASK, TaskClaudeClient

    sent_kinds = []
    sent_task_ids = []
    fake_vision_client = SimpleNamespace(
        anthropic_client=SimpleNamespace(messages=SimpleNamespace(create=lambda **arguments: (
            sent_kinds.append(arguments["extra_headers"]["kind"]),
            sent_task_ids.append(arguments["extra_headers"]["task_id"]),
        ))),
        _worker_request_headers=lambda request_kind, task_id=None, task_kind=None: {
            "kind": request_kind,
            "task_id": task_id,
            "task_kind": task_kind,
        },
    )
    task_client = TaskClaudeClient(fake_vision_client)
    task_client.messages.create(model="m")
    task_client.messages.create(model="m")
    task_client.messages.create(model="m")
    assert sent_kinds == [REQUEST_KIND_AGENT_TASK, REQUEST_KIND_AGENT_STEP, REQUEST_KIND_AGENT_STEP]
    assert all(task_id == task_client.task_id for task_id in sent_task_ids)
