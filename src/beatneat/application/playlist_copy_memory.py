"""What BeatNeat found for a playlist's copy at its last good look (0.9.12).

One row for each copy in the table of kept answers (``provider_cache_entries``), because a list of
songs is too large for the settings. It says for each place which song it was, JRiver's entry for
it, or why the song stayed behind. The nightly renewal (``application/playlist_nightly_copies``)
needs that for three things:

* a song that stayed behind before is no loss for the copy, but a new one is;
* JRiver is only asked for what changed (:meth:`Remembered.still_known`), with a full look once a
  week;
* another Plex server can have another playlist under the same number (``origin``).

A row that is gone or can't be read costs one full look, and until then a night is more careful:
it takes no song out of the copy while another one isn't found.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from beatneat.application.playlist_contract import PlaylistEntry
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import ProviderCacheRepository

MEMORY_PROVIDER: Final = "playlist-copies"
FULL_LOOK: Final = timedelta(days=7)


def copy_identity(*parts: object) -> str:
    """The ID of a copy: the same as long as it is the same playlist in the same place."""

    return hashlib.sha256("\0".join(map(str, parts)).encode()).hexdigest()[:32]


def song_key(entry: PlaylistEntry) -> str:
    """What names a song from one night to the next: its file, or its words when it has none."""

    return entry.path or f"\0{entry.artist or ''}\0{entry.title or entry.key}"


@dataclass(frozen=True, slots=True)
class Remembered:
    """``songs`` and ``found`` belong together, place by place. ``found``: JRiver's key, ``None``
    for a song that a file took along, or the reason why it stayed behind."""

    # The change that the copy holds since. Another one there: this look was at an older copy.
    change_id: str
    songs: tuple[str, ...] = ()
    found: tuple[int | str | None, ...] = ()
    # When JRiver was last asked for every song, and the folders and library it was asked with.
    full_at: str = ""
    basis: str = ""
    # The server that the playlist is on, and the playlist's own name there.
    origin: str = ""
    # JRiver's entries that the last write took out, with the file of each: for a quick Undo.
    gone: tuple[tuple[int, str], ...] = ()

    @property
    def left_out(self) -> Counter[str]:
        """The songs that stayed behind, each with the number of its places."""

        return Counter(
            song for song, found in zip(self.songs, self.found, strict=True) if type(found) is str
        )

    def files(self) -> dict[int, str]:
        """The file of every entry of JRiver that this look, or the write before it, knew."""

        now = ((key, song) for song, key in zip(self.songs, self.found, strict=True))
        return dict(self.gone) | {key: song for key, song in now if isinstance(key, int)}

    def still_known(self, songs: Sequence[str], basis: str, now: datetime) -> dict[int, int]:
        """JRiver's entry for each place where the playlist is as it was: from the front, and from
        the end. What lies between is asked again, also a song that only moved there: its file name
        can have gone to another song."""

        if self.basis != basis or not self.full_at:
            return {}
        if not timedelta(0) <= now - datetime.fromisoformat(self.full_at) < FULL_LOOK:
            return {}
        same = 0
        shorter = min(len(songs), len(self.songs))
        while same < shorter and songs[same] == self.songs[same]:
            same += 1
        places = {place: self.found[place] for place in range(same)}
        for back in range(1, shorter - same + 1):
            if songs[-back] != self.songs[-back]:
                break
            places[len(songs) - back] = self.found[-back]
        return {place: key for place, key in places.items() if isinstance(key, int)}

    def document(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "songs": list(self.songs),
            "found": list(self.found),
            "full_at": self.full_at,
            "basis": self.basis,
            "origin": self.origin,
            "gone": [list(pair) for pair in self.gone],
        }

    @classmethod
    def from_document(cls, value: Mapping[str, Any]) -> Remembered:
        songs, found = tuple(map(str, value["songs"])), tuple(value["found"])
        if len(songs) != len(found):
            raise ValueError("The kept look at a playlist's copy doesn't fit together.")
        return cls(
            str(value["change_id"]),
            songs,
            found,
            str(value["full_at"]),
            str(value["basis"]),
            str(value["origin"]),
            tuple((int(key), str(path)) for key, path in value["gone"]),
        )


class CopyMemory:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    def get(self, copy_id: str) -> Remembered | None:
        try:
            with self.sessions() as session:
                row = ProviderCacheRepository(session).get(provider=MEMORY_PROVIDER, key=copy_id)
            return None if row is None else Remembered.from_document(row.payload)
        except (KeyError, RecursionError, TypeError, ValueError):
            return None

    def keep(self, copy_id: str, look: Remembered) -> None:
        with self.sessions.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider=MEMORY_PROVIDER,
                key=copy_id,
                payload=look.document(),
                retrieved_at=datetime.now(UTC),
            )


__all__ = [
    "FULL_LOOK",
    "MEMORY_PROVIDER",
    "CopyMemory",
    "Remembered",
    "copy_identity",
    "song_key",
]
