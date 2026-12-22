"""0.9.1 (L-0910-ACTIVITY-2, review T1125 findings 4, 6 and 7): Activity's rows put in place.

4. The in-place update checked its layout with ``assert`` (Bandit B101 stops the quality lane).
   An unexpected layout must fall back to the normal rebuild before any widget changes.
6. Nine or more new rows rebuild the page; giving the focus back then built every row up to the
   focused one at once (a quarter second with 250 rows) and the row being read jumped.
7. Rows put in place came last in the Tab order.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QWidget
from tests.ui.progress_wait import wait_for_progress
from tests.ui.test_v0869_activity_fresh import _Desk
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

import beatneat.ui.activity_wiring as wiring
from beatneat.application.activity_feed import ActivityEntry
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace


@pytest.fixture(autouse=True)
def _no_look_while_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wiring, "LOOK_SECONDS", 3600.0)


@pytest.fixture
def desk(qtbot: Any, tmp_path: Any) -> Any:
    service, items = _library(tmp_path, "fixes", 4)
    made = None
    try:
        made = _Desk(qtbot, service, items)
        yield made
    finally:
        if made is not None:
            made.window.close()
        service.close()


def _callbacks() -> ActivityCallbacks:
    return ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )


def _entries(keys: range) -> list[ActivityEntry]:
    now = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    return [
        ActivityEntry(
            key=f"row:{key}",
            kind="write",
            filters=("everything",),
            title=f"Row {key}",
            detail="",
            at=now + timedelta(seconds=key),
            first_at=now + timedelta(seconds=key),
            writes_files=True,
            journal="file",
        )
        for key in sorted(keys, reverse=True)
    ]


@pytest.fixture
def page(qtbot: Any) -> ActivityWorkspace:
    workspace = ActivityWorkspace(QLabel("journal"), _callbacks())
    qtbot.addWidget(workspace)
    workspace.resize(900, 700)
    workspace.show()
    workspace.set_feed(_entries(range(5)), datetime.now(UTC), total_rows=5)
    qtbot.waitUntil(lambda: len(workspace._rows) == 5)
    return workspace


def test_an_unexpected_layout_falls_back_to_the_normal_rebuild(page: ActivityWorkspace) -> None:
    stray = page._rows["row:2"]
    holder = QWidget()
    QHBoxLayout(holder).addWidget(stray)  # no longer in a column of rows
    before = dict(page._rows)

    page.set_feed(_entries(range(6)), datetime.now(UTC), total_rows=6, in_place=True)
    page.finish_render()

    assert list(page._rows) == [f"row:{key}" for key in (5, 4, 3, 2, 1, 0)]
    assert all(page._rows[key] is not row for key, row in before.items()), "built anew"
    holder.deleteLater()


def _rows_in_tab_order(page: ActivityWorkspace) -> list[str]:
    page.search.setFocus(Qt.FocusReason.TabFocusReason)
    seen: list[str] = []
    for _ in range(200):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        key = page.focused_row()
        if key is not None and (not seen or seen[-1] != key):
            if key in seen:
                break
            seen.append(key)
    return seen


def test_rows_put_in_place_follow_the_visible_order_with_tab(page: ActivityWorkspace) -> None:
    assert _rows_in_tab_order(page) == [f"row:{key}" for key in (4, 3, 2, 1, 0)]

    page.set_feed(_entries(range(6)), datetime.now(UTC), total_rows=6, in_place=True)

    assert page._rows["row:4"] is not None and not page.rendering()
    assert _rows_in_tab_order(page) == [f"row:{key}" for key in (5, 4, 3, 2, 1, 0)]


def _research(desk: _Desk, first: int, count: int) -> None:
    store = WorkflowActivityEventStore(desk.service.session_factory)
    for number in range(first, first + count):
        store.append(
            operation_kind="research",
            event_type="COMPLETED",
            source_path=f"song {number}.mp3",
            message="Synthetic",
            operation_id=f"{number:032x}",
        )


def test_many_new_rows_keep_the_reader_and_the_focus_without_holding_the_window(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _research(desk, 0, 250)
    desk.leave()
    desk.visit()
    wait_for_progress(
        desk.qtbot,
        lambda: len(desk.page._rows) >= 240 and not desk.page.rendering(),
        lambda: desk.page._plan_index,
    )
    desk.quiet()
    page, area = desk.page, desk.page.scroll_area
    read = list(page._rows.values())[200]
    area.ensureWidgetVisible(read, 0, 300)
    read.expand_button.setFocus()
    desk.qtbot.wait(50)
    assert area.verticalScrollBar().value() > 0
    place = read.mapTo(area.viewport(), QPoint(0, 0)).y()
    key = read.entry.key
    held: list[float] = []
    show = type(desk.controller)._show_changes

    def timed(controller: Any, result: Any) -> None:
        started = time.perf_counter()
        show(controller, result)
        held.append(time.perf_counter() - started)
        held.append(float(page.rendering()))

    monkeypatch.setattr(type(desk.controller), "_show_changes", timed)

    _research(desk, 1000, 9)
    second = apply_one(desk.service, desk.items[1])
    desk.controller.look()
    desk.shows(second)
    wait_for_progress(desk.qtbot, lambda: not page.rendering(), lambda: page._plan_index)
    desk.qtbot.wait(50)

    assert held and held[1] == 1.0, "the rows are built a few at a time, not at once"
    assert held[0] < 0.150, f"the window stood still {held[0]:.3f} s"
    now = page._rows[key]
    assert now.mapTo(area.viewport(), QPoint(0, 0)).y() == place
    assert page.focused_row() == key
    focus = QApplication.focusWidget()
    assert focus is now.expand_button


def _y(page: Any, row: Any) -> int:
    return int(row.mapTo(page.scroll_area.viewport(), QPoint(0, 0)).y())


def _nearest(page: Any, row: Any, wanted: int) -> int:
    """Where ``row`` can stand closest to ``wanted`` with the list's present length."""

    bar = page.scroll_area.verticalScrollBar()
    in_content = _y(page, row) + bar.value()
    return in_content - max(bar.minimum(), min(bar.maximum(), in_content - wanted))


