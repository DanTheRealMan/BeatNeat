"""Lazy, keyboard-accessible summaries. Only Schedule needs a background read."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_status import ScheduledCheck, read_schedule
from beatneat.config import UserSettings
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_overviews import Overview, schedule
from beatneat.ui.settings_overviews.row import Row


def _fold(text: str) -> QToolButton:
    button = QToolButton()
    button.setProperty("settingsAdvancedToggle", True)
    button.setCheckable(True)
    button.setText(text)
    button.setAccessibleName(text)
    button.setMinimumSize(24, 24)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setArrowType(Qt.ArrowType.RightArrow)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.toggled.connect(
        lambda checked: button.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
    )
    return button


def _sentence(text: str) -> QLabel:
    label = QLabel()
    label.setObjectName("overviewLine")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


class OverviewPanel(QWidget):
    def __init__(
        self,
        spec: Overview,
        parent: QWidget,
        navigate: Callable[[Row], None],
        database: Path | None,
        explain_songs: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.spec = spec
        self._navigate = navigate
        self._database = database
        self._explain = explain_songs
        self._saved: UserSettings | None = None
        self._last: tuple[Row, ...] = ()
        self._body: QWidget | None = None
        self._advanced: QToolButton | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.toggle = _fold(spec.title())
        self.toggle.setObjectName("overview" + spec.title.context.split(".")[-1].capitalize())
        self._layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.toggle.toggled.connect(self._update)
        self._reader: TaskRunner | None = None
        self._timer = QTimer(self, interval=60000)
        if spec.title is msg.SCHEDULE:
            self._reader = TaskRunner(self, asked=False)
            self._reader.succeeded.connect(self._arrived)
            self._reader.failed.connect(self._failed)
            self._timer.timeout.connect(self._check_times)

    def set_saved(self, saved: UserSettings) -> None:
        if self._saved is not saved:
            self._saved = saved
            self._last = ()
            self._update()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._update()

    def hideEvent(self, event: QHideEvent) -> None:
        self.stop()
        super().hideEvent(event)

    def stop(self) -> None:
        self._timer.stop()
        if self._reader is not None:
            self._reader.discard()

    def _update(self) -> None:
        expanded = self.toggle.isChecked()
        if self._body is not None:
            self._body.setVisible(expanded)
        if not expanded or not self.isVisible() or self._saved is None:
            self.stop()
            return
        if self._reader is None or self._database is None:
            self._render(self.spec.rows(self._saved))
        else:
            self._render((Row("", msg.LOADING()),))
            self._check_times()
            self._timer.start()

    def _check_times(self) -> None:
        saved, database, reader = self._saved, self._database, self._reader
        if reader is None or saved is None or database is None:
            return

        def start() -> None:
            reader.start("schedule", lambda _: read_schedule(saved, database))

        reader.replace_when_idle(start)

    def _arrived(self, _phase: str, checks: tuple[ScheduledCheck, ...]) -> None:
        if self._saved is not None:
            self._render(schedule.rows(self._saved, checks))

    def _failed(self, _phase: str, _reason: str) -> None:
        if self._saved is not None:
            self._render(schedule.rows(self._saved, None))

    def _render(self, rows: tuple[Row, ...]) -> None:
        if self._last == rows:
            return
        self._last = rows
        more = self._advanced.isChecked() if self._advanced is not None else False
        if self._body is not None:
            self._body.hide()
            self._layout.removeWidget(self._body)
            self._body.deleteLater()
        self._body = QWidget()
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(8, 0, 8, 8)
        layout.addWidget(_sentence(msg.OVERVIEW_SAVED()))
        if self.spec.title is msg.ALBUMS and self._explain is not None:
            songs = QPushButton(msg.SONG_BUTTON())
            songs.setObjectName("explainSelectedSongs")
            songs.setMinimumHeight(24)
            songs.clicked.connect(self._explain)
            layout.addWidget(songs, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._lines(rows, False))
        self._advanced = None
        if any(row.advanced for row in rows):
            self._advanced = _fold(msg.ADVANCED())
            self._advanced.setAccessibleName(f"{self.spec.title()} · {msg.ADVANCED()}")
            layout.addWidget(self._advanced, 0, Qt.AlignmentFlag.AlignLeft)
            extra = self._lines(rows, True)
            layout.addWidget(extra)
            self._advanced.toggled.connect(extra.setVisible)
            self._advanced.setChecked(more)
            extra.setVisible(more)
        self._layout.addWidget(self._body)
        self._body.show()

    def _lines(self, rows: tuple[Row, ...], advanced: bool) -> QWidget:
        block = QWidget()
        grid = QGridLayout(block)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(0, 1)
        for index, row in enumerate(r for r in rows if r.advanced == advanced):
            label = _sentence(row.text)
            if not (row.field or row.control):
                grid.addWidget(label, index, 0, 1, 2)
                continue
            link = QPushButton(msg.OVERVIEW_OPEN())
            link.setMinimumSize(24, 24)
            link.setObjectName("overviewOpen_" + (row.field or row.control))
            link.setAccessibleName(f"{msg.OVERVIEW_OPEN()} · {row.text}")
            link.clicked.connect(partial(self._navigate, row))
            grid.addWidget(label, index, 0)
            grid.addWidget(link, index, 1)
        return block
