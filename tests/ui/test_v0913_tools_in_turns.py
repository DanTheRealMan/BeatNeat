"""0.9.13: the Tools page comes into view a few rows at a time.

All the rows of a group were built in one turn of the window. Right after other pages, while
their reads still run, that took up to 0.65 s. Not measured in seconds here: how much one turn
builds, and that the page stays still, looks the same and answers every key meanwhile."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from itertools import pairwise
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from tests.ui.test_v0913_tools_page import _directory, _saved

from beatneat.ui import tool_directory, tools_list_page
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.tool_catalog import TOOL_GROUPS
from beatneat.ui.tool_places import group_keys

ROWS = sum(len(group_keys(group.key, listed=True)) for group in TOOL_GROUPS)
# What one turn of the window may cost with the program's look: every event of a new part goes
# through the program's own event filter, and that waits for each read that runs beside it.
EVENTS_IN_A_TURN = 1_000


class _Events(QObject):
    """How many events the program's event filter gets to see."""

    def __init__(self) -> None:
        super().__init__()
        self.seen = 0

    def eventFilter(self, _watched: QObject, _event: QEvent) -> bool:
        self.seen += 1
        return False


@pytest.fixture
def watcher() -> Iterator[_Events]:
    events = _Events()
    application = QApplication.instance()
    assert application is not None
    application.installEventFilter(events)
    yield events
    application.removeEventFilter(events)


