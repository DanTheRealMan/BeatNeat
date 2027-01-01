"""What the journal knows of one arranged Plex playlist (0.9.11), and how a person reads it.

Each event carries the *facts* that hold from there on, so the newest one says how things stand:

* ``stage`` with ``done``, ``upto`` and ``of``: what BeatNeat was doing, how much of it was checked,
  and how much is done when the announced command is.
* ``touched``, ``back_touched``: whether a command to the playlist was announced, on the way to the
  new order and on the way back. ``last``: the last kind of them, with ``done`` and ``upto``.
* ``emptying``: ``since`` when it was announced and the ``highest`` entry number then, until its
  end is certain. ``before``: ``touched``, ``last`` and ``emptied`` before it, in case it did
  nothing.
* ``emptied``: whether the playlist was emptied on the way.
* ``sent``: the steps that are under way and that nobody has seen in the playlist yet: ``since``
  when, and which ``pages`` and ``steps``. ``late``: the same for those of an earlier start, which
  Plex may still carry out.
* ``pages``: pages of an earlier start that Plex did not answer and that nobody waits for any more.
* ``copy``: the copy that was read back song by song; ``whole``: with every song of the old order.
* ``trials``: which versions of Plex refill a playlist as they should.

How long a command may still arrive (``LATE``) is measured by the time this computer has been
running and awake, which no change of its clock touches. The clock is only for what a person reads.
"""

from __future__ import annotations

import ctypes
import os
import platform
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_contract import (
    ArrangeChange,
    Choice,
    Claim,
    PlaylistControls,
    PlaylistRef,
)
from beatneat.application.plex_integration import PlexClient, PlexPlaylistItem, PlexTrack
from beatneat.application.plex_playlist_refill import PlaylistWrites, Rows, beyond, songs_of
from beatneat.db.plex_arrange_journal import (
    ArrangeHead,
    Details,
    PlexArrangeJournal,
    chunks,
    closing,
)
from beatneat.db.plex_repair_journal import JournalEvent

UNCHANGED: Final = "Nothing in the playlist was changed."
NEW_ORDER: Final = "The new order is in Plex. BeatNeat read it back song by song."
OLD_ORDER: Final = "The old order is back. BeatNeat read it back song by song."
UNCHANGED_THEN: Final = "The playlist was unchanged when BeatNeat read it back."
NEW_THEN: Final = "The playlist was in the new order when BeatNeat read it back song by song."
OLD_THEN: Final = "The playlist was in the old order when BeatNeat read it back song by song."
OPEN: Final[tuple[Choice, ...]] = ("continue", "put_back", "keep")
BACK: Final[tuple[Choice, ...]] = ("put_back", "keep")
# How long a command that Plex did not answer may still arrive.
LATE: Final = timedelta(minutes=30)
_COMPUTER: Final = plan_digest([platform.node()])[:16]
# From which uptimes of this computer on each wait counts too: from its first look when the wait
# began on another computer, and from 0 after a restart. The journal keeps them (``counted``).
_WAITS: Final[dict[tuple[Any, ...], set[float]]] = {}
_STAGES: Final = frozenset({"trial", "copy", "empty", "fill", "moves", "complete", "new"})
_TOUCHES: Final = frozenset({"empty", "fill", "moves"})
_NAMED: Final = 10


# The clock's time, this computer's uptime in seconds, and which computer it is.
type Since = Sequence[Any]


def now() -> datetime:
    return datetime.now(UTC)


def uptime() -> float:
    """How long this computer has been running, in seconds, without the time it slept: a Plex on
    the same computer slept too."""

    if os.name == "nt":
        running = ctypes.c_ulonglong()
        ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(running))
        return running.value / 10_000_000
    return time.monotonic()  # Linux and macOS leave the sleep out here


def since_now() -> Since:
    return [now().isoformat(), uptime(), _COMPUTER]


