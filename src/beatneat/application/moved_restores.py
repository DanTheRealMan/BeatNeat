"""Undo and Restore after a music folder moved.

A removed song comes back at the new place. A change from before the move can't be undone there:
its receipt, its saved copy and the guards of the journal are bound to the old place. The answer
then says where the folder is now.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Concatenate, Final

from beatneat.application.playlists_left import PlaylistLeft
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.moved_folders import moves
from beatneat.db.moved_places import MovedPlaces

_NO_UNDO: Final = (
    'The music folder is now "{folder}". BeatNeat can\'t undo changes from before it moved. '
    "The recovery folder still has the song as it was."
)


def removal_as_moved(
    places: MovedPlaces, details: Mapping[str, Any], removed_at: datetime
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The removal's details with the place of today, and the playlists that stay as they are.

    Its lines in playlists name the old folder, and the saved versions of these playlists too. So
    they aren't put back. The person is told which playlists had the song."""

    own = dict(details)
    recorded = own.get("path")
    if not places or not isinstance(recorded, str) or not recorded:
        return own, []
    place = places.now(recorded, removed_at)
    if place == Path(recorded):
        return own, []
    named = [Path(edit["original"]["identity"]["path"]) for edit in own.get("playlist_edits") or ()]
    left = [
        PlaylistLeft(places.now(path, removed_at), "playlist_folder_moved").document()
        for path in dict.fromkeys(named)
    ]
    return {**own, "path": str(place), "playlist_edits": []}, left


@contextmanager
def explained_move(sessions: SessionFactory) -> Iterator[None]:
    """An Undo that fails for a song of a folder that moved says so. This changes only the words:
    whatever refused the Undo already did."""

    try:
        yield
    except Exception as error:
        said = error.args[0] if error.args else None
        if isinstance(said, str) and (note := moved_note(sessions, said)) is not None:
            error.args = (f"{said} {note}", *error.args[1:])
        raise


def moved_note(sessions: SessionFactory, message: str) -> str | None:
    """Why it can't be undone, when the message names a folder that is somewhere else now."""

    text = message.casefold()
    with sessions() as session:
        places = MovedPlaces(session)
        for move in moves(session, "taken"):
            if move.taken_at is None or move.old_root.casefold() not in text:
                continue
            # Moved again since, or even back.
            before = datetime.fromisoformat(move.taken_at) - timedelta(microseconds=1)
            folder = places.now(move.old_root, before)
            note = _NO_UNDO.format(folder=folder)
            if normalize_path(folder) != move.old_key and note not in message:
                return note
    return None


def explains_moved_folder[Owner, **P, R](
    undo: Callable[Concatenate[Owner, P], R],
) -> Callable[Concatenate[Owner, P], R]:
    """For the Undo methods of the service."""

    @wraps(undo)
    def explained(owner: Owner, /, *args: P.args, **kwargs: P.kwargs) -> R:
        with explained_move(owner.session_factory):  # type: ignore[attr-defined]
            return undo(owner, *args, **kwargs)

    return explained


__all__ = ["explained_move", "explains_moved_folder", "moved_note", "removal_as_moved"]
