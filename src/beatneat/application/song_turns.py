"""One long change of a song at a time (0.9.10).

A conversion reads its song, works on a copy for a while and puts the result in the song's place.
Removed in between, the song would come back from the conversion's own copy, without its playlist
lines, and could not be restored any more. So whoever comes second refuses that one song before
it changes anything. For the changes of this process: another one can't write at the same time.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Final, Self

SONG_IN_USE: Final = (
    "Another change of this song is still running, so this one left it as it is. Try again when "
    "that is done."
)
# Repairs and trims (``automation/media_repairs``) keep theirs here, too.
LOCK: Final = Lock()
HELD: Final[set[str]] = set()


def song_key(path: Path) -> str:
    return os.path.normcase(path.absolute())


class SongInUse(ValueError):
    """Another change has this song now. Nothing was changed."""

    def __init__(self) -> None:
        super().__init__(SONG_IN_USE)


class SongTurns:
    """The songs that one run changes now. It gives them all free at its end."""

    def __init__(self) -> None:
        self._own: set[str] = set()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_raised: object) -> None:
        with LOCK:
            HELD.difference_update(self._own)
            self._own.clear()

    def take(self, *songs: Path) -> bool:
        """Whether these songs are this run's now. False: another one has one of them."""

        wanted = {song_key(song) for song in songs} - self._own
        with LOCK:
            if not HELD.isdisjoint(wanted):
                return False
            HELD.update(wanted)
            self._own |= wanted
        return True

    def done(self, song: Path) -> None:
        with LOCK:
            key = song_key(song)
            if key in self._own:
                self._own.discard(key)
                HELD.discard(key)


@contextmanager
def song_turn(*songs: Path) -> Iterator[None]:
    """Hold these songs. Raises :class:`SongInUse` when another change has one."""

    with SongTurns() as turns:
        if not turns.take(*songs):
            raise SongInUse
        yield


__all__ = ["HELD", "LOCK", "SONG_IN_USE", "SongInUse", "SongTurns", "song_key", "song_turn"]
