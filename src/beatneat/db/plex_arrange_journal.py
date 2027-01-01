"""The journal of arranged Plex playlists (0.9.11), in ``plex_playlist_recipe_events``.

The table's guard allows one unfinished change of a Plex playlist per server, whoever began it: a
saved rule, a playlist made from a file, or the Playlists page. ``source`` in the first event tells
them apart: ``arrange`` is a change of the Playlists page.

Each event of a change goes behind the one its writer saw last. So when another program took the
change over meanwhile, the next event fails, and with it the command it announces.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from beatneat.application.batch_planning import plan_digest
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_repair_journal import (
    PLAYLIST_RECIPE_SPEC,
    JournalEvent,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)

type Details = dict[str, Any]

ARRANGE_SOURCE: Final = "arrange"
# What BeatNeat found or began to wait for after a change was closed: an entry of its own, because
# nothing may follow the end of a change. ``of`` names the change, ``event`` its newest event then.
LOOK_SOURCE: Final = "arrange_look"
_CLOSED: Final = frozenset({"EDITED", "ABANDONED", "UNDONE"})
_OPEN: Final = "head.event_type NOT IN ('EDITED', 'ABANDONED', 'UNDONE')"
_ARRANGED: Final = "json_extract(start.payload_document, '$.details.source') = 'arrange'"
_MAX_ROWS, _MAX_BYTES = 2_000, 60_000


@dataclass(frozen=True, slots=True)
class ArrangeHead:
    """A change by its first and its newest event."""

    change_id: str
    scope: str
    state: str
    changed_at: str
    events: int
    started: Details
    latest: Details

    @property
    def source(self) -> str:
        return str(self.started.get("source") or "recipe")

    @property
    def open(self) -> bool:
        return self.state not in _CLOSED

    @property
    def back(self) -> bool:
        """Whether it was going back to the old order."""

        return self.state.startswith("UNDO")


def chunks(rows: Sequence[Any]) -> list[tuple[int, list[Any]]]:
    """``rows`` in parts that fit into one event each: (where the part begins, the part)."""

    parts: list[tuple[int, list[Any]]] = []
    size = _MAX_BYTES
    for place, row in enumerate(rows):
        length = len(json.dumps(row, ensure_ascii=False).encode()) + 1
        if size + length > _MAX_BYTES or len(parts[-1][1]) == _MAX_ROWS:
            parts.append((place, []))
            size = 0
        parts[-1][1].append(row)
        size += length
    return parts


class PlexArrangeJournal:
    def __init__(self, factory: SessionFactory) -> None:
        self.factory = factory
        self.journal = RepairJournal(factory, PLAYLIST_RECIPE_SPEC)

    # ---- reading --------------------------------------------------------------------------------
    def _heads(
        self, where: str, values: Mapping[str, Any], limit: int = -1
    ) -> tuple[ArrangeHead, ...]:
        """The orders are long, so only the first and the newest event are read."""

        with self.factory() as session:
            rows = session.execute(
                text(
                    "WITH heads AS (SELECT edit_id, max(event_index) AS head, "  # nosec B608
                    "max(sequence) AS newest FROM plex_playlist_recipe_events GROUP BY edit_id) "
                    "SELECT head.edit_id, head.server_scope, head.event_type, head.occurred_at, "
                    "head.event_index, start.payload_document AS started, "
                    "head.payload_document AS latest FROM heads "
                    "JOIN plex_playlist_recipe_events start "
                    "ON start.edit_id = heads.edit_id AND start.event_index = 1 "
                    "JOIN plex_playlist_recipe_events head "
                    "ON head.edit_id = heads.edit_id AND head.event_index = heads.head "
                    f"WHERE {where} ORDER BY heads.newest DESC LIMIT :limit"
                ),
                {**values, "limit": limit},
            ).all()
        return tuple(
            ArrangeHead(
                str(row.edit_id),
                str(row.server_scope),
                str(row.event_type),
                _moment(row.occurred_at),
                int(row.event_index),
                json.loads(row.started).get("details") or {},
                json.loads(row.latest).get("details") or {},
            )
            for row in rows
        )

    def heads(self, newest: int = -1) -> tuple[ArrangeHead, ...]:
        """Every change of the Playlists page, the newest first. ``newest``: so many of them, and
        behind them the older ones that are open."""

        # The open ones first: one that ends or begins between the two questions is never missing.
        still_open = self.open_heads() if newest >= 0 else ()
        found = self._heads(_ARRANGED, {}, newest)
        known = {head.change_id for head in found}
        return *found, *(head for head in still_open if head.change_id not in known)

    def open_heads(self) -> tuple[ArrangeHead, ...]:
        return self._heads(f"{_ARRANGED} AND {_OPEN}", {})

    def waiting(self) -> tuple[ArrangeHead, ...]:
        """The changes that are open, and those that ended while Plex could still change their
        playlist, as long as nobody has looked again."""

        # Both predicates are constants. No playlist data enters the SQL.
        return self._heads(
            f"{_ARRANGED} AND ({_OPEN} "  # nosec B608
            "OR json_extract(head.payload_document, '$.details.late') IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM plex_playlist_recipe_events look "
            "WHERE look.event_index = 1 "
            "AND json_extract(look.payload_document, '$.details.source') = 'arrange_look' "
            "AND json_extract(look.payload_document, '$.details.of') = heads.edit_id "
            "AND json_extract(look.payload_document, '$.details.event') = heads.head "
            "AND json_extract(look.payload_document, '$.details.told') IS NOT NULL))",
            {},
        )

    def begins(self, change_id: str, computer: str) -> list[tuple[Sequence[Any], float]]:
        """From which uptimes of this computer on the waits of a change count, as noted."""

        with self.factory() as session:
            waits = [
                row["wait"]
                for row in _asides(session)
                if row["of"] == change_id and "wait" in row and row["wait"]["computer"] == computer
            ]
        return [(wait["since"], float(wait["begin"])) for wait in waits]

    def found(self, head: ArrangeHead) -> list[tuple[int, str]]:
        """The playlist as the newest look found it, when that look offers the old order."""

        found: list[tuple[int, str]] = []
        with self.factory() as session:
            for row in _asides(session, orders=True):
                if row["of"] == head.change_id and row["event"] == head.events:
                    found = [] if row["first"] else found
                    found += [(entry, song) for entry, song in row["found"]]
        return found

    def looks(self) -> dict[str, Details]:
        with self.factory() as session:
            return kept_looks(session)

    def head(self, change_id: str) -> ArrangeHead | None:
        validate_hex_id(change_id, "A playlist change ID")
        found = self._heads("heads.edit_id = :change", {"change": change_id})
        return found[0] if found and found[0].source == ARRANGE_SOURCE else None

    def unfinished(self, scope: str, machine: str, *, but: str = "") -> ArrangeHead | None:
        """An unfinished change of a playlist on this server, whoever began it. ``machine`` finds
        those of the Playlists page also when the server's address changed. ``but``: not this."""

        found = self._heads(
            "(head.server_scope = :scope "
            "OR json_extract(start.payload_document, '$.details.machine') = :machine) "
            f"AND {_OPEN} "
            "AND heads.edit_id <> :but",
            {"scope": scope, "machine": machine, "but": but},
        )
        return found[0] if found else None

    def events(self, change_id: str) -> tuple[JournalEvent, ...]:
        return self.journal.events(change_id)

    def trial(self, machine: str, version: str) -> bool | None:
        """What the newest trial on this server and Plex version showed; None: none ended."""

        for head in self.heads():
            trials = (head.latest.get("facts") or {}).get("trials") or {}
            if head.started.get("machine") == machine and version in trials:
                return bool(trials[version])
        return None

    # ---- writing --------------------------------------------------------------------------------
    def add(
        self,
        change_id: str,
        scope: str,
        seen: int,
        events: Sequence[tuple[str, Details]],
        claim: Callable[[Session], None] | None = None,
    ) -> int:
        """Append events behind event number ``seen`` in one transaction; the new number."""

        def build(session: Session) -> list[NewJournalEvent]:
            newest = session.scalar(
                text(
                    "SELECT max(event_index) FROM plex_playlist_recipe_events WHERE edit_id = :id"
                ),
                {"id": change_id},
            )
            if (newest or 0) != seen:
                raise ValueError("Another BeatNeat program has gone on with this change.")
            if claim is not None:
                claim(session)
            return [
                NewJournalEvent(change_id, state, change_id, scope, "Arranged playlist", details)
                for state, details in events
            ]

        try:
            self.journal.append_built(build)
        except IntegrityError as exc:
            if "Resolve another playlist change" not in str(exc.orig):
                raise
            raise ValueError(
                "Another change of a Plex playlist stopped before it was finished. Finish it first."
            ) from exc
        return seen + len(events)

    def close(self, head: ArrangeHead, details: Details) -> None:
        """End an unfinished change where it is."""

        self.add(head.change_id, head.scope, head.events, closing(head.state, details))

    def look(
        self,
        head: ArrangeHead,
        told: Sequence[str],
        *,
        changed: bool = True,
        off: bool = False,
        rows: Sequence[tuple[int, str]] = (),
    ) -> None:
        """Note what became of a playlist after its change was closed. ``changed``: it is another
        now. ``off``: the old order can be put back, as long as the playlist holds ``rows``."""

        for at, part in chunks(rows if off else ()):
            self._aside(head, found=part, first=at == 0)
        self._aside(head, told=list(told), changed=changed, off=off)

    def note_begin(
        self, head: ArrangeHead, since: Sequence[Any], computer: str, begin: float
    ) -> None:
        """Note from which uptime of this computer on a wait counts here."""

        self._aside(head, wait={"since": list(since), "computer": computer, "begin": begin})

    def _aside(self, head: ArrangeHead, **details: Any) -> None:
        """An entry that begins and ends at once, in a scope of its own, so it neither waits for
        another change nor holds one up."""

        entry, scope = uuid4().hex, plan_digest(["look", head.change_id])
        started = {
            "source": LOOK_SOURCE,
            "of": head.change_id,
            "event": head.events,
            "playlist_key": head.started.get("playlist_key"),
            "title": head.started.get("title"),
            **details,
        }
        self.add(entry, scope, 0, [("STARTED", started), ("ABANDONED", {"phase": "closed"})])

    def close_unwritten(self) -> int:
        """At the start: a change that stopped before its first command to Plex is over. Every
        command is announced here first, so the playlist is as it was."""

        unwritten = [head for head in self.open_heads() if head.latest.get("phase") == "saved"]
        for head in unwritten:
            self.close(head, {"phase": "closed", "closed": True})
        return len(unwritten)


