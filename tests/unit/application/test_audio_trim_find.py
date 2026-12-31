"""The read-only finder for silence and other songs at the edges of songs (0.9.1).

The files are made up and encoded here; the Library is a temporary one.
"""

from __future__ import annotations

import functools
import os
import shutil
import sys
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker
from tests.trim_songs import (
    MP3_KINDS,
    RATE,
    crowd,
    faded,
    ffmpeg,
    joined,
    silence,
    song,
    talk,
    write_song,
)

from beatneat.application import audio_trim_find, audio_trim_reads
from beatneat.application.audio_trim_find import FinderUnavailable, FindOptions, TrimFinder
from beatneat.audio.edge_audio import read_edges, read_whole
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import run_streaming
from beatneat.automation.audio_repair_operations import AudioRepairOperations
from beatneat.automation.recovery_transaction import hidden_name
from beatneat.db.audio_trim_repository import AudioTrimRepository
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.trim_plan import SilenceChoices

pytest.importorskip("numpy")
pytestmark = pytest.mark.usefixtures("trim_song_cache")

if TYPE_CHECKING:
    from tests.trim_songs import Audio


class _Library:
    """A temporary Library whose files really exist."""

    def __init__(self, root: Path, sessions: sessionmaker[Session]) -> None:
        self.root = root
        self.sessions = sessions
        self.read: list[str] = []

    def add(
        self, name: str, audio: Audio, kind: str = "cbr128", *, tag: str = "", **facts: Any
    ) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        options = MP3_KINDS[kind] if path.suffix == ".mp3" else ()
        if tag:
            options = (*options, "-metadata", tag)
        write_song(path, audio, *options)
        self.register(path, duration_seconds=len(audio) / RATE, **facts)
        return path

    def register(self, path: Path, **facts: Any) -> None:
        found = path.stat()
        with self.sessions.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=found.st_size, modified_time_ns=found.st_mtime_ns, status="ok"
            )
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(path))
                .values(**facts)
            )

    def fingerprint(self) -> None:
        """What a scan stores for each file; skipped where fpcalc is not installed."""

        tool = ChromaprintAdapter()
        if not tool.availability().available:
            pytest.skip("fpcalc is unavailable")
        with self.sessions.begin() as session:
            paths = [Path(path) for path in session.scalars(select(InventoryRecordModel.path))]
            for path in paths:
                found = tool.fingerprint(path)
                InventoryRepository(session).mark_fingerprint_ready(
                    path,
                    fingerprint=found.fingerprint,
                    duration_seconds=found.duration_seconds,
                )

    def find(self, choices: SilenceChoices | None = None, **hooks: Any) -> dict[str, Any]:
        self.read = []
        with self.sessions() as session:
            ids = list(session.scalars(select(InventoryRecordModel.id)))
        finder = TrimFinder(
            self.sessions,
            FindOptions(ffmpeg(), 1, choices or SilenceChoices(), 1),
            after_read=lambda path: self.read.append(Path(path).name),
        )
        return finder.run(ids, **hooks)

    def findings(self, **filters: Any) -> list[dict[str, Any]]:
        with self.sessions() as session:
            items, total, _counts = AudioTrimRepository(session).page(
                limit=100, offset=0, **filters
            )
        assert total == len(items)
        return items


@pytest.fixture
def library(tmp_path: Path) -> Iterator[_Library]:
    engine = create_database(tmp_path / "library.sqlite3")
    yield _Library(tmp_path / "Music", create_session_factory(engine))
    engine.dispose()


def _with_silence(seed: int, before: float, after: float) -> Audio:
    return joined(silence(before), song(seed, 60), silence(after))


def test_silence_is_found_remembered_and_judged_again_without_reading(library: _Library) -> None:
    first = library.add("A/Both ends.mp3", _with_silence(1, 4, 6), title="Both ends")
    library.add("A/Two seconds.flac", _with_silence(2, 0, 2), title="Two seconds")
    library.add("A/No silence.mp3", song(3, 60), title="No silence")
    before = first.read_bytes()

    result = library.find()
    assert (result["scope_count"], result["read"], result["found"]) == (3, 3, 1)
    assert result["by_confidence"] == {"sure": 1}
    assert result["media_changed"] is False
    (found,) = library.findings()
    assert (found["start_reason"], found["end_reason"]) == ("silence", "silence")
    assert found["keep_from"] / RATE == pytest.approx(3.5, abs=0.04)
    left = (found["total_samples"] - found["keep_to"]) / RATE
    assert left == pytest.approx(5.5, abs=0.06)
    assert found["evidence"]["reasons"][0].endswith("before the first sound.")
    assert first.read_bytes() == before

    # Nothing changed: no file is read again, and other settings find other things.
    again = library.find()
    assert (again["read"], again["reused"], library.read) == (0, 3, [])
    shorter = library.find(SilenceChoices(least_seconds=1.5))
    assert shorter["read"] == 0
    assert library.read == ["Two seconds.flac"]  # its exact length, once
    assert {Path(item["path"]).name for item in library.findings()} == {
        "Both ends.mp3",
        "Two seconds.flac",
    }
    library.find(SilenceChoices(least_seconds=30))
    assert library.findings() == []


def test_a_changed_file_is_read_again_and_one_that_was_trimmed_says_so(library: _Library) -> None:
    path = library.add("A/Song.flac", _with_silence(4, 5, 0), title="Song")
    library.find()
    (found,) = library.findings()
    write_song(path, _with_silence(4, 0.5, 0))
    os.utime(path, ns=(1, 1))
    seconds = (found["keep_to"] - found["keep_from"]) / RATE
    library.register(path, duration_seconds=seconds)
    assert library.findings() == []
    (trimmed,) = library.findings(state="trimmed")
    assert trimmed["id"] == found["id"]
    assert library.find()["read"] == 1
    assert library.findings() == []
    # The next run leaves it as a record.
    assert [item["id"] for item in library.findings(state="trimmed")] == [found["id"]]


