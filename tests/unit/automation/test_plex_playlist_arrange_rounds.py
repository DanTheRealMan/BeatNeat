"""0.9.11: random stops, faults and changes by others, with a fixed seed.

Each round arranges one playlist, breaks off somewhere, and makes choices until the change ends.
Often a second order for the same playlist follows, while Plex may still be busy with the first.
Three things must hold in all of them: no song is lost at any moment, no sentence is false, and
there always is a way back."""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from tests.arranged_playlists import World, new_world
from tests.fake_plex_server import Crash

from beatneat.application import plex_playlist_refill as refill
from beatneat.application.playlist_contract import PlaylistControls, WriteResult
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.application.plex_playlist_refill import beyond
from beatneat.automation import plex_playlist_arrange as module
from beatneat.automation.plex_arrange_state import NEW_ORDER, NEW_THEN, OLD_ORDER, UNCHANGED
from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter

FAULTS = ("crash_before", "crash_after", "refused", "lost", "down", "failed", "late", "late")
OUTSIDE = (
    *("add", "add", "add", "repeat", "remove", "move", "vanish", "edit copy", "rename"),
    *("delete copy", "delete"),
)


@dataclass
class Round:
    """One change of one playlist, and what may be expected of it."""

    world: World
    dice: random.Random
    log: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    told: list[str] = field(default_factory=list)
    old: list[str] = field(default_factory=list)
    wanted: list[str] = field(default_factory=list)
    rows: list[tuple[int, str]] = field(default_factory=list)
    change_id: str = ""
    new: str | None = None
    # What other people did: songs that are gone for good, songs that came, and the rest.
    gone: set[str] = field(default_factory=set)
    added: list[str] = field(default_factory=list)
    others: set[str] = field(default_factory=set)
    moment: tuple[str, str] = ("", "")  # the request that Plex answers now
    held: str = ""  # where the command goes that Plex carries out late
    since: timedelta = timedelta()  # when it was sent
    slow: int | None = None  # which of the next commands to the playlist gets no answer
    # Songs that came while Plex was still emptying the playlist: BeatNeat can only keep those
    # that it saw there.
    late: set[str] = field(default_factory=set)
    seen: set[str] = field(default_factory=set)
    start: int = 0

    # ---- setting up -----------------------------------------------------------------------------
    def begin(self, patch: pytest.MonkeyPatch, number: int) -> None:
        world, dice = self.world, self.dice
        world.plex.unwilling, world.plex.empties, world.plex.late = set(), None, None
        world.plex._waiting, world.plex.all_or_nothing = None, dice.random() < 0.3
        world.plex.cannot_empty, world.clock = None, timedelta()
        many = dice.choice([3, 8, 20])
        world.fresh([str(dice.randint(11, 11 + many)) for _ in range(dice.randint(2, 14))])
        self.new = "Night" if dice.random() < 0.12 else None
        if dice.random() < 0.1:
            world.plex.version = f"1.50.{number}"
        self.plan(patch)

    def plan(self, patch: pytest.MonkeyPatch) -> None:
        """Another order for the playlist as it is now."""

        world, dice = self.world, self.dice
        self.rows, self.old = list(world.plex.lists[world.key].rows), list(world.songs)
        self.refills = dice.random() < 0.65
        patch.setattr(refill, "PLAYLIST_APPEND_PAGE", dice.randint(1, 5))
        patch.setattr(refill, "READ_EVERY", dice.randint(1, 6))
        patch.setattr(module, "_refills", lambda _s, _w, commands: self.refills and commands > 0)
        places = list(range(len(self.old)))
        if dice.random() < 0.5:
            places = [n for n in places if self.old[n] not in self.old[:n]]
        dice.shuffle(places)
        self.order = world.order(places, self.new)
        self.change_id = self.order.change_id
        self.wanted = [self.old[n] for n in places]
        self.start = len(world.plex.requests)
        world.plex.check = self.watch

    # ---- what must hold -------------------------------------------------------------------------
    def wrong(self, what: str) -> None:
        if not any(known.startswith(what) for known in self.problems):
            state = {row.title: row.songs for row in self.world.plex.lists.values()}
            self.problems.append(f"{what} at {self.moment} {state}")

    def watch(self) -> None:
        """After every request: one playlist holds every song that nobody else took away."""

        if self.others & {"edit copy", "delete"}:
            return
        needed = {*self.old, *self.added} - self.gone - self.late
        lists = [set(row.songs) for row in self.world.plex.lists.values()]
        if not any(set(self.old) - self.gone <= held for held in lists):
            self.wrong("no playlist holds all songs")
        if needed - set().union(*lists):
            self.wrong("a song is lost")

    def true(self, words: str) -> None:
        """Every sentence is checked against what Plex really holds."""

        plex, world = self.world.plex, self.world
        titles = {row.title: row.songs for row in plex.lists.values()}
        there = plex.lists.get(world.key)
        path = f"/playlists/{world.key}/"
        wrote = [row for row in plex.writes_since(self.start) if row[1].startswith(path)]
        rows = [] if there is None else [row for row in there.rows if row[1] not in self.added]
        unchanged = UNCHANGED in words and "may still carry it out" not in words
        if unchanged and wrote and rows != self.rows and self.others <= {"add"}:
            self.wrong("says unchanged after a command")
        for title in re.findall(r"playlist (Evening Drive \([^)]*\)) stays", words):
            if title not in titles and "edit copy" not in self.others:
                self.wrong("names a copy that is gone")
        claim = re.search(r"all songs of the old order into its copy (.*?\))", words)
        held = set() if claim is None else set(titles.get(claim[1], ()))
        lacks = "" if claim is None else set(self.old) - self.gone - held
        if lacks and "edit copy" not in self.others:
            self.wrong("claims a copy that is not whole")
        for title in re.findall(r"You can delete the copy (Evening Drive \([^)]*\)) in", words):
            songs = set() if there is None else set(there.songs)
            if set(titles.get(title, ())) - songs - self.gone:
                self.wrong("gives a copy away that is still needed")
        if self.emptying and "Delete it there when" in words:
            self.wrong("lets a copy go that Plex may make needed")
        if "None" in words:
            self.wrong("says None")

    @property
    def emptying(self) -> bool:
        """Whether Plex still is going to empty the playlist."""

        waiting = self.world.plex._waiting
        return waiting is not None and waiting[1] == self.world.key in self.world.plex.lists

    @property
    def busy(self) -> bool:
        """Whether Plex still is going to change the playlist, or the new one."""

        plex, world = self.world.plex, self.world
        ours = [key for key, row in plex.lists.items() if key == world.key or row.title == self.new]
        paths = tuple(f"/playlists/{key}/" for key in ours)
        return self.emptying or (plex._held is not None and self.held.startswith(paths))

    def wait(self, minutes: int) -> None:
        self.world.passed += timedelta(minutes=minutes)
        if self.world.passed - self.since >= timedelta(minutes=30):
            self.world.plex.finish_emptying()  # no Plex is busy for longer

    def waits(self) -> None:
        """What Plex may still do to the playlist is never passed over."""

        plex, world = self.world.plex, self.world
        change = world.writer().change(self.change_id)
        if change is None or change.state not in {"undone", "closed", "done"}:
            return
        if self.busy and "may still" not in change.message:
            self.wrong("ends without a word of what Plex may still do")
        if self.new is not None:
            return
        if self.dice.random() < 0.3:
            plex.finish_emptying()
        while world.key in plex.lists:
            # A second change waits, and so does everybody else who writes this playlist.
            plan = world.writer().plan(world.order(range(len(world.songs))[::-1]))
            if self.busy and (plan.blocked is None or "Try again after" not in plan.blocked.help):
                self.wrong(f"a second change could begin: {plan.blocked}")
            if self.dice.random() < 0.7:
                return
            self.wait(self.dice.choice([1, 10]))

    def ended(self, result: WriteResult) -> None:
        """A finished choice: the playlist has the order that BeatNeat says it has."""

        there = self.world.plex.lists.get(self.world.key)
        if self.new is not None or self.others - {"add", "rename"} or there is None:
            return
        if "may still carry it out" in result.message:
            return  # it did, after BeatNeat's last look
        out = {song for song in self.world.plex.unwilling if f"Song {song}" in result.message}
        # An added song goes to the end, or to where it was when nobody had to move it.
        songs, new, old = (
            [song for song in some if song not in out and song not in self.added]
            for some in (there.songs, self.wanted, self.old)
        )
        if "somebody added" in " ".join(self.told):  # or a late step of BeatNeat's own
            songs = songs[: len(old if OLD_ORDER in result.message else new)]
        if NEW_ORDER in result.message and songs != new:
            self.wrong(f"says the new order, wanted {self.wanted}")
        if OLD_ORDER in result.message and songs != old:
            self.wrong("says the old order")

    # ---- what happens ---------------------------------------------------------------------------
    def outside(self) -> None:
        plex, world, dice = self.world.plex, self.world, self.dice
        there = plex.lists.get(world.key)
        # In the very moment of the emptying nobody can see a song that comes. BeatNeat says so.
        if there is None or self.moment == ("DELETE", f"/playlists/{world.key}/items"):
            return
        what, rows = dice.choice(OUTSIDE), there.rows
        if what == "delete copy" and self.new is not None:
            what = "add"
        if what in {"rename", "delete"} and dice.random() < 0.7:
            what = "add"
        if what == "add":
            song = str(500 + len(self.added))
            plex.library[song] = f"Guest {song}"
            rows.append((int(plex._number()), song))
            self.added.append(song)
            if plex._waiting is not None or plex._held is not None:
                self.late.add(song)
        elif what == "repeat" and rows:
            rows.append((int(plex._number()), dice.choice(rows)[1]))
        elif what == "remove" and rows:
            self.gone.add(rows.pop(dice.randrange(len(rows)))[1])
        elif what == "move" and rows:
            rows.insert(dice.randrange(len(rows)), rows.pop(dice.randrange(len(rows))))
        elif what == "vanish":
            # The file is gone, so Plex takes the song out of every playlist.
            song = dice.choice(self.old)
            plex.library.pop(song, None)
            for row in plex.lists.values():
                row.rows = [entry for entry in row.rows if entry[1] != song]
            self.gone.add(song)
        elif what == "edit copy":
            for row in plex.lists.values():
                if "BeatNeat copy" in row.title and row.rows:
                    row.rows.pop()
        elif what == "delete copy":
            for key in [key for key, row in plex.lists.items() if "BeatNeat copy" in row.title]:
                del plex.lists[key]
            what = "edit copy"
        elif what == "rename":
            there.title = "Other"
        elif what == "delete":
            del plex.lists[world.key]
        self.others.add(what)
        self.log.append(f"{what} before request {plex._count}")

    def second(self) -> None:
        """Another BeatNeat goes on with the change while this one waits for Plex."""

        plex, world = self.world.plex, self.world
        change = world.writer().change(self.change_id)
        if change is None or change.state != "open":
            return
        choice = self.dice.choice([row for row in change.choices if row != "keep"])
        known = plex._count, plex.fault, plex.between
        plex.fault, plex.between = None, {}
        with suppress(PlexIntegrationError, ValueError):
            result = world.writer().settle(self.change_id, choice, PlaylistControls())
            self.log.append(f"a second BeatNeat, {choice}: {result.status}: {result.message}")
            self.told.append(f"{result.message} {result.help}")
        plex._count, plex.fault, plex.between = known

    def trouble(self, chance: float) -> None:
        """Arm what goes wrong in the next call."""

        plex, dice = self.world.plex, self.dice
        plex.arm()
        plex.empties = plex.late = None
        if dice.random() < 0.1:
            self.world.clock = timedelta(hours=dice.choice([-400, -1, 0, 1, 400]))
            self.log.append(f"the clock is off by {self.world.clock}")
        if dice.random() < 0.06:
            plex.version = f"1.60.{self.order.change_id[-6:]}.{dice.randint(0, 9)}"
            plex.cannot_empty = dice.choice([None, 400, 405, 503])
            self.log.append(f"Plex {plex.version}, emptying: {plex.cannot_empty}")
        if dice.random() >= chance:
            return
        if dice.random() < 0.25:
            plex.after, self.slow = dice.choice([5, 40, 10_000, 10_000]), dice.randint(1, 6)
            self.log.append(f"command {self.slow} to the playlist gets no answer")
            return
        kind = dice.random()
        if kind < 0.05:
            plex.between = {dice.randint(3, 45): self.second}
            return
        plex.after = dice.choice([1, 5, 15, 40, 10_000])
        if kind < 0.55:
            fault: Any = (dice.randint(1, 45), dice.choice(FAULTS))
            plex.fault = fault
            self.log.append(f"fault {fault}")
        elif kind < 0.72:
            plex.late, plex.empties = dice.choice([1, 5, 15, 40, 10_000]), dice.choice([0, 0, 2])
            self.log.append(f"empties {plex.empties}, the rest after {plex.late}")
        elif kind < 0.8:
            plex.empties = dice.randint(0, 3)
            self.log.append(f"empties {plex.empties}")
        else:
            plex.unwilling.add(dice.choice(self.old))
            self.log.append(f"does not take {plex.unwilling}")
        if dice.random() < 0.4:
            plex.between = {dice.randint(2, 45): self.outside}

    def act(self, what: str, call: Callable[[], WriteResult]) -> WriteResult | None:
        result = None
        try:
            result = call()
        except Crash:
            self.log.append(f"{what}: BeatNeat ended")
        except (PlexIntegrationError, ValueError) as exc:
            self.log.append(f"{what}: {type(exc).__name__}: {exc}")
        if result is not None:
            self.log.append(f"{what}: {result.status}: {result.message} {result.help}")
            self.told.append(f"{result.message} {result.help}")
            self.true(result.message)
            self.ended(result)
        self.world.plex.between, self.slow = {}, None
        change = self.world.restart().change(self.change_id)
        if change is not None:
            self.true(change.message)
        return result

    def writer(self) -> PlexPlaylistWriter:
        """Now and then the same Plex has another address."""

        if self.dice.random() < 0.9:
            return self.world.writer()
        client = PlexClient("https://10.0.0.9:32400", token="t", transport=self.world.plex.answer)
        return PlexPlaylistWriter(self.world.factory, lambda: (None, client, None))  # type: ignore[arg-type, return-value]

    # ---- the round ------------------------------------------------------------------------------
    def play(self) -> None:
        world, dice = self.world, self.dice
        writer = world.writer()
        plan = writer.plan(self.order)
        if plan.blocked is not None:
            self.wrong(f"blocked: {plan.blocked}")
            return
        self.trouble(0.8)
        self.act(
            "apply", lambda: writer.execute(self.order, plan, lambda _s: None, PlaylistControls())
        )
        for turn in range(5):
            change = world.writer().change(self.change_id)
            if change is None or not change.choices or (turn and dice.random() < 0.1):
                break
            if change.state == "done" and dice.random() < 0.5:
                break
            likely = dice.random() < 0.9 and change.state == "open"
            choice = dice.choice([row for row in change.choices if row != "keep" or not likely])
            if dice.random() < 0.5:
                world.later()
            elif dice.random() < 0.2:
                self.wait(dice.choice([5, 14]))
            self.trouble(0.5 if turn < 3 else 0)
            writer = self.writer()
            ask = partial(writer.settle, self.change_id, choice, PlaylistControls())
            self.act(choice, ask)
        self.way_back()
        self.waits()
        self.leftovers()
        self.way_on()

    def way_back(self) -> None:
        """With Plex well again, Put back ends every open change; or the playlist is gone."""

        world = self.world
        world.plex.arm()
        world.plex.empties = world.plex.late = None
        world.plex.cannot_empty = world.plex.cannot_empty and 405
        for _turn in range(2 + len(set(self.old)) if world.plex.unwilling or self.gone else 2):
            change = world.writer().change(self.change_id)
            if change is None or change.state != "open":
                return
            back = "put_back" if world.key in world.plex.lists else "keep"
            self.act(back, partial(world.settle, self.change_id, back))
        change = world.writer().change(self.change_id)
        if change is not None and change.state == "open":
            self.wrong("no way back")

    def leftovers(self) -> None:
        """Whatever BeatNeat leaves in Plex has been named, and the songs of others are there."""

        world = self.world
        world.plex.finish_emptying()  # if BeatNeat ended the change too early, this is the harm
        change = world.writer().change(self.change_id)
        if self.dice.random() < 0.7 or (change is not None and "may still" in change.message):
            world.later()
        world.writer().look_again()
        change = world.writer().change(self.change_id)
        if change is not None:
            self.true(change.message)
            self.log.append(f"in the end: {change.message}")
            if re.search(r"may (still (carry|empty|do)|have)", change.message):
                self.wrong("nobody looked again")
            self.ended(WriteResult("applied", change.message))
            self.found(change.message)
        told = " ".join([*self.told, "" if change is None else change.message])
        for key, row in world.plex.lists.items():
            own = key not in {world.key, world.other} and row.title != self.new
            if own and row.title not in told:
                self.wrong(f"{row.title} is left without a word")
        others = [song for song in ("11", "15") if song in world.plex.library]
        if world.plex.lists[world.other].songs != others:
            self.wrong("another playlist changed")
        if world.key in world.plex.lists and not self.others & {"edit copy", "remove", "vanish"}:
            unseen = self.late - self.seen
            missing = {*self.old, *self.added} - set(world.songs) - world.plex.unwilling - unseen
            named = {song for song in missing if change and f"Song {song} by" in change.message}
            if missing - named and "stays as it is" not in told:
                self.wrong(f"{missing} are missing in the end")

    def found(self, words: str) -> None:
        """After a step that came late, the change says what is another now."""

        world = self.world
        if self.others - {"add"} or self.new is not None or "looked again" not in words:
            return
        if "in the new order when" not in words and "in the old order when" not in words:
            return
        want = self.wanted if NEW_THEN in words else self.old
        songs = [song for song in world.songs if song not in self.added]
        lacks = beyond(want, songs)
        if any(f"Song {song} by" not in words for song in lacks):
            self.wrong(f"{lacks} are missing without a word")
        if sorted(songs) == sorted(want) and songs != want and " in " not in words[-200:]:
            self.wrong("another order without a word")

    def way_on(self) -> None:
        """What a late step did can be put back, also when the change was closed."""

        world = self.world
        change = world.writer().change(self.change_id)
        if change is None or world.key not in world.plex.lists:
            return
        offered = change.state != "done" and change.choices == ("put_back",)
        if not offered and "Undo puts the old order back." not in change.message:
            return
        world.plex.unwilling, world.plex.cannot_empty = set(), None
        world.plex.arm()
        for _turn in range(3):
            result = world.settle(self.change_id, "put_back" if offered else "undo")
            self.log.append(f"way on: {result.status}: {result.message} {result.help}")
            if result.status == "undone":
                break
            self.change_id, offered = str(result.change_id), True
        songs = world.songs[: len(self.old)] if self.others <= {"add"} else self.old
        if result.status != "undone" or songs != self.old:
            self.wrong(f"the way on ended {result.status}")
        self.world.later()


