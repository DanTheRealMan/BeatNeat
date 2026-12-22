"""Check and close one interrupted album move or Undo without changing any files."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from beatneat.ui import review_messages as msg
from beatneat.ui.operation_run_job import OperationCall
from beatneat.ui.toast import announce
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.wrapping_check_box import WrappingCheckBox

if TYPE_CHECKING:
    from beatneat.application.recovery_attention import RecoveryAttention
    from beatneat.ui.main_window import MainWindow

_KEEP = "history.recovery_attention.keep_album_move"
_PREVIEW = _KEEP + ".preview"


def _decision(operation: str, confirmation: str, note: str) -> dict[str, str]:
    arguments = {"operation_id": operation, "confirmation_id": confirmation}
    if note.strip():
        arguments["note"] = note.strip()
    return arguments


def _files(locations: object) -> str:
    """Display the writer's findings for every member or refuse the entire preview."""
    if not isinstance(locations, list) or not locations:
        return ""
    members = []
    for row in locations:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(field), str) and row[field].strip()
            for field in ("message", "source", "target")
        ):
            return ""
        members.append(
            "\n".join(
                (
                    row["message"],
                    msg.RECOVERY_ALBUM_ORIGINAL(path=row["source"]),
                    msg.RECOVERY_ALBUM_PLANNED(path=row["target"]),
                )
            )
        )
    return "\n\n".join(members)


def _button(text: str, name: str) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(text)
    button.setObjectName(name)
    button.setMinimumSize(24, 24)
    button.setAutoDefault(False)
    return button


class KeepAlbumMoveDialog(QDialog):
    """A single-use preview. Only a verified reply to explicit confirmation accepts it."""

    def __init__(self, window: MainWindow, item: RecoveryAttention) -> None:
        super().__init__(window)
        self.item = item
        self._confirmation = ""
        self._saving = False
        self._closed = False
        self.request = OperationCall(
            self,
            window._create_ui_automation_service,
            server_factory=window.writer_lease_controller.connect_tool_server,
        )
        self.request.succeeded.connect(self._received)
        self.request.failed.connect(self._failed)
        self.setObjectName("keepAlbumMoveDialog")
        self.setWindowTitle(msg.RECOVERY_ALBUM_KEEP())
        self.setAccessibleName(self.windowTitle())
        self.resize(680, 490)
        layout = QVBoxLayout(self)
        explanation = QLabel(msg.RECOVERY_ALBUM_EXPLAIN())
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.files = QPlainTextEdit()
        self.files.setObjectName("keepAlbumMoveFiles")
        self.files.setAccessibleName(msg.RECOVERY_ALBUM_FILES())
        self.files.setReadOnly(True)
        self.files.setTabChangesFocus(True)
        layout.addWidget(self.files, 1)
        self.status = QLabel(msg.RECOVERY_ALBUM_READING())
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        label = QLabel(msg.RECOVERY_ALBUM_NOTE())
        label.setWordWrap(True)
        layout.addWidget(label)
        self.note = QLineEdit()
        label.setBuddy(self.note)
        self.note.setObjectName("keepAlbumMoveNote")
        self.note.setAccessibleName(label.text())
        self.note.setMaxLength(500)
        self.note.setMinimumHeight(24)
        self.note.setEnabled(False)
        layout.addWidget(self.note)
        self.checked = WrappingCheckBox(msg.RECOVERY_ALBUM_CHECKED())
        self.checked.setObjectName("keepAlbumMoveChecked")
        self.checked.setAccessibleName(self.checked.text())
        self.checked.setMinimumHeight(24)
        self.checked.setEnabled(False)
        layout.addWidget(self.checked)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = _button(msg.CANCEL(), "keepAlbumMoveCancel")
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.confirm = _button(msg.RECOVERY_ALBUM_KEEP(), "keepAlbumMoveConfirm")
        self.confirm.setEnabled(False)
        self.checked.toggled.connect(self.confirm.setEnabled)
        self.confirm.clicked.connect(self._submit)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)
        self.files.setFocus()

    def preview(self) -> None:
        self.request.call(_PREVIEW, {"operation_id": self.item.operation_id})

    @Slot()
    def _submit(self) -> None:
        if self._closed or not self._confirmation or not self.checked.isChecked():
            return
        arguments = _decision(self.item.operation_id, self._confirmation, self.note.text())
        self._confirmation = ""
        self._saving = True
        self.checked.setEnabled(False)
        self.note.setEnabled(False)
        self.confirm.setEnabled(False)
        self.cancel.setEnabled(False)
        self.status.setText(msg.RECOVERY_ALBUM_SAVING())
        if not self.request.call(_KEEP, arguments):
            self._failed(_KEEP, msg.RECOVERY_ALBUM_INVALID())

    @Slot(str, object)
    def _received(self, operation: str, reply: object) -> None:
        if self._closed:
            return
        if (
            isinstance(reply, dict)
            and reply.get("operation_id") == self.item.operation_id
            and reply.get("media_changed") is False
        ):
            if operation == _KEEP and self._saving and reply.get("outcome") == "kept":
                self._saving = False
                self.shutdown()
                self.accept()
                return
            confirmation = reply.get("confirmation_id")
            if (
                operation == _PREVIEW
                and not self._saving
                and reply.get("state") == "RECOVERY_REQUIRED"
                and isinstance(confirmation, str)
                and re.fullmatch("[a-f0-9]{32}", confirmation)
                and (files := _files(reply.get("locations")))
            ):
                self.files.setPlainText(files)
                self._confirmation = confirmation
                self.note.setEnabled(True)
                self.checked.setEnabled(True)
                self.status.clear()
                announce(self.files, msg.RECOVERY_ALBUM_FILES())
                return
        self._failed(operation, msg.RECOVERY_ALBUM_INVALID())

    @Slot(str, str)
    def _failed(self, _operation: str, message: str) -> None:
        if self._closed:
            return
        self._saving = False
        self.cancel.setEnabled(True)
        self.cancel.setText(msg.CLOSE())
        self.cancel.setAccessibleName(self.cancel.text())
        self.status.setText(safe_status_error(message))
        announce(self.status, self.status.text())

    def shutdown(self) -> None:
        self._closed = True
        self._confirmation = ""
        self.request.shutdown()

    def delete_when_idle(self) -> None:
        """A cancelled preview can still be running when a new dialog replaces this one."""
        if self.request.busy:
            self.request.busy_changed.connect(self._delete_if_idle)
        else:
            self.deleteLater()

    @Slot(bool)
    def _delete_if_idle(self, busy: bool) -> None:
        if not busy:
            self.deleteLater()

    def reject(self) -> None:
        if not self._saving and not self._closed:
            self.shutdown()
            super().reject()
