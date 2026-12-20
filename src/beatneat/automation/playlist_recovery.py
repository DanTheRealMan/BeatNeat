"""Common recovery choices for Plex recipes and playlists created from M3U files."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.db.m3u_previews import M3uPreviews
from beatneat.db.plex_repair_journal import JournalEntry, NewJournalEvent, RepairJournal

KEEP_WARNING = (
    "BeatNeat stops tracking this unfinished change. The playlist stays in Plex as it is now. "
    "You can't undo it here afterwards."
)
_GONE = (
    "The playlist is no longer in Plex, or this Plex account can't see it. "
    "There is nothing left to undo here."
)
_UNCONFIRMED = (
    "Plex did not confirm the playlist was removed. Check Plex and try again. "
    "To leave an interrupted change as it is, choose Keep the list and close this change."
)


def recovery_options(entry: JournalEntry, *, gone: bool = False) -> list[str]:
    """A finished change keeps its ordinary Undo. Only interruptions can be kept."""
    if entry.state in {"ABANDONED", "UNDONE"}:
        return []
    if gone:
        return ["gone"]
    if entry.state == "EDITED":
        return ["undo"]
    return ["undo", "keep"]


def _close(
    journal: RepairJournal,
    entry: JournalEntry,
    reason: str,
    claim: Callable[[Session], None] | None = None,
) -> dict[str, Any]:
    change = entry.entry_id
    key = entry.outcome.get("playlist_key") or entry.started.get("playlist_key")
    message = _GONE if reason == "gone" else "The playlist stays in Plex. The change is closed."

    def build(session: Session) -> list[NewJournalEvent]:
        head = session.scalar(
            text("SELECT MAX(event_index) FROM plex_playlist_recipe_events WHERE edit_id=:change"),
            {"change": change},
        )
        if head != entry.event_count:
            raise ValueError("The playlist change has moved on. Check it again.")
        if claim is not None:
            claim(session)
        # No playlist identity was established at STARTED. Later states use the
        # existing terminal Undo transition, explicitly recording why nothing was removed.
        states = ("ABANDONED",) if entry.state == "STARTED" else ("UNDO_STARTED", "UNDONE")
        return [
            NewJournalEvent(
                change,
                state,
                entry.run_id,
                entry.scope,
                message,
                {"playlist_key": key, reason: True},
            )
            for state in states
        ]

    try:
        journal.append_built(build)
    except IntegrityError as exc:
        if "Resolve another playlist change" not in str(exc.orig):
            raise
        raise ValueError("Finish the other playlist change on this Plex server first.") from exc
    if reason == "gone" and entry.state in {"UNDO_STARTED", "UNDO_STEP"}:
        return {"status": "undone", "change_id": change}
    return {"status": reason, "change_id": change, "message": message}


def keep_playlist(
    journal: RepairJournal,
    entry: JournalEntry,
    previews: M3uPreviews,
    mode: str,
    confirmation_id: str | None,
    begin_write: Callable[[str], bool],
) -> dict[str, Any]:
    """A keep confirmation can close only its own journal head, never authorize Undo."""
    if (
        "keep" not in recovery_options(entry)
        or mode not in {"preview_keep", "keep"}
        or (mode == "keep") != (confirmation_id is not None)
    ):
        raise ValueError("Choose Undo or confirm keeping an unfinished playlist change.")
    document = {
        "action": "keep",
        "status": "ready",
        "scope": entry.scope,
        "change_id": entry.entry_id,
        "source": entry.started.get("source", "recipe"),
        "title": entry.started["title"],
        "event": entry.event_count,
        "state": entry.state,
        "message": KEEP_WARNING,
    }
    if confirmation_id is None:
        if not begin_write("Saving the choice to keep this playlist."):
            return {"status": "cancelled"}
        return {
            "status": "confirm_keep",
            "change_id": entry.entry_id,
            "title": document["title"],
            "message": KEEP_WARNING,
            "confirmation_id": previews.issue(document),
        }
    if not begin_write("Closing this change without editing Plex."):
        return {"status": "cancelled"}
    return _close(
        journal, entry, "kept", lambda session: previews.consume(session, confirmation_id, document)
    )


def close_missing(
    journal: RepairJournal,
    entry: JournalEntry,
    client: PlexClient,
    key: str,
    server: Callable[[PlexClient], tuple[str, str]],
    begin_write: Callable[[str], bool],
) -> dict[str, Any]:
    try:
        gone = client.playlist_gone(key)
    except PlexIntegrationError as exc:
        raise PlexIntegrationError(_UNCONFIRMED) from exc
    if "gone" not in recovery_options(entry, gone=gone):
        raise ValueError(_UNCONFIRMED)
    if server(client)[1] != entry.scope:
        raise ValueError("This playlist change belongs to another Plex connection.")
    if not begin_write("Recording that the playlist was removed."):
        return {"status": "cancelled"}
    return _close(journal, entry, "gone")


def remove_verified_playlist(
    client: PlexClient,
    key: str,
    scope: str,
    server: Callable[[PlexClient], tuple[str, str]],
) -> None:
    """A lost delete reply is safe to reconcile only by independent proof of absence."""
    if server(client)[1] != scope:
        raise ValueError("This playlist change belongs to another Plex connection.")
    try:
        try:
            client.delete_static_audio_playlist(key)
        except PlexIntegrationError:
            gone = client.playlist_gone(key)
        else:
            gone = not client.playlist_exists(key)
    except PlexIntegrationError as exc:
        raise PlexIntegrationError(_UNCONFIRMED) from exc
    if not gone or server(client)[1] != scope:
        raise PlexIntegrationError(_UNCONFIRMED)
