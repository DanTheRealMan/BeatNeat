"""Review's page of intake comparisons, loaded on demand."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior, attach_empty_state

PAGE_SIZE: Final = 100
# 0.8.59 (design decision 5A): what the empty inbox says once it was read, and its next step.
EMPTY_TITLE = "No intake files yet"
EMPTY_TEXT = (
    "Choose intake folders in Settings; new files there are compared with your library and "
    "listed here."
)
EMPTY_ACTION = "Choose intake folders"


class IntakeInboxView(QWidget):
    proposal_requested = Signal(str)

    def __init__(
        self,
        read_page: Callable[[int, int], dict[str, Any]],
        *,
        open_settings: Callable[[], None] | None = None,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("reviewIntakeInbox")
        self.setAccessibleName("Intake inbox")
        self._read_page = read_page
        self._offset = 0
        self._total = 0
        # 0.8.59: the empty state shows once a page was read (never while reading or failed).
        self._read_once = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_page)
        self._runner.failed.connect(self._show_failure)
        self._runner.busy_changed.connect(self._update_actions)

        layout = QVBoxLayout(self)
        self.status = QLabel("Reading intake files…")
        self.status.setAccessibleName("Intake inbox status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.table = QTableWidget(0, 3)
        self.table.setObjectName("intakeInboxTable")
        self.table.setAccessibleName("Intake comparison results")
        self.table.setHorizontalHeaderLabels(["File", "Comparison", "Library copy"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        for column, width in enumerate((170, 225, 140)):
            self.table.setColumnWidth(column, width)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self._update_actions)
        self.table.itemActivated.connect(self._open_proposal)
        self._layout_state = (
            PersistentTableBehavior(
                self.table,
                session_factory,
                table_id="review-intake-inbox",
                default_widths=(170, 225, 140),
                default_sort_column=-1,
                remember_order=True,
                default_page_size=PAGE_SIZE,
            )
            if session_factory is not None
            else None
        )
        self._page_size = (
            self._layout_state.page_size if self._layout_state else None
        ) or PAGE_SIZE
        layout.addWidget(self.table, 1)
        self.empty_state = attach_empty_state(
            self.table,
            lambda: EMPTY_TEXT if self._read_once and not self._total else "",
            title=lambda: EMPTY_TITLE if self._read_once and not self._total else "",
            action_text=EMPTY_ACTION,
            action=open_settings,
        )

        actions = QHBoxLayout()
        self.pager = PageControls()
        self.pager.page_requested.connect(lambda page: self.reload(page * self._page_size))
        self.pager.page_size_changed.connect(self._change_page_size)
        actions.addWidget(self.pager)
        self.refresh = QPushButton("Refresh")
        self.refresh.setAccessibleName("Refresh intake results")
        self.refresh.clicked.connect(lambda: self.reload(self._offset))
        actions.addWidget(self.refresh)
        actions.addStretch(1)
        self.open_proposal = QPushButton("Open proposal")
        self.open_proposal.setAccessibleName("Open selected intake proposal")
        self.open_proposal.clicked.connect(self._open_proposal)
        actions.addWidget(self.open_proposal)
        for button in (self.refresh, self.open_proposal):
            button.setMinimumHeight(24)
        layout.addLayout(actions)
        self._update_actions()

    def reload(self, offset: int = 0) -> None:
        start = max(offset, 0)
        read_page = self._read_page
        size = self._page_size
        if self._runner.start("inbox", lambda _progress: read_page(size, start)):
            self._set_status("Reading intake files…")

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._layout_state is not None:
            self._layout_state.set_page_size(size)
        self.reload()

    def _set_status(self, text: str) -> None:
        """The line above the list; hidden while it has nothing to say (0.8.59)."""

        self.status.setText(text)
        self.status.setVisible(bool(text))

    @Slot(str, object)
    def _show_page(self, _phase: str, result: dict[str, Any]) -> None:
        items = result["items"]
        self._total, self._offset = result["total"], result["offset"]
        if self._offset and self._offset >= self._total:
            self.reload(max(0, (self._total - 1) // self._page_size) * self._page_size)
            return
        self.table.setSortingEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            path, match = item["path"], item.get("library_path") or ""
            source = self._cell(row, 0, Path(path).name, path)
            if item["review_state"] in {"required", "approved"}:
                source.setData(Qt.ItemDataRole.UserRole, path)
            self._cell(row, 1, item["comparison"], item["comparison"])
            self._cell(row, 2, Path(match).name if match else "", match)
        self.table.setSortingEnabled(True)
        self._read_once = True
        if self._total:
            first, last = self._offset + 1, self._offset + len(items)
            self._set_status(f"Showing {first:,} to {last:,} of {self._total:,} intake files")
        else:
            # 0.8.59: the empty inbox says so in its empty state, with Choose intake folders.
            self._set_status("")
        self.empty_state.refresh()
        self._update_actions()

    def _cell(self, row: int, column: int, label: str, tooltip: str) -> QTableWidgetItem:
        item = QTableWidgetItem(label)
        item.setToolTip(tooltip)
        self.table.setItem(row, column, item)
        return item

    @Slot(str, str)
    def _show_failure(self, _phase: str, reason: str) -> None:
        self._set_status(f"Could not read the intake inbox. {reason}")

    def _selected_path(self) -> str | None:
        if not self.table.selectedItems():
            return None
        item = self.table.item(self.table.currentRow(), 0)
        path = None if item is None else item.data(Qt.ItemDataRole.UserRole)
        return path if isinstance(path, str) else None

    @Slot()
    def _open_proposal(self) -> None:
        if self.open_proposal.isEnabled() and (path := self._selected_path()) is not None:
            self.proposal_requested.emit(path)

    @Slot()
    def _update_actions(self) -> None:
        ready = not self._runner.busy
        self.pager.set_state(self._offset // self._page_size, self._page_size, self._total)
        self.pager.setEnabled(ready)
        self.refresh.setEnabled(ready)
        self.open_proposal.setEnabled(ready and self._selected_path() is not None)
