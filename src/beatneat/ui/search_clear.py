"""Keyboard equivalent of a search field's built-in Clear button."""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QLineEdit

from beatneat.ui.messages_pages import CLEAR_SEARCH


def _can_clear(edit: QLineEdit) -> bool:
    """The search query is user input, independent of the language of the page."""
    return not edit.isReadOnly() and bool(edit.text())


class _ClearSearch(QObject):
    def __init__(self, edit: QLineEdit, busy: Callable[[], bool]) -> None:
        super().__init__(edit)
        self.busy = busy
        self.hint = CLEAR_SEARCH()
        self.say(edit)

    def say(self, edit: QLineEdit) -> None:
        """The key, after what the page says about the field."""

        if self.hint not in (tip := edit.toolTip()):
            edit.setToolTip(f"{tip} {self.hint}".strip())
        if self.hint not in (words := edit.accessibleDescription()):
            edit.setAccessibleDescription(f"{words} {self.hint}".strip())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTipChange and isinstance(watched, QLineEdit):
            self.say(watched)  # 0.9.12: a page that sets its own words later kept the key secret
            return False
        if (
            event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and isinstance(watched, QLineEdit)
            and _can_clear(watched)
            and not self.busy()
        ):
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                watched.clear()
            return True
        return False


def enable_search_clear(
    edit: QLineEdit, *, busy: Callable[[], bool] = lambda: False, button: bool = True
) -> None:
    """Leave Escape to the dialog once the field is empty. ``button`` is off for a field too
    narrow for it. A field that suggests names calls this before its ``Suggestions``: Escape
    closes the open list first."""
    if button:
        edit.setClearButtonEnabled(True)
    edit.installEventFilter(_ClearSearch(edit, busy))
