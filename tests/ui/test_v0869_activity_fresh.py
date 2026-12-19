"""0.8.69 (T0869-ACTIVITY-FRESH): Activity's rows show what the server changed.

The page read its rows again only after a change of the desktop's own. A change that an AI app or
a script made through the automation server showed in the journal behind the page, not in its
rows. Now a visit asks, off the GUI thread, for the journals' newest numbers and reads the rows
again when anything is new; while the page is open the same question is asked every few seconds.

A second ``AutomationService`` on the same database writes here as a server writes.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

import beatneat.ui.activity_wiring as wiring
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 30_000


class _Desk:
    """The desktop's window, which has shown Activity once, and the server that writes beside it."""

    def __init__(self, qtbot: Any, service: Any, items: list[dict[str, str]]) -> None:
        self.qtbot, self.service, self.items = qtbot, service, items
        self.first = apply_one(service, items[0])
        factory = create_session_factory(create_database(service.paths.database_path))
        self.window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
        qtbot.addWidget(self.window)
        self.window.show()
        self.visit()
        qtbot.waitUntil(lambda: self.page.loaded and not self.page.rendering(), timeout=_WAIT_MS)
        assert self.entry(self.first) is not None
        self.quiet()

    @property
    def page(self) -> Any:
        return self.window.activity_workspace

    @property
    def controller(self) -> Any:
        return self.window.activity_controller

    def visit(self) -> None:
        self.window.navigation.setCurrentRow(int(Workspace.ACTIVITY))

    def leave(self) -> None:
        self.window.navigation.setCurrentRow(int(Workspace.SETTINGS))

    def quiet(self) -> None:
        self.qtbot.waitUntil(lambda: not self.controller.reading, timeout=_WAIT_MS)
        self.qtbot.wait(30)

    def entry(self, operation: str) -> Any:
        return next((e for e in self.page.entries if operation in e.operation_ids), None)

    def shows(self, operation: str, outcome: str = "done") -> None:
        def there() -> bool:
            entry = self.entry(operation)
            return entry is not None and entry.outcome == outcome and entry.key in self.page._rows

        self.qtbot.waitUntil(there, timeout=_WAIT_MS)

    def undo(self, operation: str) -> str:
        return str(self.service.invoke("review.undo", {"operation_id": operation})["operation_id"])


@pytest.fixture(autouse=True)
def _no_look_while_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the tests of the open page let it look by itself."""

    monkeypatch.setattr(wiring, "LOOK_SECONDS", 3600.0, raising=False)


@pytest.fixture
def desk(qtbot: Any, tmp_path: Path) -> Iterator[_Desk]:
    service, items = _library(tmp_path, "fresh", 4)
    desk = None
    try:
        desk = _Desk(qtbot, service, items)
        yield desk
    finally:
        if desk is not None:
            desk.window.close()
        service.close()


@pytest.fixture
def feed_reads(desk: _Desk, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts the reads of the whole feed."""

    reads: list[int] = []
    real = wiring.read_activity

    def counted(*args: Any, **options: Any) -> Any:
        reads.append(1)
        return real(*args, **options)

    monkeypatch.setattr(wiring, "read_activity", counted)
    return reads


def test_a_servers_change_shows_in_the_rows_on_the_next_visit(desk: _Desk) -> None:
    desk.leave()
    second = apply_one(desk.service, desk.items[1])

    desk.visit()

    desk.shows(second)


def test_a_servers_undo_shows_in_the_rows_on_the_next_visit(desk: _Desk) -> None:
    desk.leave()
    desk.undo(desk.first)

    desk.visit()

    desk.shows(desk.first, outcome="undone")


def test_an_approval_the_server_withdraws_no_longer_waits_on_the_next_visit(desk: _Desk) -> None:
    waiting = [e for e in desk.page.entries if e.revoke_paths]
    path = str(Path(desk.items[2]["path"]))
    assert any(path in e.revoke_paths for e in waiting)
    desk.leave()
    assert desk.service.unapprove(Path(path))["withdrawn"]

    desk.visit()

    desk.qtbot.waitUntil(
        lambda: not any(path in e.revoke_paths for e in desk.page.entries), timeout=_WAIT_MS
    )


def test_a_visit_after_no_change_reads_and_builds_nothing_again(
    desk: _Desk, feed_reads: list[int]
) -> None:
    rows = dict(desk.page._rows)
    for _ in range(3):
        desk.leave()
        desk.visit()
        desk.quiet()

    assert feed_reads == []
    assert desk.page._rows == rows  # the same widgets


