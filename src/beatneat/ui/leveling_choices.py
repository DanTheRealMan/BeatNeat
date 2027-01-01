"""How to level (0.9.10): the method, what gets one gain, and the target loudness.

A page that levels tracks puts ``LevelingChoices`` among its settings. ``changed`` says which
choice a person made, ``options`` gives all of them as the leveling operations take them, and
``show_options`` shows saved ones without ``changed``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.audio_leveling import TARGETS_LUFS
from beatneat.ui import messages_settings as defaults
from beatneat.ui import review_messages as labels
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.measuring_page import setting_name
from beatneat.ui.messages_tools_audio import SOUND_FORMATS
from beatneat.ui.wrapping_check_box import WrappingCheckBox

METHODS: Final = (
    ("tags", labels.AUDIO_LEVEL_TAGS, labels.TOOL_LEVEL_UNTOUCHED, labels.AUDIO_LEVEL_TAGS_HELP),
    (
        "mp3",
        labels.TOOL_LEVEL_LOSSLESS,
        labels.TOOL_LEVEL_CHANGES,
        labels.AUDIO_LEVEL_LOSSLESS_HELP,
    ),
    (
        "reencode",
        labels.TOOL_LEVEL_REENCODE,
        labels.TOOL_LEVEL_REENCODES,
        labels.AUDIO_LEVEL_REENCODE_HELP,
    ),
)
MODES: Final = (
    ("track", labels.AUDIO_LEVEL_TRACK),
    ("album", labels.AUDIO_LEVEL_ALBUM),
    ("both", labels.AUDIO_LEVEL_BOTH),
)


class LevelingChoices(QWidget):
    """The method, the level and the target, with what depends on them."""

    # What a person chose: "method" (also the box for lossy files), "mode" or "target".
    changed = Signal(str)

    def __init__(self, *, spacing: int = 8) -> None:
        super().__init__()
        self._both_with_gain = True
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(spacing)

        column.addWidget(setting_name(labels.AUDIO_LEVEL_METHOD()))
        self.method_buttons: dict[str, QRadioButton] = {}
        group = QButtonGroup(self)
        for value, name, badge, tip in METHODS:
            button = QRadioButton(name())
            button.setObjectName(f"levelMethod_{value}")
            button.setAccessibleDescription(f"{badge()}. {tip()}")
            button.setToolTip(tip())
            group.addButton(button)
            self.method_buttons[value] = button
            mark = QLabel(badge())
            mark.setObjectName("toolPageTouch")
            mark.setProperty("touch", "reads" if value == "tags" else "files")
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(button, 1)
            row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
            column.addLayout(row)
            button.setChecked(value == "tags")
            button.toggled.connect(self._method_chosen)
        self.lossless_note = QLabel(SOUND_FORMATS())
        self.lossless_note.setWordWrap(True)
        self.lossless_note.setObjectName("toolPageNote")
        column.addWidget(self.lossless_note)
        self.lossy_box = WrappingCheckBox(labels.AUDIO_LEVEL_LOSSY())
        self.lossy_box.setObjectName("levelLossy")
        self.lossy_box.toggled.connect(self._method_chosen)
        column.addWidget(self.lossy_box)

        column.addWidget(setting_name(labels.TOOL_LEVEL_BY()))
        self.mode = Segmented(
            "levelMode", labels.TOOL_LEVEL_BY(), [(value, name()) for value, name in MODES]
        )
        self.mode.changed.connect(lambda _value: self.changed.emit("mode"))
        column.addWidget(self.mode, 0, Qt.AlignmentFlag.AlignLeft)

        column.addWidget(setting_name(defaults.TOOL_AUDIO_TARGET()))
        self.target = QComboBox()
        self.target.setObjectName("levelTarget")
        self.target.setAccessibleName(defaults.TOOL_AUDIO_TARGET())
        for target in TARGETS_LUFS:
            words = labels.TOOL_LEVEL_USUAL_TARGET if target == -18 else labels.TOOL_LEVEL_TARGET
            self.target.addItem(words(number=str(target)), target)
        self.target.currentIndexChanged.connect(lambda _index: self.changed.emit("target"))
        column.addWidget(self.target)
        self._follow_method()

    @property
    def method(self) -> str:
        buttons = self.method_buttons.items()
        return next((value for value, button in buttons if button.isChecked()), "tags")

    @property
    def target_lufs(self) -> int:
        return int(self.target.currentData())

    def options(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "mode": self.mode.value(),
            "target_lufs": self.target_lufs,
            "allow_lossy_reencode": self.lossy_box.isChecked(),
        }

    def show_options(
        self, options: Mapping[str, object], *, both_with_gain: bool | None = None
    ) -> None:
        """Show these options without ``changed``; a missing one keeps its choice.
        ``both_with_gain``: whether Both is there for a method that changes the audio."""

        blockers = [
            QSignalBlocker(part)
            for part in (self.lossy_box, self.target, *self.method_buttons.values())
        ]
        if (button := self.method_buttons.get(str(options.get("method")))) is not None:
            button.setChecked(True)
        self.mode.set_value(str(options.get("mode")), quiet=True)
        if (place := self.target.findData(options.get("target_lufs"))) >= 0:
            self.target.setCurrentIndex(place)
        if (lossy := options.get("allow_lossy_reencode")) is not None:
            self.lossy_box.setChecked(bool(lossy))
        blockers.clear()
        if both_with_gain is not None:
            self._both_with_gain = both_with_gain
        self._follow_method()

    def _method_chosen(self, on: bool) -> None:
        # The other radio button of the pair reports as well.
        if not on and isinstance(self.sender(), QRadioButton):
            return
        self._follow_method()
        self.changed.emit("method")

    def _follow_method(self) -> None:
        """The box for lossy files and Both depend on the method."""

        self.lossless_note.setVisible(self.method == "mp3")
        self.lossy_box.setVisible(self.method == "reencode")
        both = self.mode.button("both")
        allowed = self.method == "tags" or self._both_with_gain
        if both is not None:
            both.setEnabled(allowed)
            both.setToolTip("" if allowed else labels.AUDIO_LEVEL_ONLY_TAGS())
        if not allowed and self.mode.value() == "both":
            self.mode.set_value("album", quiet=True)


__all__ = ["METHODS", "MODES", "LevelingChoices"]
