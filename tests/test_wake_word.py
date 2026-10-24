import hashlib
import zipfile

import pytest

from spooky.voice.wake_word_model import (
    WAKE_WORD_MODEL_NAME,
    WakeWordModelError,
    install_wake_word_model_zip,
    looks_like_vosk_model,
)
from spooky.voice.wake_word_spotter import contains_wake_phrase, text_from_wake_phrase

# What the offline recognizer wrote for recorded voices (two Windows voices).
RECOGNIZED_WITH_THE_WAKE_PHRASE = [
    "hey spooky",
    "hey spooking",
    "hey spooky what time is it",
    "hey spooky where is the clock",
    "okay so hey spooky explain this graph",
    "hi spooky",
    "a spooky where is the settings button",
    # Said over Spooky through speakers, with "hey" blurred.
    "he a spooky where is the settings button on this page",
    "he spooky where is the settings button",
]
RECOGNIZED_NEAR_MISSES = [
    "it's a little spooky outside tonight",
    "hey stupid stop that",
    "happy spooky season every one",
    "hey spoon me some soup",
    "they spoke to me yesterday",
    "hey susie how are you doing",
    "the movie was spooky and fun",
    "hey buddy pass the salt",
    "what a spooky coincidence",
    "hey it's pretty cool",
    "hey there how is your day",
    "scooby doo where are you",
    "he's a spooky guy",
    "a very spooky night",
    "he said a spooky thing",
    "the spooky house is down the road",
]


@pytest.mark.parametrize("recognized_text", RECOGNIZED_WITH_THE_WAKE_PHRASE)
def test_the_wake_phrase_is_heard(recognized_text):
    assert contains_wake_phrase(recognized_text)


@pytest.mark.parametrize("recognized_text", RECOGNIZED_NEAR_MISSES)
def test_near_misses_are_not_the_wake_phrase(recognized_text):
    assert not contains_wake_phrase(recognized_text)


def test_words_before_the_wake_phrase_are_dropped_from_the_question():
    assert text_from_wake_phrase("and then the weather. Hey Spooky, where is the clock?") == "Hey Spooky, where is the clock?"
    assert text_from_wake_phrase("Hey, Spooky. Explain this.") == "Hey, Spooky. Explain this."
    assert text_from_wake_phrase("hey spooky stop. hey spooky what is this") == "hey spooky what is this"
    assert text_from_wake_phrase("Where is the clock?") == "Where is the clock?"


# MARK: Installing the downloaded model


def make_model_zip(zip_path, extra_member_names=()):
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr(f"{WAKE_WORD_MODEL_NAME}/am/final.mdl", b"acoustic model")
        archive.writestr(f"{WAKE_WORD_MODEL_NAME}/conf/model.conf", b"--sample-frequency=16000")
        for member_name in extra_member_names:
            archive.writestr(member_name, b"x")
    return hashlib.sha256(zip_path.read_bytes()).hexdigest()


def test_a_good_zip_is_unpacked_into_place(tmp_path):
    zip_path = tmp_path / "model.zip"
    expected_sha256 = make_model_zip(zip_path)
    models_directory = tmp_path / "models"
    models_directory.mkdir()
    installed = install_wake_word_model_zip(zip_path, models_directory, expected_sha256)
    assert installed == models_directory / WAKE_WORD_MODEL_NAME and looks_like_vosk_model(installed)
    # Nothing half-unpacked is left behind.
    assert [path.name for path in models_directory.iterdir()] == [WAKE_WORD_MODEL_NAME]


def test_a_zip_with_the_wrong_fingerprint_is_refused(tmp_path):
    zip_path = tmp_path / "model.zip"
    make_model_zip(zip_path)
    models_directory = tmp_path / "models"
    models_directory.mkdir()
    with pytest.raises(WakeWordModelError):
        install_wake_word_model_zip(zip_path, models_directory, "0" * 64)
    assert list(models_directory.iterdir()) == []


def test_a_zip_reaching_outside_its_folder_is_refused(tmp_path):
    zip_path = tmp_path / "model.zip"
    expected_sha256 = make_model_zip(zip_path, extra_member_names=["../escaped.txt"])
    models_directory = tmp_path / "models"
    models_directory.mkdir()
    with pytest.raises(WakeWordModelError):
        install_wake_word_model_zip(zip_path, models_directory, expected_sha256)
    assert not (tmp_path / "escaped.txt").exists()
    assert list(models_directory.iterdir()) == []