@pytest.fixture
def by_hand(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """A page in view whose turns the test takes itself. Each builds as little as it can."""

    for module in (tool_directory, tools_list_page):
        monkeypatch.setattr(module, "BUILD_SECONDS", 0.0, raising=False)
    register_bundled_fonts()

    def make(width: int = 1200, height: int = 700, *, look: bool = False, **options: Any) -> Any:
        page = _directory(qtbot, **options)
        if look:
            page.setStyleSheet(stylesheet_for_theme("light", "medium"))
        page._timer.start = lambda *_: None
        page.resize(width, height)
        _saved(page, 4)
        page.show()
        _settle()
        return page

    return make


def _settle() -> None:
    for _ in range(3):
        QApplication.processEvents()


def _turns(page: Any) -> Iterator[None]:
    while page.waiting_groups:
        page._build_next()
        _settle()
        yield


def _places(page: Any) -> dict[str, tuple[int, int, int, int]]:
    """Where each heading and row that shows stands on the page."""

    content = page.scroll_area.widget()
    parts: dict[str, QWidget] = {key: group.header for key, group in page._groups.items()}
    parts.update(page._rows)
    return {
        key: (*part.mapTo(content, QPoint()).toTuple(), part.width(), part.height())
        for key, part in parts.items()
        if part.isVisible()
    }


def test_one_turn_builds_one_row_when_time_is_short(by_hand: Any, watcher: _Events) -> None:
    page = by_hand(look=True)
    rows, costs = [0], []
    seen = watcher.seen
    for _ in _turns(page):
        rows.append(sum(row.isVisible() for row in page._rows.values()))
        costs.append(watcher.seen - seen)
        seen = watcher.seen
    assert rows[-1] == ROWS
    assert max(new - old for old, new in pairwise(rows)) == 1, rows
    assert max(costs) < EVENTS_IN_A_TURN, costs


@pytest.mark.parametrize("width", [620, 900, 1440])
def test_what_stands_on_the_page_stays_there(by_hand: Any, width: int) -> None:
    page = by_hand(width, look=True)
    before: dict[str, tuple[int, int, int, int]] = {}
    for _ in _turns(page):
        now = _places(page)
        assert {key: now[key] for key in before} == before
        # A group comes with its first row, never as an empty frame.
        for group in page._groups.values():
            assert group.isHidden() or any(
                row.isVisible() for row in group.body.findChildren(tool_directory.DirectoryRow)
            )
        before = now
    assert len(before) == ROWS + len(TOOL_GROUPS)


@pytest.mark.parametrize("width", [620, 900, 1440])
def test_the_whole_page_looks_as_if_it_was_built_at_once(by_hand: Any, width: int) -> None:
    page = by_hand(width, 1500, look=True)
    for _ in _turns(page):
        pass
    whole = _whole(by_hand, width, look=True)
    assert not whole.waiting_groups and _places(whole) == _places(page)
    assert whole.scroll_area.grab().toImage() == page.scroll_area.grab().toImage()


def _whole(by_hand: Any, width: int, **options: Any) -> Any:
    """The page with every row from the beginning."""

    page = by_hand(width, 1500, progressive=False, **options)
    page.refresh()  # now that it knows its width
    _settle()
    return page


def _listed(page: Any) -> list[QWidget]:
    """Every heading and row in the order in which Down goes."""

    stops: list[QWidget] = []
    for group in TOOL_GROUPS:
        stops.append(page._groups[group.key].header)
        stops.extend(
            page._rows[entry.key]
            for entry in page._panel_entries(group)
            if entry.key in page._rows and page._rows[entry.key].isVisible()
        )
    return stops


@pytest.mark.parametrize("width", [900, 1440])
def test_down_reaches_every_row_while_the_rest_still_comes(
    qtbot: Any, by_hand: Any, width: int
) -> None:
    page = by_hand(width)
    page._build_next()
    _settle()
    assert page.waiting_groups
    first = page._groups["covers"].header
    first.setFocus()
    qtbot.waitUntil(first.hasFocus)
    passed = [first]
    for _ in range(40):
        here = page.focusWidget()
        qtbot.keyClick(here, Qt.Key.Key_Down)
        if page.focusWidget() is here:
            break
        passed.append(page.focusWidget())
    assert not page.waiting_groups
    assert passed == _listed(page) and len(passed) == ROWS + len(TOOL_GROUPS)


@pytest.mark.parametrize("width", [900, 1440])
def test_tab_takes_the_same_way_as_on_the_whole_page(qtbot: Any, by_hand: Any, width: int) -> None:
    def walk(page: Any) -> list[str]:
        first = page._groups["covers"].header
        first.setFocus()
        qtbot.waitUntil(first.hasFocus)
        names: list[str] = []
        for _ in range(60):
            here = page.focusWidget()
            if here is first and names:
                return names
            names.append(here.objectName())
            qtbot.keyClick(here, Qt.Key.Key_Tab)
        raise AssertionError(names)

    page = by_hand(width)
    page._build_next()
    _settle()
    assert page.waiting_groups
    names = walk(page)
    assert not page.waiting_groups
    assert names == walk(_whole(by_hand, width))
    assert sum(name.startswith("toolOpen_") for name in names) == ROWS


def test_the_search_answers_while_the_rest_still_comes(qtbot: Any, by_hand: Any) -> None:
    page = by_hand()
    page._build_next()
    _settle()
    opened = page._actions.open_tool.__self__
    page.finder.setFocus()
    page.finder.setText("plex")
    names = [match.key for match in page.results.matches]
    assert len(names) > 2
    _settle()
    first = page._rows[names[0]]
    assert first.isVisible() and first.property("chosen")
    qtbot.keyClick(page.finder, Qt.Key.Key_Down)
    assert page._rows[names[1]].isVisible() and page._rows[names[1]].property("chosen")
    for _ in _turns(page):
        pass
    assert {key for key, row in page._rows.items() if row.isVisible()} == set(names)
    second = page.results.matches[1]
    qtbot.keyClick(page.finder, Qt.Key.Key_Return)
    assert opened == [second.action or second.opens or second.key]
    # The whole list is back, also what the search did not ask for.
    page.finder.clear()
    for _ in _turns(page):
        pass
    assert len([row for row in page._rows.values() if row.isVisible()]) == ROWS
    assert page.where.isVisible()


def test_a_tool_of_another_page_gets_its_row_when_the_search_finds_it(by_hand: Any) -> None:
    page = by_hand()
    told: list[QObject] = []
    page.built.connect(told.append)
    for _ in _turns(page):
        pass
    assert len(page._rows) == ROWS and "credits" not in page._rows
    assert len(told) == 2 * len(TOOL_GROUPS)
    page.finder.setText("credits")
    for _ in _turns(page):
        pass
    row = page._rows["credits"]
    assert row.isVisible() and told[-1] is row
    page.finder.clear()
    _settle()
    assert not row.isVisible()
    page.chips.buttons["attention"].click()
    _settle()
    assert page._rows["folder_art"].isVisible() and not page._rows["tempo_key"].isVisible()


def test_a_group_that_unfolds_shows_its_first_row_at_once(qtbot: Any, by_hand: Any) -> None:
    page = by_hand()
    page._open.discard("covers")
    for _ in _turns(page):
        pass
    covers = page._groups["covers"]
    assert not covers.open and "folder_art" not in page._rows
    qtbot.keyClick(covers.header, Qt.Key.Key_Return)
    assert covers.open and page._rows["folder_art"].isVisible()
    shortcuts = covers.body.findChildren(QPushButton)
    assert shortcuts
    for _ in _turns(page):
        pass
    assert page._rows["genres"].isVisible()
    assert page._rows["folder_art"].y() < page._rows["genres"].y()


def test_a_row_has_only_the_parts_that_it_shows(by_hand: Any) -> None:
    page = by_hand(look=True)
    for _ in _turns(page):
        pass

    def hidden() -> dict[str, list[str]]:
        return {
            key: names
            for key, row in page._rows.items()
            if (
                names := [
                    part.objectName() for part in row.findChildren(QWidget) if part.isHidden()
                ]
            )
        }

    assert hidden() == {}
    # The words that only a narrow row shows, and those that only the search shows, come then.
    row = page._rows["genres"]
    page.resize(620, 700)
    _settle()
    for caption, value in ((row.impact_caption, row.impact), (row.status_caption, row.status)):
        assert caption.isVisible() and caption.geometry().right() < value.geometry().left()
        assert caption.buddy() is value
    page.resize(1200, 700)
    page.finder.setText("genres")
    _settle()
    assert row.purpose.isVisible() and row.purpose.y() > row.title.y()
    assert not row.impact_caption.isVisible()


def test_a_new_group_leaves_the_rows_of_the_others_alone(
    by_hand: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    tell = tool_directory.DirectoryRow.set_facts

    def counted(row: Any, *facts: Any) -> None:
        told.append(row.entry.key)
        tell(row, *facts)

    monkeypatch.setattr(tool_directory.DirectoryRow, "set_facts", counted)
    page = by_hand()
    for _ in _turns(page):
        rows = set(page._rows)
    assert len(rows) == ROWS == len(set(told))
    assert max(told.count(key) for key in rows) <= 2, told
    # A change of what is known still reaches every row.
    told.clear()
    page.refresh()
    assert set(told) == rows
