"""The commands that bring one Plex playlist into a new order (0.9.11).

Two ways lead to the same list:

* **Single steps:** add what is missing at the end, take out repeats, move entries. No song ever
  leaves the playlist. For up to :data:`SINGLE_LIMIT` commands, or when Plex can't do the other.
* **Refill:** empty the playlist and fill it again in pages. Only with a copy in Plex that was
  read back song by song.

Every command is announced first (``step``) and its result is read back from Plex. An answer that
got lost is no failure when Plex shows the result, and BeatNeat gives it some seconds to do so.
Anything BeatNeat did not expect raises :class:`PlaylistDiffers`, and nothing more is sent.
``automation/plex_playlist_arrange.py`` keeps the journal and decides how to go on.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Final

from beatneat.application.batch_planning import plan_digest
from beatneat.application.plex_integration import (
    PLAYLIST_APPEND_PAGE,
    PlexAccessRefusedError,
    PlexClient,
    PlexIntegrationError,
    PlexNotFoundError,
    PlexPlaylistItem,
    PlexUnavailableError,
)
from beatneat.application.plex_playlist_writer import (
    Items,
    RecordedEntries,
    SongsNotAdded,
    append_verified,
    identities,
)
from beatneat.domain.playlist_arrange import fewest_moves

SINGLE_LIMIT: Final = 100
READ_EVERY: Final = 25
# How long BeatNeat waits for a command that Plex did not answer, before it stops (seconds).
_WAITS: Final = (1, 2, 4, 8, 15)

type Row = tuple[int, str]  # Plex's entry number, the song's rating key
type Rows = tuple[Row, ...]
# An entry of the wanted order: its number when it is known, and its song.
type Wanted = Sequence[tuple[int | None, str]]
# A single step: the entry, the entry it goes behind (None: to the start), and whether it leaves.
type Command = tuple[int, int | None, bool]


def sent_of(pages: Sequence[Sequence[str]] = (), steps: Sequence[Command] = ()) -> dict[str, Any]:
    """What is on its way to Plex, as the journal holds it: pages of songs that go to the end, and
    single steps."""

    return {"pages": [list(page) for page in pages], "steps": [list(step) for step in steps]}


class PlaylistDiffers(PlexIntegrationError):
    """Plex shows something else than BeatNeat's own steps can explain."""


class PlaylistChanged(PlaylistDiffers):
    """Somebody else changed the playlist before BeatNeat's next command, which was not sent."""


class PartlyEmptied(PlaylistDiffers):
    """Plex said no to an emptying, but took songs out all the same."""


class SongsRefused(PlaylistDiffers):
    """Plex did not add these songs. All those before them stand in their order. Its cause is
    Plex's answer, when that was an error."""

    def __init__(self, songs: Sequence[str]) -> None:
        super().__init__("Plex did not take every song.")
        self.songs = tuple(songs)


def pause(seconds: float) -> None:
    time.sleep(seconds)


def unanswered(error: PlexIntegrationError | None) -> bool:
    """Whether Plex may still carry out the command. A refused connection never reached it."""

    return isinstance(error, PlexUnavailableError) and error.cause != "connection_refused"


def says_no(error: PlexIntegrationError | None) -> bool:
    """Whether this answer means that Plex can't do such a command, now and later: it doesn't know
    it, or not in this way. A server in trouble (5xx) or a refused account says nothing of that."""

    status = None if error is None else error.status
    return isinstance(error, PlexNotFoundError) or (
        status is not None
        and (status == 501 or 400 <= status < 500)
        and status not in {401, 403, 408, 425, 429}
    )


def _turned_down(error: PlexIntegrationError | None) -> bool:
    """Whether Plex certainly did not and will not carry out the command."""

    if isinstance(error, PlexUnavailableError):
        return error.cause == "connection_refused"
    return isinstance(error, PlexAccessRefusedError) or says_no(error)


# ---- what there is to do ------------------------------------------------------------------------
def rows_of(items: Iterable[PlexPlaylistItem]) -> Rows:
    return tuple((item.playlist_item_id, item.rating_key) for item in items)


def songs_of(rows: Iterable[tuple[object, str]]) -> list[str]:
    return [song for _entry, song in rows]


def rows_digest(rows: Rows) -> str:
    return plan_digest([list(row) for row in rows])


