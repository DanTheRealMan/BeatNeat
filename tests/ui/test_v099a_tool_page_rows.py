"""0.9.9: what a tool with a panel of its own asks of the shared page: single rows shown again
without a new list, its own content where the list stands, what it touches said anew, and only
the planned changes counted as hidden. Everything is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import audit, idle, open_page

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.tool_model import AuditOutcome, Change, PreviewOutcome, ToolFilter, ToolRow
from beatneat.ui.tool_run import ToolPicturePanel, ToolRunPage


class _Pictures(ToolPicturePanel):
    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []
        self.released = 0

    def show_row(self, row: ToolRow | None) -> None:
        self.shown.append(row.key if row is not None else "")

    def release(self) -> None:
        self.released += 1


def _row(number: int, state: str = "open") -> ToolRow:
    return ToolRow(
        f"track {number}",
        (f"track {number}", ""),
        f"It is {state}.",
        change=Change("Best Of", "Paper Moons"),
        payload=state,
        left_out="Kept as it is." if state == "kept" else "",
        selectable=state != "kept",
    )


class _DecideTool(_LabelTool):
    """The person decides folder by folder; a chip lists what is still open."""

    key = "example_decide"
    size = 6
    filters = (
        ToolFilter(
            "state",
            "State",
            "chips",
            choices=(("Open", "open"), ("Kept", "kept"), ("All", "")),
            match=lambda row, value: row.payload == value,
        ),
    )

    def __init__(self) -> None:
        super().__init__()
        self.panel: _Pictures | None = None

    def build_picture_panel(self, _page: Any) -> ToolPicturePanel:
        self.panel = _Pictures()
        return self.panel

    def audit(self, service: _Service, progress: Any, is_cancelled: Any, *, query: Any) -> Any:
        rows = tuple(_row(number) for number in range(self.size))
        return AuditOutcome(rows, "To decide", "", len(rows))


def _table(page: ToolRunPage) -> list[tuple[Any, ...]]:
    """What the list shows, cell by cell."""

    shown = []
    for index in range(page.table.rowCount()):
        cells = [page.table.item(index, column) for column in range(page.table.columnCount())]
        shown.append(
            tuple(
                (cell.text(), cell.toolTip(), cell.checkState(), cell.flags(), cell.font().bold())
                for cell in cells
                if cell is not None
            )
        )
    return shown


def _listed(page: ToolRunPage) -> list[str]:
    return [
        page.table.item(index, 1).text().removeprefix("track ")  # type: ignore[union-attr]
        for index in range(page.table.rowCount())
    ]


def _decide(page: ToolRunPage, *decided: ToolRow) -> None:
    """What a panel does with a decision: the same rows, but for the decided ones."""

    new = {row.key: row for row in decided}
    page.update_review_rows([new.get(row.key, row) for row in page.rows])


@pytest.fixture
def fills(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each time the whole list is filled."""

    seen: list[str] = []
    fill = ToolRunPage._fill_table

    def counted(page: ToolRunPage) -> None:
        seen.append("fill")
        fill(page)

    monkeypatch.setattr(ToolRunPage, "_fill_table", counted)
    return seen


def _open(qtbot: Any, size: int = 6) -> tuple[ToolRunPage, _DecideTool]:
    tool = _DecideTool()
    tool.size = size
    page, _specs = open_page(qtbot, _Service(), tool)
    audit(qtbot, page, size)
    return page, tool


def test_one_decision_changes_one_row_of_the_list(qtbot: Any, fills: list[str]) -> None:
    page, _tool = _open(qtbot)
    page.set_checked([row.key for row in page.rows])
    page.select_key("track 4")
    fills.clear()

    _decide(page, _row(2, "kept"))
    assert _listed(page) == ["0", "1", "3", "4", "5"], "it left the open ones"
    chips = page._view.chips["state"]  # type: ignore[union-attr]
    assert [chips.count(value) for value in ("open", "kept", "")] == [5, 1, 6]
    assert page._selected_row().key == "track 4"  # type: ignore[union-attr]
    assert [row.key for row in page.checked_rows()] == [f"track {n}" for n in (0, 1, 3, 4, 5)]
    assert page._view.shell.bar.selection_label.text() == "5 of 5 chosen"  # type: ignore[union-attr]

    # One that stays in the list says what is new.
    _decide(page, replace(_row(3), why="Another cover was chosen.", tooltip="Chosen by hand"))
    assert _listed(page) == ["0", "1", "3", "4", "5"]
    assert fills == [], "the list was not filled again"
    in_place = _table(page)
    page._fill_table()
    assert _table(page) == in_place, "and shows what a new list shows"


def test_the_chosen_row_leaves_the_list(qtbot: Any, fills: list[str]) -> None:
    page, tool = _open(qtbot)
    page.select_key("track 4")
    fills.clear()
    _decide(page, _row(4, "kept"))
    assert fills == []
    # As after a new list: the first row is chosen, and the panel shows it.
    assert page._selected_row().key == "track 0"  # type: ignore[union-attr]
    assert tool.panel is not None and tool.panel.shown[-1] == "track 0"
    for number in (0, 1, 2, 3, 5):
        _decide(page, _row(number, "kept"))
    assert page.table.rowCount() == 0 and page._selected_row() is None
    assert tool.panel.shown[-1] == ""
    assert page.empty_state.showing() and not page.apply_button.isEnabled()


