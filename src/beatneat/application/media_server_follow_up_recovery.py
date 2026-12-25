"""Shared recovery of journaled JRiver and Kodi follow-ups."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from sqlalchemy import Connection
from sqlalchemy.orm import sessionmaker

from beatneat.db.media_server_follow_up import (
    OPEN_STATES,
    STEP_STATES,
    MediaServerFollowUpJournal,
    latest_preview,
)
from beatneat.db.plex_repair_journal import JournalEntry, JournalEvent
from beatneat.providers.media_server_http import MediaServerRequestError

FINISHED_STEPS: Final = frozenset({"ENTRY_APPLIED", "ENTRY_REFUSED", "ENTRY_FAILED"})
RESUMABLE: Final = frozenset({"STOPPED", *STEP_STATES})
UNDOABLE_HEADS: Final = frozenset(
    {"COMPLETED", "UNDO_STARTED", "ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED", *RESUMABLE}
)

type Details = Mapping[str, Any]
# (restored, why not), optionally with details the line's Undo event journals too (0.8.64).
# ``unfinished`` (0.9.9) names a playlist that BeatNeat cleared and couldn't fill: its line stays
# open, so the next Undo tries it again.
type RestoreLine = Callable[
    [Details, Details, Details | None], tuple[bool, str] | tuple[bool, str, Details]
]


def line_states(events: Sequence[JournalEvent]) -> dict[int, str]:
    states: dict[int, str] = {}
    for event in events:
        number = event.details.get("n")
        if event.event_type == "PREVIEWED":
            states.clear()
        elif event.event_type.startswith("ENTRY_") and isinstance(number, int):
            states[number] = event.event_type
    return states


def line_backups(events: Sequence[JournalEvent]) -> dict[int, Details]:
    """Keep each line's first read-back backup under the current preview."""

    backups: dict[int, Details] = {}
    for event in events:
        number = event.details.get("n")
        if event.event_type == "PREVIEWED":
            backups.clear()
        elif event.event_type == "ENTRY_BACKUP" and isinstance(number, int):
            backups.setdefault(number, event.details)
    return backups


def done_count(events: Sequence[JournalEvent]) -> int:
    return sum(state in FINISHED_STEPS for state in line_states(events).values())


