"""
Onboarding music, played under the welcome. Port of the music part of CompanionManager.swift.
"""

import logging

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

logger = logging.getLogger(__name__)

ONBOARDING_MUSIC_VOLUME = 0.3
ONBOARDING_MUSIC_FADE_START_MILLISECONDS = 90_000
ONBOARDING_MUSIC_FADE_DURATION_MILLISECONDS = 3_000


class OnboardingMusicPlayer:
    """Plays the optional onboarding track at 30% volume and fades it out after 90 s."""

    def __init__(self, music_file_path: str) -> None:
        self.audio_output = QAudioOutput()
        self.audio_output.setVolume(ONBOARDING_MUSIC_VOLUME)
        self.media_player = QMediaPlayer()
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setSource(QUrl.fromLocalFile(music_file_path))

        self.fade_out_timer = QTimer()
        self.fade_out_timer.setInterval(ONBOARDING_MUSIC_FADE_DURATION_MILLISECONDS // 30)
        self.fade_out_timer.timeout.connect(self._step_fade_out)
        self.volume_step = ONBOARDING_MUSIC_VOLUME / 30

    def play(self) -> None:
        self.media_player.play()
        QTimer.singleShot(ONBOARDING_MUSIC_FADE_START_MILLISECONDS, self.fade_out_timer.start)

    def stop(self) -> None:
        self.fade_out_timer.stop()
        self.media_player.stop()

    def _step_fade_out(self) -> None:
        next_volume = self.audio_output.volume() - self.volume_step
        if next_volume <= 0:
            self.stop()
            return
        self.audio_output.setVolume(next_volume)
