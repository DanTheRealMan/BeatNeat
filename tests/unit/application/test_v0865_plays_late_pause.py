"""0.8.65: a Pause of Read all plays again that lands while the read is already ending.

Between dropping its staged rows and giving its claim back the read still accepts a Pause. It
never stays behind a finished read: the read ends kept and nothing is paused, or it ends paused.

A fake Plex server and synthetic plays only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_t1011f import SECONDS, _setup

from beatneat.application.plex_plays import PlexPlaysKeeper, PlexPlaysSetup

CONFIG = "config-1"


@pytest.mark.parametrize("cancel", [False, True], ids=["pause", "pause-then-cancel"])
@pytest.mark.parametrize("ending", ["kept", "failed"])
def test_a_pause_while_the_read_ends_is_never_left_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str, cancel: bool
) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store

    def opener() -> PlexPlaysSetup:
        return _setup(plex, tmp_path)

    assert keeper.read_now(opener)["status"] == "started"
    assert keeper.wait(SECONDS)
    published = store.published(CONFIG)
    if ending == "kept":
        plex.changing = frozenset({2})  # the two lists differ
    else:

        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise OSError("The synthetic disk is full.")

        monkeypatch.setattr(store, "publish", refuse)
    entered, release = threading.Event(), threading.Event()
    discard = store.discard

    def held_discard(*args: Any, **kwargs: Any) -> None:
        discard(*args, **kwargs)
        entered.set()
        assert release.wait(SECONDS)

    monkeypatch.setattr(store, "discard", held_discard)
    try:
        assert keeper.read_now(opener, again=True)["status"] == "started"
        assert entered.wait(SECONDS)
        assert keeper.pause_read_all_again()["status"] == "pausing"
        if cancel:
            assert keeper.cancel_read_all_again()["status"] == "cancelling"
    finally:
        release.set()
        assert keeper.wait(SECONDS)
    monkeypatch.undo()
    status = keeper.status(CONFIG, schedule="weekly")
    last, again = status["last_attempt"], status["read_all_again"]
    expected = "cancelled" if cancel else "kept" if ending == "kept" else "paused"
    assert last["status"] == expected
    assert again["paused"] is (expected == "paused")
    assert store.published(CONFIG) == published
    if expected == "kept":
        assert again["last"]["result"] == "kept"
    # Whatever it ended as, the next full read can start the way the window offers it.
    plex.changing = frozenset()
    if expected == "paused":
        assert keeper.continue_read_all_again(opener)["status"] == "started"
    else:
        assert keeper.read_now(opener, again=True)["status"] == "started"
    assert keeper.wait(SECONDS)
    assert keeper.status(CONFIG)["last_attempt"]["status"] == "read"
