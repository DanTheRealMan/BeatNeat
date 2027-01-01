"""Whether BeatNeat may write a Plex playlist now (0.9.11). Everything that writes one asks here:
the Playlists page, saved rules, playlists made from files, repeats, the repair after removed
duplicates, the songs of moved files, and the Undo of all of them.

A playlist is held, and with it the copies BeatNeat made of it:

* while a change of the Playlists page stopped in it and waits for a choice;
* as long as Plex may still carry out a command that it never answered
  (``plex_arrange_state.LATE``), also when that change was closed. Whatever is written there now
  could be gone or in another place a moment later.

Before the playlist is free, BeatNeat looks what became of it (``plex_arrange_look``): after the
next change nobody could tell any more. The songs of moved files only wait for the second: the
choice about a change waits for them.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import suppress
from typing import TYPE_CHECKING

from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_contract import PlaylistNotice, blocked
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.automation.plex_arrange_look import look_at
from beatneat.automation.plex_arrange_state import (
    Server,
    clock,
    counted,
    emptied_until,
    own_playlists,
    pending_until,
)
from beatneat.db.plex_arrange_journal import ArrangeHead, PlexArrangeJournal
from beatneat.db.writer_lease import WriterLeaseUnavailableError

if TYPE_CHECKING:
    from beatneat.application.plex_integration import PlexClient
    from beatneat.db.engine import SessionFactory


def playlist_hold(
    factory: SessionFactory,
    client: PlexClient,
    keys: Iterable[str | None],
    *,
    waits_only: bool = False,
    read_only: bool = False,
    but: str = "",
) -> PlaylistNotice | None:
    """Why none of these playlists may be written now, and when. None: they may. ``waits_only``:
    a change that waits for a choice doesn't count. ``but``: this change doesn't."""

    journal, wanted = PlexArrangeJournal(factory), set(keys)
    for head in journal.waiting():
        if head.change_id == but or wanted.isdisjoint(_written(journal, head)):
            continue
        # Plex is asked only now, when it matters which server this is. One that doesn't say so
        # may be the same.
        machine = client.status().machine_identifier
        known = machine not in {"", "unknown"}
        if known and plan_digest([machine]) != head.started.get("machine"):
            continue
        with suppress(SQLAlchemyError, WriterLeaseUnavailableError):
            counted(journal, head, note=not read_only)
        facts = head.latest.get("facts") or {}
        until, empties = pending_until(facts), emptied_until(facts) is not None
        title = str(head.started.get("title"))
        if head.open and not empties and not waits_only:
            title = str(head.started.get("copy_name") or title)
            return blocked("open_change", playlist=title, change_id=head.change_id)
        if not head.open and known and not read_only:
            try:
                if look_at(factory, Server(client, machine, "", ""), head):
                    continue
            except (PlexIntegrationError, SQLAlchemyError):
                if until is None:
                    raise  # without a look nobody could tell later what became of it
            except (ValueError, OSError, WriterLeaseUnavailableError):
                pass  # a preview of a BeatNeat that may not write; the change itself looks
        if until is not None:
            return PlaylistNotice(
                "open_change",
                f"Plex did not finish emptying the playlist {title} for BeatNeat, and may still "
                "do it."
                if empties
                else f"Plex did not answer one of BeatNeat's steps in the playlist {title}, and "
                "may still do it.",
                f"Try again after {clock(until)}.",
                change_id=head.change_id if head.open else None,
            )
    return None


def require_free(factory: SessionFactory, client: PlexClient, *keys: str | None) -> None:
    """Raise when one of these playlists may not be written now."""

    if (notice := playlist_hold(factory, client, keys)) is not None:
        raise ValueError(f"{notice.reason} {notice.help}")


def _written(journal: PlexArrangeJournal, head: ArrangeHead) -> set[str | None]:
    """The playlists that this change writes: its own, or the new one it makes, and its copies."""

    events = journal.events(head.change_id)
    new = {event.details.get("key") for event in events if event.details.get("phase") == "new_made"}
    whole = {head.started.get("playlist_key")} if head.started.get("copy_name") is None else new
    return (whole | {own.key for own in own_playlists(events)}) - {None}


__all__ = ["playlist_hold", "require_free"]
