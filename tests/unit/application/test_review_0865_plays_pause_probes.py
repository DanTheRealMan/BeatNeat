"""Review probes (0.8.65 genre explorer): Pause of Read all plays again at the edges.

A Pause that lands after the full read has already ended (kept, failed) must not record a pause
for a read that no longer runs: a recorded pause hides Read all plays again, shows "paused" and
keeps the nightly window waiting for a Continue the owner never needed.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_t1011f import SECONDS, _setup

from beatneat.application.plex_plays import PlexPlaysKeeper, PlexPlaysSetup


def test_pause_after_the_full_read_ended_kept_records_no_pause(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    config = "config-1"

    def opener() -> PlexPlaysSetup:
        return _setup(plex, tmp_path)

    # A first daily read publishes plays.
    assert keeper.read_now(opener)["status"] == "started"
    assert keeper.wait(SECONDS)
    assert store.published(config) is not None
    # The full read's two history lists differ: it ends "kept" (nothing published).
    plex.changing = frozenset({2})
    entered, release = threading.Event(), threading.Event()
    record = store.record_read_all_again

    def held_record(*args: Any, **kwargs: Any) -> None:
        # The read has ended; its outcome is being recorded.
        entered.set()
        assert release.wait(SECONDS)
        record(*args, **kwargs)

    store.record_read_all_again = held_record  # type: ignore[method-assign]
    try:
        assert keeper.read_now(opener, again=True)["status"] == "started"
        assert entered.wait(SECONDS)
        answered = keeper.pause_read_all_again()
    finally:
        release.set()
        assert keeper.wait(SECONDS)
    last = keeper.status(config)["last_attempt"]
    assert last is not None and last["status"] == "kept"
    paused = keeper.status(config, schedule="weekly")["read_all_again"]["paused"]
    # The read had already ended: Pause should say so and leave nothing paused.
    assert answered["status"] != "pausing", answered
    assert not paused
    # And the nightly window still runs the full read when it is due.
    requests = len(plex.requests)
    keeper._tick(
        opener,
        lambda: config,
        lambda: False,
        read_all_again=lambda: "weekly",
        writer=lambda: True,
        now=datetime(2027, 1, 4, 3, tzinfo=UTC),
    )
    assert len(plex.requests) > requests