def undo_follow_up(
    journal: MediaServerFollowUpJournal,
    entry: JournalEntry,
    events: Sequence[JournalEvent],
    *,
    label: str,
    identity_field: str,
    restore: RestoreLine,
    request_reason: Callable[[MediaServerRequestError], str],
    started: Details | None = None,
) -> dict[str, Any]:
    """Undo journaled changes in reverse order, including a write with a lost response.

    Each engine validates its own connection and file identity and decides if a backup can
    be restored. It also handles the case where the remote entry already holds the backup.
    ``started`` (0.9.9): what the journal keeps with the start of this Undo.
    """

    preview = latest_preview(events)
    lines = {
        int(line["n"]): line for line in (preview.details.get("lines") if preview else ()) or ()
    }
    backups = line_backups(events)
    applied: dict[int, Details] = {}
    undone = 0
    left_alone: list[dict[str, Any]] = []
    unfinished: list[dict[str, Any]] = []
    states = line_states(events)
    for event in events:
        number = event.details.get("n")
        if not isinstance(number, int) or number not in lines:
            continue
        if event.event_type == "ENTRY_APPLIED":
            applied[number] = event.details
        elif event.event_type == "ENTRY_UNDONE" and not event.details.get("unchanged"):
            undone += 1
        elif event.event_type == "ENTRY_UNDO_SKIPPED":
            left_alone.append(
                {"n": number, "file": lines[number].get("file"), "reason": event.details["reason"]}
            )

    follow_up, scope = entry.entry_id, entry.scope
    journal.stop_interrupted(entry)
    journal.append(follow_up, scope, "UNDO_STARTED", "Undo started.", started)
    for number in sorted(backups.keys() & lines.keys(), reverse=True):
        if states[number] in {"ENTRY_UNDONE", "ENTRY_UNDO_SKIPPED"}:
            continue
        line, before = lines[number], backups[number]
        try:
            ok, reason, *more = restore(line, before, applied.get(number))
        except MediaServerRequestError as error:
            journal.append(
                follow_up,
                scope,
                "UNDO_STARTED",
                f"{label} stopped answering during Undo. Undo again to finish.",
                {"reason": request_reason(error)},
            )
            return {
                "status": "stopped",
                "follow_up_id": follow_up,
                "undone_count": undone,
                "left_alone": left_alone,
            }
        extra = dict(more[0]) if more else {}
        if not ok and extra.get("unfinished"):
            unfinished.append({"n": number, "name": extra["unfinished"], "reason": reason})
            continue
        # 0.8.64: a line with nothing to restore (``unchanged``) is done, and not counted.
        unchanged = ok and bool(extra.get("unchanged"))
        journal.append(
            follow_up,
            scope,
            "ENTRY_UNDONE" if ok else "ENTRY_UNDO_SKIPPED",
            (reason or "Nothing to restore.") if unchanged else "Restored." if ok else reason,
            {
                **extra,
                "n": number,
                identity_field: before[identity_field],
                "reason": "" if ok else reason,
            },
        )
        if not ok:
            left_alone.append({"n": number, "file": line.get("file"), "reason": reason})
        elif not unchanged:
            undone += 1
    if unfinished:
        journal.append(
            follow_up,
            scope,
            "UNDO_STARTED",
            f"{label} holds only a part of a playlist now. Undo again to finish.",
            {"reason": "playlist_short"},
        )
        return {
            "status": "stopped",
            "follow_up_id": follow_up,
            "undone_count": undone,
            "left_alone": left_alone,
            "unfinished": unfinished,
        }
    skipped = len(left_alone)
    journal.append(
        follow_up,
        scope,
        "UNDONE",
        f"{label}: {undone:,} restored, {skipped:,} left alone.",
        {"undone": undone, "skipped": skipped},
    )
    return {
        "status": "partial" if skipped else "undone",
        "follow_up_id": follow_up,
        "undone_count": undone,
        "left_alone": left_alone,
    }


def discard_media_server_send(
    connection: Connection, arguments: Mapping[str, Any], result: object
) -> dict[str, Any]:
    """Cancel this run's remaining preview lines in its run transaction."""

    journal = MediaServerFollowUpJournal(sessionmaker(bind=connection))
    sent = not_sent = unverified = 0
    undo_ids = []
    for entry in journal.confirmed_entries(arguments["confirmation_id"]):
        events = journal.events(entry.entry_id)
        preview = latest_preview(events)
        if preview is None:
            continue
        numbers = {
            int(line["n"]) for line in preview.details["lines"] if line["action"] != "report"
        }
        applied = {
            event.details["n"]
            for event in events
            if event.event_index > preview.event_index and event.event_type == "ENTRY_APPLIED"
        }
        backups = line_backups(events)
        uncertain = (numbers & backups.keys()) - applied
        sent += len(numbers & applied)
        unverified += len(uncertain)
        not_sent += len(numbers - applied - uncertain)
        if entry.state in (*OPEN_STATES, *STEP_STATES):
            journal.cancel_open(entry)
        if backups and entry.state != "UNDONE":
            undo_ids.append(entry.entry_id)

    receipt = dict(result) if isinstance(result, Mapping) else {}
    return {
        **receipt,
        "status": "cancelled",
        "sent_count": sent,
        "not_sent_count": not_sent,
        "unverified_count": unverified,
        "message": (
            f"{sent:,} entries sent, {not_sent:,} not sent"
            + (f", {unverified:,} still need verification." if unverified else ".")
        ),
        "undo": {"operation": "media_servers.follow_up.undo", "follow_up_ids": undo_ids},
    }