def wait_until(since: Since | None) -> datetime | None:
    """Until when a command that was sent then may still arrive. None: no more.

    After a restart of the computer only the time since then counts, and on another computer the
    time since its first look: that is never more than what really went by."""

    if since is None:
        return None
    (_at, then, where), running = since, uptime()
    known = _WAITS.setdefault(tuple(since), set())
    if where != _COMPUTER and not known:
        known.add(running)
    begins = {*known, then} if where == _COMPUTER else known
    if any(begin > running for begin in begins):
        known.add(0.0)  # this computer was restarted since
    waited = max(running - begin for begin in (*begins, *known) if begin <= running)
    rest = LATE - timedelta(seconds=waited)
    return now() + rest if rest > timedelta() else None


def emptied_until(facts: Details) -> datetime | None:
    """Until when an emptying that Plex did not finish may still arrive. None: no more."""

    return wait_until((facts.get("emptying") or {}).get("since"))


def step_until(facts: Details) -> datetime | None:
    """Until when a single step or a page that Plex did not answer may still arrive."""

    waits = [wait_until(row["since"]) for name in ("sent", "late") if (row := facts.get(name))]
    return max((until for until in waits if until is not None), default=None)


def pending_until(facts: Details) -> datetime | None:
    """Until when Plex may still change the playlist for BeatNeat. None: no more."""

    waits = [until for until in (emptied_until(facts), step_until(facts)) if until is not None]
    return max(waits, default=None)


def counted(journal: PlexArrangeJournal, head: ArrangeHead, *, note: bool = True) -> None:
    """Count the waits of a change as every BeatNeat on this computer counts them. ``note``: a
    first look here goes into the journal, so that many short calls get to the end too."""

    facts: Details = head.latest.get("facts") or {}
    noted = {(tuple(since), begin) for since, begin in journal.begins(head.change_id, _COMPUTER)}
    for since, begin in noted:
        _WAITS.setdefault(since, set()).add(begin)
    pending_until(facts)  # looks now
    for name in ("emptying", "sent", "late") if note else ():
        since = tuple((facts.get(name) or {}).get("since") or ())
        for begin in sorted(_WAITS.get(since, ())):
            if (since, begin) not in noted:
                journal.note_begin(head, since, _COMPUTER, begin)


def clock(moment: datetime) -> str:
    """The time, up to the next full minute, with the date when it isn't today."""

    local = (moment + timedelta(seconds=59)).astimezone()
    day = "" if local.date() == now().astimezone().date() else f" on {local.day} {local:%B}"
    return f"{local:%H:%M}{day}"


@dataclass(frozen=True, slots=True)
class Server:
    client: PlexClient
    machine: str
    version: str
    scope: str

    @property
    def identity(self) -> str:
        """Which Plex this is, whatever its address."""

        return plan_digest([self.machine])


@dataclass(slots=True)
class Own:
    """A playlist BeatNeat made beside the change. ``key`` None: Plex's answer with its number got
    lost. ``digest`` None: it was never read back in full. ``leaving``: its removal was announced,
    so it may be gone at any moment. ``since``: when it was announced."""

    kind: Literal["copy", "trial"]
    title: str
    key: str | None = None
    digest: str | None = None
    leaving: bool = False
    since: Since | None = None


