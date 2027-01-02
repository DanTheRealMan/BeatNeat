"""0.9.13: the page that splits an album in one file into its songs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from tests.split_album_fixtures import needs_ffmpeg
from tests.unit.automation.test_v0913_split_album_operations import (
    _NAMES,
    Album,
    album,
    one_album,
)

from beatneat.application import split_album_find
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.split_album_calls import EXECUTE, FIND, RunFollower, ServiceCalls
from beatneat.ui.split_album_page import SplitAlbumPage
from beatneat.ui.split_album_words import split_reason, split_undone
from beatneat.ui.write_confirmation import WriteConfirmationSpec

__all__ = ["album", "one_album"]
_TITLE, _FILE = 1, 4


class Seat:
    """The page over a real service, and what it asked."""

    def __init__(self, qtbot: Any, made: Album) -> None:
        self.qtbot, self.album = qtbot, made
        self.asked: list[WriteConfirmationSpec] = []
        self.answer = True
        self.page = SplitAlbumPage(lambda: made.service, confirm=self._confirm)
        qtbot.addWidget(self.page)
        self.wrote: list[bool] = []
        self.page.wrote.connect(lambda: self.wrote.append(True))
        self.page.resize(1100, 900)
        self.page.show()

    def _confirm(self, _parent: QWidget, spec: WriteConfirmationSpec) -> bool:
        self.asked.append(spec)
        return self.answer

    def rest(self, check: Callable[[], bool] = lambda: True) -> None:
        page = self.page
        self.qtbot.waitUntil(
            lambda: (
                not page._follower.busy
                and not page._reader.busy
                and not page._look_timer.isActive()
                and check()
            ),
            timeout=90_000,
        )

    def open(self) -> None:
        self.page.open_file(self.album.path)
        self.rest()

    def texts(self, column: int) -> list[str]:
        table = self.page.editor.table
        items = [table.item(row, column) for row in range(table.rowCount())]
        return [item.text() for item in items if item is not None]

    def said(self) -> str:
        return self.page.outcome.message_label.text()


@pytest.fixture
def seat(qtbot: Any, album: Album) -> Any:
    made = Seat(qtbot, album)
    yield made
    made.page.shutdown()


def test_only_verified_songs_of_this_split_are_not_name_conflicts(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hashlib import sha256
    from types import SimpleNamespace

    from tests.split_album_fixtures import RATE, sheet, write_wav

    from beatneat.automation import split_album_operations as ops
    from beatneat.domain.split_album_requests import SplitAlbumPreviewRequest, SplitAlbumSong

    source = tmp_path / "Album.wav"
    write_wav(source, 12 * RATE)
    source.with_suffix(".cue").write_text(sheet(source.name, (0, 450)), encoding="utf-8")
    service = SimpleNamespace(
        session_factory=None, _settings=ops.UserSettings, paths=SimpleNamespace(cache_dir=None)
    )
    reader = ops.SplitAlbumOperations(service)
    monkeypatch.setattr(reader, "_library_folder", lambda *_: tmp_path)
    monkeypatch.setattr(reader.conversions, "_recovery_root", lambda *_: tmp_path / "Recovery")
    monkeypatch.setattr(reader, "_may_move", lambda *_: (None, None))
    monkeypatch.setattr(reader, "_splits", lambda *_: {ops.normalize_path(source): "run"})
    entries = []
    songs = []
    for n in (1, 2):
        path = tmp_path / f"Song {n}.flac"
        songs.append(SplitAlbumSong(number=n, file_name=path.name))
        data = bytes([n]) * 32
        path.write_bytes(data)
        stat = path.stat()
        entries.append(
            SimpleNamespace(
                state="COMMITTED",
                entry_id=str(n),
                scope=str(source),
                started={
                    "target": str(path),
                    "recovery_root": str(tmp_path),
                    "retire_source": False,
                },
                outcome={
                    "device": stat.st_dev,
                    "inode": stat.st_ino,
                    "size": len(data),
                    "sha256": sha256(data).hexdigest(),
                },
            )
        )
    monkeypatch.setattr(ops.FormatConversionTransactions, "split_entries", lambda *_: entries)
    request = SplitAlbumPreviewRequest(path=source, songs=tuple(songs))
    page = SplitAlbumPage(lambda: service)
    qtbot.addWidget(page)
    page.editor.open_album(str(source))
    page.editor.show()
    page._looked("look", (service, reader.preview(request)))
    assert page.bar.undo_button.isEnabled() and not page.bar.apply_button.isEnabled()
    assert not page.editor.reason_label.text() and not page.bar.why_label.text()
    assert all(not song["problem"] for song in page.editor.document["songs"])
    assert not page.editor.document["confirmation_id"]

    # Same name, same length, even the same file identity. These bytes are someone else's.
    path.write_bytes(b"x" * len(data))
    page._looked("look", (service, reader.preview(request)))
    assert "Song 2" in page.editor.reason_label.text()
    assert page.bar.why_label.text() == page.editor.reason_label.text()
    assert not page.bar.apply_button.isEnabled()


@needs_ffmpeg
def test_look_change_split_and_undo(seat: Seat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(split_album_find, "LONG_SECONDS", 1)
    page, folder = seat.page, seat.album.folder
    big = seat.album.path.read_bytes()
    assert not page.bar.apply_button.isEnabled()
    seat.qtbot.mouseClick(page.summary.check_button, Qt.MouseButton.LeftButton)
    seat.rest(lambda: bool(page.albums.rows))
    assert page.summary.headline_label.text() == "1 album can be split"
    assert page.albums.text_for_paint(0, 5) == "Can be split"

    page.table.selectRow(0)
    seat.rest(lambda: page.bar.apply_button.isEnabled())
    assert seat.texts(_FILE) == _NAMES
    assert page.bar.apply_button.text() == "Split into 4 songs…"
    assert not page.editor.move_box.isChecked()

    # A change is looked at again, and Apply waits for it.
    item = page.editor.table.item(1, _TITLE)
    assert item is not None
    item.setText("Second")
    assert not page.bar.apply_button.isEnabled()
    seat.rest(lambda: page.bar.apply_button.isEnabled())
    assert seat.texts(_FILE)[1] == "02 - Second.flac"

    # No in the question writes nothing.
    seat.answer = False
    page.bar.apply_button.click()
    assert seat.album.files() == ["Album.cue", "Album.flac"]
    seat.answer = True
    page.bar.apply_button.click()
    assert page.writing
    seat.rest(lambda: bool(seat.wrote))
    spec = seat.asked[-1]
    assert [row.after for row in spec.rows] == [_NAMES[0], "02 - Second.flac", *_NAMES[2:]]
    assert "The big file and its cue sheet stay as they are." in spec.unchanged
    assert seat.said().startswith("4 songs are ready")
    assert (folder / "02 - Second.flac").is_file()
    assert seat.album.path.read_bytes() == big
    assert page.albums.text_for_paint(0, 5) == "Split already"
    assert not page.editor.reason_label.text() and not page.bar.why_label.text()
    assert not page.bar.apply_button.isEnabled()

    assert page.bar.undo_button.isEnabled()
    page.bar.undo_button.click()
    seat.rest(lambda: len(seat.wrote) == 2)
    assert [row.track for row in seat.asked[-1].rows] == [
        _NAMES[0],
        "02 - Second.flac",
        *_NAMES[2:],
    ]
    assert (
        seat.said()
        == "The split was undone. 4 songs are in the recovery folder. The big file is at its place."
    )
    assert seat.album.files() == ["Album.cue", "Album.flac"]
    seat.rest(lambda: page.bar.apply_button.isEnabled())
    assert not page.bar.undo_button.isEnabled()
    assert not page.editor.reason_label.text()
    assert seat.texts(_FILE) == [_NAMES[0], "02 - Second.flac", *_NAMES[2:]]


@needs_ffmpeg
def test_files_that_are_away_are_named_apart(seat: Seat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(split_album_find, "LONG_SECONDS", 1)
    page = seat.page
    page.search()
    seat.rest(lambda: bool(page.albums.rows))
    note = page.summary.note_label
    assert "reached" not in note.text() and "no longer there" not in note.text()
    page._found_albums({**page._found, "out_of_reach_count": 2, "gone_count": 1}, "completed", "")
    page._update()
    assert "2 could not be reached" in note.text() and "1 file is no longer there" in note.text()


def test_a_sheet_that_does_not_fit_says_why(seat: Seat) -> None:
    seat.album.write_sheet(name="Other album.flac")
    seat.album.cue.write_text(
        seat.album.cue.read_text(encoding="utf-8").replace(
            "INDEX 01 00:01:25", "INDEX 01 09:01:25"
        ),
        encoding="utf-8",
    )
    seat.open()
    assert not seat.page.bar.apply_button.isEnabled()
    reason = seat.page.editor.reason_label.text()
    assert reason and seat.page.bar.why_label.text() == reason


@needs_ffmpeg
def test_a_cell_that_is_typed_in_keeps_its_text(seat: Seat) -> None:
    seat.open()
    table = seat.page.editor.table
    table.setCurrentCell(2, _TITLE)
    table.editItem(table.item(2, _TITLE))
    editor = table.focusWidget() or table.viewport().focusWidget()
    lines = [it for it in table.viewport().children() if it.metaObject().className() == "QLineEdit"]
    typed = lines[0] if lines else editor
    typed.setText("Half ty")  # type: ignore[attr-defined]
    seat.page._typed(now=True)
    seat.rest()
    assert typed.text() == "Half ty"  # type: ignore[attr-defined]


@needs_ffmpeg
def test_a_bad_year_is_said_and_can_be_put_right(seat: Seat) -> None:
    seat.open()
    year = seat.page.editor.edits["date"]
    year.setText("soon")
    year.textEdited.emit("soon")
    seat.rest()
    assert "1999" in seat.page.editor.reason_label.text()
    assert not seat.page.bar.apply_button.isEnabled()
    year.setText("1987")
    year.textEdited.emit("1987")
    seat.rest(lambda: seat.page.bar.apply_button.isEnabled())
    assert seat.page.editor.reason_label.isHidden()


@needs_ffmpeg
def test_the_big_file_goes_only_when_it_is_ticked(seat: Seat) -> None:
    seat.open()
    page = seat.page
    page.editor.move_box.click()
    seat.rest(lambda: page.bar.apply_button.isEnabled())
    assert page.editor.move_box.isChecked()
    page.bar.apply_button.click()
    seat.rest(lambda: bool(seat.wrote))
    assert "Then move the big file and its cue sheet to the recovery folder." in seat.asked[0].steps
    assert "recovery folder" in seat.said()
    assert seat.album.files() == _NAMES


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_the_note_of_a_background_server_is_said_in_the_windows_language(language: str) -> None:
    from beatneat.ui.messages_tools_split import SPLIT_LONG_LAST
    from beatneat.ui.split_album_editor import _song_note

    # The server that holds writing makes the preview too, and it speaks English.
    note = SPLIT_LONG_LAST(last="1:13:30", typical="3:00")
    with using_catalog(load_catalog(language)):
        wanted = SPLIT_LONG_LAST(last="1:13:30", typical="3:00")
        assert wanted != note
        assert _song_note({"note": note}) == _song_note({"note": wanted}) == wanted


@needs_ffmpeg
def test_the_last_song_shows_its_note_alongside_other_details(seat: Seat) -> None:
    seat.open()
    editor = seat.page.editor
    songs = editor.document["songs"]
    note = "Some songs may be missing from the list."
    songs[-1].update(note=note, title_proposed=True)
    editor._show_songs()
    assert seat.texts(5)[:-1] == ["", "", ""]
    assert note in seat.texts(5)[-1] and "no title" in seat.texts(5)[-1]
    assert seat.page.bar.apply_button.isEnabled()


def test_what_the_service_says_is_translated_by_its_text() -> None:
    assert split_reason("Song 3: Two songs would get the same file name.") == (
        "Song 3: Two songs would get the same file name."
    )
    assert split_reason("Something new.") == "Something new."


def test_an_undo_names_the_song_that_stays() -> None:
    kept = {"path": "M:/x/02.flac", "state": "UNDO_FAILED", "message": "It was changed."}
    undone = split_undone(
        {"items": [{"path": "M:/x/01.flac", "state": "UNDONE"}, kept], "total": 3}
    )
    assert (undone.back, undone.left) == (1, 2)
    assert undone.words.endswith("1 song stays: 02.flac · It was changed.")


def test_an_undo_says_what_is_still_in_the_recovery_folder() -> None:
    undone = split_undone(
        {
            "items": [{"path": "M:/x/01.flac", "state": "UNDONE"}],
            "total": 1,
            "still_in_recovery": [{"path": "M:/x/Album.cue", "message": "Another file is there."}],
        }
    )
    assert (undone.back, undone.left) == (1, 1)
    said = "Album.cue is still in the recovery folder: Another file is there."
    assert undone.words.endswith(said)


class _Runs:
    """A service whose run goes on until it is cancelled."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.status = "running"
        self.operation_runs = type("Runs", (), {"background": False})()

    def derived_writes_allowed(self) -> bool:
        return True

    def submit_operation_run(self, operation: str, *_: Any, **__: Any) -> dict[str, Any]:
        self.asked.append(operation)
        return self._run()

    def get_operation_run(self, _run_id: str, **_: Any) -> dict[str, Any]:
        return self._run()

    def cancel_operation_run(self, _run_id: str) -> dict[str, Any]:
        self.asked.append("cancel")
        self.status = "cancelled"
        return self._run()

    def _run(self) -> dict[str, Any]:
        return {"run_id": "r1", "status": self.status, "progress": {"done": 1, "total": 4}}


