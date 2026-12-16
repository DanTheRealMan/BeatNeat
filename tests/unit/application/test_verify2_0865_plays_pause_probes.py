"""Second check of the 0.8.65 Genre explorer: a Pause that meets the very end of a full read.

The read has decided to keep the plays (its two lists differ) and has removed its staged rows,
but still holds its claim. Pause must not leave a pause behind for a read that ends "kept".
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_t1011f import SECONDS, _setup

from beatneat.application.plex_plays import PlexPlaysKeeper, PlexPlaysSetup


def test_pause_between_the_discard_and_the_release_leaves_no_pause(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store

    def opener() -> PlexPlaysSetup:
        return _setup(plex, tmp_path)

    assert keeper.read_now(opener)["status"] == "started"
    assert keeper.wait(SECONDS)
    plex.changing = frozenset({2})
    entered, release = threading.Event(), threading.Event()
    discard = store.discard

    def held_discard(*args: Any, **kwargs: Any) -> None:
        discard(*args, **kwargs)
        entered.set()
        assert release.wait(SECONDS)

    store.discard = held_discard  # type: ignore[method-assign]
    try:
        assert keeper.read_now(opener, again=True)["status"] == "started"
        assert entered.wait(SECONDS)
        answered = keeper.pause_read_all_again()
    finally:
        release.set()
        assert keeper.wait(SECONDS)
    status = keeper.status("config-1", schedule="weekly")
    ended, paused = status["last_attempt"]["status"], status["read_all_again"]["paused"]
    # Either the read ends paused, or it ends "kept" and nothing stays paused.
    assert (ended == "paused") == paused, (answered, ended, paused)
