"""Compact navigation for lists whose controllers own the page reads."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QToolButton, QWidget

from beatneat.db.ui_state_repository import LIST_PAGE_SIZES
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon


class PageControls(QWidget):
    """Display a zero-based page supplied by the caller and request new pages."""

    page_sizes: tuple[int, ...] = LIST_PAGE_SIZES
    page_requested = Signal(int)
    page_size_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pageControls")
        self.setAccessibleName(words.LIBRARY_PAGE_CONTROLS())
        self._page = 0
        self._last_page: int | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._first = self._button("First", words.LIBRARY_PAGE_FIRST(), "collapse")
        self._first.clicked.connect(lambda: self.page_requested.emit(0))
        layout.addWidget(self._first)

        self._back = self._button("Back", words.LIBRARY_PAGE_BACK(), "back")
        self._back.clicked.connect(lambda: self.page_requested.emit(self._page - 1))
        layout.addWidget(self._back)

        self._status = QLabel(self)
        self._status.setObjectName("pageControlsStatus")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._status)

        self._next = self._button("Next", words.LIBRARY_PAGE_NEXT(), "forward")
        self._next.clicked.connect(lambda: self.page_requested.emit(self._page + 1))
        layout.addWidget(self._next)

        self._last = self._button("Last", words.LIBRARY_PAGE_LAST(), "expand")
        self._last.clicked.connect(self._request_last)
        layout.addWidget(self._last)

        layout.addSpacing(8)
        self._sizes = QComboBox(self)
        self._sizes.setObjectName("pageControlsRowsPerPage")
        self._sizes.setAccessibleName(words.LIBRARY_PAGE_SIZE())
        self._sizes.setToolTip(words.LIBRARY_PAGE_SIZE_HINT())
        self._sizes.setMinimumHeight(24)
        self._sizes.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for size in self.page_sizes:
            self._sizes.addItem(str(size), size)
        self._sizes.currentIndexChanged.connect(self._request_size)
        size_label = QLabel(words.LIBRARY_PAGE_SIZE(), self)
        size_label.setObjectName("pageControlsSizeLabel")
        size_label.setBuddy(self._sizes)
        size_label.setAccessibleName(words.LIBRARY_PAGE_SIZE())
        size_label.setToolTip(self._sizes.toolTip())
        layout.addWidget(size_label)
        layout.addWidget(self._sizes)
        layout.addStretch()
        self.set_state(0, 100, 0)

    def set_state(
        self,
        page: int,
        page_size: int,
        total_rows: int | None,
        *,
        loaded_rows: int | None = None,
        capped: bool = False,
    ) -> None:
        """Update navigation without a request. A capped list has no reachable last page."""
        size_index = self._sizes.findData(page_size)
        if size_index < 0:
            raise ValueError("Page size must be one of the available rows-per-page choices.")

        last = None if total_rows is None else max(0, (total_rows - 1) // page_size)
        self._page = max(0, page) if last is None else max(0, min(page, last))
        self._last_page = last
        status = (
            words.LIBRARY_PAGE_UNKNOWN(page=self._page + 1)
            if last is None
            else words.LIBRARY_PAGE_KNOWN(page=self._page + 1, pages=last + 1)
        )
        self._status.setText(status)
        self._status.setAccessibleName(status)
        self._status.setToolTip(status)
        self._first.setEnabled(self._page > 0)
        self._back.setEnabled(self._page > 0)
        has_next = last is None or self._page < last
        loaded_end = loaded_rows is not None and (self._page + 1) * page_size >= loaded_rows
        self._next.setEnabled(has_next and not loaded_end)
        self._next.setToolTip(words.LIBRARY_PAGE_END() if loaded_end else words.LIBRARY_PAGE_NEXT())
        self._last.setEnabled(not capped and last is not None and self._page < last)
        last_tip = words.LIBRARY_PAGE_LAST()
        if capped:
            last_tip = words.LIBRARY_PAGE_LIMIT()
        elif last is None:
            last_tip = words.LIBRARY_PAGE_COUNTING()
        self._last.setToolTip(last_tip)
        with QSignalBlocker(self._sizes):
            self._sizes.setCurrentIndex(size_index)

    def _button(self, name: str, accessible_name: str, icon: str) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName(f"pageControls{name}")
        button.setAccessibleName(accessible_name)
        button.setToolTip(accessible_name)
        button.setFixedSize(24, 24)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setProperty("actionIcon", icon)
        set_action_icon(button, icon, size=14)
        return button

    def _request_last(self) -> None:
        if self._last_page is not None:
            self.page_requested.emit(self._last_page)

    def _request_size(self, index: int) -> None:
        self.page_size_changed.emit(self.page_sizes[index])
