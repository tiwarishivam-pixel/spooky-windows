"""User-managed Claude key. Never include a credential in UI errors or logs."""

from pathlib import Path

import anthropic
import httpx

from spooky.core.windows_data_protection import protect_for_current_windows_user, unprotect_for_current_windows_user

ANTHROPIC_URL = "https://api.anthropic.com"


class KeySetupError(Exception):
    pass


def request_error_message(error: Exception) -> str | None:
    """Return safe guidance without copying API response data into logs or the tray."""
    if isinstance(error, (anthropic.APIConnectionError, ConnectionError, TimeoutError)):
        return "Couldn’t connect to Anthropic. Check your connection."
    if isinstance(error, anthropic.AuthenticationError):
        return "Anthropic declined your API key. Check it in the Spooky panel."
    if isinstance(error, anthropic.RateLimitError):
        return "Anthropic’s rate limit was reached. Try again later."
    if isinstance(error, anthropic.NotFoundError):
        return "The requested model is unavailable. Check model access or choose a different model."
    if isinstance(error, anthropic.PermissionDeniedError):
        return "This API key lacks access. Check its permissions in the Claude Console."
    if isinstance(error, anthropic.BadRequestError) and "credit balance" in str(error).lower():
        return "Check your API balance in the Claude Console."
    return None


def load_key(path: Path) -> str | None:
    try:
        return unprotect_for_current_windows_user(path.read_bytes()).decode("ascii") or None
    except (OSError, ValueError):
        return None


def verify_and_save_key(path: Path, key: str) -> None:
    if not key.startswith("sk-ant-") or not key.isascii() or not key.isprintable() or " " in key:
        raise KeySetupError("Paste your Anthropic API key. It starts with sk-ant-.")
    try:
        response = httpx.get(
            f"{ANTHROPIC_URL}/v1/models?limit=1",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=12, follow_redirects=False,
        )
    except httpx.HTTPError:
        raise KeySetupError("Couldn’t reach Anthropic. Check your connection and try again.") from None
    if response.status_code in (401, 403):
        raise KeySetupError("Anthropic declined this key. Check the key and its permissions.")
    if response.status_code != 200:
        raise KeySetupError("Couldn’t verify your key right now. Try again later.")
    temporary = path.with_suffix(".tmp")
    try:
        encrypted = protect_for_current_windows_user(key.encode("ascii"))
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(encrypted)
        temporary.replace(path)
    except OSError:
        raise KeySetupError("Windows couldn’t save this key. Check your app data folder.") from None
    finally:
        temporary.unlink(missing_ok=True)
