"""What the write of a measuring tool did to each file, read from the journal (0.9.10).

Audio leveling, the Sound workshop, BPM and key, and Mood write as an operation run. A run that
ends early (it failed, it was cancelled, its server went away) keeps no list of what it wrote; the
journal does. These functions only read, so a window that may not write can ask as well.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

from beatneat.application.format_conversion_transactions import (
    NEW_STAYS,
    UNDOABLE,
    FormatConversionTransactions,
    what_it_says,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.automation.mood_batch_write import MOOD_BATCH_EXECUTE, MoodBatchWrite
from beatneat.automation.tempo_key_batch_write import (
    TEMPO_KEY_BATCH_EXECUTE,
    TempoKeyBatchWrite,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.plex_repair_journal import JournalEntry
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.sound_check_repository import SoundCheckStore
from beatneat.domain.format_conversion import left_as_changed

LEVELING_EXECUTE: Final = "library.leveling.execute"
SOUND_EXECUTE: Final = "library.sound.execute"
# These keep what they wrote in the journal of format conversions, not in that of tags.
_NEW_FILES: Final = frozenset({LEVELING_EXECUTE, SOUND_EXECUTE})
# Where a tag batch keeps what was confirmed.
_TAG_PLANS: Final[Mapping[str, str]] = {
    TEMPO_KEY_BATCH_EXECUTE: TempoKeyBatchWrite._plans,
    MOOD_BATCH_EXECUTE: MoodBatchWrite._plans,
}
_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_COMPENSATED: Final = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
# The file is back, and only the Library still has to follow.
_FILE_IS_BACK: Final = _COMMITTED | {"FILESYSTEM_COMMITTED", "PROJECTION_INTENT"}

# The steps of a leveling write that say themselves why it, or its Undo, did not finish.
_STOPPED: Final = frozenset({"RECOVERY_REQUIRED", "UNDO_FAILED"})
# In the outcome of an album's file that waits for the album: Undo refuses it until then.
_ALBUM_WAITS: Final = "leveling_album_compensation"

type WriteState = Literal["written", "undone", "failed", "unfinished"]


@dataclass(frozen=True, slots=True)
class FileWrite:
    """One file that a confirmed write took. ``unfinished``: the journal does not say yet whether
    the change stays. A file that is not listed was never touched. ``operation_id`` is the Undo of
    a written file, and of an unfinished one when Undo takes it as it is."""

    path: str
    state: WriteState
    operation_id: str
    message: str = ""


def writing_run(sessions: SessionFactory, operation: str, confirmation_id: str) -> str | None:
    """The run that took this confirmation, or None: then no write of it has started."""

    if operation == LEVELING_EXECUTE:
        return FormatConversionTransactions(sessions).album_store.claimed_by(confirmation_id)
    if operation == SOUND_EXECUTE:
        return SoundCheckStore(sessions).writer(confirmation_id)
    plan = _tag_plan(sessions, operation, confirmation_id)
    owner = plan.get("run_id") if plan else None
    return str(owner) if owner else None


def written_files(
    sessions: SessionFactory,
    operation: str,
    confirmation_id: str,
    paths: Collection[str] | None = None,
) -> tuple[FileWrite, ...]:
    """Every file that the write of this confirmation took (only those of ``paths``, if given), in
    the order of the plan."""

    found = (
        _made(sessions, operation, confirmation_id, paths)
        if operation in _NEW_FILES
        else _tagged(sessions, operation, confirmation_id, paths)
    )
    return tuple(found)


def is_undone(sessions: SessionFactory, operation: str, operation_id: str) -> bool:
    """Whether the change with this Undo is undone: the file holds what it held before. A leveling
    write that had stopped in the middle ends as ``FAILED`` then."""

    if operation in _NEW_FILES:
        entry = FormatConversionTransactions(sessions).journal.entry(operation_id)
        return (
            entry is not None
            and _state_of(entry) in {"undone", "failed"}
            and not left_as_changed({"state": entry.state, "outcome": entry.outcome})
        )
    return _undone(FileTransactionEventStore(sessions), operation_id)


def is_over(sessions: SessionFactory, operation: str, operation_id: str) -> bool:
    """0.9.10: whether a leveling write that had stopped in the middle has ended, so that there is
    nothing left to undo, also when another program's file stays at the song's place."""

    return operation == LEVELING_EXECUTE and _made_state(sessions, operation_id) == "failed"


def is_in_doubt(sessions: SessionFactory, operation: str, operation_id: str) -> bool:
    """Whether the write of a new file, or its Undo, stopped in the middle. The Undo of a tag
    batch says this itself."""

    return operation in _NEW_FILES and _made_state(sessions, operation_id) == "unfinished"


def _made_state(sessions: SessionFactory, operation_id: str) -> WriteState | None:
    entry = FormatConversionTransactions(sessions).journal.entry(operation_id)
    return None if entry is None else _state_of(entry)


def _state_of(entry: JournalEntry) -> WriteState:
    states: Mapping[str, WriteState] = {
        "COMMITTED": "written",
        "UNDONE": "undone",
        "FAILED": "failed",
    }
    if entry.state in _STOPPED and entry.outcome.get(NEW_STAYS):
        return "written"  # the leveled file is at its place; it was changed since
    return states.get(entry.state, "unfinished")


def _undone(journal: FileTransactionEventStore, operation_id: str) -> bool:
    return any(head.event_type in _FILE_IS_BACK for head in journal.undo_heads(operation_id))


def _made(
    sessions: SessionFactory,
    operation: str,
    confirmation_id: str,
    paths: Collection[str] | None,
) -> Iterator[FileWrite]:
    transactions = FormatConversionTransactions(sessions)
    run_id = writing_run(sessions, operation, confirmation_id)
    if run_id is None:
        return
    # An album is written whole or not at all: until it is settled its tracks may go back.
    unsettled = {
        operation_id
        for album in transactions.album_store.pending_albums()
        for operation_id in album.operation_ids
    }
    # A song that was put back when its write went on has a second entry, which counts.
    entries = {entry.scope: entry for entry in transactions.journal.run_entries(run_id)}
    for entry in entries.values():
        if paths is not None and entry.scope not in paths:
            continue
        state, operation_id, message = _state_of(entry), entry.entry_id, entry.message
        waits = entry.entry_id in unsettled or entry.outcome.get(_ALBUM_WAITS) is not None
        if waits and state == "written":
            state = "unfinished"
        if state == "unfinished":
            if waits or entry.state not in UNDOABLE:
                operation_id = ""
            # Of a track that waits for its album, only a stopped one can say more.
            message = "" if waits and entry.state not in _STOPPED else what_it_says(entry)
        yield FileWrite(entry.scope, state, operation_id, message)


def _tagged(
    sessions: SessionFactory,
    operation: str,
    confirmation_id: str,
    paths: Collection[str] | None,
) -> Iterator[FileWrite]:
    journal = FileTransactionEventStore(sessions)
    plan = _tag_plan(sessions, operation, confirmation_id)
    for item in cast("list[dict[str, Any]]", plan["items"]) if plan else ():
        if paths is not None and item["path"] not in paths:
            continue
        pause_for_gui()
        event = journal.latest_apply_for_decision(item["decision_id"])
        if event is None:
            continue
        state: WriteState = "unfinished"
        if event.event_type in _COMPENSATED:
            state = "failed"
        elif event.event_type in _COMMITTED:
            state = "undone" if _undone(journal, event.operation_id) else "written"
        # Undo takes a finished write only. That of the whole batch finishes the others first.
        change = "" if state == "unfinished" else event.operation_id
        yield FileWrite(str(item["path"]), state, change)


def _tag_plan(
    sessions: SessionFactory, operation: str, confirmation_id: str
) -> dict[str, object] | None:
    with sessions() as session:
        record = ProviderCacheRepository(session).get(
            provider=_TAG_PLANS[operation], key=confirmation_id
        )
        return None if record is None else dict(record.payload)


__all__ = [
    "LEVELING_EXECUTE",
    "SOUND_EXECUTE",
    "FileWrite",
    "WriteState",
    "is_in_doubt",
    "is_undone",
    "writing_run",
    "written_files",
]
