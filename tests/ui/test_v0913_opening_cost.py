"""0.9.13: a tool page opens in one turn of the window, so it does no work twice and none in vain.

Under the window's style sheet Qt styles a part again each time that it moves, and measures
everything that stands in a splitter. Not measured in seconds here: what is styled, built and
drawn while the page opens."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from tests.ui.sound_pages import FakeSound, open_shop, workshop
from tests.ui.test_v0833b_responsive_shell import _window

from beatneat.domain.sound_chain import StepKind
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.page_parts import show_with_page
from beatneat.ui.tool_header import TouchChips
from beatneat.ui.tools_open_audio import open_sound_workshop
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout


def _styled(part: QWidget) -> bool:
    return part.testAttribute(Qt.WidgetAttribute.WA_WState_Polished)


class _Windows(QObject):
    """Every widget that became a window of its own."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[str] = []

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.seen.append(f"{type(watched).__name__} {watched.objectName()}")
        return False


# A part and its page ------------------------------------------------------------------------------


def test_a_part_comes_into_view_with_its_page(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    column = QVBoxLayout(page)
    part = QPushButton("Paper Moons")
    part.hide()
    column.addWidget(part)
    show_with_page(part, True)
    assert not _styled(part), "it waits for its page"
    assert not part.isHidden() and page.sizeHint().height() > part.sizeHint().height()
    page.show()
    assert part.isVisible() and _styled(part)

    show_with_page(part, False)
    assert part.isHidden() and not part.isVisible()
    show_with_page(part, True)
    assert part.isVisible(), "in a page that is in view it shows at once"


def test_a_part_that_was_taken_back_stays_hidden(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    part = QLabel("Paper Moons", page)
    show_with_page(part, True)
    show_with_page(part, False)
    page.show()
    assert part.isHidden()


# The header and its rows --------------------------------------------------------------------------


def test_the_same_touches_keep_their_chips(qtbot: Any) -> None:
    page = QWidget()
    qtbot.addWidget(page)
    chips = TouchChips()
    QVBoxLayout(page).addWidget(chips)
    chips.set_touches(("files", "undo_here"))
    first = list(chips.chips)
    chips.set_touches(("files", "undo_here"))
    assert all(new is old for new, old in zip(chips.chips, first, strict=True))
    assert not chips.isHidden()
    usual = first[0].toolTip()
    chips.set_tip("files", "Only the list is a file.")
    chips.set_touches(("files", "undo_here"))
    assert chips.chips[0].toolTip() == usual
    chips.set_touches(("server",), server="Navidrome")
    assert "Navidrome" in chips.chips[0].text()
    chips.set_touches(("server",), server="Kodi")
    assert "Kodi" in chips.chips[0].text()
    chips.set_touches(("reads",))
    assert len(chips.chips) == 1


@pytest.mark.parametrize("kind", [WrappingRowLayout, EqualColumnsLayout])
def test_a_row_knows_what_changed_in_it(qtbot: Any, kind: Any) -> None:
    """It keeps the sizes of its items only until one of them changes."""

    holder = QWidget()
    qtbot.addWidget(holder)
    row = kind(holder)
    first, second = QPushButton("Play"), QPushButton("Stop")
    for button in (first, second):
        row.addWidget(button)
    holder.show()
    both = row.sizeHint().width()
    assert row.sizeHint().width() == both
    first.setText("Play every song of this album from the beginning")
    longer = row.sizeHint().width()
    assert longer > both and row.minimumSize().width() >= first.minimumSizeHint().width()
    second.hide()
    assert row.sizeHint().width() < longer
    second.show()
    assert row.sizeHint().width() == longer
    assert row.takeAt(1).widget() is second
    assert row.sizeHint().width() < longer
    second.setParent(None)
    second.deleteLater()


# The Sound workshop -------------------------------------------------------------------------------


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Any:
    window = _window(qtbot, tmp_path)
    window.resize(1280, 860)
    window.show()
    return window


def test_the_goals_open_without_what_waits_for_one(qtbot: Any, window: Any) -> None:
    window.navigation.setCurrentRow(Workspace.TOOLS)
    windows = _Windows()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(windows)
    try:
        open_sound_workshop(window.tools_wiring)
    finally:
        application.removeEventFilter(windows)
    shop = window.tools_workspace._sound_workshop
    page = shop.steps
    assert not windows.seen, "the mark of a goal was a window for a moment"
    assert shop.head.shows_goals and shop.head.isVisible()
    assert not _styled(page.settings_card) and not _styled(page.table)

    shop.head.goal_cards["car"].click()
    assert page.splitter.isVisible() and page.settings_card.isVisible()
    assert [page.splitter.indexOf(part) for part in (page.body, page.inspector)] == [0, 1]


@pytest.mark.parametrize("step", [None, StepKind.SAVE, StepKind.LOUDNESS, StepKind.CUT])
def test_the_workshop_opens_from_another_page_of_the_window(window: Any, step: Any) -> None:
    """Its page is built where it will stand, also while Tools is out of view."""

    window.navigation.setCurrentRow(Workspace.LIBRARY)
    open_sound_workshop(window.tools_wiring, Workspace.LIBRARY, step=step)
    shop = window.tools_workspace._sound_workshop
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert shop.page.isVisible() and shop.head.shows_goals is (step is None)
    assert shop.chain.kinds == (() if step is None else (step,))


@pytest.mark.parametrize("before", [Workspace.LIBRARY, Workspace.TOOLS])
@pytest.mark.parametrize("key", ["playlists", "tempo_key"])
def test_the_other_pages_open_where_they_will_stand(window: Any, key: str, before: Any) -> None:
    window.navigation.setCurrentRow(before)
    window.tools_wiring.open_tool(key)
    wiring, tools = window.tools_wiring, window.tools_workspace
    page = wiring._playlists_page if key == "playlists" else tools._tempo_key_page
    assert page.isVisible() and tools.pages.currentWidget() is page


def test_the_room_is_shared_once_the_results_show(qtbot: Any) -> None:
    shop = workshop(qtbot, FakeSound())
    open_shop(qtbot, shop, step=StepKind.SAVE)
    page = shop.steps
    assert page.splitter.isVisible() and not page._unshared
    page.splitter.setSizes([300, 690])
    chosen = page.splitter.sizes()
    page.hide()
    page.show()
    assert page.splitter.sizes() == chosen, "what the person chose stays"


def test_the_player_comes_with_the_first_goal(window: Any) -> None:
    open_sound_workshop(window.tools_wiring)
    shop = window.tools_workspace._sound_workshop
    page = shop.steps
    assert shop.head.shows_goals and page.listening is None
    shop.head.goal_cards["car"].click()
    panel = page.listening
    assert panel is not None and page.pane_column.indexOf(panel) == 1
    shop.show_goals()
    shop.head.goal_cards["car"].click()
    assert page.listening is panel
