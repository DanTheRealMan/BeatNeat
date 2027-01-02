"""0.9.13: from the search for an album in one file to its songs in the Library, and back."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC, Picture
from sqlalchemy import event, update
from tests.sound_workshop import Workshop
from tests.split_album_fixtures import RATE, STEP, needs_ffmpeg, sheet, write_flac, write_wav
from tests.unit.audio.trim_fixtures import pcm_exact

from beatneat.application import split_album_find
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.album_split import read_album_audio
from beatneat.automation import split_album_operations
from beatneat.automation.service import AutomationService
from beatneat.automation.split_album_operations import SPLIT_EXECUTE
from beatneat.db.audio_origin_repository import AudioOriginRepository
from beatneat.db.format_conversion_repository import split_runs
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository

_STARTS = (0, 100, 101, 350)
_NAMES = ["01 - One.flac", "02 - Two.flac", "03 - Three.flac", "04 - Four.flac"]


class Album(Workshop):
    """The service with one album in one file."""

    def __init__(self, service: AutomationService, folder: Path) -> None:
        super().__init__(service, folder, None)  # type: ignore[arg-type]
        self.path = folder / "Album.flac"
        self.cue = folder / "Album.cue"
        self.samples = write_flac(self.path, 500 * STEP)
        tags = FLAC(self.path)
        tags["ALBUM"] = "Made Up"
        tags["GENRE"] = "Jazz"
        cover = Picture()
        cover.type, cover.mime, cover.data = 3, "image/png", _png()
        tags.add_picture(cover)
        tags.save()
        self.write_sheet()
        self.scan()

    def write_sheet(self, name: str = "Album.flac", **more: Any) -> None:
        titles = more.pop("titles", ("One", "Two", "Three", "Four"))
        self.cue.write_text(sheet(name, _STARTS, titles=titles, **more), encoding="utf-8")

    def ask(self, operation: str, **arguments: Any) -> dict[str, Any]:
        return self.service.invoke(f"library.split_album.{operation}", arguments)

    def ended(self, operation: str, *, status: str = "completed", **arguments: Any) -> Any:
        run = self.ask(operation, **arguments)
        done = self.service.get_operation_run(run["run_id"], wait_seconds=90)
        assert done["status"] == status, done.get("error")
        return done

    def look(self, **more: Any) -> dict[str, Any]:
        return self.ask("preview", path=str(self.path), **more)

    def split(self, **more: Any) -> dict[str, Any]:
        found = self.look(**more)
        assert found["confirmation_id"], found["reason"]
        return self.ended("execute", confirmation_id=found["confirmation_id"])

    def files(self) -> list[str]:
        return sorted(it.name for it in self.folder.iterdir())

    def known(self) -> dict[str, tuple[str | None, str | None]]:
        """The songs that the Library has in the album's folder now."""

        with self.service.session_factory() as session:
            records = [
                InventoryRepository(session).get_by_path(self.folder / name)
                for name in ("Album.flac", *_NAMES)
            ]
        return {
            row.path.name: (row.title, row.album)
            for row in records
            if row is not None and row.status != "unavailable"
        }


def _png() -> bytes:
    from io import BytesIO

    from PIL import Image

    stream = BytesIO()
    Image.new("RGB", (32, 32), (10, 90, 160)).save(stream, "PNG")
    return stream.getvalue()


@contextmanager
def one_album(folder: Path) -> Iterator[Album]:
    """A library with an album in one file."""

    seeded = seed_synthetic_uat(folder / "mp3-cleaner-uat-split")
    folder = seeded.media_directory / "One file"
    folder.mkdir()
    with closing(AutomationService.open(seeded.app_paths)) as service:
        made = Album(service, folder)
        made.settings(naming_template="{album_artist}/{album}/<{disc_track} - >{title}.mp3")
        yield made


@pytest.fixture
def album(tmp_path: Path) -> Iterator[Album]:
    with one_album(tmp_path) as made:
        yield made


