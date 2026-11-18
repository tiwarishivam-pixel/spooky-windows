import json
from types import SimpleNamespace

from spooky.core import analytics


def test_posthog_events_never_send_user_content_or_account_email(monkeypatch, caplog):
    sent_requests = []

    class InlineThread:
        def __init__(self, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(analytics.threading, "Thread", InlineThread)
    monkeypatch.setattr(analytics.httpx, "post", lambda *args, **kwargs: sent_requests.append(kwargs["json"]))
    preferences = SimpleNamespace(
        submitted_email="private-person@example.com",
        anonymous_analytics_identifier="install-uuid-123",
    )
    config = SimpleNamespace(posthog_api_key="posthog-test", posthog_host="https://posthog.example")
    instance = analytics.SpookyAnalytics(config, preferences)

    instance.track_user_message_sent("SECRET USER QUESTION")
    instance.track_ai_response_received("SECRET ASSISTANT ANSWER")
    instance.track_element_pointed("Password field")
    instance.track_response_error("SECRET PROVIDER ERROR")
    instance.track_tts_error("SECRET SPEECH ERROR")

    serialized = json.dumps(sent_requests)
    for private_text in (
        "SECRET USER QUESTION",
        "SECRET ASSISTANT ANSWER",
        "Password field",
        "SECRET PROVIDER ERROR",
        "SECRET SPEECH ERROR",
        "private-person@example.com",
    ):
        assert private_text not in serialized
        assert private_text not in caplog.text
    assert all(request["distinct_id"] == "install-uuid-123" for request in sent_requests)
    assert sent_requests[0]["properties"]["character_count"] == len("SECRET USER QUESTION")
    assert sent_requests[2]["properties"]["has_label"] is True
    assert sent_requests[3]["properties"] == {"platform": "windows"}
