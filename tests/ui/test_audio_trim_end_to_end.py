"""Trim song starts and ends with the real service: look, choose, trim, Undo, look again."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError
from tests import trim_songs
from tests.unit.audio import trim_fixtures
from tests.unit.automation.audio_trim_support import fingerprints, open_library, record

from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.edge_audio import read_whole
from beatneat.automation import media_repairs
from beatneat.automation.recovery_transaction import Swap
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.domain.audio_trim import TrimRequest
from beatneat.ui.audio_trim_page import AudioTrimPage
from beatneat.ui.audio_trim_work import FINDINGS
from beatneat.ui.write_confirmation import WriteConfirmationSpec

RATE = trim_songs.RATE
BEFORE, MUSIC, AFTER, PAUSE = 4.0, 9.0, 6.0, 0.5
# This one starts with its music, as a recording without a length header does.
NO_HEADER = "2 Without a header.mp3"

__all__ = ["fingerprints"]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    """Four invented songs: silence before three of them, and after all four."""

    trim_songs.ffmpeg()
    folder = tmp_path / "Music" / "Invented"
    folder.mkdir(parents=True)
    mp3 = ("-c:a", "libmp3lame", "-b:a", "160k")
    kinds: dict[str, tuple[str, ...]] = {
        "1 With a LAME header.mp3": mp3,
        NO_HEADER: (*mp3, "-write_xing", "0"),
        "3 Lossless.flac": (),
        "4 Plain.wav": (),
    }
    for number, (name, arguments) in enumerate(kinds.items(), start=1):
        path = trim_songs.write_song(
            folder / name,
            trim_songs.joined(
                trim_songs.silence(0 if name == NO_HEADER else BEFORE),
                trim_songs.song(60 + number, MUSIC),
                trim_songs.silence(AFTER),
            ),
            *arguments,
        )
        if number == 1:
            path.write_bytes(trim_fixtures.with_lame_tag(path.read_bytes()))
    opened = open_library(tmp_path)
    yield opened
    opened.close()


def _bytes(folder: Path) -> dict[str, str]:
    """Every file of the folder by its content: nothing may be left beside the songs either."""

    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir()}


def test_look_choose_trim_undo_and_look_again(
    service: AutomationService, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[WriteConfirmationSpec] = []

    def confirm(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return True

    page = AudioTrimPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.resize(1200, 900)
    page.show()
    page.open_selection((), UserSettings(ffmpeg_executable=trim_songs.ffmpeg()), selection_count=0)

    def settle() -> None:
        qtbot.waitUntil(
            lambda: (
                not (page._working() or page._work.busy or page._reader.busy or page._sound.busy)
            ),
            timeout=120_000,
        )

    def look() -> dict[str, TrimRequest]:
        settle()
        page.find_button.click()
        qtbot.waitUntil(lambda: page.run_controls.isVisible() or "read" in page.status.text())
        settle()
        return {
            Path(item["path"]).name: TrimRequest.from_document(item["request"])
            for item in page._rows.items
        }

    def trim() -> None:
        page.songs.selectAll()
        assert page.trim_button.text() == "Trim 4 selected…"
        page.trim_button.click()
        qtbot.waitUntil(lambda: "trimmed." in page.status.text(), timeout=120_000)
        settle()
        assert page.status.text() == "4 songs trimmed.", asked[-1].problems

    folder = tmp_path / "Music" / "Invented"
    originals = _bytes(folder)
    found = look()
    assert page.status.text() == "4 files read, 4 songs to look at."
    assert sorted(found) == sorted(originals)
    for name, request in found.items():
        kept = MUSIC + PAUSE + (PAUSE if name != NO_HEADER else 0)
        assert request.kept_samples / RATE == pytest.approx(kept, abs=0.06), name
        assert request.start_reason == ("silence" if name != NO_HEADER else None)
        assert request.end_reason == "silence"

    trim()
    assert (asked[0].title, asked[0].problems) == ("Trim 4 songs?", ())
    assert page.songs.model().rowCount() == 0
    for name, request in found.items():
        path = folder / name
        heard = read_whole(path, ffmpeg=trim_songs.ffmpeg())
        assert (heard.state, heard.total_samples) == ("read", request.kept_samples), name
        # The Library knows the new file, so the list can say that it was trimmed.
        row = record(service, path)
        assert row.duration_seconds == pytest.approx(request.kept_samples / RATE, abs=0.1)
    page.shown.setCurrentIndex(page.shown.findData("trimmed"))
    settle()
    assert page.songs.model().rowCount() == 4
    page.shown.setCurrentIndex(0)
    settle()
    assert look() == {}

    page.undo_button.click()
    qtbot.waitUntil(lambda: "back." in page.status.text(), timeout=120_000)
    settle()
    assert page.status.text() == "4 songs have their original files back."
    assert _bytes(folder) == originals
    # The proposals are back, and another look finds the same cuts.
    assert page.songs.model().rowCount() == 4
    again = look()
    assert {name: (one.keep_from, one.keep_to) for name, one in again.items()} == {
        name: (one.keep_from, one.keep_to) for name, one in found.items()
    }
    # A confirmation was good for that one trim: this one has a preview of its own.
    trim()
    assert len([spec for spec in asked if spec.title == "Trim 4 songs?"]) == 2
    assert not page.stopped.isVisible()

    # The program was killed in that trim: the next visit says what it did.
    real = service.list_operation_runs

    def killed(*, operation: str, limit: int) -> dict[str, Any]:
        (run,) = real(operation=operation, limit=limit)["runs"]
        return {"runs": [{**run, "status": "interrupted"}] if "execute" in operation else []}

    monkeypatch.setattr(service, "list_operation_runs", killed)
    page = AudioTrimPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.show()
    page.open_selection((), UserSettings(), selection_count=0)
    settle()
    assert page.stopped_text.text() == (
        "The last trim was stopped before it was finished. 4 songs were trimmed, and no other was "
        "changed. Undo is in Activity."
    )
    assert page.activity_button.isVisible()


# -- when something changes or fails in the middle -------------------------------------------------

ONE, TWO, THREE = "1 One.flac", "2 Two.flac", "3 Three.wav"
NAMES = (ONE, TWO, THREE)


class _Desk:
    """Three invented songs with silence at both ends, all three listed and chosen."""

    def __init__(self, root: Path, qtbot: Any) -> None:
        trim_songs.ffmpeg()
        self.root, self.qtbot = root, qtbot
        self.folder = root / "Music" / "Invented"
        self.folder.mkdir(parents=True)
        for number, name in enumerate(NAMES):
            sound = (trim_songs.silence(4), trim_songs.song(60 + number, 9), trim_songs.silence(6))
            trim_songs.write_song(self.folder / name, trim_songs.joined(*sound))
        self.service = open_library(root)
        self.originals = _bytes(self.folder)
        # What happens while the confirmation is open.
        self.meanwhile: Callable[[], Any] = lambda: None
        self.pages: list[AudioTrimPage] = []
        self.service.invoke("audio.trim.find")

    def open(self) -> AudioTrimPage:
        """The page as a person finds it on a visit."""

        def confirm(_parent: Any, _spec: WriteConfirmationSpec) -> bool:
            self.meanwhile()
            return True

        page = AudioTrimPage(lambda: self.service, confirm=confirm)
        self.pages.append(page)
        self.qtbot.addWidget(page)
        page.resize(1200, 900)
        page.show()
        settings = UserSettings(ffmpeg_executable=trim_songs.ffmpeg())
        page.open_selection((), settings, selection_count=0)
        self.settle(page)
        return page

    def settle(self, page: AudioTrimPage) -> None:
        self.qtbot.waitUntil(
            lambda: (
                not (page._working() or page._work.busy or page._reader.busy or page._sound.busy)
            ),
            timeout=120_000,
        )

    def trim(self) -> AudioTrimPage:
        page = self.open()
        page.songs.selectAll()
        assert page.trim_button.text() == "Trim 3 selected…"
        page.trim_button.click()
        self.qtbot.waitUntil(lambda: not page._work.busy or page._trimming, timeout=120_000)
        self.settle(page)
        return page

    def changed(self) -> list[str]:
        """The songs that are not as they were, or not there."""

        now = _bytes(self.folder) if self.folder.is_dir() else {}
        return [name for name in NAMES if now.get(name) != self.originals[name]]

    def original_of(self, name: str) -> Path:
        """Where the backup folder has the song's original."""

        (found,) = (self.root / "backups").rglob(name)
        assert hashlib.sha256(found.read_bytes()).hexdigest() == self.originals[name]
        return found

    def next_start(self) -> None:
        recover_media_transactions(self.service.session_factory)

    def row(self) -> Any:
        """The one row that Activity has for the trim."""

        feed = read_activity(self.service.session_factory, activity_filter="tools")
        (row,) = (row for row in feed.entries if row.journal == "lossless_audio_repair")
        return row

    def activity(self) -> list[str]:
        """What Activity says about the songs that are not simply trimmed or undone."""

        detail = read_activity_detail(self.service.session_factory, self.row())
        return [f"{track.title} · {track.detail}" for track in detail.tracks]