@dataclass(slots=True)
class Log:
    """One change in the journal, and where its writer stands in it."""

    journal: PlexArrangeJournal
    change_id: str
    scope: str
    keep_writing: Callable[[], None]
    events: int = 0
    state: str = ""
    facts: Details = field(default_factory=dict)

    @property
    def back(self) -> bool:
        return self.state.startswith("UNDO")

    def add(self, events: Sequence[tuple[str, Details]], claim: Claim | None = None) -> None:
        self.keep_writing()
        told = [(state, {**details, "facts": self.facts}) for state, details in events]
        self.events = self.journal.add(self.change_id, self.scope, self.events, told, claim)
        self.state = events[-1][0]

    def step(self, phase: str, **details: Any) -> None:
        facts, way = dict(self.facts), "back_touched" if self.back else "touched"
        if phase == "empty":
            before = [facts.get(way), facts.get("last"), facts.get("emptied")]
            highest = details["highest"]
            facts["emptying"] = {"since": since_now(), "highest": highest, "before": before}
            facts["emptied"] = True
        elif phase in {"fill", "moves", "settled"}:
            emptying, facts["emptying"] = facts.get("emptying"), None
            if details.get("nothing") and emptying is not None:
                facts[way], facts["last"], facts["emptied"] = emptying["before"]
        if phase in {"fill", "moves", "waits"}:
            facts["sent"] = {"since": since_now(), **details.pop("sent")}
        elif phase in {"empty", "settled", "complete"}:
            facts["sent"] = None
        if phase in _STAGES:
            counts = {name: details.get(name) for name in ("done", "upto", "of")}
            facts.update(stage=phase, **counts)
        if phase in _TOUCHES:
            facts[way] = True
            facts["last"] = [phase, details.get("done"), details.get("upto")]
        elif phase == "base":
            facts["last"] = ["moves", 0, 0]
        known, self.facts = self.facts, facts
        try:
            self.add([("UNDO_STEP" if self.back else "EDIT_STEP", {"phase": phase, **details})])
        except BaseException:
            self.facts = known
            raise

    def close(self, **details: Any) -> None:
        self.add(closing(self.state, details))


@dataclass(slots=True)
class Without:
    """Songs that Plex has no more or did not take, as a person was told, and all it was tried
    with."""

    gone: set[str] = field(default_factory=set)
    refused: set[str] = field(default_factory=set)
    tried: set[str] = field(default_factory=set)


