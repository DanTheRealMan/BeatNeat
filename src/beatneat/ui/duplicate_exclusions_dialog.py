"""Review and forget saved pairs from Settings without reading music."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import date as calendar_date
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.ui_state_repository import ListLayoutState
from beatneat.messages import display_date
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
        self.setWindowTitle(msg.DUP_TICK_PAIRS())
        self.setAccessibleName(msg.DUP_TICK_PAIRS())
        self.setObjectName("duplicateExclusionsDialog")
        self.resize(860, 430)
        self._window = window
        self._changed = changed
        self._offset = 0
        self._total = 0
        factory = window._session_factory
        saved = layout_store(factory).list_layout(factory, _LIST_ID, _COLUMNS)
        self._page_size = (saved.page_size if saved is not None else None) or _PAGE
        self._runner = TaskRunner(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)
        heading = QLabel(msg.DUP_TICK_PAIRS(), self)
        heading.setProperty("typeStyle", "title")
        layout.addWidget(heading)
        note = QLabel(msg.DUP_ASK_INTRO())
        note.setWordWrap(True)
        layout.addWidget(note)
        self._pages = PageChoices()
        self._wanted: str | None = None
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(msg.DUP_ASK_FIND())
        self.search.setAccessibleName(msg.DUP_ASK_FIND())
        enable_search_clear(self.search)
        self._finder = Suggestions(
            self.search, self._find, self._jump, delay=75, reuse_read=True, existing=True
        )
        layout.addWidget(self.search)
        self.pairs = QListWidget()
        self.pairs.setAccessibleName("Saved pairs, their paths when saved and how they are matched")
        self.pairs.setObjectName("duplicateExclusionsList")
        labels = QHBoxLayout()
        labels.setContentsMargins(14, 0, 14, 0)
        for label in (msg.DUP_ASK_FILES(), msg.DUP_ASK_SAVED()):
            head = QLabel(label)
            head.setProperty("typeStyle", "caption")
            labels.addWidget(head)
            if labels.count() == 1:
                labels.addStretch()
        layout.addLayout(labels)
        self.pairs.setSpacing(0)
        self.pairs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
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
        foot = QLabel(msg.DUP_TICK_SAVED())
        foot.setProperty("typeStyle", "caption")
        foot.setWordWrap(True)
        actions.addWidget(foot, 1)
        self.forget = QPushButton(msg.DUP_TICK_FORGET())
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
        self._runner.failed.connect(lambda _phase, message: self._report(message))
        self._runner.busy_changed.connect(self._update_buttons)
        self._read(0)

    def _report(self, message: str) -> None:
        self.status.setText(message)
        self.status.show()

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
            self._report(msg.DUP_ASK_READING())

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
            self._report,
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
            paths = [PureWindowsPath(path) for path in pair["paths"]]
            saved = str(pair.get("remembered_at") or "")[:10]
            if saved:
                with contextlib.suppress(ValueError):
                    saved = display_date(calendar_date.fromisoformat(saved))
            folders = " · ".join(dict.fromkeys(" / ".join(p.parent.parts[-2:]) for p in paths))
            heading = f"{paths[0].stem}, {msg.DUP_TICK_FILES(n=len(paths))}"
            item = QListWidgetItem(self.pairs)
            entry = QWidget(self.pairs)
            entry.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            entry.setObjectName("duplicateSavedRow")
            across = QHBoxLayout(entry)
            across.setContentsMargins(12, 4, 12, 4)
            names = QVBoxLayout()
            names.setSpacing(1)
            for value, style in ((heading, "bodyStrong"), (folders, "caption")):
                label = QLabel()
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setText(value)
                label.setProperty("typeStyle", style)
                if style == "bodyStrong":
                    label.setObjectName("savedHeading")
                label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                names.addWidget(label)
            across.addLayout(names, 1)
            date = QLabel()
            date.setTextFormat(Qt.TextFormat.PlainText)
            date.setText(saved)
            across.addWidget(date)
            item.setSizeHint(QSize(0, max(54, entry.sizeHint().height())))
            self.pairs.setItemWidget(item, entry)
            entry.setAutoFillBackground(False)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{heading} {saved}\n{copies}")
            item.setData(Qt.ItemDataRole.UserRole, pair["id"])
            item.setToolTip(copies)
            if wanted == str(pair["id"]):
                self.pairs.setCurrentItem(item)
                self.pairs.scrollToItem(item)
        self.status.setVisible(not entries)
        self.status.setText(msg.DUP_ASK_EMPTY())
        if self.pairs.currentItem() is None and entries:
            self.pairs.setCurrentRow(0)
        self._update_buttons()

    def _update_buttons(self, _busy: bool = False) -> None:
        available = not self._runner.busy
        self.pager.set_state(self._offset // self._page_size, self._page_size, self._total)
        self.search.setEnabled(available)
        self.pager.setVisible(self._total > self._page_size)
        self.pager.setEnabled(available)
        self.forget.setEnabled(available and self.pairs.currentItem() is not None)
        self.close_button.setEnabled(available)

    def reject(self) -> None:
        if not self._runner.busy:
            super().reject()