def test_a_cancel_is_sent_once_also_while_the_start_is_on_its_way(qtbot: Any) -> None:
    owner, service = QWidget(), _Runs()
    qtbot.addWidget(owner)
    follower = RunFollower(owner, ServiceCalls(lambda: service))  # type: ignore[arg-type,return-value]
    ended: list[tuple[str, str]] = []
    follower.ended.connect(lambda kind, run: ended.append((kind, run["status"])))
    assert follower.start(EXECUTE, {})
    assert not follower.start(FIND, {})
    follower.cancel()
    qtbot.waitUntil(lambda: bool(ended), timeout=10_000)
    assert ended == [(EXECUTE, "cancelled")]
    assert service.asked == [EXECUTE, "cancel"]
    assert not follower.busy
    follower.close()


@needs_ffmpeg
def test_several_songs_from_library_open_no_album(seat: Seat) -> None:
    seat.page.open_selection((Path("a.flac"), Path("b.flac")))
    assert seat.page.editor.isHidden()
    assert "one long file" in seat.said()


def test_undo_questions_and_cancelled_results_name_the_songs() -> None:
    from beatneat.ui.split_album_words import split_undo_spec

    spec = split_undo_spec([("A", "A.flac"), ("B", "B.flac")], plex_playlist_songs=1)
    assert (
        "1 song" in spec.problems[0] and "Plex" in spec.problems[0] and "lost" in spec.problems[0]
    )
    assert not split_undo_spec([("A", "A.flac")]).problems
    result = split_undone({"items": [], "total": 2, "stopped": True})
    assert result.left == 2 and "2 songs still wait" in result.words


