"""
Product analytics. Port of ClickyAnalytics.swift, with the same event names.

The original sends to the author's PostHog project. Here events go to your
own PostHog project when POSTHOG_API_KEY is set in .env, and only to the
local log otherwise. Sending never blocks the UI.
"""

import logging
import threading

import httpx

from spooky.core.app_configuration import AppConfiguration, UserPreferences

logger = logging.getLogger(__name__)

class SpookyAnalytics:
    def __init__(self, app_configuration: AppConfiguration, user_preferences: UserPreferences) -> None:
        self.posthog_api_key = app_configuration.posthog_api_key
        self.posthog_capture_url = f"{app_configuration.posthog_host}/capture/"
        self.user_preferences = user_preferences

    def _capture(self, event_name: str, event_properties: dict | None = None) -> None:
        # Event properties must stay content-free in both local logs and PostHog.
        logger.info("analytics: %s", event_name)
        if not self.posthog_api_key:
            return
        # Use a random per-install ID; never send the account email as an analytics identifier.
        distinct_identifier = self.user_preferences.anonymous_analytics_identifier
        request_body = {
            "api_key": self.posthog_api_key,
            "event": event_name,
            "distinct_id": distinct_identifier,
            "properties": {"platform": "windows", **(event_properties or {})},
        }

        def send_event() -> None:
            try:
                httpx.post(self.posthog_capture_url, json=request_body, timeout=10)
            except Exception as error:
                logger.debug("analytics send failed (%s)", type(error).__name__)

        threading.Thread(target=send_event, name="analytics", daemon=True).start()

    def track_app_opened(self) -> None:
        self._capture("app_opened")

    def track_onboarding_started(self) -> None:
        self._capture("onboarding_started")

    def track_onboarding_replayed(self) -> None:
        self._capture("onboarding_replayed")

    def track_onboarding_demo_triggered(self) -> None:
        self._capture("onboarding_demo_triggered")

    def track_all_permissions_granted(self) -> None:
        self._capture("all_permissions_granted")

    def track_permission_granted(self, permission: str) -> None:
        self._capture("permission_granted", {"permission": permission})

    def track_push_to_talk_started(self) -> None:
        self._capture("push_to_talk_started")

    def track_push_to_talk_released(self) -> None:
        self._capture("push_to_talk_released")

    def track_user_message_sent(self, transcript: str) -> None:
        self._capture("user_message_sent", {"character_count": len(transcript)})

    def track_ai_response_received(self, response: str) -> None:
        self._capture("ai_response_received", {"character_count": len(response)})

    def track_element_pointed(self, element_label: str | None) -> None:
        self._capture("element_pointed", {"has_label": bool(element_label)})

    def track_response_error(self, error: str) -> None:
        self._capture("response_error")

    def track_tts_error(self, error: str) -> None:
        self._capture("tts_error")
