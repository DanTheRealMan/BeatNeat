"""0.9.9: a long list never holds the window up. It is sorted in turns of the event loop, and a
list that a tool shows as cards is not written into the table behind them. What is listed, ticked
and counted stays as it was. Everything is synthetic.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import QLabel
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.test_v099a_tool_page_rows import _decide, _DecideTool, _listed, _row, _table
from tests.ui.tool_pages import apply, audit, open_page

from beatneat.ui import tool_run, tool_sort
from beatneat.ui.tool_model import AuditOutcome, Change, ToolRow
from beatneat.ui.tool_run import ToolRunPage

_UP, _DOWN = Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder


def _song(number: int, name: str, **more: Any) -> ToolRow:
    return ToolRow(
        f"song {number}", (name, ""), "", change=Change("Best Of", "Paper Moons"), **more
    )


def _songs(count: int, seed: int = 1) -> tuple[ToolRow, ...]:
    """Names in no order; many are the same, and some cannot be changed."""

    pick = random.Random(seed)
    names = ("Ember", "ember", "Émile", "Harbor", "harbor 2", "harbor 10", "", "Zinc", "Öl")
    return tuple(
        _song(number, pick.choice(names), selectable=number % 9 != 0, needs_choice=number % 7 == 0)
        for number in range(count)
    )


class _Long(_LabelTool):
    """A check gives the rows the test sets."""

    key = "example_long"
    rows: tuple[ToolRow, ...] = ()

    def audit(self, *_args: Any, **_more: Any) -> AuditOutcome:
        found = sum(row.selectable for row in self.rows)
        return AuditOutcome(self.rows, f"{found} to repair", "", found, read=len(self.rows))


# -- The order -----------------------------------------------------------------------------------


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("count", [0, 1, 7, 2_000, 6_500])
def test_the_order_made_in_steps_is_the_one_made_at_once(count: int, reverse: bool) -> None:
    rows = _songs(count)
    steps = list(tool_sort.sorted_in_steps(rows, 1, reverse=reverse))
    assert steps[-1] == tool_sort.sorted_at_once(rows, 1, reverse=reverse)
    assert steps[:-1] == [None] * (len(steps) - 1)
    # Each step goes over 2,000 rows at most: first every part, then the parts put together.
    assert len(steps) >= 2 * (count // 2_000)


def test_a_column_without_a_cell_is_sorted_by_the_reason() -> None:
    row = replace(_row(1), why="Because.")
    assert [tool_sort.cell_text(row, column) for column in range(4)] == [
        "",
        "track 1",
        "",
        "Because.",
    ]


# -- Sorting the page ----------------------------------------------------------------------------


@pytest.fixture
def small_steps(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Lists over ten rows count as long, and each turn does one short step. Counts the sorts."""

    monkeypatch.setattr(tool_run, "SORT_AT_ONCE", 10)
    monkeypatch.setattr(tool_run, "SORT_TURN", 0.0)
    monkeypatch.setattr(tool_sort, "_STEP", 25)
    sorts: list[int] = []
    in_steps = tool_run.sorted_in_steps

    def counted(rows: Any, *args: Any, **more: Any) -> Any:
        sorts.append(len(rows))
        return in_steps(rows, *args, **more)

    monkeypatch.setattr(tool_run, "sorted_in_steps", counted)
    return sorts


@pytest.fixture(params=["of this computer", "plain"])
def alphabet(request: pytest.FixtureRequest) -> Iterator[None]:
    """The order of this computer's language, and the plain one of a system without a language."""

    before = QLocale()
    if request.param == "plain":
        QLocale.setDefault(QLocale.c())
    yield
    QLocale.setDefault(before)


def _open_long(qtbot: Any, count: int = 600) -> tuple[ToolRunPage, _Long, _Service]:
    tool, service = _Long(), _Service()
    tool.rows = _songs(count)
    page, _specs = open_page(qtbot, service, tool)
    page.table.horizontalHeader().setSortIndicator(-1, _UP)
    audit(qtbot, page, count)
    return page, tool, service


def _sort(page: ToolRunPage, column: int, order: Qt.SortOrder) -> None:
    page.table.horizontalHeader().setSortIndicator(column, order)


def _sorted(qtbot: Any, page: ToolRunPage) -> None:
    qtbot.waitUntil(lambda: page._sorting is None, timeout=10_000)


def _names(rows: Any) -> list[str]:
    return [row.key for row in rows]