def test_a_file_the_library_knows_otherwise_is_left_for_the_next_scan(library: _Library) -> None:
    path = library.add("A/Song.flac", _with_silence(4, 5, 0), title="Song")
    os.utime(path, ns=(1, 1))
    result = library.find()
    assert (result["changed_or_unavailable"], result["read"], result["found"]) == (1, 0, 0)


def test_a_dismissed_finding_stays_dismissed(library: _Library) -> None:
    library.add("A/Song.flac", _with_silence(5, 0, 5), title="Song")
    library.find()
    (found,) = library.findings()
    with library.sessions.begin() as session:
        assert AudioTrimRepository(session).set_state([found["id"]], "dismissed") == 1
    assert library.find()["still_dismissed"] == 1
    assert library.findings() == []
    assert [item["id"] for item in library.findings(state="dismissed")] == [found["id"]]


@pytest.mark.parametrize(
    ("facts", "reason"),
    [
        ({"title": "Hidden Track"}, "silence_belongs"),
        ({"title": "II. Adagio", "genre": "Classical"}, "between_movements"),
    ],
)
def test_silence_that_belongs_to_the_track_is_left_alone(
    library: _Library, facts: dict[str, str], reason: str
) -> None:
    library.add("A/Song.flac", _with_silence(6, 0, 8), **facts)
    result = library.find()
    assert library.findings() == []
    assert [(item["reason"], item["count"]) for item in result["left_alone"]] == [(reason, 1)]
    assert result["left_alone"][0]["text"]


def test_a_silent_track_and_a_damaged_one_give_no_finding(library: _Library) -> None:
    library.add("A/Silence.flac", silence(30), title="Four minutes")
    broken = library.root / "A" / "Broken.mp3"
    broken.write_bytes(b"not audio" * 2_000)
    library.register(broken, duration_seconds=200)
    result = library.find()
    assert (result["unreadable"], result["found"]) == (1, 0)
    assert library.findings() == []


def test_a_continuous_album_keeps_the_silence_at_its_end(library: _Library) -> None:
    """A live album or a mix: its tracks run into each other, so nothing of it is cut. Only its
    last track is asked for; the others are looked at to know that."""

    whole = joined(song(7, 80), song(8, 80), song(9, 80), song(10, 80), silence(9))
    edges = [0, 80, 160, 240, 329]
    for number in range(4):
        library.add(
            f"Album/0{number + 1}.flac",
            whole[edges[number] * RATE : edges[number + 1] * RATE],
            title=f"Part {number + 1}",
            album="Album",
            track_number=number + 1,
        )
    result = library.find()
    assert library.findings() == []
    assert result["left_alone"][0]["reason"] == "continuous_album"
    with library.sessions() as session:
        last = session.scalar(
            select(InventoryRecordModel.id).where(InventoryRecordModel.track_number == 4)
        )
    alone = TrimFinder(library.sessions, FindOptions(ffmpeg(), 1)).run([last])
    assert (alone["scope_count"], alone["found"]) == (1, 0)


def test_files_in_a_format_that_cannot_be_cut_are_only_counted(library: _Library) -> None:
    path = library.root / "A" / "Song.ogg"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"OggS")
    library.register(path, duration_seconds=100)
    result = library.find()
    assert (result["not_supported"], result["read"], library.read) == (1, 0, [])
    assert result["unread"] == {}


def test_a_file_the_scan_could_not_read_is_counted_and_named(library: _Library) -> None:
    good = library.add("A/Song.flac", _with_silence(6, 5, 0), title="Song")
    damaged = good.with_name("Damaged.mp3")
    damaged.write_bytes(b"ID3" + b"\x07" * 5_000)
    library.register(damaged, status="error")
    for _ in range(2):  # also when nothing else is to be read
        result = library.find()
        assert (result["scope_count"], result["unreadable"], result["found"]) == (2, 1, 1)
        assert result["unread"] == {"scan": 1}
        assert result["problems"] == [
            {"path": str(damaged), "message": "The last scan could not read this file."}
        ]
    assert damaged.name not in library.read


def test_a_repairs_hidden_files_beside_a_song_are_no_songs(library: _Library) -> None:
    """Not read, not listed, not counted and no other copy, also if a Library of an older version
    has one of them."""

    path = library.add("A/Song.flac", _with_silence(6, 5, 6), title="Song", artist="Act")
    beside = [
        hidden_name(path, f"{number:032x}", marker)
        for number, marker in enumerate(("original", AudioRepairOperations.STAGE, "restore"))
    ]
    beside.append(hidden_name(path, "f" * 32, "repaired"))
    for hidden in beside:
        shutil.copyfile(path, hidden)
        library.register(hidden, title="Song", artist="Act", duration_seconds=71.0)
    result = library.find()
    assert (result["scope_count"], result["read"], result["found"]) == (1, 1, 1)
    assert set(library.read) == {path.name} and not result["problems"]
    assert [item["path"] for item in library.findings()] == [str(path)]


def test_trim_progress_waits_for_exact_measurements(library: _Library) -> None:
    for number in range(2):
        library.add(f"Songs/Wave {number}.flac", _with_silence(20 + number, 4, 0))
    reports: list[tuple[int, int, str]] = []
    result = library.find(progress=lambda *args: reports.append(args))
    assert result["found"] == 2
    measuring = [done for done, _, message in reports if message.startswith("Measuring ")]
    assert measuring == [0, 1]
    assert all(total == 2 for _, total, _ in reports)
    counts = [done for done, _, _ in reports]
    assert counts == sorted(counts)
    assert counts[-1] == 2


