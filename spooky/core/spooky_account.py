"""
The user's Spooky account in proxy mode: signing in with an emailed 6-digit
code, the session token kept on this PC, and the plan and questions left
this month. Every request to the worker carries the token (see
worker_request_headers), so the worker knows whose credits to use.

Direct mode (developer keys in .env) has no account: nothing here is used.

The session token works like a password for the account, so it is stored
encrypted for the current Windows user (DPAPI) in account.json, together
with the worker URL it came from. A token is only ever sent back to that
same worker.

The network calls here block; the panel runs them on a background thread.
"""

import base64
import dataclasses
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from spooky.core.app_configuration import APP_DATA_DIRECTORY, AppConfiguration
from spooky.core.windows_data_protection import (
    protect_for_current_windows_user,
    unprotect_for_current_windows_user,
)

logger = logging.getLogger(__name__)

ACCOUNT_FILE_NAME = "account.json"

# The worker's error types (worker/src/worker-responses.ts).
WORKER_ERROR_SIGN_IN_REQUIRED = "spooky_sign_in_required"
WORKER_ERROR_OUT_OF_QUESTIONS = "spooky_out_of_questions"
WORKER_ERROR_RATE_LIMITED = "spooky_rate_limited"


class SpookyAccountError(Exception):
    """A problem the worker explained. str(error) is written to be shown to the user."""


class SignInRequiredError(SpookyAccountError):
    pass


class OutOfQuestionsError(SpookyAccountError):
    pass


class WorkerRateLimitedError(SpookyAccountError):
    pass


def account_error_from_worker_response(status_code: int, response_body) -> SpookyAccountError | None:
    """Turns the worker's own errors into exceptions; other errors (Claude's, for example) give None."""
    if not isinstance(response_body, dict) or not isinstance(response_body.get("error"), dict):
        return None
    error_type = response_body["error"].get("type")
    message = str(response_body["error"].get("message") or "")
    if status_code == 401 and error_type == WORKER_ERROR_SIGN_IN_REQUIRED:
        return SignInRequiredError(message)
    if status_code == 402 and error_type == WORKER_ERROR_OUT_OF_QUESTIONS:
        return OutOfQuestionsError(message)
    if status_code == 429 and error_type == WORKER_ERROR_RATE_LIMITED:
        return WorkerRateLimitedError(message)
    if isinstance(error_type, str) and error_type.startswith("spooky_"):
        return SpookyAccountError(message)
    return None


def read_response_body(response: httpx.Response):
    try:
        return response.json()
    except ValueError:
        return response.text


@dataclass(frozen=True)
class AccountStatus:
    email: str
    plan: str
    questions_used_this_month: int
    # None on Pro, which has no monthly limit.
    questions_per_month: int | None
    questions_left_this_month: int | None
    # ISO date, e.g. "2026-11-01T00:00:00.000Z".
    usage_resets_at: str
    # False when the worker has no Stripe keys yet.
    can_upgrade: bool = True
    question_credits_left_today: int = 0
    question_credits_per_day: int = 0
    task_credits_left: int = 0
    task_credits_per_month: int = 0
    task_credits_left_today: int = 0
    task_credits_per_day: int = 0
    renewal_at: str | None = None
    subscription_status: str | None = None
    cancel_at_period_end: bool = False

    @property
    def is_pro(self) -> bool:
        return self.plan == "pro"

    @property
    def is_out_of_questions(self) -> bool:
        return not self.is_pro and self.questions_left_this_month == 0

    @classmethod
    def from_worker_json(cls, account_json: dict, can_upgrade: bool = True) -> "AccountStatus":
        return cls(
            email=account_json["email"],
            plan=account_json["plan"],
            questions_used_this_month=account_json["questions_used_this_month"],
            questions_per_month=account_json["questions_per_month"],
            questions_left_this_month=account_json["questions_left_this_month"],
            usage_resets_at=account_json["usage_resets_at"],
            can_upgrade=can_upgrade,
            question_credits_left_today=account_json.get("question_credits_left_today", 0),
            question_credits_per_day=account_json.get("question_credits_per_day", 0),
            task_credits_left=account_json.get("task_credits_left", 0),
            task_credits_per_month=account_json.get("task_credits_per_month", 0),
            task_credits_left_today=account_json.get("task_credits_left_today", 0),
            task_credits_per_day=account_json.get("task_credits_per_day", 0),
            renewal_at=account_json.get("renewal_at"),
            subscription_status=account_json.get("subscription_status"),
            cancel_at_period_end=account_json.get("cancel_at_period_end", False),
        )


