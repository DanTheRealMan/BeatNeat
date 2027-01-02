"""Activity's three independent repair pages. A tab is only a name until it is opened."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as m
from beatneat.ui.messages_earlier_changes import REPAIR_EARLIER
from beatneat.ui.page_parts import keep_out
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_places import TOOL_PLACES
from beatneat.ui.tool_words import tool_name
from beatneat.ui.window_widgets import WorkspaceStack

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.tool_run import ToolRunPage


REPAIRS = tuple(key for key, place in TOOL_PLACES.items() if place.page == "activity")


class EarlierChangesPage(QWidget):
    def __init__(
        self,
        window: MainWindow,
        switch: Callable[[str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if parent is not None:
            keep_out(self)
        self.setObjectName("earlierChangesPage")
        self.setAccessibleName(REPAIR_EARLIER())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        layout.addLayout(line)
        self.tabs = QTabBar()
        self.tabs.setObjectName("joinedToolParts")
        self.tabs.setAccessibleName(REPAIR_EARLIER())
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        for key in REPAIRS:
            self.tabs.addTab(tool_name(key, TOOLS_BY_KEY[key].name))
        line.addWidget(self.tabs, 1)
        self.restoration = QPushButton(m.DIR_SETTINGS())
        self.restoration.setObjectName("restorationSettings")
        self.restoration.setProperty("kind", "quiet")
        self.restoration.setProperty("actionIcon", "none")
        menu = QMenu(self.restoration)
        self.restoration.setMenu(menu)
        for field, title in (
            ("credits_restore_genres", m.SETTINGS_FIELD_CREDITS_RESTORE_GENRES),
            ("credits_restore_id3v1_comment", m.SETTINGS_FIELD_CREDITS_RESTORE_COMMENT),
            ("comment_frames_restore_trailer", m.SETTINGS_FIELD_COPIED_COMMENT),
        ):
            action = menu.addAction(title())
            action.setData(field)
            action.setProperty("caption", title())
            action.triggered.connect(
                lambda _on=False, key=field: window.navigation_controller.setup_open_settings(key)
            )

        def values() -> None:
            for action in menu.actions():
                enabled = getattr(window._user_settings, action.data())
                value = m.DIR_ENABLED() if enabled else m.DIR_DISABLED()
                action.setText(f"{action.property('caption')} · {value}")

        menu.aboutToShow.connect(values)
        line.addWidget(self.restoration)
        self.pages: QStackedWidget = WorkspaceStack()
        layout.addWidget(self.pages, 1)
        self._index = 0

        def choose(index: int) -> None:
            # A busy tool may queue the request. Keep the tab on the visible part until then.
            with QSignalBlocker(self.tabs):
                self.tabs.setCurrentIndex(self._index)
            switch(REPAIRS[index])

        self.tabs.currentChanged.connect(choose)

    def show_part(self, key: str, page: ToolRunPage) -> None:
        if self.pages.indexOf(page) < 0:
            self.pages.addWidget(page)
        self.pages.setCurrentWidget(page)
        self._index = REPAIRS.index(key)
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(self._index)
