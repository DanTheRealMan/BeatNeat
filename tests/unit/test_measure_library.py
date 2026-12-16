"""0.8.10: the read-only Library and Duplicates timing script (scripts/measure_library.py).

The script opens an inventory database strictly read-only (``mode=ro&immutable=1``, ``PRAGMA
query_only``) and times the Library header's counts, the first pages, the search, the sorts and
the Duplicates reads with the window's own code. A synthetic library and database only; the test
checks the database is not written. The process guard (no file off drive C: but the database, no
program, no network) is checked as a function: installing it would bind the whole test process.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1
from scripts import measure_library as measure

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


def _mp3(path: Path, *, title: str, marker: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["The B-52's"]))
    tags.add(TALB(encoding=3, text=["Cosmic Thing"]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=400, kbps=128))
    audio[200 : 200 + len(marker)] = marker
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_guard_refuses_files_off_drive_c_but_the_database() -> None:
    guard = measure.Guard(r"D:\perf\inventory.sqlite3")

    assert not guard.forbidden(r"D:\perf\inventory.sqlite3")
    assert not guard.forbidden(r"d:/perf/INVENTORY.sqlite3")
    assert not guard.forbidden(r"C:\Users\someone\AppData\Local\Temp\x.json")
    assert not guard.forbidden("relative/file.txt")
    assert not guard.forbidden(3)  # a file descriptor
    assert guard.forbidden(r"M:\Music\song.mp3")
    assert guard.forbidden(r"D:\Backup\Music\song.mp3")
    assert guard.forbidden(r"\\nas\music\song.mp3")
    assert guard.forbidden(r"\\?\M:\Music\song.mp3")
    assert not guard.forbidden(r"\\?\C:\Temp\x")
    with pytest.raises(PermissionError, match="off drive C:"):
        guard.check("open", r"M:\Music\song.mp3")
    assert guard.refused == {"open": 1}


def test_a_small_library_is_measured_and_its_database_never_written(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    try:
        service.add_root(music)
        first = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
        shutil.copy2(first, music / "A" / "Love Shack-Copy(1).mp3")
        _mp3(music / "B" / "Roam.mp3", title="Roam", marker=b"ROAM")
        service.scan(roots=[music])
        database = Path(service.paths.database_path)
    finally:
        service.close()
    before = _sha(database)

    timings, facts = measure.measure(str(database), repeat=1, search="love")

    by_label = {timing.label: timing for timing in timings}
    assert by_label["header: all counts"].detail.startswith("3 scanned")
    assert by_label["page: State Any state"].detail == "3 of 3 rows"
    assert by_label["page: Format MP3"].detail == "3 of 3 rows"
    assert by_label["search: one word"].detail == "2 of 2 rows"
    assert {"sort: Year ascending", "sort: Length descending", "sort: Format ascending"} <= set(
        by_label
    )
    assert by_label["duplicates: group read"].detail.startswith("1 groups (1 removable)")
    assert by_label["duplicates: one group's details"].detail == "2 copies, 1 group(s)"
    assert by_label["rail: Duplicates count (now: the page's group count)"].detail.startswith(
        "1 groups"
    )
    # The Albums view: the index read, its journals and the in-memory chips and sorts.
    assert by_label["albums: index read"].detail.startswith("1 albums from 3 tracks")
    assert by_label["albums: first grid"].detail.startswith("1 albums need attention")
    assert by_label["albums: chip all (in memory)"].detail == "1 albums"
    assert "albums: sort year descending (in memory, first and kept)" in by_label
    assert facts["albums"]["counts"]["all"] == 1 and facts["albums"]["tracks"] == 3
    assert "Cosmic Thing" not in str(facts)
    assert all(timing.seconds for timing in timings)
    assert facts["inventory_records"] == 3 and facts["library_folders"] == 1
    assert _sha(database) == before

    only, _facts = measure.measure(
        str(database), repeat=1, search="love", sections=frozenset({"library"})
    )
    assert not any(timing.label.startswith(("duplicates", "albums")) for timing in only)


def test_the_duplicates_parts_and_page_outcomes_are_measured(tmp_path: Path) -> None:
    """0.8.12: ``--phases`` times the audit's parts run by run and ``--outcome-pages`` hashes a
    page's outcome (counts and hashes only); the patched functions are restored."""

    from beatneat.application import duplicate_copies
    from beatneat.automation import duplicate_copy_operations

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    try:
        service.add_root(music)
        first = _mp3(music / "A" / "Love Shack.mp3", title="Love Shack", marker=b"LOVE")
        shutil.copy2(first, music / "A" / "Love Shack-Copy(1).mp3")
        service.scan(roots=[music])
        database = Path(service.paths.database_path)
    finally:
        service.close()
    before = _sha(database)
    run_audit = duplicate_copy_operations.run_audit
    statuses = duplicate_copies.TagHistory.statuses

    _timings, facts = measure.measure(
        str(database),
        repeat=2,
        search="love",
        sections=frozenset({"duplicates"}),
        phases=True,
        outcome_pages=[0, 200],
    )

    runs = facts["duplicates_phases"]
    assert len(runs) == 2 and all(run["seconds"] > 0 for run in runs)
    parts = runs[0]["phases"]
    assert parts["load: rows"]["calls"] == 1 and parts["compare: page and context"]["calls"] >= 1
    assert parts["fingerprints: compare"]["calls"] == 0
    assert set(parts["documents"]) == {"calls", "wall_seconds", "cpu_seconds"}
    first_page, empty_page = facts["duplicates_outcomes"]
    assert first_page["offset"] == 0 and first_page["groups"] == 1
    assert first_page["removable"] == 1 and first_page["statuses"] == {"copies": 1}
    assert len(first_page["decisions_sha"]) == 16 and len(first_page["items_sha"]) == 16
    assert empty_page["groups"] == 0
    # Nothing but counts and hashes: no path or title.
    assert "Love Shack" not in str(facts) and str(music) not in str(facts)
    assert duplicate_copy_operations.run_audit is run_audit
    assert duplicate_copies.TagHistory.statuses is statuses
    assert _sha(database) == before


