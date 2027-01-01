"""Choose the Home sections and the dashboard's refresh and warning points."""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import HOME_SECTION_LABELS, UserSettings
from beatneat.ui import messages_settings as captions
from beatneat.ui import review_messages as words
from beatneat.ui.wrapping_check_box import WrappingCheckBox

_SECTION_NAMES = {
    "figures": words.HOME_FIGURES,
    "quality": words.HOME_QUALITY,
    "configuration": words.HOME_CONFIGURATION,
    "decisions": words.HOME_DECISIONS,
    "activity": words.HOME_RECENT,
    "jobs": words.HOME_JOBS,
}

HOME_NUMBERS: Final = (
    (
        "review_pace_min_decisions",
        captions.MIN_SINGLE,
        "reviewPaceMinimumDecisionsSpinBox",
        2,
        10000,
        "",
    ),
    (
        "review_pace_min_bulk_actions",
        captions.MIN_BATCH,
        "reviewPaceMinimumBulkActionsSpinBox",
        1,
        10000,
        "",
    ),
    (
        "review_pace_break_seconds",
        captions.PACE_BREAK,
        "reviewPaceBreakSecondsSpinBox",
        1,
        3600,
        " s",
    ),
    (
        "review_pace_window_days",
        captions.PACE_HISTORY,
        "reviewPaceWindowDaysSpinBox",
        1,
        365,
        " days",
    ),
    ("home_system_refresh_seconds", captions.SYSTEM, "homeSystemRefreshSpinBox", 15, 300, " s"),
    (
        "home_provider_refresh_minutes",
        captions.PROVIDER,
        "homeProviderRefreshSpinBox",
        1,
        60,
        " min",
    ),
    (
        "home_recovery_warning_percent",
        captions.LAYOUT_HOME_RECOVERY,
        "homeRecoveryWarningSpinBox",
        1,
        100,
        " %",
    ),
    (
        "home_backup_warning_days",
        captions.LAYOUT_HOME_BACKUP,
        "homeBackupWarningSpinBox",
        1,
        365,
        " days",
    ),
    (
        "home_acoustid_warning_days",
        captions.LAYOUT_HOME_ACOUSTID,
        "homeAcoustidWarningSpinBox",
        1,
        365,
        " days",
    ),
    (
        "home_interrupted_run_days",
        captions.INTERRUPTED,
        "homeInterruptedRunDaysSpinBox",
        1,
        365,
        " days",
    ),
)
HOME_SECTIONS_OBJECT: Final = "homeSectionsSettings"


class HomeSettingsGroup:
    def __init__(self, settings: UserSettings) -> None:
        sections_row = QWidget()
        sections_row.setObjectName(HOME_SECTIONS_OBJECT)
        sections_row.setAccessibleName(captions.SECTIONS_ORDER())
        layout = QVBoxLayout(sections_row)
        layout.setContentsMargins(0, 0, 0, 0)
        self._sections = QListWidget()
        self._sections.setObjectName("homeSectionsList")
        self._sections.setAccessibleName(captions.SECTIONS_HINT())
        self._sections.setMaximumHeight(160)
        layout.addWidget(self._sections)
        buttons = QHBoxLayout()
        for delta, button_label, name in (
            (-1, captions.MOVE_UP(), "homeSectionUpButton"),
            (1, captions.MOVE_DOWN(), "homeSectionDownButton"),
        ):
            button = QPushButton(button_label)
            button.setObjectName(name)
            button.setProperty("kind", "quiet")
            button.setAccessibleName(
                captions.UP_SECTION() if delta < 0 else captions.DOWN_SECTION()
            )
            button.clicked.connect(lambda _checked=False, step=delta: self._move(step))
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._version = QLineEdit()
        self._version.setObjectName("homeFpcalcMinimumVersionEdit")
        self._version.setAccessibleName(captions.VERSION_HINT())
        self._version.setMaxLength(11)
        self._version.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}"))
        )
        self._show_pace = WrappingCheckBox(captions.PACE_CHECK())
        self._show_pace.setObjectName("homeShowApprovalPaceCheckBox")
        self._numbers: dict[str, QSpinBox] = {}
        self._controls: dict[str, QWidget] = {
            "home_sections": sections_row,
            "home_show_approval_pace": self._show_pace,
        }
        for key, label, name, minimum, maximum, suffix in HOME_NUMBERS:
            control = QSpinBox()
            control.setObjectName(name)
            control.setAccessibleName(label())
            control.setRange(minimum, maximum)
            control.setSuffix(" " + captions.DAYS_SUFFIX() if suffix == " days" else suffix)
            self._numbers[key] = control
            self._controls[key] = control
        self._controls["home_fpcalc_minimum_version"] = self._version
        self.set_values(settings)

    def _move(self, delta: int) -> None:
        current = self._sections.currentRow()
        dest = current + delta
        if current >= 0 and 0 <= dest < self._sections.count():
            item = self._sections.takeItem(current)
            self._sections.insertItem(dest, item)
            self._sections.setCurrentRow(dest)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(captions.SECTIONS(), self._controls["home_sections"])
        form.addRow(words.SETTINGS_FIELD_HOME_SHOW_APPROVAL_PACE(), self._show_pace)
        for key, label, _name, _low, _high, _suffix in HOME_NUMBERS:
            form.addRow(label(), self._numbers[key])
        form.addRow(captions.VERSION(), self._version)

    def set_values(self, settings: UserSettings) -> None:
        self._sections.clear()
        for key in dict.fromkeys((*settings.home_sections, *HOME_SECTION_LABELS)):
            item = QListWidgetItem(_SECTION_NAMES[key](), self._sections)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if key in settings.home_sections else Qt.CheckState.Unchecked
            )
        self._sections.setCurrentRow(0)
        self._show_pace.setChecked(settings.home_show_approval_pace)
        for field, control in self._numbers.items():
            control.setValue(getattr(settings, field))
        self._version.setText(settings.home_fpcalc_minimum_version)

    def values(self) -> dict[str, Any]:
        return {
            "home_sections": [
                item.data(Qt.ItemDataRole.UserRole)
                for index in range(self._sections.count())
                if (item := self._sections.item(index)).checkState() == Qt.CheckState.Checked
            ],
            "home_show_approval_pace": self._show_pace.isChecked(),
            **{key: control.value() for key, control in self._numbers.items()},
            "home_fpcalc_minimum_version": self._version.text(),
        }

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self._controls)