def test_a_stopped_run_keeps_what_it_read(library: _Library) -> None:
    for number in range(3):
        library.add(f"{number}/Song.flac", _with_silence(20 + number, 4, 0), title="Song")
    read: list[int] = []
    stopped = library.find(
        is_cancelled=lambda: len(read) >= 1,
        progress=lambda done, _total, name: (
            read.append(done) if name.endswith("Song.flac") else None
        ),
    )
    assert read == [0]  # The first edge read is saved, but it still needs measuring.
    assert stopped["cancelled"] and stopped["unread"] == {"not_reached": 2}
    finished = library.find()
    assert finished["unread"] == {}
    assert finished["reused"] >= 1
    assert finished["found"] == 3


class _Killed(BaseException):
    """The program ends here, as a kill or a power cut ends it."""


def _look_until(library: _Library, files: int) -> set[str]:
    """A look that is killed after it read so many files; answers what was kept of it."""

    read: list[str] = []

    def after(path: str) -> None:
        if len(read) == files:
            raise _Killed
        read.append(path)

    with library.sessions() as session:
        ids = list(session.scalars(select(InventoryRecordModel.id)))
    with pytest.raises(_Killed):
        TrimFinder(library.sessions, FindOptions(ffmpeg(), 1), after_read=after).run(ids)
    with library.sessions() as session:
        kept = session.scalars(text("SELECT normalized_path FROM audio_trim_scans"))
        return {name.rpartition("\\")[2].rpartition("/")[2] for name in kept}


