"""
Runtime configuration (from .env) and persisted user preferences.

Two ways to reach the AI services:
  1. Proxy mode: set SPOOKY_WORKER_URL. Every request goes through the
     Cloudflare Worker in worker/, which holds the real API keys. This is what
     you ship to other people, because no key lives on their machine.
  2. Direct mode: leave SPOOKY_WORKER_URL empty and put your own keys in .env.
     Easiest for local development on your own PC.
"""

import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# This file is spooky/core/app_configuration.py, so the project root (where .env
# lives) is three levels up.
PROJECT_ROOT_DIRECTORY = Path(__file__).resolve().parent.parent.parent

# Per-user app data lives under %LOCALAPPDATA%\SpookyWindows (logs, preferences).
APP_DATA_DIRECTORY = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SpookyWindows"

# "auto" lets ai/model_router.py pick per question: Haiku for quick ones, Sonnet for the screen.
AVAILABLE_CLAUDE_MODELS = {
    # "auto" lets ai/model_router.py pick Sonnet or Haiku for each question.
    "auto": "Auto (fast for quick questions, smart for the screen)",
    "claude-sonnet-5-5": "Sonnet 5.5 (smarter)",
    "claude-haiku-5-5": "Haiku 5.5 (cheaper)",
}
DEFAULT_CLAUDE_MODEL = "auto"

# ElevenLabs' premade voices, open to every account. The first entry means the default voice.
AVAILABLE_VOICES = {
    "": "Default",
    "cgSgspJ2msm6clMCkdW9": "Jessica (bright, warm)",
    "bIHbv24MWmeRgasZH58o": "Will (relaxed)",
    "SAz9YHcvj6GT2YYXdXww": "River (calm, neutral)",
    "iP95p4xoKVk53GoZ742B": "Chris (down to earth)",
    "EXAVITQu4vr4xnSDxMaL": "Sarah (reassuring)",
    "Xb7hH8MSUJpSbSDYk0k2": "Alice (British, clear)",
    "onwK4e9ZLuTAKqWW03F9": "Daniel (British, steady)",
}
# ElevenLabs accepts 0.7 to 1.2.
AVAILABLE_VOICE_SPEEDS = {0.85: "Slower", 1.0: "Normal", 1.15: "Faster"}
# Not ctrl + win: that is dictation's.
AVAILABLE_PUSH_TO_TALK_SHORTCUTS = ("ctrl+alt", "ctrl+shift", "alt+shift", "ctrl+alt+shift")

logger = logging.getLogger(__name__)


class ConfigurationError(Exception):
    pass


@dataclass(frozen=True)
class AppConfiguration:
    worker_base_url: str | None
    anthropic_api_key: str | None
    assemblyai_api_key: str | None
    elevenlabs_api_key: str | None
    elevenlabs_voice_id: str
    worker_app_secret: str | None
    claude_effort: str
    push_to_talk_modifier_keys: tuple[str, ...]
    # "assemblyai" (default), "openai", or "windows". Falls back down that list when a key is missing.
    preferred_transcription_provider: str
    openai_api_key: str | None
    openai_transcription_model: str
    # Onboarding. The defaults reproduce the original app; replace the video before you ship your own product.
    onboarding_music_file_path: str | None
    # Optional: where the onboarding email form posts to. Unset = the email is only kept on this PC.
    email_signup_url: str | None
    # Optional: link opened by the panel's feedback button. Unset = button hidden.
    feedback_url: str | None
    # Optional: PostHog product analytics. Unset = events only go to the local log.
    posthog_api_key: str | None
    posthog_host: str
    # Optional: support contact shown in the panel. Unset = no support link.
    support_email: str | None = None
    # "okay, one sec" while Claude looks, when the answer takes a moment to start.
    speak_acknowledgements: bool = True
    # Where the offline "hey spooky" model is downloaded from on first launch. None = the
    # model's official address. Point it at your own copy (same file) to host it yourself.
    wake_word_model_url: str | None = None
    # Removes Spooky's own voice from the microphone so you can talk over it. Off by default for now.
    echo_cancellation: bool = False
    # Reads the microphone without Windows' audio processing, which can silence it. See microphone_capture.py.
    raw_microphone: bool = True

    @property
    def is_using_worker_proxy(self) -> bool:
        return bool(self.worker_base_url)




def _read_environment_value(variable_name: str) -> str | None:
    return os.environ.get(variable_name, "").strip() or None


# Written by the installer build. In a frozen (PyInstaller) app PROJECT_ROOT_DIRECTORY
# is the bundle folder, Spooky\_internal, which is where the build puts this file.
BAKED_BUILD_SETTINGS_FILE_NAME = "build_settings.json"


