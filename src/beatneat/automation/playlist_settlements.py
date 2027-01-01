"""Use the Playlists restore/leave confirmation for interrupted edits outside file transfers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy.orm import Session

from beatneat.application.batch_planning import plan_digest
from beatneat.application.plex_playlist_repeats import exact_entry_id
from beatneat.application.plex_playlist_writer import RecordedEntries, identities
from beatneat.automation.playlist_recovery import uncertain
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarryStore
from beatneat.db.plex_playlist_repeats import REPEAT_SPEC
from beatneat.db.plex_repair_journal import (
    PLAYLIST_RECIPE_SPEC,
    PLAYLIST_REPAIR_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
)
from beatneat.domain.plex_playlist_change import Order, pairs, restore_target, unconfirmed_add
from beatneat.ui.messages_tools_plex import (
    PLAYLIST_ADD_UNCONFIRMED,
    PLAYLIST_BRING_BACK,
    PLAYLIST_CARRY_INTERRUPTED,
    PLAYLIST_LEAVE,
)

if TYPE_CHECKING:
    from beatneat.automation.plex_playlist_operations import PlexPlaylistOperations
    from beatneat.automation.service import AutomationService

_PROBLEM = PLAYLIST_ADD_UNCONFIRMED.text


def paused_repair(entry: JournalEntry) -> bool:
    return entry.state in {"STARTED", "EDITED", "UNDO_FAILED"} and (
        not entry.started.get("entry_receipts")
        or entry.outcome.get("adding") is True
        or entry.state == "STARTED"
        or (
            entry.started.get("action") == "replace"
            and not exact_entry_id(entry.outcome.get("new_playlist_item_id"))
        )
    )


def _choices(journal: RepairJournal, entry: JournalEntry) -> list[str]:
    data = entry.started
    if entry.state in {"ABANDONED", "UNDONE", "FAILED"}:
        return []
    if data.get("source") == "repair_backup":
        return []
    if journal.spec == PLAYLIST_REPAIR_SPEC:
        if paused_repair(entry):
            return (
                ["restore", "leave"]
                if data.get("before") is not None or data.get("backup_id")
                else ["leave"]
            )
    elif journal.spec == REPEAT_SPEC:
        if data.get("kind") == "remove" and entry.state in {"STARTED", "EDIT_STEP"}:
            return ["restore", "leave"]
        if (
            data.get("kind") == "remove"
            and entry.state == "UNDO_STEP"
            and (
                not data.get("entry_receipts")
                or (
                    entry.outcome.get("kind") == "append"
                    and not exact_entry_id(entry.outcome.get("added_id"))
                )
            )
        ):
            return ["restore", "leave"]
    elif data.get("source") == "recovery":
        return ["undo"] if entry.state == "EDITED" else ["restore", "leave"]
    elif not data.get("created") and (
        uncertain(entry) or (data.get("recipe_id") and entry.state == "EDIT_STEP")
    ):
        return ["restore", "leave"]
    return []


def _close(journal: RepairJournal, entry: JournalEntry, leave: bool) -> list[NewJournalEvent]:
    steps = ["UNDONE"]
    if journal.spec == PLAYLIST_REPAIR_SPEC:
        if entry.state == "STARTED":
            steps = ["FAILED"]
    elif entry.state not in {"UNDO_STEP", "UNDO_STARTED"}:
        steps.insert(0, "UNDO_STARTED")
    return [
        NewJournalEvent(
            entry.entry_id,
            step,
            entry.run_id,
            entry.scope,
            PLAYLIST_LEAVE.text if leave else PLAYLIST_BRING_BACK.text,
            {"playlist_key": entry.started["playlist_key"], "kept": leave, "settled": True},
        )
        for step in steps
    ]


def repeat_backup(journal: RepairJournal, entry: JournalEntry) -> tuple[Order, list[int]]:
    """Read the original entry IDs and approved removals from the same atomic backup."""
    from beatneat.ui.messages_tools_plex import PLEX_REPEATS_INCOMPLETE

    parts = [event.details for event in journal.events(entry.entry_id) if "backup" in event.details]
    order = [pair for part in parts for pair in pairs(part["backup"])]
    removed = [item for part in parts for item in part["removed"]]
    if (
        len(order) != entry.started["before_count"]
        or plan_digest((order, removed)) != entry.started["backup_digest"]
    ):
        raise ValueError(PLEX_REPEATS_INCOMPLETE.text)
    RecordedEntries(order)
    return order, removed


def _saved(journal: RepairJournal, entry: JournalEntry, undo: bool) -> Order:
    data = entry.started
    if data.get("source") == "recovery":
        field = "backup_order" if undo else "goal"
        digest = data[field]
        order: Order = []
        for event in journal.events(entry.entry_id):
            if event.event_type != "EDIT_STEP":
                continue
            if undo and "new_backup" in event.details:
                order.clear()
                digest = event.details["new_backup"]
            order.extend(pairs(event.details.get(field, ())))
        if plan_digest(order) != digest:
            raise ValueError(_PROBLEM)
        return order
    if journal.spec == REPEAT_SPEC and data.get("paged"):
        return repeat_backup(journal, entry)[0]
    if journal.spec != PLAYLIST_RECIPE_SPEC:
        order = pairs(data["before"])
        RecordedEntries(order)
        if journal.spec == PLAYLIST_REPAIR_SPEC and plan_digest(order) != data["before_digest"]:
            raise ValueError(_PROBLEM)
        return order
    # Old refreshes saved the songs only. They provide a goal, never IDs to act on.
    if data.get("paged"):
        parts = [
            event.details for event in journal.events(entry.entry_id) if "backup" in event.details
        ]
        songs = [song for part in parts for song in part["backup"]]
        ids = [item for part in parts for item in part.get("before_ids", ())]
    else:
        songs = list(data["before_order"])
        ids = list(data.get("before_ids", ()))
    if ("backup_digest" in data and plan_digest(songs) != data["backup_digest"]) or len(
        songs
    ) != data.get("before_count", len(songs)):
        raise ValueError(_PROBLEM)
    if not data.get("entry_receipts"):
        return [(0, k) for k in songs]
    if "backup_ids_digest" in data and plan_digest(ids) != data["backup_ids_digest"]:
        raise ValueError(_PROBLEM)
    order = list(zip(ids, songs, strict=True))
    RecordedEntries(order)
    return order


class PlaylistWriteHolds:
    """Plex writers must all wait for the same unfinished additions."""

    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory
        self.changes = RepairJournal(factory, PLAYLIST_RECIPE_SPEC)
        self.repeats = RepairJournal(factory, REPEAT_SPEC)
        self.repairs = RepairJournal(factory, PLAYLIST_REPAIR_SPEC)

    def blocked_reason(
        self, machine: str, url: str, key: str, *, include_carries: bool = True
    ) -> str | None:
        """The same place shown by Restore and Leave, scoped to this server and playlist."""
        if key not in self.blocked(machine, url, include_carries=include_carries):
            return None
        scope = plan_digest(("plex-repeat-server-v1", machine, url))
        for entry in self.repeats.playlist_heads(["STARTED", "EDIT_STEP"]):
            if (
                entry.scope == scope
                and entry.started.get("kind") == "remove"
                and entry.started.get("playlist_key") == key
            ):
                return PLAYLIST_CARRY_INTERRUPTED.text.format(
                    name=entry.started["title"], position=entry.outcome.get("index", 0) + 1
                )
        return PLAYLIST_ADD_UNCONFIRMED.text

    def blocked(self, machine: str, url: str, *, include_carries: bool = True) -> set[str]:
        """No other writer may turn an unknown tail into a new removal or a return."""
        scopes = {plan_digest([machine, url]), plan_digest(("plex-repeat-server-v1", machine, url))}
        keys = set()
        for journal, entry in self._pending(include_created=True):
            if journal.spec == PLAYLIST_REPAIR_SPEC:
                if entry.started.get("machine", machine) != machine:
                    continue
            elif entry.scope not in scopes:
                continue
            if entry.started.get("created") or "leave" in _choices(journal, entry):
                key = entry.started.get("playlist_key") or entry.outcome.get("playlist_key")
                if key:
                    keys.add(str(key))
        if include_carries:
            for carry in PlexPlaylistCarryStore(self.factory).open_carries():
                place = carry.outcome.get("place") or {}
                if place.get("machine") == machine and unconfirmed_add(place):
                    keys.add(carry.playlist_key)
        return keys

    def _pending(
        self, *, include_created: bool = False
    ) -> list[tuple[RepairJournal, JournalEntry]]:
        # Creations have no earlier playlist to restore. Their Undo and Keep choices
        # stay in Activity, but other writers must still respect their pending Add.
        return [
            (journal, entry)
            for journal, states in (
                (self.changes, ["EDIT_STEP", "EDITED", "UNDO_STARTED", "UNDO_STEP"]),
                (self.repeats, ["STARTED", "EDIT_STEP", "UNDO_STEP"]),
                (self.repairs, ["STARTED", "EDITED", "UNDO_FAILED"]),
            )
            for entry in journal.playlist_heads(states)
            if _choices(journal, entry)
            or (
                include_created
                and journal.spec == PLAYLIST_RECIPE_SPEC
                and entry.started.get("created")
                and uncertain(entry)
            )
        ]


class PlaylistSettlements(PlaylistWriteHolds):
    def __init__(self, service: AutomationService) -> None:
        super().__init__(service.session_factory)
        self.service = service

    def repair_backup(self, change: str, key: str, title: str, machine: str, order: Order) -> str:
        """Large repairs use the playlist journal's bounded pages for their order copy."""
        identifier = uuid4().hex
        scope = plan_digest(["repair_backup", machine, key])

        def event(state: str, details: dict[str, Any]) -> NewJournalEvent:
            return NewJournalEvent(
                identifier, state, identifier, scope, "Saving the old playlist order", details
            )

        self.changes.append_many(
            [
                event(
                    "STARTED",
                    {
                        "source": "repair_backup",
                        "repair": change,
                        "title": title,
                        "playlist_key": key,
                    },
                ),
                *(
                    event("EDIT_STEP", {"order": order[i : i + 500]})
                    for i in range(0, len(order), 500)
                ),
                event("EDITED", {"digest": plan_digest(order)}),
            ]
        )
        if self._repair_order(identifier, change, plan_digest(order)) != order:
            raise ValueError(_PROBLEM)
        return identifier

    def _repair_order(self, identifier: str, change: str, digest: str) -> Order:
        events = self.changes.events(identifier)
        if (
            not events
            or events[0].details.get("repair") != change
            or events[0].details.get("source") != "repair_backup"
        ):
            raise ValueError(_PROBLEM)
        order = [(i, k) for event in events for i, k in event.details.get("order", ())]
        if events[-1].details.get("digest") != digest or plan_digest(order) != digest:
            raise ValueError(_PROBLEM)
        RecordedEntries(order)
        return order

    def rows(self) -> list[dict[str, Any]]:
        result = []
        for journal, entry in self._pending():
            data = entry.started
            choices = _choices(journal, entry)
            result.append(
                {
                    "carry_id": data.get("source_id", entry.entry_id),
                    "name": data.get("playlist_title") or data["title"],
                    "position": data.get(
                        "position", entry.outcome.get("offset", entry.outcome.get("index", 0)) + 1
                    ),
                    "unconfirmed_add": "undo" not in choices
                    and (not data.get("recipe_id") or uncertain(entry))
                    and not (
                        journal.spec == REPEAT_SPEC and entry.state in {"STARTED", "EDIT_STEP"}
                    ),
                    "choices": choices,
                }
            )
        return result

    def choose(
        self, operations: PlexPlaylistOperations, identifier: str, choice: str, confirm: str | None
    ) -> dict[str, Any]:
        matches = [
            (j, e)
            for j, e in self._pending()
            if e.started.get("source_id", e.entry_id) == identifier
        ]
        if len(matches) != 1:
            raise ValueError(_PROBLEM)
        journal, entry = matches[0]
        if choice not in _choices(journal, entry):
            raise ValueError(_PROBLEM)
        data = entry.started
        key = data["playlist_key"]
        name = data.get("playlist_title") or data["title"]
        preview: dict[str, Any] = {
            "carry_ids": [identifier],
            "settle": choice,
            "name": name,
            "playlist_key": key,
            "closing": {entry.entry_id: entry.event_count},
            "scope": entry.scope,
        }
        result = {"status": "settled", "settle": choice, "carry_ids": [identifier]}
        if choice == "leave":
            token = plan_digest(preview)
            if confirm is None:
                return {**preview, "confirmation_id": token, "preview_id": token}
            if confirm != token:
                raise ValueError(_PROBLEM)
            journal.append_many(_close(journal, entry, True))
            return result

        from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
        from beatneat.automation.plex_playlist_repeats import _server

        _, client, _ = self.service._configured_plex()
        machine, scope = PlexPlaylistRecipes._server(client)
        if journal.spec == REPEAT_SPEC:
            server = _server(client)
            if server.scope != entry.scope or server.fingerprint != data.get("fingerprint"):
                raise ValueError(_PROBLEM)
        elif journal.spec == PLAYLIST_REPAIR_SPEC:
            if data.get("machine") != machine:
                raise ValueError(_PROBLEM)
        elif scope != entry.scope:
            raise ValueError(_PROBLEM)
        recipes = PlexPlaylistRecipes(self.service)
        recipes._require_target(client, key, name)
        entries = client.list_playlist_items(key)
        live = list(identities(entries))
        RecordedEntries(live)
        recovery = data.get("source") == "recovery"
        undo = choice == "undo" or (recovery and entry.state in {"UNDO_STARTED", "UNDO_STEP"})
        if choice == "undo" and entry.outcome.get("order") != plan_digest(live):
            raise ValueError(_PROBLEM)
        if journal.spec == PLAYLIST_REPAIR_SPEC and data.get("backup_id"):
            goal = self._repair_order(data["backup_id"], entry.entry_id, data["before_digest"])
        else:
            goal = _saved(journal, entry, undo)
        preview.update(machine=machine, current=live, before=goal)
        token = plan_digest(preview)
        if confirm is None:
            return {**preview, "confirmation_id": token, "preview_id": token}
        if confirm != token:
            raise ValueError(_PROBLEM)

        # A recovery is a separate change with a single-use Undo. Close the old
        # intent and save both complete orders in the same SQLite transaction.
        change = entry.entry_id if recovery else uuid4().hex

        def event(state: str, details: dict[str, Any]) -> NewJournalEvent:
            return NewJournalEvent(
                change,
                state,
                change,
                scope,
                PLAYLIST_BRING_BACK.text,
                {"playlist_key": key, **details},
            )

        if not recovery:

            def begin(session: Session) -> list[NewJournalEvent]:
                journal.append_in_session(session, _close(journal, entry, False))
                events = [
                    event(
                        "STARTED",
                        {
                            "title": name,
                            "source": "recovery",
                            "source_id": identifier,
                            "before_count": len(live),
                            "after_count": len(goal),
                            "backup_order": plan_digest(live),
                            "goal": plan_digest(goal),
                        },
                    )
                ]
                for field, rows in (("backup_order", live), ("goal", goal)):
                    events.extend(
                        event("EDIT_STEP", {field: rows[i : i + 500]})
                        for i in range(0, len(rows), 500)
                    )
                events.append(event("EDIT_STEP", {"confirmation": token}))
                return events

            self.changes.append_built(begin)
            saved = self.changes.entry(change)
            if (
                not saved
                or _saved(self.changes, saved, True) != live
                or _saved(self.changes, saved, False) != goal
            ):
                raise ValueError(_PROBLEM)
        elif undo:
            state = "UNDO_STARTED" if choice == "undo" else "UNDO_STEP"
            self.changes.append(event(state, {"confirmation": token}))
        else:
            # Fresh consent covers every later edit, including a previous unconfirmed Add.
            # Its Undo must put back the exact order shown in this new preview.
            self.changes.append_many(
                [
                    event("EDIT_STEP", {"new_backup": plan_digest(live), "confirmation": token}),
                    *(
                        event("EDIT_STEP", {"backup_order": live[i : i + 500]})
                        for i in range(0, len(live), 500)
                    ),
                ]
            )
            if _saved(self.changes, entry, True) != live:
                raise ValueError(_PROBLEM)

        place: dict[str, Any] = {
            "machine": machine,
            "base": live,
            "wanted": restore_target(goal, live),
        }

        def save() -> None:
            self.changes.append(
                event(
                    "UNDO_STEP" if undo else "EDIT_STEP",
                    {
                        "request": place.get("request"),
                        "added_id": place.get("added"),
                        "order": plan_digest(place["base"]),
                    },
                )
            )

        if identities(client.list_playlist_items(key)) != tuple(live):
            raise ValueError(_PROBLEM)
        final = operations.drive_order(client, key, entries, place, machine, save)
        recipes._require_target(client, key, name)
        if (
            PlexPlaylistRecipes._server(client) != (machine, scope)
            or client.list_playlist_items(key) != final
        ):
            raise ValueError(_PROBLEM)
        self.changes.append(
            event("UNDONE" if undo else "EDITED", {"order": plan_digest(identities(final))})
        )
        return result
