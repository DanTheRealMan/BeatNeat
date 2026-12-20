"""Review and confirm an exact lyrics-only write on a selected track."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.service_task import Progress, TaskRunner


class _Service(Protocol):
    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class LyricsDialog(QDialog):
    """Display provider text as plain text and write only on explicit confirmation."""

    changed = Signal()

    def __init__(
        self,
        service_factory: Callable[[], _Service],
        path: Path,
        *,
        write_blocker: Callable[[Sequence[Path]], str | None] = lambda _paths: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewLyricsDialog")
        self.setWindowTitle("Review lyrics")
        self.resize(620, 460)
        self._path = path
        self._service_factory = service_factory
        self._write_blocker = write_blocker
        self._confirmation_id: str | None = None
        self._operation_id: str | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh_buttons)

        layout = QVBoxLayout(self)
        track = QLabel(str(path), self)
        track.setTextFormat(Qt.TextFormat.PlainText)
        track.setWordWrap(True)
        track.setAccessibleName("Track path")
        layout.addWidget(track)
        self.source = QLabel(self)
        self.source.setTextFormat(Qt.TextFormat.PlainText)
        self.source.setAccessibleName("Lyrics source")
        self.source.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        layout.addWidget(self.source)
        self.lyrics = QPlainTextEdit(self)
        self.lyrics.setReadOnly(True)
        self.lyrics.setAccessibleName("Proposed lyrics")
        layout.addWidget(self.lyrics, 1)
        self.status = QLabel("LRCLIB receives the track's artist, title, album and duration.", self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Lyrics review status")
        layout.addWidget(self.status)

        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.lookup = QPushButton("Look up lyrics", self)
        self.write = QPushButton("Write lyrics", self)
        self.undo = QPushButton("Undo lyrics write", self)
        self.close_button = QPushButton("Close", self)
        for button in (self.lookup, self.write, self.undo, self.close_button):
            button.setMinimumHeight(24)
            button.setAutoDefault(False)
            actions.addWidget(button)
        self.write.setProperty("writeAction", True)
        self.lookup.clicked.connect(self._lookup)
        self.write.clicked.connect(self._confirm)
        self.undo.clicked.connect(self._undo)
        self.close_button.clicked.connect(self.reject)
        self._refresh_buttons()
        self.lookup.setFocus()

    @Slot()
    def _lookup(self) -> None:
        self._confirmation_id = None
        self.lyrics.clear()
        self.source.clear()
        self._start("review.lyrics.preview", {"path": str(self._path)}, "Looking up lyrics…")

    @Slot()
    def _confirm(self) -> None:
        if self._confirmation_id is not None:
            self._start(
                "review.lyrics.execute",
                {"path": str(self._path), "confirmation_id": self._confirmation_id},
                "Backing up the file and writing the reviewed lyrics…",
            )

    @Slot()
    def _undo(self) -> None:
        if self._operation_id is not None:
            self._start(
                "review.undo",
                {"operation_id": self._operation_id},
                "Restoring the verified backup…",
            )

    def _start(self, operation: str, arguments: dict[str, Any], status: str) -> None:
        reason = self._write_blocker((self._path,))
        if reason is not None:
            self.status.setText(reason)
            self._refresh_buttons()
            return
        service_factory = self._service_factory

        def work(_progress: Progress) -> dict[str, Any]:
            return service_factory().invoke(operation, arguments)

        if self._runner.start(operation, work):
            self.status.setText(status)

    @Slot()
    def _refresh_buttons(self) -> None:
        ready = not self._runner.busy
        self.lookup.setEnabled(ready and self._operation_id is None)
        self.write.setEnabled(ready and self._confirmation_id is not None)
        self.undo.setEnabled(ready and self._operation_id is not None)
        self.close_button.setEnabled(ready)

    @Slot(str, object)
    def _finished(self, operation: str, result: object) -> None:
        if not isinstance(result, dict):
            self._failed(operation, "The operation returned an unexpected result.")
            return
        if operation == "review.lyrics.preview":
            if result.get("status") == "ready":
                self._confirmation_id = str(result["confirmation_id"])
                self.source.setText(f"LRCLIB • {result['source_url']}")
                self.lyrics.setPlainText(str(result["lyrics"]))
                sidecar = result.get("sidecar")
                if isinstance(sidecar, dict):
                    self.lyrics.setPlainText(
                        f"{result['lyrics']}\n\nSynced lyrics\n{sidecar['synced_lyrics']}"
                    )
                    self.status.setText(
                        f"Write lyrics saves the tags and creates {sidecar['path']}. "
                        "Undo restores the previous tags and removes the created file."
                    )
                else:
                    self.status.setText(
                        "Read the proposed lyrics. Write lyrics saves them in the track's tags "
                        "and keeps a backup for Undo."
                    )
            else:
                self.status.setText("LRCLIB found no lyrics for this version of the track.")
        elif operation == "review.lyrics.execute":
            self._confirmation_id = None
            self._operation_id = str(result["operation_id"])
            sidecar = result.get("sidecar")
            self.status.setText(
                "Lyrics were written. The accompanying lyrics file needs recovery."
                if isinstance(sidecar, dict) and sidecar.get("status") == "recovery_required"
                else "Lyrics written and verified. The backup is ready for Undo."
            )
        else:
            self._operation_id = None
            self.status.setText("Restored the file from its verified backup.")
        self._refresh_buttons()
        if operation != "review.lyrics.preview":
            self.changed.emit()

    @Slot(str, str)
    def _failed(self, operation: str, message: str) -> None:
        if operation == "review.lyrics.execute":
            self._confirmation_id = None
        self.status.setText(message)
        self._refresh_buttons()

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()
