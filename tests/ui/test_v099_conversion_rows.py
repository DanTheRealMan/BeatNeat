"""0.9.9: what Activity says about a file that stopped in the middle of its conversion, or of its
Undo: never "Converted" or "running", with the full path of the original. The pages have their own:
tests/ui/test_v0910v_conversion_ends.py and tests/ui/test_v0910r_leveling_workbench.py."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application import activity_feed
from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.application.format_conversion_transactions import SONG_AWAY
from beatneat.db import format_conversion_repository
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

ENTRY, RUN = "e" * 32, "d" * 32
SOURCE = "M:\\Music\\Paper Boats\\Paper Boats.wav"
# Longer than the 160 characters of a short sentence.
BACKUP = "R:\\" + "Recovery of many conversions\\" * 6 + "Paper Boats.wav"
TOLD = f'Neither file is at its place. The original is at "{BACKUP}". Copy it back yourself.'


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _write(factory: SessionFactory, *states: str, away: bool = False) -> None:
    started = {"target": SOURCE.replace(".wav", ".flac"), "backup": BACKUP}
    events = [NewJournalEvent(ENTRY, "STARTED", RUN, SOURCE, "Started.", started)]
    for state in states:
        stopped = state in {"RECOVERY_REQUIRED", "UNDO_FAILED"}
        details = {SONG_AWAY: True} if away and state == states[-1] else None
        message = TOLD if stopped else f"{state.capitalize()}."
        events.append(NewJournalEvent(ENTRY, state, RUN, SOURCE, message, details))
    RepairJournal(factory, FORMAT_CONVERSION_SPEC).append_many(tuple(events))


_UNDO = ("STAGED", "COMMITTED", "UNDO_STARTED")


@pytest.mark.parametrize(
    ("states", "away"),
    [
        (("STAGED",), False),
        (("STAGED", "RECOVERY_REQUIRED"), False),
        ((*_UNDO, "UNDO_FAILED"), True),
        (_UNDO, False),
    ],
    ids=["the drive is away", "a file is in the way", "the Undo failed", "the Undo waits"],
)
def test_a_file_that_stopped_in_the_middle_says_where_its_original_is(
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
    states: tuple[str, ...],
    away: bool,
) -> None:
    _write(session_factory, *states, away=away)
    monkeypatch.setattr(activity_feed, "_UNDO_TAKES", timedelta(0))

    (entry,) = read_activity(session_factory).entries

    assert (entry.title, entry.outcome) == ("Conversion to FLAC was interrupted", "interrupted")
    assert f'"{BACKUP}"' in entry.tracks[0].detail
    detail = read_activity_detail(session_factory, entry)
    assert f'"{BACKUP}"' in detail.tracks[0].detail
    assert [item.operation_id for item in detail.undo_items] == [ENTRY]


def test_a_file_that_is_being_written_is_running(
    session_factory: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(session_factory, "STAGED")
    monkeypatch.setattr(
        format_conversion_repository, "active_runs", lambda _factory, runs: frozenset(runs)
    )
    (entry,) = read_activity(session_factory).entries
    assert (entry.title, entry.outcome) == ("Conversion to FLAC running", "running")
    assert entry.tracks[0].detail == "Staged"
    assert not read_activity_detail(session_factory, entry).undo_items


@pytest.mark.parametrize("states", [_UNDO, (*_UNDO, "UNDO_FAILED")], ids=["at work", "refused"])
def test_a_file_whose_new_copy_is_still_there_reads_converted(
    session_factory: SessionFactory, states: tuple[str, ...]
) -> None:
    _write(session_factory, *states)
    (entry,) = read_activity(session_factory).entries
    assert (entry.title, entry.outcome) == ("Converted 1 file to FLAC", "done")
    assert entry.at <= datetime.now(UTC)
