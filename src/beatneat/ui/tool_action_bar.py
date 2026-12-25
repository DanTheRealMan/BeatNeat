"""The bar under a tool: what is chosen, its other actions, and the step's buttons.

0.9.9: moved out of ``tool_run.py``. ``ToolActionBar`` is the redesigned pages' bar: Apply is
always in view, with the reason beside it while it is off. ``DoneBar`` holds the Undo of the
last write.
"""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as labels
from beatneat.ui.action_icons import install_menu_painting
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.wrapping_row import WrappingRowLayout

ApplyKind = Literal["write", "remove", "primary"]


class ToolRunFooter(QFrame):
    """The five-step page's bar (the page connects the buttons and fills the menu)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolRunFooter")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 12, 0, 0)
        row.setSpacing(12)
        self.selection_label = QLabel()
        self.selection_label.setObjectName("toolRunSelection")
        self.selection_label.setProperty("typeStyle", "caption")
        self.selection_label.setWordWrap(True)
        row.addWidget(self.selection_label, 1)
        # 0.8.36 (6A): the tool's other actions (its saved choices, its journal); none writes.
        self.more_button = QPushButton(labels.TOOL_RUN_MORE())
        self.more_button.setObjectName("toolRunMoreButton")
        self.more_button.setProperty("actionIcon", "none")
        self.more_button.setAccessibleName(labels.TOOL_RUN_MORE_ACTIONS())
        self.more_button.setToolTip(labels.TOOL_RUN_MORE_TIP())
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("toolRunMoreMenu")
        # 0.8.37: a write action is drawn in write-text, a removal in danger (V-01).
        install_menu_painting(self.more_menu)
        self.more_button.setMenu(self.more_menu)
        self.more_button.hide()
        row.addWidget(self.more_button)
        self.choose_button = QPushButton(labels.TOOL_RUN_ANOTHER())
        self.choose_button.setObjectName("toolRunChooseButton")
        self.choose_button.setProperty("actionIcon", "none")
        self.choose_button.setToolTip(labels.TOOL_RUN_ANOTHER_TIP())
        row.addWidget(self.choose_button)
        self.audit_button = QPushButton(labels.TOOL_RUN_AUDIT())
        self.audit_button.setObjectName("toolRunAuditButton")
        self.audit_button.setProperty("actionIcon", "none")
        self.audit_button.setToolTip(labels.TOOL_RUN_AUDIT_TIP())
        row.addWidget(self.audit_button)
        self.preview_button = QPushButton(labels.TOOL_RUN_PREVIEW())
        self.preview_button.setObjectName("toolRunPreviewButton")
        self.preview_button.setProperty("kind", "primary")
        self.preview_button.setProperty("actionIcon", "none")
        row.addWidget(self.preview_button)
        self.apply_button = QPushButton(labels.TOOL_RUN_APPLY_BUTTON())
        self.apply_button.setObjectName("toolRunApplyButton")
        # It changes files: the amber write button; one structured confirmation follows.
        self.apply_button.setProperty("kind", "write")
        self.apply_button.setProperty("writeAction", True)
        self.apply_button.setProperty("actionIcon", "none")
        row.addWidget(self.apply_button)
        self.undo_button = QPushButton(labels.TOOL_RUN_UNDO_BUTTON())
        self.undo_button.setObjectName("toolRunUndoButton")
        self.undo_button.setProperty("kind", "write")
        self.undo_button.setProperty("writeAction", True)
        self.undo_button.setProperty("actionIcon", "none")
        row.addWidget(self.undo_button)


def _button(name: str, text: str, tip: str = "", *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    if tip:
        button.setToolTip(tip)
    if kind:
        set_kind(button, kind)
    return button


def set_kind(button: QPushButton, kind: str) -> None:
    """``write`` (amber: it changes something outside BeatNeat), ``remove`` (red) or
    ``primary`` (indigo: only BeatNeat's own records)."""

    if button.property("kind") == kind:
        return
    button.setProperty("kind", kind)
    button.setProperty("writeAction", True if kind == "write" else None)
    restyle(button)


class DoneBar(QFrame):
    """After a write: Undo, and where else to find it."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageDone")
        row = WrappingRowLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.undo_button = _button(
            "toolPageUndoButton", labels.TOOL_PAGE_UNDO_BUTTON(), kind="write"
        )
        row.addWidget(self.undo_button)
        self.hint_label = QLabel(labels.TOOL_PAGE_UNDO_HINT())
        self.hint_label.setObjectName("toolPageDoneHint")
        row.addWidget(self.hint_label)
        self.hide()

    def set_only_here(self, only: bool) -> None:
        """Whether this page is the only place with this Undo, or Activity has it too."""

        self.hint_label.setText(
            labels.TOOL_PAGE_UNDO_HERE() if only else labels.TOOL_PAGE_UNDO_HINT()
        )


class ToolActionBar(QFrame):
    """What is chosen, why Apply waits, and Apply itself. Narrow: the words stand above the
    buttons, and the buttons wrap."""

    TEXT_MINIMUM = 240

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageBar")
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(8)
        self.done = DoneBar()
        self.undo_button = self.done.undo_button
        column.addWidget(self.done)
        self._line = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._line.setSpacing(12)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(0)
        self.selection_label = QLabel()
        self.selection_label.setObjectName("toolPageSelection")
        self.selection_label.setWordWrap(True)
        words.addWidget(self.selection_label)
        self.why_label = QLabel()
        self.why_label.setObjectName("toolPageApplyWhy")
        self.why_label.setTextFormat(Qt.TextFormat.PlainText)
        self.why_label.setWordWrap(True)
        words.addWidget(self.why_label)
        self._line.addLayout(words, 1)
        self.buttons = QWidget()
        self.buttons.setObjectName("toolPageBarButtons")
        row = WrappingRowLayout(self.buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.all_button = _button("toolPageAllButton", labels.TOOL_PAGE_CHOOSE_ALL(), kind="quiet")
        self.all_button.hide()
        row.addWidget(self.all_button)
        self.more_button = _button(
            "toolPageMoreButton", labels.TOOL_RUN_MORE(), labels.TOOL_RUN_MORE_TIP()
        )
        self.more_button.setAccessibleName(labels.TOOL_RUN_MORE_ACTIONS())
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName("toolPageMoreMenu")
        install_menu_painting(self.more_menu)
        self.more_button.setMenu(self.more_menu)
        self.more_button.hide()
        row.addWidget(self.more_button)
        self.choose_button = _button(
            "toolPageChooseButton", labels.TOOL_RUN_ANOTHER(), labels.TOOL_PAGE_CHOICE_TIP()
        )
        self.choose_button.hide()
        row.addWidget(self.choose_button)
        self.apply_button = _button(
            "toolPageApplyButton", labels.TOOL_PAGE_APPLY_BUTTON(), kind="write"
        )
        row.addWidget(self.apply_button)
        self._line.addWidget(self.buttons, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(self._line)
        self._settle = deferred_layout_timer(self, self._arrange)

    def set_apply(self, text: str, why: str, *, enabled: bool, kind: ApplyKind = "write") -> None:
        """Name Apply for its result ("Repair 9 files…"). ``why`` stands beside it: what it does
        while it is on, or what it waits for while it is off."""

        self.apply_button.setText(text)
        self._settle.start()
        set_kind(self.apply_button, kind)
        self.apply_button.setEnabled(enabled)
        self.apply_button.setToolTip(labels.TOOL_PAGE_APPLY_TIP() if enabled else why)
        self.apply_button.setAccessibleDescription(why)
        self.set_why(why)

    def set_reading(self, reading: bool) -> None:
        """A tool that only reads has no Apply, no ticks and no Undo here, only More."""

        self.selection_label.setVisible(not reading)
        self.apply_button.setVisible(not reading)
        if reading:
            self.set_why("")
            self.all_button.hide()
            self.done.hide()
        self._settle.start()

    def set_why(self, why: str) -> None:
        self.why_label.setText(why)
        self.why_label.setVisible(bool(why))

    def set_selection(self, text: str) -> None:
        self.selection_label.setText(text)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._settle.start()

    def _arrange(self) -> None:
        margins = self.contentsMargins()
        room = self.width() - margins.left() - margins.right() - 24
        needed = self.buttons.sizeHint().width() + self._line.spacing() + self.TEXT_MINIMUM
        direction = (
            QBoxLayout.Direction.LeftToRight if needed <= room else QBoxLayout.Direction.TopToBottom
        )
        if self._line.direction() != direction:
            self._line.setDirection(direction)


__all__ = ["ApplyKind", "DoneBar", "ToolActionBar", "ToolRunFooter", "set_kind"]
