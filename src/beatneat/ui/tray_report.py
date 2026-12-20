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
        layout.addWidget(
            _note(
                "Read it first. This file includes versions, available health checks, backup "
                "and disk settings, and up to 500 log summaries before filtering."
            )
        )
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
