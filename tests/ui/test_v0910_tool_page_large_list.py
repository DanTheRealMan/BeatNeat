"""0.9.10: a tool's list as long as the Library. What its chips count and which results start ticked
is found beside the window's thread, once. What the page shows as ticked is what Apply takes,
whatever was clicked before. The tests count the work, not the seconds. Everything is synthetic.
"""

from __future__ import annotations

import random
import threading
from collections import Counter
from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.test_v099a_tool_page import _LabelTool, _Service
from tests.ui.tool_pages import apply, idle, open_page

from beatneat.ui.tool_list_facts import Listed, ListFacts, Ticks, facts_of
from beatneat.ui.tool_model import ApplyOutcome, AuditOutcome, Change, ToolFilter, ToolRow
from beatneat.ui.tool_run import _ROW_KEY_ROLE, ToolRunPage, _CheckedList

_KINDS = ("plain", "plain", "plain", "waits", "by hand", "in part", "unread", "unsolved", "fine")
_CHIPS = (("All", ""), ("Ember", "ember"), ("Harbor", "harbor"), ("Unread", "unread"))


def test_cached_chip_requires_a_matcher() -> None:
    chip = ToolFilter("state", "Show", kind="chips", choices=_CHIPS)
    facts = ListFacts([], (chip,), None)
    assert facts.through(((chip, "ember"),)) is facts.whole
    with pytest.raises(ValueError, match="matcher"):
        facts._part(chip, "ember")


def _row(number: int, kind: str, album: str = "Paper Moons") -> ToolRow:
    name = ("ember", "harbor", "zinc")[number % 3]
    return ToolRow(
        f"{name} {number:05}",
        (f"{name} {number * 7919 % 1000:03}", ""),
        "",
        needs_choice=kind == "waits",
        selectable=kind not in ("unread", "unsolved", "fine"),
        starts_unchecked=kind == "by hand",
        unread=kind == "unread",
        unsolved=kind == "unsolved",
        change=Change("Best Of", album),
        payload=(kind, album),
    )


def _rows(count: int, seed: int = 1) -> tuple[ToolRow, ...]:
    pick = random.Random(seed)
    return tuple(_row(number, pick.choice(_KINDS)) for number in range(count))


def _held(row: ToolRow, value: str) -> bool:
    return row.unread if value == "unread" else row.key.startswith(value)


class _Songs(_LabelTool):
    """The check gives the rows of the test. ``looks`` counts, by thread, how often the page
    asked about one row."""

    key = "example_many"

    def __init__(self, rows: tuple[ToolRow, ...]) -> None:
        self.rows = rows
        self.looks: Counter[tuple[str, bool]] = Counter()
        self.filters = (
            ToolFilter("state", "Show", kind="chips", choices=_CHIPS, match=self._match),
            ToolFilter("find", "Find", live=True, match=_held),
        )

    def _look(self, what: str) -> None:
        self.looks[what, threading.current_thread() is threading.main_thread()] += 1

    def _match(self, row: ToolRow, value: str) -> bool:
        self._look("chip")
        return _held(row, value)

    def undo_kind(self, row: ToolRow) -> str | None:
        self._look("undo")
        return "some_undo" if row.payload[0] == "in part" else None

    def audit(self, *_args: Any, **_more: Any) -> AuditOutcome:
        found = sum(row.selectable for row in self.rows)
        return AuditOutcome(self.rows, f"{found} to repair", "", found, read=len(self.rows))

    def apply(self, service: _Service, preview: Any, progress: Any) -> ApplyOutcome:
        service.calls.append("apply " + ",".join(preview.context))
        self.rows = tuple(row for row in self.rows if row.key not in preview.context)
        return ApplyOutcome("Repaired.", "op-1", preview.count, written=preview.context)

    def recheck(self, _service: Any, keys: Any, *_args: Any, **_more: Any) -> list[ToolRow]:
        return [row for row in self.rows if row.key in set(keys)]


def _open(qtbot: Any, rows: tuple[ToolRow, ...]) -> tuple[ToolRunPage, _Songs, _Service]:
    tool, service = _Songs(rows), _Service()
    page, _specs = open_page(qtbot, service, tool)
    _check(qtbot, page)
    return page, tool, service


def _check(qtbot: Any, page: ToolRunPage, *, by_itself: bool = False) -> None:
    page.audit(refresh=not by_itself)
    idle(qtbot, page)
    qtbot.waitUntil(lambda: page._sorting is None and not page._filling, timeout=10_000)