@pytest.fixture
def desk(tmp_path: Path, qtbot: Any) -> Iterator[_Desk]:
    opened = _Desk(tmp_path, qtbot)
    yield opened
    for page in opened.pages:
        page.shutdown()
    opened.service.close()


def _deleted(desk: _Desk) -> None:
    (desk.folder / TWO).unlink()


def _renamed(desk: _Desk) -> None:
    (desk.folder / TWO).rename(desk.folder / "2 Renamed.flac")


def _touched(desk: _Desk) -> None:
    os.utime(desk.folder / TWO, (1_700_000_000, 1_700_000_000))


def _replaced_by_a_folder(desk: _Desk) -> None:
    (desk.folder / TWO).unlink()
    (desk.folder / TWO).mkdir()


def _all_changed(desk: _Desk) -> None:
    for name in NAMES:
        with (desk.folder / name).open("ab") as stream:
            stream.write(b"\0" * 10)


def _no_backup_folder(desk: _Desk) -> None:
    desk.service.update_settings({"backup_directory": None})


_CHANGED = "The file changed since the cut was planned. Look for the cut again."
_GONE = "The file is not at its place now. Scan its folder, then look for the cut again."


@pytest.mark.parametrize(
    ("meanwhile", "words"),
    [
        (_deleted, f"{TWO}: {_GONE}"),
        (_renamed, f"{TWO}: {_GONE}"),
        (_touched, f"{TWO}: {_CHANGED}"),
        (_replaced_by_a_folder, f"{TWO}: {_GONE}"),
        (_all_changed, f"3 songs can't be trimmed now, for example {ONE}: {_CHANGED}"),
        (_no_backup_folder, "Choose a backup folder in Settings first."),
    ],
)
def test_what_changed_while_the_question_was_open_is_named(
    desk: _Desk, meanwhile: Callable[[_Desk], None], words: str
) -> None:
    desk.meanwhile = lambda: meanwhile(desk)
    page = desk.trim()
    run = desk.service.list_operation_runs(operation="audio.trim.execute", limit=1)["runs"][0]
    assert run["status"] == "refused"
    assert page.status.text() == f"Nothing was trimmed. {words}"
    assert desk.service.lossless_repairs_journal()["entries"] == []
    assert not page.stopped.isVisible() and not page.undo_button.isVisible()
    assert page.trim_button.isEnabled()