def test_a_change_that_no_row_shows_is_read_once_and_builds_nothing(
    desk: _Desk, feed_reads: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = dict(desk.page._rows)
    stamps = iter(range(1, 99))
    numbers = {"now": next(stamps)}
    monkeypatch.setattr(wiring, "newest_numbers", lambda _session: (numbers["now"],))
    for expected in (1, 1, 2):
        if expected == 2:
            numbers["now"] = next(stamps)
        desk.leave()
        desk.visit()
        desk.quiet()
        assert len(feed_reads) == expected

    assert desk.page._rows == rows


def test_the_open_page_shows_a_servers_change_by_itself(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wiring, "LOOK_SECONDS", 0.05)
    desk.leave()
    desk.visit()
    second = apply_one(desk.service, desk.items[1])

    desk.shows(second)


def test_a_page_that_is_not_shown_never_looks(desk: _Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    looks: list[int] = []
    real = wiring.newest_numbers
    monkeypatch.setattr(wiring, "LOOK_SECONDS", 0.02)
    desk.leave()
    desk.quiet()
    monkeypatch.setattr(wiring, "newest_numbers", lambda session: looks.append(1) or real(session))

    desk.qtbot.wait(400)

    assert looks == []


def test_rows_never_change_under_an_open_menu_or_question(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = {"now": True}
    monkeypatch.setattr(wiring, "_in_use", lambda: held["now"])
    monkeypatch.setattr(wiring, "LOOK_SECONDS", 0.05)
    desk.leave()
    desk.visit()
    second = apply_one(desk.service, desk.items[1])
    desk.qtbot.wait(600)
    assert desk.entry(second) is None

    held["now"] = False

    desk.shows(second)


def test_an_open_row_stays_open_and_its_details_follow(desk: _Desk) -> None:
    second = apply_one(desk.service, desk.items[1])
    desk.leave()
    desk.visit()
    desk.shows(second)
    key = desk.entry(second).key
    desk.page.row(key).set_expanded(True)
    desk.qtbot.waitUntil(lambda: desk.page.row(key)._detail is not None, timeout=_WAIT_MS)
    assert [item.undone for item in desk.page.row(key)._detail.undo_items] == [False, False]
    desk.leave()
    desk.undo(second)

    desk.visit()

    def followed() -> bool:
        entry = desk.entry(desk.first)
        row = None if entry is None else desk.page.row(entry.key)
        return (
            row is not None
            and row.expanded
            and row._detail is not None
            and any(item.undone for item in row._detail.undo_items)
        )

    desk.qtbot.waitUntil(followed, timeout=_WAIT_MS)


def test_what_the_reader_sees_stays_where_it_is(desk: _Desk) -> None:
    """A new row goes above the rows being read: they keep their widgets, the keyboard focus and
    their place on the screen."""

    for number in range(30):
        WorkflowActivityEventStore(desk.service.session_factory).append(
            operation_kind="research",
            event_type="COMPLETED",
            source_path=f"song {number}.mp3",
            message="Synthetic",
            operation_id=f"{number:032x}",
        )
    desk.leave()
    desk.visit()
    desk.qtbot.waitUntil(
        lambda: len(desk.page.entries) > 30 and not desk.page.rendering(), timeout=_WAIT_MS
    )
    desk.quiet()
    area = desk.page.scroll_area
    read = list(desk.page._rows.values())[15]
    area.ensureWidgetVisible(read, 0, 0)
    read.expand_button.setFocus()
    desk.qtbot.wait(50)
    assert area.verticalScrollBar().value() > 0
    place = read.mapTo(area.viewport(), QPoint(0, 0))
    focus = QApplication.focusWidget()
    others = dict(desk.page._rows)

    second = apply_one(desk.service, desk.items[1])
    desk.controller.look()
    desk.shows(second)
    desk.qtbot.wait(50)

    assert desk.page._rows[read.entry.key] is read
    assert read.mapTo(area.viewport(), QPoint(0, 0)) == place
    assert focus is not None and QApplication.focusWidget() is focus
    built = [key for key, row in desk.page._rows.items() if others.get(key) is not row]
    assert len(built) <= 2, "only the new change (and the approvals it left) is built"
    assert list(desk.page._rows) == [entry.key for entry in desk.page.entries]


def test_many_new_rows_are_built_a_few_at_a_time(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole: list[int] = []
    render = type(desk.page)._render
    monkeypatch.setattr(
        type(desk.page), "_render", lambda page: (whole.append(1), render(page))[-1]
    )
    for number in range(20):
        WorkflowActivityEventStore(desk.service.session_factory).append(
            operation_kind="research",
            event_type="COMPLETED",
            source_path=f"song {number}.mp3",
            message="Synthetic",
            operation_id=f"{number:032x}",
        )

    desk.controller.look()

    desk.qtbot.waitUntil(
        lambda: len(desk.page._rows) > 20 and not desk.page.rendering(), timeout=_WAIT_MS
    )
    assert whole == [1]
    assert list(desk.page._rows) == [entry.key for entry in desk.page.entries]