def load_settings_into_environment() -> None:
    """Puts Spooky's settings into os.environ. Real environment variables always win.

    From source that is the developer's .env. An installed build never reads a
    .env: it only has the public settings baked in at build time (the worker URL
    and the like), so it reaches the AI services through the worker, with no key
    on the user's PC.
    """
    if not getattr(sys, "frozen", False):
        load_dotenv(PROJECT_ROOT_DIRECTORY / ".env")
        return
    baked_settings_path = PROJECT_ROOT_DIRECTORY / BAKED_BUILD_SETTINGS_FILE_NAME
    try:
        baked_settings = json.loads(baked_settings_path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        logger.error("Could not read the settings baked into this build (%s)", type(error).__name__)
        return
    for setting_name, setting_value in baked_settings.items():
        os.environ.setdefault(setting_name, setting_value)


def load_app_configuration() -> AppConfiguration:
    load_settings_into_environment()

    worker_base_url = (_read_environment_value("SPOOKY_WORKER_URL") or "").rstrip("/") or None

    # An explicitly empty SPOOKY_ONBOARDING_VIDEO_URL= turns the video off.

    configuration = AppConfiguration(
        worker_base_url=worker_base_url,
        anthropic_api_key=_read_environment_value("ANTHROPIC_API_KEY"),
        assemblyai_api_key=_read_environment_value("ASSEMBLYAI_API_KEY"),
        elevenlabs_api_key=_read_environment_value("ELEVENLABS_API_KEY"),
        elevenlabs_voice_id=_read_environment_value("ELEVENLABS_VOICE_ID") or "kPzsL2i3teMYv0FxEYQ6",
        worker_app_secret=_read_environment_value("SPOOKY_WORKER_APP_SECRET"),
        claude_effort=_read_environment_value("SPOOKY_CLAUDE_EFFORT") or "low",
        push_to_talk_modifier_keys=parse_push_to_talk_modifier_keys(
            os.environ.get("SPOOKY_PUSH_TO_TALK", "ctrl+alt")
        ),
        preferred_transcription_provider=(_read_environment_value("SPOOKY_TRANSCRIPTION_PROVIDER") or "assemblyai").lower(),
        openai_api_key=_read_environment_value("OPENAI_API_KEY"),
        openai_transcription_model=_read_environment_value("OPENAI_TRANSCRIPTION_MODEL") or "gpt-4o-transcribe",
        onboarding_music_file_path=_read_environment_value("SPOOKY_ONBOARDING_MUSIC_PATH"),
        email_signup_url=_read_environment_value("SPOOKY_EMAIL_SIGNUP_URL"),
        feedback_url=_read_environment_value("SPOOKY_FEEDBACK_URL"),
        posthog_api_key=_read_environment_value("POSTHOG_API_KEY"),
        posthog_host=(_read_environment_value("POSTHOG_HOST") or "https://us.i.posthog.com").rstrip("/"),
        support_email=_read_environment_value("SPOOKY_SUPPORT_EMAIL"),
        speak_acknowledgements=(_read_environment_value("SPOOKY_ACKNOWLEDGEMENTS") or "on").lower()
        not in ("off", "false", "0", "no"),
        wake_word_model_url=_read_environment_value("SPOOKY_WAKE_WORD_MODEL_URL"),
        echo_cancellation=(_read_environment_value("SPOOKY_ECHO_CANCELLATION") or "off").lower() in ("on", "true", "1", "yes"),
        raw_microphone=(_read_environment_value("SPOOKY_RAW_MICROPHONE") or "on").lower() not in ("off", "false", "0", "no"),
    )

    if configuration.preferred_transcription_provider not in ("assemblyai", "openai", "windows"):
        raise ConfigurationError("SPOOKY_TRANSCRIPTION_PROVIDER must be assemblyai, openai or windows")
    if configuration.support_email and not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", configuration.support_email):
        raise ConfigurationError("SPOOKY_SUPPORT_EMAIL must be a valid email address")

    if not configuration.is_using_worker_proxy:
        # Speech-to-text keys are not required: the provider factory falls back
        # to OpenAI or the built-in Windows recogniser when one is missing.
        missing_key_names = [
            key_name
            for key_name, key_value in [
                ("ANTHROPIC_API_KEY", configuration.anthropic_api_key),
                ("ELEVENLABS_API_KEY", configuration.elevenlabs_api_key),
            ]
            if not key_value
        ]
        if missing_key_names:
            raise ConfigurationError(
                "Set SPOOKY_WORKER_URL, or put these keys in .env: " + ", ".join(missing_key_names)
            )

    return configuration


SUPPORTED_MODIFIER_KEY_NAMES = ("ctrl", "alt", "shift", "win")


def parse_push_to_talk_modifier_keys(shortcut_text: str) -> tuple[str, ...]:
    """Turns "ctrl+alt" into ("ctrl", "alt"). Only modifier keys are allowed."""
    modifier_key_names = tuple(
        part.strip().lower() for part in shortcut_text.split("+") if part.strip()
    )
    unsupported_names = [
        name for name in modifier_key_names if name not in SUPPORTED_MODIFIER_KEY_NAMES
    ]
    if unsupported_names or len(modifier_key_names) < 2:
        raise ConfigurationError(
            f"SPOOKY_PUSH_TO_TALK must be two or more of {SUPPORTED_MODIFIER_KEY_NAMES}, got {shortcut_text!r}"
        )
    return modifier_key_names


class UserPreferences:
    """Small JSON file for choices the user makes in the tray menu."""

    def __init__(self) -> None:
        self.preferences_file_path = APP_DATA_DIRECTORY / "preferences.json"
        self.preference_values: dict = {}
        try:
            self.preference_values = json.loads(self.preferences_file_path.read_text("utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError) as error:
            logger.warning("Could not read preferences, using defaults (%s)", type(error).__name__)

    def _save(self) -> None:
        APP_DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
        self.preferences_file_path.write_text(json.dumps(self.preference_values, indent=2), "utf-8")

    @property
    def selected_claude_model(self) -> str:
        selected_model = self.preference_values.get("selectedClaudeModel", DEFAULT_CLAUDE_MODEL)
        return selected_model if selected_model in AVAILABLE_CLAUDE_MODELS else DEFAULT_CLAUDE_MODEL

    @selected_claude_model.setter
    def selected_claude_model(self, model_id: str) -> None:
        self.preference_values["selectedClaudeModel"] = model_id
        self._save()

    @property
    def is_spooky_cursor_enabled(self) -> bool:
        return bool(self.preference_values.get("isSpookyCursorEnabled", True))

    @is_spooky_cursor_enabled.setter
    def is_spooky_cursor_enabled(self, enabled: bool) -> None:
        self.preference_values["isSpookyCursorEnabled"] = enabled
        self._save()

    @property
    def is_hands_free_mode_enabled(self) -> bool:
        return bool(self.preference_values.get("isHandsFreeModeEnabled", False))

    @is_hands_free_mode_enabled.setter
    def is_hands_free_mode_enabled(self, enabled: bool) -> None:
        self.preference_values["isHandsFreeModeEnabled"] = enabled
        self._save()

    @property
    def selected_voice_id(self) -> str:
        selected_voice = self.preference_values.get("selectedVoiceId", "")
        return selected_voice if selected_voice in AVAILABLE_VOICES else ""

    @selected_voice_id.setter
    def selected_voice_id(self, voice_id: str) -> None:
        self.preference_values["selectedVoiceId"] = voice_id
        self._save()

    @property
    def voice_speed(self) -> float:
        saved_speed = self.preference_values.get("voiceSpeed", 1.0)
        return saved_speed if saved_speed in AVAILABLE_VOICE_SPEEDS else 1.0

    @voice_speed.setter
    def voice_speed(self, speed: float) -> None:
        self.preference_values["voiceSpeed"] = speed
        self._save()

    @property
    def selected_microphone_name(self) -> str:
        """Empty means the Windows default. A name, because device numbers change when things are plugged in."""
        return str(self.preference_values.get("selectedMicrophoneName", ""))

    @selected_microphone_name.setter
    def selected_microphone_name(self, microphone_name: str) -> None:
        self.preference_values["selectedMicrophoneName"] = microphone_name
        self._save()

    @property
    def push_to_talk_shortcut(self) -> str | None:
        """None until the user picks one; then it wins over SPOOKY_PUSH_TO_TALK in .env."""
        saved_shortcut = self.preference_values.get("pushToTalkShortcut")
        return saved_shortcut if saved_shortcut in AVAILABLE_PUSH_TO_TALK_SHORTCUTS else None

    @push_to_talk_shortcut.setter
    def push_to_talk_shortcut(self, shortcut_text: str) -> None:
        self.preference_values["pushToTalkShortcut"] = shortcut_text
        self._save()

    @property
    def always_allowed_actions(self) -> list[str]:
        """Kinds of quick action the user said to stop asking about. Using the computer can never be one."""
        return list(self.preference_values.get("alwaysAllowedActions", []))

    @always_allowed_actions.setter
    def always_allowed_actions(self, action_kinds: list[str]) -> None:
        self.preference_values["alwaysAllowedActions"] = action_kinds
        self._save()

    @property
    def are_captions_enabled(self) -> bool:
        return bool(self.preference_values.get("areCaptionsEnabled", False))

    @are_captions_enabled.setter
    def are_captions_enabled(self, enabled: bool) -> None:
        self.preference_values["areCaptionsEnabled"] = enabled
        self._save()

    @property
    def has_completed_onboarding(self) -> bool:
        return bool(self.preference_values.get("hasCompletedOnboarding", False))

    @has_completed_onboarding.setter
    def has_completed_onboarding(self, completed: bool) -> None:
        self.preference_values["hasCompletedOnboarding"] = completed
        self._save()

    @property
    def submitted_email(self) -> str | None:
        return self.preference_values.get("submittedEmail")

    @submitted_email.setter
    def submitted_email(self, email: str) -> None:
        self.preference_values["submittedEmail"] = email
        self._save()

    @property
    def anonymous_analytics_identifier(self) -> str:
        """Random per-install ID for analytics, created on first use."""
        identifier = self.preference_values.get("anonymousAnalyticsIdentifier")
        if not identifier:
            import uuid

            identifier = str(uuid.uuid4())
            self.preference_values["anonymousAnalyticsIdentifier"] = identifier
            self._save()
        return identifier