@dataclass(slots=True)
class Run:
    """A change with everything its journal says."""

    server: Server
    log: Log
    controls: PlaylistControls
    started: Details
    before: list[tuple[int, str, str]] = field(default_factory=list)
    after: list[int] = field(default_factory=list)
    # What the playlist held when single steps began, if not the old order.
    base: list[tuple[int, str]] | None = None
    # Songs that somebody added in between. They go to the end, whichever way the change ends.
    added: list[tuple[str, str]] = field(default_factory=list)
    own: list[Own] = field(default_factory=list)
    # What the playlist held when the change was closed while a step could still arrive.
    held: list[tuple[int, str]] = field(default_factory=list)
    made: int = 0  # how many of those there ever were: each has a name of its own
    new: str | None = None  # the new playlist's number
    new_since: Since | None = None  # when it was announced
    # Songs that a person knows BeatNeat has to leave out, and those that Plex did not take, each
    # on the way to the new order and on the way back: the other way tries them again.
    known: tuple[Without, Without] = field(default_factory=lambda: (Without(), Without()))
    # Songs that Plex did not take since a person chose. They are named at the end, all at once.
    unasked: list[str] = field(default_factory=list)
    # Songs of the playlist that Plex takes into no other, so they must never leave it.
    fixed: list[str] = field(default_factory=list)
    done: str | None = None
    # Songs whose file moved since: Plex's old number and its new one.
    moved: dict[str, str] = field(default_factory=dict)
    left_out: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    titles: dict[str, str] = field(default_factory=dict)  # as Plex just gave them
    planned: str = ""  # the method a person just confirmed
    unsure: bool = False  # the wait for an emptying is over, but nobody knows what became of it
    offset: int = 0
    total: int = 0

    @property
    def key(self) -> str:
        return str(self.started["playlist_key"])

    @property
    def title(self) -> str:
        return str(self.started["title"])

    @property
    def copy_name(self) -> str | None:
        name = self.started.get("copy_name")
        return None if name is None else str(name)

    @property
    def back(self) -> bool:
        return self.log.back

    @property
    def gone(self) -> set[str]:
        """Songs that Plex has no more, as a person knows who chose this way."""

        return self.known[self.back].gone

    @property
    def refused(self) -> set[str]:
        """Songs that Plex did not take, as a person knows who chose this way."""

        return self.known[self.back].refused

    @property
    def missing(self) -> set[str]:
        """Songs that may be missing in the new order, whether a person knows it yet or not."""

        there = self.known[False]
        return there.gone | there.refused | there.tried

    @property
    def old_rows(self) -> Rows:
        return tuple((entry, song) for entry, song, _words in self.before)

    def song(self, song: str) -> str:
        """The song's number now: its file may have moved more than once."""

        seen = {song}
        while (now := self.moved.get(song)) is not None and now not in seen:
            seen.add(song := now)
        return song

    def digest(self, songs: Iterable[str]) -> str:
        """Of these songs in this order, by the numbers they had when the change began."""

        known = (*(song for _entry, song, _words in self.before), *(song for song, _ in self.added))
        then = {self.song(song): song for song in reversed(known)}
        return plan_digest([then.get(song, song) for song in songs])

    def old_order(self) -> list[tuple[int | None, str]]:
        """The old order, and behind it what was added since."""

        return [
            *((entry, self.song(song)) for entry, song, _words in self.before),
            *((None, self.song(song)) for song, _words in self.added),
        ]

    def forward(self) -> list[tuple[int | None, str]]:
        return [(self.before[place][0], self.song(self.before[place][1])) for place in self.after]

    def wanted(self) -> list[tuple[int | None, str]]:
        if self.back:
            return self.old_order()
        return [*self.forward(), *((None, self.song(song)) for song, _words in self.added)]

    def leaving(self) -> set[str]:
        """The numbers that leave the playlist for good, because Plex has the same song under
        another number that stays. A repeat of a number that stays is none of them."""

        return set() if self.back or self.copy_name is not None else self.for_good()

    def for_good(self) -> set[str]:
        """These numbers, whichever way the change goes."""

        stay = set(self.after)
        songs = [self.song(song) for _entry, song, _words in self.before]
        kept = {songs[place] for place in stay}
        return {song for place, song in enumerate(songs) if place not in stay} - kept

    def words(self, song: str) -> str:
        for known, words in (*((row[1], row[2]) for row in self.before), *self.added):
            if song in {known, self.song(known)} and words:
                return words
        return self.titles.get(song) or f"song number {song} in Plex"

    def open_pages(self) -> list[list[str]]:
        """The pages of songs that Plex never answered. One that came late is there twice."""

        facts = self.log.facts
        pages = [*(facts.get("pages") or ())]
        for name in ("late", "sent"):
            for page in (facts.get(name) or {}).get("pages", ()):
                if page not in pages:
                    pages.append(page)
        return [[self.song(song) for song in page] for page in pages]

    def too_much(
        self, songs: Sequence[str], known: Iterable[str] = (), least: int = 2
    ) -> list[str]:
        """Which of these songs, that ``known`` doesn't hold as often, a late page of BeatNeat's
        own added: the page stands there as BeatNeat sent it. Somebody else may just as well have
        added a single song, so only a page of at least so many counts. Each of these songs is in
        the old order too, so none is lost without them."""

        left, extra, ours = Counter(known), set(), []
        for at, song in enumerate(songs):
            left[song] -= 1
            if left[song] < 0:
                extra.add(at)
        old = set(songs_of(self.old_order()))
        for page in self.open_pages():
            if len(page) < least or not old.issuperset(page):
                continue
            for at in range(len(songs) - len(page) + 1):
                if list(songs[at : at + len(page)]) != page:
                    continue
                # Its songs may have filled a gap, or what BeatNeat sent again stands behind them.
                here = extra.intersection(range(at, at + len(page)))
                if not here and Counter(page) <= Counter(songs[place] for place in extra):
                    here = {max(place for place in extra if songs[place] == song) for song in page}
                if here:
                    ours += [songs[place] for place in sorted(here)]
                    extra -= here
                    break
        return ours

    def landed(self) -> None:
        """The playlist shows what was late, so nothing else can come."""

        self.log.facts = {**self.log.facts, "late": None, "pages": self.open_pages()[-2:]}

    def writes(self, *, journal: bool = True) -> PlaylistWrites:
        def step(phase: str, done: int, upto: int, of: int, sent: Details) -> None:
            if not journal:
                self.log.keep_writing()
            elif phase == "empty":
                self.log.step(phase, done=done, upto=upto, of=of, highest=self.highest)
            else:
                self.log.step(phase, done=done, upto=upto, of=of, sent=sent)
            self.controls.position(
                self.offset + done, max(self.total, self.offset + of), _PROGRESS[phase]
            )

        def settled(nothing: bool) -> None:
            if journal:
                self.log.step("settled", nothing=nothing)

        def waits(sent: Details) -> None:
            if journal:
                self.log.step("waits", sent=sent)

        came = self.came if journal else lambda _songs: None

        def received(key: str, added: Rows) -> None:
            self.log.step("received", playlist=key, entries=added)

        return PlaylistWrites(
            self.server.client, self.server.machine, step, settled, waits, came, received
        )

    # The highest entry number of the playlist before it is emptied.
    highest: int = 0

    def came(self, songs: Sequence[str]) -> None:
        """Note songs that somebody added while Plex may still empty the playlist."""

        if songs := beyond(songs, self.too_much(songs)):
            found = self.server.client.list_tracks_by_rating_keys(songs)
            words = {track.rating_key: words_of(track) for track in found}
            added = [(song, words.get(song, "")) for song in songs]
            for _at, part in chunks(added):
                self.log.step("added", added=part)
            self.added += added

    def on_its_way(self, rows: Rows) -> datetime | None:
        """Until when an emptying that Plex did not finish may still change this playlist."""

        return emptied_until(self.log.facts) if emptying_open(self.log.facts, rows) else None