def kept_looks(session: Session) -> dict[str, Details]:
    """What the newest later look at a playlist found, by the change it belongs to."""

    return {str(details["of"]): details for details in _asides(session) if "told" in details}


def _asides(session: Session, *, orders: bool = False) -> list[Details]:
    """``orders``: those that hold a playlist. They are long, so nobody else reads them."""

    rows = session.scalars(
        text(
            "SELECT payload_document FROM plex_playlist_recipe_events WHERE event_index = 1 "
            "AND json_extract(payload_document, '$.details.source') = 'arrange_look' "
            "AND (json_type(payload_document, '$.details.found') IS NOT NULL) = :orders "
            "ORDER BY sequence"
        ),
        {"orders": orders},
    )
    return [json.loads(row)["details"] for row in rows]


def closing(state: str, details: Details) -> list[tuple[str, Details]]:
    """The events that end a change from ``state`` without another command to Plex."""

    if state == "STARTED":
        return [("ABANDONED", details)]
    if state.startswith("UNDO"):
        return [("UNDONE", details)]
    return [("UNDO_STARTED", details), ("UNDONE", details)]


def _moment(value: datetime | str) -> str:
    found = datetime.fromisoformat(value) if isinstance(value, str) else value
    return (found if found.tzinfo is not None else found.replace(tzinfo=UTC)).isoformat()


__all__ = [
    "ARRANGE_SOURCE",
    "LOOK_SOURCE",
    "ArrangeHead",
    "Details",
    "PlexArrangeJournal",
    "chunks",
    "closing",
    "kept_looks",
]
