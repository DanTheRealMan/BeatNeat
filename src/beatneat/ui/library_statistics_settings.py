"""Settings > Library: the library statistics history (below the library coverage rows).

BeatNeat keeps snapshots of the Library's statistics for the charts of how the Library
changes over time (``application/library_statistics.py``). The row:

* Statistics history (``library_statistics_retention``): how long the snapshots are kept.

The row's info button and search text come from its settings-reference row and its
informational (``ui/setting_details/library_statistics.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "library_statistics_retention",
        "Statistics history",
        "libraryStatisticsRetentionComboBox",
        "How long the snapshots of the Library's statistics are kept",
        (
            ("Standard · Recommended", "standard"),
            ("Compact", "compact"),
            ("Keep every snapshot", "keep_all"),
        ),
        terms=("statistics", "history", "snapshots", "charts", "analytics", "trend"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class LibraryStatisticsSettingsGroup:
    """Build, load and read the statistics history row of the Library settings form."""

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


__all__ = ["ROWS", "ROW_LABELS", "LibraryStatisticsSettingsGroup"]
