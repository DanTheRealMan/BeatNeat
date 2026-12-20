"""0.8.64: Compare copies' read of the library pauses for a busy window throughout.

After a scan the desktop compares the library's copies on a worker thread. Its read made the
rows in one comprehension, sorted them with ``list.sort`` (the comparisons run in C holding the
interpreter lock) and built the look-alike clusters, the whole albums and the folders'
neighbours in loops with no pause point. Beside it each call of the window into Python waited
for the lock: on a synthetic library of 190,000 files a stand-in paint of 0.4 ms took 31-37 ms
while those loops ran, up to 190 ms. Each loop now asks ``gui_yield.pause_for_gui`` (a counter
here, named by the function that asked) and the long sorts are ``gui_yield.sort_pausing``. What
the read finds, and its order, are unchanged.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.application import duplicate_albums as album_rules
from beatneat.application import duplicate_copies, gui_yield, video_tracks
from beatneat.application.duplicate_copies import CopyRow
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain import duplicate_albums as albums


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Every pause asked for, by the function that asked."""

    asked: Counter[str] = Counter()

    def pause() -> None:
        asked[sys._getframe(1).f_code.co_name] += 1

    for module in (gui_yield, duplicate_copies, album_rules, video_tracks):
        # raising=False: before 0.8.64 two of these modules never paused (nothing to replace).
        monkeypatch.setattr(module, "pause_for_gui", pause, raising=False)
    return asked


def _row(record_id: int, path: str, title: str, track: int, album: str = "Alpha") -> CopyRow:
    return CopyRow(
        record_id=record_id,
        path=path,
        size_bytes=4_000_000 + record_id,
        modified_time_ns=record_id,
        title=title,
        artist="Band",
        album=album,
        album_artist="Band",
        track_number=track,
        track_total=5,
        disc_number=1,
        disc_total=1,
        date="2001",
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
        duration=200.0 + track,
        bitrate=320_000,
        sample_rate=44_100,
        channels=2,
        integrity_state="passed",
        integrity_findings=None,
        review_state="not_ready",
    )


def _library() -> list[CopyRow]:
    """Two whole copies of one five-track album in two folders and three loose files; in the
    order ``load_rows`` gives (by folded path)."""

    rows: list[CopyRow] = []
    for folder, first_id in (("C:\\Music\\Alpha", 1), ("C:\\Music\\alpha copy", 10)):
        for track in range(1, 6):
            path = f"{folder}\\{track:02d} Song {track}.mp3"
            rows.append(_row(first_id + track, path, f"Song {track}", track))
    # Numbered past the album, so no loose file has a song's duration (identical audio).
    rows.extend(
        _row(30 + index, f"C:\\Music\\Loose\\Other {index}.mp3", f"Other {index}", index + 6, "")
        for index in range(1, 4)
    )
    return sorted(rows, key=lambda row: (row.path.casefold(), row.record_id))


def test_the_rows_are_made_and_sorted_with_a_pause_for_each(
    tmp_path: Path, pauses: Counter[str]
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    tracks = [
        SeedTrack("Zeta" if index % 2 else "alpha", "Band", f"Song {index}", track=index)
        for index in range(1, 13)
    ]
    files = [
        tmp_path / ("b" if index % 3 else "A") / f"{13 - index:02d} Song {index}.mp3"
        for index in range(1, 13)
    ]
    seed_tracks(factory, tmp_path, tracks, files=files)

    rows = duplicate_copies.load_rows(factory)

    assert len(rows) == 12
    assert rows == sorted(rows, key=lambda row: (row.path.casefold(), row.record_id))
    assert pauses["load_rows"] == len(rows)  # one before each row is made
    # The sort: each key, each run of rows, each row merged.
    assert pauses["sort_pausing"] == 2 * len(rows) + 1


def test_the_look_alike_clusters_are_found_with_pauses_and_unchanged(
    pauses: Counter[str],
) -> None:
    rows = _library()

    clusters = duplicate_copies.candidate_clusters(rows, tolerance=2.0)

    # Each track's two copies, ordered by their first path; each cluster by folded path
    # ("alpha copy\" before "alpha\": a space sorts before the separator).
    assert [[row.record_id for row in cluster] for cluster in clusters] == [
        [track + 10, track + 1] for track in range(1, 6)
    ]
    assert pauses["candidate_clusters"] >= 2 * len(rows) + len(clusters)
    assert pauses["sort_pausing"] == 2 * len(clusters) + 1


def test_the_album_and_folder_indexes_pause_for_every_file_and_album(
    pauses: Counter[str],
) -> None:
    rows = _library()

    index = album_rules.AlbumIndex.from_rows(rows, min_tracks=4)
    folders = duplicate_copies.FolderIndex.from_rows(rows)

    assert sorted(unit.folder for unit in index.units.values()) == [
        "C:\\Music\\Alpha",
        "C:\\Music\\alpha copy",
    ]
    # The rules: each file, then each folder's album (two whole, the loose files have none).
    assert pauses["whole_album_units"] == len(rows) + 2
    # The index: each album, then each file.
    assert pauses["__init__"] == len(index.units) + len(rows)
    assert pauses["from_rows"] == len(rows)
    neighbours = folders.neighbours("C:\\Music\\Loose\\Other 1.mp3")
    assert neighbours is not None and neighbours.files == 3


def test_the_whole_album_rule_finds_the_same_albums_with_a_pause() -> None:
    tracks = [album_rules.album_track(row) for row in _library()]
    asked: list[int] = []

    with_pauses = albums.whole_album_units(tracks, min_tracks=4, pause=lambda: asked.append(1))

    assert with_pauses == albums.whole_album_units(tracks, min_tracks=4)
    assert len(with_pauses) == 2
    assert len(asked) == len(tracks) + 2


def test_the_video_track_candidates_pause_for_every_row(pauses: Counter[str]) -> None:
    rows = [*_library(), _row(50, "C:\\Music\\Clips\\clip.m4a", "Clip", 1)]

    found = video_tracks.VideoTrackIndex(None).candidates(rows)

    assert [row.record_id for row in found] == [50]
    assert pauses["candidates"] == len(rows)
