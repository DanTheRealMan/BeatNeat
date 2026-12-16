"""Settings > Audio and formats > Formats and conversion: measure mood, tempo and key overnight
(0.8.64).

* Measure mood, tempo and key overnight (``overnight_measure``): Off (a new installation's
  default) or every night;
* Overnight: starts at and ends at (``overnight_measure_start``, ``overnight_measure_end``): the
  local window in whole or half hours (02:00 to 06:30 by default);
* Overnight: tempo and key, and mood (``overnight_measure_tempo_key``, ``overnight_measure_mood``):
  what is measured. Mood is available only with the optional mood add-on, and says so.

The rows' info buttons and search text come from their settings-reference rows and their
informationals (``ui/setting_details/overnight_measure.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QWidget

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.wrapping_check_box import WrappingCheckBox

SCHEDULE_ROW: Final = "Measure mood, tempo and key overnight"
START_ROW: Final = "Overnight: starts at"
END_ROW: Final = "Overnight: ends at"
TEMPO_KEY_ROW: Final = "Overnight: tempo and key"
MOOD_ROW: Final = "Overnight: mood"
SCHEDULE_CHOICES: Final = (
    ("Off", "off"),
    ("Every night", "nightly"),
)
TIMES: Final = tuple(f"{hour:02d}:{minute:02d}" for hour in range(24) for minute in (0, 30))
MOOD_UNAVAILABLE: Final = (
    "Mood needs the optional mood add-on, which is not installed. Add it with Add or remove "
    "add-ons in Settings."
)
SAME_TIMES: Final = "Choose different start and end times: with the same times nothing is measured."
ROW_LABELS: Final[dict[str, str]] = {
    "overnight_measure": SCHEDULE_ROW,
    "overnight_measure_start": START_ROW,
    "overnight_measure_end": END_ROW,
    "overnight_measure_tempo_key": TEMPO_KEY_ROW,
    "overnight_measure_mood": MOOD_ROW,
}
_TERMS: Final = ("overnight", "night", "schedule", "measure", "bpm", "tempo", "key", "mood")


def _mood_available() -> bool:
    from beatneat.audio.mood_signal import mood_addon_available

    return mood_addon_available()


def _time_combo(name: str, accessible: str) -> QComboBox:
    combo = QComboBox()
    for value in TIMES:
        combo.addItem(value, value)
    combo.setObjectName(name)
    combo.setAccessibleName(accessible)
    combo.setMaxVisibleItems(12)
    set_search_terms(combo, *_TERMS, "window", "early morning")
    return combo


class OvernightMeasureSettingsGroup:
    """Build, load and read the overnight measurement's rows."""

    def __init__(self, settings: UserSettings, *, mood_available: bool | None = None) -> None:
        self._mood_available = _mood_available() if mood_available is None else mood_available
        self.schedule = QComboBox()
        for label, value in SCHEDULE_CHOICES:
            self.schedule.addItem(label, value)
        self.schedule.setObjectName("overnightMeasureComboBox")
        self.schedule.setAccessibleName(SCHEDULE_ROW)
        set_search_terms(self.schedule, *_TERMS, "early morning", "nightly")
        self.start = _time_combo(
            "overnightMeasureStartComboBox", "When the overnight measurement starts"
        )
        self.end = _time_combo("overnightMeasureEndComboBox", "When the overnight measurement ends")
        self.tempo_key = WrappingCheckBox("Measure tempo and key")
        self.tempo_key.setObjectName("overnightMeasureTempoKeyCheckBox")
        self.tempo_key.setAccessibleName("Measure tempo and key overnight")
        set_search_terms(self.tempo_key, *_TERMS)
        self.mood = WrappingCheckBox(
            "Measure mood" if self._mood_available else "Measure mood (needs the mood add-on)"
        )
        self.mood.setObjectName("overnightMeasureMoodCheckBox")
        self.mood.setAccessibleName("Measure mood overnight")
        self.mood.setEnabled(self._mood_available)
        self.mood.setToolTip("" if self._mood_available else MOOD_UNAVAILABLE)
        set_search_terms(self.mood, *_TERMS, "clap", "add-on")
        self.mood_note = QLabel(MOOD_UNAVAILABLE)
        self.mood_note.setObjectName("overnightMeasureMoodNote")
        self.mood_note.setWordWrap(True)
        self.mood_note.setProperty("typeStyle", "caption")
        # Hidden, or left to show with its row: a label shown before it is in the form has no
        # parent and opens as a window of its own (as in 0.8.61, tests/ui/test_v0861_help_flash.py).
        if self._mood_available:
            self.mood_note.hide()
        self.window_note = QLabel(SAME_TIMES)
        self.window_note.setObjectName("overnightMeasureWindowNote")
        self.window_note.setWordWrap(True)
        self.window_note.setProperty("typeStyle", "caption")
        self.window_note.hide()
        self.schedule.currentIndexChanged.connect(self._follow)
        self.start.currentIndexChanged.connect(self._follow)
        self.end.currentIndexChanged.connect(self._follow)
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SCHEDULE_ROW, self.schedule)
        form.addRow(START_ROW, self.start)
        form.addRow(END_ROW, self.end)
        form.addRow(self.window_note)
        form.addRow(TEMPO_KEY_ROW, self.tempo_key)
        form.addRow(MOOD_ROW, self.mood)
        form.addRow(self.mood_note)
        # The window note can show now that it is in the form.
        self._follow()

    def _follow(self, *_args: object) -> None:
        nightly = self.schedule.currentData() == "nightly"
        for control in (self.start, self.end, self.tempo_key):
            control.setEnabled(nightly)
        self.mood.setEnabled(nightly and self._mood_available)
        same = self.start.currentData() == self.end.currentData()
        # Only once it is in the form (``add_rows``): shown before, it would open as a window of
        # its own.
        if self.window_note.parentWidget() is not None:
            self.window_note.setVisible(nightly and same)

    def set_values(self, settings: UserSettings) -> None:
        self.schedule.setCurrentIndex(max(self.schedule.findData(settings.overnight_measure), 0))
        self.start.setCurrentIndex(max(self.start.findData(settings.overnight_measure_start), 0))
        self.end.setCurrentIndex(max(self.end.findData(settings.overnight_measure_end), 0))
        self.tempo_key.setChecked(settings.overnight_measure_tempo_key)
        self.mood.setChecked(settings.overnight_measure_mood)
        self._follow()

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own (an unavailable Mood keeps its value)."""

        return {
            "overnight_measure": str(self.schedule.currentData()),
            "overnight_measure_start": str(self.start.currentData()),
            "overnight_measure_end": str(self.end.currentData()),
            "overnight_measure_tempo_key": self.tempo_key.isChecked(),
            "overnight_measure_mood": self.mood.isChecked(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return {
            "overnight_measure": self.schedule,
            "overnight_measure_start": self.start,
            "overnight_measure_end": self.end,
            "overnight_measure_tempo_key": self.tempo_key,
            "overnight_measure_mood": self.mood,
        }


__all__ = [
    "MOOD_UNAVAILABLE",
    "ROW_LABELS",
    "SAME_TIMES",
    "SCHEDULE_CHOICES",
    "TIMES",
    "OvernightMeasureSettingsGroup",
]
