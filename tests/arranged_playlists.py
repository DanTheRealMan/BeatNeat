"""A made-up Plex with one playlist to arrange, for the tests of its writer (0.9.11)."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.fake_plex_server import Crash, FakePlexServer

from beatneat.application import plex_playlist_refill as refill
from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_contract import (
    ArrangeOrder,
    PlaylistControls,
    PlaylistRef,
    WriteResult,
)
from beatneat.automation import plex_arrange_state as state
from beatneat.automation import plex_playlist_arrange as module
from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_arrange_journal import PlexArrangeJournal

SONGS = ["11", "12", "13", "11", "14", "15", "16"]
TURNED = [6, 5, 4, 3, 2, 1, 0]
NO_REPEAT = [6, 5, 4, 2, 1, 0]  # without the second 11


@dataclass
class World:
    plex: FakePlexServer
    factory: Any
    number: int = 0
    key: str = ""
    other: str = ""
    # How far the clock is from the real time. What is added to it went by; a clock that is put back
    # takes nothing away. ``clock``: put forward or back without any time going by.
    passed: timedelta = timedelta()
    clock: timedelta = timedelta()
    running: timedelta = timedelta()  # what went by beside the real time

    def __post_init__(self) -> None:
        # Programs outside pytest make their world without ``new_world`` too.
        state.uptime = lambda: time.monotonic() + self.running.total_seconds()

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "passed" and "running" in self.__dict__:
            self.running += max(value - self.passed, timedelta())
        super().__setattr__(name, value)

    def writer(self) -> PlexPlaylistWriter:
        """As a new start of BeatNeat makes it."""

        return PlexPlaylistWriter(self.factory, lambda: (None, self.plex.client(), None))  # type: ignore[arg-type, return-value]

    def restart(self) -> PlexPlaylistWriter:
        self.plex.arm()
        PlexArrangeJournal(self.factory).close_unwritten()
        return self.writer()

    def fresh(self, songs: Sequence[str] = SONGS) -> None:
        self.plex.check = lambda: None
        self.plex.arm()
        self.plex._held = None
        self.plex.lists.clear()
        self.key = self.plex.add("Evening Drive", songs)
        self.other = self.plex.add("Morning", ["11", "15"])

    def order(self, after: Sequence[int], copy_name: str | None = None) -> ArrangeOrder:
        self.number += 1
        before = tuple((str(entry), song) for entry, song in self.plex.lists[self.key].rows)
        gone = [place for place in range(len(before)) if place not in after]
        leaves = tuple(
            (
                before[place][0],
                next(before[n][0] for n in after if before[n][1] == before[place][1]),
            )
            for place in gone
        )
        return ArrangeOrder(
            f"{self.number:032x}",
            PlaylistRef("plex", self.key),
            "Evening Drive",
            "digest",
            before,
            tuple(before[place][0] for place in after),
            leaves,
            copy_name,
        )

    def apply(self, order: ArrangeOrder, controls: PlaylistControls | None = None) -> WriteResult:
        writer = self.writer()
        plan = writer.plan(order)
        assert plan.blocked is None, plan.blocked
        return writer.execute(order, plan, lambda _session: None, controls or PlaylistControls())

    def later(self) -> None:
        """Half an hour goes by. What Plex was still doing is done by then."""

        self.passed += timedelta(minutes=31)
        self.plex.finish_emptying()

    def settle(self, change_id: str, choice: Any) -> WriteResult:
        """Make a choice. When Plex may still empty the playlist, it has to be made again later."""

        asked = self.writer().settle(change_id, choice, PlaylistControls())
        if "Choose this again after" not in asked.help:
            return asked
        assert asked.status == "refused" and "keep" in asked.choices, asked
        assert self.writer().change(change_id).state == "open"  # type: ignore[union-attr]
        self.later()
        return self.writer().settle(change_id, choice, PlaylistControls())

    @property
    def songs(self) -> list[str]:
        return self.plex.lists[self.key].songs

    def watch(self, songs: Sequence[str]) -> None:
        """From here on, one playlist in Plex must hold every one of these songs at any moment."""

        needed = Counter(set(songs))

        def check() -> None:
            assert any(not needed - Counter(row.songs) for row in self.plex.lists.values()), (
                self.plex.requests[-1],
                {row.title: row.songs for row in self.plex.lists.values()},
            )

        self.plex.check = check

    def tidy(self, *said: str) -> None:
        """Nothing of BeatNeat's stays in Plex without its name being told."""

        assert self.plex.lists[self.other].songs == ["11", "15"]
        for key, row in self.plex.lists.items():
            if key not in {self.key, self.other}:
                assert any(row.title in words for words in said), (row.title, said)


