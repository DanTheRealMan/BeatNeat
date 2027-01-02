"""One desktop question, before opening the library. All library I/O is on a worker."""

from __future__ import annotations

import math
import sys
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from beatneat.application import data_move as move
from beatneat.application import data_move_start as start
from beatneat.application.data_move_backup import estimate
from beatneat.application.data_move_starters import starters
from beatneat.file_locations import DataFolderStartupError
from beatneat.messages import current_catalog, display_number, using_catalog
from beatneat.ui import messages_data_move as msg
from beatneat.ui.service_task import Progress, TaskRunner, Work


@dataclass(frozen=True, slots=True)
class _Retryable:
    message: str


def _review(item: start.Request) -> tuple[move.MovePlan, tuple[str, ...]] | None:
    try:
        plan = move.preview(item.old, item.new)
    except move.DeferMove:
        return None
    if item.back != plan.back:
        raise DataFolderStartupError(msg.DATA_MOVE_CHANGED())
    return plan, () if item.back else starters()


def _details(plan: move.MovePlan, warnings: tuple[str, ...]) -> str:
    explain = msg.DATA_MOVE_RETURN() if plan.back else msg.DATA_MOVE_RENAME()
    backup = plan.last_backup or msg.DATA_MOVE_NONE()
    parts = [
        explain + " " + msg.DATA_MOVE_SONGS(),
        msg.DATA_MOVE_SOURCE() + "\n" + str(plan.source),
        msg.DATA_MOVE_TARGET() + "\n" + str(plan.destination),
        msg.DATA_MOVE_LAST(backup=backup) + "\n" + msg.DATA_MOVE_SEPARATE(),
        msg.DATA_MOVE_PATH(),
    ]
    if warnings:
        parts.append(msg.DATA_MOVE_WARNING() + "\n• " + "\n• ".join(warnings))
    text = "\n\n".join(parts)
    return text


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(text)
    button.setMinimumHeight(28)
    button.setAutoDefault(False)
    return button


