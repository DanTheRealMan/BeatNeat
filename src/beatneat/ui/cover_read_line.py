"""A link from Folder artwork to the existing whole-library cover read."""

from collections.abc import Callable

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from beatneat.ui import messages_joined_tools as msg
from beatneat.ui import review_messages as words
from beatneat.ui.operation_run_job import OperationRunJob


class CoverReadLine(QWidget):
    def __init__(self, job: OperationRunJob, open_read: Callable[[], None]) -> None:
        super().__init__()
        self.job = job
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.note = QLabel()
        self.note.setWordWrap(True)
        row.addWidget(self.note, 1)
        self.read = QPushButton()
        self.read.setObjectName("readRemainingCovers")
        self.read.setMinimumHeight(28)
        self.read.clicked.connect(open_read)
        row.addWidget(self.read)
        job.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        job = self.job
        current = job.active or job.can_continue
        self.note.setText(job.job.line() if current else msg.AFTER_SCAN())
        self.read.setText(words.TOOLS_CATALOG_COVER_FACTS_NAME() if current else msg.READ_REST())
