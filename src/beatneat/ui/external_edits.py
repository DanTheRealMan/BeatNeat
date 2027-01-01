"""One non-blocking, read-only comparison for the files left out of a write."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.external_edits import ExternalEdit, collect_external_edits
from beatneat.ui import messages_write_safety as text
from beatneat.ui import review_messages as words
from beatneat.ui.audio_progress import run_line
from beatneat.ui.service_task import Progress, TaskRunner, Work


@dataclass(frozen=True, slots=True)
class _WithExternalEdits:
    result: object
    edits: list[ExternalEdit]


def collect_write_result(work: Work, progress: Progress) -> object:
    with collect_external_edits() as edits:
        result = work(progress)
    return _WithExternalEdits(result, edits) if edits else result


def display_write_result(parent: QWidget, result: object) -> object:
    if isinstance(result, _WithExternalEdits):
        show_external_edits(parent, result.edits)
        return result.result
    return result


def _saved(ns: int) -> str:
    seconds, fraction = divmod(ns, 1_000_000_000)
    try:
        stamp = datetime.fromtimestamp(seconds, UTC).astimezone()
    except (OverflowError, OSError, ValueError):
        return "—"
    return f"{stamp:%Y-%m-%d %H:%M:%S}.{fraction:09d} {stamp:%z}"


def _comparison(report: dict[str, Any]) -> str:
    if report.get("unread"):
        return text.EDIT_UNREAD()
    changes = report.get("differences", {})
    lines = [text.EDIT_CONTENTS()] if "contents" in changes else []
    if size := changes.get("size_bytes"):
        lines.append(f"{text.EDIT_SIZE()}   {size['before']} → {size['now']}")
    if saved := changes.get("modified_time_ns"):
        lines.append(f"{text.EDIT_MODIFIED()}   {_saved(saved['before'])} → {_saved(saved['now'])}")
    tags = []
    for key, label in (
        ("title", words.FIELD_TITLE),
        ("artist", words.FIELD_ARTIST),
        ("album", words.FIELD_ALBUM),
        ("genre", words.FIELD_GENRE),
    ):
        if change := changes.get(key):
            tags.append(f"{label()}   {change['before'] or '—'} → {change['now'] or '—'}")
    if tags:
        lines.extend(("", text.EDIT_TAGS(), *tags))
    if report.get("tags_unavailable"):
        lines.append(text.EDIT_TAGS_UNAVAILABLE())
    return "\n".join(lines) or text.EDIT_OTHER()


def show_external_edits(parent: QWidget, edits: Sequence[ExternalEdit]) -> QDialog:
    """Show a single file at a time, even when a large selection changed."""

    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(text.EDIT_HEADING())
    layout = QVBoxLayout(dialog)
    ask = edits[0].report["response"] == "ask"
    status = QLabel(text.EDIT_QUESTION() if ask else text.EDIT_SUMMARY())
    status.setWordWrap(True)
    layout.addWidget(status)
    index = QSpinBox()
    index.setRange(1, len(edits))
    index.setSuffix(f" / {len(edits)}")
    index.setAccessibleName(text.EDIT_HEADING())
    index.setMinimumHeight(24)
    layout.addWidget(index)
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setObjectName("externalDifferences")
    box.setAccessibleName(text.EDIT_HEADING())
    layout.addWidget(box)
    buttons = QHBoxLayout()
    layout.addLayout(buttons)
    read = QPushButton(text.EDIT_RESCAN())
    read.setObjectName("compareChangedFiles")
    read.setAutoDefault(False)
    read.setVisible(ask)
    buttons.addWidget(read)
    close = QPushButton(words.CLOSE())
    close.setDefault(True)
    close.clicked.connect(dialog.reject)
    buttons.addWidget(close)
    for button in (read, close):
        button.setMinimumHeight(24)
    reports: list[dict[str, Any]] = []

    def display() -> None:
        position = index.value() - 1
        edit = edits[position]
        detail = ""
        if reports or not ask:
            detail = _comparison(reports[position] if reports else edit.report)
        box.setPlainText(f"{edit.path}\n\n{detail}")

    runner = TaskRunner(dialog)
    stopped = threading.Event()

    def compare(progress: Progress) -> list[dict[str, Any]]:
        checked = []
        last = monotonic()
        for edit in edits:
            if stopped.is_set():
                break
            checked.append(edit.compare())
            now = monotonic()
            if now - last >= 0.15:
                progress(len(checked), len(edits), "")
                last = now
        return checked

    started = 0.0

    def start() -> None:
        nonlocal started
        started = monotonic()
        read.hide()
        status.setText(run_line(0, len(edits), unit="songs"))
        runner.start("compare", compare)

    def finished(_phase: str, result: list[dict[str, Any]]) -> None:
        nonlocal reports
        reports = result
        status.setText(text.EDIT_SUMMARY())
        display()

    def leave() -> None:
        stopped.set()
        runner.leave_read()

    def progress(_phase: str, done: int, total: int, _message: str) -> None:
        remaining = (monotonic() - started) * (total - done) / max(1, done)
        status.setText(run_line(done, total, unit="songs", eta_seconds=remaining))

    dialog.finished.connect(leave)
    runner.succeeded.connect(finished)
    runner.failed.connect(lambda: status.setText(text.EDIT_UNREAD()))
    runner.progress.connect(progress)
    index.valueChanged.connect(display)
    read.clicked.connect(start)
    display()
    dialog.show()
    return dialog
