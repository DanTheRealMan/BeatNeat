"""Journal first. A fresh comparison of past decisions is a separate view."""

from datetime import UTC
from pathlib import PureWindowsPath

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.duplicate_removal_history import PAGE, Removal, removal_page
from beatneat.messages import display_date, display_number
from beatneat.ui import messages_duplicates as msg
from beatneat.ui import messages_duplicates as text
from beatneat.ui.action_icons import action_icon
from beatneat.ui.duplicates_presenter import trash_label
from beatneat.ui.journal_time import journal_time_text
from beatneat.ui.local_choices import Choice, PageChoices, Read, Suggestions
from beatneat.ui.page_controls import PageControls
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.table_fit import TableFit, TableFitter, explain_cut_titles


def location(row: Removal) -> str:
    words = []
    if row.restored:
        words.append(
            "✓ "
            + (
                msg.DUP_HISTORY_RESTORED()
                if row.restored == row.count
                else text.DUP_BACK_RESTORED(count=row.restored)
            )
        )
    if row.available:
        words.append("↶ " + text.DUP_BACK_READY(count=len(row.available)))
    if row.recycled:
        words.append(text.DUP_BACK_BIN(count=row.recycled, trash=trash_label()))
    missing = row.count - row.restored - row.recycled - len(row.available)
    if missing > 0:
        words.append(text.DUP_BACK_MISSING(count=missing))
    return "   ".join(words)


