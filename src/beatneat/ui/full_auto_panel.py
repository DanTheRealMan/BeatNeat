"""Live, inspectable operator surface for Full Auto Processing."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO, Any, cast

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QResizeEvent, QStandardItem
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.full_auto_results import song_result
from beatneat.application.home_overview import plural
from beatneat.automation.full_auto_selection import PAGE
from beatneat.messages import display_time
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.album_notes import full_auto_album_notes
from beatneat.ui.join_status import display_status, recording_progress
from beatneat.ui.page_parts import show_part
from beatneat.ui.song_artists import recorded_artist_plan, song_artist_note
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.theme import SPACE
from beatneat.ui.window_text import folder_art_attention_notice

_FIELDS = (
    ("Title", "title"),
    ("Artist", "artist"),
    ("Album Artist", "album_artist"),
    ("Album", "album"),
    ("Album Date", "date"),
    ("Genre", "genre"),
    ("Composer", "composer"),
    ("Producer", "producer"),
    ("Publisher / Label", "publisher"),
    ("Artwork", "artwork"),
)


_ROOT = QModelIndex()


class _Queue(QAbstractTableModel):
    """Derive waiting cells from the frozen path list. Only changed cells need storage."""

    headers = ("#", "File", "Stage", "Decision", "Confidence", "State")

    def __init__(self, parent: QWidget, rows: dict[str, int]) -> None:
        super().__init__(parent)
        self.headers = ("#", auto.SONG(), auto.SORT(), auto.AUTO_WHY(), "Confidence", "State")
        self._rows = rows
        self._paths: list[str] = []
        self._order: list[int] = []
        self._changed: dict[int, dict[int, str]] = {}

    def begin(self, paths: tuple[Path, ...]) -> None:
        self.beginResetModel()
        self._paths = [str(path.absolute()) for path in paths]
        self._order = list(range(len(paths)))
        self._rows.clear()
        self._rows.update((path, row) for row, path in enumerate(self._paths))
        self._changed.clear()
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self._order)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.headers)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self.headers)
        ):
            return self.headers[section]
        return None

    def _text(self, number: int, column: int) -> str:
        if column == 0:
            return str(number + 1)
        if column == 1:
            return Path(self._paths[number]).name
        return self._changed.get(number, {}).get(
            column, ("Queued", auto.WAIT(), "—", "Waiting")[column - 2]
        )

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._order):
            return None
        number, column = self._order[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(number, column)
        if (role == Qt.ItemDataRole.UserRole and column == 0) or (
            role == Qt.ItemDataRole.ToolTipRole and column == 1
        ):
            return self._paths[number]
        if role == Qt.ItemDataRole.UserRole + 1:
            return self._text(number, 5).lower()
        return None

    def item(self, row: int, column: int) -> QStandardItem:
        """One detached snapshot for a detail view."""
        index = self.index(row, column)
        item = QStandardItem(str(index.data()))
        item.setData(index.data(Qt.ItemDataRole.UserRole), Qt.ItemDataRole.UserRole)
        return item

    def update_text(self, row: int, column: int, value: str) -> None:
        self._changed.setdefault(self._order[row], {})[column] = value
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.headers) - 1))

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        if not 0 <= column < len(self.headers) or not self._order:
            return
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        paths = [self._paths[self._order[index.row()]] for index in old]
        self._order.sort(
            key=lambda n: n if column == 0 else self._text(n, column),
            reverse=order == Qt.SortOrder.DescendingOrder,
        )
        self._rows.update((self._paths[n], row) for row, n in enumerate(self._order))
        self.changePersistentIndexList(
            old,
            [
                self.index(self._rows[path], index.column())
                for path, index in zip(paths, old, strict=True)
            ],
        )
        self.layoutChanged.emit()


class _ReasonTitle(QLabel):
    """Prefer one line up to the count, but still wrap in a narrow queue."""

    def sizeHint(self) -> QSize:
        return self.fontMetrics().size(Qt.TextFlag.TextSingleLine, self.text())


class _ReasonHeader(QFrame):
    """A spanned tree row needs an explicit height when its labels wrap."""

    def __init__(self, tree: QTreeWidget, group: QTreeWidgetItem) -> None:
        super().__init__(tree)
        self.setObjectName("fullAutoReason")
        self._group = group

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        # The tree's item padding sits outside the embedded frame.
        height = self.heightForWidth(event.size().width()) + 2 * SPACE[1]
        if height != self._group.sizeHint(0).height():
            self._group.setSizeHint(0, QSize(0, height))


class _ResultNote(QVBoxLayout):
    """Keep the heading and the wrapping explanation together as selection changes."""

    def __init__(self, heading: str, parent: QWidget) -> None:
        super().__init__()
        self.setSpacing(0)
        self.heading = QLabel(heading, parent)
        self.heading.setObjectName("fullAutoStudioSectionTitle")
        self.body = QLabel(parent)
        self.body.setObjectName("fullAutoStudioEvidence")
        for label in (self.heading, self.body):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.hide()
            self.addWidget(label)

    def set_explanation(self, text: str) -> None:
        self.body.setText(text)
        show_part(self.heading, bool(text))
        show_part(self.body, bool(text))


class FullAutoDecisionPanel(QFrame):
    """Proposal-like queue, decision detail, and recovery controls for Full Auto."""

    opened = Signal()
    review_requested = Signal(object)
    pause_requested = Signal()
    continue_requested = Signal()
    undo_requested = Signal(str)
    album_undo_requested = Signal(str)
    # 0.8.61: Cancel (asked by the controller) instead of Stop.
    cancel_requested = Signal()
    setup_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("fullAutoDecisionPanel")
        self.setAccessibleName(auto.ENABLE())
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._rows_by_path: dict[str, int] = {}
        self._events_by_path: dict[str, dict[str, Any]] = {}
        self._album_undo_by_path: dict[str, str] = {}
        self._split = ""
        self._results: IO[bytes] | None = None
        self._positions: list[int] = []
        self._part = 0
        self.totals = ""
        self.no_changes_applied = False
        self.failures = 0
        self._page_counts: Counter[str] = Counter()
        self._selection_size = 0
        self._controls_mode = "idle"
        self._setup_available = False
        self._build()
        self.hide()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setObjectName("fullAutoStudioIcon")
        set_action_icon(icon, "full auto", size=20)
        icon.setAccessibleName("Full Auto Process")
        self.back_button = QPushButton(auto.BACK_LIST())
        self.back_button.clicked.connect(self.hide)
        header.addWidget(self.back_button)
        header.addWidget(icon)
        title = self.title_label = QLabel(auto.ENABLE())
        title.setObjectName("fullAutoStudioTitle")
        header.addWidget(title)
        self.state_badge = QLabel("Idle")
        self.state_badge.setObjectName("fullAutoStudioState")
        self.state_badge.setProperty("state", "idle")
        self.state_badge.setAccessibleName("Full Auto state")
        header.addWidget(self.state_badge)
        self.needs_attention = False
        self.summary_label = QLabel("Choose exact Library tracks to begin.")
        self.summary_label.setObjectName("fullAutoStudioSummary")
        self.summary_label.setMinimumWidth(0)
        self.summary_label.setWordWrap(True)
        header.addStretch(1)
        self.progress = QProgressBar()
        self.progress.setObjectName("fullAutoStudioProgress")
        self.progress.setAccessibleName("Full Auto progress")
        self.progress.setTextVisible(True)
        self.progress.setFixedWidth(190)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.finished_at = QLabel()
        self.finished_at.setObjectName("fullAutoStudioFinished")
        self._show_time = False
        self.finished_at.hide()
        header.addWidget(self.finished_at)
        header.addWidget(self.progress)
        layout.addLayout(header)
        self.headline = QLabel()
        self.headline.setObjectName("fullAutoHeadline")
        self.headline.setWordWrap(True)
        self.headline.hide()
        layout.addWidget(self.headline)
        layout.addWidget(self.summary_label)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.pause_button = self._button("Pause", "pause", "Pause before the next track begins.")
        self.pause_button.clicked.connect(self.pause_requested.emit)
        controls.addWidget(self.pause_button)
        self.continue_button = self._button(
            "Continue", "play", "Continue with the remaining tracks after a pause or undo."
        )
        self.continue_button.clicked.connect(self.continue_requested.emit)
        controls.addWidget(self.continue_button)
        self.rewind_button = self._button(auto.BACK(), "back", auto.BACK())
        self.rewind_button.clicked.connect(self.rewind)
        controls.addWidget(self.rewind_button)
        self.undo_button = self._button(
            "Undo selected",
            "undo",
            "While paused, undo the selected track's verified automatic writes.",
        )
        # It writes files: the amber write button (only writes are amber).
        self.undo_button.setProperty("writeAction", True)
        self.undo_button.setProperty("kind", "write")
        self.undo_button.clicked.connect(self._request_selected_undo)
        self.run_undo_button = self._button(auto.UNDO_RUN(), "undo", auto.AUTO_UNDO_INFO())
        self.run_undo_button.setProperty("writeAction", True)
        self.run_undo_button.hide()
        header.insertWidget(header.count() - 2, self.run_undo_button)
        self.album_undo_button = self._button(
            "Undo album move", "undo", "Preview restoring all tracks in this completed album move."
        )
        self.album_undo_button.setObjectName("fullAutoAlbumUndoButton")
        self.album_undo_button.setProperty("writeAction", True)
        self.album_undo_button.setProperty("kind", "write")
        self.album_undo_button.clicked.connect(self._request_selected_album_undo)
        controls.addWidget(self.album_undo_button)
        # 0.8.61: Cancel (it asks first) replaces Stop, whose keep-the-rest is Pause's now.
        self.cancel_button = self._button(
            "Cancel…",
            "stop",
            "Finish the current track and forget the tracks not started; completed writes stay, "
            "with their Undo. It asks first.",
        )
        self.cancel_button.setObjectName("fullAutoCancelButton")
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        controls.addWidget(self.cancel_button)
        self.setup_button = self._button(
            "Open Library Settings",
            "settings",
            "Open the setting that enables Full Auto Processing.",
        )
        self.setup_button.clicked.connect(self.setup_requested.emit)
        controls.addWidget(self.setup_button)
        self.preview_button = self._button(auto.PREVIEW(), "search", auto.READY_NOTE())
        self.preview_button.hide()
        controls.addWidget(self.preview_button)
        controls.addStretch(1)
        controls.addWidget(self.undo_button)
        layout.addLayout(controls)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("fullAutoStudioSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.setMinimumHeight(180)

        queue_frame = QFrame()
        queue_frame.setObjectName("fullAutoStudioQueue")
        queue_layout = QVBoxLayout(queue_frame)
        queue_layout.setContentsMargins(0, 0, 6, 0)
        queue_layout.setSpacing(4)
        queue_heading = self.queue_heading = QLabel(auto.RESULTS())
        queue_heading.setObjectName("fullAutoStudioSectionTitle")
        parts = QHBoxLayout()
        parts.addWidget(queue_heading, 1)
        self.previous_part = QPushButton(auto.PREVIOUS())
        self.next_part = QPushButton(auto.NEXT())
        for button in (self.previous_part, self.next_part):
            button.setAccessibleName(button.text())
            button.setMinimumHeight(24)
            button.hide()
            parts.addWidget(button)
        self.previous_part.clicked.connect(lambda: self._show_part(self._part - 1))
        self.next_part.clicked.connect(lambda: self._show_part(self._part + 1))
        queue_layout.addLayout(parts)
        self.queue_model = _Queue(self, self._rows_by_path)
        self.queue_table = QTableView()
        self.queue_table.setObjectName("fullAutoStudioQueueTable")
        self.queue_table.setAccessibleName("Full Auto decision queue")
        self.queue_table.setModel(self.queue_model)
        for column in (0, 4, 5):
            self.queue_table.setColumnHidden(column, True)
        self.queue_table.setSortingEnabled(True)
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.setAlternatingRowColors(True)
        self.queue_table.verticalHeader().setVisible(False)
        self.queue_table.verticalHeader().setDefaultSectionSize(28)
        queue_header = self.queue_table.horizontalHeader()
        explain_cut_titles(queue_header)
        queue_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        queue_header.setStretchLastSection(True)
        queue_header.setSortIndicatorShown(True)
        queue_header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        for column, width in enumerate((42, 145, 100, 205, 90, 92)):
            self.queue_table.setColumnWidth(column, width)
        self.queue_table.selectionModel().currentRowChanged.connect(self._show_current_row)
        queue_layout.addWidget(self.queue_table, 1)
        self.groups = QTreeWidget(queue_frame)
        self.groups.setObjectName("fullAutoGroups")
        self.groups.setAccessibleName(auto.RESULTS())
        self.groups.setColumnCount(2)
        self.groups.setHeaderLabels([auto.SONG(), auto.ALBUM_FOUND()])
        self.groups.header().setStretchLastSection(False)
        self.groups.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.groups.setColumnWidth(1, 150)
        self.groups.setRootIsDecorated(False)
        self.groups.setIndentation(0)
        self.groups.setItemsExpandable(False)
        self.groups.setAlternatingRowColors(True)
        self.groups.currentItemChanged.connect(self._group_selection)
        self.groups.hide()
        queue_layout.addWidget(self.groups, 1)
        splitter.addWidget(queue_frame)

        detail_scroll = QScrollArea(splitter)
        detail_scroll.setObjectName("fullAutoDetailScroll")
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        detail_frame = QFrame()
        detail_frame.setObjectName("fullAutoStudioDetail")
        detail_layout = QVBoxLayout(detail_frame)
        detail_layout.setContentsMargins(10, 6, 8, 6)
        detail_layout.setSpacing(4)
        detail_header = QHBoxLayout()
        self.detail_title = QLabel("Decision details")
        self.detail_title.setObjectName("fullAutoStudioSectionTitle")
        self.detail_title.setMinimumWidth(0)
        self.detail_title.setWordWrap(True)
        detail_header.addWidget(self.detail_title)
        detail_header.addStretch(1)
        self.details = QPushButton(auto.DETAILS())
        self.details.setCheckable(True)
        self.details.toggled.connect(self._toggle_details)
        detail_header.addWidget(self.details)
        self.detail_evidence = QLabel("")
        self.detail_evidence.setObjectName("fullAutoStudioEvidence")
        self.detail_evidence.setWordWrap(True)
        self.detail_evidence.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_evidence.setAccessibleName("Full Auto decision evidence and review warnings")
        detail_layout.addLayout(detail_header)
        detail_layout.addWidget(self.detail_evidence)
        self.song_artists = QPlainTextEdit()
        self.song_artists.setReadOnly(True)
        self.song_artists.setTabChangesFocus(True)
        self.song_artists.setAccessibleName(words.FIELD_SONG_ARTISTS())
        self.song_artists.setMaximumHeight(90)
        self.song_artists.hide()
        detail_layout.addWidget(self.song_artists)
        notes = QVBoxLayout()
        notes.setSpacing(SPACE[3])
        self.decision = _ResultNote(auto.HELD_SONG(), detail_frame)
        self.match_note = _ResultNote(auto.RUN_MATCHING_TAGS(), detail_frame)
        notes.addLayout(self.decision)
        notes.addLayout(self.match_note)
        detail_layout.addLayout(notes)
        self.show_fields = QPushButton(auto.ALL_FIELDS(), detail_frame)
        self.show_fields.setMinimumHeight(28)
        self.show_fields.setCheckable(True)
        self.show_fields.setProperty("kind", "quiet")
        self.show_fields.toggled.connect(self._toggle_fields)
        self.show_fields.hide()
        detail_layout.addWidget(self.show_fields, 0, Qt.AlignmentFlag.AlignLeft)
        self.fields = QWidget(detail_frame)
        detail_grid = QGridLayout(self.fields)
        detail_grid.setContentsMargins(0, 0, 0, 0)
        detail_grid.setHorizontalSpacing(8)
        detail_grid.setVerticalSpacing(3)
        self._current_labels: dict[str, QLabel] = {}
        self._chosen_labels: dict[str, QLabel] = {}
        for row, (label, key) in enumerate(_FIELDS):
            name = QLabel(label)
            name.setObjectName("fullAutoStudioFieldName")
            detail_grid.addWidget(name, row, 0)
            current = QLabel("—")
            current.setObjectName("fullAutoStudioCurrent")
            current.setMinimumWidth(0)
            current.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            detail_grid.addWidget(current, row, 1)
            arrow = QLabel("→")
            arrow.setObjectName("fullAutoStudioArrow")
            detail_grid.addWidget(arrow, row, 2)
            chosen = QLabel("—")
            chosen.setObjectName("fullAutoStudioChosen")
            chosen.setProperty("decisionState", "idle")
            chosen.setMinimumWidth(0)
            chosen.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            detail_grid.addWidget(chosen, row, 3)
            self._current_labels[key] = current
            self._chosen_labels[key] = chosen
        detail_grid.setColumnStretch(1, 1)
        detail_grid.setColumnStretch(3, 1)
        detail_layout.addWidget(self.fields)
        detail_layout.addStretch(1)
        self.activity_feed = QListWidget()
        self.activity_feed.setObjectName("fullAutoStudioActivity")
        self.activity_feed.setAccessibleName("Full Auto activity feed")
        self.activity_feed.setMaximumHeight(70)
        detail_layout.addWidget(self.activity_feed)
        self.companion_paths = QPlainTextEdit()
        self.companion_paths.setReadOnly(True)
        self.companion_paths.setAccessibleName("Proposed song and companion paths")
        self.companion_paths.setTabChangesFocus(True)
        self.companion_paths.setMaximumHeight(90)
        self.companion_paths.hide()
        detail_layout.addWidget(self.companion_paths)
        detail_scroll.setWidget(detail_frame)
        splitter.addWidget(detail_scroll)
        splitter.setSizes((700, 420))
        layout.addWidget(splitter, 1)
        self._set_controls("idle")

    @staticmethod
    def _button(text: str, icon_key: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        set_action_icon(button, icon_key, size=16)
        button.setToolTip(tooltip)
        button.setAccessibleName(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def begin(self, paths: tuple[Path, ...]) -> None:
        """Open immediately and snapshot the exact requested queue."""

        self.needs_attention = False
        self.no_changes_applied = False
        self.totals = ""
        self.failures = 0
        self._selection_size = len(paths)
        self._page_counts.clear()
        self._reset_result()
        self._setup_available = False
        self.run_undo_button.hide()
        self._split = ""
        self._rows_by_path.clear()
        self._events_by_path.clear()
        self._album_undo_by_path.clear()
        self.title_label.setText(auto.TITLE(songs=auto.SONGS(n=len(paths))))
        self.details.setChecked(False)
        self.previous_part.hide()
        self.next_part.hide()
        self._positions.clear()
        if self._results:
            self._results.close()
            self._results = None
        self.queue_model.begin(paths[:PAGE])
        self.activity_feed.clear()
        self.activity_feed.hide()
        self.song_artists.clear()
        self.song_artists.hide()
        self.companion_paths.hide()
        self.progress.setRange(0, max(1, len(paths)))
        self.progress.setValue(0)
        self.progress.setFormat(f"0 / {len(paths):,}")
        self._set_state("Preparing", "running")
        self.summary_label.setText(auto.PREPARE(songs=auto.SONGS(n=len(paths))))
        self._set_controls("running")
        self.opened.emit()
        self.show()
        if paths:
            self._select_row(0)

    def show_blocked(self, reason: str, *, setup_available: bool = False) -> None:
        self._reset_result()
        self._setup_available = setup_available
        self._set_state("Setup Needed" if setup_available else "Unavailable", "blocked")
        self.summary_label.setText(reason)
        self._append_activity(f"Setup needed · {reason}")
        self._set_controls("blocked")
        self.show()

    def refresh_setup(self, reason: str | None) -> None:
        """A settings save may clear the blocker. Only a fresh click starts a preview."""
        if not self._setup_available or self._controls_mode not in {"blocked", "ready"}:
            return
        if reason:
            if self._controls_mode == "ready":
                self.show_blocked(reason, setup_available=True)
            else:
                self.summary_label.setText(reason)
            return
        if self._controls_mode == "blocked":
            self._set_state(auto.AUTO_READY(), "ready")
            self.summary_label.setText(auto.READY_NOTE())
            self.activity_feed.clear()
            self._set_controls("ready")

    def set_pausing(self) -> None:
        self._set_state("Pausing", "attention")
        self.summary_label.setText("Finishing the active track, then pausing at a safe boundary…")
        self._set_controls("pausing")

    def set_paused(self, *, waiting_on_server: bool = False) -> None:
        self._reset_result()
        self._set_state("Paused", "attention")
        self.summary_label.setText(
            "Paused safely. Continue processes the remaining tracks. Cancel ends this run."
            if waiting_on_server
            else auto.RESUME()
        )
        if self._split:
            self.summary_label.setText(auto.SPLIT_PAUSED(albums=self._split))
        self._append_activity("Paused at a safe per-track boundary.")
        self._set_controls("server_paused" if waiting_on_server else "paused")

    def show_paused_after_restart(
        self, left: tuple[Path, ...], *, done: int, total: int, on_server: bool = False
    ) -> None:
        """0.8.62: a batch an earlier session paused (its tracks left kept on disk): the queue
        lists the tracks left, and Continue asks you to confirm them again. Round 3
        (``on_server``): a run paused on the automation server, which Continue goes on with."""

        self.begin(left)
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(min(done, total))
        self.progress.setFormat(f"{done:,} / {total:,}")
        self._reset_result()
        self._set_state("Paused", "attention")
        where = " on the background server" if on_server else ""
        self.summary_label.setText(
            f"Paused{where} · {done:,} of {total:,} tracks done. Continue asks you to confirm "
            f"the {len(left):,} tracks left. Cancel ends this run."
        )
        self._append_activity("Paused at a safe per-track boundary before BeatNeat closed.")
        self._set_controls("server_paused" if on_server else "paused")

    def set_running(self) -> None:
        self._set_state("Running", "running")
        self.summary_label.setText("Automatic decisions and verified writes are continuing…")
        self._append_activity("Continued with the remaining queue.")
        self._set_controls("running")

    def set_cancelling(self) -> None:
        self._set_state("Cancelling", "attention")
        self.summary_label.setText(
            "Cancelling after the active track; completed writes remain undoable."
        )
        self._set_controls("stopping")

    # Before 0.8.61 the batch's second control was Stop; its end is a Cancel now.
    set_stopping = set_cancelling

    def set_ending(self) -> None:
        self._set_state("Cancelling", "attention")
        self.summary_label.setText("Ending the paused run. Completed writes remain undoable.")
        self._set_controls("ending")

    def _show_part(self, index: int) -> None:
        if not self._results or not 0 <= index < len(self._positions):
            return
        self._part = index
        self._results.seek(self._positions[index])
        paths, items = json.loads(self._results.readline())
        self._events_by_path.clear()
        self.queue_model.begin(tuple(Path(path) for path in paths))
        for item in items:
            self.apply_event(
                {**item, "event": "track_failed" if item.get("error") else "track_completed"}
            )
        self.previous_part.setEnabled(index > 0)
        self.next_part.setEnabled(index + 1 < len(self._positions))
        self._select_row(0)
        if self._controls_mode == "finished":
            self._group_results()

    def set_finished(self, result: dict[str, Any]) -> None:
        if len(self._positions) > 1:
            self.previous_part.show()
            self.next_part.show()
            self._show_part(len(self._positions) - 1)
        self.run_undo_button.setVisible(
            bool(
                result.get("operation_id")
                and (
                    result.get("applied_count")
                    or any(
                        item.get("artwork_operation_ids")
                        or item.get("filename_operation_id")
                        or item.get("metadata_operation_id")
                        for item in result.get("items", [])
                        if isinstance(item, dict)
                    )
                )
            )
        )
        self._album_undo_by_path = {
            move["source"]: group["group_id"]
            for group in result.get("album_undo_groups", [])
            for move in group["moves"]
        }
        if message := result.get("album_undo_message"):
            self._append_activity(str(message))
        partial_plex = 0
        position_reviews: set[str] = set()
        applied_plex_reviews: set[str] = set()
        for item in result.get("items", []):
            if not isinstance(item, dict):
                continue
            # The final result also arrives when a server did not send a live event.
            if item.get("song_artists"):
                path = str(item.get("path", ""))
                if path in self._rows_by_path:
                    self._events_by_path.setdefault(path, {"path": path, "state": "waiting"})[
                        "song_artists"
                    ] = item["song_artists"]
                    if self._rows_by_path[path] == self.queue_table.currentIndex().row():
                        self._render_detail(self._events_by_path[path])
            if item.get("release_position_review_required"):
                position_reviews.add(str(item.get("path", "")))
            if item.get("plex_review_required"):
                applied_plex_reviews.add(str(item.get("target_path") or item.get("path", "")))
            self.apply_event(
                {**item, "event": "track_failed" if item.get("error") else "track_completed"}
            )
            partial_plex += item.get("outcome") == "no_changes_plex_partially_synchronized"
        count = int(result.get("count", 0))
        applied = int(result.get("applied_count", 0))
        failed = int(result.get("failed_count", 0))
        no_changes = int(result.get("no_change_count", 0))
        retry_queued = int(result.get("provider_retry_queued_count", 0))
        history = result.get("media_server_summary")
        companions = int(result.get("companion_review_count", 0))
        cues = int(result.get("cue_sheet_hold_count", 0))
        manual_review = int(result.get("manual_release_review_count", 0))
        unresolved = int(result.get("unresolved_count", 0))
        recovery_capacity = int(result.get("recovery_capacity_required_count", 0))
        kept_as_is = int(result.get("verified_as_is_count", 0)) + int(
            result.get("kept_source_version_count", 0)
        )
        # 0.7.19: album changed but the previous album's cover is still embedded.
        stale_covers = int(result.get("artwork_stale_count", 0))
        # 0.7.64: reviewed covers (artwork_choices, API/MCP/CLI) that were not embedded.
        choices_not_applied = int(result.get("artwork_choice_not_applied_count", 0) or 0)
        # 0.7.65: approved album changes that were not written (their cover failed).
        albums_deferred = int(result.get("album_change_deferred_count", 0) or 0)
        # 0.7.65 (C8): held tracks whose reviewed cover was embedded on its own.
        covers_on_hold = int(result.get("artwork_embedded_on_hold_count", 0) or 0)
        # 0.7.72: tracks held whole for a reviewer's cover (their best cover is a store graphic).
        store_graphic_held = int(result.get("store_graphic_cover_held_count", 0) or 0)
        # 0.7.20: tags written with real punctuation instead of filename-safe look-alikes.
        lookalike_repairs = int(result.get("lookalike_punctuation_repaired", 0))
        # 0.7.43: written tracks in mixed-album folders whose folder art Plex shows everywhere.
        folder_art_notice = folder_art_attention_notice(result.get("folder_art_attention"))
        cancelled = bool(result.get("cancelled", False))
        self.progress.setValue(min(count, self.progress.maximum()))
        self.progress.setFormat(f"{count:,} / {self.progress.maximum():,}")
        # Only one outcome per selected path. Additional notices below may overlap.
        answered = {
            str(item["path"]): item
            for item in result.get("items", ())
            if isinstance(item, dict) and item.get("path")
        }
        missing = 0
        partial = 0
        reported_failed = failed
        if result.get("paged") and self._page_counts:
            applied = self._page_counts["written"]
            no_changes = self._page_counts["unchanged"]
            failed = self._page_counts["failed"]
            partial = self._page_counts["partial"]
            checked = self._page_counts.total() - partial
            missing = max(0, self._selection_size - checked)
            count = checked + missing
        elif not result.get("paged") and (answered or result.get("cancelled") or "items" in result):
            applied = no_changes = failed = 0
            for path, row in self._rows_by_path.items():
                if path not in answered:
                    missing += 1
                    self.queue_model.update_text(row, 2, auto.NOT_STARTED())
                    self.queue_model.update_text(row, 3, auto.NOT_STARTED())
                    self.queue_model.update_text(row, 5, auto.SKIPPED())
                    continue
                category = song_result(answered[path])
                applied += category == "written"
                failed += category == "failed"
                partial += category == "written" and bool(answered[path].get("error"))
                no_changes += category == "unchanged"
            count = len(self._rows_by_path)
        elif self._selection_size > count:
            missing = self._selection_size - count
            count += missing
        held = max(0, count - missing - applied - no_changes - failed)
        self.failures = failed = max(reported_failed, failed + partial)
        self.totals = " · ".join(
            value
            for value in (
                auto.RUN_CHECKED(count=count - missing),
                auto.RUN_WRITTEN(count=applied),
                auto.RUN_SAME(count=no_changes) if no_changes else "",
                auto.RUN_HELD(count=held) if held else "",
                auto.RUN_FAILED(count=failed) if failed else "",
                auto.UNFINISHED(count=str(missing)) if missing else "",
            )
            if value
        )
        self._split = ", ".join(result.get("split_albums", ()))
        # A batch can finish while some tracks still need a decision. The
        # counters overlap, so never add these up as a number of songs.
        self.needs_attention = bool(
            self._split
            or missing
            or failed
            or unresolved
            or manual_review
            or retry_queued
            or recovery_capacity
            or result.get("playlist_review_hold_count")
            or result.get("reviewer_hold_count")
            or result.get("reviewer_decision_stale_count")
            or result.get("reviewer_decision_pending_count")
            or result.get("cover_retry_pending_count")
            or result.get("source_recovery_required_count")
            or result.get("media_server_review_count")
            or held
            or any(answer.get("error") or answer.get("path_kept") for answer in answered.values())
            or partial_plex
            or position_reviews
            or applied_plex_reviews
            or stale_covers
            or choices_not_applied
            or albums_deferred
            or store_graphic_held
            or companions
            or cues
            or history
        )
        self._set_state(
            "Cancelled" if cancelled else "Attention" if self.needs_attention else "Completed",
            "attention" if cancelled or self.needs_attention else "ok",
        )
        self.finished_at.setText(auto.RUN_TIME(time=display_time(datetime.now().astimezone())))
        self._show_time = not cancelled
        self._fit_header()
        self.progress.hide()
        self.headline.setText(self.totals)
        self.headline.show()
        self.no_changes_applied = (
            count > 0
            and not applied
            and not result.get("applied_count")
            and not failed
            and not missing
            and not cancelled
            and not covers_on_hold
        )
        self.summary_label.setText(
            (auto.NO_FILE() if self.no_changes_applied else "")
            + (" " + auto.RETRY_SONGS(n=retry_queued) if retry_queued else "")
            + (" " + auto.SPLIT(albums=self._split) if self._split else "")
            + (f" · {history}" if history else "")
            + (f" · {companions:,} need companion confirmation" if companions else "")
            + (f" · {cues:,} paths held for cue sheets" if cues else "")
            + (f" · {kept_as_is:,} kept as is" if kept_as_is else "")
            + (f" · {partial_plex:,} partial Plex repairs need review" if partial_plex else "")
            + (f" · {len(position_reviews):,} numbering reviews needed" if position_reviews else "")
            + (
                f" · {len(applied_plex_reviews):,} applied tracks need Plex review"
                if applied_plex_reviews
                else ""
            )
            + (
                f" · {stale_covers:,} kept the previous album's cover (artwork retry)"
                if stale_covers
                else ""
            )
            + (
                f" · {plural(choices_not_applied, 'reviewed cover')} not embedded"
                if choices_not_applied
                else ""
            )
            + (
                f" · {plural(albums_deferred, 'album change')} deferred, "
                "cover unavailable (not written)"
                if albums_deferred
                else ""
            )
            + (
                f" · {plural(covers_on_hold, 'held track')} got "
                f"{'its' if covers_on_hold == 1 else 'their'} reviewed cover (cover only)"
                if covers_on_hold
                else ""
            )
            + (
                f" · {store_graphic_held:,} held whole for a cover (store graphic; nothing written)"
                if store_graphic_held
                else ""
            )
            + (
                f" · {lookalike_repairs:,} look-alike punctuation tags repaired"
                if lookalike_repairs
                else ""
            )
            + (f" · {folder_art_notice}" if folder_art_notice else "")
            + (" · remaining tracks unchanged" if cancelled else "")
        )
        self.summary_label.setText(self.summary_label.text().lstrip(" ·"))
        self.summary_label.setVisible(bool(self.summary_label.text()))
        self._append_activity(self.totals)
        self._append_activity(self.summary_label.text())
        for note in full_auto_album_notes(result):
            self._append_activity(note)
        self._set_controls("finished")
        if not cancelled and not missing:
            self._group_results()

    def set_failed(self, message: str) -> None:
        self._set_state("Attention", "error")
        self.summary_label.setText(message)
        self._append_activity(f"Ended safely · {message}")
        self._set_controls("finished")

    def apply_event(self, event: object) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("event", ""))
        path = str(event.get("path", ""))
        if kind == "part_started":
            self._events_by_path.clear()
            self.queue_model.begin(event["paths"])
            self._select_row(0)
            return
        if kind == "part_finished":
            for item in event["items"]:
                self._page_counts[song_result(item)] += 1
                if item.get("error") and _written(item):
                    self._page_counts["partial"] += 1
            # Display data only, never authority for an Undo. Keep one page in memory.
            if not self._results:
                self._results = TemporaryFile()  # noqa: SIM115 - shared by page changes
                self.destroyed.connect(lambda _=None, stream=self._results: stream.close())
            self._results.seek(0, 2)
            self._positions.append(self._results.tell())
            data = json.dumps((tuple(self._rows_by_path), event["items"]), default=str)
            self._results.write(data.encode("utf-8") + b"\n")
            return
        if kind == "batch_paused":
            self.set_paused()
            return
        if kind == "batch_resumed":
            self.set_running()
            return
        if kind == "folder_art_attention":
            # 0.7.43: a notice only; nothing is quarantined automatically.
            self._append_activity(str(event.get("message", "")))
            return
        if kind == "plex_progress":
            if event.get("background") is True:
                # A background path-stable wave overlaps later writes; the track progress stays
                # in charge and the wave's start and finish events reach the activity log.
                return
            completed = event.get("completed")
            total = event.get("total")
            lane = str(event.get("plex_lane", "plex")).replace("_", " ").title()
            message = str(event.get("message", "Synchronizing exact Plex tracks"))
            self._set_state("Syncing Plex", "running")
            if isinstance(completed, int) and isinstance(total, int) and total > 0:
                self.progress.setRange(0, total)
                self.progress.setValue(completed)
                self.progress.setFormat(f"Plex · {lane} · {completed:,} / {total:,}")
            self.summary_label.setText(f"{lane} · {message}")
            self._append_activity(self.summary_label.text())
            return
        if path and path in self._rows_by_path:
            state = self._events_by_path.setdefault(path, {"path": path, "state": "waiting"})
            state.update(cast(dict[str, Any], event))
            if kind == "artwork_applied" or event.get("artwork_embedded"):
                proposed = state.get("proposed")
                cover = proposed.get("artwork") if isinstance(proposed, dict) else None
                if (
                    isinstance(proposed, dict)
                    and isinstance(cover, dict)
                    and cover.get("dimensions") == "dimensions pending validation"
                ):
                    state["proposed"] = {**proposed, "artwork": {**cover, "dimensions": None}}
            row = self._rows_by_path[path]
            stage, decision, status = self._queue_words(kind, event)
            if stage:
                self.queue_model.update_text(row, 2, stage)
            if decision:
                self.queue_model.update_text(row, 3, decision)
            confidence = event.get("confidence")
            if isinstance(confidence, (float, int)):
                self.queue_model.update_text(row, 4, f"{float(confidence):.0%}")
            if status:
                self.queue_model.update_text(row, 5, status)
            if kind in {"track_started", "decision_proposed", "decision_approved"}:
                self._select_row(row)
            if self.queue_table.currentIndex().row() == row:
                self._render_detail(state)
        completed = event.get("completed")
        total = event.get("total")
        if isinstance(completed, int) and isinstance(total, int) and total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(completed)
            eta_seconds = event.get("eta_seconds")
            eta_suffix = (
                f" · ETA {_compact_duration(float(eta_seconds))}"
                if isinstance(eta_seconds, (int, float))
                and not isinstance(eta_seconds, bool)
                and eta_seconds > 0
                and completed < total
                else ""
            )
            self.progress.setFormat(f"{completed:,} / {total:,}{eta_suffix}")
        message_value = event.get("message")
        if isinstance(message_value, str) and message_value:
            shown = recording_progress(kind, completed, total, message_value)
            self.summary_label.setText(shown)
            self._append_activity(shown)

    def run_restored(self) -> None:
        self.run_undo_button.hide()
        self._album_undo_by_path.clear()
        for path, state in self._events_by_path.items():
            if _written(state):
                self.queue_model.update_text(self._rows_by_path[path], 2, auto.RESTORED())
                self.queue_model.update_text(self._rows_by_path[path], 3, auto.OLD())
                state.update(
                    decision_state="undone",
                    applied=False,
                    outcome="undone",
                    metadata_operation_id=None,
                    filename_operation_id=None,
                    artwork_operation_ids=[],
                )
        self._reset_result()
        self._set_state(auto.RESTORED(), "ok")
        self.summary_label.setText(auto.RUN_RESTORED())
        self._set_controls("finished")
        self._toggle_details(False)

    def mark_undoing(self, path: str) -> None:
        row = self._rows_by_path.get(path)
        if row is None:
            return
        self.queue_model.update_text(row, 5, "Undoing")
        self.summary_label.setText(f"Undoing verified changes for {Path(path).name}…")
        self.undo_button.setEnabled(False)

    def mark_undone(self, path: str) -> None:
        state = self._events_by_path.get(path)
        if state is not None:
            state["state"] = "undone"
            state["metadata_operation_id"] = None
            state["filename_operation_id"] = None
            state["artwork_operation_ids"] = []
        row = self._rows_by_path.get(path)
        if row is not None:
            self.queue_model.update_text(row, 5, "Undone")
            self.queue_model.update_text(row, 3, "Restored previous file")
            self._select_row(row)
        self.summary_label.setText(
            f"Restored {Path(path).name}; the remaining queue is still paused."
        )
        self._append_activity(self.summary_label.text())
        self._set_controls(self._controls_mode)

    def selected_event(self) -> dict[str, Any] | None:
        index = self.queue_table.currentIndex()
        if not index.isValid():
            return None
        path = self.queue_model.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
        return self._events_by_path.get(str(path), {"path": str(path), "state": "waiting"})

    def rewind(self) -> None:
        current = self.queue_table.currentIndex().row()
        for row in range(current - 1, -1, -1):
            state = self.queue_model.item(row, 5).text().lower()
            if state in {"applied", "completed", "attention", "undone"}:
                self._select_row(row)
                self._append_activity(f"Rewound to {self.queue_model.item(row, 1).text()}.")
                return

    def _request_selected_undo(self) -> None:
        event = self.selected_event()
        if event is None:
            return
        path = str(event.get("path", ""))
        if path:
            self.undo_requested.emit(path)

    def _request_selected_album_undo(self) -> None:
        event = self.selected_event() or {}
        group = self._album_undo_by_path.get(str(event.get("path", "")))
        if group is not None:
            self.album_undo_requested.emit(group)

    def album_undo_finished(self, group_id: str) -> None:
        self._album_undo_by_path = {
            path: group for path, group in self._album_undo_by_path.items() if group != group_id
        }
        self._set_controls(self._controls_mode)

    def _show_current_row(self, current: object, _previous: object) -> None:
        row = cast(Any, current).row()
        if row < 0:
            return
        path = self.queue_model.item(row, 0).data(Qt.ItemDataRole.UserRole)
        state = self._events_by_path.get(str(path), {"path": str(path), "state": "waiting"})
        if state is not None:
            self._render_detail(state)
        self._set_controls(self._controls_mode)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_header()

    def _fit_header(self) -> None:
        controls = (self.back_button, self.title_label, self.state_badge)
        # Leave room for the icon, layout gaps and edge padding. Keep the full
        # accessible name even when a translation needs the shorter button.
        width = sum(widget.sizeHint().width() for widget in controls) + 108
        undo = self.run_undo_button
        if not undo.isHidden():
            metrics = undo.fontMetrics()
            chrome = undo.sizeHint().width() - metrics.horizontalAdvance(undo.text())
            full = undo.accessibleName()
            width += chrome + metrics.horizontalAdvance(full)
            undo.setText(full if self.width() >= width else auto.AUTO_UNDO())
        self.finished_at.setVisible(
            self._show_time and self.width() >= width + self.finished_at.sizeHint().width()
        )
        self.state_badge.setToolTip(self.finished_at.text() if self._show_time else "")

    def _reset_result(self) -> None:
        self._show_time = False
        self.state_badge.setToolTip("")
        self.progress.show()
        self.finished_at.hide()
        self.headline.hide()
        self.summary_label.show()
        self.queue_heading.show()
        self.queue_table.show()
        self.groups.hide()
        self.groups.clear()
        self.fields.show()
        self.show_fields.hide()
        self.decision.set_explanation("")
        self.match_note.set_explanation("")

    def _toggle_fields(self, shown: bool) -> None:
        self.fields.setVisible(shown)
        self.show_fields.setText(auto.FEWER_FIELDS() if shown else auto.ALL_FIELDS())

    def _group_selection(self, item: QTreeWidgetItem | None) -> None:
        if item is None:
            return
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path in self._rows_by_path:
            self._select_row(self._rows_by_path[path])
            self._render_detail(self._events_by_path[path])

    def _group_results(self) -> None:
        # One bounded page. The table still owns selection and the existing Undo checks.
        self.groups.clear()
        events = self._events_by_path
        if not events or not all(song_result(event) == "left_out" for event in events.values()):
            self.groups.hide()
            self.queue_table.show()
            self.queue_heading.show()
            self._toggle_details(False)
            return
        rows: dict[str, list[str]] = {}
        for path, event in events.items():
            reason = str(event.get("outcome") or "left_out")
            rows.setdefault(reason, []).append(path)
        following = self.queue_table.hasFocus()
        self.queue_heading.hide()
        self.groups.show()
        if following:
            self.groups.setFocus()
        self.queue_table.hide()
        for reason, paths in rows.items():
            event = events[paths[0]]
            stage, detail, _ = self._queue_words(
                "track_failed" if event.get("error") else "track_completed", event
            )
            caption, note = {
                "manual_release_review": (auto.UNCERTAIN_ALBUM(), auto.CHECK_ALBUM()),
                "moderate_evidence_skipped": (auto.SOME_FIELDS(), auto.FIELDS_WAIT()),
                "provider_retry_queued": (auto.NO_ANSWER(), auto.RETRY_HELP()),
            }.get(reason, (stage, detail if len(paths) == 1 else ""))
            count = f" · {auto.SONGS(n=len(paths))}"
            group = QTreeWidgetItem(self.groups)
            group.setData(0, Qt.ItemDataRole.AccessibleTextRole, caption + count)
            group.setFlags(Qt.ItemFlag.ItemIsEnabled)
            group.setFirstColumnSpanned(True)
            header = _ReasonHeader(self.groups, group)
            layout = QHBoxLayout(header)
            layout.setContentsMargins(10, 4, 8, 4)
            labels = QVBoxLayout()
            labels.setSpacing(1)
            heading = QHBoxLayout()
            heading.setSpacing(0)
            title = _ReasonTitle(caption)
            title.setTextFormat(Qt.TextFormat.PlainText)
            title.setObjectName("fullAutoStudioSectionTitle")
            title.setWordWrap(True)
            title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            heading.addWidget(title)
            total = QLabel(count)
            total.setTextFormat(Qt.TextFormat.PlainText)
            total.setObjectName("fullAutoStudioEvidence")
            heading.addWidget(total, 0, Qt.AlignmentFlag.AlignBottom)
            heading.addStretch()
            labels.addLayout(heading)
            if note:
                explanation = QLabel(note)
                explanation.setObjectName("fullAutoStudioEvidence")
                explanation.setTextFormat(Qt.TextFormat.PlainText)
                explanation.setWordWrap(True)
                labels.addWidget(explanation)
            layout.addLayout(labels, 1)
            if reason in {"manual_release_review", "moderate_evidence_skipped"}:
                review = QPushButton(auto.OPEN_GROUP())
                review.setMinimumHeight(28)
                review.setAccessibleName(f"{review.text()} · {caption}")
                targets = tuple(map(Path, paths))
                review.clicked.connect(
                    lambda _checked=False, songs=targets: self.review_requested.emit(songs)
                )
                layout.addWidget(review)
            self.groups.setItemWidget(group, 0, header)
            for path in paths:
                proposed = events[path].get("proposed") or {}
                found = ", ".join(str(proposed[k]) for k in ("album", "date") if proposed.get(k))
                item = QTreeWidgetItem(
                    group,
                    [
                        Path(path).name,
                        found or (auto.NO_REPLY() if reason == "provider_retry_queued" else "—"),
                    ],
                )
                item.setData(0, Qt.ItemDataRole.UserRole, path)
                item.setToolTip(0, path)
                item.setToolTip(1, item.text(1))
                item.setTextAlignment(
                    1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
            group.setExpanded(True)
        first = self.groups.topLevelItem(0)
        if first is not None and (song := first.child(0)) is not None:
            self.groups.setCurrentItem(song)
            self.groups.scrollToTop()

    def _toggle_details(self, _checked: bool) -> None:
        if event := self.selected_event():
            self._render_detail(event)

    def _render_detail(self, state: dict[str, Any]) -> None:
        path = str(state.get("path", ""))
        self.detail_title.setText(Path(path).name if path else "Decision details")
        artists = "\n".join(
            song_artist_note(plan)
            for row in state.get("song_artists") or ()
            if (plan := recorded_artist_plan(row)) is not None
        )
        self.song_artists.setPlainText(artists)
        self.song_artists.setVisible(bool(artists))
        raw_current = state.get("current")
        raw_proposed = state.get("proposed")
        current: dict[str, Any] = raw_current if isinstance(raw_current, dict) else {}
        proposed: dict[str, Any] = raw_proposed if isinstance(raw_proposed, dict) else {}
        decision_state = str(state.get("decision_state", state.get("state", "proposed")))
        classification = state.get("recovery_classification") or {}
        if classification.get("reason") == "reviewed_metadata_suggestion":
            changes = classification.get("suggestion") or {}
            current = {field: pair["current"] for field, pair in changes.items()}
            proposed = {field: pair["proposed"] for field, pair in changes.items()}
            decision_state = "proposed"
        if _written(state) and not state.get("error"):
            visual_state = "approved"
        elif decision_state == "undone":
            visual_state = "undone"
        else:
            visual_state = "proposed"
        for _label, key in _FIELDS:
            current_value = current.get(key)
            proposed_value = proposed.get(key)
            self._current_labels[key].setText(self._display_value(current_value))
            self._chosen_labels[key].setText(self._display_value(proposed_value))
            self._chosen_labels[key].setProperty(
                "decisionState", "proposed" if current_value == proposed_value else visual_state
            )
            style = self._chosen_labels[key].style()
            style.unpolish(self._chosen_labels[key])
            style.polish(self._chosen_labels[key])
        matched = (
            self._controls_mode == "finished"
            and not _written(state)
            and not state.get("error")
            and all(
                key in current and key in proposed and current[key] == proposed[key]
                for key in ("title", "artist", "album", "date", "genre")
            )
            and all(current.get(key) == proposed.get(key) for _, key in _FIELDS)
        )
        self.show_fields.setChecked(False)
        self.show_fields.setVisible(matched)
        self.fields.setVisible(not matched)
        self.match_note.set_explanation(auto.MATCHING_FIELDS() if matched else "")
        provider = str(state.get("provider", ""))
        reason = display_status(str(state.get("reason", "")))
        review = state.get("release_position_review")
        warning = str(review.get("message", "")) if isinstance(review, dict) else ""
        positions = review.get("positions") if isinstance(review, dict) else None
        short_warning = (
            "Numbering unverified: track "
            f"{positions.get('track_number') or '?'}/{positions.get('track_total') or '?'}, disc "
            f"{positions.get('disc_number') or '?'}/{positions.get('disc_total') or '?'}. "
            "Verify against the exact-release tracklist."
            if isinstance(positions, dict)
            else warning
        )
        evidence = " · ".join(value for value in (provider, reason) if value)
        plex_warning = str(state.get("plex_review_message", ""))
        visible_warnings = [short_warning] if short_warning else []
        # 0.7.65: an approved album change that was not written names what was kept.
        deferred_warning = (
            str(state.get("album_deferred_message") or "") if state.get("album_deferred") else ""
        )
        if deferred_warning:
            visible_warnings.insert(0, "Album change deferred · its cover could not be fetched.")
        # 0.7.72: the whole track waits for a reviewer's cover (its best cover is a store
        # graphic); nothing was written.
        store_graphic_warning = str(state.get("store_graphic_hold_message") or "")
        if store_graphic_warning:
            visible_warnings.insert(
                0, "Whole track held · its best cover is a store graphic; choose a cover."
            )
        if plex_warning:
            visible_warnings.append("File changes committed · verify remaining Plex differences.")
        if held := state.get("path_change_hold"):
            visible_warnings.insert(0, str(held))
        pending = state.get("companion_review")
        paths = ""
        if isinstance(pending, dict):
            paths = "\n".join(
                [
                    f"{path} → {pending['target_path']}",
                    *(
                        f"{'Copy' if move.get('copy') else 'Move'} "
                        f"{move['source']['path']} → {move['target_path']}"
                        for move in pending["companions"]
                    ),
                ]
            )
        self.companion_paths.setVisible(bool(paths))
        self.activity_feed.setVisible(not paths and self.details.isChecked())
        if paths:
            self.companion_paths.setPlainText(paths)
        if not self.details.isChecked():
            if provider.startswith("musicbrainz"):
                facts = [auto.MATCH()]
                if album := proposed.get("album"):
                    facts.append(auto.ALBUM(album=str(album)))
                if date := proposed.get("date"):
                    facts.append(str(date)[:4])
                if isinstance(confidence := state.get("confidence"), (int, float)):
                    facts.append(auto.SURE(percent=str(round(100 * confidence))))
                evidence = ", ".join(facts)
            elif len(evidence) > 160:
                evidence = ""
            if notice := _path_reason(state) or state.get("outcome_reason") or state.get("error"):
                visible_warnings.insert(0, _plain(str(notice)))
        left_out = not self.groups.isHidden() and song_result(state) == "left_out"
        self.decision.set_explanation(
            self._queue_words("track_completed", state)[1] if left_out else ""
        )
        self.detail_evidence.setText(
            ("\n".join(visible_warnings) or evidence) if not self.details.isChecked() else evidence
        )
        self.detail_evidence.setToolTip(
            "\n".join(
                value
                for value in (
                    evidence,
                    str(held or ""),
                    paths,
                    warning,
                    plex_warning,
                    deferred_warning,
                    store_graphic_warning,
                )
                if value
            )
        )

    @staticmethod
    def _display_value(value: object) -> str:
        if value in (None, "", []):
            return "—"
        if isinstance(value, dict):
            dimensions = value.get("dimensions")
            label = value.get("label") or value.get("provider") or "Selected cover"
            return f"{label} · {dimensions}" if dimensions else str(label)
        return str(value)

    @staticmethod
    def _queue_words(kind: str, event: dict[str, Any]) -> tuple[str, str, str]:
        if kind == "preparation_progress":
            stage = str(event.get("pipeline_stage", "Preparing"))
            return stage, "Provider work remains active", "Running"
        if kind == "track_started":
            return "Researching", "Gathering evidence", "Running"
        if kind == "decision_proposed":
            return "Choosing", "Best candidate proposed", "Proposed"
        if kind == "provider_retry_started":
            return "Provider Retry", "Retrying temporary provider failure", "Running"
        if kind == "decision_approved":
            return "Approved", "Best candidate selected", "Approved"
        if kind == "artwork_selected":
            return "Artwork", "Best safe cover selected", "Approved"
        if kind in {"artwork_applied", "metadata_applied", "filename_applied"}:
            return "Applying", "Verified write committed", "Applied"
        if kind == "album_change_deferred":
            # 0.7.65: the approved album was not written because its cover failed.
            return "Album Deferred", "Album change not written · cover unavailable", "Attention"
        if kind == "artwork_embedded_on_hold":
            # 0.7.65 (C8): the track stays held; only its reviewed cover was written.
            return "Cover Only", "Reviewed cover embedded · tags kept, track held", ""
        if kind == "artwork_store_graphic":
            # 0.7.71/0.7.72: what the store-graphic setting did with a pre-1970 single's cover.
            return _STORE_GRAPHIC_WORDS.get(
                str(event.get("action", "")), ("Artwork", "Store graphic · not embedded", "")
            )
        if kind in {"track_completed", "track_deferred"}:
            reason = (event.get("recovery_classification") or {}).get("reason")
            if reason == "reviewed_metadata_suggestion":
                return auto.SKIPPED(), auto.REVIEW_SUGGESTION(), auto.WAIT_FOR_YOU()
            if reason == "review_apply_undone":
                return auto.SKIPPED(), auto.REVIEW_UNDONE(), auto.WAIT_FOR_YOU()
            if event.get("path_kept"):
                status = {
                    "written": auto.WRITTEN(),
                    "unchanged": auto.NO_CHANGE(),
                }.get(song_result(event), auto.SKIPPED())
                return status, _path_reason(event), status
            if event.get("companion_review"):
                return "Path review", "Confirm new paths in Full Auto", "Attention"
            if event.get("cue_sheet_hold"):
                return "Path review", "Path kept for a cue sheet", "Attention"
            if event.get("album_deferred"):
                return "Album Deferred", "Album change not written · cover unavailable", "Attention"
            if event.get("plex_review_required"):
                return "Plex Review", "File changes committed · Plex needs review", "Attention"
            if event.get("release_position_review_required"):
                return "Numbering Review", "Album changed · verify retained numbering", "Attention"
            outcome = str(event.get("outcome", ""))
            return {
                "moderate_evidence_skipped": (auto.SKIPPED(), auto.SKIP_REASON(), auto.SKIPPED()),
                "provider_retry_queued": (auto.SKIPPED(), auto.TRY_LATER(), "Retry Queued"),
                "manual_release_review": (auto.SKIPPED(), auto.PICK_RELEASE(), auto.WAIT_FOR_YOU()),
                "unresolved_after_complete_research": (
                    auto.SKIPPED(),
                    auto.UNKNOWN(),
                    auto.SKIPPED(),
                ),
                "source_recovery_required": (
                    auto.SKIPPED(),
                    auto.CANNOT_READ(),
                    auto.WAIT_FOR_YOU(),
                ),
                "recovery_capacity_required": (auto.SKIPPED(), auto.SPACE(), auto.WAIT_FOR_YOU()),
                "write_refused": (auto.SKIPPED(), auto.REFUSED(), auto.WAIT_FOR_YOU()),
                "no_changes": (auto.CHECKED(), auto.NO_CHANGE(), auto.NO_CHANGE()),
                "no_changes_plex_synchronized": (auto.CHECKED(), auto.SYNCED(), auto.NO_CHANGE()),
                "no_changes_plex_partially_synchronized": (
                    "Plex Review",
                    "Plex partly synchronized · review remaining differences",
                    "Attention",
                ),
                _STORE_GRAPHIC_HELD: _STORE_GRAPHIC_WORDS["held"],
            }.get(
                outcome,
                (
                    auto.WRITTEN() if _written(event) else auto.SKIPPED(),
                    _plain(
                        str(
                            event.get("outcome_reason")
                            or (
                                auto.COVER()
                                if event.get("artwork_embedded_on_hold")
                                else auto.SAVED()
                                if _written(event)
                                else auto.REASON()
                            )
                        )
                    ),
                    auto.WRITTEN() if _written(event) else auto.WAIT_FOR_YOU(),
                ),
            )
        if kind == "track_failed":
            return auto.ERROR(), _plain(str(event.get("error") or auto.ERROR())), auto.ERROR()
        return "", "", ""

    def _set_controls(self, mode: str) -> None:
        self._controls_mode = mode
        active = mode in {"running", "pausing", "stopping"}
        paused = mode in {"paused", "server_paused"}
        selected = self.selected_event() or {}
        has_write = (
            bool(selected.get("metadata_operation_id"))
            or bool(selected.get("filename_operation_id"))
            or bool(selected.get("artwork_operation_ids"))
        )
        self.pause_button.setVisible(active)
        self.continue_button.setVisible(paused)
        self.undo_button.setVisible(paused)
        self.rewind_button.setVisible(paused)
        self.cancel_button.setVisible(active or paused)
        self.pause_button.setEnabled(mode == "running")
        self.rewind_button.setEnabled(paused and self.queue_table.currentIndex().row() > 0)
        self.undo_button.setEnabled(paused and has_write)
        self.album_undo_button.setVisible(mode == "finished" and bool(self._album_undo_by_path))
        self.album_undo_button.setEnabled(
            mode == "finished" and str(selected.get("path", "")) in self._album_undo_by_path
        )
        self.continue_button.setEnabled(paused)
        self.cancel_button.setEnabled(active or paused)
        cancel_detail = (
            "End the paused Full Auto run and forget the tracks left. Completed writes remain "
            "undoable. It asks first."
            if mode in {"server_paused", "paused"}
            else "Finish the current track and forget the tracks not started; completed writes "
            "stay, with their Undo. It asks first."
        )
        self.cancel_button.setToolTip(cancel_detail)
        self.cancel_button.setAccessibleName("Cancel: Full Auto")
        self.cancel_button.setAccessibleDescription(cancel_detail)
        self.setup_button.setVisible(mode == "blocked" and self._setup_available)
        self.preview_button.setVisible(mode == "ready")

    def _set_state(self, text: str, state: str) -> None:
        self.state_badge.setText(text)
        self.state_badge.setProperty("state", state)
        self.state_badge.setAccessibleDescription(f"Full Auto Process is {text.lower()}.")
        style = self.state_badge.style()
        style.unpolish(self.state_badge)
        style.polish(self.state_badge)

    def _select_row(self, row: int) -> None:
        if row < 0 or row >= self.queue_model.rowCount():
            return
        index = self.queue_model.index(row, 0)
        self.queue_table.selectionModel().setCurrentIndex(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.queue_table.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)

    def _append_activity(self, message: str) -> None:
        clean = " ".join(message.split())
        if not clean:
            return
        self.activity_feed.addItem(clean)
        while self.activity_feed.count() > 60:
            self.activity_feed.takeItem(0)
        self.activity_feed.scrollToBottom()


# 0.7.72: the outcome of a track held whole for a reviewer's cover (a store graphic).
_STORE_GRAPHIC_HELD = "store_graphic_cover_held"
# 0.7.71/0.7.72: the queue words of each store-graphic action (event artwork_store_graphic).
_STORE_GRAPHIC_WORDS: dict[str, tuple[str, str, str]] = {
    "held": (
        "Cover Held",
        "Store graphic · whole track held for a reviewer's cover, nothing written",
        "Attention",
    ),
    "cover_held": ("Cover Held", "Store graphic · tags written, cover held for review", ""),
    "kept_current": ("Artwork", "Store graphic · current cover kept", ""),
    "kept_reviewed": ("Artwork", "Store graphic · the reviewer's cover kept", ""),
    "not_embedded": ("Artwork", "Store graphic · not embedded", ""),
}


def _path_reason(item: dict[str, Any]) -> str:
    reason = str(item.get("path_kept") or "")
    start, end = "Names kept together because an edit to ", " affects the album folder."
    if reason.startswith(start) and reason.endswith(end):
        return auto.FOLDER_EDIT(file=reason[len(start) : -len(end)])
    return reason


def _written(item: dict[str, Any]) -> bool:
    return song_result(item) == "written"


def _plain(reason: str) -> str:
    if "values under Now changed" in reason:
        return auto.STALE()
    if reason.partition(":")[0].endswith("Error"):
        return reason.partition(":")[2].strip() or auto.ERROR()
    return reason


def _compact_duration(seconds: float) -> str:
    bounded = max(0, round(seconds))
    hours, remainder = divmod(bounded, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02}m"
    if minutes:
        return f"{minutes}m {remaining_seconds:02}s"
    return f"{remaining_seconds}s"
