"""0.9.9: the unreadable files' Replace from backup, and Activity's Undo, on a slow automation
server: each is a run with progress and Cancel, never one request the window gives up on."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.slow_server import SlowServer, hold_writing
from tests.ui.test_v0910_activity_trim_run import RUN, RUN_UNDO, _entry, _Seen

from beatneat.automation.desktop_server import DesktopServerDisconnected
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import unreadable_files_dialog as unreadable
from beatneat.ui.main_window import MainWindow

COMPARE, REPLACE = "audio.replace_from_backup.preview", "audio.replace_from_backup.execute"
ONE_FILE = (
    "audio.lossless_repairs.undo",
    "audio.repair.undo",
    "plex.nfo.undo",
    "media_servers.kodi.album_covers.undo",
)
SONGS = [f"M:/Album/{number} Song.flac" for number in range(3)]


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Iterator[MainWindow]:
    engine = create_database(tmp_path / "library.sqlite3")
    opened = MainWindow(create_session_factory(engine))
    qtbot.addWidget(opened)
    opened.show()
    yield opened
    opened.close()
    engine.dispose()


@pytest.fixture
def read_again(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the window's lists were told after a write."""

    told: list[str] = []
    monkeypatch.setattr(window.tools_wiring, "after_tool_write", told.append)
    return told


# -- the unreadable files ----------------------------------------------------------------------


class _Here:
    """The window's own service: it reads the list; the comparison and the write are not its."""

    def list_unreadable_files(self, **_options: Any) -> dict[str, Any]:
        items = [
            {"path": path, "backup": {"status": "backup_better", "replace": True}} for path in SONGS
        ]
        return {"count": len(items), "items": items}

    def preview_backup_replacement(
        self, paths: list[Path], *, is_cancelled: Any = None, progress: Any = None
    ) -> Any:
        raise AssertionError("The server holds writing.")

    def execute_backup_replacement(
        self,
        paths: list[Path],
        *,
        confirmation_id: str,
        is_cancelled: Any = None,
        progress: Any = None,
    ) -> Any:
        raise AssertionError("The server holds writing.")


def _replaced(done: int) -> dict[str, Any]:
    return {
        "repaired_count": done,
        "failed_count": 0,
        "results": [
            {"path": path, "state": "REPAIRED", "repair_id": f"{number:032x}"}
            for number, path in enumerate(SONGS[:done])
        ],
    }


def _compared(done: int) -> dict[str, Any]:
    ready = [{"path": path, "status": "ready", "message": "Better."} for path in SONGS[:done]]
    return {"items": ready, "confirmation_id": "c" * 64 if done == len(SONGS) else None}


class _Dialog:
    def __init__(self, qtbot: Any, window: MainWindow, patch: pytest.MonkeyPatch) -> None:
        self.server = SlowServer({COMPARE: _compared, REPLACE: _replaced})
        self.asked: list[Any] = []
        self.cancels: list[str] = []
        self.told: list[tuple[str, str]] = []
        hold_writing(window, patch, self.server)
        patch.setattr(window, "_create_ui_automation_service", _Here)
        patch.setattr(
            unreadable, "confirm_write", lambda _parent, spec, **_o: self.asked.append(spec) or True
        )
        patch.setattr(
            unreadable,
            "confirm_cancel",
            lambda _parent, name, **_o: self.cancels.append(name) or True,
        )
        patch.setattr(
            window.shell, "announce", lambda title, text="", **_o: self.told.append((title, text))
        )
        self.dialog = unreadable.UnreadableFilesDialog(window)
        qtbot.addWidget(self.dialog)
        self.dialog.show()
        self.dialog.refresh()
        qtbot.waitUntil(lambda: self.dialog.table.rowCount() == 3 and not self.dialog.busy)
        self.dialog.table.selectAll()
        self.wait = lambda: qtbot.waitUntil(lambda: not self.dialog.busy)
        self.until = qtbot.waitUntil

    def compare(self) -> None:
        self.dialog.replace_button.click()
        self.until(self.server.holding.is_set)

    def replace(self) -> None:
        self.compare()
        self.server.go_on.set()
        self.until(lambda: bool(self.asked))
        self.until(lambda: len(self.server.runs) == 2 and self.server.holding.is_set())


