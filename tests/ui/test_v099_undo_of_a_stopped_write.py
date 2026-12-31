"""0.9.9: the Undo of a leveling or conversion that had stopped in the middle, from Activity.

The real service writes a synthetic song. Its drive refuses the new file and the old one, so the
write ends in ``RECOVERY_REQUIRED`` with the song away. Undo then puts the original back. That is a
success, although the journal calls the write ``FAILED``: Activity said "Undo did not finish".
"""

from __future__ import annotations

import errno
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_v099_conversion_drive_away import _fail
from tests.unit.automation.test_audio_leveling_operations import _leveling_track

from beatneat.application.activity_feed import (
    ActivityEntry,
    read_activity,
    read_activity_detail,
)
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.automation.service import AutomationService
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import normalize_path
from beatneat.ui import activity_wiring
from beatneat.ui import review_messages as msg
from beatneat.ui.main_window import MainWindow

_THEIRS = b"a file of somebody else"


@dataclass
class _Song:
    """A song that one of the two tools writes."""

    service: AutomationService
    path: Path
    tool: str

    def __post_init__(self) -> None:
        self.original = self.path.read_bytes()

    def write(self) -> None:
        invoke = self.service.invoke
        request: dict[str, Any] = {"scope": {"paths": [str(self.path)]}}
        if self.tool == "audio_leveling":
            measured = invoke("library.leveling.measure", {"request": request})
            preview = invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
            name = "library.leveling.execute"
        else:
            request |= {"target": "flac", "location": "replace"}
            preview = invoke("library.convert_formats.preview", {"request": request})
            name = "library.convert_formats.execute"
        assert preview["ready_count"] == 1, preview
        run = invoke(name, {"confirmation_id": preview["confirmation_id"]})
        self.service.get_operation_run(run["run_id"], wait_seconds=30)

    def refuse(self, patch: pytest.MonkeyPatch) -> list[Path]:
        """The drive takes no file at the song's place and beside it."""

        return _fail(
            patch,
            "_publish_without_replace",
            lambda path: path.parent == self.path.parent,
            errno.EIO,
        )

    def entry(self) -> JournalEntry:
        journal = FormatConversionTransactions(self.service.session_factory).journal
        (entry,) = journal.list_recent()
        return entry

    def is_back(self) -> bool:
        """The original is at its place, and the Library knows the file as it is."""

        found = self.path.stat()
        with self.service.session_factory() as session:
            row = (
                session.query(InventoryRecordModel)
                .filter_by(normalized_path=normalize_path(self.path))
                .one()
            )
            known = (row.size_bytes, row.modified_time_ns)
        return self.path.read_bytes() == self.original and known == (
            found.st_size,
            found.st_mtime_ns,
        )

    def row(self) -> ActivityEntry:
        found = read_activity(self.service.session_factory, activity_filter="everything").entries
        (entry,) = [entry for entry in found if entry.source == self.tool]
        return entry