def test_a_sorted_list_stays_sorted(qtbot: Any, tmp_path: Path, fills: list[str]) -> None:
    # As in the app: with a remembered layout, which keeps the order the person chose.
    sessions = create_session_factory(create_database(tmp_path / "app.sqlite3"))
    page, _specs = open_page(qtbot, _Service(), _DecideTool(), session_factory=sessions)
    audit(qtbot, page, 6)
    page.table.sortByColumn(1, Qt.SortOrder.DescendingOrder)
    fills.clear()
    changed = replace(_row(1), cells=("track 9", ""))
    _decide(page, changed, _row(4, "kept"))
    assert fills == []
    assert _listed(page) == ["9", "5", "3", "2", "0"]
    for index, number in enumerate(_listed(page)):
        item = page.table.item(index, 0)
        assert item is not None
        key = "track 1" if number == "9" else f"track {number}"
        assert page._rows_by_key[key].cells[0] == f"track {number}"


def test_a_plan_does_not_outlive_a_decision(qtbot: Any) -> None:
    page, _tool = _open(qtbot)
    page._preview = PreviewOutcome(None, 1, "planned")
    _decide(page, _row(2, "kept"))
    assert page._preview is None and page._preview_service is None


def test_what_can_not_be_shown_in_place_fills_the_list(qtbot: Any, fills: list[str]) -> None:
    page, _tool = _open(qtbot)
    _decide(page, _row(2, "kept"))
    fills.clear()
    # A row that comes into the list has no place in it yet.
    _decide(page, _row(2, "open"))
    assert fills == ["fill"] and _listed(page) == ["0", "1", "2", "3", "4", "5"]
    # Other rows than before.
    page.update_review_rows(page.rows[1:])
    assert fills == ["fill"] * 2 and _listed(page) == ["1", "2", "3", "4", "5"]
    # Every row is another object: the panel did not say which one changed.
    page.update_review_rows([replace(row) for row in page.rows])
    assert len(fills) in {2, 3} and _listed(page) == ["1", "2", "3", "4", "5"]


# -- The tool's own content ----------------------------------------------------------------------


def test_a_tool_shows_its_own_content_where_the_list_stands(qtbot: Any) -> None:
    page, tool = _open(qtbot)
    cards = QLabel("The covers as cards")
    page.set_body(cards)
    shell = page._view.shell  # type: ignore[union-attr]
    assert shell.body is cards and cards.isVisible() and not page.table.isVisible()
    # The rows, the ticks and the selection still go through the page.
    page.set_checked(["track 1"])
    assert page.select_key("track 1") and [r.key for r in page.checked_rows()] == ["track 1"]

    page.set_body(None)
    assert shell.body is page.table and page.table.isVisible() and not cards.isVisible()

    # The next tool gets the list, also from a tool that forgot to give it back.
    page.set_body(cards)
    other = _LabelTool()
    page.open_tool(other, last_audit=None)
    assert tool.panel is not None and tool.panel.released == 1
    assert shell.body is page.table and page.table.isVisible() and not cards.isVisible()


def test_a_tool_says_anew_what_it_touches(qtbot: Any) -> None:
    page, _tool = _open(qtbot)
    chips = page._view.shell.header.touches  # type: ignore[union-attr]
    page.set_touches(("plex", "undo_here"))
    assert page._view.touches == ("plex", "undo_here")  # type: ignore[union-attr]
    texts = [chip.text() for chip in chips.chips]
    assert texts == ["Changes Plex", "Can be undone"]
    # What the list shows next does not bring the old words back.
    _decide(page, _row(2, "kept"))
    assert page._view.touches == ("plex", "undo_here")  # type: ignore[union-attr]


# -- What the question counts --------------------------------------------------------------------


def test_the_question_counts_only_planned_changes_as_hidden(qtbot: Any) -> None:
    """A ticked row that the plan left out is not one of "these changes"."""

    class Finds(_DecideTool):
        key = "example_finds"
        filters = (_LabelTool.filters[1],)
        planned: tuple[str, ...] | None = None

        def preview(self, *args: Any, **options: Any) -> PreviewOutcome:
            plan = super().preview(*args, **options)
            return replace(plan, planned=self.planned)

    service = _Service()
    tool = Finds()
    # Each question is declined: nothing is written, the ticks stay.
    page, specs = open_page(qtbot, service, tool, confirm=lambda _spec: False)
    audit(qtbot, page, 6)
    page.set_filter_values({"find": "track 0"})
    assert page.table.rowCount() == 1
    for planned, note in (
        (None, "5 of these changes are not in the list on the page."),
        (("track 0", "track 3"), "1 of these changes is not in the list on the page."),
    ):
        tool.planned = planned
        page.set_checked([row.key for row in page.rows])
        page._checks.update({row.key: True for row in page.rows})
        page.apply_button.click()
        idle(qtbot, page)
        assert specs[-1].problems[0].startswith(note)
    tool.planned = ("track 0",)
    page.apply_button.click()
    idle(qtbot, page)
    assert not any("not in the list" in line for line in specs[-1].problems)
