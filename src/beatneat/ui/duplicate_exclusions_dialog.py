"""Review and forget saved pairs from Settings without reading music."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from beatneat.db.ui_state_repository import ListLayoutState
from beatneat.ui import messages_duplicates as msg
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.local_choices import Choice, PageChoices, Read, Suggestions
from beatneat.ui.page_controls import PageControls
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import save_list_preferences
from beatneat.ui.write_access_question import SameClick

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

_PAGE = 50
_LIST_ID = "duplicate-exclusions"
_COLUMNS = ("pair",)
_COPY_BASIS = {"inventory_audio": "Library track and its audio", "exact_file": "This exact file"}


class DuplicateExclusionsDialog(QDialog):
    def __init__(self, window: MainWindow, *, changed: Callable[[], None]) -> None:
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Saved pairs")
        self.setAccessibleName("Pairs marked Not duplicates")
        self.setObjectName("duplicateExclusionsDialog")
        self.resize(780, 380)
        self._window = window
        self._changed = changed
        self._offset = 0
        self._total = 0
        factory = window._session_factory
        saved = layout_store(factory).list_layout(factory, _LIST_ID, _COLUMNS)
        self._page_size = (saved.page_size if saved is not None else None) or _PAGE
        self._runner = TaskRunner(self)

        layout = QVBoxLayout(self)
        note = QLabel("Forget a pair to let a future comparison consider those copies again.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._pages = PageChoices()
        self._wanted: str | None = None
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(msg.DUP_FIND_PAIR())
        self.search.setAccessibleName(msg.DUP_FIND_PAIR())
        enable_search_clear(self.search)
        self._finder = Suggestions(
            self.search, self._find, self._jump, delay=75, reuse_read=True, existing=True
        )
        layout.addWidget(self.search)
        self.pairs = QListWidget()
        self.pairs.setAccessibleName("Saved pairs, their paths when saved and how they are matched")
        self.pairs.setObjectName("duplicateExclusionsList")
        self.pairs.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self.pairs, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.pager = PageControls()
        self.pager.page_requested.connect(lambda page: self._read(page * self._page_size))
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.forget = QPushButton("Forget this pair")
        self.forget.setObjectName("duplicateExclusionsForget")
        # Enter in the search must never forget a pair, also when no pair matches.
        self.forget.setAutoDefault(False)
        self.forget.clicked.connect(self._forget)
        actions.addWidget(self.forget)
        self.close_button = QPushButton("Close")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(lambda _phase, message: self.status.setText(message))
        self._runner.busy_changed.connect(self._update_buttons)
        self._read(0)

    def _find(self, query: str) -> Read:
        create = self._window._create_ui_automation_service
        size = self._page_size

        def page(offset: int) -> tuple[list[Choice], int | None]:
            listing = create().duplicate_exclusions(limit=size, offset=offset)
            options = [
                Choice(
                    " · ".join([*pair["paths"], str(pair.get("remembered_at", ""))]),
                    str(pair["id"]),
                    offset,
                    tuple(pair["paths"]),
                )
                for pair in listing["exclusions"]
            ]
            following = offset + len(options)
            return options, following if following < listing["total"] else None

        return self._pages.find(query, page)

    def _jump(self, choice: Choice) -> None:
        if not self._runner.busy:
            self._wanted = choice.value
            self._read(choice.key)

    def _read(self, offset: int) -> None:
        self._finder.dismiss()
        self._pages.clear()
        size = self._page_size

        def work(_progress: Callable[..., None]) -> object:
            service = self._window._create_ui_automation_service()
            return service.duplicate_exclusions(limit=size, offset=offset)

        if self._runner.start("list", work):
            self._offset = offset
            self.status.setText("Reading saved pairs…")

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        save_list_preferences(
            self._window._session_factory,
            _LIST_ID,
            ListLayoutState(_COLUMNS, {}, None, False, size),
        )
        self._read(0)

    def _forget(self) -> None:
        item = self.pairs.currentItem()
        if item is None or self._window.writer_lease_controller.change_refused(
            self.status.setText,
            action="forget this pair",
            # 0.9.7 review: once this window writes, only the pair clicked, in this window.
            retry=SameClick(self._forget, self._current_pair, "Forget"),
        ):
            return
        key = str(item.data(Qt.ItemDataRole.UserRole))

        def work(_progress: Callable[..., None]) -> object:
            service = self._window._create_ui_automation_service()
            return service.forget_duplicate_exclusion(exclusion_id=key)

        self._runner.start("forget", work)

    def _current_pair(self) -> object:
        item = self.pairs.currentItem()  # RuntimeError once this window was deleted
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def _succeeded(self, phase: str, value: object) -> None:
        if phase == "forget":
            if isinstance(value, dict) and value.get("forgotten"):
                self._changed()
            self._read(self._offset)
            return
        if isinstance(value, dict):
            self._show_listing(value)

    def _show_listing(self, listing: dict[str, Any]) -> None:
        entries = listing["exclusions"]
        self._total = int(listing["total"])
        if self._offset and self._offset >= self._total:
            self._read(max(0, (self._total - 1) // self._page_size) * self._page_size)
            return
        self.pairs.clear()
        wanted, self._wanted = self._wanted, None
        for pair in entries:
            copies = "\n".join(
                f"{path}\n{_COPY_BASIS[basis]}"
                for path, basis in zip(pair["paths"], pair["bases"], strict=True)
            )
            item = QListWidgetItem(copies, self.pairs)
            item.setData(Qt.ItemDataRole.UserRole, pair["id"])
            item.setToolTip(copies)
            if wanted == str(pair["id"]):
                self.pairs.setCurrentItem(item)
                self.pairs.scrollToItem(item)
        self.status.setText(f"{self._total:,} saved pairs." if self._total else "No saved pairs.")
        self._update_buttons()

    def _update_buttons(self, _busy: bool = False) -> None:
        available = not self._runner.busy
        self.pager.set_state(self._offset // self._page_size, self._page_size, self._total)
        self.search.setEnabled(available)
        self.pager.setEnabled(available)
        self.forget.setEnabled(available and self.pairs.currentItem() is not None)
        self.close_button.setEnabled(available)

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()
