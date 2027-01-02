"""0.9.9: a change of Kodi, JRiver or a Plex playlist, and given-back approvals, are rows of
Activity's normal list, with their result and their Undo. Synthetic fixtures only."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import event
from tests import program_journals as made
from tests.program_journals import Factory

from beatneat.application.activity_feed import (
    ActivityEntry,
    clear_fact_cache,
    find_entry,
    read_activity,
)
from beatneat.application.program_activity import read_program_changes
from beatneat.db.engine import create_database, create_session_factory


@pytest.fixture
def library(tmp_path: Path) -> Factory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _rows(library: Factory, chosen: str = "everything") -> list[ActivityEntry]:
    return list(read_activity(library, activity_filter=chosen).entries)


def _row(library: Factory) -> ActivityEntry:
    [entry] = _rows(library)
    assert find_entry(library, entry.key) == entry
    return entry


def test_a_clean_of_kodi_says_what_kodi_removed_and_that_it_has_no_undo(library: Factory) -> None:
    made.kodi_clean(library, removed=1)
    row = _row(library)
    assert row.title == "Kodi · Clean library"
    assert row.detail == "Living room · Kodi removed 1 song · No Undo"
    assert (row.outcome, row.undo_operation) == ("done", None)
    assert [entry.key for entry in _rows(library, "tools")] == [row.key]


def test_a_clean_that_kodi_never_answered_is_not_finished(library: Factory) -> None:
    more = made.follow_up(
        library,
        "kodi",
        {"kind": "clean", "device": "Living room"},
        [("PREVIEWED", {"confirmation_id": "c" * 64})],
    )
    assert _rows(library) == []  # a check changes nothing
    more([("ENTRY_APPLIED", {"n": 0})])
    row = _row(library)
    assert (row.kind, row.outcome) == ("stopped", "interrupted")
    assert row.detail == "Living room · Not finished · No Undo"


def test_the_pictures_kodi_forgot_are_a_row_only_if_there_were_any(library: Factory) -> None:
    made.kodi_pictures(library, removed=0)
    assert _rows(library) == []
    made.kodi_pictures(library, removed=2)
    row = _row(library)
    assert row.title == "Kodi · Cached pictures"
    assert row.detail == "Living room · Kodi forgot 2 pictures · No Undo"


def test_one_repair_of_jriver_is_one_row_with_its_undo(library: Factory) -> None:
    """A repair of many playlists has several follow-ups."""

    repair, first = made.jriver_repair(library, ["Road Songs", "Night Drive"])
    _same, second = made.jriver_repair(library, ["Rain"], repair=repair)
    row = _row(library)
    assert (row.title, row.count) == ("JRiver · Repaired 3 playlists", 3)
    assert row.detail == "Road Songs, Night Drive, Rain"
    assert (row.tracks[0].title, row.tracks[0].detail) == ("Road Songs", "2 places repaired")
    assert row.undo_operation == "media_servers.jriver.playlists.repair.undo"
    assert row.undo_operation_id == repair and row.undo_applies

    first(made.undo_repair(2, skipped=1))
    row = _row(library)
    assert "The Undo isn't finished" in row.detail and row.undo_applies
    assert [track.title for track in row.tracks] == ["Rain"]  # what still has to go back

    second(made.undo_repair(1))
    row = _row(library)
    assert row.outcome == "undone" and row.undo_operation is None
    assert row.detail.endswith("1 playlist that changed in JRiver since stays as it is")


def test_a_repair_that_jriver_stopped_says_so(library: Factory) -> None:
    _repair, _more = made.jriver_repair(
        library,
        ["Road Songs", "Night Drive", "Rain"],
        steps=[
            ("ENTRY_BACKUP", {"n": 0, "playlist_id": 100}),
            ("ENTRY_APPLIED", {"n": 0}),
            ("ENTRY_REFUSED", {"n": 1, "reason": "It changed."}),
            ("ENTRY_BACKUP", {"n": 2, "playlist_id": 102}),
            ("STOPPED", {}),
        ],
    )
    row = _row(library)
    assert (row.title, row.outcome) == ("JRiver · Repaired 1 playlist", "interrupted")
    assert row.detail == "Road Songs, Rain · 1 playlist was not repaired · Not finished"
    assert [track.detail for track in row.tracks] == [
        "2 places repaired",
        "Only a part of its songs",
    ]
    assert row.undo_operation  # Undo fills the playlist again


def test_a_repair_that_still_runs_offers_no_undo_yet(library: Factory) -> None:
    steps = [("ENTRY_BACKUP", {"n": 0, "playlist_id": 100}), ("ENTRY_APPLIED", {"n": 0})]
    made.jriver_repair(library, ["Road Songs", "Rain"], steps=steps)
    assert _row(library).undo_operation is None


def test_automatic_messages_to_a_media_server_are_no_rows(library: Factory) -> None:
    steps = [("PREVIEWED", {"lines": []}), ("ENTRY_APPLIED", {"n": 0}), ("COMPLETED", {})]
    made.follow_up(library, "jriver", {"changes": []}, steps)  # new names after a write
    assert _rows(library) == []


def test_a_plex_playlist_says_how_long_it_was_and_is(library: Factory) -> None:
    change = made.plex_playlist(library, before=10, after=1)
    row = _row(library)
    assert (row.kind, row.title) == ("plex", "Plex playlists · Road Songs")
    assert row.detail == "10 → 1 song"
    assert row.undo_operation == "plex.playlists.recipes.undo"
    assert [entry.key for entry in _rows(library, "plex")] == [row.key]

    change(("UNDO_STARTED", {}))
    assert "The Undo isn't finished" in _row(library).detail
    change(("UNDONE", {}))
    assert _row(library).outcome == "undone"


def test_an_imported_playlist_has_the_undo_of_the_import(library: Factory) -> None:
    change = made.m3u_playlist(library, tracks=5)
    row = _row(library)
    assert row.detail == "Created with 5 songs"
    assert row.undo_operation == "plex.playlists.m3u.undo"

    change(("UNDO_STARTED", {}), ("UNDONE", {"gone": True}))
    row = _row(library)
    assert (row.outcome, row.undo_operation) == ("done", None)
    assert row.detail.endswith("There is nothing left to undo here")


def test_a_change_that_was_closed_before_it_wrote_is_no_row(library: Factory) -> None:
    journal = made.RepairJournal(library, made.PLAYLIST_RECIPE_SPEC)
    for state in ("STARTED", "ABANDONED"):
        journal.append(made.NewJournalEvent("d" * 32, state, "d" * 32, made.SCOPE, "Synthetic."))
    assert _rows(library) == []


def test_only_the_newest_removal_of_a_playlist_can_be_undone(library: Factory) -> None:
    older = made.plex_repeats(library, removed=1)
    newer = made.plex_repeats(library, removed=3)
    other = made.plex_repeats(library, "Rain", key="701")
    rows = {row.undo_operation_id: row for row in _rows(library)}
    assert rows[newer()].title == "Removed 3 repeats from Road Songs"
    assert rows[newer()].undo_operation == "plex.playlists.repeats.undo"
    assert rows.keys() == {newer(), other(), None}

    newer(*made.UNDONE)
    assert {row.undo_operation_id for row in _rows(library)} == {older(), other(), None}


def test_entries_of_removed_copies_are_one_row_of_their_repair(library: Factory) -> None:
    run, undo = made.removed_copies(library, ["Road Songs", "Rain"])
    row = _row(library)
    assert (row.title, row.detail) == ("Plex · Repaired 2 playlists", "Road Songs, Rain")
    assert row.undo_operation == "plex.playlists.duplicate_removals.repair.undo"
    assert row.undo_operation_id == run
    undo()
    assert _row(library).outcome == "undone"


def test_given_back_approvals_name_their_files(library: Factory) -> None:
    paths = [f"M:\\Music\\Neon Atlas\\Afterglow\\{n:02}.mp3" for n in range(60)]
    run, undo = made.given_back(library, paths, stays=2)
    row = _row(library)
    assert (row.title, row.count, row.kind) == ("Gave back 60 approvals", 60, "tool")
    assert row.detail == "Give back lost approvals" and not row.writes_files
    assert row.undo_operation_id == run
    assert [track.path for track in row.tracks] == paths[:50]
    assert [entry.key for entry in read_activity(library, query="afterglow").entries] == [row.key]

    undo()
    row = _row(library)
    assert row.outcome == "undone"
    assert row.detail.endswith("2 changed since and stay as they are")


def test_a_playlist_file_is_a_file_change(library: Factory, tmp_path: Path) -> None:
    change, undo = made.playlist_file(library, tmp_path)
    row = _row(library)
    assert row.title == "Playlists · Road Songs.m3u"
    assert row.detail == "Playlist file written · Music / Playlists"
    assert row.writes_files and row.undo_operation_id == change
    assert [entry.key for entry in _rows(library, "file_changes")] == [row.key]
    undo()
    assert _row(library).outcome == "undone"


def test_the_journals_are_read_again_only_after_a_new_event(library: Factory) -> None:
    made.kodi_clean(library)
    made.plex_repeats(library)
    first = read_program_changes(library, limit=200)
    said: list[str] = []
    with library() as session:
        engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", lambda *args: said.append(args[2]))

    assert read_program_changes(library, limit=200) == first
    # Seven journals, and the songs added to playlists.
    assert len(said) == 8 and all("SELECT max(" in text for text in said)
    said.clear()
    made.kodi_clean(library, device="Kitchen")
    said.clear()
    assert len(read_program_changes(library, limit=200)) == len(first) + 1
    [starts] = [text for text in said if "sequence > ?" in text]  # only the new ones
    assert "STARTED" in starts
    said.clear()
    clear_fact_cache()
    read_program_changes(library, limit=200)
    assert len(said) > 8
