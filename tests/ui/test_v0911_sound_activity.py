"""0.9.11: what Activity, Earlier failures and the media servers are told of the workshop."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.application.test_v0911_sound_copies import Shelf, shelf
from tests.unit.application.test_v0911_sound_origins import record

from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.application.earlier_failures import _INTENT, _SOUND_ACTIONS
from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.sound_activity import (
    BY_WORKSHOP,
    SOUND_COPY,
    SOUND_COPY_TAGS,
    SOUND_REPLACED,
    SOUND_SOURCES,
    sound_words,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC
from beatneat.db.media_server_receipts import (
    media_changes_for_operation,
    media_fields_set_for_operation,
)
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal
from beatneat.ui.activity_wiring import tool_undo_spec
from beatneat.ui.home_activity import row_detail, row_shape, row_tone

__all__ = ["shelf"]
SONG = "M:\\Music\\Paper Boats\\Tide.flac"
RUN = "d" * 32
DONE = ("STAGED", "COMMITTED")


@pytest.fixture
def sessions(tmp_path: Path) -> Iterator[SessionFactory]:
    yield create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def write(factory: SessionFactory, target: str, details: dict[str, Any], *states: str) -> None:
    entry, started = uuid4().hex, {"target": target, "backup": "R:\\Tide.flac", **details}
    song = str(Path(target.replace(" (tone)", "")).with_suffix(".flac"))
    events = [NewJournalEvent(entry, "STARTED", RUN, song, "Started.", started)]
    events += [NewJournalEvent(entry, state, RUN, song, f"{state}.", {}) for state in states]
    RepairJournal(factory, FORMAT_CONVERSION_SPEC).append_many(tuple(events))


def sound(*steps: str, kept: bool, mark: str = "changes") -> dict[str, Any]:
    return {"sound": record(*steps, mark=mark).document(), "retire_source": not kept}


UNDONE = (*DONE, "UNDO_STARTED", "UNDONE")


@pytest.mark.parametrize(
    ("details", "states", "title", "source", "tail"),
    [
        (
            sound("tone", "loudness", kept=True),
            DONE,
            "Made 2 copies",
            SOUND_COPY,
            f"Tone, Same loudness · {BY_WORKSHOP} · originals stay as they are",
        ),
        (
            sound("tone", kept=False),
            DONE,
            "Changed the sound of 2 songs",
            SOUND_REPLACED,
            f"Tone · {BY_WORKSHOP} · originals kept in the recovery folder",
        ),
        (
            sound(kept=False, mark="keeps"),
            DONE,
            "Made new files for 2 songs",
            SOUND_REPLACED,
            f"{BY_WORKSHOP} · originals kept in the recovery folder",
        ),
        (
            {"copy_tags": {"changed": ["title"]}, "retire_source": True},
            DONE,
            "Updated the tags of 2 copies",
            SOUND_COPY_TAGS,
            f"{BY_WORKSHOP} · earlier versions kept in the recovery folder",
        ),
        (
            sound("tone", kept=True),
            UNDONE,
            "Undid the making of 2 copies",
            SOUND_COPY,
            f"Tone · {BY_WORKSHOP}",
        ),
        (sound("tone", kept=True), ("FAILED",), "Making copies stopped", SOUND_COPY, "FAILED"),
    ],
)
def test_a_run_of_the_workshop_says_what_it_made(
    sessions: SessionFactory,
    details: dict[str, Any],
    states: tuple[str, ...],
    title: str,
    source: str,
    tail: str,
) -> None:
    for name in ("Tide (tone).flac", "Low Tide (tone).flac"):
        write(sessions, f"M:\\Music\\Paper Boats\\{name}", details, *states)
    (entry,) = read_activity(sessions).entries
    assert (entry.title, entry.source) == (title, source)
    assert entry.detail == f"Paper Boats · {tail}" or entry.detail.endswith(tail)
    assert "onversion" not in entry.title + entry.detail
    assert "by you" not in row_detail(entry)
    assert row_shape(entry) in {"swap", "levels", "tag", "undo"}
    assert row_tone(entry) == {DONE: "write", UNDONE: "undo"}.get(states, "fail")


def test_a_conversion_beside_the_workshop_keeps_its_words(sessions: SessionFactory) -> None:
    write(sessions, SONG.replace(".flac", ".mp3"), {"retire_source": False}, *DONE)
    (entry,) = read_activity(sessions).entries
    assert (entry.title, entry.source) == ("Converted 1 file to MP3", "format_conversion")
    assert sound_words([{}, {"sound": {}}]) is None


@pytest.mark.parametrize("source", sorted(SOUND_SOURCES))
def test_the_undo_of_one_file_says_what_becomes_of_it(
    sessions: SessionFactory, source: str
) -> None:
    from dataclasses import replace

    write(sessions, SONG, sound("tone", kept=False), *DONE)
    (entry,) = read_activity(sessions).entries
    spec = tool_undo_spec(replace(entry, source=source))
    text = f"{spec.summary} {spec.steps} {spec.confirm_label} {spec.rows}"
    assert "conversion" not in text and "leveling" not in text
    restored = "original is in its place again" in spec.summary
    assert restored == (source == SOUND_REPLACED)
    assert ("stays as it is" in spec.summary) == (source == SOUND_COPY)


def test_each_write_of_the_workshop_has_words_in_earlier_failures() -> None:
    assert set(_SOUND_ACTIONS) == SOUND_SOURCES
    assert set(_SOUND_ACTIONS.values()) <= set(_INTENT)


def test_a_corrected_copy_is_told_to_the_media_servers(shelf: Shelf) -> None:
    shelf.edit(shelf.original, "Tide")
    operation = shelf.update()[shelf.toned.name].operation_id
    assert operation is not None
    sessions = shelf.service.session_factory
    (change,) = media_changes_for_operation(sessions, operation)
    assert (Path(change[0]), change[1]) == (shelf.toned, "modified")
    (fields,) = media_fields_set_for_operation(sessions, operation).values()
    assert fields == {"title"}

    entry = next(
        entry for entry in read_activity(sessions).entries if entry.source == SOUND_COPY_TAGS
    )
    assert entry.title == "Updated the tags of 2 copies"
    items = read_activity_detail(sessions, entry).undo_items
    assert {item.title for item in items} == {shelf.toned.name, shelf.small.name}
    FormatConversionTransactions(sessions).undo(operation)
    (undone,) = media_changes_for_operation(sessions, operation)
    assert undone == change
    assert media_fields_set_for_operation(sessions, operation)[change[0]] == {"title"}
