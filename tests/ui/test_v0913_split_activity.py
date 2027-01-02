"""0.9.13: Activity has one row and one Undo for all songs of an album that was split."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from beatneat.application.activity_feed import CHANGE_TRACK_LIMIT, read_activity
from beatneat.application.activity_feed import read_activity_detail as detail_of
from beatneat.application.split_activity import (
    BY_SPLIT,
    SPLIT_ALBUM,
    SPLIT_UNDO_OPERATION,
    SPLIT_WAITS,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.ui.activity_wiring import _RUN_UNDOS, tool_undo_spec
from beatneat.ui.home_activity import row_detail
from beatneat.ui.split_album_words import original_said, split_reason

RUN = "d" * 32
BIG = "M:\\Music\\Paper Boats\\Album.flac"
DONE = ("STAGED", "COMMITTED")


@pytest.fixture
def sessions(tmp_path: Path) -> Iterator[SessionFactory]:
    yield create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def song(factory: SessionFactory, number: int, songs: int, *states: str) -> None:
    entry = uuid4().hex
    started: dict[str, Any] = {
        "target": f"M:\\Music\\Paper Boats\\{number:03} - Song.flac",
        "backup": "R:\\Album.flac",
        "retire_source": False,
        "split": {"album": RUN, "songs": songs, "number": number},
    }
    events = [NewJournalEvent(entry, "STARTED", RUN, BIG, "Started.", started)]
    events += [NewJournalEvent(entry, state, RUN, BIG, f"{state}.", {}) for state in states]
    RepairJournal(factory, FORMAT_CONVERSION_SPEC).append_many(tuple(events))


def album(factory: SessionFactory, songs: int, *states: str) -> None:
    for number in range(1, songs + 1):
        song(factory, number, songs, *states)


def test_a_split_is_one_row_with_one_undo_for_all_its_songs(sessions: SessionFactory) -> None:
    songs = CHANGE_TRACK_LIMIT + 10
    album(sessions, songs, *DONE)
    (entry,) = read_activity(sessions).entries
    assert (entry.title, entry.source) == (f"Split an album into {songs} songs", SPLIT_ALBUM)
    assert entry.detail == (f"Paper Boats · Album.flac · {BY_SPLIT} · the big file was not changed")
    assert (entry.undo_operation, entry.undo_operation_id) == (SPLIT_UNDO_OPERATION, RUN)
    assert SPLIT_UNDO_OPERATION in _RUN_UNDOS
    assert "by you" not in row_detail(entry)
    # The question names every song that goes, also of an album longer than the list of a row.
    assert len(tool_undo_spec(entry).rows) == songs
    # No song has an Undo of its own.
    assert not detail_of(sessions, entry).undo_items


def test_an_undo_in_part_asks_only_for_the_songs_that_are_left(sessions: SessionFactory) -> None:
    song(sessions, 1, 3, *DONE)
    song(sessions, 2, 3, *DONE, "UNDO_STARTED", "UNDO_FAILED")
    song(sessions, 3, 3, *DONE, "UNDO_STARTED", "UNDONE")
    (entry,) = read_activity(sessions).entries
    assert entry.undo_operation == SPLIT_UNDO_OPERATION
    assert "1 undone since" in entry.detail and entry.in_part
    assert [track.title for track in entry.tracks] == ["001 - Song.flac", "002 - Song.flac"]


def test_a_split_that_was_undone_or_failed_offers_no_undo(sessions: SessionFactory) -> None:
    album(sessions, 3, *DONE, "UNDO_STARTED", "UNDONE")
    (entry,) = read_activity(sessions).entries
    assert (entry.title, entry.outcome) == ("Undid the split of an album into 3 songs", "undone")
    assert entry.undo_operation is None


def test_one_failed_song_means_that_the_split_stopped(sessions: SessionFactory) -> None:
    album(sessions, 2, "STAGED", "FAILED")
    song(sessions, 3, 3, "FAILED")
    (entry,) = read_activity(sessions).entries
    assert (entry.title, entry.outcome) == ("Splitting an album stopped", "failed")
    assert entry.undo_operation is None and entry.kind == "stopped"


def test_a_split_that_ended_in_the_middle_waits_for_the_next_start(
    sessions: SessionFactory,
) -> None:
    song(sessions, 1, 2, *DONE)
    song(sessions, 2, 2, "STAGED")
    (entry,) = read_activity(sessions).entries
    assert (entry.title, entry.outcome) == ("Splitting an album was interrupted", "interrupted")
    assert SPLIT_WAITS in entry.detail
    # BeatNeat settles it itself. Where it could not, the person can.
    assert entry.undo_operation is None


def test_songs_that_the_start_could_not_take_back_can_be_undone(sessions: SessionFactory) -> None:
    song(sessions, 1, 2, *DONE)
    song(sessions, 2, 2, "STAGED", "RECOVERY_REQUIRED")
    (entry,) = read_activity(sessions).entries
    assert entry.outcome == "interrupted"
    assert entry.undo_operation == SPLIT_UNDO_OPERATION


@pytest.mark.parametrize(
    ("original", "said", "as_asked"),
    [
        ({}, "", True),
        ({"state": "stays", "message": None}, "", True),
        (
            {"state": "moved", "message": None},
            "The big file and its cue sheet are in the recovery folder.",
            True,
        ),
        (
            {"state": "moved", "message": "The cue sheet stays: It changed."},
            "The big file is in the recovery folder. The cue sheet stays: It changed.",
            False,
        ),
        (
            {"state": "stays", "message": "The big file is in a playlist, so it stays."},
            "The big file is in a playlist, so it stays.",
            False,
        ),
        (
            {"state": "stays", "message": "The recovery folder is full."},
            "The big file stays: The recovery folder is full.",
            False,
        ),
        (
            {"state": "gone", "message": "The big file isn't at its place any more."},
            "The big file isn't at its place any more.",
            False,
        ),
    ],
)
def test_the_page_says_what_became_of_the_big_file(
    original: dict[str, Any], said: str, as_asked: bool
) -> None:
    assert original_said(original) == (said, as_asked)


def test_a_reason_without_words_of_its_own_stays_as_it_was_said() -> None:
    assert split_reason("Song 3: Something new.") == "Song 3: Something new."


def test_activity_warns_before_losing_known_plex_places(
    sessions: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.automation import split_album_operations
    from beatneat.ui.activity_wiring import _undo_question

    album(sessions, 3, *DONE)
    (entry,) = read_activity(sessions).entries
    window = SimpleNamespace(_session_factory=sessions, _cache_dir=tmp_path, _user_settings=None)

    def known(_sessions: Any, _cache: Path, _settings: Any, paths: list[str]) -> int:
        assert paths == [track.path for track in entry.tracks]
        return 2

    monkeypatch.setattr(split_album_operations, "plex_playlist_songs", known)
    spec = _undo_question(window, entry, SPLIT_UNDO_OPERATION)
    assert "2 songs" in spec.problems[0] and "Plex" in spec.problems[0]


def test_activity_says_how_many_songs_wait_after_cancel(sessions: SessionFactory) -> None:
    from types import SimpleNamespace

    from beatneat.ui.activity_wiring import ActivityController

    album(sessions, 3, *DONE)
    (entry,) = read_activity(sessions).entries
    notices: list[str] = []
    controller = SimpleNamespace(
        workspace=SimpleNamespace(show_notice=notices.append),
        _window=SimpleNamespace(tools_wiring=SimpleNamespace(after_tool_write=lambda _: None)),
        mark_stale=lambda: None,
        update_undo_state=lambda: None,
    )
    ActivityController._undo_stopped(controller, entry, {"items": [], "stopped": True})
    assert "3 songs still wait" in notices[0]
