"""The notice of a tool page in a window that only reads (0.9.9).

It says so before the person has chosen anything, with the one button that changes it. It decides
nothing: the page gives it the reason its own write check returns, and the button asks the same
question a click on Apply asks (``ask_at_click``).
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from beatneat.ui import review_messages as labels
from beatneat.ui.action_icons import lock_icon


class ReadOnlyNotice(QFrame):
    """ "This window only reads. Checking works. Apply needs writing." and the switch."""

    switch_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageReadOnly")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self._lock = QLabel()
        self._lock.setObjectName("toolPageReadOnlyLock")
        row.addWidget(self._lock, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.title = QLabel(labels.TOOL_PAGE_READ_ONLY())
        self.title.setObjectName("toolPageReadOnlyTitle")
        self.title.setWordWrap(True)
        column.addWidget(self.title)
        self.note = QLabel(labels.TOOL_PAGE_READ_ONLY_NOTE())
        self.note.setObjectName("toolPageReadOnlyNote")
        self.note.setWordWrap(True)
        column.addWidget(self.note)
        row.addLayout(column, 1)
        self.switch_button = QPushButton(labels.TOOL_PAGE_SWITCH())
        self.switch_button.setObjectName("toolPageSwitchButton")
        self.switch_button.setProperty("actionIcon", "none")
        self.switch_button.clicked.connect(self.switch_requested)
        row.addWidget(self.switch_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def set_reason(
        self,
        reason: str | None,
        *,
        can_switch: bool = True,
        check_writes: bool = False,
        applies: bool = True,
    ) -> None:
        """Show the notice while ``reason`` keeps this window from writing (None hides it).
        Without ``can_switch`` there is no question to ask, and the reason is the note. It names
        only what the page has: a check that keeps something (``check_writes``), an Apply
        (``applies``). With neither, all of the page works and nothing is shown."""

        if not applies and not check_writes:
            reason = None
        self.setVisible(reason is not None)
        if reason is None:
            return
        color = self.palette().color(QPalette.ColorRole.WindowText)
        self._lock.setPixmap(lock_icon(color).pixmap(QSize(14, 14)))
        note = (
            labels.TOOL_PAGE_READ_ONLY_NOTE
            if not check_writes
            else labels.TOOL_PAGE_READ_ONLY_NOTE_KEEPS
            if applies
            else labels.TOOL_PAGE_READ_ONLY_NOTE_CHECK
        )
        self.note.setText(note() if can_switch else str(reason))
        self.switch_button.setVisible(can_switch)
        self.setAccessibleName(f"{self.title.text()} {self.note.text()}")
        self.setAccessibleDescription(str(reason))


__all__ = ["ReadOnlyNotice"]