def _fails_at(patch: pytest.MonkeyPatch, event: str, song: str, error: BaseException) -> None:
    """The journal fails at this step of this song."""

    real = RepairJournal.append

    def append(self: RepairJournal, step: NewJournalEvent, **options: Any) -> Any:
        if step.event_type == event and Path(step.scope).name == song:
            raise error
        return real(self, step, **options)

    patch.setattr(RepairJournal, "append", append)


_LOCKED = OperationalError("INSERT", {}, Exception("database is locked"))


@pytest.mark.parametrize("trimmed", [0, 2])
def test_an_error_in_the_middle_says_what_was_trimmed(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch, trimmed: int
) -> None:
    _fails_at(monkeypatch, "STARTED", NAMES[trimmed], _LOCKED)
    page = desk.trim()
    assert desk.changed() == list(NAMES[:trimmed])
    if not trimmed:
        assert page.status.text() == "Nothing was trimmed. Database is locked."
        assert not page.stopped.isVisible()
        return
    assert page.status.text() == "The trim stopped. Database is locked."
    assert page.stopped_text.text() == (
        "2 songs were trimmed, and no other was changed. Undo is in Activity."
    )
    assert page.stopped.isVisible() and page.activity_button.isVisible()


@pytest.mark.parametrize("settled", ["by Undo", "by the next start"])
def test_a_trim_that_could_not_be_recorded_is_open_until_it_is_settled(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch, settled: str
) -> None:
    """The new file is in its place, and the database fails right then."""

    with monkeypatch.context() as patched:
        _fails_at(patched, "REPAIRED", TWO, _LOCKED)
        page = desk.trim()
    assert page.status.text() == "2 songs trimmed. 1 song is not finished yet."
    (said,) = desk.activity()
    assert said.startswith(f"{TWO} · Not finished.")
    assert page.stopped_text.text() == said == desk.open().stopped_text.text()
    assert page.stopped.isVisible() and page.activity_button.isVisible()

    if settled == "by the next start":
        desk.next_start()
        assert desk.changed() == list(NAMES) and desk.activity() == []
        assert not desk.open().stopped.isVisible()
    page.undo_button.click()
    desk.qtbot.waitUntil(lambda: "back." in page.status.text(), timeout=120_000)
    desk.settle(page)
    assert page.status.text() == "3 songs have their original files back."
    assert desk.changed() == [] and desk.activity() == []
    assert not page.stopped.isVisible()