@needs_ffmpeg
def test_an_album_becomes_its_songs_and_undo_makes_it_one_file_again(album: Album) -> None:
    big, cue = album.path.read_bytes(), album.cue.read_bytes()
    found = album.look()
    assert found["reason"] is None
    assert [song["file_name"] for song in found["songs"]] == _NAMES
    assert found["album"] == {
        "album": "Made Up",
        "album_artist": "The Makers",
        "date": None,
        "genre": "Jazz",
    }
    assert found["encoding"] == {"name": "utf-8", "sure": True}
    assert found["cover"] is True
    assert found["move_original"] == {"chosen": False, "possible": True, "reason": None}
    assert album.files() == ["Album.cue", "Album.flac"]

    done = album.ended("execute", confirmation_id=found["confirmation_id"])
    result = done["result"]
    assert [item["state"] for item in result["items"]] == ["COMMITTED"] * 4
    assert result["original"] == {"state": "stays", "message": None}
    assert album.files() == sorted(["Album.cue", "Album.flac", *_NAMES])
    assert (album.path.read_bytes(), album.cue.read_bytes()) == (big, cue)
    songs = [album.folder / name for name in _NAMES]
    assert b"".join(pcm_exact(song, "s16le") for song in songs) == album.samples
    tags = FLAC(songs[2])
    assert tags["title"] == ["Three"] and tags["genre"] == ["Jazz"]
    assert tags["tracknumber"] == ["3"] and tags["tracktotal"] == ["4"]
    assert tags.pictures[0].data == _png()
    # The Library has them without another scan, and it still has the big file.
    assert album.known() == {
        "Album.flac": (None, "Made Up"),
        **{name: (name[5:-5], "Made Up") for name in _NAMES},
    }
    # A second look says so instead of writing the songs again.
    again = album.look()
    assert again["confirmation_id"] is None and again["reason"] is None
    assert all(song["problem"] is None for song in again["songs"])
    assert again["split_run_id"] == result["split_run_id"] == done["run_id"]

    back = album.ended("undo", run_id=result["split_run_id"])["result"]
    assert (back["undone_count"], back["failed_count"]) == (4, 0)
    assert album.files() == ["Album.cue", "Album.flac"]
    assert album.path.read_bytes() == big
    assert list(album.known()) == ["Album.flac"]
    ready = album.look()
    assert ready["split_run_id"] is None and ready["confirmation_id"]
    assert ready["songs"] == found["songs"]


@needs_ffmpeg
def test_the_big_file_goes_to_recovery_only_when_asked_and_undo_brings_it_back(
    album: Album,
) -> None:
    big, cue = album.path.read_bytes(), album.cue.read_bytes()
    done = album.split(move_original=True)
    assert done["result"]["original"]["state"] == "moved"
    assert done["result"]["original"]["message"] is None
    assert album.files() == sorted(_NAMES)
    assert sorted(album.known()) == sorted(_NAMES)
    back = album.ended("undo", run_id=done["run_id"])["result"]
    assert back["undone_count"] == 4
    assert album.files() == ["Album.cue", "Album.flac"]
    assert (album.path.read_bytes(), album.cue.read_bytes()) == (big, cue)
    assert list(album.known()) == ["Album.flac"]