def test_the_intro_choice_is_only_for_this_album(seat: Seat) -> None:
    album = seat.album
    text = album.cue.read_text(encoding="utf-8").replace(
        "INDEX 01 00:00:00", "PREGAP 00:01:00\nINDEX 01 00:01:00"
    )
    album.cue.write_text(text, encoding="utf-8")
    seat.open()
    editor = seat.page.editor
    assert editor.intro_label.text() == "0:01 of sound comes before song 1"
    assert editor.intro_box.currentText() == "Keep it at the start of song 1"
    assert "silence" in editor.notes_label.text()
    editor.intro_box.setCurrentIndex(1)
    editor.intro_box.activated.emit(1)
    seat.rest()
    assert editor.request()["separate_intro"] and seat.texts(0) == ["0", "1", "2", "3", "4"]
    assert seat.texts(1)[0] == "Before song 1"
    seat.open()
    assert not editor.request()["separate_intro"] and editor.intro_box.currentIndex() == 0


def test_even_a_refused_sheet_shows_when_the_letters_are_guessed(seat: Seat) -> None:
    seat.album.cue.write_bytes(
        'FILE Album.flac WAVE\nTRACK 01 AUDIO\nTITLE "Café"\nINDEX 01 00:00:00'.encode("cp1252")
    )
    seat.open()
    assert "Line 2" in seat.page.editor.reason_label.text()
    assert "Please check the letters" in seat.page.editor.notes_label.text()
