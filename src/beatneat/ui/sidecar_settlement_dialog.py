"""Show the current and earlier local file side by side. Only a named choice confirms."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import PureWindowsPath
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.activity_feed import ActivityEntry
from beatneat.application.sidecar_settlements import settlement_choices
from beatneat.messages import display_date, display_time, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.closing import accepted
from beatneat.ui.kodi_album_cover_tool import _picture
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.write_confirmation import _picture_label


def _state(file: object, target: str) -> str:
    if not isinstance(file, dict):
        raise ValueError(msg.ACTIVITY_SETTLE_INVALID())
    state = file.get("state")
    if state in ("absent", "unverified") and isinstance(file.get("message"), str):
        return str(state)
    size = file.get("size_bytes")
    modified = file.get("modified_at")
    if (
        state != "present"
        or file.get("name") != PureWindowsPath(target).name
        or type(size) is not int
        or size < 0
        or not isinstance(modified, str)
        or not re.fullmatch("[a-f0-9]{64}", str(file.get("sha256")))
    ):
        raise ValueError(msg.ACTIVITY_SETTLE_INVALID())
    try:
        datetime.fromisoformat(modified)
    except ValueError as exc:
        raise ValueError(msg.ACTIVITY_SETTLE_INVALID()) from exc
    return "present"


def checked_preview(entry: ActivityEntry, result: object) -> dict[str, Any]:
    """Refuse a stale, partial or contradictory reply before drawing any action."""
    family = "album_cover" if entry.journal == "album_cover_file" else entry.journal
    target = entry.tracks[0].path if entry.tracks else None
    if (
        not isinstance(result, dict)
        or result.get("status") != "ready"
        or result.get("operation_id") != entry.undo_operation_id
        or not target
        or result.get("target") != target
        or family not in ("album_cover", "plex_nfo", "artist_image")
        or result.get("family") != family
        or not isinstance(result.get("confirmation_id"), str)
        or not re.fullmatch("[a-f0-9]{32}", result["confirmation_id"])
        or not isinstance(result.get("details"), str)
        or not isinstance(result.get("recovery_folder"), str)
    ):
        raise ValueError(msg.ACTIVITY_SETTLE_INVALID())
    current = _state(result.get("current"), target)
    earlier = _state(result.get("earlier"), target)
    if current == "unverified" or result.get("choices") != settlement_choices(
        family,
        current=current == "present",
        earlier=earlier == "present",
        can_restore=earlier == "present" or (earlier == "absent" and current == "present"),
    ):
        raise ValueError(msg.ACTIVITY_SETTLE_INVALID())
    return result


def _label(text: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(
        Qt.TextInteractionFlag.TextSelectableByMouse
        | Qt.TextInteractionFlag.TextSelectableByKeyboard
    )
    return label


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(text)
    button.setMinimumHeight(30)
    button.setAutoDefault(False)
    return button


def _text(value: str, title: str) -> QPlainTextEdit:
    shown = QPlainTextEdit()
    shown.setReadOnly(True)
    shown.setAccessibleName(title)
    shown.setPlainText(value)
    shown.setMinimumHeight(100)
    return shown


def _file_column(title: str, shown: dict[str, Any], button: QPushButton | None) -> QVBoxLayout:
    column = QVBoxLayout()
    heading = _label(title)
    heading.setProperty("typeStyle", "heading")
    column.addWidget(heading)
    if shown["state"] == "present":
        if "text" in shown:
            column.addWidget(_text(str(shown["text"]), title))
        elif "picture" in shown and (picture := _picture(shown["picture"], title)):
            thumb = _picture_label(picture, 172, "settlementPicture")
            thumb.setAccessibleName(title)
            column.addWidget(thumb, 0, Qt.AlignmentFlag.AlignHCenter)
        elif not shown.get("message"):
            column.addWidget(_label(msg.ACTIVITY_SETTLE_HIDDEN()))
        date = datetime.fromisoformat(shown["modified_at"]).astimezone()
        stamp = (
            f"{display_date(date.date())} {display_time(date, seconds=True)}"
            if viewing_draft()
            else f"{date:%Y-%m-%d %H:%M:%S}"
        )
        size = storage_size(shown["size_bytes"])
        column.addWidget(_label(f"{shown['name']}\n{size} · {stamp}"))
    if shown.get("message"):
        column.addWidget(_label(str(shown["message"])))
    column.addStretch()
    if button is not None:
        column.addWidget(button)
    return column


def _choice_labels(preview: dict[str, Any]) -> dict[str, str]:
    """Use the verified states, leaving the original reply and its choice IDs untouched."""

    choices = {choice["choice"]: choice["label"] for choice in preview["choices"]}
    if not viewing_draft():
        return choices
    file = preview["family"] == "plex_nfo"
    if preview["current"]["state"] != "present":
        keep = msg.ACTIVITY_SETTLE_KEEP_EMPTY
        restore = msg.ACTIVITY_SETTLE_RESTORE_FILE if file else msg.ACTIVITY_SETTLE_RESTORE_PICTURE
    elif preview["earlier"]["state"] != "present":
        keep = msg.ACTIVITY_SETTLE_KEEP_FILE if file else msg.ACTIVITY_SETTLE_KEEP_PICTURE
        restore = msg.ACTIVITY_SETTLE_REMOVE
    else:
        keep = msg.ACTIVITY_SETTLE_KEEP_CURRENT
        restore = msg.ACTIVITY_SETTLE_RESTORE_EARLIER
    titles = {"keep": keep, "restore": restore}
    return {key: titles[key]() for key in choices}


class SidecarSettlementDialog(QDialog):
    def __init__(self, parent: QWidget | None, preview: dict[str, Any]) -> None:
        super().__init__(parent)
        self.setObjectName("sidecarSettlementDialog")
        self.setWindowTitle(msg.ACTIVITY_SETTLE_TITLE())
        self.setAccessibleName(msg.ACTIVITY_SETTLE_NAME())
        self.setModal(True)
        self.choice: str | None = None
        layout = QVBoxLayout(self)
        body = QScrollArea()
        body.setFrameShape(QFrame.Shape.NoFrame)
        body.setWidgetResizable(True)
        panel = QWidget()
        content = QVBoxLayout(panel)
        heading = _label(msg.ACTIVITY_SETTLE_QUESTION())
        heading.setProperty("typeStyle", "heading")
        content.addWidget(heading)
        content.addWidget(_label(preview["target"]))
        choices = _choice_labels(preview)
        self.keep_button = _button(choices["keep"])
        self.keep_button.clicked.connect(lambda: self._choose("keep"))
        self.restore_button: QPushButton | None = None
        notice = msg.ACTIVITY_SETTLE_NO_WRITE()
        if "restore" in choices:
            self.restore_button = _button(choices["restore"])
            self.restore_button.setProperty("kind", "write")
            self.restore_button.setProperty("writeAction", True)
            self.restore_button.clicked.connect(lambda: self._choose("restore"))
            if preview["current"]["state"] == "present":
                notice = msg.ACTIVITY_SETTLE_RECOVER(folder=preview["recovery_folder"])
            else:
                notice = msg.ACTIVITY_SETTLE_UNDO()
        content.addWidget(_label(notice))
        self._columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._columns.setSpacing(18)
        self._columns.addLayout(
            _file_column(msg.ACTIVITY_SETTLE_NOW(), preview["current"], self.keep_button), 1
        )
        self._columns.addLayout(
            _file_column(msg.ACTIVITY_SETTLE_EARLIER(), preview["earlier"], self.restore_button), 1
        )
        content.addLayout(self._columns, 1)
        self.details = _text(preview["details"], msg.ACTIVITY_SETTLE_DETAILS())
        self.details.hide()
        content.addWidget(self.details)
        body.setWidget(panel)
        layout.addWidget(body, 1)
        footer = QHBoxLayout()
        self.details_button = _button(msg.ACTIVITY_BANNER_DETAILS())
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(self._toggle_details)
        footer.addWidget(self.details_button)
        footer.addStretch()
        cancel = _button(msg.CANCEL())
        cancel.setDefault(True)
        cancel.setFocus()
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        layout.addLayout(footer)
        self.resize(720, 570)

    def _toggle_details(self, visible: bool) -> None:
        self.details.setVisible(visible)
        if visible:
            self.details.setFocus()

    def _choose(self, choice: str) -> None:
        self.choice = choice
        self.accept()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._columns.setDirection(
            QBoxLayout.Direction.LeftToRight
            if event.size().width() >= self.fontMetrics().horizontalAdvance("M") * 48
            else QBoxLayout.Direction.TopToBottom
        )


def ask_sidecar_choice(parent: QWidget, preview: dict[str, Any]) -> str | None:
    dialog = SidecarSettlementDialog(parent, preview)
    try:
        return dialog.choice if accepted(dialog) else None
    finally:
        dialog.deleteLater()
