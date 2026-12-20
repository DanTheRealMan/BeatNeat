"""The first open of Duplicates (0.8.65): the page's parts are made where they are shown.

A part that is made in one widget and then placed in another tells every widget in it that its
style changed. The rebuilt page did that with the copies table, the pane that says why a copy is
kept, and the row of buttons: its first open paused the window 1.35 times as long as in 0.8.64.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.lazy_pages import build_page

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.duplicates_workspace import DuplicateComparison, DuplicatesWorkspace
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.page_controls import PageControls


class _Moves(QObject):
    """The named widgets that got another parent after they were made."""

    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # A widget being made has no name yet, so only a later move is listed.
        if event.type() == QEvent.Type.ParentChange and watched.objectName():
            self.names.append(watched.objectName())
        return False


@pytest.fixture
def moves(qapp: QApplication) -> Iterator[_Moves]:
    seen = _Moves()
    qapp.installEventFilter(seen)
    yield seen
    qapp.removeEventFilter(seen)


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[MainWindow]:
    engine = create_database(tmp_path / "library.db")
    made = MainWindow(create_session_factory(engine), user_settings=UserSettings())
    qtbot.addWidget(made)
    made.resize(1400, 900)
    yield made
    made.close()


def test_the_page_makes_its_parts_where_they_are_shown(window: MainWindow, moves: _Moves) -> None:
    page = build_page(window, Workspace.DUPLICATES)
    assert isinstance(page, DuplicatesWorkspace)

    parts = {
        page.comparison.copy_table.objectName(),
        page.comparison.reasons_scroll.objectName(),
        page.comparison.remove_button.objectName(),
        page.comparison.byte_check_button.objectName(),
        page.comparison.keep_other_button.objectName(),
    }
    assert parts.isdisjoint(moves.names)
    assert page.comparison.copy_table.parentWidget().objectName() == "duplicateCopyListPanel"
    assert page.comparison.reasons_scroll.parentWidget() is page.copies_splitter
    assert page.comparison.footer.parentWidget() is page.compared_view


def test_the_middle_pane_starts_as_wide_as_the_buttons_need(
    window: MainWindow, qtbot, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = DuplicateComparison.__init__

    def with_a_wide_button(self: DuplicateComparison, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        self.remove_button.setMinimumWidth(700)  # wider than its pane with any font

    monkeypatch.setattr(DuplicateComparison, "__init__", with_a_wide_button)
    page = build_page(window, Workspace.DUPLICATES)
    window.workspace_stack.setCurrentWidget(page)
    page.show_compared(True)
    window.show()
    qtbot.waitExposed(window)

    groups, middle, reasons = page.copies_splitter.sizes()
    assert middle > groups + 100
    assert middle > reasons + 100
    # The buttons' width sets only where the pane starts: it can still be made narrower.
    assert page.copies_splitter.widget(1).minimumWidth() == 0


def test_a_comparison_on_its_own_keeps_all_its_parts(qtbot) -> None:
    comparison = DuplicateComparison()
    qtbot.addWidget(comparison)
    for part in (comparison.copy_table, comparison.reasons_scroll, comparison.footer):
        assert comparison.isAncestorOf(part)
    assert comparison.layout().indexOf(comparison.footer) >= 0


def test_the_page_controls_make_their_widgets_in_place(qtbot, moves: _Moves) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    controls = PageControls(host)

    assert not [name for name in moves.names if name.startswith("pageControls")]
    assert all(
        child.parentWidget() is controls
        for child in controls.findChildren(QWidget)
        if child.objectName().startswith("pageControls")
    )
