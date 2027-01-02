"""0.9.13: an album is split as a whole or not at all, whatever happens in the middle."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from tests.split_album_fixtures import FFMPEG, STEP, needs_ffmpeg, write_flac, write_wav
from tests.unit.audio.trim_fixtures import pcm_exact

from beatneat.application import exact_files
from beatneat.application import format_conversion_transactions as engine
from beatneat.application import split_album_writer as writer
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.split_album_writer import AlbumSplitter, AlbumToSplit, SongToWrite
from beatneat.audio.album_split import read_album_audio
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_repair_journal import JournalEntry

pytestmark = needs_ffmpeg
_RUN = "a" * 32


class Killed(BaseException):
    """The program ends here: nothing after it runs."""


class Album:
    """A made-up album in one file, with the engine that splits it."""

    def __init__(self, folder: Path, suffix: str = ".flac") -> None:
        self.folder = folder
        self.path = folder / f"Album{suffix}"
        frames = 500 * STEP
        make = write_flac if suffix == ".flac" else write_wav
        self.samples = make(self.path, frames)
        if suffix == ".flac":
            tagged = FLAC(self.path)
            tagged["ALBUM"] = "Made Up"
            tagged.save()
        self.bytes = self.path.read_bytes()
        self.recovery = folder / "Recovery"
        self.sessions = create_session_factory(create_database(folder / "test.sqlite"))
        self.stop = False
        self.steps: list[tuple[int, int, str]] = []
        cuts = [0, 100 * STEP, 101 * STEP, 350 * STEP, frames]
        status = self.path.stat()
        self.album = AlbumToSplit(
            self.path,
            status.st_size,
            status.st_mtime_ns,
            read_album_audio(self.path),
            tuple(
                SongToWrite(
                    number,
                    start,
                    end,
                    {
                        "title": (f"Song {number}",),
                        "album": ("Made Up",),
                        "track": (f"{number}/4",),
                    },
                    folder / f"{number:02} - Song {number}.flac",
                )
                for number, (start, end) in enumerate(pairwise(cuts), 1)
            ),
        )

    @property
    def transactions(self) -> FormatConversionTransactions:
        return FormatConversionTransactions(self.sessions)

    def split(self, transactions: FormatConversionTransactions | None = None) -> list[JournalEntry]:
        splitter = AlbumSplitter(
            transactions or self.transactions,
            FfmpegCodec(),
            ffmpeg=str(FFMPEG),
            compression_level=5,
            cover_max_dimension=None,
            should_stop=lambda: self.stop,
            progress=lambda done, total, path: self.steps.append((done, total, path.name)),
        )
        return [*splitter.split(self.album, recovery_root=self.recovery, run_id=_RUN)]

    def music(self) -> list[str]:
        """What is in the music folder, hidden files too."""

        own = {self.recovery.name, "test.sqlite", "test.sqlite-wal", "test.sqlite-shm"}
        return sorted(it.name for it in self.folder.iterdir() if it.name not in own)

    def require_untouched(self) -> None:
        assert self.path.read_bytes() == self.bytes
        assert self.music() == [self.path.name]


@contextmanager
def _raises_at(
    monkeypatch: pytest.MonkeyPatch,
    owner: Any,
    name: str,
    error: BaseException,
    *,
    call: int = 1,
    after: bool = False,
    of: Callable[..., bool] = lambda *_a, **_k: True,
) -> Iterator[None]:
    real, seen = getattr(owner, name), [0]

    def step(*arguments: Any, **options: Any) -> Any:
        if not of(*arguments, **options):
            return real(*arguments, **options)
        seen[0] += 1
        if seen[0] != call:
            return real(*arguments, **options)
        if after:
            real(*arguments, **options)
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(owner, name, step)
        yield
    assert seen[0] >= call, "the step was never reached"


@pytest.mark.parametrize("suffix", [".flac", ".wav"])
def test_the_songs_are_the_album_and_undo_takes_them_back(tmp_path: Path, suffix: str) -> None:
    album = Album(tmp_path, suffix)
    done = album.split()
    assert [entry.state for entry in done] == ["COMMITTED"] * 4
    assert b"".join(pcm_exact(song.target, "s16le") for song in album.album.songs) == album.samples
    for number, song in enumerate(album.album.songs, 1):
        tags = FLAC(song.target)
        assert (tags["title"], tags["tracknumber"]) == ([f"Song {number}"], [str(number)])
        assert tags["album"] == ["Made Up"]
    # The big file was only read: it has no copy in recovery and is byte for byte as it was.
    assert album.path.read_bytes() == album.bytes
    assert not album.recovery.exists()
    assert album.music() == sorted(
        ["Album" + suffix, *(it.target.name for it in album.album.songs)]
    )
    assert album.steps[0][:2] == (0, 4) and album.steps[-1][:2] == (4, 4)
    assert done[0].outcome["verification"] == "joined_identical_pcm"
    assert done[0].message == "The song holds exactly its part of the big file."

    transactions, states = album.transactions, []
    writer.undo_split(
        transactions, done, lambda entry: states.append(transactions.undo(entry.entry_id).state)
    )
    assert states == ["UNDONE"] * 4
    album.require_untouched()
    assert len(list(album.recovery.rglob("converted.flac"))) == 4


def test_the_big_file_is_read_once_for_all_songs_and_once_for_their_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = Album(tmp_path)
    whole: list[str] = []
    real = exact_files.descriptor_content

    def counted(fd: int, **more: Any) -> Any:
        found = real(fd, **more)
        if found[0] == len(album.bytes):
            whole.append(found[1])
        return found

    monkeypatch.setattr(exact_files, "descriptor_content", counted)
    monkeypatch.setattr(engine, "_require_current", _not_the_album(album, engine._require_current))
    done = album.split()
    assert len(whole) == 1
    transactions = album.transactions
    writer.undo_split(transactions, done, lambda entry: transactions.undo(entry.entry_id) and None)
    assert len(whole) == 2
    album.require_untouched()


def _not_the_album(album: Album, real: Any) -> Any:
    def check(expected: Any) -> Any:
        assert expected.path != album.path, "the whole album was read again for one song"
        return real(expected)

    return check


def test_a_wrong_sample_stops_the_split_before_any_song_has_its_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = Album(tmp_path)
    real = writer.cut_song

    def one_sample_off(
        source: Path, stage: Path, audio: Any, start: int, end: int, **more: Any
    ) -> None:
        moved = 1 if start == 101 * STEP else 0  # the right length, but the wrong samples
        real(source, stage, audio, start + moved, end + moved, **more)

    monkeypatch.setattr(writer, "cut_song", one_sample_off)
    done = album.split()
    assert [entry.state for entry in done] == ["FAILED"] * 4
    assert "joined together, are not exactly the audio" in done[0].message
    album.require_untouched()
    assert not _left_in_recovery(album)


@pytest.mark.parametrize("number", [1, 3, 4])
def test_a_name_that_is_taken_meanwhile_takes_the_whole_album_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    album = Album(tmp_path)
    target = album.album.songs[number - 1].target
    real = engine._publish_without_replace

    def publish(stage: Path, destination: Path) -> None:
        if destination == target:
            target.write_bytes(b"somebody else's file")
        real(stage, destination)

    monkeypatch.setattr(engine, "_publish_without_replace", publish)
    done = album.split()
    wanted = ["UNDONE"] * (number - 1) + ["FAILED"] * (5 - number)
    assert [entry.state for entry in done] == wanted
    assert target.read_bytes() == b"somebody else's file"
    target.unlink()
    album.require_untouched()


def test_a_stop_takes_everything_back(tmp_path: Path) -> None:
    album = Album(tmp_path)
    real = album.steps.append

    class _StopAfterTwo(list[Any]):
        def append(self, step: Any) -> None:
            real(step)
            album.stop = step[0] == 2

    seen, album.steps = album.steps, _StopAfterTwo()
    done = album.split()
    assert [entry.state for entry in done] == ["FAILED", "FAILED"]
    assert done[0].message.startswith(writer.STOPPED)
    assert seen[-1][0] == 2
    album.require_untouched()
    assert not _left_in_recovery(album)


def _left_in_recovery(album: Album) -> list[str]:
    return [path.name for path in album.recovery.rglob("*") if path.is_file()]


@pytest.mark.parametrize("step", ["cut_song", "write_conversion_tags"])
def test_a_song_that_fails_leaves_none_of_the_others_in_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    album = Album(tmp_path)
    full = OSError(28, "No space left on device")
    with _raises_at(monkeypatch, writer, step, full, call=4, after=True):
        done = album.split()
    assert [entry.state for entry in done] == ["FAILED"] * 4
    album.require_untouched()
    assert not _left_in_recovery(album)


def test_a_change_after_the_preview_starts_nothing(tmp_path: Path) -> None:
    album = Album(tmp_path)
    album.path.write_bytes(album.bytes + b"x")
    with pytest.raises(ValueError, match="changed after the preview"):
        album.split()
    assert album.transactions.journal.run_entries(_RUN) == ()
    assert album.music() == ["Album.flac"]


_KILLS = {
    "before the first cut": (writer, "cut_song", 1, False, None),
    "a song is half made": (writer, "write_conversion_tags", 3, False, None),
    "all songs are checked": (FormatConversionTransactions, "publish_split", 1, False, None),
    "the proofs are noted": (engine, "_publish_without_replace", 1, False, None),
    "one song has its place and is not noted": (engine, "_publish_without_replace", 1, True, None),
    "three songs have their places": (engine, "_publish_without_replace", 4, False, None),
}


@pytest.mark.parametrize("name", _KILLS)
def test_the_next_start_takes_an_interrupted_split_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    owner, step, call, after, _note = _KILLS[name]
    album = Album(tmp_path)
    with (
        _raises_at(monkeypatch, owner, step, Killed(), call=call, after=after),
        pytest.raises(Killed),
    ):
        album.split()
    assert album.path.read_bytes() == album.bytes
    transactions = album.transactions
    transactions.recover_pending()
    entries = transactions.journal.run_entries(_RUN)
    assert {entry.state for entry in entries} <= {"FAILED", "UNDONE"}
    album.require_untouched()
    # Nothing is left to do, and nothing is asked again.
    assert transactions.recover_pending() == 0
    # The same album can be split now.
    assert transactions.journal.head_entries(("STARTED", "STAGED")) == ()


def test_all_songs_at_their_places_are_a_finished_split_also_after_a_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = Album(tmp_path)
    with (
        _raises_at(monkeypatch, engine, "_publish_without_replace", Killed(), call=4, after=True),
        pytest.raises(Killed),
    ):
        album.split()
    transactions = album.transactions
    transactions.recover_pending()
    entries = transactions.journal.run_entries(_RUN)
    assert [entry.state for entry in entries] == ["COMMITTED"] * 4
    assert b"".join(pcm_exact(song.target, "s16le") for song in album.album.songs) == album.samples


def test_a_kill_while_the_songs_are_taken_back_is_finished_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = Album(tmp_path)
    last = album.album.songs[3].target
    real = engine._publish_without_replace

    def publish(stage: Path, destination: Path) -> None:
        if destination == last:
            raise OSError("The drive is full.")
        real(stage, destination)

    monkeypatch.setattr(engine, "_publish_without_replace", publish)

    def removed(path: Path, *_arguments: Any, **_options: Any) -> bool:
        return path.suffix == ".flac"

    with (
        _raises_at(monkeypatch, engine, "_remove_verified_source", Killed(), call=2, of=removed),
        pytest.raises(Killed),
    ):
        album.split()
    transactions = album.transactions
    # The song that failed is still open: it says that the album waits.
    states = [entry.state for entry in transactions.journal.run_entries(_RUN)]
    assert states == ["COMMITTED", "UNDO_STARTED", "UNDONE", "STAGED"]
    transactions.recover_pending()
    states = [entry.state for entry in transactions.journal.run_entries(_RUN)]
    assert states == ["UNDONE", "UNDONE", "UNDONE", "FAILED"]
    album.require_untouched()


def test_a_song_that_somebody_changed_stays_when_the_others_go_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = Album(tmp_path)
    with (
        _raises_at(monkeypatch, engine, "_publish_without_replace", Killed(), call=3),
        pytest.raises(Killed),
    ):
        album.split()
    mine = album.album.songs[0].target
    tags = FLAC(mine)
    tags["COMMENT"] = "my own words"
    tags.save()
    kept = hashlib.sha256(mine.read_bytes()).hexdigest()
    transactions = album.transactions
    transactions.recover_pending()
    states = [entry.state for entry in transactions.journal.run_entries(_RUN)]
    assert states == ["UNDO_FAILED", "UNDONE", "FAILED", "FAILED"]
    assert hashlib.sha256(mine.read_bytes()).hexdigest() == kept
    assert album.music() == ["01 - Song 1.flac", "Album.flac"]
    assert album.path.read_bytes() == album.bytes


def test_an_undo_of_one_song_by_the_person_does_not_undo_the_album(tmp_path: Path) -> None:
    album = Album(tmp_path)
    done = album.split()
    transactions = album.transactions
    assert transactions.undo(done[1].entry_id).state == "UNDONE"
    assert transactions.recover_pending() == 0
    states = [entry.state for entry in transactions.journal.run_entries(_RUN)]
    assert states == ["COMMITTED", "UNDONE", "COMMITTED", "COMMITTED"]


def test_the_songs_stay_while_the_big_file_is_gone(tmp_path: Path) -> None:
    album = Album(tmp_path)
    done = album.split()
    album.path.rename(tmp_path / "somewhere.bin")
    (tmp_path / "somewhere.bin").write_bytes(b"not the album any more")
    transactions = album.transactions
    refusals: list[str] = []

    def undo(entry: JournalEntry) -> None:
        with pytest.raises(ValueError) as refused:
            transactions.undo(entry.entry_id)
        refusals.append(str(refused.value))

    writer.undo_split(transactions, done, undo)
    assert len(refusals) == 4 and "Undo changed nothing" in refusals[0]
    assert all(song.target.is_file() for song in album.album.songs)


def test_progress_counts_songs_even_when_their_numbers_start_later(tmp_path: Path) -> None:
    from dataclasses import replace

    album = Album(tmp_path)
    album.album = replace(
        album.album,
        songs=tuple(replace(song, number=song.number + 2) for song in album.album.songs),
    )
    assert len(album.split()) == 4
    assert [done for done, _, _ in album.steps] == [0, 1, 2, 3, 4]


def test_only_the_exact_intro_tags_pass_the_check(tmp_path: Path) -> None:
    from beatneat.audio.format_conversion_tags import ConversionTags, verify_flac_tags

    path = tmp_path / "Before.flac"
    write_flac(path, STEP * 2)
    tagged = FLAC(path)
    tagged["TRACKNUMBER"] = "0"
    tagged["TRACKTOTAL"] = "2"
    tagged.save()
    planned = ConversionTags({"track": ("0/2",)}, None, None, (), {})
    verify_flac_tags(path, planned)
    for key, wrong in (("TRACKTOTAL", ["3"]), ("TRACKNUMBER", ["0", "1"]), ("TRACKNUMBER", ["1"])):
        tagged["TRACKTOTAL"] = "2"
        tagged[key] = wrong
        tagged.save()
        with pytest.raises(ValueError, match="read back"):
            verify_flac_tags(path, planned)
