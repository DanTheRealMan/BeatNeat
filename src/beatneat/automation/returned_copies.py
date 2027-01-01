"""0.9.10: a kept copy that left Plex and came back keeps only its own stars, plays and tags.

A removed song gives its Plex rating, plays and tags to the copy that stays (a carry), and its
restore takes them back from there. When that copy was itself removed for another one meanwhile,
its Plex item is gone. Two cases:

* the copy is back already (:func:`from_returned`): what the carry gave is on its new Plex item, or
  still waits to go there. It is taken from the item, or from what waits;
* the copy is still away (``plex_gone`` in the carry's outcome): its removal's record holds both
  songs' values. When it comes back, :func:`own_values` leaves out what was not its own.

Nothing is taken on a guess: the journals must show that the values went along.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from beatneat.automation.rename_user_data import (
    _CARRY_LOCK,
    HELD_KEY,
    OPEN_STATES,
    _sources,
    is_restored,
)
from beatneat.automation.restore_undo_plex import everything, same_item, still_given, without
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_repair_journal import (
    RENAME_USER_DATA_SPEC,
    USER_DATA_CARRY_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
)
from beatneat.domain.plex_user_data import PlexUserData

# The carries whose values a kept copy did not get back with its own.
WITHOUT_KEY: Final = "without_carries"


@dataclass(frozen=True, slots=True)
class Returned:
    """Where a carry's values are now, after the kept copy came back."""

    # Its new Plex item, the part of the carry that it was given there, and what it held before.
    key: str | None = None
    given: Mapping[str, Any] = field(default_factory=dict)
    held: PlexUserData | None = None
    # The field receipts belong to the return, not the earlier removal.
    field_operation: str | None = None
    # They were taken from what still waits for Plex.
    from_waiting: bool = False
    # Why nothing can be said about them now; the carry stays open.
    unsure: str | None = None

    def on(self, item: PlexUserData, applied: Mapping[str, Any]) -> Mapping[str, Any]:
        """The part of the carry that its new item holds. A song that Plex knows by its identity
        kept its rating and plays without being given them."""

        held = self.held
        kept = held is not None and same_item(held, item) and item.view_count >= held.view_count
        return applied if kept else self.given


def from_returned(
    factory: SessionFactory, path: str, applied: Mapping[str, Any]
) -> Returned | None:
    """Follow a carry to the kept copy's newest Plex item. None: the copy did not come back.
    What still waits for Plex is taken here at once."""

    journal = RepairJournal(factory, RENAME_USER_DATA_SPEC)
    with _CARRY_LOCK:
        entry = _newest(journal, path, str(applied.get("target_rating_key") or ""))
        if entry is None:
            return None
        held = _sources(entry)[0][1]
        if still_given(applied, held) != "stands" or entry.state == "UNDONE":
            return Returned()
        if entry.state == "STARTED" or "restore_intent" in entry.outcome:
            return Returned(unsure="the kept copy's own values are on their way to Plex")
        if entry.state in OPEN_STATES:
            journal.append(
                NewJournalEvent(
                    entry_id=entry.entry_id,
                    event_type="FAILED",  # the journal's state for: try again
                    run_id=entry.run_id,
                    scope=entry.scope,
                    message="What this song got from a copy that is back too is not its own.",
                    details={
                        **entry.outcome,
                        HELD_KEY: without(held, applied, everything(applied)).document(),
                    },
                )
            )
            return Returned(from_waiting=True)
        return _on_item(entry, held, applied)


def _newest(journal: RepairJournal, path: str, key: str) -> JournalEntry | None:
    """The newest return of the song that began with the Plex item ``key``."""

    wanted: str | None = key
    found = None
    entries = [entry for entry in journal.scope_entries([path]) if is_restored(entry)]
    for entry in sorted(entries, key=lambda item: item.sequence):
        sources = _sources(entry)
        if entry.state == "ABANDONED" or not sources or sources[0][1].rating_key != wanted:
            continue
        found, wanted = entry, _item(entry)
    return found


def _item(entry: JournalEntry) -> str | None:
    applied = entry.outcome.get("applied")
    key = applied.get("target_rating_key") if isinstance(applied, Mapping) else None
    return key or entry.outcome.get("target_rating_key") or None


def _on_item(entry: JournalEntry, held: PlexUserData, applied: Mapping[str, Any]) -> Returned:
    """The part of the carry that the copy's new Plex item got with the copy's own values."""

    key, gave = _item(entry), entry.outcome.get("applied")
    if key is None or "shared_with" in entry.outcome:
        return Returned()
    gave = gave if isinstance(gave, Mapping) else {}
    added = int(applied.get("plays_added") or 0)
    # Of plays that did not all arrive, the copy's own come first.
    plays = min(added, max(0, int(gave.get("plays_added") or 0) - (held.view_count - added)))
    tags: dict[str, Any] = {}
    given_tags = gave.get("tags") or {}
    for kind, info in (applied.get("tags") or {}).items():
        there = given_tags.get(kind) if isinstance(info, Mapping) else None
        if isinstance(there, Mapping):
            have = {str(value).casefold() for value in there.get("added") or ()}
            if values := [v for v in info.get("added") or () if str(v).casefold() in have]:
                tags[str(kind)] = {"added": values, "was_locked": bool(there.get("was_locked"))}
    return Returned(
        key,
        {
            "rating": applied.get("rating") if isinstance(gave.get("rating"), Mapping) else None,
            "plays_added": plays,
            "tags": tags,
        },
        held,
        field_operation=entry.entry_id,
    )


def own_values(
    factory: SessionFactory, path: str, held: Mapping[str, Any]
) -> tuple[Mapping[str, Any], list[str]]:
    """What a kept copy that comes back held in Plex, without what songs gave it that came back
    while it was away; and those carries."""

    data = PlexUserData.from_document(held)
    if data.rating_key is None:
        return held, []
    left_out: list[str] = []
    entries = RepairJournal(factory, USER_DATA_CARRY_SPEC).scope_entries([path])
    for entry in sorted(entries, key=lambda item: item.sequence, reverse=True):
        applied, undone = entry.outcome.get("applied"), entry.outcome.get("undone")
        if (
            entry.state in {"UNDONE", "UNDO_FAILED"}
            and isinstance(applied, Mapping)
            and isinstance(undone, Mapping)
            and undone.get("plex_gone") is True
            and applied.get("target_rating_key") == data.rating_key
            and still_given(applied, data) == "stands"
        ):
            data = without(data, applied, everything(applied))
            left_out.append(entry.entry_id)
    return (data.document() if left_out else held), left_out


def left_out_carries(factory: SessionFactory, paths: list[str]) -> dict[str, JournalEntry]:
    """The carries that kept copies came back without, each with that return."""

    journal = RepairJournal(factory, RENAME_USER_DATA_SPEC)
    return {
        str(carry): entry
        for entry in journal.scope_entries(paths)
        if is_restored(entry) and entry.state != "ABANDONED"
        for carry in entry.started.get(WITHOUT_KEY) or ()
    }


__all__ = ["WITHOUT_KEY", "Returned", "from_returned", "left_out_carries", "own_values"]