def song_pages(songs: Iterable[str]) -> Iterator[tuple[str, ...]]:
    """Plex takes a page only when its songs are distinct, so a page ends before a repeat."""

    page: dict[str, None] = {}
    for song in songs:
        if song in page or len(page) == PLAYLIST_APPEND_PAGE:
            yield tuple(page)
            page = {}
        page[song] = None
    if page:
        yield tuple(page)


def beyond(songs: Iterable[str], known: Iterable[str]) -> list[str]:
    """The songs that ``known`` doesn't hold, or not as often, each as often as it is too many."""

    left = Counter(known)
    extra = []
    for song in songs:
        if left[song] > 0:
            left[song] -= 1
        else:
            extra.append(song)
    return extra


def _match(rows: Rows, wanted: Wanted) -> tuple[list[int | None], Rows]:
    """The entry for each place of the wanted order (None: it must be added), and the rest."""

    free = dict(rows)
    placed: list[int | None] = []
    for entry, song in wanted:
        known = entry is not None and free.get(entry) == song
        placed.append(entry if known else None)
        if known and entry is not None:
            del free[entry]
    same: dict[str, deque[int]] = defaultdict(deque)
    for entry, song in rows:
        if entry in free:
            same[song].append(entry)
    for place, (_entry, song) in enumerate(wanted):
        if placed[place] is None and same[song]:
            placed[place] = found = same[song].popleft()
            del free[found]
    return placed, tuple(row for row in rows if row[0] in free)


@dataclass(frozen=True, slots=True)
class SingleSteps:
    """What single steps would take: songs to add at the end, entries to take out, and the moves.
    The n-th added song has no number yet; ``added`` holds the negative ones that stand for it."""

    adds: tuple[str, ...]
    added: tuple[int, ...]
    removes: tuple[int, ...]
    moves: tuple[tuple[int, int | None], ...]

    @property
    def commands(self) -> int:
        return len(tuple(song_pages(self.adds))) + len(self.removes) + len(self.moves)

    @property
    def total(self) -> int:
        """Steps as the journal counts them: each song that is added is one."""

        return len(self.adds) + len(self.removes) + len(self.moves)

    def orders(self, rows: Rows, first: int, last: int) -> Iterator[list[str]]:
        """The songs after ``first`` steps, after one more, and so on until ``last``."""

        songs = {**dict(rows), **dict(zip(self.added, self.adds, strict=True))}
        order = [entry for entry, _song in rows]
        commands = [
            *((entry, None, "add") for entry in self.added),
            *((entry, None, "remove") for entry in self.removes),
            *((entry, after, "move") for entry, after in self.moves),
        ]
        for number in range(min(last, len(commands)) + 1):
            if number >= first:
                yield [songs[entry] for entry in order]
            if number < len(commands):
                entry, after, what = commands[number]
                if what != "add":
                    order.remove(entry)
                if what == "add":
                    order.append(entry)
                elif what == "move":
                    order.insert(0 if after is None else order.index(after) + 1, entry)


def single_steps(rows: Rows, wanted: Wanted, leaving: Collection[str] = ()) -> SingleSteps:
    """``leaving``: songs that may leave for good, because another entry of them stays."""

    placed, rest = _match(rows, wanted)
    stays = {*songs_of(wanted), *leaving}
    if any(song not in stays for _entry, song in rest):
        raise PlaylistDiffers("The playlist holds a song that is not in the wanted order.")
    # An entry that must be added has no number yet; a negative one stands for it.
    order = [-place - 1 if entry is None else entry for place, entry in enumerate(placed)]
    gone = {entry for entry, _song in rest}
    now = [entry for entry, _song in rows if entry not in gone]
    added = tuple(entry for entry in order if entry < 0)
    now += added
    return SingleSteps(
        tuple(wanted[-entry - 1][1] for entry in added),
        added,
        tuple(entry for entry, _song in rest),
        fewest_moves(now, order),
    )


