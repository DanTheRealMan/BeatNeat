"""Activity's separate, read-only look at failures recorded by earlier recovery passes."""

from __future__ import annotations

from collections.abc import Callable
from queue import SimpleQueue
from threading import Event
from time import monotonic

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application import activity_feed, earlier_failures
from beatneat.db.engine import SessionFactory
from beatneat.ui import review_messages as msg
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.window_text import format_duration, local_stamp


def _activity_operations(factory: SessionFactory) -> set[str]:
    """Collect operation IDs from Activity's grouped rows in one bounded read.

    The same focus traversal that opens a specific operation visits each group when
    no match is requested. It can visit a row twice while resolving its members.
    No separate feed read is needed as the person selects each result.
    """
    present: set[str] = set()

    def remember(entry: activity_feed.ActivityEntry) -> bool:
        present.update(entry.operation_ids)
        return False

    activity_feed.read_activity(factory, offset=0, limit=1, focus=remember)
    return present


class EarlierFailuresDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        factory: SessionFactory,
        *,
        open_activity: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("earlierFailuresDialog")
        self.setWindowTitle(msg.RECOVERY_EARLIER())
        self.setAccessibleName(self.windowTitle())
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(820, 420)
        layout = QVBoxLayout(self)
        explanation = QLabel(
            "These checks compare the files now with the records of a stopped conversion, "
            "companion file change or removal. Nothing is changed or retried."
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Check progress and totals")
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Earlier failures checked")
        layout.addWidget(self.bar)

        self.table = QTableView()
        self.table.setAccessibleName("Earlier failures and what the files show")
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.model = QStandardItemModel(0, 3, self)
        self.model.setHorizontalHeaderLabels(
            [msg.TOOL_SERVER_ACTION(), msg.ACTIVITY_FILE_FIELD(), msg.RECOVERY_FINDING()]
        )
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        explain_cut_titles(header)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 2):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        layout.addWidget(self.table, 1)
        self.detail = QLabel()
        self.detail.setAccessibleName("Original change, time, outcome, file and current finding")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.table.selectionModel().currentRowChanged.connect(self._show_row)

        actions = QHBoxLayout()
        self._open_activity = open_activity
        self.open_entry = QPushButton(msg.HOME_RUN_ACTIVITY())
        self.open_entry.setToolTip("Close this check and show what happened to the selected file.")
        self.open_entry.clicked.connect(self._open)
        self.table.activated.connect(self._open)
        self.next_page = QPushButton(msg.LIBRARY_PAGE_NEXT())
        self.next_page.clicked.connect(self._next)
        self.cancel = QPushButton(msg.CANCEL())
        self.cancel.setToolTip("Keep the rows checked so far and stop checking files.")
        self.cancel.clicked.connect(self._cancel)
        self.again = QPushButton(msg.HOME_CHECK_AGAIN())
        self.again.setToolTip("Read the files again, for example after reconnecting a drive.")
        self.again.clicked.connect(self._check)
        close = QPushButton(msg.CLOSE())
        close.clicked.connect(self.accept)
        for button in (self.open_entry, self.next_page, self.again, self.cancel, close):
            button.setMinimumHeight(24)
            button.setAccessibleName(button.text())
            actions.addWidget(button)
        layout.addLayout(actions)

        self._factory = factory
        self._offset = 0
        self._next_offset: int | None = None
        self._page_total = 0
        self._done = 0
        self._rows: SimpleQueue[earlier_failures.EarlierFailure] = SimpleQueue()
        self._stop = Event()
        self._links = TaskRunner(self)
        self._links.succeeded.connect(self._links_ready)
        self._present: set[str] = set()
        self._runner = TaskRunner(self)
        self._runner.progress.connect(self._progress)
        self._runner.succeeded.connect(self._show_results)
        self._runner.failed.connect(self._failed)
        self.finished.connect(self._closed)
        self._check()

    @Slot()
    def _check(self) -> None:
        self._stop.clear()
        self._done = self._page_total = 0
        self._started = monotonic()
        self.again.setEnabled(False)
        self.cancel.setEnabled(True)
        self.next_page.hide()
        self._links.discard()
        self._present = set()
        self.open_entry.hide()
        self.open_entry.setEnabled(False)
        self.model.setRowCount(0)
        self.detail.clear()
        self.bar.setRange(0, 0)
        self.status.setText("Counting earlier failures in the journal…")
        self._rows = SimpleQueue()
        rows, offset = self._rows, self._offset
        factory, cancelled = self._factory, self._stop.is_set

        def read(emit: Progress) -> earlier_failures.EarlierFailureReport:
            def show(done: int, total: int, row: earlier_failures.EarlierFailure | None) -> None:
                if row is not None:
                    rows.put(row)
                emit(done, total, "")

            return earlier_failures.check_earlier_failures(
                factory, offset=offset, cancelled=cancelled, progress=show
            )

        self._runner.start("check", read)

    @Slot(str, int, int, str)
    def _progress(self, _phase: str, done: int, total: int, _text: str) -> None:
        self._done, self._page_total = done, total
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        note = f"{done:,} of {total:,} checked"
        if 0 < done < total:
            left = (monotonic() - self._started) / done * (total - done)
            note += f" · about {format_duration(left, 'minutes_seconds')} left"
        self.status.setText(note)
        self._show_rows()

    def _show_rows(self) -> None:
        while not self._rows.empty():
            item = self._rows.get_nowait()
            action = f"{msg.RECOVERY_UNDO()} · {item.action}" if item.undo else item.action
            label = QStandardItem(action)
            label.setData(item, Qt.ItemDataRole.UserRole)
            self.model.appendRow(
                [label, QStandardItem(item.path or "File unknown"), QStandardItem(item.explanation)]
            )
        if self.model.rowCount() and self.table.currentIndex().row() < 0:
            self.table.selectRow(0)
            if self._open_activity is not None:
                # The file check and its progress do not wait for Activity.
                self._links.replace_when_idle(self._lookup_groups)

    def _lookup_groups(self) -> None:
        factory = self._factory
        self._links.start("activity", lambda _: _activity_operations(factory))

    @Slot(str, object)
    def _links_ready(self, _phase: str, present: set[str]) -> None:
        self._present = present
        self._show_row()

    @Slot(str, object)
    def _show_results(self, _phase: str, result: earlier_failures.EarlierFailureReport) -> None:
        self._show_rows()
        self.again.setEnabled(True)
        self.cancel.setEnabled(False)
        self._next_offset = result.next_offset
        self.next_page.setVisible(result.next_offset is not None and not result.cancelled)
        if result.cancelled:
            self._show_cancelled()
        elif not result.available:
            self.status.setText("No earlier failures to check.")
        else:
            self.status.setText(
                msg.RECOVERY_EARLIER_TOTALS(
                    done=self._offset + result.checked,
                    total=result.available,
                    waiting=result.counts["waiting"],
                    uncertain=result.counts["uncertain"],
                )
            )

    @Slot()
    def _next(self) -> None:
        if self._next_offset is not None:
            self._offset = self._next_offset
            self._check()

    @Slot()
    def _cancel(self) -> None:
        self._stop.set()
        self.cancel.setEnabled(False)
        self.status.setText("Cancelling the check…")

    def _show_cancelled(self) -> None:
        self.bar.setRange(0, max(1, self._page_total))
        self.status.setText(
            f"Cancelled · {self._done:,} of {self._page_total:,} checked. "
            "The results so far are still here."
        )

    def _selected(self) -> earlier_failures.EarlierFailure | None:
        row = self.table.currentIndex().row()
        if row < 0:
            return None
        item = self.model.item(row, 0).data(Qt.ItemDataRole.UserRole)
        return item if isinstance(item, earlier_failures.EarlierFailure) else None

    @Slot()
    def _open(self) -> None:
        item = self._selected()
        if (
            item is not None
            and self._open_activity is not None
            and item.activity_operation_id in self._present
        ):
            self.accept()
            self._open_activity(item.activity_operation_id)

    @Slot()
    def _show_row(self) -> None:
        item = self._selected()
        linked = item is not None and item.activity_operation_id in self._present
        self.open_entry.setVisible(linked)
        self.open_entry.setEnabled(linked)
        if item is None:
            self.detail.clear()
            return
        when = local_stamp(item.recorded_at, seconds=True) if item.recorded_at else "Time unknown"
        self.detail.setText(
            f"{when} · {item.planned or item.action} {item.outcome or 'Outcome unknown.'}\n"
            f"{item.path or 'File unknown'}\n"
            f"{msg.NOW()} · {item.explanation}"
        )

    @Slot()
    def _failed(self) -> None:
        self._show_rows()
        self.cancel.setEnabled(False)
        self.again.setEnabled(True)
        self.bar.setRange(0, max(1, self._page_total))
        if self._stop.is_set():
            self._show_cancelled()
        else:
            self.status.setText(
                "The check could not finish. Try again when the library is available."
            )

    @Slot()
    def _closed(self) -> None:
        self._stop.set()
        self._links.leave_read()
        self._runner.leave_read()