@pytest.mark.usefixtures("alphabet")
def test_a_long_list_is_sorted_in_turns_and_apply_waits_for_it(
    qtbot: Any, small_steps: list[int]
) -> None:
    page, tool, service = _open_long(qtbot)
    page.set_checked([f"song {number}" for number in (1, 3, 5, 8)])
    before, chosen = _listed(page), page._view.shell.bar.selection_label.text()  # type: ignore[union-attr]

    _sort(page, 1, _UP)
    # The click came back at once: the list stands as it was, and a plan would have its changes
    # in an order that is about to change.
    assert _listed(page) == before and small_steps == [600]
    assert not page.apply_button.isEnabled()
    assert "being sorted" in page._view.shell.bar.why_label.text()  # type: ignore[union-attr]
    page.apply_checked()
    assert not page.busy and not [call for call in service.calls if "preview" in call]

    _sorted(qtbot, page)
    wanted = tool_sort.sorted_at_once(tool.rows, 1, reverse=False)
    assert _names(page._view.listed) == _names(wanted)  # type: ignore[union-attr]
    # The page that holds the highlighted result is shown. Which one that is depends on the
    # alphabet of the computer.
    shown = page._selected_row()
    first = page._result_page * page._result_page_size
    assert _listed(page) == [row.cells[0] for row in wanted[first : first + page.table.rowCount()]]
    assert page.table.rowCount() == min(page._result_page_size, len(wanted) - first)
    if shown is None:
        assert first == 0
    else:
        assert shown.key in _names(wanted[first : first + page.table.rowCount()])
    assert page._view.shell.bar.selection_label.text() == chosen  # type: ignore[union-attr]
    assert sorted(_names(page.checked_rows())) == ["song 1", "song 3", "song 5", "song 8"]
    assert page.apply_button.isEnabled()
    apply(qtbot, page)
    assert [call for call in service.calls if call.startswith("apply")] == [
        "apply "
        + ",".join(row.key for row in wanted if row.key in {f"song {n}" for n in (1, 3, 5, 8)})
    ]


def test_the_order_is_kept_for_the_next_page_and_the_next_chip(
    qtbot: Any, small_steps: list[int]
) -> None:
    page, tool, _service = _open_long(qtbot)
    _sort(page, 1, _DOWN)
    _sorted(qtbot, page)
    wanted = tool_sort.sorted_at_once(tool.rows, 1, reverse=True)
    small_steps.clear()

    page._show_result_page(1)
    size = page._result_page_size
    assert _listed(page) == [row.cells[0] for row in wanted[size : 2 * size]]
    page.set_filter_values({"find": "song 1"})
    assert _names(page._view.listed) == _names(row for row in wanted if "song 1" in row.key)  # type: ignore[union-attr]
    page.set_filter_values({"find": ""})
    assert _names(page._view.listed) == _names(wanted)  # type: ignore[union-attr]
    assert small_steps == [], "nothing was sorted again"

    # A new check has rows of its own: they are listed at once and sorted after that.
    tool.rows = _songs(500, seed=2)
    audit(qtbot, page, 500)
    _sorted(qtbot, page)
    assert small_steps == [500]
    again = tool_sort.sorted_at_once(tool.rows, 1, reverse=True)
    assert _names(page._view.listed) == _names(again)  # type: ignore[union-attr]


def test_only_the_last_order_asked_for_is_made(qtbot: Any, small_steps: list[int]) -> None:
    page, tool, _service = _open_long(qtbot)
    page.select_key("song 1")
    _sort(page, 1, _UP)
    _sort(page, 1, _DOWN)
    _sorted(qtbot, page)
    wanted = tool_sort.sorted_at_once(tool.rows, 1, reverse=True)
    assert _names(page._view.listed) == _names(wanted)  # type: ignore[union-attr]
    # The page that holds the selected result is shown.
    assert page._selected_row().key == "song 1"  # type: ignore[union-attr]

    # Another tool opens before the order is made: its list stays its own.
    _sort(page, 1, _UP)
    page.open_tool(_LabelTool(), last_audit=None)
    assert page._sorting is None
    qtbot.wait(50)
    assert page.table.rowCount() == 0 and page._order[2] == ()


def test_the_check_boxes_have_no_order(qtbot: Any, small_steps: list[int]) -> None:
    page, tool, _service = _open_long(qtbot)
    for order in (_UP, _DOWN):
        _sort(page, 0, order)
        assert page._sorting is None
        assert _names(page._view.listed) == _names(tool.rows)  # type: ignore[union-attr]
    assert small_steps == []