def emptying_open(facts: Details, rows: Rows) -> bool:
    """Whether nobody has seen the end of an emptying that was announced."""

    emptying = facts.get("emptying")
    # Plex empties a playlist at once: with no entry left from before, it is over.
    return emptying is not None and any(entry <= emptying["highest"] for entry, _song in rows)


_PROGRESS: Final = {
    "copy": "Making a copy of the playlist in Plex.",
    "empty": "The copy was checked. Filling the playlist in its new order.",
    "fill": "Adding the songs and checking them in Plex.",
    "moves": "Moving songs in the playlist.",
}


def own_playlists(events: Sequence[JournalEvent]) -> list[Own]:
    """The playlists of BeatNeat's own that this change still has in Plex."""

    left: list[Own] = []
    for event in events[1:]:
        details, phase = event.details, event.details.get("phase")
        if phase in {"copy", "trial"} and "title" in details:
            kind: Literal["copy", "trial"] = "copy" if phase == "copy" else "trial"
            left.append(Own(kind, details["title"], since=details.get("since")))
        elif phase == "own_made":
            left[-1].key = details["key"]
        elif phase == "not_made":
            left = [own for own in left if own.title != details["title"]]
        elif phase == "copy_checked":
            left[-1].digest = details["digest"]
        elif phase == "removing":
            for own in left:
                own.leaving = own.leaving or own.title == details["title"]
        elif phase == "removed":
            left = [own for own in left if own.title != details["title"]]
        if event.event_type == "EDITED":
            left = []  # whatever stayed in Plex then was named, and is the person's now
    return left


