"""0.9.10: Activity and Home count all files of a leveling or conversion run, not the newest 200."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event

from beatneat.application.activity_feed import (
    TOOL_JOURNAL_LIMIT,
    ActivityEntry,
    read_activity,
    read_activity_detail,
    read_home_activity,
)
from beatneat.application.format_conversion_transactions import NEW_STAYS, ORIGINAL_GONE, SONG_AWAY
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

_RUN, _LATER, _SMALL = "1" * 32, "2" * 32, "3" * 32


class Runs:
    """Runs of Audio leveling or Format conversion as their journal holds them."""

    def __init__(self, sessions: SessionFactory, *, leveling: bool) -> None:
        self.sessions = sessions
        self.leveling = leveling
        self.journal = RepairJournal(sessions, FORMAT_CONVERSION_SPEC)

    def add(self, run: str, place: int, *states: str | tuple[str, str]) -> None:
        self.journal.append_many(
            [self._event(run, place, state) for state in ("STARTED", *states)],
        )

    def follow(self, run: str, place: int, *states: str) -> None:
        self.journal.append_many([self._event(run, place, state) for state in states])

    def _event(self, run: str, place: int, step: str | tuple[str, str]) -> NewJournalEvent:
        path = rf"M:\Music\Hollow Pines\Tidewater {place % 5}\{place:05}.wav"
        state, fact = (step, "") if isinstance(step, str) else step
        details: dict[str, Any] | None = {fact: True} if fact else None
        if state == "STARTED":
            target = path if self.leveling else path.replace(".wav", ".flac")
            details = {"target": target, "recovery_root": "R:\\Recovery"}
            if self.leveling:
                details["write_kind"] = "audio_leveling"
        return NewJournalEvent(f"{run[0]}{place:031}", state, run, path, f"{state}.", details)

    def row(self, run: str) -> ActivityEntry:
        """Its row, which Home and Activity count alike."""

        key = f"format_conversion:{run}"
        rows = {entry.key: entry for entry in read_activity(self.sessions).entries}
        home = {entry.key: entry for entry in read_home_activity(self.sessions).entries}
        assert home[key] == rows[key]
        return rows[key]


@pytest.fixture(params=["leveling", "conversion"])
def runs(request: pytest.FixtureRequest, tmp_path: Path) -> Runs:
    sessions = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    return Runs(sessions, leveling=request.param == "leveling")


def test_a_run_of_a_thousand_files_says_a_thousand(runs: Runs) -> None:
    for place in range(1000):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    row = runs.row(_RUN)
    what = "Leveled 1,000 tracks" if runs.leveling else "Converted 1,000 files to FLAC"
    assert (row.title, row.count, row.outcome) == (what, 1000, "done")
    assert row.detail.startswith("Tidewater 0 and 4 more folders · by ")

    # Every file has its own Undo in the details, not only the newest.
    detail = read_activity_detail(runs.sessions, row)
    assert len({item.operation_id for item in detail.undo_items}) == 1000
    assert not any(item.undone for item in detail.undo_items)


def test_files_undone_stopped_and_waiting_are_counted_in_the_whole_run(runs: Runs) -> None:
    for place in range(300):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    for place in range(300, 310):
        runs.add(_RUN, place, "FAILED")
    for place in range(250):
        runs.follow(_RUN, place, "UNDO_STARTED", "UNDONE")
    row = runs.row(_RUN)
    assert row.count == 50 and row.title.split(" ")[1] == "50"
    assert "10 stopped" in row.detail and "250 undone since" in row.detail

    for place in range(250, 300):
        runs.follow(_RUN, place, "UNDO_STARTED", "UNDONE")
    row = runs.row(_RUN)
    assert (row.outcome, row.count) == ("undone", 300)
    assert "300" in row.title

    runs.add(_RUN, 400, "STAGED", "RECOVERY_REQUIRED")
    row = runs.row(_RUN)
    assert row.outcome == "interrupted" and "1 " in row.detail.split(" · ")[2]


@pytest.mark.parametrize("files", [3, TOOL_JOURNAL_LIMIT + 1])
def test_a_file_that_continue_wrote_is_not_counted_as_stopped(runs: Runs, files: int) -> None:
    """Continue gives a file that was taken back an entry of its own, in the same run."""

    runs.add(_RUN, 0, "FAILED")
    for place in range(1, files):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    assert "1 stopped" in runs.row(_RUN).detail

    again = [runs._event(_RUN, 0, state) for state in ("STARTED", "STAGED", "COMMITTED")]
    runs.journal.append_many([replace(event, entry_id="f" * 32) for event in again])

    row = runs.row(_RUN)
    assert (row.count, row.outcome) == (files, "done") and "stopped" not in row.detail
    detail = read_activity_detail(runs.sessions, row)
    assert (len(detail.undo_items), detail.tracks) == (files, ())


def test_the_counts_follow_a_run_that_goes_on(runs: Runs) -> None:
    for place in range(TOOL_JOURNAL_LIMIT + 50):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    assert runs.row(_RUN).count == TOOL_JOURNAL_LIMIT + 50
    runs.add(_RUN, 900, "STAGED", "COMMITTED")
    assert runs.row(_RUN).count == TOOL_JOURNAL_LIMIT + 51
    # A newer run pushes most of it out of the window: it keeps its count.
    for place in range(TOOL_JOURNAL_LIMIT - 1):
        runs.add(_LATER, place, "STAGED", "COMMITTED")
    assert runs.row(_RUN).count == TOOL_JOURNAL_LIMIT + 51
    assert runs.row(_LATER).count == TOOL_JOURNAL_LIMIT - 1


def test_a_large_run_is_counted_once_as_long_as_nothing_changes(runs: Runs) -> None:
    for place in range(TOOL_JOURNAL_LIMIT + 1):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    runs.row(_RUN)
    asked: list[str] = []
    event.listen(
        runs.sessions.kw["bind"],
        "before_cursor_execute",
        lambda _conn, _cursor, statement, *_more: asked.append(statement),
    )
    first = datetime.now(UTC)
    runs.row(_RUN)
    counting = [statement for statement in asked if "GROUP BY run_id, event_type" in statement]
    assert counting == [], first


def test_a_large_run_never_hides_the_ones_before_it(runs: Runs) -> None:
    for place in range(TOOL_JOURNAL_LIMIT + 40):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    runs.add(_SMALL, 0, "STAGED", "COMMITTED")
    for place in range(TOOL_JOURNAL_LIMIT + 1):
        runs.add(_LATER, place, "STAGED", "COMMITTED")
    assert [runs.row(run).count for run in (_LATER, _SMALL, _RUN)] == [
        TOOL_JOURNAL_LIMIT + 1,
        1,
        TOOL_JOURNAL_LIMIT + 40,
    ]
    row = runs.row(_RUN)
    assert row.detail.startswith("Tidewater 0 and 4 more folders · by ")
    assert len(read_activity_detail(runs.sessions, row).undo_items) == TOOL_JOURNAL_LIMIT + 40
    assert "tidewater 3" in row.search_text


def test_tied_times_keep_the_same_folders_and_pages(runs: Runs) -> None:
    # One append gives every event the very same time. Neither name order nor newest first
    # puts the first folder in the right place.
    runs.journal.append_many(
        [
            runs._event(run, place, state)
            for run, place in ((_SMALL, 2), (_SMALL, 0), (_RUN, 1))
            for state in ("STARTED", "STAGED", "COMMITTED")
        ]
    )
    first = runs.row(_SMALL)
    assert first.detail.startswith("Tidewater 2 and 1 more folder")
    assert first.count == 2
    details = read_activity_detail(runs.sessions, first)
    assert [item.operation_id for item in details.undo_items] == [
        f"3{place:031}" for place in (2, 0)
    ]
    pages = [read_activity(runs.sessions, offset=n, limit=1) for n in (0, 1)]
    assert [page.total for page in pages] == [2, 2]
    assert [page.entries[0] for page in pages] == [first, runs.row(_RUN)]
    for place in range(TOOL_JOURNAL_LIMIT):
        runs.add(_LATER, place, "STAGED", "COMMITTED")
    counted = runs.row(_SMALL)
    assert (counted.detail, counted.count) == (first.detail, first.count)


def test_a_run_that_was_read_whole_keeps_its_folders_when_a_newer_one_comes(runs: Runs) -> None:
    for place in range(4):
        runs.add(_SMALL, place, "STAGED", "COMMITTED")
    for place in range(TOOL_JOURNAL_LIMIT - 4):
        runs.add(_RUN, place, "STAGED", "COMMITTED")
    before = runs.row(_SMALL)
    for place in range(TOOL_JOURNAL_LIMIT + 1):
        runs.add(_LATER, place, "STAGED", "COMMITTED")
    after = runs.row(_SMALL)
    assert after.count == before.count == 4 and after.detail == before.detail
    assert (after.first_at, after.at) == (before.first_at, before.at)


# How a file can end since a later start settles what an earlier one could not (0.9.9).
_WAIT, _UNDO = "RECOVERY_REQUIRED", ("STAGED", "COMMITTED", "UNDO_STARTED")
_ENDS: tuple[tuple[str | tuple[str, str], ...], ...] = (
    (_WAIT, "STAGED", "COMMITTED"),
    (_WAIT, _WAIT, "FAILED"),
    ("STAGED", _WAIT, (_WAIT, NEW_STAYS)),
    ("STAGED", ("COMMITTED", ORIGINAL_GONE)),
    (*_UNDO, "UNDO_FAILED"),
    (*_UNDO, "UNDO_FAILED", "UNDO_STARTED", "UNDONE"),
    # These two are in doubt: they make the run one that stopped in the middle.
    ("STAGED", _WAIT, _WAIT),
    (*_UNDO, "UNDO_FAILED", ("UNDO_FAILED", SONG_AWAY)),
)


@pytest.mark.parametrize("ends", [*((end,) for end in _ENDS), _ENDS[:-2], _ENDS])
def test_a_large_run_counts_what_a_later_start_settled_as_a_small_one_does(
    runs: Runs, ends: tuple[tuple[str | tuple[str, str], ...], ...]
) -> None:
    """The files of a small run are read one by one, those of a large one are counted."""

    sizes = {_SMALL: 10, _RUN: TOOL_JOURNAL_LIMIT + 10}
    for run, size in sizes.items():
        for place in range(size):
            runs.add(run, place, "STAGED", "COMMITTED")
        for place, states in enumerate(ends, 1000):
            runs.add(run, place, *states)
    small, large = runs.row(_SMALL), runs.row(_RUN)
    assert large.outcome == small.outcome
    assert large.outcome == ("interrupted" if any(end in ends for end in _ENDS[-2:]) else "done")
    assert (large.count or 0) - (small.count or 0) == TOOL_JOURNAL_LIMIT
    assert large.detail.split(" · ")[2:] == small.detail.split(" · ")[2:]
