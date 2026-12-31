"""Changes of playlist files take turns in this process, and know each other's steps (0.9.10).

A removal looks at a playlist, copies its song to recovery, takes the song out of its folder and
then writes the playlist. Another change of the same playlist in between left the song gone and its
line behind. So every change holds the one turn from its look at the playlists to their last write.

A change that was confirmed before another one of BeatNeat wrote the same playlist can still go on:
each write is on record here as an exact step from one file to the next.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final

from beatneat.db.inventory_scope import normalize_path

if TYPE_CHECKING:
    from beatneat.application.plex_nfo_planning import NfoFileSnapshot

# A whole album that is renamed copies each of its songs to recovery first.
TURN_SECONDS: Final = 120.0
_PLAYLISTS: Final = 2_048
_STEPS: Final = 256

_TURN = threading.RLock()
_RECORD = threading.Lock()
_WRITTEN: OrderedDict[str, list[NfoFileSnapshot]] = OrderedDict()


class PlaylistTurnTimeout(ValueError):
    """Another change of playlists took too long. This one had not begun."""

    def __init__(self) -> None:
        super().__init__(
            "Another change of your playlists is still running, so nothing was changed. "
            "Try again when it is done."
        )


@contextmanager
def playlist_turn(needed: object = True, *, error: type[Exception] | None = None) -> Iterator[None]:
    """Hold the turn while playlists are looked at and written. Nothing asks a person meanwhile.

    ``needed``: false for a change that no playlist follows. ``error``: how the caller names a
    refusal. A thread that holds the turn can take it again."""

    if not needed:
        yield
        return
    if not _TURN.acquire(timeout=TURN_SECONDS):
        late = PlaylistTurnTimeout()
        raise late if error is None else error(str(late)) from late
    try:
        yield
    finally:
        _TURN.release()


def playlist_step(path: Path, before: NfoFileSnapshot, after: NfoFileSnapshot) -> None:
    """BeatNeat has just replaced exactly ``before`` by exactly ``after``."""

    key = normalize_path(path)
    with _RECORD:
        steps = _WRITTEN.pop(key, [])
        if not steps or steps[-1] != before:
            steps = [before]
        _WRITTEN[key] = [*steps, after][-_STEPS:]
        while len(_WRITTEN) > _PLAYLISTS:
            _WRITTEN.popitem(last=False)


def only_our_steps(path: Path, before: NfoFileSnapshot, now: NfoFileSnapshot) -> bool:
    """Whether every write from ``before`` to ``now`` was one of BeatNeat."""

    with _RECORD:
        steps = _WRITTEN.get(normalize_path(path), [])
        return before == now or (before in steps[:-1] and steps[-1] == now)


__all__ = [
    "TURN_SECONDS",
    "PlaylistTurnTimeout",
    "only_our_steps",
    "playlist_step",
    "playlist_turn",
]