def new_world(folder: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A playlist in Plex, and a BeatNeat whose waits take no time."""

    made = World(FakePlexServer(), create_session_factory(create_database(folder / "app.db")))
    monkeypatch.setattr(refill, "pause", lambda _seconds: None)
    monkeypatch.setattr(state, "now", lambda: datetime.now(UTC) + made.passed + made.clock)
    made.fresh()
    return made


def small_world(folder: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A refill of a handful of songs in pages of three, with the trial behind it."""

    made = new_world(folder, monkeypatch)
    monkeypatch.setattr(module, "SINGLE_LIMIT", 0)
    monkeypatch.setattr(refill, "PLAYLIST_APPEND_PAGE", 3)
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    assert made.apply(made.order(TURNED)).status == "applied"
    return made


def trace(world: World, order: ArrangeOrder, plan: Any) -> list[str]:
    """What each request of an Apply was, from request 1 on."""

    world.plex.arm()
    start = len(world.plex.requests)
    world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    items = f"/playlists/{world.key}/items"
    return [
        "",
        *("clear" if row == ("DELETE", items) else row[0] for row in world.plex.requests[start:]),
    ]


def half(world: World) -> str:
    """A refill that ended after its first page; the change's ID."""

    world.fresh()
    world.writer().look_again()  # at what an earlier change left, so that both count the same
    order = world.order(NO_REPEAT)
    sent = trace(world, order, world.writer().plan(order)).index("clear")
    world.fresh()
    order = world.order(NO_REPEAT)
    plan = world.writer().plan(order)
    world.plex.arm((sent + 4, "crash_after"))
    with pytest.raises(Crash):
        world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    world.restart()
    assert world.songs == ["16", "15", "14"]
    return order.change_id


def hold_playlist(
    factory: Any, machine: str, key: str, *, kept: bool = True, what: str = "empty"
) -> str:
    """What the journal holds of a change of the Playlists page that stopped while Plex emptied a
    playlist, or while it moved a song (``what``: "step"): ``kept`` as it was, or still waiting for
    a choice. The change's ID."""

    change_id, scope = uuid4().hex, uuid4().hex * 2
    started = {
        "source": "arrange",
        "playlist_key": key,
        "title": "Evening Drive",
        "copy_name": None,
        "machine": plan_digest([machine]),
        "version": "1",
    }
    log = state.Log(PlexArrangeJournal(factory), change_id, scope, lambda: None)
    log.add([("STARTED", started)])
    if what == "empty":
        log.step("empty", done=0, upto=0, of=3, highest=10**9)
    else:
        log.step("moves", done=0, upto=1, of=1, sent={"pages": [], "steps": [[1, None, False]]})
    if kept:
        since = log.facts["emptying" if what == "empty" else "sent"]["since"]
        late = {"what": what, "since": since, "copies": []}
        log.close(phase="closed", kept=True, told=[], late=late)
    return change_id


__all__ = [
    "NO_REPEAT",
    "SONGS",
    "TURNED",
    "World",
    "half",
    "hold_playlist",
    "new_world",
    "small_world",
    "trace",
]
