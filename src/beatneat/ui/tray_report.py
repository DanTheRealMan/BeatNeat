"""Preview a fixed local report before asking where to save it."""

from __future__ import annotations

from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.tray_report import save_report
from beatneat.ui import messages_pages as words


def _choose(parent: QWidget) -> Path | None:
    name, _ = QFileDialog.getSaveFileName(
        parent,
        "Save a new report",
        "BeatNeat report.txt",
        "Text files (*.txt)",
        options=QFileDialog.Option.DontConfirmOverwrite | QFileDialog.Option.DontResolveSymlinks,
    )
    return Path(name) if name else None


def _save(target: Path, preview: str, replies: SimpleQueue[str]) -> None:
    try:
        save_report(target, preview)
    except FileExistsError:
        replies.put("A file already has that name. Choose a different name.")
    except Exception:
        replies.put("Could not save the report. Choose a new .txt file in a local folder.")
    else:
        replies.put("")


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def preview_summaries(parent: QWidget, folder: Path) -> None:
    """Read only the bounded, allow-listed summaries. Closing discards even a late reply."""
    from threading import Event

    from beatneat.application.tray_logs import LogTail, read_logs

    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(words.LOG_PREVIEW())
    dialog.setAccessibleName(dialog.windowTitle())
    dialog.resize(650, 440)
    layout = QVBoxLayout(dialog)
    layout.addWidget(_note(words.LOG_SAFE()))
    preview = QPlainTextEdit()
    preview.setObjectName("diagnosticsPreviewText")
    preview.setAccessibleName(dialog.windowTitle())
    preview.setReadOnly(True)
    preview.setTabChangesFocus(True)
    preview.setPlainText(words.LOG_READ())
    layout.addWidget(preview)
    replies: SimpleQueue[LogTail | None] = SimpleQueue()
    cancelled = Event()
    poll = QTimer(dialog)

    def read() -> None:
        try:
            replies.put(read_logs(folder, cancelled))
        except Exception:
            replies.put(None)

    def receive() -> None:
        try:
            tail = replies.get_nowait()
        except Empty:
            return
        poll.stop()
        if cancelled.is_set():
            return
        if tail is None:
            preview.setPlainText(words.LOG_ERROR())
            return
        lines = [line.text for line in tail.lines]
        if tail.incomplete:
            lines.insert(0, words.LOG_INCOMPLETE())
        preview.setPlainText("\n".join(lines) or words.LOG_EMPTY())

    poll.timeout.connect(receive)
    dialog.finished.connect(lambda: cancelled.set())
    dialog.open()
    poll.start(40)
    Thread(target=read, daemon=True, name="log-summaries").start()


class ReportDialog(QDialog):
    """Save exactly the text on view, even if Health or Logs has since changed."""

    def __init__(self, parent: QWidget, text: str) -> None:
        super().__init__(parent)
        self.setObjectName("helpReport")
        self.setWindowTitle("Make a report for help")
        self.setAccessibleName(self.windowTitle())
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(670, 545)
        self._text = text
        self._replies: SimpleQueue[str] = SimpleQueue()
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._receive)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(10)
        layout.addWidget(_note(words.LOG_REPORT()))
        self.preview = QPlainTextEdit()
        self.preview.setAccessibleName("Full report preview")
        self.preview.setReadOnly(True)
        self.preview.setTabChangesFocus(True)
        self.preview.setPlainText(text)
        layout.addWidget(self.preview, 1)
        self.note = _note("BeatNeat saves a new text file on this computer and sends nothing.")
        layout.addWidget(self.note)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.save = QPushButton("Save the report…")
        self.save.setObjectName("primary")
        self.save.clicked.connect(self._choose)
        for button in (self.cancel, self.save):
            button.setAccessibleName(button.text())
            button.setMinimumSize(28, 28)
            actions.addWidget(button)
        layout.addLayout(actions)

    def reject(self) -> None:
        if not self._poll.isActive():
            super().reject()

    def _choose(self) -> None:
        target = _choose(self)
        if target is None:
            return
        if self.preview.toPlainText() != self._text:
            self.note.setText("The preview changed. Close this window and make a new report.")
            return
        self.note.setText("Saving the report…")
        self.save.setEnabled(False)
        self.cancel.setEnabled(False)
        Thread(
            target=_save,
            args=(target, self._text, self._replies),
            name="save-report",
            daemon=True,
        ).start()
        self._poll.start(40)

    def _receive(self) -> None:
        try:
            error = self._replies.get_nowait()
        except Empty:
            return
        self._poll.stop()
        if error:
            self.save.setEnabled(True)
            self.cancel.setEnabled(True)
            self.note.setText(error)
        else:
            self.accept()