class MoveDialog(QDialog):
    def __init__(self, item: start.Request) -> None:
        super().__init__()
        self.setWindowTitle(msg.DATA_MOVE_TITLE())
        self.setAccessibleName(self.windowTitle())
        self.resize(540, 492)
        self._item = item
        self._plan: move.MovePlan | None = None
        self._backup: Path | None = None
        self._paused = Event()
        self._stop = Event()
        self._dismissed = Event()
        self._dismiss_failed = False
        self._moved = False
        self._started = time.monotonic()
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failure)
        self._runner.progress.connect(self._progress)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName(msg.DATA_MOVE_WHAT())
        self.status = QLabel(msg.DATA_MOVE_CHECKING())
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setAccessibleName(msg.DATA_MOVE_PROGRESS())
        self.action = _button(msg.DATA_MOVE_BACK() if item.back else msg.DATA_MOVE_MOVE())
        self.action.setEnabled(False)
        self.action.clicked.connect(self._move)
        self.backup = _button(msg.DATA_MOVE_BACKUP())
        self.backup.setEnabled(False)
        self.backup.clicked.connect(self._choose)
        from beatneat.ui.incomplete_move_backup import review_button

        self.incomplete = review_button(item.source, startup=(item.old, item.new))
        self.incomplete.hide()
        self.pause = _button(msg.DATA_MOVE_PAUSE())
        self.pause.hide()
        self.pause.clicked.connect(self._toggle)
        self.retry = _button(msg.DATA_MOVE_RETRY())
        self.retry.setEnabled(False)
        self.retry.hide()
        self.retry.clicked.connect(self._retry)
        self.later = _button(msg.DATA_MOVE_LATER())
        self.later.setDefault(True)
        self.later.setFocus()
        self.later.clicked.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (
            self.details,
            self.status,
            self.bar,
            self.backup,
            self.incomplete,
            self.action,
            self.pause,
            self.retry,
            self.later,
        ):
            layout.addWidget(widget)
        catalog = current_catalog()

        def review(_: Progress) -> object:
            with using_catalog(catalog):
                return _review(item)

        self._run("review", review)

    def _run(self, phase: str, work: Work) -> None:
        # TaskRunner reports failures as text. Preserve the retry decision without
        # matching messages or passing a worker's traceback to the window.
        def run(report: Progress) -> object:
            try:
                return work(report)
            except move.TemporaryMoveError as exc:
                return _Retryable(str(exc))

        self._runner.start(phase, run)

    def _retry(self) -> None:
        try:
            start.retry(self._item)
        except (OSError, DataFolderStartupError) as exc:
            self.status.setText(str(exc))
        else:
            self.accept()

    def _choose(self) -> None:
        if self._backup is not None:
            self._backup = None
            self.status.setText(msg.DATA_MOVE_NO_BACKUP())
            self._text(self.backup, msg.DATA_MOVE_BACKUP())
            return
        plan = self._plan
        if not plan:
            return
        selected = QFileDialog.getExistingDirectory(self, msg.DATA_MOVE_WHERE())
        if selected:
            self._backup = Path(selected)
            self._busy(msg.DATA_MOVE_SPACE())
            self._run("estimate", lambda _: estimate(plan))

    def _busy(self, text: str) -> None:
        self.status.setText(text)
        self.bar.setRange(0, 0)
        self.bar.show()
        self.action.setEnabled(False)
        self.backup.setEnabled(False)
        self.incomplete.setEnabled(False)
        self._text(self.later, msg.DATA_MOVE_CANCEL())

    @staticmethod
    def _text(button: QPushButton, text: str) -> None:
        button.setText(text)
        button.setAccessibleName(text)

    def _toggle(self) -> None:
        if self._paused.is_set():
            self._paused.clear()
            self._text(self.pause, msg.DATA_MOVE_PAUSE())
        else:
            self._paused.set()
            self._text(self.pause, msg.DATA_MOVE_RESUME())
            self.status.setText(msg.DATA_MOVE_PAUSING())

    def _move(self) -> None:
        if self._runner.busy:
            self.status.setText(msg.DATA_MOVE_WAIT())
            return
        if self._moved:
            try:
                start.request(self._item.old, self._item.new)
            except move.TemporaryMoveError as exc:
                self.status.setText(str(exc))
            except (OSError, DataFolderStartupError):
                self.status.setText(msg.DATA_MOVE_REQUEST())
            else:
                self.accept()
            return
        plan = self._plan
        if not plan:
            return
        item, backup = self._item, self._backup
        stop, paused, dismissed = self._stop, self._paused, self._dismissed

        def cancelled() -> bool:
            while paused.is_set() and not stop.wait(0.1):
                pass
            return stop.is_set()

        def work(report: Progress) -> None:
            def progress(text: str, done: int, total: int | None) -> None:
                # TaskRunner's Qt signals carry signed ints. Even a single file
                # can be larger than that, so send a ratio in basis points.
                if total:
                    report(min(10_000, done * 10_000 // total), 10_000, text)
                else:
                    report(0, 0, text)

            start.dismiss(item)
            dismissed.set()
            move.execute(
                plan,
                backup_parent=backup,
                cancelled=cancelled,
                progress=progress,
            )

        self._busy(msg.DATA_MOVE_MOVING() if backup is None else msg.DATA_MOVE_SAVING())
        self.pause.setVisible(backup is not None)
        self._started = time.monotonic()
        self._run("move", work)

    def _progress(self, _phase: str, done: int, total: int, text: str) -> None:
        if self._stop.is_set() or self._paused.is_set():
            return
        label = {"copying": msg.DATA_MOVE_COPYING(), "verifying": msg.DATA_MOVE_VERIFYING()}.get(
            text, text
        )
        if total:
            self.bar.setRange(0, 100)
            self.bar.setValue(done * 100 // total)
            if done and total > done:
                seconds = (time.monotonic() - self._started) * (total - done) / done
                label += msg.DATA_MOVE_ETA(minutes=math.ceil(seconds / 60))
        else:
            self.bar.setRange(0, 0)
        self.status.setText(label)

    def _finished(self, phase: str, result: object) -> None:
        if isinstance(result, _Retryable):
            self._failure(phase, result.message, retry=True)
            return
        self.bar.hide()
        self.pause.hide()
        if phase == "move" and self._plan is not None:
            self._moved = True
            self.details.setPlainText(self._plan.summary)
            if not self._plan.back:
                # The result replaces the one-time "already moved" dialog.
                with suppress(OSError, DataFolderStartupError):
                    start._mark(self._plan.destination / ".library-location-notice")
            self.status.setText(msg.DATA_MOVE_FINISH())
            self.backup.hide()
            self.incomplete.hide()
            self.action.setVisible(not self._plan.back)
            self._text(self.action, msg.DATA_MOVE_NEXT())
            self.action.setEnabled(True)
            self._text(self.later, msg.DATA_MOVE_DONE())
            self.later.setEnabled(True)
            return
        if result is None:
            super().reject()
            return
        if phase == "review":
            plan, warnings = cast(tuple[move.MovePlan, tuple[str, ...]], result)
            from beatneat.application.incomplete_move_backup import has_pending

            self._plan = plan
            self.incomplete.setVisible(has_pending(plan.source))
            self.details.setPlainText(_details(plan, warnings))
            self.status.setText(msg.DATA_MOVE_UNCHANGED())
        elif phase == "estimate" and isinstance(result, int):
            minutes = max(1, math.ceil(result / 10_000_000 / 60))
            self.status.setText(
                msg.DATA_MOVE_ESTIMATE(
                    size=display_number(result / 1_000_000, decimals=1),
                    path=str(self._backup),
                    minutes=minutes,
                )
            )
            self._text(self.backup, msg.DATA_MOVE_SKIP())
        if self._stop.is_set():
            self.reject()
            return
        self._text(self.later, msg.DATA_MOVE_LATER())
        self.action.setEnabled(True)
        self.backup.setEnabled(True)
        self.incomplete.setEnabled(True)

    def _failure(self, phase: str, message: str, *, retry: bool = False) -> None:
        if phase == "review" and self._stop.is_set():
            self.reject()
            return
        self.bar.hide()
        self.pause.hide()
        self.action.hide()
        self.incomplete.hide()
        self.backup.hide()
        self.details.setPlainText(message)
        self.details.setAccessibleName(msg.DATA_MOVE_REASON())
        close = msg.DATA_MOVE_NOT_NOW() if retry else msg.DATA_MOVE_CLOSE()
        self.status.setText(msg.DATA_MOVE_DISMISS(close=close))
        self.retry.setEnabled(retry)
        self.retry.setVisible(retry)
        self._text(self.later, close)
        self.later.setEnabled(True)
        self.later.setFocus()
        self._plan = None

    def reject(self) -> None:
        if self._runner.busy:
            self._stop.set()
            self.status.setText(msg.DATA_MOVE_STOPPING())
            self.later.setEnabled(False)
            return
        if not self._dismissed.is_set() and not self._dismiss_failed:
            try:
                start.dismiss(self._item)
            except (OSError, DataFolderStartupError) as exc:
                self._dismiss_failed = True
                self._failure("dismiss", str(exc))
                self.status.setText(msg.DATA_MOVE_FAILED())
                return
        super().reject()


def ask_to_move(item: start.Request) -> QApplication:
    application = cast(QApplication | None, QApplication.instance()) or QApplication(sys.argv)
    MoveDialog(item).exec()
    return application