def test_tick_all_counts_only_what_needs_no_decision(qtbot: Any) -> None:
    page, tool, _service = _open_long(qtbot, 60)
    bar = page._view.shell.bar  # type: ignore[union-attr]
    plain = [row.key for row in tool.rows if row.selectable and not row.needs_choice]
    assert _names(page.checked_rows()) == plain
    assert bar.all_button.text() == "Tick none"
    page.set_checked(plain[1:])
    assert bar.all_button.text() == "Tick all"
    # One that waits for a decision does not stand in for the one that is missing.
    page.set_checked([*plain[1:], "song 7"])
    assert bar.all_button.text() == "Tick all"
    bar.all_button.click()
    assert set(_names(page.checked_rows())) == {*plain, "song 7"}
    assert bar.all_button.text() == "Tick none"


# -- Cards instead of the table --------------------------------------------------------------------


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many lines were written into the table each time."""

    written: list[int] = []
    write = ToolRunPage._write_rows

    def counted(page: ToolRunPage, fill: Any, at: Any) -> None:
        rows = list(at)
        if rows:
            written.append(len(rows))
        write(page, fill, rows)

    monkeypatch.setattr(ToolRunPage, "_write_rows", counted)
    return written


def _open_cards(qtbot: Any) -> tuple[ToolRunPage, _DecideTool]:
    tool = _DecideTool()
    page, _specs = open_page(qtbot, _Service(), tool)
    page.set_body(QLabel("The covers as cards"))
    audit(qtbot, page, 6)
    return page, tool


def test_a_list_shown_as_cards_is_not_written_into_the_table(qtbot: Any, lines: list[int]) -> None:
    page, tool = _open_cards(qtbot)
    view, panel = page._view, tool.panel
    assert view is not None and panel is not None
    # The first result is selected, as in the table, and the panel shows it.
    assert page._selected_row().key == "track 0" and panel.shown[-1] == "track 0"  # type: ignore[union-attr]
    assert view.shell.bar.selection_label.text() == "6 of 6 chosen"

    assert page.select_key("track 4") and panel.shown[-1] == "track 4"
    shown = len(panel.shown)
    assert page.select_key("track 4") and len(panel.shown) == shown
    assert not page.select_key("track 99") and page._selected_row().key == "track 4"  # type: ignore[union-attr]

    _decide(page, _row(2, "kept"))
    assert _names(view.listed) == [f"track {n}" for n in (0, 1, 3, 4, 5)]
    assert page._selected_row().key == "track 4"  # type: ignore[union-attr]
    assert [view.chips["state"].count(value) for value in ("open", "kept", "")] == [5, 1, 6]
    page.set_filter_values({"state": "kept"})
    # What the chip does not list hands the selection to the first one that it does.
    assert _names(view.listed) == ["track 2"] and page._selected_row().key == "track 2"  # type: ignore[union-attr]
    page.set_filter_values({"state": ""})
    page.set_checked(["track 1", "track 3"])
    assert _names(page.checked_rows()) == ["track 1", "track 3"]
    assert lines == [] and page.table.rowCount() == 0, "nobody sees these lines"


def test_the_table_is_filled_when_it_gets_its_place_back(qtbot: Any, lines: list[int]) -> None:
    page, _tool = _open_cards(qtbot)
    page.set_checked(["track 1", "track 3"])
    page.select_key("track 3")
    page.set_body(None)
    assert _listed(page) == ["0", "1", "2", "3", "4", "5"] and lines == [6]
    assert page._selected_row().key == "track 3"  # type: ignore[union-attr]
    ticked = [row[0][2] == Qt.CheckState.Checked for row in _table(page)]
    assert ticked == [False, True, False, True, False, False]

    # And back to cards: the same result stays selected, and the table is empty again.
    page.set_body(QLabel("The covers as cards"))
    assert page._selected_row().key == "track 3" and page.table.rowCount() == 0  # type: ignore[union-attr]


def test_a_chip_that_lists_nothing_selects_nothing(qtbot: Any, lines: list[int]) -> None:
    page, tool = _open_cards(qtbot)
    page.set_filter_values({"state": "kept"})
    assert tool.panel is not None and tool.panel.shown[-1] == ""
    assert page._selected_row() is None and lines == []
