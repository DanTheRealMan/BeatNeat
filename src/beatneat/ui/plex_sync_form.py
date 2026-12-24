"""Scope, comparison and verified results for the shared Sync to Plex page."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui import review_messages as msg
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.page_controls import PageControls
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import PersistentTableBehavior
from beatneat.ui.window_jobs import WindowJob

if TYPE_CHECKING:
    from beatneat.ui.plex_sync_controller import PlexSyncController

SYNC_STEPS: Final = ("Scope", "Compare", "Review changes", "Apply", "Verified results")
_REVIEW_PAGE: Final = 250
_DIFFERENCE_FIT: Final = TableFit(elastic={0: 12, 2: 14, 3: 14}, weights={0: 1.0, 2: 1.5, 3: 1.5})


def _status_text(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class PlexSyncForm(QWidget):
    """Keep a comparison on the page until the user separately approves its exact Apply."""

    step_changed = Signal(int)
    settings_requested = Signal()

    def __init__(
        self, controller: PlexSyncController, *, session_factory: SessionFactory | None = None
    ) -> None:
        super().__init__()
        self.setObjectName("plexSyncForm")
        self._controller = controller
        self._rows: tuple[tuple[str, str, str, str], ...] = ()
        self._offset = 0
        self._paths_count = 0
        self._roots: tuple[Path, ...] = ()
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        scope_row = QHBoxLayout()
        scope_label = QLabel(msg.TOOL_SYNC_SCOPE())
        scope_row.addWidget(scope_label)
        self.scope = QComboBox()
        self.scope.setObjectName("plexSyncScope")
        scope_label.setBuddy(self.scope)
        self.scope.setAccessibleName(msg.TOOL_SYNC_SCOPE_NAME())
        self.scope.addItem(msg.TOOL_SYNC_SELECTED(), "tracks")
        self.scope.addItem(msg.TOOL_SYNC_SAVED(), "folders")
        self.scope.currentIndexChanged.connect(self._scope_changed)
        scope_row.addWidget(self.scope)
        scope_row.addStretch(1)
        self.settings_button = QPushButton(msg.TOOL_SYNC_SETTINGS())
        self.settings_button.setProperty("kind", "quiet")
        self.settings_button.clicked.connect(self.settings_requested)
        self.settings_button.hide()
        scope_row.addWidget(self.settings_button)
        self.compare_button = QPushButton(msg.TOOL_SYNC_COMPARE())
        self.compare_button.setObjectName("plexSyncCompareButton")
        self.compare_button.setProperty("kind", "primary")
        self.compare_button.clicked.connect(self._compare)
        scope_row.addWidget(self.compare_button)
        layout.addLayout(scope_row)
        self.scope_note = _status_text()
        layout.addWidget(self.scope_note)
        self.status = _status_text(msg.TOOL_SYNC_COMPARE_TIP())
        self.status.setAccessibleName(msg.TOOL_SYNC_STATUS())
        layout.addWidget(self.status)

        self.table = QTableView()
        self.table.setObjectName("plexSyncReviewTable")
        self.table.setAccessibleName(msg.TOOL_SYNC_METADATA())
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self._table_model = QStandardItemModel(0, 4, self.table)
        columns = (
            msg.TOOL_SERVER_FILE,
            msg.TOOL_SYNC_FIELD,
            msg.TOOL_SYNC_FILE_VALUE,
            msg.TOOL_SYNC_PLEX_VALUE,
        )
        self._table_model.setHorizontalHeaderLabels(tuple(column() for column in columns))
        self.table.setModel(self._table_model)
        self.table.setColumnWidth(1, 120)
        self.table.horizontalHeader().setSectionsClickable(True)
        self.table.setSortingEnabled(True)
        self._layout_state = None
        if session_factory is not None:
            self._layout_state = PersistentTableBehavior(
                self.table,
                session_factory,
                table_id="plex-sync-differences",
                column_ids=tuple(column.text for column in columns),
                default_widths=(190, 120, 160, 160),
                default_sort_column=-1,
                remember_order=True,
                default_page_size=_REVIEW_PAGE,
                fit=_DIFFERENCE_FIT,
            )
        else:
            fit_table(self.table, _DIFFERENCE_FIT)
        self._page_size = (
            self._layout_state.page_size if self._layout_state else None
        ) or _REVIEW_PAGE
        layout.addWidget(self.table, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(lambda page: self._show_rows(page * self._page_size))
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)

        bottom = QHBoxLayout()
        self._range = QLabel("")
        self._range.setAccessibleName(msg.TOOL_SYNC_RANGE())
        bottom.addWidget(self._range)
        bottom.addStretch(1)
        self.apply_button = QPushButton(msg.TOOL_SYNC_SYNCHRONIZE())
        self.apply_button.setObjectName("plexSyncApplyButton")
        self.apply_button.setProperty("kind", "write")
        self.apply_button.setProperty("writeAction", True)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(lambda: controller.apply_tool_preview(self))
        bottom.addWidget(self.apply_button)
        layout.addLayout(bottom)
        self.job_bar = JobControlBar("plexSyncPage", self._jobs, parent=self)
        layout.addWidget(self.job_bar)
        self._show_rows(0)

    def _jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self._controller.sync_job,) if self._controller.owns_tool_job(self) else ()

    def set_scope(self, tracks: int, roots: tuple[Path, ...]) -> None:
        """Open with the selected tracks or folders and preserve any active sync."""
        if self.busy or self._controller.owns_tool_job(self):
            return
        self._paths_count = tracks
        self._roots = roots
        # 0.9.8: always the selected tracks first. With none selected, Compare waits for a
        # selection (it used to switch to every Scan Scope folder: the whole library at a click);
        # the saved folders stay a choice of their own.
        self.scope.setCurrentIndex(0)
        self._scope_changed()

    def selection_changed(self, tracks: int) -> None:
        """0.9.8: Library's selection changed since the page opened: show the new count and
        compare nothing until Compare is clicked again."""

        self._paths_count = tracks
        self._scope_changed()
        if tracks:
            self.status.setText(msg.TOOL_SYNC_SELECTION_CHANGED())

    def _scope_changed(self) -> None:
        self._controller.clear_tool_preview(self)
        self.settings_button.hide()
        folders = self.scope.currentData() == "folders"
        scope = msg.TOOL_SYNC_FOLDER_COUNT if folders else msg.TOOL_SYNC_TRACK_COUNT
        count = len(self._roots) if folders else self._paths_count
        self.scope_note.setText(scope(n=count))
        self.scope_note.setToolTip("\n".join(str(root) for root in self._roots) if folders else "")
        self.compare_button.setEnabled(bool(count) and not self.busy)
        self.apply_button.setEnabled(False)
        self._rows = ()
        self._show_rows(0)
        self.step_changed.emit(0)
        self.status.setText(msg.TOOL_SYNC_COMPARE_TIP() if count else msg.TOOL_SYNC_SELECT())

    def _compare(self) -> None:
        folders = bool(self.scope.currentData() == "folders")
        self._controller.preview_tool_scope(
            self, folders, self._roots, tracks=None if folders else self._paths_count
        )

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._layout_state is not None:
            self._layout_state.set_page_size(size)
        self._show_rows(0)

    def _show_rows(self, offset: int) -> None:
        self._offset = max(0, offset)
        rows = self._rows[self._offset : self._offset + self._page_size]
        self.table.setSortingEnabled(False)
        self._table_model.removeRows(0, self._table_model.rowCount())
        for row in rows:
            cells = [QStandardItem(value) for value in row]
            for cell in cells:
                cell.setToolTip(cell.text())
            self._table_model.appendRow(cells)
        self.table.setSortingEnabled(True)
        self.table.setVisible(bool(rows))
        self._range.setVisible(bool(rows))
        self._range.setText(
            msg.TOOL_SYNC_DIFFERENCES(
                start=self._offset + 1, end=self._offset + len(rows), total=len(self._rows)
            )
            if rows
            else ""
        )
        self.pager.setVisible(bool(rows))
        self.pager.set_state(self._offset // self._page_size, self._page_size, len(self._rows))
        self.pager.setEnabled(not self.busy)

    def begin(self, phase: str) -> None:
        self.settings_button.hide()
        self.busy = True
        self.pager.setDisabled(True)
        self.scope.setDisabled(True)
        self.compare_button.setDisabled(True)
        self.apply_button.setDisabled(True)
        if phase == "preview":
            self._rows = ()
            self._show_rows(0)
        self.status.setText(
            msg.TOOL_SYNC_COMPARING() if phase == "preview" else msg.TOOL_SYNC_VERIFYING()
        )
        self.step_changed.emit(1 if phase == "preview" else 3)
        self.job_bar.refresh()

    def progress(self, text: str) -> None:
        self.status.setText(text)
        self.job_bar.refresh()

    def _set_idle(self) -> None:
        self.busy = False
        self.pager.setEnabled(True)
        self.scope.setEnabled(True)
        count = len(self._roots) if self.scope.currentData() == "folders" else self._paths_count
        self.compare_button.setEnabled(bool(count))
        self.job_bar.refresh()

    def show_comparison(
        self, rows: tuple[tuple[str, str, str, str], ...], tracks: int, scan_folders: int
    ) -> None:
        self._rows = rows
        self._show_rows(0)
        self._set_idle()
        # 0.9.8: Synchronize only when Plex would change: a tag differs, or a folder is scanned
        # for tracks Plex does not list yet.
        changes = bool(rows) or scan_folders > 0
        self.apply_button.setEnabled(changes)
        self.status.setText(
            " · ".join(
                (
                    msg.TOOL_SYNC_COMPARED(n=tracks),
                    msg.TOOL_SYNC_DIFFERENCE_COUNT(n=len(rows)),
                    msg.TOOL_SYNC_FOLDER_PREVIEW(n=scan_folders),
                    *(() if changes else (msg.TOOL_SYNC_IN_STEP(),)),
                )
            )
        )
        self.step_changed.emit(2)

    def show_setup_needed(self, text: str) -> None:
        self.show_result(text)
        self.settings_button.show()

    def show_result(self, text: str, *, verified: bool = False) -> None:
        self._set_idle()
        self.apply_button.setEnabled(False)
        self.status.setText(text)
        if verified:
            self.step_changed.emit(4)
