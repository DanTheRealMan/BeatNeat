"""0.9.10: a removal and its Undo start in the moment the question is answered. They used to start
one turn of the event loop later. For that instant the job had no thread, so a second click
started another run beside it, and the window could close before the work began."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from tests.ui.look_alikes_pages import keep_settings, seed_look_alikes

from beatneat.automation.service import AutomationService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import library_delete_controller
from beatneat.ui import review_messages as msg
from beatneat.ui.main_window import MainWindow

_WAIT = 30_000


class _Desk:
    """A window with three songs. ``click`` is what the person has already clicked when the
    question closes; the write itself waits until that click was handled."""

    def __init__(self, window: MainWindow, qtbot: Any, songs: list[Path]) -> None:
        self.window, self.qtbot, self.songs = window, qtbot, songs
        self.controller = window.library_delete_controller
        self.click: Callable[[], object] | None = None
        self.handled = threading.Event()
        self.handled.set()
        self.asked: list[str] = []
        self.warned: list[str] = []

    def question(self, _window: object, spec: Any, **_options: object) -> bool:
        self.asked.append(spec.title)
        if self.click is not None:
            click, self.click = self.click, None

            def handle() -> None:
                try:
                    click()
                finally:
                    self.handled.set()

            self.handled.clear()
            QTimer.singleShot(0, handle)
        return True

    def idle(self) -> bool:
        return self.handled.is_set() and not self.window._has_active_job(
            ignore_identification=True, ignore_cover_discovery=True
        )

    def wait(self, done: Callable[[], bool]) -> None:
        self.qtbot.waitUntil(lambda: self.idle() and done(), timeout=_WAIT)

    def remove(self, song: Path) -> str:
        known = set(self.controller._managed_removals)
        self.controller.start_recoverable_library_delete((song,))
        self.wait(lambda: set(self.controller._managed_removals) != known)
        [operation] = set(self.controller._managed_removals) - known
        return operation


@pytest.fixture
def desk(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Desk:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = [tmp_path / "Music" / f"{name}.mp3" for name in ("Harbor", "Low Tide", "Paper Moons")]
    seed_look_alikes(factory, [[song] for song in songs])
    window = MainWindow(factory)
    qtbot.addWidget(window)
    keep_settings(window, backup_directory=str(tmp_path / "Recovery"))
    desk = _Desk(window, qtbot, songs)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda *words: desk.warned.append(" ".join(words))
    )
    monkeypatch.setattr(library_delete_controller, "confirm_write", desk.question)
    for name in ("execute_library_delete", "execute_recovery_restore"):
        write = getattr(AutomationService, name)

        def held(*args: Any, _write: Any = write, **options: Any) -> object:
            assert desk.handled.wait(20)
            return _write(*args, **options)

        monkeypatch.setattr(AutomationService, name, held)
    window.show()
    desk.wait(lambda: True)
    return desk


def test_a_second_undo_waits_for_the_first(desk: _Desk) -> None:
    first, second, _third = desk.songs
    undo = desk.controller.undo_library_removal
    operations = [desk.remove(song) for song in (first, second)]
    desk.asked.clear()
    said: list[str] = []

    def click() -> None:
        for operation in operations:
            undo((operation,))
            said.append(desk.window.status_label.text())

    desk.click = click
    undo((operations[0],))
    desk.wait(first.exists)
    assert said == ["Restore waits for the running job to finish"] * 2
    assert len(desk.asked) == 1 and not desk.warned and not second.exists()
    assert "Restored 1 file" in desk.window.status_label.text()
    # The one that waited can still be undone, the other one no longer.
    assert not desk.controller.can_restore((operations[0],))
    undo((operations[1],))
    desk.wait(second.exists)
    assert not desk.warned and not desk.controller._managed_removals


def test_a_second_removal_waits_for_the_first(desk: _Desk) -> None:
    first, second, _third = desk.songs
    remove = desk.controller.start_recoverable_library_delete
    said: list[str] = []

    def click() -> None:
        for song in (first, second):
            remove((song,))
            said.append(desk.window.status_label.text())

    desk.click = click
    remove((first,))
    desk.wait(lambda: not first.exists())
    assert said == [msg.DELETE_BUSY()] * 2
    assert len(desk.asked) == 1 and not desk.warned and second.exists()
    assert list(desk.controller._managed_removals.values()) == [first]


@pytest.mark.parametrize("undo", [False, True])
def test_the_window_closes_when_the_work_has_ended_and_not_before(desk: _Desk, undo: bool) -> None:
    song = desk.songs[0]
    data = song.read_bytes()
    closed: list[bool] = []
    operation = desk.remove(song) if undo else ""
    desk.click = lambda: closed.append(desk.window.close())
    if undo:
        desk.controller.undo_library_removal((operation,))
    else:
        desk.controller.start_recoverable_library_delete((song,))
    desk.qtbot.waitUntil(lambda: bool(closed), timeout=_WAIT)
    assert closed == [False]
    desk.wait(lambda: not desk.window.isVisible())
    # Whole at its place or whole in the recovery folder, never in between.
    recovery = song.parents[1] / "Recovery"
    copies = [each for each in recovery.rglob("*") if each.is_file() and each.stat().st_size]
    assert song.read_bytes() == data if song.exists() else data in [e.read_bytes() for e in copies]


def test_the_check_after_the_playlist_choice_starts_at_once(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second, _third = desk.songs
    preview = AutomationService.preview_library_delete
    choice = "leave_playlists"
    checked: list[tuple[list[Path], object]] = []

    def check(service: Any, paths: list[Path], **options: Any) -> object:
        assert desk.handled.wait(20)
        checked.append((paths, options.pop("playlist_removal_choice", None)))
        if len(checked) == 1:
            return {"playlist_choice_required": True, "affected_playlist_paths": []}
        return preview(service, paths, **options)

    def choose(*_words: object) -> object:
        desk.handled.clear()

        def click() -> None:
            desk.controller.start_recoverable_library_delete((second,))
            desk.handled.set()

        QTimer.singleShot(0, click)
        return choice

    monkeypatch.setattr(AutomationService, "preview_library_delete", check)
    monkeypatch.setattr(library_delete_controller, "choose_playlist_removal", choose)
    desk.controller.start_recoverable_library_delete((first,))
    desk.wait(lambda: not first.exists())
    assert checked == [([first], None), ([first], choice)]
    assert second.exists() and len(desk.asked) == 1 and not desk.warned
