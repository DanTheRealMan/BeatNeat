"""0.9.10: the Undo of a leveling that stopped in the middle, from its page and from Activity.

The real service writes a synthetic song. Its drive refuses the new file and the old one, so the
write ends in ``RECOVERY_REQUIRED`` with the song away. Undo then puts the original back, and that
is a success wherever it was asked for, although the journal calls the write ``FAILED``.
"""

from __future__ import annotations

import errno
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from tests.ui.measuring_pages import settle
from tests.unit.application.test_v099_conversion_drive_away import _fail
from tests.unit.automation.test_audio_leveling_operations import _leveling_track

from beatneat.application.activity_feed import (
    ActivityEntry,
    read_activity,
    read_activity_detail,
)
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import normalize_path
from beatneat.ui import activity_wiring
from beatneat.ui import review_messages as msg
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.main_window import MainWindow

_THEIRS = b"a file of somebody else"


class _Song:
    """A song whose leveling, on its page, stopped with neither file at its place."""

    def __init__(self, qtbot: Any, service: AutomationService, path: Path) -> None:
        self.qtbot, self.service, self.path = qtbot, service, path
        self.original = path.read_bytes()
        self.page = LevelingWorkbench(lambda: service, confirm=lambda *_: True)
        qtbot.addWidget(self.page)
        self.page.show()
        self.page.open_selection([path], UserSettings(), selection_count=1)
        settle(qtbot, self.page, lambda: self.page._counted is not None)
        self.page.summary.check_button.click()
        settle(qtbot, self.page, lambda: self.page.stage == "review")

    def stop_in_the_middle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with monkeypatch.context() as scoped:
            failed = _fail(
                scoped,
                "_publish_without_replace",
                lambda path: path.parent == self.path.parent,
                errno.EIO,
            )
            self.page.bar.apply_button.click()
            settle(
                self.qtbot,
                self.page,
                lambda: self.page.stage == "review" and bool(self.page.doubts),
            )
        assert failed and self.state == "RECOVERY_REQUIRED" and not self.path.exists()

    def entry(self) -> JournalEntry:
        journal = FormatConversionTransactions(self.service.session_factory).journal
        (entry,) = journal.scope_entries([str(self.path)])
        return entry

    @property
    def state(self) -> str:
        return self.entry().state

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
        (entry,) = [entry for entry in found if entry.source == "audio_leveling"]
        return entry


@pytest.fixture
def song(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Song]:
    paths, source = _leveling_track(tmp_path)
    with closing(AutomationService.open(cast(Any, paths))) as service:
        service.scan(roots=[source.parent])
        found = _Song(qtbot, service, source)
        found.stop_in_the_middle(monkeypatch)
        yield found
        found.page.shutdown()


def _backup(song: _Song) -> str:
    return str(song.entry().started["backup"])


def test_the_page_names_the_song_and_its_undo_puts_it_back(qtbot: Any, song: _Song) -> None:
    page = song.page
    said = page.outcome.message_label.text()
    assert said.startswith(f"1 in doubt: {song.path.name}. ") and _backup(song) in said
    assert page.outcome.tone == "danger" and not page.changes

    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and not page.doubts)

    assert page.outcome.message_label.text() == msg.TOOL_MEASURE_RESTORED(n=1)
    assert song.state == "FAILED" and song.is_back()
    assert not page.bar.undo_button.isVisible()


def test_an_undo_that_finds_another_file_there_leaves_it_and_ends(qtbot: Any, song: _Song) -> None:
    """The file of another program is the song now. The original waits in the recovery folder, and
    nothing of BeatNeat stays in the music folder."""

    song.path.write_bytes(_THEIRS)
    page = song.page
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and "Restored" in _said(page))
    said = _said(page)
    assert said.startswith("Restored 0 files. 1 file stays as it is: ") and _backup(song) in said
    assert "hidden copy" not in said
    assert page.outcome.tone == "danger" and not page.changes and not page.doubts
    assert not page.bar.undo_button.isVisible()
    assert song.path.read_bytes() == _THEIRS and song.state == "FAILED"
    assert not [path for path in song.path.parent.iterdir() if path.name.startswith(".")]
    assert Path(_backup(song)).read_bytes() == song.original


def _said(page: LevelingWorkbench) -> str:
    return page.outcome.message_label.text()


class _Window:
    """The window with Activity, and what it warns of and tells."""

    def __init__(self, qtbot: Any, song: _Song, patch: pytest.MonkeyPatch) -> None:
        self.main = MainWindow(song.service.session_factory)
        qtbot.addWidget(self.main)
        self.main.show()
        self.qtbot, self.song = qtbot, song
        self.warned: list[str] = []
        self.told: list[str] = []
        service = SimpleNamespace(invoke=song.service.invoke)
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
        assert entry.outcome == "interrupted"
        (item,) = read_activity_detail(self.song.service.session_factory, entry).undo_items
        controller = self.main.activity_controller
        controller.undo_chunk(entry, item)
        self.qtbot.waitUntil(lambda: not controller.busy, timeout=20_000)


@pytest.fixture
def window(qtbot: Any, song: _Song, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    opened = _Window(qtbot, song, monkeypatch)
    yield opened
    opened.main.close()


def test_the_undo_in_activity_puts_the_song_back_and_says_so(window: _Window, song: _Song) -> None:
    window.undo()
    assert song.state == "FAILED" and song.is_back()
    assert window.warned == []
    (told,) = window.told
    # No changed file had come into place, so none went to managed recovery.
    assert told.endswith(f": {msg.ACTIVITY_TRIM_RESTORED(n=1)}")
    assert song.row().outcome != "interrupted"


def test_the_undo_in_activity_says_that_another_file_stays(window: _Window, song: _Song) -> None:
    song.path.write_bytes(_THEIRS)
    window.undo()
    assert window.told == []
    (warned,) = window.warned
    assert _backup(song) in warned
    assert song.path.read_bytes() == _THEIRS and song.row().outcome != "interrupted"
