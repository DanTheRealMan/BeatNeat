"""0.9.13: the main menu is painted again at every change of page, and asks Qt little for it.

Each question from Python to Qt may wait for a worker thread's turn to end. The menu asked several
hundred for one painting, a tenth of a second of each page's opening."""

import sys
from collections.abc import Callable
from types import FrameType
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QHoverEvent, QImage
from PySide6.QtWidgets import QApplication
from tests.ui.test_v0913_main_menu import Frame, _rect, _settle
from tests.ui.test_v0913_main_menu import frame as frame

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.appearance import appearance_stylesheet
from beatneat.ui.documentation_rendering import navigation_icon
from beatneat.ui.main_menu import MainMenu
from beatneat.ui.menu_list import MENU_NAME_ROLE
from beatneat.ui.navigation_map import Workspace

# One painting of the whole menu: nine rows, four boxes, the number and the mark.
QUESTIONS = 220


def _questions(act: Callable[[], object]) -> int:
    """How often Python and Qt call each other while ``act`` runs."""

    asked = 0

    def count(_frame: FrameType, event: str, _what: object) -> None:
        nonlocal asked
        asked += event == "c_call"

    sys.setprofile(count)
    try:
        act()
    finally:
        sys.setprofile(None)
    return asked


@pytest.mark.parametrize("choice", ["wide", "narrow"])
def test_a_change_of_page_paints_the_menu_with_few_questions(
    frame: Callable[..., Frame], choice: str
) -> None:
    menu = frame(choice=choice).menu
    menu.rail.set_count(Workspace.REVIEW, 1_204)
    # Each row was the chosen one before.
    for row in (Workspace.LIBRARY, Workspace.TOOLS, Workspace.HOME):
        menu.list.setCurrentRow(row)
        menu.list.viewport().repaint()
    asked = []
    for row in (Workspace.LIBRARY, Workspace.TOOLS):
        menu.list.setCurrentRow(row)
        asked.append(_questions(menu.list.viewport().repaint))
    assert 0 < max(asked) < QUESTIONS, asked


def _picture(menu: MainMenu) -> QImage:
    return menu.grab().toImage()


def _point_at(menu: MainMenu, workspace: Workspace) -> None:
    at = QPointF(_rect(menu, workspace).center())
    there = QPointF(menu.list.viewport().mapToGlobal(at))
    for kind in (QEvent.Type.HoverEnter, QEvent.Type.HoverMove):
        QApplication.sendEvent(menu.list.viewport(), QHoverEvent(kind, at, there, QPointF(-1, -1)))


def _german(menu: MainMenu) -> None:
    with using_catalog(load_catalog("de")):
        other = MainMenu(navigation_icon)
    for row in range(menu.list.count()):
        name = other.list.item(row).data(MENU_NAME_ROLE)
        menu.list.item(row).setData(MENU_NAME_ROLE, name)
    other.deleteLater()


def _scroll(menu: MainMenu) -> None:
    menu.window().resize(menu.window().width(), 260)
    _settle()
    bar = menu.list.verticalScrollBar()
    assert bar.maximum() > 0
    bar.setValue(bar.maximum())


CHANGES: dict[str, Callable[[MainMenu], Any]] = {
    "page": lambda menu: menu.list.setCurrentRow(Workspace.TOOLS),
    "pointed at": lambda menu: _point_at(menu, Workspace.ACTIVITY),
    "keyboard": lambda menu: menu.list._outline(True),
    "look": lambda menu: menu.window().setStyleSheet(appearance_stylesheet("light", "medium")),
    "text size": lambda menu: menu.window().setStyleSheet(
        appearance_stylesheet("midnight", "large")
    ),
    "font": lambda menu: menu.list.setStyleSheet("font-size: 15pt; font-style: italic;"),
    "form": lambda menu: menu.toggle(),
    "language": _german,
    "number": lambda menu: menu.rail.set_count(Workspace.REVIEW, 9_481),
    "job": lambda menu: menu.show_jobs(1, 0.4),
    "hidden row": lambda menu: menu.list.item(Workspace.DUPLICATES).setHidden(True),
    "pictures": lambda menu: menu.list.item(Workspace.TOOLS).setIcon(navigation_icon("home")),
    "height": lambda menu: menu.window().resize(menu.window().width(), 620),
    "scrolled": _scroll,
}


@pytest.mark.parametrize("choice", ["wide", "narrow"])
@pytest.mark.parametrize("change", CHANGES)
def test_what_the_menu_keeps_goes_when_it_changes(
    frame: Callable[..., Frame], change: str, choice: str
) -> None:
    shown = frame(choice=choice)
    menu = shown.menu
    shown.activateWindow()
    menu.list.setCurrentRow(Workspace.LIBRARY)
    menu.list.setFocus(Qt.FocusReason.MouseFocusReason)
    if change == "keyboard" and not menu.list.hasFocus():
        pytest.skip("this platform gives a test window no focus")
    _settle()
    before = _picture(menu)
    assert _picture(menu) == before
    CHANGES[change](menu)
    _settle()
    kept = _picture(menu)
    assert kept != before
    menu.list._drawn = None  # painted from nothing
    assert _picture(menu) == kept
