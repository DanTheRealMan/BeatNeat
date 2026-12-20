"""Controls for the optional Mood add-on, Review queue and playlist ranges."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from PySide6.QtWidgets import QFormLayout, QLineEdit, QPushButton, QWidget

from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available
from beatneat.ui import review_messages as words
from beatneat.ui.addon_setup import open_addon_setup
from beatneat.ui.wrapping_check_box import WrappingCheckBox

if TYPE_CHECKING:
    from beatneat.config import UserSettings


PLAYLIST_RANGES_LABEL = "Use low-confidence Mood scores in playlists"


class _MoodValues(TypedDict):
    mood_review_low_confidence: bool
    mood_playlist_include_low_confidence: bool
    mood_model_directory: str


class MoodSettingsGroup:
    def __init__(self, settings: UserSettings) -> None:
        self.low_confidence = WrappingCheckBox("Show the low-confidence mood queue")
        self.low_confidence.setObjectName("moodReviewLowConfidence")
        self.low_confidence.setAccessibleName("Show the low-confidence mood queue")
        # 0.8.58: the row's name is the setting's (its info button sits after it); the box says
        # what turning it on does.
        self.playlist_low_confidence = WrappingCheckBox("Include scores below 80% confidence")
        self.playlist_low_confidence.setObjectName("moodPlaylistIncludeLowConfidence")
        self.playlist_low_confidence.setAccessibleName(PLAYLIST_RANGES_LABEL)
        self.folder = QLineEdit()
        self.folder.setObjectName("moodModelDirectory")
        self.folder.setAccessibleName(words.SETTINGS_FIELD_MOOD_MODEL_DIRECTORY())
        self.folder.setMaxLength(4096)
        self.folder.setClearButtonEnabled(True)
        self._addon_available = mood_addon_available()
        self.folder.setEnabled(self._addon_available)
        self.folder.setPlaceholderText(
            "Use the installed CLAP model" if self._addon_available else ADDON_REQUIRED
        )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(words.SETTINGS_FIELD_MOOD_REVIEW_LOW_CONFIDENCE(), self.low_confidence)
        form.addRow(PLAYLIST_RANGES_LABEL, self.playlist_low_confidence)
        form.addRow(words.SETTINGS_FIELD_MOOD_MODEL_DIRECTORY(), self.folder)
        if not self._addon_available:
            action = QPushButton(words.AUDIO_TEMPO_ADDONS())
            action.setAccessibleName("Add or remove add-ons")
            action.setMinimumHeight(24)
            action.clicked.connect(open_addon_setup)
            form.addRow(action)

    def set_values(self, settings: UserSettings) -> None:
        self.low_confidence.setChecked(settings.mood_review_low_confidence)
        self.playlist_low_confidence.setChecked(settings.mood_playlist_include_low_confidence)
        self.folder.setText(settings.mood_model_directory)

    def values(self) -> _MoodValues:
        return {
            "mood_review_low_confidence": self.low_confidence.isChecked(),
            "mood_playlist_include_low_confidence": self.playlist_low_confidence.isChecked(),
            "mood_model_directory": self.folder.text().strip(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "mood_review_low_confidence": self.low_confidence,
            "mood_playlist_include_low_confidence": self.playlist_low_confidence,
            "mood_model_directory": self.folder,
        }
