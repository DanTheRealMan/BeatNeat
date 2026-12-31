"""Ask for the scope of a new preview when a song's move remains unread."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.ui.notices import show_notice

type MoveChoice = Literal["wait", "exclude", "write", "cancel"]


def ask_unread_moves(
    parent: QWidget, paths: Sequence[str], total: int, *, can_exclude: bool = True
) -> MoveChoice:
    """The default protects the group. A choice here never confirms a write."""
    count = len(paths)
    if not count or count > total:
        return "cancel"
    box = show_notice("box", parent)
    box.setWindowTitle("Navidrome is still reading moves")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(
        "Navidrome hasn't read this song's move yet."
        if total == 1
        else f"Navidrome hasn't read the moves of {count:,} of {total:,} songs yet."
    )
    box.setDetailedText("\n".join(paths))
    box.setInformativeText(
        "Wait up to two minutes after confirming. If Navidrome cannot finish, "
        "no tags in this group change. Choose Write now to review the risk first. "
        "Navidrome loses the plays of these songs if you write before the scan."
    )
    wait = box.addButton("Wait", QMessageBox.ButtonRole.AcceptRole)
    exclude = None
    if can_exclude and count < total:
        exclude = box.addButton(
            f"Leave these {count:,} out" if count > 1 else "Leave this song out",
            QMessageBox.ButtonRole.ActionRole,
        )
    write = box.addButton("Write now…", QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    for button in box.buttons():
        button.setMinimumHeight(24)
        button.setAccessibleName(button.text())
    box.setDefaultButton(wait)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is wait:
        return "wait"
    if clicked is write:
        return "write"
    if exclude is not None and clicked is exclude:
        return "exclude"
    return "cancel"
