"""0.8.68 (T0868-REPEATS): the faster repeat visit of Activity shows nothing stale.

A visit's journal read now waits until the window has drawn the page, and a table whose read
finds the rows it shows is not built again (``test_v0868_activity_repeat``). Here real changes
are written by a second ``AutomationService`` on the same database, as a server writes them:
before the visit, while the window still draws the page, and while the journal is being read.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

import beatneat.ui.history_controller as history_module
from beatneat.application import gui_yield
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_WAIT_MS = 30_000


class _Desk:
    """The desktop's window on Activity, and the server that writes beside it."""

    def __init__(self, qtbot: Any, service: Any, items: list[dict[str, str]]) -> None:
        self.qtbot, self.service, self.items = qtbot, service, items
        self.first = apply_one(service, items[0])
        factory = create_session_factory(create_database(service.paths.database_path))
        self.window = MainWindow(factory, user_settings=UserSettings(), defer_startup_work=True)
        qtbot.addWidget(self.window)
        self.window.show()
        self.visit()
        self.settled()
        self.wait_for(self.first, "COMMITTED")
        self.leave()

    @property
    def history(self) -> Any:
        return self.window.history_controller

    def visit(self) -> None:
        self.window.navigation.setCurrentRow(int(Workspace.ACTIVITY))

    def leave(self) -> None:
        self.window.navigation.setCurrentRow(int(Workspace.SETTINGS))

    def settled(self) -> None:
        self.qtbot.waitUntil(
            lambda: (
                not self.history._history_runner.busy and not self.history._history_parts_wanted
            ),
            timeout=_WAIT_MS,
        )

    def shown(self) -> set[tuple[str, str, str]]:
        """(the operation, its parent, the event) of every row of the tag and path table."""

        model = self.history.file_transaction_model
        return {
            (model.item(row, 5).text(), model.item(row, 6).text(), model.item(row, 0).text())
            for row in range(model.rowCount())
        }

    def wait_for(self, operation: str, event: str, parent: str = "—") -> None:
        row = (operation[:8], parent[:8], event)
        self.qtbot.waitUntil(lambda: row in self.shown(), timeout=_WAIT_MS)

    def undo(self, operation: str) -> str:
        return str(self.service.invoke("review.undo", {"operation_id": operation})["operation_id"])


@pytest.fixture
def desk(qtbot: Any, tmp_path: Path) -> Iterator[_Desk]:
    service, items = _library(tmp_path, "current", 3)
    desk = None
    try:
        desk = _Desk(qtbot, service, items)
        yield desk
    finally:
        gui_yield.stop_tracking()
        if desk is not None:
            desk.window.close()
        service.close()


@pytest.fixture
def drawing(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[bool], None]]:
    """Says whether the window's thread still draws; a worker would wait for it for long."""

    monkeypatch.setattr(gui_yield, "MAX_DRAWING_SECONDS", 20.0)

    def say(busy: bool) -> None:
        gui_yield.track(threading.get_ident())
        gui_yield.set_gui_busy(busy)

    yield say
    gui_yield.stop_tracking()


def test_a_change_made_before_the_visit_shows_on_it(desk: _Desk) -> None:
    second = apply_one(desk.service, desk.items[1])

    desk.visit()

    desk.wait_for(second, "COMMITTED")
    desk.wait_for(desk.first, "COMMITTED")


def test_a_change_made_while_the_window_draws_shows_on_the_same_visit(
    desk: _Desk, drawing: Callable[[bool], None]
) -> None:
    drawing(True)
    desk.visit()
    second = apply_one(desk.service, desk.items[1])

    drawing(False)

    desk.wait_for(second, "COMMITTED")


def test_an_undo_made_while_the_window_draws_shows_on_the_same_visit(
    desk: _Desk, drawing: Callable[[bool], None]
) -> None:
    drawing(True)
    desk.visit()
    undo = desk.undo(desk.first)

    drawing(False)

    desk.wait_for(undo, "COMMITTED", parent=desk.first)


def test_an_undo_shows_although_the_rows_before_it_were_kept(desk: _Desk) -> None:
    desk.visit()
    desk.settled()
    desk.leave()
    undo = desk.undo(desk.first)

    desk.visit()

    desk.wait_for(undo, "COMMITTED", parent=desk.first)


def test_a_change_made_during_the_read_shows_with_the_refresh_that_follows_it(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    reading, go_on = threading.Event(), threading.Event()
    real = history_module._read_file_events

    def held(read: Any) -> Any:
        rows = real(read)
        reading.set()
        go_on.wait(20)
        return rows

    monkeypatch.setattr(history_module, "_read_file_events", held)
    desk.visit()
    desk.qtbot.waitUntil(reading.is_set, timeout=_WAIT_MS)
    second = apply_one(desk.service, desk.items[1])  # the rows already read lack it
    desk.history.reload_write_history()  # what the desktop asks for after a write

    go_on.set()

    desk.wait_for(second, "COMMITTED")


def test_a_finished_run_shows_at_once_although_the_window_stays_busy(
    desk: _Desk, drawing: Callable[[bool], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gui_yield, "MAX_DRAWING_SECONDS", 0.25)
    desk.visit()
    desk.settled()
    drawing(True)
    WorkflowActivityEventStore(desk.service.session_factory).append(
        operation_kind="research",
        event_type="COMPLETED",
        source_path="song.mp3",
        message="A run of the test has finished.",
        operation_id="a" * 32,
    )

    desk.history.reload_operation_history()  # what the desktop asks for after a run

    model = desk.history.operation_history_model
    desk.qtbot.waitUntil(
        lambda: (
            model.rowCount() > 0 and model.item(0, 4).text() == "A run of the test has finished."
        ),
        timeout=_WAIT_MS,
    )
