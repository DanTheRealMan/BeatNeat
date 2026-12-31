"""Review's Kept list (0.8.58).

The state segment's **Kept** shows the tracks you kept as they are (Keep as is, or Full Auto's
keep): their proposals left the queue, so they are listed here instead of in the proposal list,
newest first (``application.review_lists.read_kept_tracks``). Show in Library selects the track
there; Activity lists each keep. Read off the GUI thread in the desktop application. Nothing here
writes.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.review_lists import (
    KEPT_LIST_LIMIT,
    KeptTrack,
    count_kept_tracks,
    read_kept_tracks,
)
from beatneat.ui import messages_review
from beatneat.ui import review_messages as words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import attach_empty_state, remember_table_layout
from beatneat.ui.window_text import safe_status_error

_COLUMNS = ("Title", "Artist", "Album", "File", "Kept on", "Why")
# 0.8.59 (design decision 5A): what the empty list says once it was read.
EMPTY_TITLE = "Nothing kept as is yet"
EMPTY_TEXT = (
    "Keep as is on a proposal leaves the track's tags alone; the track is listed here and "
    "nothing is written."
)


def _when(value: object) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value or "")[:16]


class ReviewKeptView(QWidget):
    """The kept tracks, newest first (see the module)."""

    show_in_library_requested = Signal(str)
    activity_requested = Signal()
    undo_requested = Signal(str, str)

    def __init__(
        self,
        session_factory: Any,
        *,
        background: Callable[[], bool] = lambda: False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewKeptView")
        self.setAccessibleName("Tracks kept as they are")
        self._session_factory = session_factory
        self._background = background
        self._tracks: list[KeptTrack] = []
        # 0.8.59: the empty state shows only once a read succeeded (never while loading).
        self._read_once = False
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._on_read)
        self.runner.failed.connect(self._on_failed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.guidance = QLabel(messages_review.KEPT_HELP())
        self.guidance.setObjectName("reviewKeptGuidance")
        self.guidance.setWordWrap(True)
        self.guidance.setProperty("typeStyle", "caption")
        layout.addWidget(self.guidance)
        self.model = QStandardItemModel(0, len(_COLUMNS), self)
        self.model.setHorizontalHeaderLabels(list(_COLUMNS))
        self.table = QTableView()
        self.table.setObjectName("reviewKeptTable")
        self.table.setAccessibleName("Kept tracks, newest first")
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for column, width in enumerate((200, 160, 180, 220, 130)):
            self.table.setColumnWidth(column, width)
        remember_table_layout(self.table, session_factory, "review-kept-tracks")
        self.table.activated.connect(lambda _index: self.show_in_library())
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        layout.addWidget(self.table, 1)
        self.empty_state = attach_empty_state(
            self.table,
            lambda: EMPTY_TEXT if self._read_once else "",
            title=lambda: EMPTY_TITLE if self._read_once else "",
        )
        actions = QHBoxLayout()
        self.undo_button = QPushButton(messages_review.UNDO_KEEP())
        self.undo_button.setAccessibleName(messages_review.UNDO_KEEP())
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(self._undo_keep)
        actions.addWidget(self.undo_button)
        self.library_button = QPushButton(words.LIBRARY_MENU_LIBRARY())
        self.library_button.setObjectName("reviewKeptLibraryButton")
        self.library_button.setToolTip("Select the kept track in Library.")
        self.library_button.setEnabled(False)
        self.library_button.clicked.connect(self.show_in_library)
        actions.addWidget(self.library_button)
        self.activity_button = QPushButton(words.NAV_ACTIVITY())
        self.activity_button.setObjectName("reviewKeptActivityButton")
        self.activity_button.setProperty("kind", "quiet")
        self.activity_button.setToolTip("Open Activity: each keep is listed there.")
        self.activity_button.clicked.connect(self.activity_requested)
        actions.addWidget(self.activity_button)
        actions.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("reviewKeptStatus")
        self.status_label.setProperty("typeStyle", "caption")
        actions.addWidget(self.status_label)
        layout.addLayout(actions)

    @property
    def tracks(self) -> list[KeptTrack]:
        return self._tracks

    def load(self) -> None:
        """Read the kept tracks (off the GUI thread in the desktop application)."""

        factory = self._session_factory

        def work(_progress: object) -> tuple[list[KeptTrack], int]:
            with factory() as session:
                tracks = read_kept_tracks(session)
                full = len(tracks) >= KEPT_LIST_LIMIT
                return tracks, count_kept_tracks(session) if full else len(tracks)

        self.status_label.setText("Loading the kept tracks…")
        if self._background():
            if not self.runner.busy:
                self.runner.start("review_kept", work)
            return
        try:
            self._show(*work(None))
        except Exception as exc:  # an unreadable database says so; nothing else changes
            self._on_failed("review_kept", str(exc))

    @Slot(str, object)
    def _on_read(self, _phase: str, result: object) -> None:
        if isinstance(result, tuple):
            self._show(*result)

    @Slot(str, str)
    def _on_failed(self, _phase: str, message: str) -> None:
        self.status_label.setText("The kept tracks could not be read.")
        self.status_label.setToolTip(safe_status_error(message))

    def _show(self, tracks: list[KeptTrack], count: int) -> None:
        """The newest ``tracks`` of ``count`` kept ones."""

        self._tracks = tracks
        self._read_once = True
        self.table.setSortingEnabled(False)
        self.model.removeRows(0, self.model.rowCount())
        for track in tracks:
            path = Path(track.path)
            cells = (
                track.title or path.stem,
                track.artist or "",
                track.album or "",
                path.name,
                _when(track.kept_at),
                words.KEPT_TAGS()
                if track.reason
                == ("User chose to keep this recording unresolved; current tags retained.")
                else track.reason or "",
            )
            row = [QStandardItem(text) for text in cells]
            row[0].setData(track.path, Qt.ItemDataRole.UserRole)
            row[3].setToolTip(track.path)
            self.model.appendRow(row)
        self.table.setSortingEnabled(True)
        # 0.8.59: an empty list says so in its empty state, not in the status line too.
        self.status_label.setText(
            ""
            if not count
            else f"{count:,} kept tracks · the newest {KEPT_LIST_LIMIT:,}"
            if count > len(tracks)
            else f"{count:,} kept track{'' if count == 1 else 's'}"
        )
        self.empty_state.refresh()
        self._selection_changed()

    def _selected_path(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        value = self.model.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        return str(value) if value else None

    def _selection_changed(self, *_args: object) -> None:
        self.library_button.setEnabled(self._selected_path() is not None)
        self.undo_button.setEnabled(self._selected_keep() is not None)

    def _selected_keep(self) -> KeptTrack | None:
        path = self._selected_path()
        return next((row for row in self._tracks if row.path == path and row.decision_id), None)

    def _undo_keep(self) -> None:
        row = self._selected_keep()
        if row and row.decision_id:
            self.undo_requested.emit(row.path, row.decision_id)

    @Slot()
    def show_in_library(self) -> None:
        path = self._selected_path()
        if path is not None:
            self.show_in_library_requested.emit(path)


__all__ = ["ReviewKeptView"]