def load(run: Run, events: Sequence[JournalEvent]) -> Run:
    """Put together what the events of a change say."""

    for event in events[1:]:
        details, phase = event.details, str(event.details.get("phase"))
        known = run.known[event.event_type.startswith("UNDO")]
        run.before += [(row[0], row[1], row[2]) for row in details.get("before", ())]
        run.after += details.get("after", ())
        run.added += [(song, words) for song, words in details.get("added", ())]
        known.gone |= set(details.get("gone", ()))
        known.refused |= set(details.get("refused", ()))
        known.tried |= set(details.get("tried", ()))
        if "base" in details:
            if details["first"] or run.base is None:
                run.base = []
            run.base += [(entry, song) for entry, song in details["base"]]
        if phase == "held":
            rows = [(entry, song) for entry, song in details["held"]]
            run.held = rows if details["first"] else [*run.held, *rows]
        elif phase not in {"done", "closed"}:
            run.held = []
        run.made += phase in {"copy", "trial"} and "title" in details
        run.new = details["key"] if phase == "new_made" else run.new
        if phase in {"new", "not_made"}:
            run.new_since = details.get("since")
        run.done = details["digest"] if event.event_type == "EDITED" else run.done
    run.own = own_playlists(events)
    run.log.facts = events[-1].details.get("facts") or {}
    return run


# ---- in words -----------------------------------------------------------------------------------
def words_of(item: PlexPlaylistItem | PlexTrack) -> str:
    return " by ".join(part for part in (item.title, item.artist) if part)[:80]


def names(values: Iterable[str]) -> str:
    known = [value or "a song without a name" for value in values]
    more = len(known) - _NAMED
    return ", ".join(known[:_NAMED]) + (f" and {more:,} more" if more > 0 else "")


def count(number: int, what: str) -> str:
    return f"{number:,} {what}{'' if number == 1 else 's'}"


def own_title(kind: str, name: str, change_id: str, number: int) -> str:
    """A name that nobody else gives a playlist."""

    end = f"{change_id[:8]}{f'-{number + 1}' if number else ''}"
    if kind == "trial":
        return f"BeatNeat trial {end}"
    end = f" (BeatNeat copy {end})"
    return name[: 120 - len(end)].rstrip() + end


def stays(left: Sequence[str]) -> list[str]:
    return [f"BeatNeat's playlist {name} stays in Plex. You can delete it there." for name in left]


def late_words(late: Mapping[str, Any] | None, look: Mapping[str, Any] | None = None) -> list[str]:
    """What a person must know of a change that ended while Plex could still change the playlist.
    ``look``: what BeatNeat found when it looked again."""

    if late is None:
        return []
    if look is not None:
        return list(look["told"])
    until = wait_until(late["since"])
    if late["what"] == "empty":
        return [_empty_words(names(late["copies"]), until)]
    if until is None:
        return [
            "Plex may have carried out one of BeatNeat's steps since. BeatNeat looks at the "
            "playlist with the next preview, change or sync with Plex."
        ]
    return [
        "BeatNeat got no answer to one of its steps, so Plex may still carry it out until "
        f"{clock(until)}. After that BeatNeat looks again and says here what became of it."
    ]


def _empty_words(copies: str, until: datetime | None) -> str:
    if until is None:
        keep = f" Don't delete the copy {copies} before that." if copies else ""
        return (
            "Plex may have emptied it since. BeatNeat looks at it with the next preview, change "
            f"or sync with Plex.{keep}"
        )
    keep = f" Don't delete the copy {copies} before {clock(until)}." if copies else ""
    again = "After that BeatNeat looks again" if copies else f"After {clock(until)} BeatNeat looks"
    return f"Plex may still empty it.{keep} {again} and says here what became of it."


def copied(facts: Details) -> str:
    """Where BeatNeat had put the songs, whatever became of that copy since."""

    if not (copy := facts.get("copy")):
        return ""
    songs = "all songs of the old order" if facts.get("whole") else "every song that Plex took"
    return f" BeatNeat had put {songs} into its copy {copy}."