def _shown(page: ToolRunPage) -> dict[str, bool | None]:
    """Every page of the table, read from its cells: the key and its tick (None: no tick box)."""

    seen: dict[str, bool | None] = {}
    for number in range((len(page._listed.rows) - 1) // page._result_page_size + 1):
        page._show_result_page(number)
        for line in range(page.table.rowCount()):
            item = page.table.item(line, 0)
            can = bool(item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
            ticked = item.checkState() == Qt.CheckState.Checked
            seen[item.data(_ROW_KEY_ROLE)] = ticked if can else None
    return seen


# -- What is counted beforehand ------------------------------------------------------------------


def test_what_is_counted_beforehand_is_what_a_look_at_every_row_finds() -> None:
    tool = _Songs(_rows(5_000))
    ready, asked = facts_of(tool.rows, tool).prepare(), facts_of(tool.rows, tool)
    before = tool.looks.copy()
    chips = tool.filters[0]
    for facts in (ready, asked):
        for _words, value in _CHIPS:
            rows = tuple(row for row in tool.rows if not value or _held(row, value))
            part = facts.through([(chips, value)])
            able = [row for row in rows if row.selectable]
            assert part.rows == rows and list(part.able) == able
            assert part.waiting == sum(row.needs_choice for row in rows)
            assert part.left_open == sum(row.unread or row.unsolved for row in rows)
            assert part.undo_kinds == {tool.undo_kind(row) for row in able}
            assert part.ticked(Ticks()) == [row for row in able if row.payload[0] == "plain"]
        assert facts.left_open.rows == tuple(row for row in tool.rows if row.unread or row.unsolved)
        if facts is ready:
            assert tool.looks["chip", True] == before["chip", True]  # nothing was asked again


def test_a_key_that_stands_twice_in_a_list_has_one_tick() -> None:
    twice = _row(3, "plain")
    listed, ticks = Listed((twice, _row(4, "plain"), twice)), Ticks()
    assert len(listed.ticked(ticks)) == 3
    ticks[twice.key] = False
    assert listed.ticked(ticks) == [_row(4, "plain")]
    ticks[twice.key] = True
    assert len(listed.ticked(ticks)) == 3


def test_every_way_to_change_the_ticks_is_seen() -> None:
    listed, ticks = Listed(_rows(60)), Ticks()
    keys, pick = listed.keys, random.Random(5)
    ways = (
        lambda: ticks.__setitem__(pick.choice(keys), pick.random() < 0.5),
        lambda: ticks.update({key: pick.random() < 0.5 for key in pick.sample(keys, 9)}),
        lambda: ticks.pop(pick.choice(keys), None),
        lambda: ticks.setdefault(pick.choice(keys), True),
        lambda: ticks.__ior__({pick.choice(keys): False}),
        lambda: listed.tick(ticks, pick.sample(keys, 7)),
        lambda: ticks.clear() if pick.random() < 0.1 else None,
    )
    for _ in range(400):
        pick.choice(ways)()
        if pick.random() < 0.5:
            assert listed.ticked(ticks) == Listed(listed.rows).ticked(ticks)


# -- The page ------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_what_is_shown_as_ticked_is_what_apply_takes(qtbot: Any, seed: int) -> None:
    """Many clicks in a row, against the plainest account of them: one tick for each key."""

    pick = random.Random(seed)
    page, tool, service = _open(qtbot, _rows(620, seed))
    view, header = page._view, page.table.horizontalHeader()
    assert view is not None

    def starts(row: ToolRow) -> bool:
        return row.selectable and row.payload[0] == "plain"

    ticks = {row.key: starts(row) for row in tool.rows if row.selectable}
    chip = ""

    def listed() -> list[ToolRow]:
        return [row for row in tool.rows if not chip or _held(row, chip)]

    for _ in range(24):
        step = pick.choice(("tick", "tick", "all", "chip", "sort", "page", "check", "again"))
        if step == "tick" and page.table.rowCount():
            item = page.table.item(pick.randrange(page.table.rowCount()), 0)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                key = item.data(_ROW_KEY_ROLE)
                ticks[key] = not ticks[key]
                item.setCheckState(Qt.CheckState.Checked if ticks[key] else Qt.CheckState.Unchecked)
        elif step == "all":
            free = [row.key for row in listed() if row.selectable and not row.needs_choice]
            if free and all(ticks[key] for key in free):
                ticks |= {row.key: False for row in listed() if row.selectable}
            elif free:
                ticks |= dict.fromkeys(free, True)
            view._choose_all()
        elif step == "chip":
            chip = pick.choice(_CHIPS)[1]
            view.chips["state"].buttons[chip].click()
        elif step == "sort":
            order = pick.choice((Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder))
            header.setSortIndicator(pick.choice((0, 1)), order)
        elif step == "page":
            page._show_result_page(pick.randrange(3))
        elif step == "check":
            _check(qtbot, page)
            ticks = {row.key: starts(row) for row in tool.rows if row.selectable}
        elif step == "again":
            # A check that runs by itself: some results propose something else now.
            other = set(pick.sample([row.key for row in tool.rows], 40))
            tool.rows = tuple(
                _row(int(row.key.split()[1]), row.payload[0], f"Other {pick.random()}")
                if row.key in other
                else replace(row)
                for row in tool.rows
            )
            _check(qtbot, page, by_itself=True)
            ticks |= {row.key: False for row in tool.rows if row.key in other and row.selectable}
        page._show_result_page(0)
        shown = _shown(page)
        assert shown == {row.key: ticks.get(row.key) for row in listed()}, step
        taken = [row.key for row in page.checked_rows()]
        assert sorted(taken) == sorted(key for key, ticked in shown.items() if ticked), step
        for _words, value in _CHIPS:
            n = sum(not value or _held(row, value) for row in tool.rows)
            assert view.chips["state"].buttons[value].text().endswith(f"{n}"), (step, value)
    if not page.checked_rows():
        view._choose_all()
    taken = [row.key for row in page.checked_rows()]
    apply(qtbot, page)
    assert [call for call in service.calls if call.startswith("apply")] == [
        "apply " + ",".join(taken)
    ]
    assert not {row.key for row in page.rows} & set(taken)


def test_the_window_asks_nothing_of_each_result(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chips, "Tick all" and a tick, with 4,000 results: a worker asked each chip about each
    result once, the window's thread only what the lines it writes show."""

    page, tool, _service = _open(qtbot, _rows(4_000))
    view = page._view
    assert view is not None
    assert tool.looks["chip", False] == 3 * 4_000 and not tool.looks["chip", True]
    lines = page._result_page_size
    assert tool.looks["undo", True] <= lines

    full: list[int] = []
    as_kept = Listed._as_kept

    def counted(listed: Listed, ticks: Ticks) -> list[bool]:
        full.append(len(listed.rows))
        return as_kept(listed, ticks)

    monkeypatch.setattr(Listed, "_as_kept", counted)
    tool.looks.clear()
    view._choose_all()
    view._choose_all()
    item = next(
        page.table.item(line, 0)
        for line in range(page.table.rowCount())
        if page.table.item(line, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable
    )
    ticked = len(page.checked_rows())
    was = item.checkState() == Qt.CheckState.Checked
    item.setCheckState(Qt.CheckState.Unchecked if was else Qt.CheckState.Checked)
    assert len(page.checked_rows()) == ticked + (-1 if was else 1)
    assert full == [] and not tool.looks  # neither the ticks nor a result were gone through
    for _words, value in (*_CHIPS[1:], _CHIPS[0]):
        view.chips["state"].buttons[value].click()
    assert not tool.looks["chip", True] and tool.looks["undo", True] <= 4 * lines


def test_a_recheck_does_not_scan_the_write_for_every_returning_row(qtbot, monkeypatch):
    from beatneat.ui import tool_run
    from beatneat.ui.tool_recheck import Written

    rows = tuple(_row(i, "plain") for i in range(80))
    page, _tool, _service = _open(qtbot, rows)
    counted = []
    original = tool_run.finished

    def finished_once(written, result):
        counted.append(len(written.rows))
        return original(written, result)

    monkeypatch.setattr(tool_run, "finished", finished_once)
    page._written = Written(rows, rows, page._check_number)
    stopped = tuple(row.key for row in rows[60:])
    page._check_applied(ApplyOutcome("", None, count=60, written=(), not_reached=stopped))
    idle(qtbot, page)
    assert [row.key for row in page.checked_rows()] == list(stopped)
    assert len(counted) <= 1


def test_the_list_after_a_write_is_made_beside_the_window(qtbot: Any) -> None:
    page, tool, _service = _open(qtbot, _rows(3_000))
    view = page._view
    assert view is not None
    first = page.checked_rows()[:3]
    page.set_checked([row.key for row in first])
    tool.looks.clear()

    def count(found):
        tool._look("count")
        return len(found)

    tool.found_in = count
    apply(qtbot, page)
    idle(qtbot, page)
    assert page.rows == tool.rows and len(page.rows) == 2_997
    assert not tool.looks["count", True] and tool.looks["count", False]
    assert not tool.looks["chip", True]
    fresh = ListFacts(page.rows, tool.filters, tool.undo_kind)
    assert (
        page.facts.chips == fresh.chips == {("state", k): n for k, n in view._held["state"].items()}
    )
    assert list(page.facts.whole.able) == list(fresh.whole.able)
    assert page.facts.left_open.rows == fresh.left_open.rows
    assert page.checked_rows() == [] and view.total == len(fresh.whole.able)


def test_a_list_that_was_counted_for_other_results_is_not_used(qtbot: Any) -> None:
    """The page lists what the check found, also when what a worker counted belongs to a list
    that is not there any more."""

    page, tool, _service = _open(qtbot, _rows(40))
    old, more = tuple(page.rows), tuple(_row(number, "plain") for number in range(900, 906))
    counted = facts_of((*old[:5], *more), tool).prepare()
    page._resuming = True
    page._on_done(
        "audit",
        _CheckedList(AuditOutcome(more, "6 to repair", "", 6), (*old[:5],), counted),
    )
    page._resuming = False
    assert page.rows == (*old, *more) and page.facts.rows is page._rows
    assert page.facts.whole.rows == page.rows
    assert set(_shown(page)) == {row.key for row in page.rows}
