"""Activity's row of songs that BeatNeat added to playlists (0.9.13). Made-up journals only."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from tests import program_journals as made
from tests.program_journals import Added

from beatneat.application.activity_feed import (
    FILL_DETAIL_LIMIT,
    ActivityEntry,
    clear_fact_cache,
    read_activity,
    read_activity_detail,
)
from beatneat.application.program_activity import PROGRAM_UNDO_OPERATIONS, read_program_changes
from beatneat.automation.service import entry_document
from beatneat.db.engine import create_database, create_session_factory

RUN = "d" * 32
OPERATION = PROGRAM_UNDO_OPERATIONS["playlist_addition"]


@pytest.fixture
def library(tmp_path: Path) -> Iterator[made.Factory]:
    engine = create_database(tmp_path / "library.sqlite3")
    clear_fact_cache()
    yield create_session_factory(engine)
    engine.dispose()


def _rows(library: made.Factory, chosen: str = "everything") -> list[ActivityEntry]:
    rows = read_activity(library, activity_filter=chosen).entries
    return [row for row in rows if row.source == "playlist_addition"]


def test_one_addition_is_one_row_with_what_stayed_out(library: made.Factory) -> None:
    [addition], take_back = made.added_songs(library, Added(songs=3, already=2, unknown=1))
    [row] = _rows(library)
    assert row.title == "Added 3 songs to Road Songs"
    assert row.detail == (
        "Plex · 2 songs were already there · 1 song stayed out because the program doesn't know it"
    )
    assert (row.outcome, row.undo_operation, row.undo_operation_id) == ("done", OPERATION, addition)
    assert row.undo_parts == ()
    for filters in ("plex", "tools"):
        assert [found.key for found in _rows(library, filters)] == [row.key]
    assert _rows(library, "file_changes") == []

    take_back(addition)
    [row] = _rows(library)
    assert (row.outcome, row.undo_operation_id) == ("undone", None)


def test_same_second_clicks_follow_journal_order(
    library: made.Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.db.playlist_additions.time", lambda: 1_800_000_000)
    made.added_songs(library, Added(name="First"), run="f" * 32)
    made.added_songs(library, Added(name="Second"), Added(name="Third"), run="a" * 32)
    latest, earlier = _rows(library)
    assert latest.title == "Added songs to 2 playlists"
    assert earlier.title == "Added 3 songs to First"


def test_one_click_for_several_playlists_is_one_row(library: made.Factory) -> None:
    made.added_songs(library, Added(name="Before"))
    additions, take_back = made.added_songs(
        library,
        Added(songs=2),
        Added("jellyfin", "Rain", 1, already=1),
        Added("file", "Car.m3u8", 2),
        run=RUN,
    )
    row, other = _rows(library)
    assert other.title == "Added 3 songs to Before"
    assert row.title == "Added songs to 3 playlists"
    assert row.detail == (
        "Road Songs (Plex): 2 songs · Rain (Jellyfin): 1 song · "
        "Car.m3u8 (Playlist file): 2 songs · 1 song was already there"
    )
    assert row.undo_operation_id is None
    assert [part.operation_id for part in row.undo_parts] == additions
    assert [track.title for track in row.tracks] == [
        "Road Songs (Plex)",
        "Rain (Jellyfin)",
        "Car.m3u8 (Playlist file)",
    ]

    take_back(additions[0])
    row = _rows(library)[0]
    assert row.outcome != "undone"
    assert [part.operation_id for part in row.undo_parts] == additions[1:]
    take_back(additions[1])
    # One of them is left: the row has its Undo.
    row = _rows(library)[0]
    assert (row.undo_operation_id, row.undo_parts) == (additions[2], ())
    take_back(additions[2])
    assert _rows(library)[0].outcome == "undone"


def test_the_details_name_each_song_and_each_playlists_undo(library: made.Factory) -> None:
    additions, take_back = made.added_songs(
        library, Added(songs=1, already=1, unknown=1, short=1), Added("kodi", "Rain", 1), run=RUN
    )
    take_back(additions[1])
    detail = read_activity_detail(library, _rows(library)[0])
    assert [(track.title, track.detail) for track in detail.tracks] == [
        ("Rain 01.mp3", "Road Songs (Plex) · Added"),
        ("Rain 02.mp3", "Road Songs (Plex) · Didn't arrive"),
        ("Known 01.mp3", "Road Songs (Plex) · Already there"),
        ("Other 01.mp3", "Road Songs (Plex) · Stayed out. The program doesn't know this song"),
        ("Rain 01.mp3", "Rain (Kodi) · Added"),
    ]
    assert [(item.operation_id, item.undone) for item in detail.undo_items] == [
        (additions[0], False),
        (additions[1], True),
    ]


def test_the_songs_of_a_long_addition_come_a_part_at_a_time(library: made.Factory) -> None:
    made.added_songs(library, Added(songs=1_200))
    [row] = _rows(library)
    names: list[str] = []
    while True:
        part = read_activity_detail(library, replace(row, detail_offset=len(names)))
        assert (part.track_count, part.track_offset) == (1_200, len(names))
        assert 0 < len(part.tracks) <= FILL_DETAIL_LIMIT
        names += [track.title for track in part.tracks]
        if len(names) >= 1_200:
            break
    assert names == [f"Rain {n:02}.mp3" for n in range(1, 1_201)]


@pytest.mark.parametrize(
    ("one", "undo", "outcome", "words", "undoable"),
    [
        (Added(outcome=None), None, "partial", "checks it at the next start", False),
        (Added(songs=0, outcome="changed"), None, "partial", "can't tell which songs", False),
        (Added(songs=2, short=1), None, "done", "1 song didn't arrive", True),
        (Added(), "changed", "partial", "", True),
        (Added("jriver"), "short", "partial", "", True),
        (Added(), "unchanged", "done", "Plex", True),
        (Added(), None, "done", "Plex", True),
    ],
)
def test_what_the_row_says_of_an_addition_that_is_not_whole(
    library: made.Factory,
    one: Added,
    undo: str | None,
    outcome: str,
    words: str,
    undoable: bool,
) -> None:
    [addition], take_back = made.added_songs(library, one)
    if undo is not None:
        take_back(addition, undo)
    [row] = _rows(library)
    assert (row.outcome == "done") == (outcome == "done"), row
    assert words in row.detail
    assert (row.undo_operation_id == addition) == undoable


@pytest.mark.parametrize("outcome", [None, "short"])
def test_an_undo_that_stopped_is_offered_again(library: made.Factory, outcome: str | None) -> None:
    [addition], take_back = made.added_songs(library, Added("jriver"))
    take_back(addition, outcome)
    [row] = _rows(library)
    assert row.undo_operation_id == addition and row.outcome not in {"done", "undone"}
    assert "Songs can be missing from the playlist until the Undo is finished" in row.detail
    assert "Undo again to finish it" in row.detail


def test_an_addition_that_changed_nothing_has_no_row(library: made.Factory) -> None:
    made.added_songs(library, Added(songs=0, outcome="unchanged"))
    made.added_songs(library, Added("kodi", songs=0, outcome="changed"))
    assert _rows(library) == []


def test_a_new_addition_and_its_undo_are_read_at_once(library: made.Factory) -> None:
    assert not read_program_changes(library, limit=200)
    [first], take_back = made.added_songs(library)
    assert [change.change_id for change in read_program_changes(library, limit=200)] == [first]
    take_back(first)
    [change] = read_program_changes(library, limit=200)
    assert change.state == "undone"


def test_the_automation_tools_get_the_same_row(library: made.Factory) -> None:
    [addition], _undo = made.added_songs(library)
    [row] = _rows(library)
    document = entry_document(row)
    assert document["title"] == "Added 3 songs to Road Songs"
    assert document["undo_operation"] == OPERATION
    assert document["undo_operation_id"] == addition