def test_a_page_outcome_hashes_decisions_apart_from_the_words() -> None:
    item = {
        "group_id": "dup-1",
        "status": "copies",
        "members": [{"path": "b", "integrity_checked": {"reused": True}}, {"path": "a"}],
        "kept_path": "b",
        "kept_paths": ["b"],
        "kept_by": "ranking",
        "remove_paths": ["a"],
        "removable": True,
        "not_removable": [],
        "reasons": [],
        "kept_because": "Higher bit rate.",
    }
    outcome = measure.page_outcome({"items": [item], "summary": {}})
    reworded = measure.page_outcome(
        {"items": [{**item, "kept_because": "Other words."}], "summary": {}}
    )
    fresher = measure.page_outcome(
        {
            "items": [{**item, "members": [{"path": "b"}, {"path": "a"}]}],
            "summary": {},
        }
    )
    assert outcome["decisions_sha"] == reworded["decisions_sha"]
    assert outcome["items_sha"] != reworded["items_sha"]
    # How fresh an integrity verdict is does not change the outcome's hashes.
    assert outcome == fresher


def test_the_cover_facts_reads_are_measured_with_and_without_the_table(tmp_path: Path) -> None:
    """Part AF: ``--only cover_facts`` times the cover facts reads on a copy with the table, and
    the parts that do not need it on an older copy; the database is never written."""

    import sqlite3

    from tests.unit.automation.cover_facts_support import picture, track

    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    try:
        track(music / "A" / "01.mp3", title="One", cover=picture(400, seed=1))
        track(music / "A" / "02.mp3", title="Two", cover=picture(400, seed=2))
        track(music / "B" / "01.mp3", title="Solo", album="Other")
        service.add_root(music)
        service.scan(roots=[music])
        database = Path(service.paths.database_path)
    finally:
        service.close()
    before = _sha(database)

    timings, facts = measure.measure(
        str(database), repeat=1, search="love", sections=frozenset({"cover_facts"})
    )

    by_label = {timing.label: timing for timing in timings}
    assert by_label["cover facts: Library scope count"].detail == "3 tracks, 2 with a picture"
    assert by_label["cover facts: the summary's album grouping"].detail == "2 albums"
    assert by_label["cover facts: coverage"].detail == "3 of 3 tracks"  # recorded by the scan
    assert by_label["cover facts: every album summarized"].detail == "2 albums, 1 mixed"
    assert by_label["cover facts: the read's selection"].detail == "0 files to read"
    assert facts["cover_facts"] == {
        "cover_facts_table": True,
        "tracks_in_scope": 3,
        "tracks_with_an_embedded_picture": 2,
        "library_albums": 2,
    }
    assert not any(timing.label.startswith(("header", "duplicates")) for timing in timings)
    assert _sha(database) == before

    # An older copy (no cover_facts table yet): only the parts that do not need it.
    older = tmp_path / "older.sqlite3"
    shutil.copy2(database, older)
    connection = sqlite3.connect(older)
    try:
        connection.execute("DROP TABLE cover_facts")
        connection.commit()
    finally:
        connection.close()
    timings, facts = measure.measure(
        str(older), repeat=1, search="love", sections=frozenset({"cover_facts"})
    )
    assert [timing.label for timing in timings] == [
        "cover facts: Library scope count",
        "cover facts: the selection's identities",
        "cover facts: the summary's album grouping",
    ]
    assert facts["cover_facts"]["cover_facts_table"] is False