@needs_ffmpeg
@pytest.mark.parametrize("what", ["the sheet changed", "the big file is gone"])
def test_what_changed_while_the_songs_were_written_is_said_and_stays(
    album: Album, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    real = split_album_operations.SplitAlbumOperations._register

    def register(self: Any, entries: Any) -> None:
        real(self, entries)
        if what == "the sheet changed":
            album.cue.write_text("REM mine\n", encoding="utf-8")
        else:
            album.path.replace(album.path.with_name("Elsewhere.flac"))

    monkeypatch.setattr(split_album_operations.SplitAlbumOperations, "_register", register)
    done = album.split(move_original=True)["result"]
    assert done["completed_count"] == 4
    if what == "the sheet changed":
        assert done["original"]["state"] == "moved"
        assert done["original"]["message"].startswith("The cue sheet stays: ")
        assert album.cue.read_text(encoding="utf-8") == "REM mine\n"
        assert not album.path.exists()
    else:
        gone = "The big file isn't at its place any more."
        assert done["original"] == {"state": "gone", "message": gone}
        assert "Elsewhere.flac" in album.files() and "Album.cue" in album.files()


@needs_ffmpeg
def test_one_song_of_a_split_has_no_undo_of_its_own(album: Album) -> None:
    done = album.split()["result"]
    one = done["items"][1]["operation_id"]
    with pytest.raises(ValueError, match="Undo the whole split"):
        album.service.invoke("library.convert_formats.undo", {"operation_id": one})
    assert sorted([*_NAMES, "Album.cue", "Album.flac"]) == album.files()
    seen = album.look()
    assert [Path(path).name for path in seen["split_songs"]] == _NAMES


@needs_ffmpeg
def test_a_big_file_that_a_playlist_plays_stays(album: Album) -> None:
    (album.folder / "Mine.m3u8").write_text("#EXTM3U\nAlbum.flac\n", encoding="utf-8")
    album.settings(playlist_files_follow_changes=True)
    album.scan()
    found = album.look(move_original=True)
    assert found["move_original"] == {
        "chosen": False,
        "possible": False,
        "reason": "The big file is in a playlist, so it stays.",
    }
    # The songs can still be made.
    assert found["confirmation_id"]
    done = album.ended("execute", confirmation_id=found["confirmation_id"])
    assert done["result"]["original"]["state"] == "stays"
    assert "Album.flac" in album.files()


@needs_ffmpeg
def test_what_the_person_changes_is_what_is_written(album: Album) -> None:
    (album.folder / "New").mkdir()
    done = album.split(
        folder=str(album.folder / "New"),
        album={"album": "Other", "date": "1999", "genre": ""},
        songs=[
            {"number": 1, "title": "First", "artist": "Somebody"},
            {"number": 2, "file_name": "Mine.flac"},
        ],
    )
    names = [Path(item["path"]).name for item in done["result"]["items"]]
    assert names == ["01 - First.flac", "Mine.flac", "03 - Three.flac", "04 - Four.flac"]
    first = FLAC(album.folder / "New" / "01 - First.flac")
    assert (first["title"], first["artist"], first["album"]) == (["First"], ["Somebody"], ["Other"])
    assert first["date"] == ["1999"] and "genre" not in first


@needs_ffmpeg
def test_a_confirmation_writes_once_and_nothing_else(album: Album) -> None:
    found = album.look()
    album.path.touch()
    failed = album.ended("execute", status="failed", confirmation_id=found["confirmation_id"])
    assert "changed after the preview" in str(failed["error"])
    assert album.files() == ["Album.cue", "Album.flac"]
    with pytest.raises(ValueError, match="used already"):
        album.ask("execute", confirmation_id=found["confirmation_id"])
    with pytest.raises(ValueError):
        album.ask("execute", confirmation_id="0" * 64)


@needs_ffmpeg
def test_a_stop_leaves_no_song_and_an_undo_of_nothing_does_nothing(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import split_album_writer

    found, real = album.look(), split_album_writer.cut_song
    stops: list[str] = []

    def cut(*arguments: Any, **options: Any) -> None:
        real(*arguments, **options)
        if not stops:
            (run,) = [
                it
                for it in album.service.list_operation_runs(operation=SPLIT_EXECUTE)["runs"]
                if it["status"] == "running"
            ]
            stops.append(run["run_id"])
            album.service.invoke("operations.runs.cancel", {"run_id": run["run_id"]})

    monkeypatch.setattr(split_album_writer, "cut_song", cut)
    album.ended("execute", status="cancelled", confirmation_id=found["confirmation_id"])
    assert album.files() == ["Album.cue", "Album.flac"]
    back = album.ended("undo", run_id=stops[0])["result"]
    assert (back["total"], back["undone_count"]) == (0, 0)


@needs_ffmpeg
def test_a_split_that_ended_before_the_library_knew_the_songs_goes_on(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = album.look(move_original=True)

    class Ends(BaseException):
        pass

    def ends(*_arguments: Any) -> None:
        raise Ends

    class Controls:
        run_id, resumed_from = "b" * 32, None

        def should_stop(self) -> bool:
            return False

        def position_progress(self, *_step: Any) -> None:
            return None

    operations = split_album_operations.SplitAlbumOperations(album.service)
    confirmation = found["confirmation_id"]
    with monkeypatch.context() as patch, pytest.raises(Ends):
        patch.setattr(split_album_operations.SplitAlbumOperations, "_register", ends)
        operations.execute(confirmation, Controls())
    assert list(album.known()) == ["Album.flac"]
    # Only a run that goes on may take it.
    controls = Controls()
    controls.run_id = "c" * 32
    with pytest.raises(ValueError, match="used already"):
        operations.execute(confirmation, controls)
    assert operations.continue_problem(confirmation) is None
    controls.resumed_from = "b" * 32
    result = operations.execute(confirmation, controls)
    assert result["split_run_id"] == "b" * 32
    assert result["original"]["state"] == "moved"
    assert sorted(album.known()) == sorted(_NAMES)
    back = operations.undo("b" * 32, progress=lambda *_step: None, is_cancelled=lambda: False)
    assert back["undone_count"] == 4
    assert album.files() == ["Album.cue", "Album.flac"]
    assert operations.continue_problem(confirmation) is not None


def test_a_sheet_that_does_not_fit_is_refused_with_its_reason(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = album.cue.read_text(encoding="utf-8")
    album.cue.write_text(text.replace("INDEX 01 00:04:50", "INDEX 01 59:00:00"), encoding="utf-8")
    found = album.look()
    assert found["confirmation_id"] is None and found["songs"] == []
    assert found["sheet"]["name"] == "Album.cue"
    assert "ends before song 4" in found["reason"] or "song 4" in found["reason"].casefold()
    album.cue.unlink()
    assert "No cue sheet" in album.look()["reason"]
    with pytest.raises(ValueError, match="Library"):
        album.ask("preview", path=str(album.folder.parents[3] / "Elsewhere.flac"))


def test_nothing_is_guessed_silently(album: Album) -> None:
    text = sheet("Album.flac", _STARTS, titles=("Fêté", None, "Three", "Four"))
    album.cue.write_bytes(text.encode("cp1252"))
    found = album.look()
    assert found["encoding"] == {"name": "cp1252", "sure": False}
    assert found["songs"][0]["title"] == "Fêté"
    assert found["songs"][1]["title_proposed"] is True
    other = album.look(encoding="cp1251")
    assert other["encoding"] == {"name": "cp1251", "sure": True}
    assert other["songs"][0]["title"] != "Fêté"


@needs_ffmpeg
def test_the_search_lists_albums_with_a_sheet_and_says_what_is_wrong(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(split_album_find, "LONG_SECONDS", 5)
    write_wav(album.folder / "Bad.wav", 500 * STEP)
    (album.folder / "Bad.cue").write_text(sheet("Bad.wav", (0, 9_000)), encoding="utf-8")
    write_wav(album.folder / "Alone.wav", 500 * STEP)
    write_wav(album.folder / "Short.wav", 10 * STEP)
    album.scan()
    found = album.ended("find", folder=str(album.folder))["result"]
    names = {Path(item["path"]).name: item for item in found["items"]}
    assert list(names) == ["Album.flac", "Bad.wav"]
    assert (names["Album.flac"]["song_count"], names["Album.flac"]["reason"]) == (4, None)
    assert names["Album.flac"]["artist"] == "The Makers"
    assert "Bad.wav" in names and names["Bad.wav"]["reason"]
    assert (found["ready_count"], found["refused_count"]) == (1, 1)
    assert (found["without_sheet_count"], found["total"]) == (1, 3)
    assert (found["out_of_reach_count"], found["gone_count"]) == (0, 0)
    run = album.split()
    items = album.ended("find")["result"]["items"]
    assert [it["split_run_id"] for it in items if it["path"] == str(album.path)] == [run["run_id"]]


@needs_ffmpeg
def test_a_file_that_is_away_is_never_said_to_have_no_sheet(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody knows whether it has one. A scan that looked says that a deleted file is gone."""

    monkeypatch.setattr(split_album_find, "LONG_SECONDS", 5)
    lost = album.folder / "Lost.wav"
    write_wav(lost, 500 * STEP)
    (album.folder / "Lost.cue").write_text(sheet("Lost.wav", (0, 9_000)), encoding="utf-8")
    album.scan()

    def numbers() -> tuple[int, ...]:
        found = album.ended("find", folder=str(album.folder))["result"]
        names = ("refused_count", "without_sheet_count", "out_of_reach_count", "gone_count")
        return tuple(found[name] for name in names)

    assert numbers() == (1, 0, 0, 0)
    lost.unlink()
    assert numbers() == (0, 0, 1, 0)
    row = InventoryRecordModel
    marked = update(row).where(row.path == str(lost))
    for reason, expected in (
        (UNREACHABLE_AT_SCAN_REASON, (0, 0, 1, 0)),
        (MISSING_FROM_SCAN_REASON, (0, 0, 0, 1)),
    ):
        with album.service.session_factory.begin() as session:
            session.execute(marked.values(status="unavailable", error_message=reason))
        assert numbers() == expected


@needs_ffmpeg
def test_duplicates_never_sets_the_songs_against_the_big_file(album: Album) -> None:
    album.split()
    with album.service.session_factory() as session:
        made = AudioOriginRepository(session).made_files()
    assert made == []
    known = [str(album.folder / name) for name in ("Album.flac", *_NAMES)]
    found = album.service.invoke("library.duplicates.audit", {"paths": known})
    assert found["items"] == []


# -- what a review of the split found ------------------------------------------------------------


@needs_ffmpeg
def test_undo_leaves_a_song_that_a_playlist_plays_since(album: Album) -> None:
    album.settings(playlist_files_follow_changes=False)
    done = album.split(move_original=True)
    mine = album.folder / "Mine.m3u8"
    mine.write_text(f"#EXTM3U\n{_NAMES[1]}\n", encoding="utf-8")
    back = album.ended("undo", run_id=done["run_id"])["result"]
    assert (back["undone_count"], back["failed_count"]) == (3, 1)
    (stays,) = [item for item in back["items"] if item["state"] == "COMMITTED"]
    assert Path(stays["path"]).name == _NAMES[1]
    assert stays["message"] == "A playlist plays this song, so it stays."
    assert album.files() == sorted([_NAMES[1], "Album.cue", "Album.flac", "Mine.m3u8"])
    mine.unlink()
    assert album.ended("undo", run_id=done["run_id"])["result"]["undone_count"] == 1
    assert album.files() == ["Album.cue", "Album.flac"]


@needs_ffmpeg
def test_a_big_file_in_a_playlist_stays_whatever_the_playlist_setting_says(album: Album) -> None:
    (album.folder / "Mine.m3u8").write_text("#EXTM3U\nAlbum.flac\n", encoding="utf-8")
    album.settings(playlist_files_follow_changes=False)
    assert album.look(move_original=True)["move_original"] == {
        "chosen": False,
        "possible": False,
        "reason": "The big file is in a playlist, so it stays.",
    }


@needs_ffmpeg
def test_undo_says_when_the_cue_sheet_cannot_go_back(album: Album) -> None:
    done = album.split(move_original=True)
    album.cue.write_text("REM mine\n", encoding="utf-8")
    back = album.ended("undo", run_id=done["run_id"])["result"]
    assert back["undone_count"] == 4 and album.files() == ["Album.cue", "Album.flac"]
    assert album.cue.read_text(encoding="utf-8") == "REM mine\n"
    (away,) = back["still_in_recovery"]
    assert away["path"] == str(album.cue) and "would not overwrite" in away["message"]
    # Asked again, it says the same. Once the place is free, the sheet comes back.
    again = album.ended("undo", run_id=done["run_id"])["result"]
    assert again["still_in_recovery"] == [away]
    album.cue.unlink()
    assert album.ended("undo", run_id=done["run_id"])["result"]["still_in_recovery"] == []
    assert "One" in album.cue.read_text(encoding="utf-8")


@needs_ffmpeg
def test_undo_never_takes_the_songs_while_another_file_has_the_big_ones_place(
    album: Album,
) -> None:
    done = album.split(move_original=True)
    album.path.write_bytes(b"another file")
    back = album.ended("undo", run_id=done["run_id"])["result"]
    assert back["undone_count"] == 0
    assert [Path(it["path"]).name for it in back["still_in_recovery"]] == ["Album.flac"]
    assert set(_NAMES) <= set(album.files()) and album.path.read_bytes() == b"another file"


@needs_ffmpeg
def test_an_undo_that_failed_once_asks_again(album: Album, monkeypatch: pytest.MonkeyPatch) -> None:
    done = album.split(move_original=True)

    def refuses(*_arguments: Any, **_options: Any) -> Any:
        raise ValueError("Not now.")

    with monkeypatch.context() as patch:
        patch.setattr(type(album.service), "restore_duplicate", refuses)
        back = album.ended("undo", run_id=done["run_id"])["result"]
    assert back["undone_count"] == 0 and album.files() == _NAMES
    assert {it["message"] for it in back["still_in_recovery"]} == {"Not now."}
    assert album.ended("undo", run_id=done["run_id"])["result"]["undone_count"] == 4
    assert album.files() == ["Album.cue", "Album.flac"]


@needs_ffmpeg
@pytest.mark.parametrize("what", ["deleted", "cut short", "other tags"])
def test_the_big_file_stays_when_a_song_changed_before_the_split_went_on(
    album: Album, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    found = album.look(move_original=True)

    class Ends(BaseException):
        pass

    def ends(*_arguments: Any) -> None:
        raise Ends

    class Controls:
        run_id, resumed_from = "b" * 32, None

        def should_stop(self) -> bool:
            return False

        def position_progress(self, *_step: Any) -> None:
            return None

    operations, controls = split_album_operations.SplitAlbumOperations(album.service), Controls()
    with monkeypatch.context() as patch, pytest.raises(Ends):
        patch.setattr(split_album_operations.SplitAlbumOperations, "_register", ends)
        operations.execute(found["confirmation_id"], controls)
    song = album.folder / _NAMES[2]
    if what == "deleted":
        song.unlink()
    elif what == "cut short":
        song.write_bytes(song.read_bytes()[:-500])
    else:
        tags = FLAC(song)
        tags["TITLE"] = "Mine"
        tags.save()
    controls.run_id, controls.resumed_from = "c" * 32, "b" * 32  # type: ignore[assignment]
    result = operations.execute(found["confirmation_id"], controls)
    assert result["original"] == {
        "state": "stays",
        "message": "Not every new song is there as BeatNeat wrote it.",
    }
    assert {"Album.flac", "Album.cue"} <= set(album.files())


@needs_ffmpeg
def test_a_wave_file_is_split_like_a_wav(album: Album) -> None:
    path = album.folder / "Old.wave"
    samples = write_wav(path, 500 * STEP)
    (album.folder / "Old.cue").write_text(sheet("Old.wave", (0, 100)), encoding="utf-8")
    found = album.ask("preview", path=str(path))
    assert found["reason"] is None, found["reason"]
    done = album.ended("execute", confirmation_id=found["confirmation_id"])
    songs = [Path(item["path"]) for item in done["result"]["items"]]
    assert b"".join(pcm_exact(song, "s16le") for song in songs) == samples


@needs_ffmpeg
def test_only_an_unusually_long_last_song_gets_a_note(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = read_album_audio(album.path)

    def preview(starts: tuple[int, ...], last_samples: int) -> str | None:
        # Give the preview a long recording without making a large file.
        total = starts[-1] * RATE + last_samples
        monkeypatch.setattr(
            split_album_operations,
            "read_album_audio",
            lambda _: replace(audio, total_samples=total),
        )
        text = sheet(album.path.name, [start * 75 for start in starts])
        album.cue.write_text(text, encoding="utf-8")
        shown = album.look(move_original=True)
        assert shown["confirmation_id"] and shown["reason"] is None
        assert shown["move_original"]["chosen"]
        songs = shown["songs"]
        assert len(songs) == len(starts) and all(song["problem"] is None for song in songs)
        assert all(not song.get("note") for song in songs[:-1])
        note = songs[-1]["note"]
        assert note is None or isinstance(note, str)
        return note

    # 2:00 and 6:00 have a median of 4:00. Both cutoffs are strict, down to one sample.
    assert preview((0, 120, 480), 720 * RATE) is None
    assert preview((0, 120, 480), 720 * RATE + 1)
    assert preview((0, 60, 120), 600 * RATE) is None
    assert preview((0, 60, 120), 600 * RATE + 1)
    assert preview((0, 60), 1800 * RATE) is None
    # The much longer third song must not pull the median up like a mean would.
    note = preview((0, 120, 300, 1200), 810 * RATE)
    assert note and "13:30" in note and "3:00" in note and "missing" in note


@needs_ffmpeg
def test_intro_choice_binds_edits_and_writes_track_zero(album: Album) -> None:
    text = sheet("Album.flac", (75, 100, 101, 350)).replace(
        'TITLE "Song 3"', 'TITLE ""\nPERFORMER ""'
    )
    album.cue.write_text(
        text.replace("TRACK 01 AUDIO", "TRACK 01 AUDIO\nPREGAP 0:02:00"), encoding="utf-8"
    )
    kept = album.look()
    assert kept["reason"] is None
    assert kept["intro_seconds"] == 1 and kept["separate_intro"] is False and kept["gaps"]
    assert kept["songs"][0]["start_seconds"] == 0 and len(kept["songs"]) == 4
    assert kept["songs"][2]["title"] == "Song 3"
    assert kept["songs"][2]["artist"] == "The Makers"
    separate = album.look(separate_intro=True)
    before = separate["songs"][0]
    assert (before["number"], before["title"], before["artist"], before["seconds"]) == (
        0,
        "Before song 1",
        "The Makers",
        1,
    )
    assert separate["separate_intro"] and separate["songs"][1]["start_seconds"] == 1
    assert before["file_name"] == "00 - Before song 1.flac"
    edited = album.look(separate_intro=True, songs=[{"number": 0, "file_name": "Intro.flac"}])
    assert edited["songs"][0]["file_name"] == "Intro.flac"
    done = album.ended("execute", confirmation_id=separate["confirmation_id"])
    files = [Path(song["target"]) for song in separate["songs"]]
    assert b"".join(pcm_exact(path, "s16le") for path in files) == album.samples
    tags = FLAC(files[0])
    assert tags["tracknumber"] == ["0"] and tags["title"] == ["Before song 1"]
    assert tags["album"] == ["Made Up"] and tags["artist"] == ["The Makers"]
    assert album.ended("undo", run_id=done["run_id"])["result"]["undone_count"] == 5


@needs_ffmpeg
@pytest.mark.skipif(sys.platform != "win32", reason="in other capitals it is another file there")
def test_split_recognised_in_other_capitals(album: Album) -> None:
    run = album.split()["run_id"]
    again = album.ask("preview", path=str(album.path).swapcase())
    assert again["split_run_id"] == run
    assert len(again["split_songs"]) == 4


@needs_ffmpeg
def test_a_look_reads_no_journal_document_of_other_files(album: Album) -> None:
    # Each look read the documents of every file that was ever converted, which took twice as long.
    sessions, run = album.service.session_factory, album.split()["run_id"]
    read: list[str] = []

    def instr(document: str, part: str) -> int:
        read.append(document)
        return document.find(part) + 1

    def count(database: Any, *_: object) -> None:
        database.create_function("instr", 2, instr)

    engine = sessions.kw["bind"]
    event.listen(engine, "checkout", count)
    try:
        assert split_runs(sessions, album.folder / "Another album.flac") == []
        assert read == []
        assert [found for _path, found in split_runs(sessions, album.path)] == [run]
        assert len(read) == 4
    finally:
        event.remove(engine, "checkout", count)


@needs_ffmpeg
def test_split_undo_reports_what_still_waits(album: Album) -> None:
    run = album.split()["run_id"]
    steps = []
    result = split_album_operations.SplitAlbumOperations(album.service).undo(
        run, progress=lambda n, *_: steps.append(n), is_cancelled=lambda: bool(steps)
    )
    assert result["stopped"] and result["waiting_count"] == 3
    assert result["items"][0]["message"] == "The split was undone."
    again = album.ended("undo", run_id=run)["result"]
    assert again["waiting_count"] == 0
    assert [item["message"] for item in again["items"]] == ["The split was undone."] * 3


@needs_ffmpeg
def test_only_local_plex_matches_count_once_per_song(
    album: Album, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import select

    from beatneat.automation import duplicate_plex_refresh
    from beatneat.db.plex_facts import PlexFact, PlexFactIdentity, PlexFactsScope, PlexFactsStore

    album.split()
    monkeypatch.setattr(duplicate_plex_refresh, "configuration_key", lambda _: "local")
    monkeypatch.setattr(AutomationService, "_configured_plex", lambda *_: pytest.fail("No Plex"))
    assert album.look()["plex_playlist_songs"] is None
    model = InventoryRecordModel
    with album.service.session_factory() as session:
        rows = session.execute(
            select(model.id, model.normalized_path, model.size_bytes, model.modified_time_ns).where(
                model.path.in_([str(album.folder / name) for name in _NAMES])
            )
        ).all()
    assert len(rows) == 4
    identities = [PlexFactIdentity(*row) for row in rows]
    stale = identities.pop()
    identities.append(
        PlexFactIdentity(
            stale.inventory_id, stale.normalized_path, stale.size_bytes + 1, stale.modified_time_ns
        )
    )
    store = PlexFactsStore(album.service.paths.cache_dir)
    refresh = store.open_refresh(PlexFactsScope("group", "server", "library", "local"))
    facts = [PlexFact(identity, str(n), None, None, 0) for n, identity in enumerate(identities)]
    refresh = store.checkpoint(refresh, facts, 4)
    counts = {fact.identity.inventory_id: n for fact, n in zip(facts, [2, 0, 1, 3], strict=True)}
    store.publish(refresh, counts, [])
    assert album.look()["plex_playlist_songs"] == 2
    monkeypatch.setattr(duplicate_plex_refresh, "configuration_key", lambda _: "elsewhere")
    assert album.look()["plex_playlist_songs"] is None
