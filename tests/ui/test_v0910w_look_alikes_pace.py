"""0.9.10: a check of many look-alikes counts what it read, Cancel answers without waiting for a
read, and the window itself works on no group. Synthetic files only."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.look_alikes_pages import open_look_alikes, said, seed_look_alikes

from beatneat.application import look_alikes
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui import look_alikes_controller
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.main_window import MainWindow

_WAIT = 30_000
SONGS = ("Harbor", "Low Tide", "Paper Moons", "Marla", "Lanterns", "Sill")


class Gate:
    """Holds the second read of a check until it is opened."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached, self.open = threading.Event(), threading.Event()
        self.reads = 0
        real = DuplicateAnalysisService.read_look_alikes

        def read(service: Any, ids: Any = (), **more: Any) -> Any:
            self.reads += 1
            if self.reads == 2:
                self.reached.set()
                self.open.wait(_WAIT / 1000)
            return real(service, ids, **more)

        monkeypatch.setattr(DuplicateAnalysisService, "read_look_alikes", read)


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


@pytest.fixture
def page(
    qtbot: Any, factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[LookAlikesPage]:
    """Six groups, read two at a time, in a window that reads in the background."""

    monkeypatch.setattr("beatneat.application.look_alikes._CHUNK", 2)
    music = tmp_path / "Music"
    seed_look_alikes(
        factory, [[music / place / f"{song}.mp3" for place in ("Main", "Phone")] for song in SONGS]
    )
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    opened = open_look_alikes(window)
    opened.cards.cards["all"].button.click()
    yield opened


def _idle(page: LookAlikesPage) -> bool:
    return page.checked and not page.run.kind


def test_the_running_line_counts_and_cancel_does_not_wait_for_a_read(
    page: LookAlikesPage, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = Gate(monkeypatch)
    try:
        page.summary.check_button.click()
        qtbot.waitUntil(gate.reached.is_set, timeout=_WAIT)
        qtbot.waitUntil(lambda: page.run.done == 2, timeout=_WAIT)
        assert (page.run.done, page.run.total) == (2, 6)
        line = page.run_line.progress_label.text()
        assert line.startswith("2 of 6 groups of copies done · 33%"), line

        page.run_line.cancel_button.click()  # the read still waits
        assert page.run.kind == "" and page.model.rowCount() == 2
        assert page.steps.stopped
        assert "Read 2 of 6 groups" in page.summary.note_label.text()
        listed = [row.key for row in page.model.groups()]
    finally:
        gate.open.set()
    # The read that ends late changes nothing, and a new check starts from the beginning.
    qtbot.wait(300)
    assert [row.key for row in page.model.groups()] == listed and page.run.kind == ""
    page.summary.check_button.click()
    qtbot.waitUntil(lambda: _idle(page) and page.model.rowCount() == 6, timeout=_WAIT)
    assert "Compared 12 of 12" in page.summary.note_label.text()


def test_a_new_check_right_after_cancel_is_not_mixed_with_the_old_one(
    page: LookAlikesPage, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = Gate(monkeypatch)
    try:
        page.summary.check_button.click()
        qtbot.waitUntil(gate.reached.is_set, timeout=_WAIT)
        page.run_line.cancel_button.click()
        page.summary.check_button.click()
        assert page.run.kind == "check"
    finally:
        gate.open.set()
    qtbot.waitUntil(lambda: _idle(page) and page.model.rowCount() == 6, timeout=_WAIT)
    assert len({row.key for row in page.model.groups()}) == 6 and not said(page)


def test_the_window_works_on_no_group_itself(
    page: LookAlikesPage, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten thousand groups must not freeze the window: naming, judging and comparing each of them
    with the choice made before belong to the worker."""

    where: dict[str, set[int]] = {"judged": set(), "compared": set()}
    judge, compare = look_alikes.look_alike, look_alikes.same_copies

    def judged(*arguments: Any) -> Any:
        where["judged"].add(threading.get_ident())
        return judge(*arguments)

    def compared(*arguments: Any) -> bool:
        where["compared"].add(threading.get_ident())
        return compare(*arguments)

    monkeypatch.setattr(look_alikes, "look_alike", judged)
    monkeypatch.setattr(look_alikes_controller, "same_copies", compared)
    page.summary.check_button.click()
    qtbot.waitUntil(lambda: _idle(page), timeout=_WAIT)
    for row in page.model.groups():
        page.open_group(row.key)
        page.keep_only(row.found.members[0].path)
    page.show_list()
    marked = page.marked_copies()
    assert len(marked) == 6

    page.summary.check_button.click()
    qtbot.waitUntil(lambda: _idle(page), timeout=_WAIT)
    assert page.marked_copies() == marked  # the choices are still there
    assert where["judged"] and where["compared"]
    assert threading.get_ident() not in where["judged"] | where["compared"]
