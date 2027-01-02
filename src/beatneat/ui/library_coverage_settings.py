"""Settings > Library: the library coverage.

When a release adds a supported format (or changes which files a scan finds), files under the
library roots stay outside the Library until the roots are rescanned
(``application/library_coverage.py``). The rows:

* Rescan after a rule change (``library_rescan_after_rule_change``): propose the rescan of the
  roots a scan-rule change left behind (default), or also start it at the next idle time;
* Coverage check (``library_coverage_check_days``): propose a coverage audit when the oldest whole
  scan of a root is older than this many days (0: off);
* Library coverage: Check Coverage… runs ``library.coverage.audit`` off the GUI thread;
* Music folder moved: opens the window that takes a library folder over at its new place
  (0.9.13, ``ui/moved_folder_dialog``).

Each setting row's info button and search text come from its settings-reference row and its
informational (``ui/setting_details/library_general.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui import messages_moved_folder as words
from beatneat.ui.settings_deferred import DeferredDisplayRow
from beatneat.ui.settings_workspace import set_search_terms

RESCAN_ROW: Final = "Rescan after a rule change"
CHECK_ROW: Final = "Coverage check"
COVERAGE_ROW: Final = "Library coverage"
CHECK_BUTTON_NAME: Final = "checkLibraryCoverageButton"
MOVED_BUTTON_NAME: Final = "musicFolderMovedButton"
CHECK_HELP: Final = (
    "Walk the library roots in the background (read-only) and list the supported files "
    "missing from the Library and the Library rows whose files are gone."
)


@dataclass(frozen=True, slots=True)
class LibraryCoverageDisplay:
    status: str = "Not checked in this session"
    checking: bool = False


class LibraryCoverageSettingsGroup(QObject):
    """Build, load and read the library-coverage rows of the Library settings form."""

    check_requested = Signal()
    moved_requested = Signal()
    search_terms: Final[dict[str, tuple[str, ...]]] = {
        "library_rescan_after_rule_change": ("rescan", "coverage", "missing files", "new format"),
        "library_coverage_check_days": ("coverage", "missing files", "audit"),
    }
    displays: Final = (
        DeferredDisplayRow(CHECK_BUTTON_NAME, COVERAGE_ROW, CHECK_HELP),
        DeferredDisplayRow(
            MOVED_BUTTON_NAME,
            words.MOVED_TITLE.text,
            words.MOVED_OPEN_TIP.text,
            caption=words.MOVED_TITLE,
        ),
    )

    def __init__(self, settings: UserSettings, display: LibraryCoverageDisplay) -> None:
        super().__init__()
        self.rescan = QComboBox()
        self.rescan.setObjectName("libraryRescanAfterRuleChangeComboBox")
        self.rescan.setAccessibleName(
            "What happens when a release changes which files a scan finds"
        )
        self.rescan.addItem("Propose the rescan · Recommended", "propose")
        self.rescan.addItem("Rescan automatically when idle", "automatic")
        self.rescan.setToolTip(
            "When a release adds a format (or changes which files a scan finds), the library "
            "roots need a rescan. Propose: a notice on the Library page proposes it. Automatic: "
            "it also starts by itself when nothing runs."
        )
        set_search_terms(self.rescan, *self.search_terms["library_rescan_after_rule_change"])
        self.check_days = QSpinBox()
        self.check_days.setObjectName("libraryCoverageCheckDaysSpinBox")
        self.check_days.setAccessibleName("Days between proposed library coverage checks")
        self.check_days.setRange(0, 365)
        self.check_days.setSpecialValueText("Off")
        self.check_days.setSuffix(" days")
        self.check_days.setToolTip(
            "Propose a read-only coverage check (supported files missing from the Library) when "
            "the oldest whole scan of a library root is older than this. Off by default."
        )
        set_search_terms(self.check_days, *self.search_terms["library_coverage_check_days"])
        self.check_button = QPushButton("Check Coverage…")
        self.check_button.setObjectName(CHECK_BUTTON_NAME)
        self.check_button.setAccessibleName("Check the library coverage")
        self.check_button.setToolTip(CHECK_HELP)
        self.check_button.clicked.connect(self.check_requested.emit)
        self.status = QLabel()
        self.status.setObjectName("libraryCoverageStatus")
        self.status.setWordWrap(True)
        self.coverage_row = QWidget()
        self.coverage_row.setObjectName("libraryCoverageRow")
        layout = QHBoxLayout(self.coverage_row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.check_button)
        layout.addWidget(self.status, 1)
        self.moved_button = QPushButton(words.MOVED_OPEN())
        self.moved_button.setObjectName(MOVED_BUTTON_NAME)
        self.moved_button.setAccessibleName(words.MOVED_TITLE())
        self.moved_button.setToolTip(words.MOVED_OPEN_TIP())
        self.moved_button.clicked.connect(self.moved_requested.emit)
        self.moved_row = QWidget()
        self.moved_row.setObjectName("musicFolderMovedRow")
        moved = QHBoxLayout(self.moved_row)
        moved.setContentsMargins(0, 0, 0, 0)
        moved.addWidget(self.moved_button)
        moved.addStretch(1)
        self.set_values(settings)
        self.show_audit(display)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(RESCAN_ROW, self.rescan)
        form.addRow(CHECK_ROW, self.check_days)
        form.addRow(COVERAGE_ROW, self.coverage_row)
        form.addRow(words.MOVED_TITLE(), self.moved_row)

    def show_audit(self, display: LibraryCoverageDisplay) -> None:
        self.check_button.setText("Cancel Check" if display.checking else "Check Coverage…")
        self.status.setText(display.status)

    def set_values(self, settings: UserSettings) -> None:
        self.rescan.setCurrentIndex(self.rescan.findData(settings.library_rescan_after_rule_change))
        self.check_days.setValue(settings.library_coverage_check_days)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "library_rescan_after_rule_change": str(self.rescan.currentData() or "propose"),
            "library_coverage_check_days": int(self.check_days.value()),
        }