class RemovalHistory(QWidget):
    requested = Signal(int)
    undo = Signal(object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.offset = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._pages = PageChoices()
        self._wanted: Choice | None = None
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(msg.DUP_FIND_REMOVAL())
        self.search.setAccessibleName(msg.DUP_FIND_REMOVAL())
        enable_search_clear(self.search)
        self._finder = Suggestions(
            self.search, self._find, self._jump, delay=75, reuse_read=True, existing=True
        )
        layout.addWidget(self.search)
        self.empty = QLabel(self)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        self.table = QTableWidget(0, 5, self)
        self.table.setAccessibleName(msg.DUP_HISTORY_BACK())
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setHorizontalHeaderLabels(
            [
                msg.DUP_HISTORY_TIME(),
                msg.DUP_HISTORY_SONGS(),
                msg.DUP_HISTORY_COUNT(),
                msg.DUP_HISTORY_STATE(),
                msg.DUP_HISTORY_UNDO(),
            ]
        )
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(max(42, self.fontMetrics().height() + 20))
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self._fitter = TableFitter(self.table, TableFit(elastic={1: 5}))
        self._expanded: int | None = None
        self.table.cellClicked.connect(self._toggle)
        self._expand_key = QShortcut(QKeySequence(Qt.Key.Key_Space), self.table)
        self._expand_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._expand_key.activated.connect(lambda: self._toggle(self.table.currentRow(), 0))
        header.sectionPressed.connect(self._collapse)
        header.setSortIndicator(-1, Qt.SortOrder.DescendingOrder)
        self.table.setSortingEnabled(True)
        for column, width in enumerate((192, 300, 74, 254)):
            self.table.setColumnWidth(column, max(width, header.sectionSizeHint(column)))
        self.table.setColumnWidth(
            4, max(112, self.fontMetrics().horizontalAdvance(msg.DUP_HISTORY_UNDO()) + 64)
        )
        self.table.setShowGrid(False)
        explain_cut_titles(header)
        layout.addWidget(self.table, 1)
        pager = QHBoxLayout()
        self.newer = QPushButton(msg.DUP_HISTORY_NEWER(), self)
        self.older = QPushButton(msg.DUP_HISTORY_OLDER(), self)
        self.newer.clicked.connect(lambda: self.requested.emit(max(0, self.offset - PAGE)))
        self.older.clicked.connect(lambda: self.requested.emit(self.offset + PAGE))
        pager.addWidget(self.newer)
        pager.addWidget(self.older)
        pager.addStretch()
        layout.addLayout(pager)
        self.show_rows([], False, 0)
        self.empty.clear()

    def _collapse(self) -> None:
        if self._expanded is not None:
            index, self._expanded = self._expanded, None
            self.table.removeRow(index + 1)
            item = self.table.item(index, 0)
            if item is not None:
                item.setIcon(action_icon("forward", size=14))
            self.table.setSortingEnabled(True)

    def _toggle(self, index: int, column: int) -> None:
        if index < 0 or column == 4:
            return
        item = self.table.item(index, 0)
        if item is None:
            return
        row = item.data(Qt.ItemDataRole.UserRole)
        close = index == self._expanded
        self._collapse()
        if close or not isinstance(row, Removal) or not row.files:
            return
        index = item.row()
        self._expanded = index
        self.table.setSortingEnabled(False)
        item.setIcon(action_icon("caret-down", size=14))
        pos = index + 1
        self.table.insertRow(pos)
        self.table.setSpan(pos, 0, 1, 5)
        scroll = QScrollArea(self.table)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setAccessibleName(text.DUP_BACK_FILES())
        self.table.setCellWidget(pos, 0, scroll)
        self._files(scroll, row, pos, 0)

    def _files(
        self, scroll: QScrollArea, row: Removal, pos: int, offset: int, size: int = PAGE
    ) -> None:
        details = QWidget(scroll)
        grid = QGridLayout(details)
        grid.setContentsMargins(36, 4, 12, 4)
        grid.setVerticalSpacing(0)
        for column, share in enumerate((34, 27, 12, 23)):
            grid.setColumnStretch(column, share)
        height = max(34, self.fontMetrics().height() + 12)
        for i, file in enumerate(row.files[offset : offset + size]):
            path = PureWindowsPath(file.path)
            if file.restored_at:
                date = file.restored_at
                local = (date if date.tzinfo else date.replace(tzinfo=UTC)).astimezone()
                state = "✓ " + msg.DUP_HISTORY_RESTORED() + " " + display_date(local.date())
            elif file.operation in row.available:
                state = "↶ " + text.DUP_BACK_FOLDER()
            elif file.destination == "windows_recycle_bin":
                state = msg.DUP_HISTORY_BIN(trash=trash_label())
            else:
                state = msg.DUP_HISTORY_UNKNOWN()
            for j, value in enumerate(
                (
                    path.name,
                    " / ".join(path.parent.parts[-2:]),
                    storage_size(file.size) if file.size is not None else "—",
                    state,
                )
            ):
                label = QLabel(details)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                label.setText(value)
                label.setToolTip(file.path if j < 2 else value)
                label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                label.setMinimumHeight(height)
                grid.addWidget(label, i, j)
        if len(row.files) > size or size != PAGE:
            pager = PageControls()
            pager.set_state(offset // size, size, len(row.files))
            pager.page_size_changed.connect(lambda size: self._files(scroll, row, pos, 0, size))
            pager.page_requested.connect(
                lambda page: self._files(scroll, row, pos, page * size, size)
            )
            grid.addWidget(pager, size, 0, 1, 4)
        scroll.setWidget(details)
        scroll.verticalScrollBar().setValue(0)
        self.table.setRowHeight(pos, min(5, len(row.files)) * height + 14)

    def _find(self, query: str) -> Read:
        factory = getattr(self.window(), "_session_factory", None)

        def page(offset: int) -> tuple[list[Choice], int | None]:
            if factory is None:
                return [], None
            rows, more = removal_page(factory, offset)
            options = []
            for row in rows:
                label = " · ".join(
                    (
                        journal_time_text(row.at),
                        ", ".join(row.songs),
                        *(file.path for file in row.files),
                    )
                )
                key = row.at.isoformat() + "|" + str(row.songs)
                options.append(Choice(label, key, offset, row.songs))
            return options, offset + PAGE if more else None

        return self._pages.find(query, page)

    def _jump(self, choice: Choice) -> None:
        self._wanted = choice
        self.requested.emit(choice.key)

    def show_rows(self, rows: list[Removal], more: bool, offset: int) -> None:
        self._pages.clear()
        self._finder.dismiss()
        wanted, self._wanted = self._wanted, None
        target = None
        self.offset = offset
        self.empty.setText(msg.DUP_HISTORY_HERE())
        self.empty.setVisible(not rows)
        self.table.setVisible(bool(rows))
        self.newer.setVisible(offset > 0)
        self.older.setVisible(more)
        # Install every song and its Undo button together before applying the user's sort.
        self.table.setSortingEnabled(False)
        self._expanded = None
        self.table.clearSpans()
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            names = ", ".join(row.songs)
            for j, value in enumerate(
                (journal_time_text(row.at), names, display_number(row.count), location(row))
            ):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if j == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row)
                    item.setIcon(action_icon("forward", size=14))
                    item.setData(
                        Qt.ItemDataRole.AccessibleTextRole, value + " " + text.DUP_BACK_FILES()
                    )
                if j == 3:
                    width = self.table.columnWidth(3) - 20
                    self.table.setRowHeight(
                        i,
                        max(
                            42,
                            self.fontMetrics()
                            .boundingRect(0, 0, width, 500, int(Qt.TextFlag.TextWordWrap), value)
                            .height()
                            + 12,
                        ),
                    )
                self.table.setItem(i, j, item)
                if (
                    j == 1
                    and wanted
                    and wanted.key == offset
                    and wanted.value == row.at.isoformat() + "|" + str(row.songs)
                ):
                    target = item
            if row.available:
                label = (text.DUP_BACK_OTHER if row.restored else text.DUP_BACK_UNDO)(
                    count=len(row.available)
                )
                undo = QPushButton(label, self.table)
                undo.setMinimumHeight(24)
                undo.setAccessibleName(f"{undo.text()} {names}")
                undo.clicked.connect(lambda checked=False, row=row: self.undo.emit(row.available))
                self.table.setCellWidget(i, 4, undo)
                self.table.setRowHeight(
                    i, max(self.table.rowHeight(i), undo.sizeHint().height() + 4)
                )
                self.table.setColumnWidth(
                    4, max(self.table.columnWidth(4), undo.sizeHint().width() + 8)
                )
        self.table.setSortingEnabled(True)
        self.table.scrollToTop()
        if target is not None:
            self.table.setCurrentItem(target)
            self.table.scrollToItem(target)
