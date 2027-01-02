"""Undo of an Inbox song after the music folder moved (0.9.13). Every name here is invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.moved_folder_world import remember, take_over_folder
from tests.unit.automation.test_inbox_run_real import take_back
from tests.unit.automation.test_v0913_inbox_library_copies import Shelf, shelf, world

from beatneat.application.activity_feed import ActivityEntry, read_activity
from beatneat.application.moved_folder_values import Rewriter, rewrite_rows
from beatneat.automation import inbox_run as run
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.moved_undos import files_of
from beatneat.ui import messages_inbox_run as words

__all__ = ["shelf", "world"]  # the fixtures


def moves(shelf: Shelf, old: Path, new: Path) -> None:
    """The folder lies elsewhere now, and the takeover carried the saved places along."""

    old.rename(new)
    with shelf.service.session_factory.begin() as session:
        rewrite_rows(session, Rewriter(str(old), str(new)))


def in_activity(shelf: Shelf) -> list[dict[str, Any]]:
    listed = run.arrivals_list(shelf.service, by_run=True)["items"]
    return [song for item in listed for song in item["songs"]]


@pytest.mark.parametrize("which", ["library", "inbox"])
def test_undo_says_it_before_the_question_and_the_song_stays_filed(
    shelf: Shelf, which: str
) -> None:
    old = shelf.have("Old Folder/harbor.mp3", "Harbor")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    before, arrived = shelf.below(), song.read_bytes()
    shelf.check()
    run_id = shelf.world.row(song).run_id
    here = shelf.world.music if which == "library" else shelf.world.inbox
    there = here.with_name(here.name + " moved")

    filed = shelf.world.row(song).library_path
    with shelf.service.session_factory() as session:
        done = run._load(session, run._key("song", song, run_id))["done"]
        paths = files_of(session, "filename", [done["file"]["operation_id"]])
    # Activity's own row of this filing, and the count before the takeover, look at both places.
    assert {str(song), str(filed)} <= set(*paths.values())

    moves(shelf, here, there)

    shown = run.undo_preview(shelf.service, run_id=run_id)
    assert (shown["status"], [item["reason"] for item in shown["left"]]) == ("changed", ["moved"])
    assert shown["left"][0]["message"] == words.INBOX_RUN_MOVED()
    with shelf.service.session_factory() as session:
        (row,) = InboxRepository(session).of_run(run_id)
    assert (row.state, row.reason) == ("filed", "")
    (listed,) = in_activity(shelf)
    assert (listed["undo"], listed["undo_moved"]) == (False, True)

    # The folder comes back to its old place, and so does the Undo.
    moves(shelf, there, here)
    (listed,) = in_activity(shelf)
    assert (listed["undo"], listed["undo_moved"]) == (True, False)
    assert take_back(shelf.world, song)["status"] == "undone"
    assert shelf.below() == before and song.read_bytes() == arrived


def test_a_song_that_only_waited_can_be_undone_at_the_new_place(shelf: Shelf) -> None:
    shelf.allow(copies="ask")
    old = shelf.have("Old Folder/harbor.mp3", "Harbor")
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.same(old, song)
    arrived = song.read_bytes()
    shelf.check()
    assert shelf.said()[song.name][0] == "waits" and song.read_bytes() == arrived
    new = shelf.world.music.with_name("Elsewhere")
    moves(shelf, shelf.world.music, new)
    assert not any(item["undo_moved"] for item in in_activity(shelf))


def the_run(shelf: Shelf) -> ActivityEntry:
    """Activity's own row of the run, in its list of everything."""

    rows = read_activity(shelf.service.session_factory).entries
    (row,) = (row for row in rows if row.journal == "inbox")
    return row


def moved_away(shelf: Shelf) -> Path:
    old = shelf.world.music
    new = old.with_name("Elsewhere")
    remember(shelf.service, *(path for path in old.rglob("*.mp3")))
    old.rename(new)
    assert take_over_folder(shelf.service, old, new)["state"] == "taken"
    return new


def test_the_list_of_everything_offers_no_undo_either(shelf: Shelf) -> None:
    song = shelf.arrives("Coastlines/01 - Harbor.mp3", "Harbor")
    shelf.check()
    assert shelf.said()[song.name][0] == "filed"
    assert the_run(shelf).undo_operation == "library.intake.undo.preview"

    new = moved_away(shelf)
    row = the_run(shelf)
    assert (row.undo_operation, row.undo_moved_to) == (None, str(new))

    # A song that arrives afterwards has its own run, and that one goes back as always.
    shelf.allow(destination=new)
    later = shelf.arrives("Coastlines/02 - Breakwater.mp3", "Breakwater")
    shelf.check()
    assert shelf.said()[later.name][0] == "filed"
    runs = [r for r in read_activity(shelf.service.session_factory).entries if r.journal == "inbox"]
    assert [bool(run.undo_operation) for run in runs] == [True, False]
