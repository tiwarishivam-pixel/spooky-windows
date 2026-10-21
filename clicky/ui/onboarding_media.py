"""
Onboarding video and music. Port of the onboarding video / music parts of
CompanionManager.swift and the AVPlayer view in OverlayWindow.swift.

The video plays in a small click-through window beside the buddy, fades in
(picture and sound), and fades out when it ends.
"""

import ctypes
import logging
import sys

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QVBoxLayout, QWidget

from clicky.ui.buddy_overlay_window import WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE

logger = logging.getLogger(__name__)

ONBOARDING_VIDEO_WIDTH = 330
ONBOARDING_VIDEO_HEIGHT = 186
# The demo (Clicky flies to something on screen) fires this far into the video.
ONBOARDING_DEMO_TRIGGER_MILLISECONDS = 40_000
ONBOARDING_MUSIC_VOLUME = 0.3
ONBOARDING_MUSIC_FADE_START_MILLISECONDS = 90_000
ONBOARDING_MUSIC_FADE_DURATION_MILLISECONDS = 3_000


class OnboardingVideoWindow(QWidget):
    demo_moment_reached = Signal()
    playback_finished = Signal()

    def __init__(self, video_url: str) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(ONBOARDING_VIDEO_WIDTH, ONBOARDING_VIDEO_HEIGHT)

        video_widget = QVideoWidget(self)
        window_layout = QVBoxLayout(self)
        window_layout.setContentsMargins(0, 0, 0, 0)
        window_layout.addWidget(video_widget)

        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(0.0)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(video_widget)
        self.media_player.setSource(QUrl(video_url))
        self.media_player.positionChanged.connect(self._handle_position_changed)
        self.media_player.mediaStatusChanged.connect(self._handle_media_status_changed)
        self.media_player.errorOccurred.connect(self._handle_player_error)

        self.has_fired_demo_moment = False
        self.has_finished = False
        self.target_opacity = 0.0

        # Follows the mouse so the video stays beside the buddy, like the macOS overlay.
        self.follow_and_fade_timer = QTimer(self)
        self.follow_and_fade_timer.setInterval(16)
        self.follow_and_fade_timer.timeout.connect(self._advance_frame)

    def start_playback(self) -> None:
        self.setWindowOpacity(0.0)
        self._move_beside_mouse()
        self.show()
        if sys.platform == "win32":
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE)
        self.media_player.play()
        self.follow_and_fade_timer.start()
        # Fade picture in over about a second, sound over two seconds.
        QTimer.singleShot(200, lambda: setattr(self, "target_opacity", 1.0))

    def fade_out_and_close(self) -> None:
        self.target_opacity = 0.0

    def stop_and_close(self) -> None:
        self.follow_and_fade_timer.stop()
        self.media_player.stop()
        self.close()
        self.deleteLater()

    def _move_beside_mouse(self) -> None:
        mouse_position = QCursor.pos()
        self.move(mouse_position + QPoint(30, 50))

    def _advance_frame(self) -> None:
        self._move_beside_mouse()
        current_opacity = self.windowOpacity()
        if self.target_opacity > current_opacity:
            self.setWindowOpacity(min(1.0, current_opacity + 0.016))
            self.audio_output.setVolume(min(1.0, self.audio_output.volume() + 0.008))
        elif self.target_opacity < current_opacity:
            # Two-second fade out, matching the original.
            self.setWindowOpacity(max(0.0, current_opacity - 0.008))
            self.audio_output.setVolume(max(0.0, self.audio_output.volume() - 0.008))
            if self.windowOpacity() <= 0.0 and self.has_finished:
                self.stop_and_close()
                self.playback_finished.emit()

    def _handle_position_changed(self, position_milliseconds: int) -> None:
        if not self.has_fired_demo_moment and position_milliseconds >= ONBOARDING_DEMO_TRIGGER_MILLISECONDS:
            self.has_fired_demo_moment = True
            self.demo_moment_reached.emit()

    def _handle_media_status_changed(self, media_status) -> None:
        if media_status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._finish()

    def _handle_player_error(self, error, error_text: str) -> None:
        logger.warning("Onboarding video could not play: %s", error_text)
        self._finish()

    def _finish(self) -> None:
        if self.has_finished:
            return
        self.has_finished = True
        self.target_opacity = 0.0
        if self.windowOpacity() <= 0.0:
            self.stop_and_close()
            self.playback_finished.emit()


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
