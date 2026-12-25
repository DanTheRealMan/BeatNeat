"""A trim of several songs is one row of Activity, with its songs and one Undo inside (0.9.1)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.activity_feed import (
    ActivityEntry,
    detail_document,
    entry_document,
    find_entry,
    read_activity,
    read_activity_detail,
)
from beatneat.db import plex_repair_journal
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_repair_journal import AUDIO_REPAIR_SPEC
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

RUN_UNDO, SONG_UNDO = "audio.trim.undo", "audio.lossless_repairs.undo"
_AWAY = "The drive Z:\\ is not connected or does not answer."
_KEPT = "The original is in the backup folder: B:\\copies\\Song.mp3"
_BEHIND = "The Library could not be updated for 1 song: scan its folder."


class _Journal:
    """Runs of repairs, written straight into the journal."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions
        self.events = RepairJournal(sessions, AUDIO_REPAIR_SPEC)
        self._made = 0

    def run(self, *states: str, kind: str = "edge_trim", folder: str = "Album") -> str:
        """One run; each state is how that song of it ended."""

        self._made += 1
        run = f"{self._made:032x}"
        steps: list[NewJournalEvent] = []
        for number, state in enumerate(states, start=1):
            steps.extend(self._song(run, number, state, kind, folder))
        self.events.append_many(steps)
        return run

    def song(self, run: str, number: int) -> str:
        return f"{int(run, 16) * 10_000 + number:032x}"

    def undone(self, run: str, number: int, folder: str = "Album") -> None:
        path = f"M:\\Music\\{folder}\\{number:03} Song.mp3"
        entry = self.song(run, number)
        self.events.append(NewJournalEvent(entry, "UNDONE", run, path, "The original is back.", {}))

    def _song(
        self, run: str, number: int, state: str, kind: str, folder: str
    ) -> Iterator[NewJournalEvent]:
        entry, path = self.song(run, number), f"M:\\Music\\{folder}\\{number:03} Song.mp3"

        def event(
            name: str, message: str, details: dict[str, Any] | None = None
        ) -> NewJournalEvent:
            return NewJournalEvent(entry, name, run, path, message, details)

        yield event("STARTED", f"Trim of {number:03} Song.mp3.", {"kind": kind, "path": path})
        if state == "STARTED":
            return
        if state == "refused":
            yield event("FAILED", "The trim was refused; nothing changed: The file changed.")
            return
        yield event("STAGED", "The repaired file is written.", {"staged_path": "x"})
        yield event("ORIGINAL_RECOVERED", "The original is in the backup folder.")
        if state == "open":
            message = f"{_AWAY} {_KEPT}"
            yield event("ORIGINAL_RECOVERED", message, {"problem": _AWAY})
            return
        if state == "behind":
            details = {"problem": _BEHIND, "library_behind": True}
            yield event("ORIGINAL_RECOVERED", f"Removed 1.00 s at the start. {_BEHIND}", details)
            return
        yield event("REPAIRED", "Removed 1.00 s at the start (silence).", {"sha256": "a" * 64})
        if state == "undone":
            yield event("UNDONE", "The original is back.", {})
        elif state == "undo refused":
            yield event("UNDO_FAILED", "The Undo stopped. Its tags changed.", {"problem": "Tags."})


class _Clock(datetime):
    """Every write is a second after the one before: two in one step of the PC's clock would have
    no order."""

    _writes = 0

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        cls._writes += 1
        return datetime(2026, 1, 1, tzinfo=tz or UTC) + timedelta(seconds=cls._writes)


@pytest.fixture
def journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Journal]:
    monkeypatch.setattr(plex_repair_journal, "datetime", _Clock)
    engine = create_database(tmp_path / "library.sqlite3")
    yield _Journal(create_session_factory(engine))
    engine.dispose()


def _rows(journal: _Journal, **options: Any) -> list[ActivityEntry]:
    feed = read_activity(journal.sessions, offset=0, limit=500, **options)
    return [row for row in feed.entries if row.journal == "lossless_audio_repair"]


def test_a_trim_of_several_songs_is_one_row_with_one_undo(journal: _Journal) -> None:
    run = journal.run(*["trimmed"] * 250)
    (row,) = _rows(journal)
    assert (row.title, row.count, row.outcome, row.kind) == (
        "Trimmed 250 songs",
        250,
        "done",
        "tool",
    )
    assert row.detail == "Album · originals kept in the backup folder"
    assert (row.undo_operation, row.undo_operation_id) == (RUN_UNDO, run)
    assert row.in_filter("tools") and row.in_filter("file_changes") and row.writes_files
    assert find_entry(journal.sessions, row.key) == row
    assert len(entry_document(row)["operation_ids"]) == 250

    detail = read_activity_detail(journal.sessions, row)
    assert detail.tracks == ()
    assert len(detail.undo_items) == 250
    first = detail_document(detail)["undo_items"][0]
    assert first == {
        "operation_id": journal.song(run, 1),
        "title": "001 Song.mp3",
        "undo_operation": SONG_UNDO,
        "undone": False,
    }


