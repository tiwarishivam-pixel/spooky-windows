"""Guard the public source tree without reading developer secrets or inspecting history."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PRIVATE_NAMES = {
    ".env", "release.env", ".dev.vars", "artifact-signing-metadata.json",
    "anthropic.key", "preferences.json", "build_settings.json",
}
PRIVATE_DIRECTORIES = {".spooky-signing", ".vercel", ".wrangler", ".venv", "node_modules"}
PRIVATE_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".log", ".dmp", ".db", ".sqlite", ".sqlite3"}


def is_local_file(path):
    parts = path.lower().split("/")
    name = parts[-1]
    if parts[0] in {"build", "dist", "models"} or PRIVATE_DIRECTORIES.intersection(parts):
        return True
    if name in {".env.example", ".dev.vars.example"}:
        return False
    return (
        name in PRIVATE_NAMES
        or name.startswith((".env.", ".dev.vars."))
        or Path(name).suffix in PRIVATE_SUFFIXES
    )


def test_no_local_settings_or_signing_files_in_git():
    if not (ROOT / ".git").exists() or not shutil.which("git"):
        pytest.skip("The Git index is unavailable in a source archive")
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8")
    assert not [path for path in tracked.split("\0") if path and is_local_file(path)]


def test_public_examples_and_private_paths_are_distinct():
    assert not is_local_file(".env.example")
    assert not is_local_file("release.env.example")
    assert not is_local_file("artifact-signing-metadata.example.json")
    assert is_local_file("website/.env.production")
    assert is_local_file(".spooky-signing/update.key")
    assert is_local_file("dist/SpookySetup.exe")


def test_documentation_links_resolve():
    documents = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"),
                 *(ROOT / ".github").rglob("*.md"), ROOT / "website" / "README.md"]
    missing = []
    for document in documents:
        for target in re.findall(r"\]\(([^)\s]+)\)", document.read_text(encoding="utf-8")):
            if target.startswith(("https://", "http://", "mailto:", "#")):
                continue
            relative = target.partition("#")[0]
            destination = (document.parent / relative).resolve()
            if not destination.is_relative_to(ROOT) or not destination.exists():
                missing.append((str(document.relative_to(ROOT)), target))
    assert not missing
