"""Undo in Activity of songs that BeatNeat added to playlists (0.9.13). Made-up answers only."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests import program_journals as made
from tests.program_journals import Added
from tests.ui.slow_server import HOLDER

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import activity_wiring as wiring
from beatneat.ui import messages_playlist_additions as words
from beatneat.ui import review_messages as msg
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.program_undo import ADDITION_PREVIEW, ADDITION_UNDO

LISTS = (Added(songs=2), Added("jellyfin", "Rain", 1), Added("file", "Car.m3u8", 3))
SONG = "M:\\Music\\Neon Atlas\\{}.mp3"


class Programs:
    """Answers each step of an Undo, for each addition, and writes its journal."""

    def __init__(self, take_back: Callable[..., None]) -> None:
        self.take_back = take_back
        self.previews: dict[str, dict[str, Any]] = {}
        self.answers: dict[str, dict[str, Any]] = {}
        self.runs: list[tuple[str, str]] = []

    def run_operation(self, operation: str, arguments: Any, **_options: Any) -> dict[str, Any]:
        [(name, addition)] = arguments.items()
        self.runs.append((operation, addition))
        if operation == ADDITION_PREVIEW:
            assert name == "addition_id"
            ready = {"status": "ready", "confirmation_id": addition, "remove": 1}
            return {**ready, **self.previews.get(addition, {})}
        assert (operation, name) == (ADDITION_UNDO, "confirmation_id")
        answer = {"status": "undone", "taken_back": 1, **self.answers.get(addition, {})}
        if answer["status"] == "undone":
            self.take_back(addition)
        return answer


class Desk:
    def __init__(self, qtbot: Any, factory: made.Factory, patch: pytest.MonkeyPatch) -> None:
        self.qtbot, self.asked, self.yes = qtbot, [], True
        self.additions, take_back = made.added_songs(factory, *LISTS, run="d" * 32)
        self.programs = Programs(take_back)
        self.warnings: list[str] = []
        self.window = window = MainWindow(factory, defer_startup_work=True)
        qtbot.addWidget(window)
        lease = window.writer_lease_controller
        patch.setattr(lease, "tool_server_holder", lambda: HOLDER)
        patch.setattr(lease, "connect_tool_server", lambda **_options: self.programs)
        patch.setattr(wiring, "confirm_write", self.confirm)
        patch.setattr(
            window, "_show_operation_warning", lambda _title, text, **_o: self.warnings.append(text)
        )
        window.show()
        window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        self.page, self.controller = window.activity_workspace, window.activity_controller
        self.read()

    def confirm(self, _parent: object, spec: Any, **_options: Any) -> bool:
        self.asked.append(spec)
        return self.yes

    def read(self) -> None:
        self.qtbot.waitUntil(
            lambda: (
                self.page.loaded
                and not self.page.rendering()
                and not self.controller.reading
                and not self.controller._undo_runner.busy
            ),
            timeout=30_000,
        )

    @property
    def row(self) -> Any:
        [row] = self.page._rows.values()
        return row

    def undo(self, runs: int) -> str:
        """Click Undo, wait for so many calls, and give what the page says."""

        self.row.findChild(QPushButton, "activityUndoButton").click()
        self.wait(runs)
        return self.page.status_label.text()

    def wait(self, runs: int) -> None:
        self.qtbot.waitUntil(lambda: len(self.programs.runs) == runs, timeout=30_000)
        self.qtbot.wait(50)
        self.read()


@pytest.fixture
def desk(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    engine = create_database(tmp_path / "library.sqlite3")
    desk = Desk(qtbot, create_session_factory(engine), monkeypatch)
    yield desk
    desk.window.close()
    engine.dispose()


def test_one_question_takes_the_songs_of_one_click_out_of_every_playlist(desk: Desk) -> None:
    said = desk.undo(6)
    first, second = desk.programs.runs[:3], desk.programs.runs[3:]
    assert first == [(ADDITION_PREVIEW, addition) for addition in desk.additions]
    assert second == [(ADDITION_UNDO, addition) for addition in desk.additions]
    [spec] = desk.asked
    assert spec.title == "Undo the added songs"
    assert [(row.track, row.before) for row in spec.rows] == [
        ("Road Songs (Plex)", "2 songs"),
        ("Rain (Jellyfin)", "1 song"),
        ("Car.m3u8 (Playlist file)", "3 songs"),
    ]
    assert all(row.after == "0 stay" for row in spec.rows)
    assert not spec.problems
    for name in ("Road Songs (Plex)", "Rain (Jellyfin)", "Car.m3u8 (Playlist file)"):
        assert f"1 song is out of {name} again." in said
    assert desk.row.entry.outcome == "undone"
    assert desk.row.findChild(QPushButton, "activityUndoButton") is None


def test_the_question_and_the_answer_name_the_songs_that_stay(desk: Desk) -> None:
    first = desk.additions[0]
    stay = {"moved_paths": [SONG.format("Rain 01")], "gone_paths": [SONG.format("Rain 02")]}
    desk.programs.previews[first] = stay
    desk.programs.answers[first] = stay
    said = desk.undo(6)
    [spec] = desk.asked
    assert spec.rows[0].after == "1 stays"
    named = words.ADDED_LEFT(names="Rain 01.mp3, Rain 02.mp3")
    assert named in spec.unchanged
    assert named in said


def test_a_server_that_is_off_keeps_its_songs_and_its_undo(desk: Desk) -> None:
    second = desk.additions[1]
    desk.programs.previews[second] = {"status": "unavailable", "message": "No answer."}
    said = desk.undo(5)
    [spec] = desk.asked
    assert [row.track for row in spec.rows] == ["Road Songs (Plex)", "Car.m3u8 (Playlist file)"]
    [problem] = spec.problems
    assert problem == f"Rain (Jellyfin): {words.ADDED_LATER()}"
    assert "1 song is out of Road Songs (Plex) again." in said
    assert desk.row.entry.undo_operation_id == second

    # The server is back: the row has its Undo still.
    del desk.programs.previews[second]
    assert "1 song is out of Rain (Jellyfin) again." in desk.undo(7)
    assert desk.row.entry.outcome == "undone"


def test_nothing_is_asked_when_no_playlist_can_give_anything_back(desk: Desk) -> None:
    for addition in desk.additions:
        desk.programs.previews[addition] = {"status": "unavailable", "message": "No answer."}
    said = desk.undo(3)
    assert not desk.asked and said.count(words.ADDED_LATER()) == 3
    [warning] = desk.warnings
    assert words.ADDED_LATER() in warning
    assert desk.row.findChild(QPushButton, "activityUndoButton").isEnabled()


def test_a_playlist_that_was_undone_elsewhere_says_so(desk: Desk) -> None:
    for addition in desk.additions:
        desk.programs.previews[addition] = {"status": "undone", "message": words.ADD_UNDONE()}
    assert words.ADD_UNDONE() in desk.undo(3)
    assert not desk.asked and desk.warnings


def test_no_answer_to_the_question_changes_nothing(desk: Desk) -> None:
    desk.yes = False
    assert desk.undo(3) == msg.ACTIVITY_UNDO_CANCELLED()
    assert len(desk.asked) == 1 and len(desk.programs.runs) == 3
    assert desk.row.findChild(QPushButton, "activityUndoButton").isEnabled()


def test_a_playlist_that_changed_after_the_question_stays_open(desk: Desk) -> None:
    third = desk.additions[2]
    changed = words.ADD_UNDO_CHANGED()
    desk.programs.answers[third] = {"status": "changed", "message": changed}
    assert f"Car.m3u8 (Playlist file): {changed}" in desk.undo(6)
    assert desk.row.entry.undo_operation_id == third


def test_the_details_undo_one_playlist_of_the_click(desk: Desk, qtbot: Any) -> None:
    desk.row.expand_button.click()
    qtbot.waitUntil(
        lambda: len(desk.row.findChildren(QPushButton, "activityUndoItemButton")) == 3,
        timeout=30_000,
    )
    buttons = desk.row.findChildren(QPushButton, "activityUndoItemButton")
    assert {button.text() for button in buttons} == {words.ADDED_UNDO_LIST()}
    assert "Rain 02.mp3" in [
        label.text().split(" — ")[0] for label in desk.row.findChildren(QLabel, "activityTrack")
    ]
    buttons[1].click()
    desk.wait(2)
    second = desk.additions[1]
    assert desk.programs.runs == [(ADDITION_PREVIEW, second), (ADDITION_UNDO, second)]
    [spec] = desk.asked
    assert [row.track for row in spec.rows] == ["Rain (Jellyfin)"] and not spec.problems
    assert [part.operation_id for part in desk.row.entry.undo_parts] == [
        desk.additions[0],
        desk.additions[2],
    ]
