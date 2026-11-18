"""Encrypted, local-only checkpoints for work that can be resumed after a restart.

Task prompts and computer screenshots can be sensitive. Checkpoints are DPAPI protected
for the current Windows user and are never sent to the Worker or included in its logs.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from spooky.core.windows_data_protection import protect_for_current_windows_user, unprotect_for_current_windows_user

logger = logging.getLogger(__name__)
CHECKPOINT_PREFIX = b"SPOOKY-TASK-1\n"
TASK_KINDS = {"computer_use", "background_agent"}


@dataclass(frozen=True)
class TaskCheckpoint:
    checkpoint_id: str
    task_kind: str
    title: str
    task: str
    messages: list[dict[str, Any]]
    steps_used: int
    updated_at: int


def _json_safe(value: Any) -> Any:
    """Turn SDK content blocks into the plain JSON form accepted by the Messages API."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list | tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items() if item is not None}
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _json_safe(model_dump(exclude_none=True))
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return _json_safe(to_dict())
    raise TypeError(f"Unsupported task checkpoint value: {type(value).__name__}")


class TaskRecoveryStore:
    """Atomic DPAPI-protected checkpoints in the user's local app-data directory."""

    def __init__(
        self,
        folder: Path,
        *,
        protect: Callable[[bytes], bytes] = protect_for_current_windows_user,
        unprotect: Callable[[bytes], bytes] = unprotect_for_current_windows_user,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.folder = folder
        self._protect = protect
        self._unprotect = unprotect
        self._clock = clock
        self._lock = threading.RLock()
        self._generation = 0
        self._enabled = True

    def begin_task(self) -> int:
        """Capture a write generation; account deletion invalidates active workers."""
        with self._lock:
            self._enabled = True
            return self._generation

    def save(
        self,
        task_kind: str,
        title: str,
        task: str,
        messages: list[dict[str, Any]],
        steps_used: int,
        checkpoint_id: str | None = None,
        generation: int | None = None,
    ) -> str | None:
        if task_kind not in TASK_KINDS:
            raise ValueError("Unsupported resumable task kind")
        identity = checkpoint_id or str(uuid.uuid4())
        uuid.UUID(identity)
        record = {
            "version": 1,
            "checkpoint_id": identity,
            "task_kind": task_kind,
            "title": str(title)[:160],
            "task": str(task)[:20_000],
            "messages": _json_safe(messages),
            "steps_used": max(0, int(steps_used)),
            "updated_at": int(self._clock()),
        }
        plaintext = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        encrypted = CHECKPOINT_PREFIX + self._protect(plaintext)
        with self._lock:
            expected_generation = self._generation if generation is None else generation
            if not self._enabled or expected_generation != self._generation:
                return None
            self.folder.mkdir(parents=True, exist_ok=True)
            target = self.folder / f"{identity}.task"
            temporary = target.with_suffix(".task.tmp")
            try:
                with temporary.open("wb") as checkpoint_file:
                    checkpoint_file.write(encrypted)
                    checkpoint_file.flush()
                    os.fsync(checkpoint_file.fileno())
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
            return identity

    def load(self, checkpoint_id: str) -> TaskCheckpoint | None:
        try:
            uuid.UUID(checkpoint_id)
        except (ValueError, TypeError, AttributeError):
            return None
        path = self.folder / f"{checkpoint_id}.task"
        try:
            stored = path.read_bytes()
            if not stored.startswith(CHECKPOINT_PREFIX):
                raise ValueError("Unknown checkpoint format")
            record = json.loads(self._unprotect(stored[len(CHECKPOINT_PREFIX):]).decode("utf-8"))
            if record.get("version") != 1 or record.get("checkpoint_id") != checkpoint_id:
                raise ValueError("Invalid checkpoint")
            if record.get("task_kind") not in TASK_KINDS or not isinstance(record.get("messages"), list):
                raise ValueError("Invalid checkpoint content")
            return TaskCheckpoint(
                checkpoint_id=checkpoint_id,
                task_kind=record["task_kind"],
                title=str(record.get("title", "Spooky task")),
                task=str(record.get("task", "")),
                messages=record["messages"],
                steps_used=max(0, int(record.get("steps_used", 0))),
                updated_at=int(record.get("updated_at", 0)),
            )
        except FileNotFoundError:
            return None
        except Exception as error:
            logger.warning("Could not read a saved task checkpoint (%s)", type(error).__name__)
            return None

    def list(self) -> list[TaskCheckpoint]:
        if not self.folder.exists():
            return []
        checkpoints = []
        for path in self.folder.glob("*.task"):
            checkpoint = self.load(path.stem)
            if checkpoint is not None:
                checkpoints.append(checkpoint)
        return sorted(checkpoints, key=lambda checkpoint: checkpoint.updated_at, reverse=True)

    def delete(self, checkpoint_id: str) -> None:
        try:
            uuid.UUID(checkpoint_id)
        except (ValueError, TypeError, AttributeError):
            return
        try:
            (self.folder / f"{checkpoint_id}.task").unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Could not remove a saved task checkpoint (%s)", type(error).__name__)

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._enabled = False
            # Corrupt or foreign-user files are removed too during account deletion.
            if self.folder.exists():
                for path in self.folder.glob("*.task"):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError as error:
                        logger.warning("Could not remove a task checkpoint (%s)", type(error).__name__)