def test_single_undos_are_counted_and_the_last_one_ends_the_row(journal: _Journal) -> None:
    run = journal.run(*["trimmed"] * 4)
    for number in (2, 3):
        journal.undone(run, number)
    (row,) = _rows(journal)
    assert row.title == "Trimmed 2 of 4 songs · 2 undone"
    assert (row.count, row.outcome, row.undo_operation) == (2, "done", RUN_UNDO)
    detail = read_activity_detail(journal.sessions, row)
    assert [item.undone for item in detail.undo_items] == [False, True, True, False]
    for number in (1, 4):
        journal.undone(run, number)
    (row,) = _rows(journal)
    assert (row.title, row.outcome) == ("Undid the trim of 4 songs", "undone")
    assert row.undo_operation is None and row.undo_operation_id is None


def test_songs_that_are_not_settled_come_first_with_their_own_words(journal: _Journal) -> None:
    run = journal.run("trimmed", "open", "refused", "STARTED", "behind", "undone", "undo refused")
    (row,) = _rows(journal)
    later = (
        "Not finished. If no BeatNeat program is working on it now, each start looks at it again"
    )
    assert row.title == "Trimmed 3 of 7 songs · 1 undone · 2 not finished"
    assert row.detail.startswith(f"002 Song.mp3: {_AWAY} {_KEPT} · 004 Song.mp3: {later} · ")
    assert f"005 Song.mp3: Removed 1.00 s at the start. {_BEHIND[:-1]} ·" in row.detail
    assert "1 more inside" in row.detail and "007" not in row.detail
    assert "1 song stayed as it was: The trim was refused; nothing changed: The file changed" in (
        row.detail
    )
    assert (row.kind, row.outcome, row.count) == ("stopped", "done", 5)
    assert (row.undo_operation, row.undo_operation_id) == (RUN_UNDO, run)
    assert [track.title[:3] for track in row.tracks] == [
        "002",
        "004",
        "005",
        "007",
        "001",
        "003",
        "006",
    ]
    detail = read_activity_detail(journal.sessions, row)
    # With their words first, and each that the Undo can take has it.
    assert [track.title[:3] for track in detail.tracks] == ["002", "004", "005", "007", "003"]
    assert detail.tracks[0].detail == f"{_AWAY} {_KEPT}"
    assert [(item.title[:3], item.undone) for item in detail.undo_items] == [
        ("002", False),
        ("004", False),
        ("005", False),
        ("007", False),
        ("001", False),
        ("006", True),
    ]


@pytest.mark.parametrize(
    ("states", "title", "outcome"),
    [
        (("refused", "refused"), "Trim of 2 songs stopped", "failed"),
        (("open", "refused"), "Trim of 2 songs is not finished", "failed"),
        (("undone", "refused"), "Undid the trim of 1 song", "undone"),
        (("trimmed", "refused"), "Trimmed 1 of 2 songs", "done"),
    ],
)
def test_a_trim_without_a_trimmed_song(
    journal: _Journal, states: tuple[str, ...], title: str, outcome: str
) -> None:
    journal.run(*states)
    (row,) = _rows(journal)
    assert (row.title, row.outcome) == (title, outcome)


def test_one_song_and_other_repairs_keep_their_own_rows(journal: _Journal) -> None:
    journal.run("trimmed")
    journal.run("trimmed", "trimmed", kind="duration_header")
    rows = _rows(journal)
    assert [row.title for row in rows] == [
        "Repaired a duration header",
        "Repaired a duration header",
        "Trimmed a song's start or end",
    ]
    assert {row.key.partition(":")[0] for row in rows} == {"lossless_repair"}
    assert all(row.undo_operation == SONG_UNDO and row.count == 1 for row in rows)


def test_the_limit_counts_trims_and_never_crowds_out_other_repairs(journal: _Journal) -> None:
    oldest = journal.run(*["trimmed"] * 3, folder="Oldest")
    journal.run("trimmed", kind="flac_rebuild")
    for _ in range(199):
        journal.run("trimmed", "trimmed")
    rows = _rows(journal)
    assert len(rows) == 201
    assert rows[-1].undo_operation_id == oldest
    assert "Repaired a FLAC file" in {row.title for row in rows}
    journal.run("trimmed", "trimmed")
    assert oldest not in {row.undo_operation_id for row in _rows(journal)}


def test_a_search_finds_a_song_inside_a_trim(journal: _Journal) -> None:
    journal.run(*["trimmed"] * 60, folder="Neon Atlas")
    journal.run(*["trimmed"] * 3, folder="Glasshouse")
    (found,) = _rows(journal, query="neon 059")
    assert found.title == "Trimmed 60 songs"
    assert _rows(journal, query="neon 061") == []