def test_a_look_that_was_killed_keeps_the_folders_it_read(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(6):
        library.add(f"Folder {number // 3}/{number}.wav", joined(silence(4), song(number, 20)))
    assert _look_until(library, 5) == {"0.wav", "1.wav", "2.wav"}
    # And at least so often inside a large folder.
    monkeypatch.setattr(audio_trim_find, "_SAVE_EVERY_SECONDS", 0.0)
    assert _look_until(library, 2) == {"0.wav", "1.wav", "2.wav", "3.wav", "4.wav"}
    # The measurements are kept in the same way: these are the reads after the quick looks.
    assert _look_until(library, 4) == {f"{number}.wav" for number in range(6)}
    with library.sessions() as session:
        exact = text("SELECT count(*) FROM audio_trim_scans WHERE exact_document IS NOT NULL")
        assert session.scalar(exact) == 3
    result = library.find()
    assert (result["read"], result["found"], len(library.read)) == (0, 6, 3)


def test_a_folder_that_goes_away_is_counted_and_read_the_next_time(library: _Library) -> None:
    for number in range(4):
        library.add(f"Folder/{number}.wav", joined(silence(4), song(number, 20)))
    folder, away = library.root / "Folder", library.root / "Away"
    with library.sessions() as session:
        ids = list(session.scalars(select(InventoryRecordModel.id)))
    read: list[str] = []

    def after(path: str) -> None:
        read.append(path)
        if len(read) == 2:
            folder.rename(away)

    result = TrimFinder(library.sessions, FindOptions(ffmpeg(), 1), after_read=after).run(ids)
    # Two were read quickly and went away before they were measured; each file counts once.
    assert (result["read"], result["unreachable"], result["changed_or_unavailable"]) == (2, 4, 4)
    assert result["unread"] == {"unreachable": 4}
    assert library.findings() == []
    away.rename(folder)
    os.utime(folder / "0.wav", ns=(9_000_000_000, 9_000_000_000))
    result = library.find()
    assert (result["found"], result["unreachable"], result["changed_or_unavailable"]) == (3, 0, 1)
    assert result["unread"] == {"changed": 1}


def test_nothing_is_saved_while_another_program_holds_the_writing_role(library: _Library) -> None:
    library.add("A/Song.flac", _with_silence(30, 4, 0), title="Song")
    finder = TrimFinder(library.sessions, FindOptions(ffmpeg(), 1), may_write=lambda: False)
    with pytest.raises(FinderUnavailable, match="writer became unavailable"):
        finder.run([1])
    assert library.findings() == []


# -- one odd file is its own result ----------------------------------------------------------------

_ODD_NAMES = (
    "",
    " ",
    "<b>bold</b> & [/] (((",
    "%s {0} \\ \x00 \x07\r\n",
    "\u202e\u2067 \ufeff",
    "\U0001f3b5" * 2_000,
    "Silent" + " / " * 500,
    "I" * 5_000 + ". Allegro",
)


@pytest.mark.parametrize("field", ["title", "artist", "album", "genre"])
def test_odd_names_never_stop_the_run(library: _Library, field: str) -> None:
    for number, odd in enumerate(_ODD_NAMES):
        facts = {**_SONG, "genre": "Rock", "track_number": number, field: odd}
        library.add(f"Odd/{number}.flac", joined(silence(5), song(number, 12)), **facts)
    library.add("Plain/Song.flac", joined(silence(5), song(50, 12)), **_SONG)
    library.fingerprint()
    result = library.find()
    assert (result["scope_count"], result["problems"]) == (len(_ODD_NAMES) + 1, [])
    assert "Song.flac" in {Path(found["path"]).name for found in library.findings()}


def _with_an_odd_one(library: _Library, **facts: Any) -> Path:
    for number in range(3):
        library.add(f"Folder/Song {number}.flac", joined(silence(5), song(number, 12)))
    return library.add("Folder/Odd.flac", joined(silence(5), song(9, 12)), **facts)


def _names(findings: list[dict[str, Any]]) -> list[str]:
    return [Path(found["path"]).stem for found in findings]


@pytest.mark.parametrize("reader", ["read_edges", "read_whole"])
def test_a_file_that_breaks_the_reader_is_its_own_result_and_read_again(
    library: _Library, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    odd = _with_an_odd_one(library)
    real = getattr(audio_trim_reads, reader)

    def read(path: Path, **options: Any) -> Any:
        if path == odd:
            raise ValueError("an odd header")
        return real(path, **options)

    with monkeypatch.context() as patched:
        patched.setattr(audio_trim_reads, reader, read)
        result = library.find()
    assert (result["found"], result["unreadable"]) == (3, 1)
    (problem,) = result["problems"]
    assert problem["path"] == str(odd)
    assert "could not be read" in problem["message"]
    assert _names(library.findings()) == ["Song 0", "Song 1", "Song 2"]
    # Nothing was decided about it: the next run reads it, and no other file.
    result = library.find()
    assert (result["found"], result["problems"]) == (4, [])
    assert set(library.read) == {"Odd.flac"}


def test_a_decoder_that_cannot_start_stops_the_run_and_no_file_is_called_unreadable(
    library: _Library, tmp_path: Path
) -> None:
    library.add("Song.flac", joined(silence(5), song(1, 12)))
    finder = TrimFinder(library.sessions, FindOptions(str(tmp_path / "ffmpeg.exe"), 1))
    with pytest.raises(OSError):
        finder.run([1])
    with library.sessions() as session:
        assert AudioTrimRepository(session).measured() == (0, 0)


def test_an_odd_track_number_says_nothing_about_the_albums_other_songs(library: _Library) -> None:
    _with_an_odd_one(library)
    with library.sessions.begin() as session:
        session.execute(text("UPDATE inventory_records SET album = 'One', track_number = id"))
        session.execute(
            text(
                "UPDATE inventory_records SET track_number = '4/9', disc_number = 'A' WHERE id = 4"
            )
        )
    result = library.find()
    assert (result["found"], result["problems"]) == (4, [])


def test_a_song_that_cannot_be_judged_is_its_own_result(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    odd = _with_an_odd_one(library, genre="Odd")

    def movement(_title: str | None, genre: str | None) -> bool:
        if genre == "Odd":
            raise ValueError(genre)
        return False

    monkeypatch.setattr(audio_trim_find, "movement_of_a_work", movement)
    result = library.find()
    assert (result["found"], result["not_checked"]) == (3, 1)
    assert [problem["path"] for problem in result["problems"]] == [str(odd)]
    assert "could not be checked" in result["problems"][0]["message"]


@pytest.mark.parametrize(
    ("column", "kept"),
    [
        ("edges_document", '{"start": 5}'),
        ("edges_document", '{"start": {"quiet": {"digital": {"odd": 1}}}, "end": {}}'),
        ("exact_document", '{"asked": ["silence"]}'),
        ("exact_document", '{"asked": ["silence"], "sample_rate": 0, "total_samples": 1}'),
    ],
)
def test_a_kept_measurement_that_makes_no_sense_is_measured_again(
    library: _Library, column: str, kept: str
) -> None:
    odd = _with_an_odd_one(library)
    library.find()
    before = library.findings()
    with library.sessions.begin() as session:
        session.execute(
            text(f"UPDATE audio_trim_scans SET {column} = :kept WHERE normalized_path LIKE :odd"),
            {"kept": kept, "odd": "%odd.flac"},
        )
    result = library.find()
    assert (result["found"], result["problems"], result["reused"]) == (4, [], 3)
    assert set(library.read) == {odd.name}
    assert _names(library.findings()) == _names(before)


def test_a_finding_the_database_refuses_costs_only_itself(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    odd = _with_an_odd_one(library)
    real = TrimFinder._finding

    def finding(self: TrimFinder, item: Any, *facts: Any) -> Any:
        found = real(self, item, *facts)
        return (
            replace(found, evidence={"reasons": ["x" * 20_000]})
            if odd.name in (item.song.path)
            else found
        )

    monkeypatch.setattr(TrimFinder, "_finding", finding)
    result = library.find()
    assert (result["found"], result["not_checked"]) == (3, 1)
    assert [problem["path"] for problem in result["problems"]] == [str(odd)]
    assert _names(library.findings()) == ["Song 0", "Song 1", "Song 2"]


# -- what a passing problem leaves behind ----------------------------------------------------------


def test_a_read_that_ran_out_of_time_is_tried_again(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.add("A/Song.flac", joined(silence(5), song(1, 100)))
    slow = functools.partial(_late, run_streaming)
    monkeypatch.setattr(audio_trim_reads, "read_edges", functools.partial(read_edges, runner=slow))
    first = library.find()
    monkeypatch.undo()
    assert (first["read"], first["found"], first["unreadable"]) == (0, 0, 1)
    assert "could not be read this time" in first["problems"][0]["message"]
    with library.sessions() as session:
        assert AudioTrimRepository(session).not_read() == [1]
    second = library.find()
    assert (second["read"], second["reused"], second["found"]) == (1, 0, 1)
    with library.sessions() as session:
        assert AudioTrimRepository(session).not_read() == []


def _late(run: Any, command: Any, **options: Any) -> Any:
    return replace(run(command, **options), timed_out=True)


def test_a_decoder_that_fails_for_one_look_says_nothing_about_the_files(library: _Library) -> None:
    for number in range(3):
        library.add(f"A/{number}.flac", joined(silence(5), song(number, 100)))
    bad = TrimFinder(library.sessions, FindOptions(sys.executable, 1)).run([1, 2, 3])
    assert (bad["read"], bad["found"], bad["unreadable"]) == (0, 0, 3)
    assert bad["unread"] == {"unreadable": 3}
    good = library.find()
    assert (good["read"], good["reused"], good["found"]) == (3, 0, 3)
    assert good["unread"] == {}


def test_a_failed_read_never_takes_a_finding_away(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(), **_SONG)
    library.add("Album/Made Up.flac", _finished(41), **_SONG)
    library.find()
    (before,) = library.findings()
    assert before["offer"] == "trim"
    library.fingerprint()  # Now there is a copy to compare it with: it is measured again.
    with monkeypatch.context() as patched:
        patched.setattr(
            audio_trim_reads,
            "read_whole",
            functools.partial(read_whole, runner=functools.partial(_late, run_streaming)),
        )
        failed = library.find()
    assert failed["unreadable"] == 1
    assert library.findings() == [before]
    library.find()
    (after,) = library.findings()
    assert after["offer"] == "compare"


def test_a_copy_that_is_away_for_a_moment_is_asked_again(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(), **_SONG, bitrate=128_000)
    copy = library.add("Album/Made Up.flac", _finished(41), **_SONG, bitrate=900_000)
    library.fingerprint()
    facts, away = copy.stat(), copy.with_suffix(".away")
    real = audio_trim_find.read_exactly

    def gone(job: Any, *, ffmpeg: str) -> Any:
        copy.rename(away)
        try:
            return real(job, ffmpeg=ffmpeg)
        finally:
            away.rename(copy)
            os.utime(copy, ns=(facts.st_mtime_ns, facts.st_mtime_ns))

    with monkeypatch.context() as patched:
        patched.setattr(audio_trim_find, "read_exactly", gone)
        result = library.find()
    assert library.findings() == []
    assert "other copy" in result["problems"][0]["message"]
    library.find()
    assert [found["offer"] for found in library.findings()] == ["compare"]


def test_look_again_reads_files_that_were_read_before(library: _Library) -> None:
    broken = library.root / "A/Broken.mp3"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"not audio" * 4_000)
    library.register(broken, duration_seconds=200.0)
    library.add("A/Song.flac", joined(silence(5), song(1, 100)))
    assert library.find()["unreadable"] == 1
    with library.sessions() as session:
        assert AudioTrimRepository(session).not_read() == [1]
    result = library.find()
    assert (result["read"], result["reused"], library.read) == (0, 2, [])
    finder = TrimFinder(
        library.sessions,
        FindOptions(ffmpeg(), 1),
        after_read=lambda path: library.read.append(Path(path).name),
    )
    result = finder.run([1, 2], again=True)
    assert (result["read"], result["reused"], result["found"]) == (2, 0, 1)
    assert set(library.read) == {"Broken.mp3", "Song.flac"}


# -- findings that are out of date -----------------------------------------------------------------


def test_the_other_copy_must_still_be_there(library: _Library) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(), **_SONG)
    copy = library.add("Album/Made Up.flac", _finished(41), **_SONG)
    library.fingerprint()
    library.find()
    assert [found["copy_path"] for found in library.findings()] == [str(copy)]
    with library.sessions.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(copy))
            .values(status="unavailable")
        )
    assert library.findings() == []
    # The next look judges the file without it.
    library.find()
    assert [found["copy_path"] for found in library.findings()] == [None]


def test_a_dismissal_stays_with_the_sound(library: _Library) -> None:
    """Another name, other tags and another time are no other song."""

    import mutagen.flac

    path = library.add("A/Song.flac", _with_silence(5, 0, 5), title="Song")
    library.find()
    (found,) = library.findings()
    with library.sessions.begin() as session:
        AudioTrimRepository(session).set_state([found["id"]], "dismissed")

    tagged = mutagen.flac.FLAC(path)
    tagged["title"] = "Another title that needs more room than the old one " * 400
    tagged.save()
    library.register(path, title="Another title")
    result = library.find()
    assert (result["found"], result["still_dismissed"]) == (0, 1)

    new = path.with_name("02 Song.flac")
    path.rename(new)
    with library.sessions.begin() as session:
        row = session.scalars(select(InventoryRecordModel)).one()
        row.path, row.normalized_path = str(new), normalize_path(new)
    result = library.find()
    assert (result["found"], result["still_dismissed"]) == (0, 1)
    assert library.findings() == []
    # Brought back, it is proposed again and stays so.
    (kept,) = library.findings(state="dismissed")
    assert kept["path"] == str(new)
    with library.sessions.begin() as session:
        AudioTrimRepository(session).set_state([kept["id"]], "new")
    assert library.find()["found"] == 1
    # Other music under the same name is another matter.
    with library.sessions.begin() as session:
        AudioTrimRepository(session).set_state([kept["id"]], "dismissed")
    library.add("A/02 Song.flac", _with_silence(6, 0, 5), title="Song")
    assert library.find()["found"] == 1


def test_a_second_copy_of_a_dismissed_song_is_judged_for_itself(library: _Library) -> None:
    library.add("A/Song.flac", _with_silence(5, 0, 5), title="Song")
    library.find()
    with library.sessions.begin() as session:
        AudioTrimRepository(session).set_state([library.findings()[0]["id"]], "dismissed")
    library.add("B/Song.flac", _with_silence(5, 0, 5), title="Song")
    result = library.find()
    assert (result["found"], result["still_dismissed"]) == (1, 1)


def test_nothing_is_said_about_a_song_before_its_whole_album_was_looked_at(
    library: _Library,
) -> None:
    whole = joined(*(song(seed, 80) for seed in (7, 8, 9, 10)), silence(9))
    places = [0, 80, 160, 240, 329]
    paths = [
        library.add(
            f"Album/0{number}.flac",
            whole[places[number - 1] * RATE : places[number] * RATE],
            title=f"Part {number}",
            album="Album",
            track_number=number,
        )
        for number in (1, 2, 3, 4)
    ]
    library.find()
    assert library.findings() == []
    for path in paths[:3]:
        os.utime(path, ns=(5_000_000_000, 5_000_000_000))
        library.register(path, duration_seconds=80.0)
    read: list[str] = []
    finder = TrimFinder(library.sessions, FindOptions(ffmpeg(), 1), after_read=read.append)
    result = finder.run([4], is_cancelled=lambda: len(read) >= 1)
    assert result["cancelled"] and library.findings() == []
    # One of its tracks cannot be read this time: that is said, and nothing is decided.
    paths[1].write_bytes(b"other bytes")
    result = TrimFinder(library.sessions, FindOptions(ffmpeg(), 1)).run([4])
    assert (result["found"], result["not_checked"]) == (0, 1)
    assert "its album" in result["problems"][0]["message"]
    assert library.findings() == []


# -- sounds in the silence -------------------------------------------------------------------------


def _note(seconds: float, level_db: float) -> Audio:
    import numpy as np

    time = np.arange(round(seconds * RATE)) / RATE
    chord = sum(
        (np.sin(2 * np.pi * 220 * share * time + share) for share in (1, 1.25, 1.5, 2)),
        np.zeros(len(time)),
    )
    result: Audio = chord / np.sqrt(np.mean(chord**2)) * 10 ** (level_db / 20)
    return result


@pytest.mark.parametrize("suffix", ["flac", "mp3"])
def test_quiet_music_and_a_last_chord_are_never_cut(library: _Library, suffix: str) -> None:
    body = song(1, 60)
    library.add(f"A/Last chord.{suffix}", joined(body, silence(3), _note(0.2, -12)))
    library.add(f"A/First chord.{suffix}", joined(_note(0.2, -12), silence(3), body))
    library.add(f"A/Held chord.{suffix}", joined(_note(12, -62), body))
    library.add(f"A/Quiet piece.{suffix}", joined(_note(8, -87), body * 0.01))
    library.find()
    assert library.findings() == []


def test_a_click_in_the_silence_is_to_be_checked(library: _Library) -> None:
    import numpy as np

    pop = np.random.default_rng(3).standard_normal(150) * 0.2
    library.add("A/Song.flac", joined(silence(3), pop, silence(2), song(1, 60)))
    library.find()
    (found,) = library.findings()
    assert found["confidence"] == "check"
    assert found["keep_from"] / RATE == pytest.approx(4.5, abs=0.02)


@pytest.mark.parametrize("rate", [44_100, 22_050, 11_025])
def test_the_cut_lies_where_it_says_after_a_long_silence(library: _Library, rate: int) -> None:
    music, before = song(1, 30, rate=rate), round(200 * rate)
    quiet = silence(200, rate=rate)
    for name, audio in (("Start", joined(quiet, music)), ("End", joined(music, quiet))):
        path = library.root / f"{name}.flac"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_song(path, audio, rate=rate)
        library.register(path, duration_seconds=len(audio) / rate)
    library.find()
    end, start = library.findings()
    assert (before - start["keep_from"]) / rate == pytest.approx(0.5, abs=0.011)
    assert (end["keep_to"] - len(music)) / rate == pytest.approx(0.5, abs=0.011)


# -- radio recordings ------------------------------------------------------------------------------

_SONG = {"title": "Made Up", "artist": "Nobody"}


def _finished(seed: int) -> Audio:
    return joined(silence(0.3), faded(song(seed, 139.7), end=5))


def _cut_late(seed: int = 41, *, late: float = 9.0, short: float = 14.0) -> Audio:
    """The last seconds of one song, a short pause, then another that stops too early."""

    return joined(
        song(seed + 100, late - 0.4),
        silence(0.4),
        _finished(seed)[: round((140 - short) * RATE)],
    )


def _radio_folder(
    library: _Library, *, late: float = 9.0, short: float = 14.0, tags: Sequence[str] = ("",) * 3
) -> list[Path]:
    """Three songs that were cut late by as much, each with a clean copy; answers the copies."""

    copies = []
    for seed, tag in zip((41, 42, 43), tags, strict=True):
        song_ = {"title": f"Made Up {seed}", "artist": "Nobody"}
        audio = _cut_late(seed, late=late, short=short)
        library.add(f"Radio/{seed}.mp3", audio, tag=tag, **song_)
        copies.append(library.add(f"Album/{seed}.flac", _finished(seed), **song_))
    library.fingerprint()
    return copies


@pytest.mark.parametrize(
    "tags",
    [
        ("", "", ""),
        # What a recorder writes, an act that promotes itself, and a label.
        (
            "encoded_by=StreamRipper 1.64",
            "comment=Hear us on Jango Radio and TuneIn!",
            "publisher=Replay Music",
        ),
    ],
)
def test_songs_that_are_late_together_are_a_question_whatever_their_tags_say(
    library: _Library, tags: tuple[str, ...]
) -> None:
    """Songs of an album with openings of their own and cold ends look just like this."""

    copies = _radio_folder(library, tags=tags)
    result = library.find()
    assert (result["radio_check"], result["problems"]) == ("done", [])
    assert (result["found"], result["by_confidence"]) == (3, {"check": 3})
    assert result["by_reason"] == {"previous_song": 3, "compare": 3}
    findings = library.findings()
    assert [found["copy_path"] for found in findings] == [str(copy) for copy in copies]
    for found in findings:
        assert (found["offer"], found["start_reason"], found["end_reason"]) == (
            "compare",
            "previous_song",
            None,
        )
        # In the pause: after the other song's last sound and before this one's first.
        assert 8.6 <= found["keep_from"] / RATE <= 9.31
        assert any("differ from their copies" in why for why in found["evidence"]["reasons"])
    # A look at one of them alone finds the same, from what is kept about the others.
    with library.sessions() as session:
        (one,) = session.scalars(
            select(InventoryRecordModel.id).where(InventoryRecordModel.path == findings[0]["path"])
        )
    again = TrimFinder(library.sessions, FindOptions(ffmpeg(), 1)).run([one])
    assert (again["found"], again["by_confidence"]) == (1, {"check": 1})


def test_the_neighbours_speak_for_a_song_wherever_they_are_in_a_large_folder(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _radio_folder(library)
    monkeypatch.setattr(audio_trim_find, "_LARGEST_BATCH", 1)
    library.find()
    for found in library.findings():
        assert any(
            why.startswith("2 other songs of its folder") for why in found["evidence"]["reasons"]
        )
    assert len(library.findings()) == 3


def test_recordings_of_the_right_length_are_shown_and_never_cut(library: _Library) -> None:
    _radio_folder(library, late=12, short=12, tags=("encoded_by=StreamRipper",) * 3)
    result = library.find()
    assert result["by_reason"] == {"compare": 3}
    for found in library.findings(confidences=("check",)):
        assert (found["offer"], found["start_reason"], found["end_reason"]) == (
            "compare",
            None,
            None,
        )
        assert "as long as the other copy" in found["evidence"]["reasons"][1]


def test_two_files_alone_only_ask_to_be_compared(library: _Library) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(), **_SONG, bitrate=128_000)
    copy = library.add("Album/Made Up.flac", _finished(41), **_SONG, bitrate=900_000)
    library.fingerprint()
    library.find()
    (found,) = library.findings()
    assert (found["confidence"], found["offer"]) == ("check", "compare")
    assert found["copy_path"] == str(copy)


def _after_a_talk(*, short: float) -> Audio:
    """Twelve seconds of a presenter, then the song, which stops this much too early."""

    return joined(talk(3, 11.4), silence(0.3), _finished(41)[: round((140 - short) * RATE)])


@pytest.mark.parametrize(
    ("known", "sentence"),
    [
        (
            140.0,
            "This file starts with about 12 s of something else and ends about 12 s early. The "
            "other copy is complete.",
        ),
        (
            None,
            "This file starts with about 12 s that the other copy doesn't have, and ends about 12 "
            "s earlier. BeatNeat can't tell which of the two is complete.",
        ),
    ],
)
def test_a_presenter_before_a_song_cut_late_is_shown_and_never_cut(
    library: _Library, monkeypatch: pytest.MonkeyPatch, known: float | None, sentence: str
) -> None:
    library.add("Radio/Made Up.mp3", _after_a_talk(short=12), **_SONG)
    copy = library.add("Album/Made Up.flac", _finished(41), **_SONG)
    if known is not None:
        with library.sessions() as session:
            tracks = list(session.scalars(select(InventoryRecordModel.id)))
        monkeypatch.setattr(
            audio_trim_find, "recording_ids", lambda _session, _few: dict.fromkeys(tracks, "one")
        )
        monkeypatch.setattr(
            audio_trim_find, "recording_seconds", lambda _session, _ids: {"one": known}
        )
    library.fingerprint()
    result = library.find()
    (found,) = library.findings()
    assert (found["confidence"], found["offer"], found["copy_path"]) == (
        "check",
        "compare",
        str(copy),
    )
    assert (found["start_reason"], found["end_reason"]) == (None, None)
    assert (found["keep_from"], found["keep_to"]) == (0, found["total_samples"])
    assert found["evidence"]["reasons"][0] == sentence
    assert result["by_reason"] == {"compare": 1}
    assert len(library.findings(reasons=("compare",))) == 1
    assert library.findings(reasons=("silence", "previous_song")) == []
    # Other tags make it another file of the same length, and no trimmed one.
    path = Path(found["path"])
    os.utime(path, ns=(7_000_000_000, 7_000_000_000))
    library.register(path, duration_seconds=found["total_samples"] / RATE)
    assert library.findings(state="trimmed") == []


def test_a_spoken_intro_the_other_copy_has_not_stays_unmentioned(library: _Library) -> None:
    library.add("Album/Made Up.flac", _after_a_talk(short=0), **_SONG)
    library.add("Hits/Made Up.flac", _finished(41), **_SONG)
    library.fingerprint()
    result = library.find()
    assert library.findings() == []
    assert [item["reason"] for item in result["left_alone"]] == ["spoken_intro"]


@pytest.mark.parametrize(
    ("title", "other"),
    [("Made Up (Extended Mix)", "Made Up (Radio Edit)"), ("Made Up", "Made Up - Intro")],
)
def test_another_version_holds_a_file_whatever_else_speaks_for_it(
    library: _Library, title: str, other: str
) -> None:
    library.add("Radio/A.mp3", _cut_late(), artist="Nobody", title=title)
    library.add("Hits/B.flac", _finished(41), artist="Nobody", title=other)
    library.fingerprint()
    result = library.find()
    assert library.findings() == []
    assert [item["reason"] for item in result["left_alone"]] == ["other_version"]


def test_a_copy_that_lost_its_first_seconds_is_never_the_one_to_keep(library: _Library) -> None:
    """The good file starts on its first beat, has a short stop after 12 s and ends cold."""

    body = joined(song(90, 11.6), silence(0.4), song(41, 150))
    library.add("Good/Song.flac", body[: 152 * RATE], **_SONG)
    library.add("Damaged/Song.mp3", joined(silence(0.1), faded(body[12 * RATE :], end=6)), **_SONG)
    library.fingerprint()
    library.find()
    assert library.findings() == []


@pytest.mark.parametrize(
    ("long", "short", "held"),
    [
        ("Made Up (Extended Mix)", "Made Up (Radio Edit)", "other_version"),
        ("Made Up", "Made Up", "longer_version"),
    ],
)
def test_an_extended_mix_is_not_a_recording_of_the_single(
    library: _Library, long: str, short: str, held: str
) -> None:
    body = song(41, 150)
    mix = joined(song(90, 24), body, song(91, 24))
    library.add("Club/Extended.mp3", mix, "cbr320", artist="Nobody", title=long)
    single = joined(silence(0.3), body, silence(0.5))
    library.add("Hits/Edit.mp3", single, "cbr320", artist="Nobody", title=short)
    library.fingerprint()
    result = library.find()
    assert library.findings() == []
    assert held in {item["reason"] for item in result["left_alone"]}


@pytest.mark.parametrize("with_copy", [True, False])
def test_a_hidden_track_stays(library: _Library, with_copy: bool) -> None:
    body = joined(silence(0.3), faded(song(41, 150), end=5))
    library.add("Album/Last.flac", joined(body, silence(4), song(91, 30)), **_SONG)
    if with_copy:
        library.add("Hits/Song.flac", body, **_SONG)
        library.fingerprint()
    library.find()
    assert library.findings() == []


def test_the_length_protects_a_file_without_another_copy(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(late=12, short=12), **_SONG)
    with library.sessions() as session:
        (track,) = session.scalars(select(InventoryRecordModel.id))
    monkeypatch.setattr(audio_trim_find, "recording_ids", lambda _session, _few: {track: "made up"})
    monkeypatch.setattr(
        audio_trim_find, "recording_seconds", lambda _session, _ids: {"made up": 140.0}
    )
    library.find()
    assert library.findings() == []


def test_without_a_copy_it_is_only_ever_to_be_checked(library: _Library) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(), **_SONG)
    library.find()
    (found,) = library.findings()
    assert (found["confidence"], found["copy_path"]) == ("check", None)
    assert found["start_reason"] == "previous_song"