def _page_of_250_with_focus_on(desk: _Desk, index: int) -> tuple[Any, str, int]:
    _research(desk, 0, 250)
    desk.leave()
    desk.visit()
    page = desk.page
    wait_for_progress(
        desk.qtbot,
        lambda: len(page._rows) == 250 and not page.rendering(),
        lambda: page._plan_index,
    )
    desk.quiet()
    row = list(page._rows.values())[index]
    page.scroll_area.ensureWidgetVisible(row, 0, 0)
    row.expand_button.setFocus()
    desk.qtbot.wait(70)
    assert page.focused_row() == row.entry.key
    return page, row.entry.key, _y(page, row)


@pytest.mark.parametrize("arrivals", [9, 12])
def test_near_the_end_of_the_page_the_focused_row_stays_in_view(desk: _Desk, arrivals: int) -> None:
    """Review T1127: focus on row 235 of 250; 12 arrivals moved it from y=0 to y=1,288 in a
    604 px view, although it could have stood at y=436."""

    page, key, before = _page_of_250_with_focus_on(desk, 235)

    _research(desk, 1000, arrivals)
    desk.controller.look()
    wait_for_progress(
        desk.qtbot,
        lambda: (
            page._rows.get(key) is not None and not page.rendering() and not desk.controller.reading
        ),
        lambda: page._plan_index,
    )
    desk.qtbot.wait(70)

    row = page._rows[key]
    view = page.scroll_area.viewport().height()
    assert _y(page, row) >= 0 and _y(page, row) + row.height() <= view, "the focused row is in view"
    assert abs(_y(page, row) - _nearest(page, row, before)) <= 1, (before, _y(page, row))
    assert page.focused_row() == key


def test_when_the_focused_row_drops_to_the_next_page_the_last_row_left_takes_the_focus(
    desk: _Desk,
) -> None:
    page, key, _before = _page_of_250_with_focus_on(desk, 249)

    _research(desk, 1000, 9)
    desk.controller.look()
    wait_for_progress(
        desk.qtbot,
        lambda: key not in page._rows and not page.rendering() and not desk.controller.reading,
        lambda: page._plan_index,
    )
    desk.qtbot.wait(70)

    last = list(page._rows.values())[-1]
    assert page.focused_row() == last.entry.key
    view = page.scroll_area.viewport().height()
    assert _y(page, last) >= 0 and _y(page, last) + last.height() <= view


@pytest.mark.parametrize("focused", [5, 249])
def test_a_focused_row_out_of_view_never_pulls_the_list_back(desk: _Desk, focused: int) -> None:
    """Clicked one row, then read on elsewhere with the wheel: new rows must not jump there."""

    page, key, _before = _page_of_250_with_focus_on(desk, focused)
    reading = list(page._rows.values())[120]
    bar = page.scroll_area.verticalScrollBar()
    bar.setValue(bar.value() + _y(page, reading) - 40)
    desk.qtbot.wait(20)
    reader, before = reading.entry.key, _y(page, reading)

    _research(desk, 1000, 9)
    desk.controller.look()
    wait_for_progress(
        desk.qtbot,
        lambda: (
            reader in page._rows
            and page._rows[reader] is not reading
            and not page.rendering()
            and not desk.controller.reading
        ),
        lambda: page._plan_index,
    )
    desk.qtbot.wait(70)

    assert abs(_y(page, page._rows[reader]) - before) <= 1
    last = list(page._rows)[-1]
    assert page.focused_row() == (key if key in page._rows else last)
