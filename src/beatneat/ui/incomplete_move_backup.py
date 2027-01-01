"""Review each incomplete move backup in the same way from Settings and startup."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application import incomplete_move_backup as copies
from beatneat.application.data_move import _guard
from beatneat.ui import messages_pages as words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.storage_sizes import storage_size


def _button(label: str) -> QPushButton:
    button = QPushButton(label)
    button.setMinimumHeight(28)
    button.setAccessibleName(label)
    button.setAutoDefault(False)
    return button


def review_button(
    root: Path,
    *,
    startup: tuple[Path, Path] | None = None,
    can_change: Callable[[], bool] | None = None,
) -> QPushButton:
    button = _button("Review incomplete move backups…")
    button.setObjectName("incompleteMoveBackupsButton")

    def open_review() -> None:
        dialog = IncompleteBackupDialog(
            root, button.window(), startup=startup, can_change=can_change
        )
        dialog.exec()
        dialog.deleteLater()

    button.clicked.connect(open_review)
    return button


class IncompleteBackupDialog(QDialog):
    def __init__(
        self,
        root: Path,
        parent: QWidget | None = None,
        *,
        startup: tuple[Path, Path] | None = None,
        can_change: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Incomplete move backups")
        self.setAccessibleName(self.windowTitle())
        self.resize(540, 360)
        self._root = root
        self._startup = startup
        self._can_change = can_change
        self._recycled = False
        self._items: tuple[copies.ReviewedCopy, ...] = ()
        self.selector = QComboBox()
        self.selector.setAccessibleName("Incomplete backup to review")
        self.selector.setMinimumHeight(28)
        self.selector.currentIndexChanged.connect(self._show_copy)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Backup folder and size")
        self.status = QLabel("Checking incomplete backup folders and their files…")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.remove = _button("Send this copy to the Recycle Bin")
        self.remove.clicked.connect(self._recycle)
        self.keep = _button("Close")
        self.keep.setDefault(True)
        self.keep.setFocus()
        self.keep.clicked.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (self.selector, self.details, self.status, self.remove, self.keep):
            layout.addWidget(widget)
        self._runner = TaskRunner(self)
        self._runner.failed.connect(self._failed)
        self._runner.succeeded.connect(self._finished)
        self._scan()

    def _scan(self) -> None:
        self.remove.setEnabled(False)
        self.selector.hide()
        root = self._root
        self._runner.start("review", lambda _: copies.review(root))

    def _finished(self, phase: str, result: object) -> None:
        if phase == "recycle":
            self._recycled = True
            self.status.setText("Sent the incomplete copy to the Recycle Bin.")
            self.details.clear()
            self.keep.setEnabled(True)
            self._scan()
            return
        self._items = cast(tuple[copies.ReviewedCopy, ...], result)
        self.selector.clear()
        self.selector.addItems([str(item.path) for item in self._items])
        self.selector.setVisible(len(self._items) > 1)
        if not self._items:
            self.details.setPlainText(
                "No verified incomplete copies found. If your backup drive is disconnected, "
                "connect it and open this window again. Changed folders are left alone."
            )
            if not self._recycled:
                self.status.setText("No copy is available to remove.")

    def _show_copy(self, index: int) -> None:
        if not 0 <= index < len(self._items):
            return
        item = self._items[index]
        amount = words.BACKUP_INCOMPLETE_DETAIL(size=storage_size(item.size), n=item.count)
        self.details.setPlainText(
            f"{words.BACKUP_INCOMPLETE_TITLE()}\n{item.path}\n\n"
            f"{amount}\n\n{words.BACKUP_INCOMPLETE_NOTE()}"
        )
        self.status.setText("Close to keep this copy.")
        self.remove.setEnabled(True)

    def _recycle(self) -> None:
        if self._runner.busy:
            self.status.setText("Wait for the current backup task to finish.")
            return
        index = self.selector.currentIndex()
        if not 0 <= index < len(self._items):
            return
        if self._can_change is not None and not self._can_change():
            self._failed("recycle", "Wait until BeatNeat has write access and try again.")
            return
        item = self._items[index]
        startup = self._startup

        def work(_: object) -> None:
            # An open desktop already excludes a move. The pre-launch window
            # needs its own exclusion while rechecking and recycling a copy.
            with _guard(*startup) if startup else nullcontext():
                copies.recycle(item)

        self.status.setText("Checking the copy again before sending it to the Recycle Bin…")
        self.selector.hide()
        self.remove.setEnabled(False)
        self.keep.setEnabled(False)
        self._runner.start("recycle", work)

    def _failed(self, _phase: str, message: str) -> None:
        self.status.setText(message)
        self.keep.setEnabled(True)
        self.remove.setEnabled(False)

    def reject(self) -> None:
        if self._runner.busy:
            if self._runner.phase == "recycle":
                return
            self._runner.leave_read()
        super().reject()