def change_of(head: ArrangeHead, look: Details | None = None) -> ArrangeChange:
    state: Literal["open", "done", "undone", "closed"] = "open"
    choices: tuple[Choice, ...] = BACK if head.back else OPEN
    if not head.open:
        choices = ("undo",) if head.state == "EDITED" else ()
        if head.state == "EDITED":
            state = "done"
        elif head.latest.get("closed") or head.latest.get("kept"):
            state = "closed"
        else:
            state = "undone"
    copy_name = head.started.get("copy_name")
    late = head.latest.get("late")
    if look is not None and look["event"] != head.events:
        look = None  # it was an earlier end of this change
    if look is not None and look["off"] and state in {"undone", "closed"}:
        choices = ("put_back",)
    told = [*(head.latest.get("told") or ()), *late_words(late, look)]
    # Nobody knows whether it still is as BeatNeat left it, or it is not.
    then = late is not None and (look is None or look["changed"])
    return ArrangeChange(
        head.change_id,
        PlaylistRef("plex", str(head.started.get("playlist_key") or "0")),
        str(head.started["title"]),
        state,
        head.changed_at,
        " ".join([_message(head, state, then=then), *([] if state == "open" else told)]),
        choices,
        None if copy_name is None else str(copy_name),
    )


def _message(head: ArrangeHead, state: str, *, then: bool) -> str:
    """``then``: only say how it was when BeatNeat read it."""

    title, new = str(head.started["title"]), head.started.get("copy_name")
    if state == "done":
        if new is not None:
            return "The new playlist is made."
        return NEW_THEN if then else NEW_ORDER
    if state == "undone":
        if new is not None:
            return "The new playlist is gone."
        return OLD_THEN if then else OLD_ORDER
    if state == "closed":
        if head.latest.get("closed"):
            return UNCHANGED_THEN if then else UNCHANGED
        what = "The playlist" if new is None else f"The new playlist {new}"
        gone = head.latest.get("deleted")
        return f"{what} is no longer in Plex." if gone else f"{what} stays as it is."
    if new is not None:
        return f"BeatNeat stopped while it made the new playlist {new}. {title} is unchanged."
    facts: Details = head.latest.get("facts") or {}
    return stopped_at(facts, back=head.back)


def stopped_at(facts: Details, *, back: bool) -> str:
    """What is certain after a stop. It must hold whatever happened in Plex since."""

    where, stage = copied(facts), facts.get("stage")
    if not facts.get("back_touched" if back else "touched"):
        if back:
            return f"BeatNeat stopped before it put the old order back.{where}"
        return f"BeatNeat stopped before it changed the order. {UNCHANGED}"
    if stage == "complete":
        copy = facts.get("copy")
        last = f"while it removed its copy {copy}" if copy else "before it closed the change"
        return f"The playlist was in the {'old' if back else 'new'} order. BeatNeat stopped {last}."
    what = "put the old order back" if back else "changed the order"
    if facts.get("emptying"):
        until = emptied_until(facts)
        late = f" Plex may still finish that until {clock(until)}." if until else ""
        return f"BeatNeat stopped while Plex emptied the playlist.{late}{where}"
    if stage in {"fill", "moves"}:
        unit = "songs" if stage == "fill" else "steps"
        checked = f"{facts.get('done') or 0:,} of {facts.get('of') or 0:,} {unit} were checked."
        return f"BeatNeat stopped while it {what}: {checked}{where}"
    return f"BeatNeat stopped while it {what}.{where}"


__all__ = [
    "BACK",
    "LATE",
    "NEW_ORDER",
    "OLD_ORDER",
    "OPEN",
    "UNCHANGED",
    "Log",
    "Own",
    "Run",
    "Server",
    "Since",
    "change_of",
    "clock",
    "copied",
    "count",
    "counted",
    "emptied_until",
    "emptying_open",
    "late_words",
    "load",
    "names",
    "now",
    "own_playlists",
    "own_title",
    "pending_until",
    "since_now",
    "stays",
    "step_until",
    "stopped_at",
    "uptime",
    "wait_until",
    "words_of",
]
