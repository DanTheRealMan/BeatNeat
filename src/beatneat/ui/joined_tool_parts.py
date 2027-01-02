"""Two entrances to the same task, each keeping its own page, job and history."""

from collections.abc import Callable

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QTabBar, QToolButton, QWidget

from beatneat.ui import messages_tool_places as places
from beatneat.ui import messages_tools_directory as names
from beatneat.ui import messages_tools_shared as shared
from beatneat.ui.tool_shell import ToolShell


def parts(
    parent: QWidget, first: str, second: str, index: int, switch: Callable[[], None]
) -> QTabBar:
    """Navigation only. Never leave the hidden or refused source pointing to its neighbour."""
    tabs = QTabBar(parent)
    tabs.setObjectName("joinedToolParts")
    tabs.setAccessibleName(f"{first} · {second}")
    tabs.setDrawBase(False)
    tabs.setExpanding(False)
    tabs.addTab(first)
    tabs.addTab(second)
    tabs.setCurrentIndex(index)
    for name, label in (
        ("ScrollLeftButton", shared.SCROLL_LEFT),
        ("ScrollRightButton", shared.SCROLL_RIGHT),
    ):
        button = tabs.findChild(QToolButton, name)
        if button is not None:
            button.setAccessibleName(label())
            button.setToolTip(label())

    def change(at: int) -> None:
        if at != index:
            with QSignalBlocker(tabs):
                tabs.setCurrentIndex(index)
            switch()

    tabs.currentChanged.connect(change)
    return tabs


def research_parts(page: ToolShell, index: int, switch: Callable[[], None]) -> QTabBar:
    return header_parts(page, names.DIRECTORY_LOOK_UP(), places.PLACE_RECHECK(), index, switch)


def duplicate_parts(page: QWidget, index: int, switch: Callable[[], None]) -> QTabBar:
    first, second = names.DIRECTORY_SAME(), places.PLACE_ALIKE()
    if isinstance(page, ToolShell):
        return header_parts(page, first, second, index, switch)
    return parts(page, first, second, index, switch)


def header_parts(
    page: ToolShell, first: str, second: str, index: int, switch: Callable[[], None]
) -> QTabBar:
    tabs = parts(page.header, first, second, index, switch)
    # Keep the tabs in the header's focus group, after Help and before the form.
    layout = page.header.layout()
    if layout is not None:
        layout.addWidget(tabs)
    QWidget.setTabOrder(page.header.help_button, tabs)
    return tabs
