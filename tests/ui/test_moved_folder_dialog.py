"""The window Music folder moved, its button in Settings and its line on Home (0.9.13)."""

from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QPushButton
from tests.moved_folder_world import SONGS, World, moved_folder_world

from beatneat.application import moved_folder_takeover
from beatneat.automation.service import AutomationService
from beatneat.db.moved_folder_rows import carry_songs
from beatneat.ui import moved_folder_dialog
from beatneat.ui.home_configuration import MOVED_FOLDER_DESTINATION, moved_folder_rows
from beatneat.ui.main_window import MainWindow
from beatneat.ui.moved_folder_dialog import (
    COMPARE,
    TAKE,
    UNDO,
    MovedFolderDialog,
    _counted,
    _time_left,
    _what_it_takes,
)
from beatneat.ui.review_messages import WORK_ELAPSED
from beatneat.ui.window_text import format_bytes

_WAIT = 30_000


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    with moved_folder_world(tmp_path) as world:
        for number, name in enumerate(SONGS):
            world.write(name, hertz=300 + 100 * number)
        world.scan()
        world.remember(*SONGS)
        yield world


def _open(qtbot: Any, world: World) -> MovedFolderDialog:
    made = world.service

    def service() -> AutomationService:
        return AutomationService(
            paths=made.paths, engine=made.engine, session_factory=made.session_factory
        )

    dialog = MovedFolderDialog(service)
    qtbot.addWidget(dialog)
    dialog.open_for([str(world.old)], str(world.old))
    _settle(qtbot, dialog)
    return dialog


def _settle(qtbot: Any, dialog: MovedFolderDialog) -> None:
    """Until nothing runs and nothing is asked any more."""

    qtbot.waitUntil(
        lambda: not dialog.job.active and not dialog._asked and not dialog._call.busy, timeout=_WAIT
    )


def _press(qtbot: Any, dialog: MovedFolderDialog, button: QPushButton) -> None:
    assert button.isVisible() and button.isEnabled()
    button.click()
    _settle(qtbot, dialog)


def _rows(dialog: MovedFolderDialog) -> list[str]:
    return [dialog.left.item(row).text() for row in range(dialog.left.count())]


def test_from_the_comparison_to_the_undo(qtbot: Any, world: World) -> None:
    world.move()
    (world.new / SONGS[1]).unlink()
    changed: list[bool] = []
    dialog = _open(qtbot, world)
    dialog.places_changed.connect(lambda: changed.append(True))
    # The main window waits only while songs are taken over or put back.
    waits: dict[str, set[bool]] = {}

    def look() -> None:
        if dialog.job.active:
            waits.setdefault(dialog.job.operation, set()).add(dialog.isModal())
            dialog.close()
            assert dialog.isVisible() is dialog.isModal()
            dialog.show()

    dialog.job.changed.connect(look)
    try:
        assert dialog.new.text() == ""  # the folder has another name now, so nothing is proposed
        assert not dialog.compare_button.isEnabled()
        dialog.new.setText(str(world.new))
        assert not dialog.take_button.isVisible()
        _press(qtbot, dialog, dialog.compare_button)

        # What the click confirms is in view.
        assert dialog.counts.text().splitlines() == [
            "2 songs are the same.",
            "1 song is not there.",
        ]
        assert _rows(dialog) == [f"{world.old / SONGS[1]}: not there"]
        assert dialog.what.text() == f"{world.old} becomes {world.new}"
        # And what it takes: the copy, with its place, its size and what is free, and the time.
        plan, told = dialog._plan, dialog.after.text()
        assert plan is not None
        copy = plan["backup"]
        assert str(world.service.paths.data_dir) in told
        assert format_bytes(copy["size_bytes"]) in told and format_bytes(copy["free_bytes"]) in told
        assert "This takes about 5 seconds." in told
        assert "undone any more" not in told, "nothing was changed before"
        assert not dialog.for_good.isVisible()
        assert dialog.take_button.text() == "Take over 2 songs"
        assert world.row(world.old / SONGS[0])
        _press(qtbot, dialog, dialog.take_button)

        assert world.row(world.new / SONGS[0])
        assert world.row(world.old / SONGS[1])
        assert dialog.outcome.isVisible() and changed == [True]
        assert not dialog.take_button.isVisible() and not dialog.compare_button.isVisible()
        assert len(_rows(dialog)) == 1 and dialog.after.text()
        assert "no new one is made" in dialog.hint.text()
        _press(qtbot, dialog, dialog.undo_button)

        assert world.row(world.old / SONGS[0])
        assert changed == [True, True]
        assert not dialog.undo_button.isVisible()
        assert waits == {COMPARE: {False}, TAKE: {True}, UNDO: {True}}
        assert not dialog.isModal() and dialog.close_button.isEnabled()
    finally:
        dialog.shutdown()


