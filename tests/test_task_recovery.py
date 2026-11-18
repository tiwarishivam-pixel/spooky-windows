from __future__ import annotations

import json
from pathlib import Path

import pytest

from spooky.core.task_recovery import CHECKPOINT_PREFIX, TaskRecoveryStore


def test_checkpoint_round_trip_encrypts_and_restores_messages(tmp_path: Path) -> None:
    secret = b"local prompt and screenshot bytes"
    protected_calls: list[bytes] = []

    def protect(plain: bytes) -> bytes:
        protected_calls.append(plain)
        return bytes(byte ^ 0x5A for byte in plain)

    store = TaskRecoveryStore(
        tmp_path / "recovery",
        protect=protect,
        unprotect=lambda encrypted: bytes(byte ^ 0x5A for byte in encrypted),
        clock=lambda: 1234,
    )
    checkpoint_id = store.save(
        "computer_use", "Rename file", "rename the report", [{"role": "user", "content": ["private", {"image": "base64"}]}], 2
    )

    path = tmp_path / "recovery" / f"{checkpoint_id}.task"
    encoded = path.read_bytes()
    assert encoded.startswith(CHECKPOINT_PREFIX)
    assert b"private" not in encoded and b"base64" not in encoded
    assert protected_calls

    recovered = store.load(checkpoint_id)
    assert recovered is not None
    assert recovered.task_kind == "computer_use"
    assert recovered.title == "Rename file"
    assert recovered.task == "rename the report"
    assert recovered.messages == [{"role": "user", "content": ["private", {"image": "base64"}]}]
    assert recovered.steps_used == 2
    assert recovered.updated_at == 1234


def test_sdk_models_are_serialized_as_plain_api_content(tmp_path: Path) -> None:
    class Block:
        def model_dump(self, exclude_none=False):
            assert exclude_none
            return {"type": "text", "text": "continue", "unused": None}

    store = TaskRecoveryStore(tmp_path, protect=lambda value: value, unprotect=lambda value: value)
    identity = store.save("background_agent", "Research", "find sources", [{"role": "assistant", "content": [Block()]}], 1)
    assert store.load(identity).messages == [{"role": "assistant", "content": [{"type": "text", "text": "continue"}]}]


def test_checkpoint_files_are_atomic_and_listed_by_recent_update(tmp_path: Path) -> None:
    current = [100]
    store = TaskRecoveryStore(tmp_path, protect=lambda value: value, unprotect=lambda value: value, clock=lambda: current[0])
    older = store.save("background_agent", "Older", "task one", [], 1)
    current[0] = 200
    newer = store.save("computer_use", "Newer", "task two", [], 2)

    assert [item.checkpoint_id for item in store.list()] == [newer, older]
    assert not list(tmp_path.glob("*.tmp"))


def test_corrupt_and_invalid_checkpoints_do_not_load(tmp_path: Path) -> None:
    store = TaskRecoveryStore(tmp_path, protect=lambda value: value, unprotect=lambda value: value)
    assert store.load("not-a-uuid") is None
    tmp_path.mkdir(exist_ok=True)
    bad_id = "12345678-1234-5678-1234-567812345678"
    (tmp_path / f"{bad_id}.task").write_bytes(CHECKPOINT_PREFIX + b"not-json")
    assert store.load(bad_id) is None
    with pytest.raises(ValueError):
        store.save("question", "Bad", "task", [], 0)


def test_clear_removes_valid_and_corrupt_checkpoint_files(tmp_path: Path) -> None:
    store = TaskRecoveryStore(tmp_path, protect=lambda value: value, unprotect=lambda value: value)
    identity = store.save("background_agent", "Research", "find sources", [], 0)
    (tmp_path / "not-a-valid-checkpoint.task").write_text(json.dumps({"bad": True}))

    store.clear()

    assert store.list() == []
    assert not list(tmp_path.glob("*.task"))
    assert store.load(identity) is None


def test_account_deletion_invalidates_active_task_writers(tmp_path: Path) -> None:
    store = TaskRecoveryStore(tmp_path, protect=lambda value: value, unprotect=lambda value: value)
    in_flight_generation = store.begin_task()
    identity = store.save("computer_use", "Private", "sensitive task", [], 0, generation=in_flight_generation)
    assert identity is not None

    store.clear()

    stale_write = store.save("computer_use", "Private", "sensitive task", [], 1, identity, generation=in_flight_generation)
    assert stale_write is None
    assert store.load(identity) is None
    new_generation = store.begin_task()
    assert new_generation != in_flight_generation