def test_a_long_comparison_counts_and_can_be_cancelled(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    seen = _Dialog(qtbot, window, monkeypatch)
    seen.compare()
    assert seen.server.runs == [(COMPARE, {"paths": [str(Path(path)) for path in SONGS]})]
    qtbot.waitUntil(lambda: "1 of 3" in seen.dialog.status.text())
    button = seen.dialog.cancel_button
    assert button.isVisible() and button.text() == "Cancel"
    assert button.toolTip() == "Ends the comparison. Nothing is written."
    button.click()
    seen.wait()
    assert seen.server.asked == ["cancel"] and seen.server.calls == []
    assert seen.cancels == [] and seen.asked == [] and read_again == []
    assert seen.dialog.status.text() == "Replacement cancelled · nothing changed"
    assert not button.isVisible() and seen.dialog.replace_button.isEnabled()


def test_a_long_replacement_is_cancelled_after_the_question(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    seen = _Dialog(qtbot, window, monkeypatch)
    seen.replace()
    button = seen.dialog.cancel_button
    assert button.isVisible() and button.text() == "Cancel…"
    button.click()
    seen.until(lambda: bool(seen.told))
    seen.wait()
    assert seen.cancels == ["Replacing from backup"] and seen.server.asked == ["cancel"]
    assert [name for name, _arguments in seen.server.runs] == [COMPARE, REPLACE]
    assert seen.server.calls == [] and read_again == ["decode_verify"]


def test_a_server_that_stops_answering_is_not_a_failed_replacement(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    seen = _Dialog(qtbot, window, monkeypatch)
    seen.replace()
    seen.server.lost.set()
    qtbot.waitUntil(lambda: "stopped answering" in seen.dialog.status.text())
    seen.wait()
    text = seen.dialog.status.text()
    assert "Look in Activity before you try again." in text and "changed" not in text
    assert read_again == ["decode_verify"] and seen.told == []


@pytest.mark.parametrize("writing", [False, True])
def test_closing_the_window_cancels_a_comparison_and_pauses_a_replacement(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, writing: bool
) -> None:
    seen = _Dialog(qtbot, window, monkeypatch)
    seen.replace() if writing else seen.compare()
    seen.dialog.shutdown()
    qtbot.waitUntil(lambda: bool(seen.server.asked))
    assert seen.server.asked == ["pause" if writing else "cancel"]


# -- Activity's Undo ---------------------------------------------------------------------------


def _undo(
    qtbot: Any, window: MainWindow, patch: pytest.MonkeyPatch, server: SlowServer, **facts: Any
) -> _Seen:
    seen = _Seen(window, patch)
    hold_writing(window, patch, server)
    window.activity_controller.undo(_entry(**facts))
    qtbot.waitUntil(server.holding.is_set)
    return seen


def _back(done: int) -> dict[str, Any]:
    return {"results": [{"state": "UNDONE"}] * done, "undone_count": done}


@pytest.mark.parametrize("operation", ONE_FILE)
def test_the_undo_of_one_file_is_a_run_that_can_be_cancelled_while_it_waits(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    read_again: list[str],
    operation: str,
) -> None:
    server = SlowServer({}, items=1, hold=0)
    seen = _undo(qtbot, window, monkeypatch, server, count=1, undo_operation=operation)
    controller = window.activity_controller
    assert [name for name, _arguments in server.runs] == [operation] and server.calls == []
    job = controller.undo_job
    assert job.can_cancel() and not job.can_pause()
    assert "while the Undo waits" in job.controls.cancel_tooltip()
    qtbot.waitUntil(lambda: "of 1 file" in window.activity_workspace.status_label.text())
    assert job.cancel()
    qtbot.waitUntil(lambda: not controller.busy)
    assert server.asked == ["cancel"] and len(seen.asked) == 1
    assert "nothing changed" in window.activity_workspace.status_label.text()
    assert seen.warned == [] and seen.told == [] and read_again == []
    assert job.state == "idle" and job.cancellation is None and not job.controls.stop


def test_a_cancelled_undo_of_a_trim_says_how_many_songs_are_back(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    server = SlowServer({RUN_UNDO: _back})
    seen = _undo(qtbot, window, monkeypatch, server)
    controller = window.activity_controller
    assert server.runs == [(RUN_UNDO, {"run_id": RUN})] and server.calls == []
    assert controller.undo_job.controls.writes_files
    qtbot.waitUntil(lambda: "1 of 3" in window.activity_workspace.status_label.text())
    assert controller.undo_job.cancel()
    qtbot.waitUntil(lambda: not controller.busy)
    assert server.asked == ["cancel"]
    text = window.activity_workspace.status_label.text()
    assert (
        "1 song has its original file back." in text and "Choose Undo again for the rest." in text
    )
    assert seen.told == [] and seen.warned == [] and read_again == ["lossless_audio_repair"]


def test_a_long_undo_of_a_trim_ends_as_before(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    server = SlowServer({RUN_UNDO: _back})
    seen = _undo(qtbot, window, monkeypatch, server)
    server.go_on.set()
    qtbot.waitUntil(lambda: bool(seen.told))
    assert seen.told == [("Undone: Trimmed 3 songs", "3 songs have their original files back.")]
    assert window.activity_controller.undo_job.state == "idle"


@pytest.mark.parametrize("operation", [RUN_UNDO, "audio.repair.undo"])
def test_an_undo_whose_server_is_lost_says_so(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    read_again: list[str],
    operation: str,
) -> None:
    server = SlowServer({})
    seen = _undo(qtbot, window, monkeypatch, server, undo_operation=operation)
    server.lost.set()
    qtbot.waitUntil(lambda: bool(seen.warned))
    ((title, text),) = seen.warned
    assert title == "Undo did not finish"
    assert text == (
        "The background server stopped answering during the Undo. Some files may be back. "
        "Look in Activity before you try again."
    )
    assert "nothing more was changed" not in window.activity_workspace.status_label.text()
    assert read_again == ["lossless_audio_repair"]


def test_a_cancelled_picture_check_asks_nothing(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    check = "media_servers.kodi.album_covers.group.undo.preview"
    server = SlowServer({check: {"items": [], "count": 0, "total": 3}})
    seen = _undo(
        qtbot, window, monkeypatch, server, undo_operation=check, source="album_cover_group"
    )
    assert window.activity_controller.undo_job.cancel()
    qtbot.waitUntil(lambda: not window.activity_controller.busy)
    assert [name for name, _arguments in server.runs] == [check] and server.asked == ["cancel"]
    assert seen.asked == [] and seen.warned == [] and read_again == []
    assert "nothing changed" in window.activity_workspace.status_label.text()


def test_the_pictures_of_an_album_can_be_cancelled_on_the_server(
    qtbot: Any, window: MainWindow, monkeypatch: pytest.MonkeyPatch, read_again: list[str]
) -> None:
    check, undo = (
        f"media_servers.kodi.album_covers.group.undo.{step}" for step in ("preview", "execute")
    )
    entry = _entry(undo_operation=check, source="album_cover_group")
    items = [
        {"operation_id": operation, "album": "Album", "target": track.path}
        for operation, track in zip(entry.operation_ids, entry.tracks, strict=True)
    ][::-1]  # the newest picture first
    group = {"group_id": RUN, "total": 3}
    server = SlowServer(
        {
            check: {**group, "items": items, "skipped": [], "count": 3, "status": "ready"}
            | {"confirmation_id": "matching"},
            undo: lambda done: {
                **group,
                "operation_ids": [item["operation_id"] for item in items[:done]],
                "done_count": done,
                "problems": [],
                "status": "stopped" if done < 3 else "undone",
            },
        }
    )
    seen = _undo(
        qtbot, window, monkeypatch, server, undo_operation=check, source="album_cover_group"
    )
    server.go_on.set()
    qtbot.waitUntil(lambda: len(server.runs) == 2 and server.holding.is_set())
    job = window.activity_controller.undo_job
    assert job.label == "Undoing album pictures" and job.can_cancel() and not job.can_pause()
    assert job.cancel()
    qtbot.waitUntil(lambda: bool(seen.told))
    assert [name for name, _arguments in server.runs] == [check, undo]
    assert server.calls == [] and server.asked == ["cancel"] and len(seen.asked) == 1
    ((_title, text),) = seen.told
    assert text.startswith("Undid 1 of 3 pictures.") and read_again == ["album_cover_file"]


@pytest.mark.parametrize("lost", [False, True])
def test_the_check_of_a_renamed_album_is_a_run_too(
    qtbot: Any,
    window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    read_again: list[str],
    lost: bool,
) -> None:
    server = SlowServer({}, items=1, hold=0)
    seen = _undo(
        qtbot,
        window,
        monkeypatch,
        server,
        operation_ids=(RUN,),
        journal="filename",
        source="whole_rename",
        undo_operation="library.rename.undo",
    )
    controller = window.activity_controller
    if lost:
        server.lost.set()
    else:
        assert controller.undo_job.cancel()
    qtbot.waitUntil(lambda: not controller.busy)
    text = window.activity_workspace.status_label.text()
    if lost:
        assert text == "The background server stopped answering. Nothing was changed."
        assert [words for _title, words in seen.warned] == [text]
    else:
        assert text == "Undo cancelled · nothing changed" and seen.warned == []
    assert [name for name, _arguments in server.runs] == ["library.rename.undo.preview"]
    assert server.calls == [] and seen.asked == [] and read_again == []


def test_the_slow_server_is_one_a_single_request_gives_up_on() -> None:
    with pytest.raises(DesktopServerDisconnected):
        SlowServer({}).call(COMPARE, {})
