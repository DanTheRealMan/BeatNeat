"""Compact task rows and a persistent, independent database backup failure."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from beatneat.ui import messages_settings as words
from beatneat.ui.notices import show_notice
from beatneat.ui.page_parts import show_part


def _wrap(label: QLabel) -> None:
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
    label.setSizePolicy(policy)
    label.setMinimumWidth(1)


class CategoryLink(QPushButton):
    """A keyboard link whose label can take a second line with Help open or large type."""

    def __init__(self, caption: str) -> None:
        super().__init__()
        self.setAccessibleName(caption)
        self.setProperty("kind", "quiet")
        self.setProperty("actionIcon", "none")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        label = QLabel(caption)
        label.setProperty("categoryLink", True)
        label.setWordWrap(True)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 4, 4, 4)
        self.row.addWidget(label)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self.accessibleName()) + 16, 32)

    def minimumSizeHint(self) -> QSize:
        return QSize(80, 28)

    def heightForWidth(self, width: int) -> int:
        return max(32, self.row.heightForWidth(width))


def task_row(
    layout: QVBoxLayout, title: str, status: QLabel, actions: QHBoxLayout, *, first: bool = False
) -> None:
    """Keep the live status with its action, including when the text wraps."""
    row = QFrame()
    row.setObjectName("maintenanceTask")
    row.setProperty("divided", not first)
    row.setProperty("settingsTransparent", True)
    body = QHBoxLayout(row)
    body.setContentsMargins(0, 9, 0, 9)
    body.setProperty("maintenanceRow", True)
    actions.setProperty("maintenanceRow", True)
    body.setSpacing(8)
    copy = QVBoxLayout()
    copy.setSpacing(2)
    heading = QLabel(title)
    heading.setObjectName("maintenanceTaskName")
    _wrap(heading)
    copy.addWidget(heading)
    status.setProperty("taskNote", True)
    _wrap(status)
    copy.addWidget(status)
    body.addLayout(copy, 1)
    actions.setSpacing(8)
    body.addLayout(actions)
    layout.addWidget(row)


class BackupFailure(QFrame):
    """A retry opens the original destination chooser and confirmation again."""

    def __init__(self, backup: QPushButton) -> None:
        super().__init__()
        self.setObjectName("databaseBackupFailure")
        self.hide()
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setProperty("maintenanceRow", True)
        row.setSpacing(10)
        icon = QLabel("\u00d7")
        icon.setObjectName("backupFailureMark")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(20, 20)
        row.addWidget(icon)
        copy = QVBoxLayout()
        copy.setSpacing(2)
        self.heading = QLabel()
        self.heading.setObjectName("maintenanceTaskName")
        self.reason = QLabel()
        for label in (self.heading, self.reason):
            _wrap(label)
            copy.addWidget(label)
        row.addLayout(copy, 1)
        self.retry = QPushButton(words.RETRY_COPY())
        self.retry.clicked.connect(backup.click)
        self.details = QPushButton(words.SHOW_DETAILS())
        self.details.setProperty("kind", "quiet")
        self.details.clicked.connect(self._details)
        row.addWidget(self.retry)
        row.addWidget(self.details)

    def report(self, when: str, reason: str) -> None:
        self.heading.setText(words.FAILED_AT(time=when))
        self.reason.setText(reason)
        self.setAccessibleName(self.heading.text())
        self.setAccessibleDescription(reason)
        show_part(self, True)

    def _details(self) -> None:
        box = show_notice("box", self)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWindowTitle(words.DATABASE_COPY())
        box.setText(self.heading.text())
        box.setInformativeText(self.reason.text())
        box.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        box.open()