@pytest.fixture(params=["audio_leveling", "format_conversion"])
def song(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[_Song]:
    paths, source = _leveling_track(tmp_path)
    if request.param == "format_conversion":
        source = source.with_name("Synthetic song.wav")
        write_wav(source, info={"INAM": "Synthetic song"})
    with closing(AutomationService.open(cast(Any, paths))) as service:
        service.scan(roots=[source.parent])
        yield _Song(service, source, request.param)


class _Window:
    """The window with Activity, and what it warns of and tells."""

    def __init__(self, qtbot: Any, song: _Song, patch: pytest.MonkeyPatch) -> None:
        self.main = MainWindow(song.service.session_factory)
        qtbot.addWidget(self.main)
        self.main.show()
        self.qtbot, self.song = qtbot, song
        self.warned: list[str] = []
        self.told: list[str] = []
        self.invoke: Callable[..., Any] = song.service.invoke
        service = SimpleNamespace(invoke=lambda *args, **more: self.invoke(*args, **more))
        patch.setattr(self.main, "_create_ui_automation_service", lambda: service)
        patch.setattr(activity_wiring, "confirm_write", lambda *_args, **_options: True)
        patch.setattr(
            self.main,
            "_show_operation_warning",
            lambda title, detail: self.warned.append(f"{title}: {detail}"),
        )
        patch.setattr(
            self.main.shell,
            "announce",
            lambda title, detail="", **_options: self.told.append(f"{title}: {detail}"),
        )

    def undo(self) -> None:
        entry = self.song.row()
        (item,) = read_activity_detail(self.song.service.session_factory, entry).undo_items
        controller = self.main.activity_controller
        controller.undo_chunk(entry, item)
        self.qtbot.waitUntil(lambda: not controller.busy, timeout=20_000)

    def notice(self) -> str:
        return str(self.main.activity_controller.workspace.status_label.text())


@pytest.fixture
def window(qtbot: Any, song: _Song, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    opened = _Window(qtbot, song, monkeypatch)
    yield opened
    opened.main.close()


@pytest.fixture
def stopped(song: _Song, monkeypatch: pytest.MonkeyPatch) -> _Song:
    with monkeypatch.context() as scoped:
        failed = song.refuse(scoped)
        song.write()
    assert failed and song.entry().state == "RECOVERY_REQUIRED" and not song.path.exists()
    assert song.row().outcome == "interrupted"
    return song


def test_an_undo_that_puts_the_song_back_says_so(stopped: _Song, window: _Window) -> None:
    window.undo()
    assert stopped.entry().state == "FAILED" and stopped.is_back()
    assert window.warned == []
    (told,) = window.told
    # No changed file ever got into place, so none "went to managed recovery".
    assert told.endswith(msg.ACTIVITY_TRIM_RESTORED(n=1))
    assert msg.ACTIVITY_TRIM_RESTORED(n=1) in window.notice()
    assert stopped.row().outcome != "interrupted"


def test_another_file_at_the_songs_place_stays_a_warning(stopped: _Song, window: _Window) -> None:
    stopped.path.write_bytes(_THEIRS)
    window.undo()
    assert window.told == []
    (warned,) = window.warned
    assert str(stopped.entry().started["backup"]) in warned
    # Settled: their file stays, and nothing waits any more.
    assert stopped.path.read_bytes() == _THEIRS and stopped.row().outcome == "failed"


def test_an_undo_that_could_not_put_the_song_back_stays_a_warning(
    song: _Song, window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    song.write()
    assert song.entry().state == "COMMITTED"
    with monkeypatch.context() as scoped:
        failed = song.refuse(scoped)
        window.undo()
    assert failed and song.entry().state not in {"UNDONE", "FAILED"}
    assert window.told == [] and len(window.warned) == 1
    assert window.warned[0].startswith(msg.ACTIVITY_NOTICE_INCOMPLETE())

    window.undo()
    assert song.entry().state == "UNDONE" and song.is_back()
    (told,) = window.told
    assert told.endswith(msg.ACTIVITY_NOTICE_ORIGINAL())


def test_an_original_that_was_kept_and_is_gone_now_is_not_called_back(
    song: _Song, window: _Window
) -> None:
    """A conversion that keeps its original puts nothing back. The service then says what it knows,
    and Activity shows exactly that."""

    known = 'It stopped before it was finished. Nothing is at "M:/Music/01 Cinder.wav" now.'
    song.write()
    window.invoke = lambda *_args, **_more: {"state": "FAILED", "message": known}
    window.undo()
    # A conversion's song is not back then: a warning. A leveling never leaves its song's place.
    if song.tool == "format_conversion":
        assert window.told == [] and window.warned == [
            f"{msg.ACTIVITY_NOTICE_INCOMPLETE()}: {known}"
        ]
        return
    (told,) = window.told
    assert window.warned == [] and told.endswith(known)
    assert msg.ACTIVITY_TRIM_RESTORED(n=1) not in told