@pytest.mark.parametrize(
    "facts",
    [
        {"title": "Made Up (Live)"},
        {"album": "Live at the Hall"},
        {"title": "Made Up Medley"},
        {"album": "Radio Megamix"},
    ],
)
def test_live_songs_and_medleys_are_left_alone(library: _Library, facts: dict[str, str]) -> None:
    library.add("Radio/Made Up.mp3", _cut_late(), **{**_SONG, **facts})
    library.find()
    assert library.findings() == []


def test_a_start_that_two_copies_share_belongs_to_the_song(library: _Library) -> None:
    """Two rips of the album version beside the single that begins later."""

    lead = song(141, 9)
    long = joined(lead, _finished(41)[: 126 * RATE])
    library.add("One/Made Up.mp3", long, "cbr128", **_SONG, bitrate=128_000)
    library.add("Two/Made Up.mp3", long, "vbr0", **_SONG, bitrate=250_000)
    library.add("Single/Made Up.flac", _finished(41), **_SONG)
    library.fingerprint()
    library.find()
    assert library.findings() == []


def test_applause_before_the_song_is_not_another_song(library: _Library) -> None:
    library.add("Radio/Made Up.mp3", joined(crowd(1, 9), _finished(41)[: 126 * RATE]), **_SONG)
    library.add("Album/Made Up.flac", _finished(41), **_SONG)
    library.fingerprint()
    library.find()
    assert library.findings() == []


