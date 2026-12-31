"""Settings > Audio and formats > Song starts and ends: what Trim song starts and ends looks for."""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QDoubleSpinBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.exact_values import show_number
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final = {
    "audio_trim_silence_seconds": ("Shortest silence to report", "audioTrimSilenceSecondsSpinBox"),
    "audio_trim_keep_seconds": ("Silence kept at a cut", "audioTrimKeepSecondsSpinBox"),
    "audio_trim_silence_level_db": ("Loudest background noise", "audioTrimSilenceLevelSpinBox"),
}


class AudioTrimSettingsGroup:
    """Build, load and read the three rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.silence = QDoubleSpinBox()
        self.silence.setRange(1.0, 60.0)
        self.silence.setSingleStep(0.5)
        self.keep = QDoubleSpinBox()
        self.keep.setRange(0.0, 5.0)
        self.keep.setSingleStep(0.1)
        for box in (self.silence, self.keep):
            box.setDecimals(1)
            box.setSuffix(" s")
        self.level = QSpinBox()
        self.level.setRange(-80, -40)
        self.level.setSuffix(" dB")
        for name, widget in self.field_widgets().items():
            label, object_name = ROWS[name]
            widget.setObjectName(object_name)
            widget.setAccessibleName(label)
            set_search_terms(
                widget, "trim", "silence", "start", "end", "lead-in", "radio", "gap", "cut"
            )
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for name, widget in self.field_widgets().items():
            form.addRow(ROWS[name][0], widget)

    def set_values(self, settings: UserSettings) -> None:
        show_number(self.silence, settings.audio_trim_silence_seconds)
        show_number(self.keep, settings.audio_trim_keep_seconds)
        self.level.setValue(settings.audio_trim_silence_level_db)

    def values(self) -> dict[str, Any]:
        return {
            "audio_trim_silence_seconds": self.silence.value(),
            "audio_trim_keep_seconds": self.keep.value(),
            "audio_trim_silence_level_db": self.level.value(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "audio_trim_silence_seconds": self.silence,
            "audio_trim_keep_seconds": self.keep,
            "audio_trim_silence_level_db": self.level,
        }