def build_worker_request_headers(app_configuration: AppConfiguration, spooky_account: "SpookyAccount | None") -> dict:
    """Headers for a request to the worker: the optional app secret and, once signed in, the session token."""
    if spooky_account is not None:
        return spooky_account.worker_request_headers()
    request_headers = {}
    if app_configuration.worker_app_secret:
        request_headers["x-spooky-app-secret"] = app_configuration.worker_app_secret
    return request_headers


class SpookyAccount:
    def __init__(
        self,
        app_configuration: AppConfiguration,
        account_file_path: Path | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.app_configuration = app_configuration
        self.account_file_path = account_file_path or APP_DATA_DIRECTORY / ACCOUNT_FILE_NAME
        self.http_client = http_client or httpx.Client(timeout=20)
        # Read by request threads, written by the panel's background calls.
        self.state_lock = threading.Lock()
        self.session_token: str | None = None
        self.signed_in_email: str | None = None
        self.account_status: AccountStatus | None = None
        self.change_listeners: list[Callable[[], None]] = []
        if app_configuration.is_using_worker_proxy:
            self._load_saved_session()

    # MARK: - State

    @property
    def is_required(self) -> bool:
        """Only proxy mode has accounts; direct mode uses the developer's own keys."""
        return self.app_configuration.is_using_worker_proxy

    @property
    def is_signed_in(self) -> bool:
        return self.session_token is not None

    def worker_request_headers(self) -> dict:
        request_headers = {}
        if self.app_configuration.worker_app_secret:
            request_headers["x-spooky-app-secret"] = self.app_configuration.worker_app_secret
        session_token = self.session_token
        if session_token:
            request_headers["authorization"] = f"Bearer {session_token}"
        return request_headers

    def add_change_listener(self, listener: Callable[[], None]) -> None:
        """The listener runs on whichever thread changed the account."""
        self.change_listeners.append(listener)

    def _notify_change_listeners(self) -> None:
        for listener in self.change_listeners:
            try:
                listener()
            except Exception:
                logger.exception("Account change listener failed")

    def handle_worker_error(self, account_error: SpookyAccountError) -> None:
        """Called by the API clients when the worker refused a request because of the account."""
        if isinstance(account_error, SignInRequiredError):
            logger.info("The worker no longer accepts this session; signing out")
            self._forget_session()
        elif isinstance(account_error, OutOfQuestionsError):
            with self.state_lock:
                if self.account_status is not None and not self.account_status.is_pro:
                    self.account_status = dataclasses.replace(
                        self.account_status,
                        questions_used_this_month=self.account_status.questions_per_month or 0,
                        questions_left_this_month=0,
                    )
            self._notify_change_listeners()

    # MARK: - Worker calls (blocking)

    def request_sign_in_code(self, email: str) -> None:
        self._call_worker("POST", "/auth/start", {"email": email.strip()})

    def verify_sign_in_code(self, email: str, code: str) -> AccountStatus:
        response_body = self._call_worker(
            "POST", "/auth/verify", {"email": email.strip(), "code": code.strip(), "device_label": "Spooky for Windows"}
        )
        account_status = AccountStatus.from_worker_json(response_body["account"])
        with self.state_lock:
            self.session_token = response_body["session_token"]
            self.signed_in_email = account_status.email
            self.account_status = account_status
        self._save_session()
        logger.info("Signed in (%s plan)", account_status.plan)
        self._notify_change_listeners()
        return account_status

    def refresh_status(self) -> AccountStatus | None:
        if not self.is_signed_in:
            return None
        response_body = self._call_worker("GET", "/account")
        account_status = AccountStatus.from_worker_json(
            response_body["account"], can_upgrade=bool(response_body.get("can_upgrade", True))
        )
        with self.state_lock:
            self.account_status = account_status
        self._notify_change_listeners()
        return account_status

    def create_checkout_url(self) -> str:
        return self._call_worker("POST", "/billing/checkout")["url"]

    def create_billing_portal_url(self) -> str:
        return self._call_worker("POST", "/billing/portal")["url"]

    def report_task_status(self, task_id: str, status: str) -> None:
        self._call_worker("POST", "/tasks/status", {"task_id": task_id, "status": status})

    def list_sessions(self) -> list[dict]:
        return self._call_worker("GET", "/account/sessions").get("sessions", [])

    def revoke_session(self, session_id: str) -> bool:
        return bool(self._call_worker("POST", "/account/sessions/revoke", {"session_id": session_id}).get("revoked"))

    def revoke_other_sessions(self) -> int:
        return int(self._call_worker("POST", "/account/sessions/revoke-others", {}).get("revoked_count", 0))

    def delete_account(self) -> dict:
        result = self._call_worker("POST", "/account/delete", {})
        self._forget_session()
        logger.info("Account deleted")
        return result

    def sign_out(self) -> None:
        logger.info("Signed out")
        with self.state_lock:
            token = self.session_token
        if token:
            # Revoke remotely without holding the tray UI open for a network round trip.
            threading.Thread(target=self._revoke_server_session, args=(token,), daemon=True).start()
        self._forget_session()

    def _revoke_server_session(self, token: str) -> None:
        request_headers = {}
        if self.app_configuration.worker_app_secret:
            request_headers["x-spooky-app-secret"] = self.app_configuration.worker_app_secret
        request_headers["authorization"] = f"Bearer {token}"
        try:
            self.http_client.post(f"{self.app_configuration.worker_base_url}/auth/revoke", headers=request_headers)
        except httpx.HTTPError as error:
            logger.info("Could not revoke the signed-out session remotely: %s", type(error).__name__)

    def _call_worker(self, method: str, path: str, json_body: dict | None = None) -> dict:
        try:
            response = self.http_client.request(
                method,
                f"{self.app_configuration.worker_base_url}{path}",
                headers=self.worker_request_headers(),
                json=json_body,
            )
        except httpx.HTTPError as error:
            raise SpookyAccountError("Couldn't reach Spooky's server. Check your internet connection.") from error

        response_body = read_response_body(response)
        if response.status_code >= 300:
            account_error = account_error_from_worker_response(response.status_code, response_body)
            if account_error is None:
                logger.warning("Worker %s %s failed (HTTP %d)", method, path, response.status_code)
                raise SpookyAccountError(f"Spooky's server had a problem (HTTP {response.status_code}). Try again.")
            self.handle_worker_error(account_error)
            raise account_error
        return response_body

    # MARK: - Saved session

    def _save_session(self) -> None:
        with self.state_lock:
            session_token, signed_in_email = self.session_token, self.signed_in_email
        if session_token is None:
            return
        try:
            self.account_file_path.parent.mkdir(parents=True, exist_ok=True)
            protected_token = protect_for_current_windows_user(session_token.encode("utf-8"))
            self.account_file_path.write_text(
                json.dumps(
                    {
                        "workerUrl": self.app_configuration.worker_base_url,
                        "email": signed_in_email,
                        "protectedSessionToken": base64.b64encode(protected_token).decode("ascii"),
                    },
                    indent=2,
                ),
                "utf-8",
            )
        except OSError as error:
            # Still signed in for this run; the user signs in again next launch.
            logger.warning("Could not save the session (%s)", type(error).__name__)

    def _load_saved_session(self) -> None:
        try:
            saved_account = json.loads(self.account_file_path.read_text("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as error:
            logger.warning("Could not read the saved session (%s)", type(error).__name__)
            return
        if saved_account.get("workerUrl") != self.app_configuration.worker_base_url:
            # Signed in on another worker (a local test one, say): its token means nothing here.
            logger.info("Saved session is for another worker; sign in again")
            return
        try:
            protected_token = base64.b64decode(saved_account["protectedSessionToken"])
            self.session_token = unprotect_for_current_windows_user(protected_token).decode("utf-8")
        except (KeyError, ValueError, OSError) as error:
            logger.warning("Saved session can't be read on this PC (%s)", type(error).__name__)
            return
        self.signed_in_email = saved_account.get("email")

    def _forget_session(self) -> None:
        with self.state_lock:
            self.session_token = None
            self.signed_in_email = None
            self.account_status = None
        try:
            self.account_file_path.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Could not delete the saved session (%s)", type(error).__name__)
        self._notify_change_listeners()
