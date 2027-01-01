"""Journal first. A fresh comparison of past decisions is a separate view."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.duplicate_removal_history import PAGE, Removal, removal_page
from beatneat.messages import display_number
from beatneat.ui import messages_duplicates as msg
from beatneat.ui.duplicates_presenter import trash_label
from beatneat.ui.journal_time import journal_time_text
from beatneat.ui.local_choices import Choice, PageChoices, Read, Suggestions
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.table_fit import explain_cut_titles


def location(row: Removal) -> str:
    words = []
    if row.available:
        words.append(msg.DUP_HISTORY_FOLDER())
    if row.recycled:
        words.append(msg.DUP_HISTORY_BIN(trash=trash_label()))
    if row.restored:
        words.append(
            msg.DUP_HISTORY_RESTORED()
            if row.restored == row.count
            else msg.DUP_HISTORY_PART(done=row.restored, left=len(row.available))
        )
    if len(row.available) + row.recycled + row.restored < row.count:
        words.append(msg.DUP_HISTORY_UNKNOWN())
    return " · ".join(words)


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
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSortIndicator(-1, Qt.SortOrder.DescendingOrder)
        self.table.setSortingEnabled(True)
        for column, width in enumerate((170, 300, 92, 190)):
            self.table.setColumnWidth(column, max(width, header.sectionSizeHint(column)))
        self.table.setColumnWidth(
            4, max(112, self.fontMetrics().horizontalAdvance(msg.DUP_HISTORY_UNDO()) + 64)
        )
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
                        *row.available.values(),
                        location(row),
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
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            names = ", ".join(row.songs)
            for j, value in enumerate(
                (journal_time_text(row.at), names, display_number(row.count), location(row))
            ):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(i, j, item)
                if (
                    j == 1
                    and wanted
                    and wanted.key == offset
                    and wanted.value == row.at.isoformat() + "|" + str(row.songs)
                ):
                    target = item
            if row.available:
                label = msg.DUP_HISTORY_UNDO()
                if len(row.available) < row.count:
                    label = msg.DUP_HISTORY_UNDO_COUNT(count=len(row.available))
                undo = QPushButton(label, self.table)
                undo.setMinimumHeight(24)
                undo.setAccessibleName(f"{undo.text()} {names}")
                undo.clicked.connect(lambda checked=False, row=row: self.undo.emit(row.available))
                self.table.setCellWidget(i, 4, undo)
                self.table.setRowHeight(i, max(42, undo.sizeHint().height() + 4))
                self.table.setColumnWidth(
                    4, max(self.table.columnWidth(4), undo.sizeHint().width() + 8)
                )
        self.table.setSortingEnabled(True)
        self.table.scrollToTop()
        if target is not None:
            self.table.setCurrentItem(target)
            self.table.scrollToItem(target)
