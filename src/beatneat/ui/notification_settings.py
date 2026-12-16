"""Settings > Appearance & diagnostics: Windows notifications for long jobs (0.8.4 part B).

One selectable row below Diagnostics. Its tooltip, info button and search text come from its
settings-reference summary and its informational (``ui/setting_details/notifications.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "windows_notifications",
        "Windows notifications",
        "windowsNotificationsComboBox",
        "Whether a long job that finishes in the background also sends a Windows notification",
        (
            ("When a long job finishes in the background · Recommended", "long_jobs"),
            ("Off", "off"),
        ),
        terms=("notification", "toast", "Action Center", "background", "long job"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class NotificationSettingsGroup:
    """Build, load and read the Windows notifications row."""

    def __init__(self, settings: UserSettings) -> None:
        self.controls: dict[str, QComboBox] = {}
        for row in ROWS:
            combo = QComboBox()
            for label, value in row.choices:
                combo.addItem(label, value)
            combo.setObjectName(row.object_name)
            combo.setAccessibleName(row.accessible)
            set_search_terms(combo, *row.terms)
            self.controls[row.field] = combo
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in ROWS:
            form.addRow(row.label, self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            control.setCurrentIndex(max(control.findData(getattr(settings, field)), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {field: str(control.currentData()) for field, control in self.controls.items()}

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


__all__ = ["ROWS", "ROW_LABELS", "NotificationSettingsGroup"]
