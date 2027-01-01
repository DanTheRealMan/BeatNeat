"""Songs that BeatNeat still has to put back into a Plex playlist (0.9.12).

Plex takes a song out of its playlists when the file gets another path. BeatNeat notes the place
before a Rename, a conversion or a duplicate removal, and fills it again once Plex knows the new
file (``automation/plex_playlist_operations``). Until then the playlist can be one song short, so no
nightly copy follows it.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from beatneat.db.engine import SessionFactory
from beatneat.db.plex_playlist_carry_repository import PlexPlaylistCarry, PlexPlaylistCarryStore
from beatneat.domain.plex_playlist_change import unconfirmed_add

# A song that waits longer than this doesn't come back by itself.
WAITS_LONG: Final = timedelta(days=7)
# The person deleted the song. Without another file for its place, nothing puts it back.
_DELETE: Final = "library.delete"


def songs_to_put_back(sessions: SessionFactory, playlist_key: str) -> tuple[PlexPlaylistCarry, ...]:
    """The open notes about one playlist. Its number is all that a note has: one from another Plex
    server with the same number counts too."""

    found = PlexPlaylistCarryStore(sessions).open_carries(playlist_key)
    return tuple(carry for carry in found if comes_back(carry))


def comes_back(carry: PlexPlaylistCarry) -> bool:
    return carry.successor_path is not None or carry.operation_kind != _DELETE


def waits_long(carry: PlexPlaylistCarry, now: datetime) -> bool:
    return now - carry.captured_at > WAITS_LONG


def needs_the_person(carries: Sequence[PlexPlaylistCarry], now: datetime) -> bool:
    """Whether waiting doesn't help: it took too long, or the person has a choice to make."""

    for carry in carries:
        place = carry.outcome.get("place") or {}
        if (
            waits_long(carry, now)
            or unconfirmed_add(place)
            or place.get("manual") is True
            or (place and carry.outcome.get("choice") is True)
        ):
            return True
    return False


__all__ = ["WAITS_LONG", "comes_back", "needs_the_person", "songs_to_put_back", "waits_long"]
