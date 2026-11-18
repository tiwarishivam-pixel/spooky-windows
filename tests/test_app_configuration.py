import json
import os
import sys

import pytest

from spooky.core import app_configuration
from spooky.core.app_configuration import PROJECT_ROOT_DIRECTORY


def test_installed_build_uses_baked_settings_and_never_a_env_file(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=key-that-must-not-load\n", "utf-8")
    (tmp_path / "build_settings.json").write_text(
        json.dumps({"SPOOKY_WORKER_URL": "https://worker.example", "SPOOKY_FEEDBACK_URL": "https://baked.example"}),
        "utf-8",
    )
    monkeypatch.setattr(app_configuration, "PROJECT_ROOT_DIRECTORY", tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    for setting_name in ("ANTHROPIC_API_KEY", "SPOOKY_WORKER_URL"):
        monkeypatch.delenv(setting_name, raising=False)
    # A real environment variable still wins over the baked value.
    monkeypatch.setenv("SPOOKY_FEEDBACK_URL", "https://from-environment.example")

    app_configuration.load_settings_into_environment()

    assert os.environ["SPOOKY_WORKER_URL"] == "https://worker.example"
    assert os.environ["SPOOKY_FEEDBACK_URL"] == "https://from-environment.example"
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_project_root_is_the_folder_that_holds_env_example():
    # .env is loaded from PROJECT_ROOT_DIRECTORY, so it must be the repo root,
    # the same folder as .env.example, not the spooky package folder.
    assert (PROJECT_ROOT_DIRECTORY / ".env.example").is_file()
    assert (PROJECT_ROOT_DIRECTORY / "pyproject.toml").is_file()


@pytest.mark.parametrize("support_email", ["help@example.com", "support+spooky@example.co.uk"])
def test_installed_build_reads_valid_support_email(tmp_path, monkeypatch, support_email):
    (tmp_path / "build_settings.json").write_text(
        json.dumps({"SPOOKY_WORKER_URL": "https://worker.example", "SPOOKY_SUPPORT_EMAIL": support_email}),
        "utf-8",
    )
    monkeypatch.setattr(app_configuration, "PROJECT_ROOT_DIRECTORY", tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("SPOOKY_WORKER_URL", raising=False)
    monkeypatch.delenv("SPOOKY_SUPPORT_EMAIL", raising=False)

    configuration = app_configuration.load_app_configuration()

    assert configuration.support_email == support_email


def test_installed_build_rejects_invalid_support_email(tmp_path, monkeypatch):
    (tmp_path / "build_settings.json").write_text(
        json.dumps({"SPOOKY_WORKER_URL": "https://worker.example", "SPOOKY_SUPPORT_EMAIL": "not an email"}),
        "utf-8",
    )
    monkeypatch.setattr(app_configuration, "PROJECT_ROOT_DIRECTORY", tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("SPOOKY_WORKER_URL", raising=False)
    monkeypatch.delenv("SPOOKY_SUPPORT_EMAIL", raising=False)

    with pytest.raises(app_configuration.ConfigurationError, match="SPOOKY_SUPPORT_EMAIL"):
        app_configuration.load_app_configuration()