def play(world: World, patch: pytest.MonkeyPatch, seed: int) -> Round:
    played = Round(world, random.Random(seed))
    real = type(world.plex).answer

    def answer(method: str, url: str, *rest: Any) -> bytes:
        played.moment = (method, url.partition("32400")[2].partition("?")[0])
        if (
            played.slow
            and method != "GET"
            and played.moment[1].startswith(f"/playlists/{world.key}/")
        ):
            played.slow -= 1
            if not played.slow:
                world.plex.fault = (world.plex._count + 1, "late")
        fault = world.plex.fault
        if fault is not None and fault == (world.plex._count + 1, "late"):
            played.held = f"{played.moment[1]}/"
        busy = world.plex._waiting, world.plex._held
        try:
            answered = real(world.plex, method, url, *rest)
        finally:
            if busy != (world.plex._waiting, world.plex._held):
                played.since = world.passed
        if played.moment == ("GET", f"/playlists/{world.key}/items"):
            played.seen.update(world.songs if world.key in world.plex.lists else ())
        return answered

    patch.setattr(world.plex, "answer", answer)
    played.begin(patch, seed)
    try:
        played.play()
        there = played.new is None and world.key in world.plex.lists and len(world.songs) > 1
        if there and played.dice.random() < 0.6:
            played = Round(world, played.dice, played.log, played.problems, played.told)
            played.log.append("---- the second change")
            played.plan(patch)
            played.play()
    except AssertionError as exc:
        played.wrong(f"a check of the made-up Plex failed: {exc}")
    return played


@pytest.mark.parametrize("first", range(0, 300, 60))
def test_no_round_loses_a_song_or_ends_without_a_way_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: int
) -> None:
    world = new_world(tmp_path, monkeypatch)
    event.listen(world.factory.kw["bind"], "connect", _fast)
    world.factory.kw["bind"].dispose()
    for seed in range(first, first + 60):
        played = play(world, monkeypatch, seed)
        assert not played.problems, (seed, played.problems, played.log)


def _fast(connection: Any, _record: Any) -> None:
    connection.execute("PRAGMA synchronous=OFF")  # no power cut hits this database