def test_it_says_what_goes_on_and_why_the_rest_waits(
    qtbot: Any, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the middle of the one long transaction. Cancel answers at once and changes nothing."""

    world.move()
    dialog = _open(qtbot, world)
    middle, go_on = threading.Event(), threading.Event()

    def carry(*values: Any, **more: Any) -> None:
        middle.set()
        assert go_on.wait(60)
        carry_songs(*values, **more)

    @contextmanager
    def short_collections() -> Iterator[None]:
        building.append(True)
        yield
        building.pop()

    building: list[bool] = []
    monkeypatch.setattr(moved_folder_dialog, "long_lived_build", short_collections)
    monkeypatch.setattr(moved_folder_takeover, "carry_songs", carry)
    places = "SELECT id,path FROM inventory_records ORDER BY id"
    before = world.rows(places)
    try:
        dialog.new.setText(str(world.new))
        _press(qtbot, dialog, dialog.compare_button)
        assert not dialog.waits.isVisible() and not building
        dialog.take_button.click()
        qtbot.waitUntil(middle.is_set, timeout=_WAIT)
        qtbot.waitUntil(
            lambda: dialog.line.text().startswith("Giving the songs their new place"),
            timeout=_WAIT,
        )
        assert all(said in dialog.line.text() for said in ("%", "about 5 seconds left", "elapsed"))
        assert building == [True], "300,000 songs are many objects: the window waits for no sweep"
        assert dialog.waits.isVisible() and "waits until this is done" in dialog.waits.text()
        assert dialog.cancel.isVisible() and dialog.cancel.isEnabled()
        began = time.monotonic()
        dialog.cancel.click()
        assert time.monotonic() - began < 0.25
        qtbot.wait(600)
        go_on.set()
        _settle(qtbot, dialog)
        assert dialog.outcome.isVisible() and not dialog.waits.isVisible()
        assert not dialog.isModal() and dialog.take_button.isVisible() and not building
        assert world.rows(places) == before
    finally:
        go_on.set()
        dialog.shutdown()


def test_the_time_left_begins_with_what_was_said_before_the_click() -> None:
    assert _time_left(0.0, passed=0, whole=70) == 70
    assert round(_time_left(0.5, passed=35, whole=70)) == 35
    assert round(_time_left(0.5, passed=70, whole=70)) == 52, "a slower PC"
    assert _time_left(0.99, passed=140, whole=70) < 2


def test_every_second_counts() -> None:
    """Without a word from SQLite: the commit takes some seconds, in the second minute."""

    assert WORK_ELAPSED(n=_counted(7.9)) == "7 seconds elapsed"
    assert WORK_ELAPSED(n=_counted(72.3)) == "1:12 elapsed"


def test_it_names_the_changes_that_lose_their_undo() -> None:
    copy = {"path": "D:/Data/copy.sqlite3", "size_bytes": 13 * 2**30, "free_bytes": 80 * 2**30}
    preview = {
        "undos_lost": 1204,
        "backup": {**copy, "made_already": False},
        "seconds": {"all": 171.0, "alone": 42.0},
    }
    lost, takes, copied = _what_it_takes(preview)
    assert lost.startswith("1,204 earlier changes to these songs can't be undone any more")
    assert takes == (
        "This takes about 3 minutes. For about 45 seconds of it, nothing else can be changed in "
        "BeatNeat."
    )
    assert "14.0 GB" in copied and "85.9 GB are free" in copied


def test_a_copy_is_not_a_move(qtbot: Any, world: World) -> None:
    shutil.copytree(world.old, world.new)
    dialog = _open(qtbot, world)
    try:
        dialog.new.setText(str(world.new))
        _press(qtbot, dialog, dialog.compare_button)
        assert dialog.outcome.isVisible()
        assert not dialog.take_button.isEnabled()
        # The person removes the old folder and compares again.
        shutil.rmtree(world.old)
        _press(qtbot, dialog, dialog.compare_button)
        assert not dialog.outcome.isVisible()
        assert dialog.take_button.isEnabled()
        # Another folder: what was shown is no longer about it.
        dialog.new.setText(str(world.new.parent))
        assert not dialog.take_button.isVisible() and not dialog.counts.isVisible()
    finally:
        dialog.shutdown()


def test_a_drive_that_does_not_answer_needs_the_persons_word(
    qtbot: Any, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import (
        moved_folder_compare,
        moved_folder_finder,
        moved_folder_takeover,
    )

    world.move()
    for module in (moved_folder_compare, moved_folder_finder, moved_folder_takeover):
        if hasattr(module, "look_at_old_place"):
            monkeypatch.setattr(module, "look_at_old_place", lambda *_, **__: ("out_of_reach", 0))
    dialog = _open(qtbot, world)
    try:
        assert "may only be disconnected" in dialog.hint.text()
        dialog.new.setText(str(world.new))
        _press(qtbot, dialog, dialog.compare_button)
        assert dialog.for_good.isVisible() and not dialog.for_good.isChecked()
        assert not dialog.take_button.isEnabled()
        dialog.for_good.click()
        _settle(qtbot, dialog)
        assert dialog.take_button.isEnabled()
        # Taken back: the button waits for the new answer and stays off.
        dialog.for_good.click()
        assert not dialog.take_button.isEnabled()
        _settle(qtbot, dialog)
        assert not dialog.take_button.isEnabled()
    finally:
        dialog.shutdown()


def test_the_window_goes_on_with_an_earlier_comparison(qtbot: Any, world: World) -> None:
    world.move()
    world.compare(depth="names")
    dialog = _open(qtbot, world)
    try:
        assert dialog.new.text() == str(world.new)
        assert dialog.compare_button.isEnabled()
    finally:
        dialog.shutdown()


def test_home_names_the_folder() -> None:
    gone = {"folder": "M:\\Music", "may_be_disconnected": False, "places": []}
    place = {"folder": "N:\\Songs", "found": 9, "looked_for": 10}
    off = {"folder": "P:\\Music", "may_be_disconnected": True, "places": []}
    found = {**off, "places": [place]}
    rows = moved_folder_rows([gone, off, found])
    assert [row.destination for row in rows] == [
        MOVED_FOLDER_DESTINATION + "M:\\Music",
        MOVED_FOLDER_DESTINATION + "P:\\Music",
    ]
    assert all(row.tone == "attention" and row.need and row.action for row in rows)
    assert "N:\\Songs" in rows[1].why


def test_only_opening_the_notice_asks_for_drives_off_the_gui_thread(
    qtbot: Any, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from beatneat.application import moved_folder_finder
    from beatneat.db.repositories import RootRepository
    from beatneat.domain.scope import ScanRoot

    with world.service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(world.old, recursive=True), available=True)
    calls = []

    def drives():
        calls.append(threading.current_thread())
        return ()

    monkeypatch.setattr(moved_folder_finder.os, "listdrives", drives, raising=False)
    monkeypatch.setattr(moved_folder_finder, "connected_drives", drives)
    world.move()
    window = MainWindow(world.service.session_factory)
    qtbot.addWidget(window)
    scan = window.scan_controller
    window._defer_startup_work = True
    scan.refresh_library_coverage()
    qtbot.waitUntil(lambda: not scan._library_coverage_runner.busy, timeout=_WAIT)
    assert [item["folder"] for item in scan.missing_folders] == [str(world.old)]
    assert not calls
    assert not scan.missing_folders[0]["places"]
    assert moved_folder_rows(scan.missing_folders)
    window.shell._home_destination(MOVED_FOLDER_DESTINATION + str(world.old))
    dialog = scan._moved_folder
    assert dialog is not None
    _settle(qtbot, dialog)
    assert calls and all(thread is not threading.main_thread() for thread in calls)


def test_settings_and_home_open_the_window(qtbot: Any, world: World) -> None:
    window = MainWindow(world.service.session_factory)
    qtbot.addWidget(window)
    scan = window.scan_controller
    window.settings_controls.library_coverage_settings.moved_button.click()
    dialog = scan._moved_folder
    assert dialog is not None and dialog.isVisible()
    _settle(qtbot, dialog)
    assert dialog.old.currentText() == str(world.old)
    dialog.close()

    scan.show_library_coverage_status(
        {
            "needed": False,
            "roots": [],
            "coverage_check": {"due": False},
            "missing_folders": [
                {"folder": str(world.old), "may_be_disconnected": False, "places": []}
            ],
        }
    )
    assert scan.missing_folders and "missing_folders" not in (scan.library_coverage_status or {})
    window.shell._home_destination(MOVED_FOLDER_DESTINATION + str(world.old))
    assert dialog.isVisible()
    _settle(qtbot, dialog)


def test_the_pages_read_anew_one_after_the_other(
    qtbot: Any, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All of them in one turn, the window stood still for half a second with 300,000 songs."""

    window = MainWindow(world.service.session_factory)
    qtbot.addWidget(window)
    scan, turn, seen = window.scan_controller, [0], []
    clock = QTimer(window)
    clock.timeout.connect(lambda: turn.__setitem__(0, turn[0] + 1))
    clock.start(0)

    def note(owner: object, name: str) -> None:
        monkeypatch.setattr(owner, name, lambda *_: seen.append((name, turn[0])))

    note(window.settings_form, "refresh_from_database")
    note(scan, "load_roots")
    note(window.inventory_model, "reload")
    note(window.review_queue_controller, "reload_review_queue")
    note(window.library_actions_controller, "update_scope_actions")
    note(window.library_page, "refresh_summary")
    note(scan, "refresh_library_coverage")
    scan.missing_folders = [{"path": "gone"}]
    scan._places_changed()
    scan._places_changed()  # a second change meanwhile: every page once more, never twice at once
    assert scan.missing_folders == []
    qtbot.waitUntil(lambda: bool(seen) and seen[-1][0] == "refresh_library_coverage")
    qtbot.wait(200)
    assert [name for name, _ in seen] == [
        "refresh_from_database",
        "load_roots",
        "reload",
        "reload_review_queue",
        "update_scope_actions",
        "refresh_summary",
        "refresh_library_coverage",
    ]
    assert len({at for _, at in seen}) == len(seen)