# ---- doing it -----------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlaylistWrites:
    """The commands to one Plex server. ``step`` announces what comes next: (what, songs or steps
    checked so far, those that were checked when this one is done, of how many, and what is sent).
    It raises when BeatNeat may not write any more. ``settled``: of what was announced nothing is
    on its way any more; True when an emptying certainly did nothing. ``waits``: of several steps
    that were announced, only this one is."""

    client: PlexClient
    machine: str
    step: Callable[[str, int, int, int, dict[str, Any]], None]
    settled: Callable[[bool], None] = lambda _nothing: None
    waits: Callable[[dict[str, Any]], None] = lambda _sent: None
    # Songs that somebody added while Plex was still busy with the emptying.
    came: Callable[[list[str]], None] = lambda _songs: None

    received: Callable[[str, Rows], None] = lambda _key, _rows: None

    def rows(self, key: str) -> Rows:
        return rows_of(self.client.list_playlist_items(key))

    def name(self, key: str) -> str | None:
        """What Plex calls this ordinary playlist now. None: it lists none with this number."""

        for row in self.client.list_static_audio_playlists():
            if row.rating_key == key:
                return row.title
        return None

    def _answered(self, error: PlexIntegrationError | None) -> None:
        """Before a stop: when Plex answered, nothing is on its way any more."""

        if not unanswered(error):
            self.settled(False)

    def unchanged(self, key: str, rows: Rows) -> None:
        """Just before a command: the playlist still is what the decision was made on."""

        if self.name(key) is None or self.rows(key) != rows:
            raise PlaylistChanged("Somebody else changed the playlist in Plex meanwhile.")

    def create(self, title: str) -> str:
        """A new, empty playlist; its key. The caller announced it."""

        before = {row.rating_key for row in self.client.playlist_inventory()}
        made = self.client.create_static_audio_playlist(title)
        if made.rating_key in before or made.title != title or self.rows(made.rating_key):
            raise PlaylistDiffers("Plex did not make a new, empty playlist.")
        return made.rating_key

    def append(self, key: str, rows: Rows, songs: Sequence[str], what: str = "fill") -> Rows:
        """Add songs behind ``rows``, which is all the playlist holds now. When Plex takes nothing
        of a page, half of it goes first, until the song in the way is known."""

        # Single steps count what they did; copying and filling count the songs in the list.
        now, first = list(rows), len(rows) if what == "moves" else 0
        total = len(rows) + len(songs) - first
        pages = deque(song_pages(songs))

        def record(items: Items) -> None:
            self.received(key, identities(items[len(now) :]))

        while pages:
            page = pages.popleft()
            done = len(now) - first
            self.step(what, done, done + len(page), total, sent_of(pages=[page]))
            try:
                items = append_verified(
                    self.client, key, self.machine, now, page, record, page=True
                )
            except SongsNotAdded as error:
                self._answered(error)
                raise SongsRefused(error.missing) from error
            except PlexIntegrationError as error:
                # Never turn a later read into a receipt, even if the same songs appeared.
                if not (says_no(error) or error.status == 500) or self.rows(key) != tuple(now):
                    raise
                self._answered(error)
                if len(page) == 1:
                    raise SongsRefused(page) from error
                half = len(page) // 2
                pages.extendleft((page[half:], page[:half]))
                continue
            now.extend(identities(items[len(now) :]))
        return tuple(now)

    def empty(self, key: str, rows: Rows, copied: Iterable[str]) -> Rows:
        """Take every entry out. ``copied``: the songs of the copy that was just read back. The
        answer is what somebody has put there since: nothing, as a rule.

        Between the last look at the playlist and Plex emptying it lies a moment in which nobody
        can see a song that somebody adds. So that look comes last, right before the command."""

        if beyond(songs_of(rows), copied):
            raise PlaylistDiffers("The copy does not hold every song of the playlist.")
        self.step("empty", 0, 0, len(rows), sent_of())
        try:
            self.unchanged(key, rows)
        except PlexIntegrationError:
            self.settled(True)  # it was never sent
            raise
        error: PlexIntegrationError | None = None
        try:
            self.client.clear_playlist_items(key)
        except PlexIntegrationError as exc:
            error = exc
        before, known = set(rows), set(rows)
        turned_down = _turned_down(error)
        if turned_down and isinstance(error, PlexUnavailableError):
            self.settled(True)  # it never reached Plex
        try:
            left = self._after(key, known)
            for seconds in () if turned_down else _WAITS:
                if before.isdisjoint(left):
                    break
                pause(seconds)
                left = self._after(key, known)
        except PlexIntegrationError as exc:
            if turned_down and not isinstance(error, PlexUnavailableError):
                self.settled(False)  # nothing comes any more, but nobody saw what is left
            if not isinstance(exc, PlexNotFoundError):
                raise
            if turned_down:
                raise PlaylistChanged("The playlist is no longer in Plex.") from exc
            raise PlaylistDiffers("Plex no longer has the playlist that it emptied.") from exc
        if turned_down and not isinstance(error, PlexUnavailableError):
            # A Plex that says no may have taken songs out all the same.
            whole = [row for row in left if row in before] == list(rows)
            self.settled(whole)
            if not whole and not before.isdisjoint(left):
                raise PartlyEmptied(
                    "Plex refused to empty the playlist, but took songs out all the same."
                ) from error
        if not before.isdisjoint(left):
            if error is not None and not turned_down and not unanswered(error):
                self.settled(False)  # Plex said that it failed, and nothing more happened since
            if error is not None:
                raise error
            raise PlaylistDiffers("Plex did not empty the playlist.")
        if self.name(key) is None:
            self.settled(False)
            raise PlaylistDiffers("Plex no longer lists the emptied playlist.")
        return left

    def _after(self, key: str, known: set[Row]) -> Rows:
        """What the playlist holds after the emptying was sent. New songs in it are told once."""

        rows = self.rows(key)
        if came := [row for row in rows if row not in known]:
            self.came(songs_of(came))
            known.update(came)
        return rows

    def rearrange(self, key: str, rows: Rows, steps: SingleSteps) -> Rows:
        """Bring the playlist into the wanted order with single steps."""

        # The reviewed order and only the IDs recorded by the immediate Add reply.
        reviewed = rows
        if steps.adds:
            before = len(rows)
            rows = self.append(key, rows, steps.adds, "moves")
            number = dict(zip(steps.added, (entry for entry, _song in rows[before:]), strict=True))
        else:
            number = {}
        entries = RecordedEntries((*reviewed, *rows[len(reviewed) :]))
        commands: list[Command] = [
            *((entry, None, True) for entry in steps.removes),
            *(
                (
                    number.get(entry, entry),
                    None if after is None else number.get(after, after),
                    False,
                )
                for entry, after in steps.moves
            ),
        ]
        # A long list is read back less often: each reading takes many requests.
        batch = max(READ_EVERY, len(commands) // 20)
        done = len(steps.adds)
        for start in range(0, len(commands), batch):
            part = commands[start : start + batch]
            upto = done + start + len(part)
            self.step("moves", done + start, upto, steps.total, sent_of(steps=part))
            rows = self._single(key, rows, part, entries)
        return rows

    def _single(
        self, key: str, rows: Rows, commands: Sequence[Command], entries: RecordedEntries
    ) -> Rows:
        """Send these commands (an entry, where it goes behind, whether it leaves), then read."""

        songs = dict(rows)
        order = [entry for entry, _song in rows]
        for number, (entry, after, leaves) in enumerate(commands, 1):
            earlier = list(order)
            order.remove(entry)
            if not leaves:
                order.insert(0 if after is None else order.index(after) + 1, entry)
            error: PlexIntegrationError | None = None
            try:
                if leaves:
                    entries.remove(self.client, key, entry)
                else:
                    entries.move(self.client, key, entry, after)
            except PlexIntegrationError as exc:
                error = exc
            if error is None and number < len(commands):
                continue
            now, unmoved = self.rows(key), tuple((row, songs[row]) for row in earlier)
            for seconds in _WAITS if unanswered(error) else ():
                if now != unmoved:
                    break
                pause(seconds)
                now = self.rows(key)
            if now != tuple((row, songs[row]) for row in order):
                if unanswered(error) and len(commands) > 1:
                    self.waits(sent_of(steps=[(entry, after, leaves)]))
                self._answered(error)
                if error is not None and now == unmoved:
                    raise error
                raise PlaylistDiffers("The playlist changed while BeatNeat moved songs in it.")
        return tuple((row, songs[row]) for row in order)


__all__ = [
    "READ_EVERY",
    "SINGLE_LIMIT",
    "Command",
    "PartlyEmptied",
    "PlaylistChanged",
    "PlaylistDiffers",
    "PlaylistWrites",
    "Row",
    "Rows",
    "SingleSteps",
    "SongsRefused",
    "Wanted",
    "beyond",
    "rows_digest",
    "rows_of",
    "says_no",
    "sent_of",
    "single_steps",
    "song_pages",
    "songs_of",
]
