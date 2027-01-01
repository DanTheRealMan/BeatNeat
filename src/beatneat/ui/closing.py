"""What a question may still start once the user has closed its window.

A close waits for what is being saved. Finished work can still arrive during that time and ask
about its next step. By then no answer may start a change.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QAbstractButton, QDialog, QMessageBox


def window_closing(owner: QObject | None) -> bool:
    """Check the owning window even for nested dialogs during the close pause."""
    node = owner
    while node is not None:
        if getattr(node, "_close_committed", False):
            return True
        node = node.parent()
    return False


def accepted(dialog: QDialog) -> bool:
    """Show a dialog and say whether it was accepted. Never, when its window closes before or
    after the answer."""
    return (
        not window_closing(dialog)
        and dialog.exec() == QDialog.DialogCode.Accepted
        and not window_closing(dialog)
    )


class ClosingBox(QMessageBox):
    """A message box with choices. While its window closes, it is as if none was pressed."""

    def exec(self) -> int:
        if window_closing(self):
            return int(QMessageBox.StandardButton.NoButton)
        answer = super().exec()
        return int(QMessageBox.StandardButton.NoButton) if window_closing(self) else answer

    def clickedButton(self) -> QAbstractButton | None:  # type: ignore[override]
        return None if window_closing(self) else super().clickedButton()
