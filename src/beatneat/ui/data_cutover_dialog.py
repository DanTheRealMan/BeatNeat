"""Show progress while the original database is fenced and its copy is prepared."""

from __future__ import annotations

import sys
from queue import Empty, SimpleQueue
from threading import Event, Thread
from typing import Any, cast

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from beatneat import APP_NAME
from beatneat.application.data_cutover import DataFolderCutover
from beatneat.application.data_cutover_copy import CutoverCancelled
from beatneat.application.data_cutover_launch import move_detail, retained_copy_detail
from beatneat.application.data_cutover_state import CutoverBlocked
from beatneat.ui.notices import show_notice


def _application() -> QApplication:
    return cast(QApplication | None, QApplication.instance()) or QApplication(sys.argv)


def show_cutover_error(text: str) -> None:
    application = _application()
    show_notice("warning", None, APP_NAME, text)
    application.processEvents()


class _MoveDialog(QDialog):
    def __init__(self, cutover: DataFolderCutover) -> None:
        super().__init__()
        self.setWindowTitle("Preparing the data folder")
        self.setAccessibleName("Data folder move")
        self._cutover = cutover
        self._events: SimpleQueue[tuple[str, Any, Any]] = SimpleQueue()
        self._cancel = Event()
        self.error: Exception | None = None
        self._finished = False
        self._promoting = False
        self._status = QLabel("Checking the existing data folder")
        self._status.setWordWrap(True)
        self._space = QLabel()
        self._space.setWordWrap(True)
        self._retained = QLabel()
        self._retained.setWordWrap(True)
        self._progress = QProgressBar()
        self._progress.setAccessibleName("Database copy progress")
        self._progress.setRange(0, 0)
        self._buttons = QDialogButtonBox()
        self._continue = QPushButton("Continue")
        self._continue.setEnabled(False)
        self._buttons.addButton(self._continue, QDialogButtonBox.ButtonRole.AcceptRole)
        self._return_to_original = QPushButton("Use the original data folder")
        self._return_to_original.setEnabled(False)
        self._return_to_original.clicked.connect(self._begin_rollback)
        self._buttons.addButton(self._return_to_original, QDialogButtonBox.ButtonRole.ActionRole)
        self._cancel_button = self._buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        body = QVBoxLayout(self)
        for widget in (self._status, self._space, self._progress, self._retained, self._buttons):
            body.addWidget(widget)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(50)
        self._worker = Thread(target=self._copy, name="data-folder-move")
        self._worker.start()

    def reject(self) -> None:
        if self._finished:
            super().reject()
        elif not self._promoting:
            self._cancel.set()
            self._cancel_button.setEnabled(False)
            self._status.setText("Cancelling the data folder move")

    def _copy(self) -> None:
        try:
            self._cutover.prepare(
                progress=lambda phase, done, total: self._events.put((phase, done, total)),
                cancelled=self._cancel.is_set,
                admit_writes=False,
            )
            retained = retained_copy_detail(self._cutover)
        except Exception as exc:
            self._events.put(("finished", exc, ""))
        else:
            self._events.put(("finished", None, retained))

    def _begin_rollback(self) -> None:
        self._return_to_original.setEnabled(False)
        self._continue.setEnabled(False)
        self._cancel_button.setEnabled(False)
        self._finished = False
        self._promoting = True
        self._status.setText("Checking the original data folder")
        self._progress.setRange(0, 0)
        self._worker = Thread(target=self._restore_original, name="data-folder-rollback")
        self._worker.start()
        self._timer.start()

    def _restore_original(self) -> None:
        try:
            self._cutover.rollback()
        except Exception as exc:
            self._events.put(("finished", exc, ""))
        else:
            self._events.put(("rolled_back", None, ""))

    def _poll(self) -> None:
        while True:
            try:
                phase, done, total = self._events.get_nowait()
            except Empty:
                return
            if phase in {"finished", "rolled_back"}:
                self._finished = True
                self._timer.stop()
                self._worker.join()
                if done is not None:
                    if not isinstance(done, CutoverCancelled):
                        self.error = done
                    super().reject()
                    return
                if phase == "rolled_back":
                    self._status.setText("The original data folder is ready")
                else:
                    self._status.setText("The copied data is ready")
                    self._return_to_original.setEnabled(True)
                self._retained.setText(total)
                self._progress.setRange(0, 100)
                self._progress.setValue(100)
                self._continue.setEnabled(True)
                self._continue.setFocus()
                return
            if phase == "space":
                self._space.setText(move_detail(phase, done, total))
                continue
            if phase == "promoting":
                self._promoting = True
                self._cancel_button.setEnabled(False)
            if phase == "copying" and total:
                self._progress.setRange(0, 100)
                self._progress.setValue(done * 100 // total)
            else:
                self._progress.setRange(0, 0)
            self._status.setText(move_detail(phase, done, total))


def run_cutover_dialog(cutover: DataFolderCutover) -> tuple[bool, QApplication]:
    application = _application()
    dialog = _MoveDialog(cutover)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    if dialog.error is not None:
        if isinstance(dialog.error, CutoverBlocked):
            raise dialog.error
        raise CutoverBlocked("The data folder move could not finish safely.") from dialog.error
    return accepted, application
