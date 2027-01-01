"""0.9.9: an update of Plex that ends in a way that it does not expect itself. Synthetic songs.

Activity then showed "running" for good, and the Tools list the update before it, as if all were
well: after an error that nobody expected, and after a program that ended in the middle."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.ui.test_v099_honest_d import Library

from beatneat.application.activity_feed import ActivityEntry, read_activity
from beatneat.application.library_checkup_sources import _last_plex_sync
from beatneat.application.plex_activity import (
    CHANGE_UNFINISHED,
    UPDATE_STOPPED,
    UPDATE_UNFINISHED,
)
from beatneat.application.tool_states import (
    UPDATE_OPEN,
    BadgeFacts,
    ToolState,
    read_tool_states,
)
from beatneat.application.transaction_recovery import recover_interrupted_jobs
from beatneat.automation.plex_album_duplicate_operations import invalidate_album_catalog_cache
from beatneat.automation.plex_playlist_operations import PlexPlaylistOperations
from beatneat.automation.plex_sync_coverage import accepted_note, received_note
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEventStore,
    WorkflowEventType,
)
from beatneat.messages import Catalog, Message, using_catalog
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.tool_words import badge_words


class _Killed(BaseException):
    """The program ends here: nothing in it can still write a row."""


class _Update:
    """Two songs with a new title, after an update that went well."""

    def __init__(self, library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
        self.library, self.service, self.plex = library, library.service, library.plex
        self.monkeypatch = monkeypatch
        self.requests = 0
        monkeypatch.setattr(time, "sleep", lambda _seconds: None)
        self.run()
        for track in self.plex.tracks.values():
            track["title"] = "Old"

    def run(self) -> None:
        preview = self.library.compare("tracks")
        self.service.execute_plex_sync(
            self.library.paths, confirmation_id=preview["confirmation_id"]
        )

    def ends_with(self, error: BaseException, *, at_edit: int) -> None:
        answer, edits = self.plex._handle, 0

        def handle(method: str, path: str, query: Any, headers: Any) -> bytes:
            nonlocal edits
            self.requests += 1
            edits += method == "PUT"
            if method == "PUT" and edits == at_edit:
                raise error
            return answer(method, path, query, headers)

        self.monkeypatch.setattr(self.plex, "_handle", handle)

    def titles(self) -> int:
        return sum(track["title"] != "Old" for track in self.plex.tracks.values())

    def rows(self) -> list[ActivityEntry]:
        entries = read_activity(self.service.session_factory).entries
        return [entry for entry in entries if entry.source == "plex_sync"]

    def tools(self) -> ToolState:
        return read_tool_states(self.service.session_factory)["plex_sync"]


@pytest.fixture
def update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Update]:
    library = Library(tmp_path, monkeypatch)
    try:
        yield _Update(library, monkeypatch)
    finally:
        library.service.close()
        invalidate_album_catalog_cache()


def _add(update: _Update, at: datetime, *steps: tuple[WorkflowEventType, str]) -> None:
    store, operation = WorkflowActivityEventStore(update.service.session_factory), uuid4().hex
    for kind, message in steps:
        store.append(
            operation_kind="plex_sync",
            event_type=kind,
            source_path="1 Plex library track",
            message=message,
            operation_id=operation,
            occurred_at=at,
        )


def test_an_unexpected_error_leaves_a_row_that_says_what_plex_has(update: _Update) -> None:
    update.ends_with(RuntimeError("Something else broke."), at_edit=2)
    with pytest.raises(RuntimeError, match=r"Something else broke\."):
        update.run()
    assert update.titles() == 1

    newest, older = update.rows()
    assert (newest.outcome, older.outcome) == ("failed", "done")
    said = (
        f"{UPDATE_STOPPED} Before that Plex accepted 1 direct metadata update. Plex may have "
        "received more of the changes. Compare again to see what is left."
    )
    # Verified fields can be restored even when a later request failed.
    assert newest.detail == said
    assert newest.undo_operation == "plex.sync.undo"
    assert (update.tools().state, update.tools().tooltip) == ("failed", said)


def test_edits_that_were_under_way_are_not_told_as_missing(update: _Update) -> None:
    """The other edit still reaches Plex after the first one failed, and nobody counts it."""

    # Hold the first send until both workers have finished checking their own field locks.
    from threading import Barrier

    from beatneat.application import plex_fields

    ready = Barrier(2, timeout=10)
    send = plex_fields._put

    def together(*args: Any) -> None:
        ready.wait()
        send(*args)

    update.monkeypatch.setattr(plex_fields, "_put", together)
    update.ends_with(RuntimeError("Something else broke."), at_edit=1)
    with pytest.raises(RuntimeError):
        update.run()
    assert update.titles() == 1
    newest = update.rows()[0]
    assert newest.outcome == "failed" and "Plex may have received " in newest.detail
    assert newest.detail == update.tools().tooltip
    assert newest.undo_operation == "plex.sync.undo"


def test_an_error_after_the_last_request_is_no_finished_update(
    update: _Update, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise ValueError("The playlists could not be read.")

    monkeypatch.setattr(PlexPlaylistOperations, "apply_after_sync", broken)
    with pytest.raises(ValueError, match="playlists"):
        update.run()
    assert update.titles() == 2
    newest = update.rows()[0]
    assert newest.outcome == "failed"
    assert "Before that Plex accepted 2 direct metadata updates." in newest.detail
    assert newest.detail == update.tools().tooltip
    assert newest.undo_operation == "plex.sync.undo"


def test_a_crash_keeps_sent_and_unsent_tracks_under_their_own_update(update: _Update) -> None:
    update.ends_with(_Killed(), at_edit=1)
    # Admit one worker at a time, so the second track cannot reach Plex.
    from threading import Lock

    lock = Lock()
    started = False

    def first_only(fn: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal started
        with lock:
            if started:
                raise _Killed()
            started = True
            return fn(*args, **kwargs)

    update.monkeypatch.setattr(update.service, "_run_plex_mutation", first_only)
    with pytest.raises(_Killed):
        update.run()
    recover_interrupted_jobs(update.service.session_factory)
    current, previous = update.rows()
    assert len(current.tracks) == 2
    assert any("Not sent" in row.detail for row in current.tracks)
    assert any("not confirmed" in row.detail for row in current.tracks)
    assert all("Sent and checked" in row.detail for row in previous.tracks)


def test_the_next_start_closes_the_row_of_a_killed_update_once(update: _Update) -> None:
    update.ends_with(_Killed(), at_edit=2)
    with pytest.raises(_Killed):
        update.run()

    # The program is gone, and nothing has started since: no older update speaks for this one.
    assert [row.outcome for row in update.rows()] == ["running", "done"]
    assert update.tools().text.startswith("Last run · ")
    assert (update.tools().state, update.tools().tooltip) == ("not_started", UPDATE_OPEN)

    sent, sessions = update.requests, update.service.session_factory
    assert recover_interrupted_jobs(sessions) == 0, "a closed row is no job that goes on"
    after = [(row.outcome, row.detail) for row in update.rows()]
    assert after[0] == ("failed", UPDATE_UNFINISHED) and after[1][0] == "done"
    assert (update.tools().state, update.tools().tooltip) == ("failed", UPDATE_UNFINISHED)
    checked = _last_plex_sync(sessions)
    assert checked is not None and checked.found == 1

    recover_interrupted_jobs(sessions)
    assert [(row.outcome, row.detail) for row in update.rows()] == after
    assert update.requests == sent, "Plex is asked nothing again"


class _Marked(Catalog):
    """Another language, in which each text is its own name."""

    def render(self, message: Message, /, **values: object) -> str:
        del values
        return f"<{message.context}>"


@pytest.mark.parametrize(
    ("said", "name"),
    [
        (UPDATE_OPEN, "tools.plex_sync.row_open"),
        (UPDATE_STOPPED + received_note(broken_off=True), "tools.plex_sync.row_stopped"),
        (UPDATE_UNFINISHED, "tools.plex_sync.row_unfinished"),
        (CHANGE_UNFINISHED, "tools.plex.change_unfinished"),
        ("Plex said something of its own.", ""),
    ],
)
def test_the_list_and_activity_say_it_in_the_readers_language(
    update: _Update, said: str, name: str
) -> None:
    _add(
        update,
        datetime.now(UTC),
        ("STARTED", "Plex artist repair started: 3 items."),
        ("FAILED", said),
    )
    row, now = update.rows()[0], datetime.now(UTC)
    state = ToolState("failed", "Failed · now", said, badge=BadgeFacts("sync", now, now))
    ended = said.startswith("Plex synchronization")
    gone = "No Undo · " if ended and "Plex may have " in said else ""
    assert (entry_words(row)[1], badge_words(state)[1]) == (gone + said, said)
    with using_catalog(_Marked("de")):
        shown = f"<{name}>" if name else said
        undo = "<tools.page.no_undo> · " if gone else ""
        assert (entry_words(row)[1], badge_words(state)[1]) == (
            undo + shown + (" <tools.plex.lock_unknown>" if gone else ""),
            shown,
        )


@pytest.mark.parametrize(
    ("event", "said", "gone"),
    [
        ("CANCELLED", "Plex synchronization cancelled." + received_note(updates=3), True),
        ("CANCELLED", "Plex synchronization cancelled." + received_note(), False),
        ("FAILED", UPDATE_STOPPED + received_note(failed=1), True),
        ("FAILED", UPDATE_STOPPED + received_note(), False),
    ],
)
def test_only_an_update_that_may_have_reached_plex_says_no_undo(
    update: _Update, event: WorkflowEventType, said: str, gone: bool
) -> None:
    start: tuple[WorkflowEventType, str] = (
        "STARTED",
        "Confirmed targeted Plex synchronization started.",
    )
    _add(update, datetime.now(UTC), start, (event, said))
    assert update.rows()[0].detail == ("No Undo · " if gone else "") + said


def test_an_old_row_that_is_closed_late_does_not_hide_a_newer_update(update: _Update) -> None:
    sessions = update.service.session_factory
    before = update.tools().tooltip
    assert before.startswith("Plex accepted ")
    old = datetime.now(UTC) - timedelta(days=40)
    _add(update, old, ("STARTED", "Confirmed targeted Plex synchronization started."))

    recover_interrupted_jobs(sessions)

    assert [row.outcome for row in update.rows()] == ["done", "failed"]
    assert update.rows()[1].at == old
    assert (update.tools().state, update.tools().tooltip) == ("applied", before)
    assert _last_plex_sync(sessions) is None, "the newer update ended well: no finding"


def test_another_tools_change_of_plex_gets_its_end_too(update: _Update) -> None:
    before = update.tools().tooltip
    _add(update, datetime.now(UTC), ("STARTED", "Plex artist repair started: 3 items."))
    recover_interrupted_jobs(update.service.session_factory)
    newest = update.rows()[0]
    assert (newest.title, newest.outcome) == ("Plex artist items failed", "failed")
    assert newest.detail == CHANGE_UNFINISHED
    assert update.tools().tooltip == before, "it is no update of Sync to Plex"


def test_activity_shows_a_long_result_to_its_end(update: _Update) -> None:
    said = "Plex accepted " + "1 root scan, " * 20 + "2 tracks still differ or are missing."
    start = ("STARTED", "Confirmed targeted Plex synchronization started.")
    _add(update, datetime.now(UTC), start, ("COMPLETED", said))  # type: ignore[arg-type]
    assert update.rows()[0].detail == f"No Undo · {said}" and update.tools().tooltip == said


def test_a_finished_update_says_in_plain_words_what_plex_accepted() -> None:
    assert accepted_note(updates=12, covers=5, scans=1, still=3) == (
        "Plex accepted 12 changes and 5 covers. It scanned 1 folder. "
        "3 tracks still differ or are missing."
    )
    assert accepted_note(updates=1, merges=1, artists=2, library_scans=1, still=1) == (
        "Plex accepted 1 change, 1 merged album and 2 artist refreshes. It scanned the whole "
        "library. 1 track still differs or is missing."
    )
    assert accepted_note() == "Plex accepted 0 changes."