def test_without_the_add_on_silence_is_found_and_the_rest_is_said(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audio_trim_find, "analysis_available", lambda: False)
    library.add("A/Song.flac", _with_silence(50, 4, 0), title="Song")
    library.add("Radio/Made Up.mp3", _cut_late(), **_SONG)
    result = library.find()
    assert [item["start_reason"] for item in library.findings()] == ["silence"]
    assert result["radio_check"] == "needs_addon"
    assert "add-on" in result["radio_check_message"]


def test_the_kept_documents_come_back_as_they_were(library: _Library) -> None:
    path = library.add("Radio/Made Up.mp3", _cut_late(), **_SONG)
    facts = path.stat()
    snapshot = audio_trim_reads.FileSnapshot(str(path), facts.st_size, facts.st_mtime_ns)
    outcome, edges = audio_trim_reads.read_file_edges(
        audio_trim_reads.EdgeJob(snapshot, 135.0), ffmpeg=ffmpeg()
    )
    assert outcome == "read"
    start = audio_trim_reads.kept_edge(edges, "start")
    assert start.abrupt
    assert start.pauses[0] == pytest.approx((8.6, 9.3), abs=0.1)
    outcome, exact = audio_trim_reads.read_exactly(
        audio_trim_reads.ExactJob(snapshot, pauses_start=start.pauses), ffmpeg=ffmpeg()
    )
    assert (outcome, exact["asked"]) == ("read", ["pauses"])
    evidence = audio_trim_reads.kept_evidence(exact["edges"])
    assert evidence is not None and evidence[0].change is not None
    assert audio_trim_reads.kept_evidence(None) is None
    gone = audio_trim_reads.FileSnapshot(str(path), facts.st_size + 1, facts.st_mtime_ns)
    assert audio_trim_reads.read_exactly(audio_trim_reads.ExactJob(gone), ffmpeg="none") == (
        "changed",
        {},
    )
