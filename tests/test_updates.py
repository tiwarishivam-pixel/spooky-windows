import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tomllib

import httpx
import pytest

from spooky import __version__
from spooky.core import updates
from spooky.core.app_configuration import UserPreferences
from spooky.ui import update_controller
from spooky.ui.buddy_overlay_window import CompanionVoiceState


def test_app_version_matches_installer():
    assert tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"] == __version__
    assert updates.version_tuple("0.10.1") > updates.version_tuple("0.2.8")


@pytest.mark.parametrize("version", ["0.2", "v0.2.0", "0.2.3-rc", "03.1.2", "1.2.3/../", "1.2.3\n"])
def test_accepts_only_stable_versions(version):
    with pytest.raises(ValueError):
        updates.version_tuple(version)


def test_invalid_signature_is_rejected():
    manifest = dict(version="0.1.4", size=10, sha256="1" * 64,
                    signature=base64.b64encode(bytes(64)).decode())
    with pytest.raises(ValueError, match="signature mismatch"):
        updates.read_release(json.dumps(manifest).encode())


@pytest.mark.parametrize("url", ["http://github.com", "https://github.com.attacker.com", "https://github.com:1234"])
def test_redirect_must_stay_on_https_release_hosts(url):
    with pytest.raises(ValueError):
        updates._check_origin(httpx.Request("GET", url))


@pytest.mark.parametrize("payload", [b"wrong", b"rea", b"really too long"])
def test_reject_incomplete_or_substituted_installer(tmp_path, payload):
    release = updates.Release("0.1.4", 5, hashlib.sha256(b"real!").hexdigest())
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=httpx.ByteStream(payload)))) as client:
        with pytest.raises(ValueError):
            updates.stage_release(client, release, tmp_path)
    assert not list(tmp_path.iterdir())


def test_release_to_install_including_cache_and_recheck(tmp_path, monkeypatch):
    contents = b"mock installer"
    digest = hashlib.sha256(contents).hexdigest()
    requests = []
    version = "99.1.0"

    def respond(request):
        requests.append(str(request.url))
        if str(request.url) == updates.FEED:
            data = json.dumps(dict(version=version, size=len(contents), sha256=digest, signature="AA==")).encode()
        else:
            assert str(request.url) == updates.RELEASES + "/download/v99.1.0/SpookySetup.exe"
            data = contents
        return httpx.Response(200, stream=httpx.ByteStream(data))

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **args: real_client(transport=httpx.MockTransport(respond), **args))
    signatures = []
    monkeypatch.setattr(updates, "verify_signature", lambda message, signature: signatures.append(message))
    release, path = updates.check_for_update(tmp_path)
    assert signatures == [f"SpookySetup.exe\n{version}\n{len(contents)}\n{digest}".encode()]
    assert path.read_bytes() == contents
    assert updates.check_for_update(tmp_path) == (release, path)
    assert len(requests) == 3
    monkeypatch.setattr(updates, "installed_copy", lambda: True)
    launches = []
    monkeypatch.setattr(updates.subprocess, "Popen", lambda args, **kwargs: launches.append(args))
    updates.launch_update(release, path)
    assert launches[0][0] == str(path) and "/NORESTART" in launches[0]
    assert any(arg.startswith("/SPOOKYUPDATE=") for arg in launches[0])
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        updates.launch_update(release, path)
    version = "0.1.0"
    assert updates.check_for_update(tmp_path) is None
    assert requests[-1] == updates.FEED and len(requests) == 4
    assert len(launches) == 1


def test_auto_setting_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr("spooky.core.app_configuration.APP_DATA_DIRECTORY", tmp_path)
    preferences = UserPreferences()
    assert preferences.automatic_updates
    preferences.automatic_updates = False
    assert not UserPreferences().automatic_updates


def test_idle_guard(monkeypatch):
    hidden = SimpleNamespace(isVisible=lambda: False, busy_message="")
    manager = SimpleNamespace(voice_state=CompanionVoiceState.IDLE, is_push_to_talk_held=False,
        microphone_check=None, active_transcription_session=None, current_response_cancellation_event=None,
        pending_pointing_refinement_count=0, question_composer=hidden, tour_card=hidden,
        elevenlabs_tts_client=SimpleNamespace(is_playing=False), walkthrough_controller=SimpleNamespace(is_active=False),
        buddy_overlay_window=SimpleNamespace(is_busy_navigating=False),
        action_center=SimpleNamespace(running_jobs=[], is_driving=False, permission_card=None))
    monkeypatch.setattr(update_controller, "QApplication", SimpleNamespace(activeModalWidget=lambda: None,
                                                                         activePopupWidget=lambda: None))
    assert not update_controller.busy(manager, hidden)
    for owner, field, value in [
        (hidden, "busy_message", "Downloading speech"), (manager, "voice_state", CompanionVoiceState.LISTENING),
        (manager.action_center, "is_driving", True), (manager.action_center, "running_jobs", [1]),
        (manager.action_center, "permission_card", object()), (manager.walkthrough_controller, "is_active", True),
        (manager.elevenlabs_tts_client, "is_playing", True), (manager, "active_transcription_session", object()),
    ]:
        original = getattr(owner, field)
        setattr(owner, field, value)
        assert update_controller.busy(manager, hidden)
        setattr(owner, field, original)