def test_activity_undoes_one_song_of_the_trim_or_all(desk: _Desk) -> None:
    page = desk.trim()
    assert page.status.text() == "3 songs trimmed."
    row = desk.row()
    assert (row.title, row.count) == ("Trimmed 3 songs", 3)
    detail = read_activity_detail(desk.service.session_factory, row)
    assert [item.title for item in detail.undo_items] == list(NAMES)

    one = detail.undo_items[1]
    desk.service.invoke(one.undo_operation, {"repair_ids": [one.operation_id]})
    assert desk.changed() == [ONE, THREE]
    assert desk.row().title == "Trimmed 2 of 3 songs · 1 undone"
    page.hide()
    page.show()
    desk.settle(page)
    assert page.status.text() == "1 song has its original file back. 2 songs are still trimmed."
    assert page.undo_button.isVisible()
    # The song can be trimmed again.
    assert [Path(item["path"]).name for item in page._rows.items] == [TWO]

    row = desk.row()
    desk.service.invoke(row.undo_operation, {"run_id": row.undo_operation_id})
    assert desk.changed() == [] and desk.row().title == "Undid the trim of 3 songs"
    page.hide()
    page.show()
    desk.settle(page)
    assert page.status.text() == "3 songs have their original files back."
    assert not page.undo_button.isVisible() and len(page._rows.items) == 3


class _Killed(BaseException):
    """The program ends here, as a kill or a power cut ends it."""


def test_a_song_that_stopped_off_its_place_is_named_until_it_is_back(
    desk: _Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killed between moving the original away and placing the new file. At the next start the
    folder is away too."""

    real = media_repairs.take_off

    def take_off(swap: Swap) -> None:
        real(swap)
        if swap.place.name == TWO:
            raise _Killed

    requests = [item["request"] for item in desk.service.invoke(FINDINGS)["items"]]
    confirmation = desk.service.invoke("audio.trim.preview", {"requests": requests})
    with monkeypatch.context() as patched, suppress(_Killed):
        patched.setattr(media_repairs, "take_off", take_off)
        desk.service.execute_audio_trim(requests, confirmation_id=confirmation["confirmation_id"])
    assert desk.changed() == [ONE, TWO]
    (said,) = desk.activity()
    assert said.startswith(f"{TWO} · Not finished.") and desk.open().stopped_text.text() == said

    # A scan and a look now see neither the hidden original nor the hidden new file beside it.
    hidden = [path.name for path in desk.folder.iterdir() if path.name.startswith(".")]
    assert len(hidden) == 2
    desk.service.scan(roots=[desk.root / "Music"])
    result = desk.service.invoke("audio.trim.find")
    assert (result["scope_count"], result["problems"]) == (2, [])
    assert [Path(item["path"]).name for item in desk.service.invoke(FINDINGS)["items"]] == [THREE]

    away = desk.root / "Away"
    desk.folder.rename(away)
    desk.next_start()
    (said,) = desk.activity()
    assert str(desk.original_of(TWO)) in said and f"The folder {desk.folder} is not there." in said
    page = desk.open()
    assert page.stopped.isVisible() and page.activity_button.isVisible()
    assert page.stopped_text.text() == said

    away.rename(desk.folder)
    desk.next_start()
    assert desk.changed() == [ONE]
    assert desk.activity() == [
        f"{TWO} · The trim stopped before it was finished. The original is back at its place."
    ]
    assert not desk.open().stopped.isVisible()
    assert _bytes(desk.folder).keys() == set(NAMES)
    # The Library has the song again, and so has the next look.
    result = desk.service.invoke("audio.trim.find")
    assert (result["scope_count"], result["problems"]) == (3, [])
    names = {Path(item["path"]).name for item in desk.service.invoke(FINDINGS)["items"]}
    assert names == {TWO, THREE}
