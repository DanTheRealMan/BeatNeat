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
        raise DataFolderStartupError("The folders changed. Reopen BeatNeat to check them.")
    return plan, () if item.back else starters()


def _details(plan: move.MovePlan, warnings: tuple[str, ...]) -> str:
    explain = (
        "Move the whole folder back, including changes you made since the move."
        if plan.back
        else "The app's new name is BeatNeat. You can give your library's data the new folder "
        "name too, or leave it where it is. You can move it back at any time."
    )
    text = (
        f"{explain} Your songs stay where they are.\n\n"
        f"From\n{plan.source}\n\nTo\n{plan.destination}\n\n"
        f"Last complete backup — {plan.last_backup or 'None made in this window'}\n"
        "Back up first saves your library's data, reviewed covers and saved work separately.\n\n"
        "If a backup program or virus scanner uses the old path, give it the new path."
    )
    if warnings:
        text += (
            "\n\nThese shortcuts or apps may start an older program. It won't start after "
            "the move. Choose Repair in setup to renew the entries.\n• " + "\n• ".join(warnings)
        )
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
        self.setWindowTitle("Move your library's data")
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
        self.details.setAccessibleName("What will move")
        self.status = QLabel("Checking your library…")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setAccessibleName("Progress")
        self.action = _button("Move back" if item.back else "Move now")
        self.action.setEnabled(False)
        self.action.clicked.connect(self._move)
        self.backup = _button("Back up first…")
        self.backup.setEnabled(False)
        self.backup.clicked.connect(self._choose)
        from beatneat.ui.incomplete_move_backup import review_button

        self.incomplete = review_button(item.source, startup=(item.old, item.new))
        self.incomplete.hide()
        self.pause = _button("Pause")
        self.pause.hide()
        self.pause.clicked.connect(self._toggle)
        self.retry = _button("Try again at the next start")
        self.retry.setEnabled(False)
        self.retry.hide()
        self.retry.clicked.connect(self._retry)
        self.later = _button("Later")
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
        self._run("review", lambda _: _review(item))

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
            self.status.setText("No extra backup requested.")
            self._text(self.backup, "Back up first…")
            return
        plan = self._plan
        if not plan:
            return
        selected = QFileDialog.getExistingDirectory(self, "Where to save the backup")
        if selected:
            self._backup = Path(selected)
            self._busy("Checking how much space the backup needs…")
            self._run("estimate", lambda _: estimate(plan))

    def _busy(self, text: str) -> None:
        self.status.setText(text)
        self.bar.setRange(0, 0)
        self.bar.show()
        self.action.setEnabled(False)
        self.backup.setEnabled(False)
        self.incomplete.setEnabled(False)
        self._text(self.later, "Cancel")

    @staticmethod
    def _text(button: QPushButton, text: str) -> None:
        button.setText(text)
        button.setAccessibleName(text)

    def _toggle(self) -> None:
        if self._paused.is_set():
            self._paused.clear()
            self._text(self.pause, "Pause")
        else:
            self._paused.set()
            self._text(self.pause, "Continue")
            self.status.setText("Pausing after the current step…")

    def _move(self) -> None:
        if self._runner.busy:
            self.status.setText("Wait for the current step to finish before starting a move.")
            return
        if self._moved:
            try:
                start.request(self._item.old, self._item.new)
            except move.TemporaryMoveError as exc:
                self.status.setText(str(exc))
            except (OSError, DataFolderStartupError):
                self.status.setText("Ask to move back in Settings > Updates and diagnostics.")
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

        self._busy("Moving your library's data…" if backup is None else "Backing up…")
        self.pause.setVisible(backup is not None)
        self._started = time.monotonic()
        self._run("move", work)

    def _progress(self, _phase: str, done: int, total: int, text: str) -> None:
        if self._stop.is_set() or self._paused.is_set():
            return
        label = {"copying": "Backing up", "verifying": "Checking the backup"}.get(text, text)
        if total:
            self.bar.setRange(0, 100)
            self.bar.setValue(done * 100 // total)
            if done and total > done:
                seconds = (time.monotonic() - self._started) * (total - done) / done
                label += f" · About {math.ceil(seconds / 60):,} min left in this step"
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
            self.status.setText("Done opens BeatNeat. Restart any server or AI apps you use.")
            self.backup.hide()
            self.incomplete.hide()
            self.action.setVisible(not self._plan.back)
            self._text(self.action, "Move back at next start…")
            self.action.setEnabled(True)
            self._text(self.later, "Done")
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
            self.status.setText("Later leaves everything in place. You can ask again in Settings.")
        elif phase == "estimate" and isinstance(result, int):
            minutes = max(1, math.ceil(result / 10_000_000 / 60))
            self.status.setText(
                f"Save {result / 1_000_000:,.1f} MB in {self._backup} before moving. "
                f"At 10 MB/s allow about {minutes:,} min plus time to check the copy."
            )
            self._text(self.backup, "Skip the extra backup")
        if self._stop.is_set():
            self.reject()
            return
        self._text(self.later, "Later")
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
        self.details.setAccessibleName("Why the move stopped")
        close = "Not now" if retry else "Close"
        self.status.setText(
            f"{close} clears this request. You can ask again in Settings > Updates and diagnostics."
        )
        self.retry.setEnabled(retry)
        self.retry.setVisible(retry)
        self._text(self.later, close)
        self.later.setEnabled(True)
        self.later.setFocus()
        self._plan = None

    def reject(self) -> None:
        if self._runner.busy:
            self._stop.set()
            self.status.setText("Waiting for a safe place to stop…")
            self.later.setEnabled(False)
            return
        if not self._dismissed.is_set() and not self._dismiss_failed:
            try:
                start.dismiss(self._item)
            except (OSError, DataFolderStartupError) as exc:
                self._dismiss_failed = True
                self._failure("dismiss", str(exc))
                self.status.setText("BeatNeat couldn't clear the request. It may appear again.")
                return
        super().reject()


def ask_to_move(item: start.Request) -> QApplication:
    application = cast(QApplication | None, QApplication.instance()) or QApplication(sys.argv)
    MoveDialog(item).exec()
    return application
