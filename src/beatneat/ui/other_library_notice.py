"""One optional Home notice, first read after the dashboard paints."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from beatneat.application import other_library
from beatneat.ui.service_task import TaskRunner


class OtherLibraryNotice(QWidget):
    def __init__(self, folders: tuple[Path, Path]) -> None:
        super().__init__()
        self._folders = folders
        self._started = False
        self._item: other_library.OtherLibrary | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._text = QLabel()
        self._text.setTextFormat(Qt.TextFormat.PlainText)
        self._text.setObjectName("homeOtherLibrary")
        self._text.setAccessibleName("Other library")
        self._text.setWordWrap(True)
        layout.addWidget(self._text)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self._ask = QPushButton("Ask me at the next start")
        self._ask.setObjectName("homeAskNextStart")
        self._ask.clicked.connect(lambda: self._respond(ask=True))
        self._dismiss = QPushButton("Dismiss")
        self._dismiss.setObjectName("homeDismissOtherLibrary")
        self._dismiss.clicked.connect(lambda: self._respond(ask=False))
        for button in (self._ask, self._dismiss):
            button.setAccessibleName(button.text())
            button.setMinimumSize(24, 24)
            actions.addWidget(button)
        actions.addStretch()
        self.hide()

    def start(self) -> None:
        if not self._started:
            self._started = True
            folders = self._folders
            self._runner.start("check", lambda _: other_library.home_notice(*folders))

    def shutdown(self) -> None:
        self._started = True
        self._runner.close()

    def _respond(self, *, ask: bool) -> None:
        item = self._item
        if item and self._runner.start("save", lambda _: other_library.respond(item, ask=ask)):
            self.setEnabled(False)

    def _finished(self, phase: str, result: object) -> None:
        if phase == "save" or result is None:
            self._item = None
            self.hide()
            return
        self._item = result if isinstance(result, other_library.OtherLibrary) else None
        self._text.setText(self._item.text if self._item else str(result))
        self._ask.setVisible(self._item is not None)
        self._dismiss.setVisible(self._item is not None)
        self.show()

    def _failed(self, phase: str, message: str) -> None:
        self.setEnabled(True)
        if phase == "check":
            self._finished(phase, message)
        elif self._item:
            self._text.setText(f"{self._item.text} {message}")
