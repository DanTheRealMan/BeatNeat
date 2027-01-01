"""Arrange one playlist: repeats leave, songs are mixed, and artists (or albums, genres) spread.

0.9.11. Pure values, no I/O: the Plex writer, the playlist files, the page and the automation
operations share it. A playlist is a list of *places*, counted from 0, and every answer names
places of the list as it was read. So a song a person wants twice stays two entries.

The steps always run in this order, each on what the one before left:

1. **Repeats leave.** A song's first place stays (or its last one). A pinned place never leaves.
2. **Shuffle.** The order :func:`random_playlist_order` draws from the seed, so a song that comes
   or goes later leaves the order of all others.
3. **Spread.** Two songs of one group lie at least ``wanted`` places apart. The largest distance
   every group can keep is ``(songs - groups of the largest size) // (largest size - 1)``. The
   strength goes from the present order (0) to that distance (100). An order that has the wanted
   distance already stays as it is, whatever the seed.

A pinned song keeps its original number if it still exists. Pins can make the wanted distance
impossible. Then the best order found is used, and ``after`` says what it really reaches. It
can miss the very best one, but no exchange of two songs parts the closest ones further (in a
list of thousands only so many places are looked at). Guests come last: a song moves away from
another with the same guest where the groups stay as far apart.
The search follows a fixed order and work limit. If time runs out the earlier order stands.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from collections import Counter, defaultdict
from collections.abc import Collection, Hashable, Iterable, Sequence
from dataclasses import dataclass
from hashlib import blake2b
from heapq import heapify, heappop, heappush, heapreplace
from itertools import accumulate, pairwise, product
from math import fsum, inf
from time import monotonic
from typing import Final, Literal, NamedTuple

DEFAULT_STRENGTH: Final = 70
# How many songs with a guest who was just heard are passed over for one place, and how many
# groups are compared when none is free. Both only choose between equally allowed songs.
_LOOK: Final = 8
# How far a song may leave its even place, in steps of its group: without it, artists of the same
# size would follow each other in the same round again and again.
_WOBBLE: Final = 0.7
_NEVER: Final = 1 << 58
# How many groups are compared for a place where none is free.
_FORCED: Final = 8
# With pins: how many songs are placed at most to find the largest distance, and how many places
# are looked at to exchange songs.
_FILLS: Final = 40_000
_LOOKS: Final = 200_000
# A group that may go: when it would like to, its number and the level of its next song.
type _Entry = tuple[float, int, int]
_NOBODY: Final[_Entry] = (inf, -1, 0)


# ---- the drawn order ---------------------------------------------------------------------------
def random_playlist_order(track_ids: Iterable[int], seed: int) -> tuple[int, ...]:
    """The order a saved seed draws, on every computer and in every release.

    0.9.9: each song has a place of its own, from the seed and its Library number, which stays
    with the file through a rename, a move, new tags and another scan. So a new song slips in, a
    song that leaves is taken out, and all others keep their order."""

    drawn = blake2b(seed.to_bytes(8, "big"), digest_size=8)
    places: list[tuple[bytes, int]] = []
    for track_id in track_ids:
        place = drawn.copy()
        place.update(track_id.to_bytes(8, "big"))
        places.append((place.digest(), track_id))
    places.sort()
    return tuple([track_id for _place, track_id in places])


def order_stays(before: Iterable[Hashable], after: Iterable[Hashable]) -> bool:
    """Whether the songs in both lists follow each other as they did."""

    before, after = tuple(before), tuple(after)
    staying = set(before) & set(after)
    return [song for song in before if song in staying] == [
        song for song in after if song in staying
    ]


def _draws(songs: Sequence[int | str], seed: int, use: bytes) -> list[bytes]:
    """What the seed draws for each place, by its song and which of the song's places it is.

    The first place of a Library number draws what :func:`random_playlist_order` does. A song
    outside the Library is named by a text, which draws from another series."""

    start = seed.to_bytes(8, "big")
    numbers = blake2b(start, digest_size=8, person=use)
    texts = blake2b(start, digest_size=8, person=use + b"text")
    heard: Counter[int | str] = Counter()
    drawn: list[bytes] = []
    for song in songs:
        place = (texts if isinstance(song, str) else numbers).copy()
        place.update(song.encode("utf-8", "surrogatepass") if isinstance(song, str) else b"")
        if not isinstance(song, str):
            place.update(song.to_bytes(8, "big"))
        if heard[song]:
            place.update(b"\0again" + heard[song].to_bytes(8, "big"))
        heard[song] += 1
        drawn.append(place.digest())
    return drawn


# ---- a playlist and its answers ----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlaylistSong:
    """One place of a playlist, with what arranging needs to know about its song.

    ``song`` is the song itself: its Library number, or a text for a song BeatNeat's Library
    doesn't hold. Two places with the same one are a repeat. ``group`` is what is spread (the
    artist, album, genre, decade or mood; None: unknown, never pushed apart). ``also`` names
    other groups of the song, such as a guest artist: kept apart where that costs nothing.
    ``within`` alternates inside a group: an artist's albums take turns."""

    song: int | str
    group: str | None = None
    also: tuple[str, ...] = ()
    within: str | None = None


@dataclass(frozen=True, slots=True)
class ArrangeOptions:
    """The page's three switches. ``strength`` is Spread's slider, in percent."""

    remove_repeats: bool = False
    keep: Literal["first", "last"] = "first"
    shuffle: bool = False
    spread: bool = False
    strength: int = DEFAULT_STRENGTH
    seed: int = 0

    def __post_init__(self) -> None:
        if not 0 <= self.strength <= 100:
            raise ValueError("The strength of Spread goes from 0 to 100 percent.")
        if not 0 <= self.seed < 1 << 63:
            raise ValueError("The seed of an order is a whole number below 2^63.")


@dataclass(frozen=True, slots=True)
class PlaylistSpacing:
    """How the groups lie in one order. ``between`` counts the songs between the two closest of
    one group (0: side by side; None: every group is there only once), ``possible`` the most
    every group could keep in this list without pins. ``side_by_side`` songs follow one of their
    own group."""

    songs: int
    groups: int
    between: int | None
    possible: int | None
    closest: str | None
    side_by_side: int
    longest_run: int
    largest: str | None
    largest_songs: int


@dataclass(frozen=True, slots=True)
class PlaylistArrangement:
    """``order``: the places of the present list, in their new order. ``leaves``: (the place
    that leaves, the place of the same song that stays). ``moved``: how many remaining songs get
    another number. ``wanted``: the songs Spread wanted between two of a group
    (None: Spread was off, or no group has two songs)."""

    order: tuple[int, ...]
    leaves: tuple[tuple[int, int], ...]
    moved: int
    wanted: int | None
    before: PlaylistSpacing
    after: PlaylistSpacing

    @property
    def unchanged(self) -> bool:
        return not self.leaves and not self.moved


class PictureMark(NamedTuple):
    """One place of the picture: its group among the largest ones (-1: another or unknown),
    whether it follows a song of its own group, leaves, or is kept in place."""

    group: int
    follows_own: bool
    leaves: bool
    pinned: bool


@dataclass(frozen=True, slots=True)
class PlaylistPicture:
    """The lists before and after, one mark per place. ``largest`` names the coloured groups:
    the same ones in both lists and with every switch, so a colour never changes its meaning."""

    largest: tuple[str, ...]
    now: tuple[PictureMark, ...]
    after: tuple[PictureMark, ...]


# ---- one call for the page and the operations --------------------------------------------------
def arrange_playlist(
    songs: Sequence[PlaylistSong], options: ArrangeOptions, pinned: Collection[int] = ()
) -> PlaylistArrangement:
    """The new order of ``songs``. ``pinned``: places whose songs keep their place."""

    pins = frozenset(pinned)
    if any(not 0 <= place < len(songs) for place in pins):
        raise ValueError("A song to keep in place is not in the playlist.")
    leaves = (
        playlist_repeats([song.song for song in songs], keep=options.keep, pinned=pins)
        if options.remove_repeats
        else ()
    )
    gone = {place for place, _stays in leaves}
    staying = [place for place in range(len(songs)) if place not in gone]
    order = staying
    if gone and pins:
        # Reserve all numbers that still exist. The others, including locks
        # beyond the new end, fill the gaps in their original order.
        free = iter(place for place in staying if place not in pins or place >= len(staying))
        order = [i if i in pins else next(free) for i in range(len(staying))]
    if options.shuffle:
        order = _shuffled(order, songs, options.seed, pins)
    wanted = None
    if options.spread:
        order, distance = _spread(order, songs, options.strength, options.seed, pins)
        wanted = None if distance is None else distance - 1
    return PlaylistArrangement(
        tuple(order),
        leaves,
        sum(number != place for number, place in enumerate(order)),
        wanted,
        playlist_spacing([song.group for song in songs]),
        playlist_spacing([songs[place].group for place in order]),
    )


def playlist_picture(
    songs: Sequence[PlaylistSong],
    arrangement: PlaylistArrangement,
    pinned: Collection[int] = (),
    *,
    largest: int = 3,
) -> PlaylistPicture:
    """The marks of the line before and after, with the ``largest`` groups to colour."""

    sizes = Counter(song.group for song in songs if song.group is not None)
    names = tuple(sorted(sizes, key=lambda name: (-sizes[name], name))[:largest])
    colour = {name: index for index, name in enumerate(names)}
    gone = {place for place, _stays in arrangement.leaves}

    def marks(order: Iterable[int]) -> tuple[PictureMark, ...]:
        row: list[PictureMark] = []
        previous: str | None = None
        for place in order:
            group = songs[place].group
            row.append(
                PictureMark(
                    -1 if group is None else colour.get(group, -1),
                    group is not None and group == previous,
                    place in gone,
                    place in pinned,
                )
            )
            previous = group
        return tuple(row)

    return PlaylistPicture(names, marks(range(len(songs))), marks(arrangement.order))


# ---- the numbers -------------------------------------------------------------------------------
def playlist_spacing(groups: Sequence[str | None]) -> PlaylistSpacing:
    """Read one order. A song without a group counts as a song only."""

    last: dict[str, int] = {}
    sizes: Counter[str] = Counter()
    distance: int | None = None
    closest: str | None = None
    beside = run = longest = 0
    previous: str | None = None
    for place, group in enumerate(groups):
        run = run + 1 if group is not None and group == previous else 1
        longest = max(longest, run)
        beside += run > 1
        previous = group
        if group is None:
            continue
        sizes[group] += 1
        if group in last and (distance is None or place - last[group] < distance):
            distance, closest = place - last[group], group
        last[group] = place
    largest = min(sizes, key=lambda name: (-sizes[name], name), default=None)
    possible = _largest_distance(len(groups), sizes.values())
    return PlaylistSpacing(
        songs=len(groups),
        groups=len(sizes),
        between=None if distance is None else distance - 1,
        possible=None if possible is None else possible - 1,
        closest=closest,
        side_by_side=beside,
        longest_run=longest,
        largest=largest,
        largest_songs=0 if largest is None else sizes[largest],
    )


def _largest_distance(songs: int, sizes: Iterable[int]) -> int | None:
    """The largest distance every group can keep at once (None: no group has two songs).

    A group of m songs at distance d needs (m - 1) * d + 1 places. All c groups of the largest
    size m need c places at the end of that, so (m - 1) * d + c <= n."""

    counted = Counter(sizes)
    most = max(counted, default=0)
    return None if most < 2 else (songs - counted[most]) // (most - 1)


def fewest_moves(before: Sequence[int], after: Sequence[int]) -> tuple[tuple[int, int | None], ...]:
    """The shortest list of moves from ``before`` to ``after`` (the same places, each once).

    Each move is (a place, the place it goes behind; None: to the start). They work one after
    the other in this order. The places in the longest run that is in order already stay."""

    index = {place: position for position, place in enumerate(before)}
    if len(index) != len(before) or len(before) != len(after) or set(after) != set(index):
        raise ValueError("Moves need the same places before and after.")
    ends: list[int] = []  # the position that ends the best run of each length
    held: list[int] = []  # and where that place stands in ``after``
    earlier: list[int | None] = []
    for position, place in enumerate(after):
        length = bisect_left(ends, index[place])
        earlier.append(held[length - 1] if length else None)
        if length == len(ends):
            ends.append(index[place])
            held.append(position)
        else:
            ends[length], held[length] = index[place], position
    stay: set[int] = set()
    step = held[-1] if held else None
    while step is not None:
        stay.add(step)
        step = earlier[step]
    return tuple(
        (place, after[position - 1] if position else None)
        for position, place in enumerate(after)
        if position not in stay
    )


# ---- repeats and shuffle -----------------------------------------------------------------------
def playlist_repeats(
    songs: Sequence[Hashable],
    *,
    keep: Literal["first", "last"] = "first",
    pinned: Collection[int] = (),
) -> tuple[tuple[int, int], ...]:
    """The places that leave, each with the place of the same song that stays."""

    places: dict[Hashable, list[int]] = defaultdict(list)
    for place, song in enumerate(songs):
        places[song].append(place)
    leaves: list[tuple[int, int]] = []
    for same in places.values():
        stays = same[0 if keep == "first" else -1]
        leaves += [(place, stays) for place in same if place != stays and place not in pinned]
    return tuple(sorted(leaves))


def _shuffled(
    order: Sequence[int], songs: Sequence[PlaylistSong], seed: int, pins: Collection[int]
) -> list[int]:
    drawn = _draws([songs[place].song for place in order], seed, b"")
    mixed = iter(
        [place for _draw, place in sorted(zip(drawn, order, strict=True)) if place not in pins]
    )
    return [place if place in pins else next(mixed) for place in order]


# ---- spread ------------------------------------------------------------------------------------
def _spread(
    order: Sequence[int],
    songs: Sequence[PlaylistSong],
    strength: int,
    seed: int,
    pins: Collection[int],
) -> tuple[list[int], int | None]:
    """``order`` with its groups apart, and the distance that was wanted."""

    row = [songs[place] for place in order]
    if not strength:
        return list(order), None
    fixed = frozenset(position for position, place in enumerate(order) if place in pins)
    draws = _draws([song.song for song in row], seed, b"spread")
    wobble = [int.from_bytes(draw, "big") / 2**64 - 0.5 for draw in draws]
    apart, wanted = _apart(row, strength, wobble, fixed)
    guests = any(song.also for song in row)
    short = len(row) <= 60
    deadline = monotonic() + 0.045
    if short and fixed and wanted and wanted > 1:
        missed, _ = _nearness(row, apart, wanted, fixed)
        for distance in range(wanted, wanted - missed, -1):
            if monotonic() >= deadline:
                break
            found = _exact_order(row, apart, fixed, distance, deadline, guests=False)
            if found:
                apart = found
                break
    if guests:
        _Swaps(row, apart, fixed).part_guests(wanted)
        if short and any(
            set(row[a].also).intersection((row[b].group, *row[b].also))
            or row[a].group in row[b].also
            for a, b in pairwise(apart)
        ):
            size = len(row)
            closest = size - _nearness(row, apart, size, fixed)[0]
            if closest >= 2:
                apart = _exact_order(row, apart, fixed, closest, deadline, guests=True) or apart
    return [order[position] for position in apart], wanted


def _exact_order(
    row: Sequence[PlaylistSong],
    order: list[int],
    fixed: Collection[int],
    distance: int,
    deadline: float,
    *,
    guests: bool,
) -> list[int] | None:
    """Try the free places from left to right. Equivalent songs take their previous turn.

    Each group has a set of allowed places (one bit per place). Remove neighbours of
    pins up front and of each assignment while searching. A branch dies as soon as
    a group can't fit even by itself. Never use a partial answer.
    """
    size = len(row)
    free = [p for p in range(size) if p not in fixed]
    if not free or monotonic() >= deadline:
        return None
    groups = Counter(song.group for song in row)
    names = [frozenset(filter(None, (s.group, *s.also))) if guests else frozenset() for s in row]
    # Single appearances don't constrain the lead distance.
    lead = [s.group if groups[s.group] > 1 else None for s in row]
    buckets: dict[tuple[str | None, frozenset[str]], list[int]] = defaultdict(list)
    for p in free:
        song = order[p]
        buckets[lead[song], names[song]].append(song)
    queues = list(buckets.values())
    allowed = [sum(1 << p for p in free)] * len(queues)
    placed = order.copy()

    def exclude(slots: list[int], pos: int, song: int) -> None:
        near = ((1 << (pos + distance)) - 1) ^ ((1 << max(0, pos - distance + 1)) - 1)
        for i, (group, heard) in enumerate(buckets):
            if group is not None and group == lead[song]:
                slots[i] &= ~near
            elif guests and not heard.isdisjoint(names[song]):
                slots[i] &= ~(7 << pos >> 1)

    for p in fixed:
        exclude(allowed, p, p)
    left = list(map(len, queues))
    budget = 1500

    def fill(step: int, slots: list[int]) -> bool:
        nonlocal budget
        if step == len(free):
            return True
        pos = free[step]
        choices = []
        for i, count in enumerate(left):
            if not count:
                continue
            room = slots[i] >> pos
            group = lead[queues[i][0]]
            span = (count - 1) * (distance if group else 1)
            slack = room.bit_length() - span - 1
            if slack < 0 or room.bit_count() < count:
                return False
            if room & 1:
                choices.append((slack, -count, i))
        for _, _, i in sorted(choices):
            budget -= 1
            if budget < 0 or monotonic() >= deadline:
                return False
            placed[pos] = queues[i][-left[i]]
            left[i] -= 1
            after = slots.copy()
            exclude(after, pos, placed[pos])
            if fill(step + 1, after):
                return True
            left[i] += 1
        return False

    return placed if fill(0, allowed) else None


def _wanted(strength: int, possible: int) -> int:
    """The distance a strength stands for. A little spread already keeps two of a group from
    standing side by side, where it can."""

    return max(min(2, possible), 1 + (strength * (possible - 1) + 50) // 100)


def _apart(
    row: Sequence[PlaylistSong], strength: int, wobble: Sequence[float], fixed: Collection[int]
) -> tuple[list[int], int | None]:
    """The positions of ``row`` in their new order (the ``fixed`` ones stay where they are) and
    the distance that was wanted (None: no group has two songs, so nothing moves)."""

    now = playlist_spacing([song.group for song in row])
    present = list(range(len(row)))
    if now.between is None or now.possible is None:
        return present, None
    possible = now.possible + 1
    if possible == 1 and not fixed:
        # One group holds more than half: some of its songs stand together in every order.
        others = now.songs - now.largest_songs
        shortest = -(-now.largest_songs // (others + 1))
        if (now.side_by_side, now.longest_run) == (now.largest_songs - others - 1, shortest):
            return present, 1
        return _Line(row, strength, wobble, fixed).shortest_runs(), 1
    # No strength brings songs closer than they are.
    wanted = max(_wanted(strength, possible), now.between + 1)
    near = max(2, wanted)
    if not _nearness(row, present, near, fixed)[1]:
        return present, wanted
    line = _Line(row, strength, wobble, fixed)
    if not fixed:
        return line.fill(wanted, strength), wanted  # always reaches it (see _Line.fill)
    order = _around_pins(line, wanted, possible)

    def rank(order: Sequence[int]) -> tuple[int, int, int]:
        run = playlist_spacing([row[position].group for position in order]).longest_run
        return (*_nearness(row, order, near, fixed), run)

    return order if rank(order) < rank(present) else present, wanted


def _around_pins(line: _Line, wanted: int, possible: int) -> list[int]:
    """The best order found with pins, which can make the wanted distance impossible.

    The distances the slider can want are tried from ``wanted`` down until one is reached, each
    with the least strength that wants it. So more strength tries all that less strength does.
    Exchanges of two songs part what a try leaves too close."""

    row, fixed = line.row, line.fixed
    if (big := line.crowded()) is not None:
        order = line.runs_around(big)
        _Swaps(row, order, fixed).part(max(2, wanted))
        return order
    # The largest distance that isn't ruled out by counting.
    low, high = 1, wanted
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if line.may_reach(middle) else (low, middle - 1)
    least = {_wanted(part, possible): part for part in range(100, 0, -1)}
    less = [(rung, part) for rung, part in least.items() if 2 <= rung <= low]
    tries = [(max(low, 2), line.strength), *sorted(less, reverse=True)]
    if len(tries) > (most := max(4, _FILLS // len(row))):
        tries = [tries[step] for step in (0, 1, 2, 4, 8, 16, 32, 64) if step < len(tries)][:most]
    best: tuple[int, int] | None = None
    order = []
    looks = _LOOKS
    for (distance, strength), from_the_end in product(tries, (False, True)):
        swaps = _Swaps(row, line.fill(distance, strength, from_the_end=from_the_end), fixed, looks)
        looks = swaps.part(wanted)
        rank = _nearness(row, swaps.order, wanted, fixed)
        if best is None or rank < best:
            best, order = rank, swaps.order
        if rank[0] <= wanted - distance:
            break  # reached
    return order


def _nearness(
    row: Sequence[PlaylistSong], order: Iterable[int], wanted: int, fixed: Collection[int]
) -> tuple[int, int]:
    """How near an order leaves songs of one group (less is better): how much the closest two
    miss of the ``wanted`` distance, and how many pairs miss it. Two pinned songs don't count,
    because nothing can part them."""

    last: dict[str, tuple[int, bool]] = {}
    closest, near = wanted, 0
    for place, position in enumerate(order):
        group = row[position].group
        if group is None:
            continue
        pinned = position in fixed
        before, kept = last.get(group, (-wanted, False))
        if place - before < wanted and not (pinned and kept):
            closest, near = min(closest, place - before), near + 1
        last[group] = place, pinned
    return wanted - closest, near


class _Swaps:
    """An order in which two songs that aren't pinned change places where that helps."""

    def __init__(
        self,
        row: Sequence[PlaylistSong],
        order: list[int],
        fixed: Collection[int],
        looks: int = _LOOKS,
    ) -> None:
        self.row, self.order, self.fixed = row, order, fixed
        self.free = [place for place in range(len(order)) if place not in fixed]
        self.group = [row[position].group for position in order]
        self.places: dict[str, list[int]] = {}
        for place, group in enumerate(self.group):
            if group is not None:
                self.places.setdefault(group, []).append(place)
        self.looks = looks  # how many places may still be looked at

    def _near(self, group: str | None, place: int, distance: int, without: int = -1) -> int:
        """How many songs of the group stand nearer than ``distance`` to a place."""

        if group is None:
            return 0
        places = self.places[group]
        found = bisect_left(places, place + distance) - bisect_right(places, place - distance)
        return found - (place - distance < without < place + distance)

    def _exchange(self, one: int, other: int) -> None:
        order, group = self.order, self.group
        for old, new in ((one, other), (other, one)):
            if (name := group[old]) is not None:
                places = self.places[name]
                del places[bisect_left(places, old)]
                insort(places, new)
        order[one], order[other] = order[other], order[one]
        group[one], group[other] = group[other], group[one]

    def _nearest_first(self, place: int) -> Iterable[int]:
        """The other free places, the nearest ones first."""

        free = self.free
        right = bisect_left(free, place)
        left = right - 1
        while left >= 0 or right < len(free):
            if right >= len(free) or (left >= 0 and place - free[left] <= free[right] - place):
                yield free[left]
                left -= 1
            else:
                if free[right] != place:
                    yield free[right]
                right += 1

    def part(self, wanted: int) -> int:
        """Part the songs of a group that stand nearer than ``wanted``, the closest pairs first,
        until no exchange helps. The answer: how many places may still be looked at."""

        distance = 0
        while self.looks > 0:
            pairs = [
                (other - one, one, other)
                for places in self.places.values()
                for one, other in pairwise(places)
                if distance <= other - one < wanted
                and not (one in self.fixed and other in self.fixed)
            ]
            if not pairs:
                break
            self.looks -= len(pairs)
            distance = min(pairs)[0]
            closest = sorted((one, other) for apart, one, other in pairs if apart == distance)
            if not any([self._part(one, other, distance) for one, other in closest]):
                distance += 1  # these can't be helped
        return self.looks

    def _part(self, one: int, other: int, closest: int) -> bool:
        group = self.group[one]
        if group is None or self.group[other] != group:
            return False  # another exchange parted them
        for place in (one, other):
            if place in self.fixed:
                continue
            crowd = self._near(group, place, closest + 1, place)
            for there in self._nearest_first(place):
                self.looks -= 1
                if self.looks < 0:
                    return False
                name = self.group[there]
                if name == group:
                    continue
                gain = crowd + self._near(name, there, closest + 1, there)
                gain -= self._near(group, there, closest + 1, place)
                if gain <= 0:
                    continue
                gain -= self._near(name, place, closest + 1, there)
                if gain > 0 and not (
                    self._near(group, there, closest, place)
                    or self._near(name, place, closest, there)
                ):
                    self._exchange(place, there)
                    return True
        return False

    def part_guests(self, wanted: int | None) -> None:
        """Part two songs in a row with the same guest, or a guest and their own song, where the
        groups stay as far apart as they are."""

        closest = len(self.row) - _nearness(self.row, self.order, len(self.row), self.fixed)[0]
        near = max(2, wanted or 0, closest)
        longest = playlist_spacing(self.group).longest_run
        # Who is heard at each place, with nobody before the first and after the last one.
        songs = [self.row[position] for position in self.order]
        heard = [frozenset(filter(None, (song.group, *song.also))) for song in songs]
        heard = [frozenset(), *heard, frozenset()]

        def meets(names: Collection[str], place: int, without: int) -> int:
            """How many neighbours of a place share somebody with these."""

            before, after = heard[place].isdisjoint(names), heard[place + 2].isdisjoint(names)
            return (not before and place - 1 != without) + (not after and place + 1 != without)

        def parted(place: int) -> bool:
            names = heard[place + 1]
            now = meets(names, place, -1)
            for there in self._nearest_first(place):
                self.looks -= 1
                if self.looks < 0:
                    return False
                if (moved := meets(names, there, place)) >= now:
                    continue
                others = heard[there + 1]
                beside = abs(place - there) == 1 and not names.isdisjoint(others)
                before = now + meets(others, there, place)
                if moved + meets(others, place, there) + beside >= before:
                    continue
                if self._comes_closer(place, there, closest, near, longest):
                    continue
                self._exchange(place, there)
                heard[place + 1], heard[there + 1] = others, names
                return True
            return False

        again = True
        while again and self.looks > 0:
            again = False
            for one, other in pairwise(range(len(self.order))):
                shared = heard[one + 1] & heard[other + 1]
                if shared and (len(shared) > 1 or self.group[one] != self.group[other]):
                    again |= any(p not in self.fixed and parted(p) for p in (other, one))

    def _comes_closer(self, one: int, other: int, closest: int, wanted: int, longest: int) -> bool:
        """Whether an exchange brings songs of one group nearer than they were, or makes a run
        of them longer than the ``longest``."""

        a, b = self.group[one], self.group[other]
        if a == b:
            return False
        if self._near(a, other, closest, one) or self._near(b, one, closest, other):
            return True
        now = self._near(a, one, wanted, one) + self._near(b, other, wanted, other)
        if self._near(a, other, wanted, one) + self._near(b, one, wanted, other) > now:
            return True
        return closest == 1 and max(self._run(a, other, one), self._run(b, one, other)) > longest

    def _run(self, group: str | None, place: int, without: int) -> int:
        """How many of the group would stand in a row with one more of them at a place."""

        songs = 1
        for step in (-1, 1):
            at = place + step
            while 0 <= at < len(self.group) and at != without and self.group[at] == group:
                songs, at = songs + 1, at + step
        return songs if group is not None else 1


class _Line:
    """The songs of one list, by group, with the places each of them would like to have."""

    def __init__(
        self,
        row: Sequence[PlaylistSong],
        strength: int,
        wobble: Sequence[float],
        fixed: Collection[int],
    ) -> None:
        self.row, self.strength, self.wobble, self.fixed = row, strength, wobble, fixed
        number: dict[object, int] = {}
        # A song without a group is a group of its own, so it is never pushed apart.
        self.group = [
            number.setdefault((song.group,) if song.group is not None else position, len(number))
            for position, song in enumerate(row)
        ]
        members: list[list[int]] = [[] for _ in number]
        for position, index in enumerate(self.group):
            members[index].append(position)
        # The groups a song is heard as: its own and its guests' (some have no song here).
        self.heard_as = [
            (index, *(number.setdefault((name,), len(number)) for name in song.also))
            for song, index in zip(row, self.group, strict=True)
        ]
        self.names = len(number)
        self.pins = [[p for p in places if p in fixed] for places in members]
        self.songs = [[p for p in places if p not in fixed] for places in members]
        self.turns = [self._by_turns(places) for places in self.songs]
        self.sides = self._sides()

    def _by_turns(self, places: list[int]) -> list[int]:
        """The group's songs in the order they take its places: an artist's albums alternate."""

        inside = [PlaylistSong(p, self.row[p].within) for p in places]
        if len({song.group for song in inside}) < 2:
            return places
        wobble = [self.wobble[p] for p in places]
        return [places[position] for position in _apart(inside, self.strength, wobble, ())[0]]

    def _wishes(self, places: list[int], pins: list[int], strength: int) -> list[float]:
        """Where the group's songs would like to stand: between their present places and even
        steps through the whole list, begun where the group's present rhythm fits best. Around
        its pinned songs the steps are even from one to the next."""

        count = len(places)
        if not count:
            return []
        step = len(self.row) / (count + len(pins))
        if pins:
            even = self._even_around(pins, count)
        else:
            start = fsum(place / step - turn for turn, place in enumerate(places)) / count
            if not 0 <= start < 1:
                start = fsum(places) / count / len(self.row)
            even = [(start + turn) * step for turn in range(count)]
        part = strength / 100
        due: list[float] = []
        for place, there in zip(places, even, strict=True):
            loose = _WOBBLE * self.wobble[place] * step if count + len(pins) > 1 else 0.0
            wish = (1 - part) * place + part * (there + loose)
            due.append(max(wish, due[-1] + 1e-6) if due else wish)
        return due

    def _even_around(self, pins: list[int], count: int) -> list[float]:
        """Even places for ``count`` songs around the group's pinned ones: each song goes where
        the steps stay longest. An end of the list needs half a step."""

        ends = [-0.5, *pins, len(self.row) - 0.5]
        gaps = [(start, end) for start, end in pairwise(ends)]
        steps = [0.5, *([1.0] * (len(gaps) - 2)), 0.5]  # the steps of a gap without a song
        inside = [0] * len(gaps)
        longest = [
            (-(end - start) / (steps[gap] + 1), gap) for gap, (start, end) in enumerate(gaps)
        ]
        heapify(longest)
        for _song in range(count):
            gap = longest[0][1]
            inside[gap] += 1
            start, end = gaps[gap]
            heapreplace(longest, (-(end - start) / (steps[gap] + inside[gap] + 1), gap))
        even: list[float] = []
        for gap, ((start, end), songs) in enumerate(zip(gaps, inside, strict=True)):
            step = (end - start) / (steps[gap] + songs)
            first = start + (step / 2 if gap == 0 else step)
            even += [first + turn * step for turn in range(songs)]
        return even

    # Two songs stand as far from each other when the list is read from its end. So what needs
    # only the way to the end is worked out in both directions.
    def _sides(self) -> tuple[_Side, _Side]:
        size = len(self.row)
        back = range(size - 1, -1, -1)
        return (
            _Side(range(size), self.fixed, self.pins, self.turns, self),
            _Side(
                back,
                frozenset(back[place] for place in self.fixed),
                [[back[place] for place in reversed(pins)] for pins in self.pins],
                [turns[::-1] for turns in self.turns],
                self,
            ),
        )

    def fill(self, distance: int, strength: int, *, from_the_end: bool = False) -> list[int]:
        """Fill the list from the front (or the end) with two songs of a group ``distance``
        places apart.

        Each place takes the group that is free and has waited longest. One rule keeps the end
        of the list possible: every song has a latest place, from which the rest of its group
        still fits behind it. When as many songs must stand by a place as there are places left
        until there (it is *tight*), only one of them may go next. So without pins a group is
        always free. With pins it can happen that none is: then the one heard longest ago goes."""

        due = [
            self._wishes(places, pins, strength)
            for places, pins in zip(self.songs, self.pins, strict=True)
        ]
        if from_the_end:
            due = [[len(self.row) - 1 - wish for wish in reversed(wishes)] for wishes in due]
        order = _Fill(self.sides[from_the_end], due, distance).run()
        return order[::-1] if from_the_end else order

    def may_reach(self, distance: int) -> bool:
        """Whether nothing speaks against this distance when each group is looked at alone and
        the songs are counted that must stand by a place. It can still be impossible."""

        return all(side.has_room(distance) for side in self.sides)

    # One group with more songs than places apart -----------------------------------------------
    def crowded(self) -> int | None:
        """The largest group whose songs can't all be parted, pins and all (None: there is none)."""

        side = self.sides[0]
        crowded = [index for index, latest in enumerate(side.latest(2)) if latest and latest[0] < 0]
        return max(
            crowded,
            key=lambda index: len(self.pins[index]) + len(self.turns[index]),
            default=None,
        )

    def shortest_runs(self) -> list[int]:
        """One group holds more than half of the list, so some of its songs stand together: the
        others part them into runs whose lengths differ by one song at most."""

        big = max(range(len(self.turns)), key=lambda index: len(self.turns[index]))
        others = [p for p in range(len(self.row)) if self.group[p] != big]
        rest, wobble = [self.row[p] for p in others], [self.wobble[p] for p in others]
        others = [others[position] for position in _apart(rest, self.strength, wobble, ())[0]]
        mine = self.turns[big]
        order: list[int] = []
        used = 0
        for run in range(len(others) + 1):
            until = (run + 1) * len(mine) // (len(others) + 1)
            order += mine[used:until] + others[run : run + 1]
            used = until
        return order

    def runs_around(self, big: int) -> list[int]:
        """The same with pins: as few songs of the group as possible follow one of their own,
        and then the longest run is short. The others take turns in the places they get."""

        size = len(self.row)
        kept = [
            None if place not in self.fixed else self.group[place] == big for place in range(size)
        ]
        free = [p for p in range(size) if p not in self.fixed and self.group[p] != big]
        parting = _partings(kept, len(free))
        songs = iter(free)
        others = [
            place if kept[place] is False else next(songs)
            for place in range(size)
            if kept[place] is False or place in parting
        ]
        rest, wobble = [self.row[p] for p in others], [self.wobble[p] for p in others]
        still = frozenset(turn for turn, p in enumerate(others) if p in self.fixed)
        apart = _apart(rest, self.strength, wobble, still)[0]
        mine, theirs = iter(self.turns[big]), iter([others[turn] for turn in apart])
        return [
            next(theirs)
            if kept[place] is False or place in parting
            else (place if kept[place] else next(mine))
            for place in range(size)
        ]


def _partings(kept: Sequence[bool | None], count: int) -> set[int]:
    """The ``count`` free places (None) that part a large group best. The others get them, and
    the group the rest. ``kept``: the pinned places, True for the group's own songs.

    A place between two songs of the group parts a run, one beside another song only shortens
    it, and one at an end or a wall of others parts nothing. So the first kind goes first."""

    size = len(kept)
    inner = [
        kept[p] is None and 0 < p < size - 1 and False not in (kept[p - 1], kept[p + 1])
        for p in range(size)
    ]
    chains: list[tuple[int, int]] = []  # free places in a row, with the pinned songs beside them
    start = None
    for p in range(size + 1):
        if p < size and kept[p] is None:
            start = p if start is None else start
        elif start is not None:
            first = start - (start > 0 and kept[start - 1] is True)
            chains.append((first, p if p < size and kept[p] is True else p - 1))
            start = None
    every = {p for first, last in chains for p in range(first + 1, last, 2)}
    if count > len(every):
        # Each place that is left shortens a run by its last song: the longest runs first.
        length, runs = 0, [0] * (size + 1)
        for p in range(size - 1, -1, -1):
            length = 0 if kept[p] is False or p in every else length + 1
            runs[p] = length
        for p in range(1, size):
            runs[p] = max(runs[p], runs[p - 1]) if runs[p] else 0
        more = [
            last - 1 if kept[last - 1] is None else last
            for first, last in chains
            if (last - first) % 2 and last - 1 not in every
        ]
        more.sort(key=lambda p: -runs[p])
        spare = [p for p in range(size) if kept[p] is None and p not in every and p not in more]
        return every | set((more + spare)[: count - len(every)])
    before = _inner_before(inner)

    def shortest(longest: int) -> tuple[set[int], bool]:
        """The fewest inner places that leave no run longer than this, and whether they do:
        pinned songs that stand together can be more."""

        found: set[int] = set()
        first, holds = 0, True
        for p in range(size):
            if kept[p] is False:
                first = p + 1
            elif p - first >= longest:
                if before[p] > first:
                    found.add(before[p])
                    first = before[p] + 1
                holds &= p - first < longest
        return found, holds

    def smallest(*, strict: bool) -> int:
        low, high = 1, size
        while low < high:
            middle = (low + high) // 2
            found, holds = shortest(middle)
            fits = len(found) <= count and (holds or not strict)
            low, high = (low, middle) if fits else (middle + 1, high)
        return low

    longest = smallest(strict=True)
    usual = smallest(strict=False)
    return _evenly(kept, inner, shortest(longest)[0], count, longest, usual)


def _inner_before(inner: Sequence[bool]) -> list[int]:
    """The last inner place up to each place (-1: none)."""

    before: list[int] = []
    for p, here in enumerate(inner):
        before.append(p if here else before[-1] if before else -1)
    return before


def _evenly(
    kept: Sequence[bool | None],
    inner: Sequence[bool],
    fewest: Collection[int],
    count: int,
    longest: int,
    usual: int,
) -> set[int]:
    """``count`` inner places that part the runs as evenly as they can. ``fewest``: as many as it
    takes to leave none longer than ``longest``. Pinned songs can make that much longer than the
    ``usual`` run."""

    size = len(kept)
    before = _inner_before(inner)
    after = [size - 1 - p for p in reversed(_inner_before(inner[::-1]))]
    songs = [0]  # how many up to each place, without those that no place can part
    wall = -1
    for p in range(size):
        wall = p if kept[p] is False else wall
        songs.append(songs[-1] + (p - max(before[p], wall) <= usual))
    parts: list[tuple[int, int, list[int]]] = []  # start, end, and the latest places when packed
    walls = [-1, *(p for p in range(size) if kept[p] is False), size]
    for wall, end in pairwise(walls):
        packed, p = list[int](), before[end - 1] if end else -1
        while p > wall:
            packed.append(p)
            p = before[p - 2] if p > 1 else -1
        if packed:
            parts.append((wall + 1, end, packed[::-1]))
    inside = [sum(p in fewest for p in range(start, end)) for start, end, _packed in parts]

    def run(part: int) -> float:
        start, end, _packed = parts[part]
        return -(songs[end] - songs[start] - inside[part]) / (inside[part] + 1)

    waiting = [
        (run(part), part) for part in range(len(parts)) if inside[part] < len(parts[part][2])
    ]
    heapify(waiting)
    for _song in range(count - len(fewest)):
        part = heappop(waiting)[1]
        inside[part] += 1
        if inside[part] < len(parts[part][2]):
            heappush(waiting, (run(part), part))
    chosen: set[int] = set()
    for (start, end, packed), places in zip(parts, inside, strict=True):
        # The earliest place of each, so that those behind it still leave no longer run.
        earliest, p = list[int](), end
        for _place in range(places):
            near = after[max(start + 1, p - 1 - longest)]
            p = near if near < p - 1 else before[p - 2] if p > start + 2 else start + 1
            earliest.append(p)
        previous = start - 1
        for left in range(places, 0, -1):
            low, high = max(earliest[left - 1], previous + 2), packed[-left]
            wish = previous + 1 + (songs[end] - songs[previous + 1] - left) // (left + 1)
            high = max(min(high, previous + 1 + longest), min(after[previous + 2], high))
            wish = min(max(wish, low), high)
            fits = [p for p in (before[wish], after[wish]) if previous + 2 <= p <= high]
            previous = min(fits, key=lambda p: abs(p - wish)) if fits else packed[-left]
            chosen.add(previous)
    return chosen


class _Side:
    """A line read from one of its ends: a place counts from there. ``songs`` names the present
    position of a pinned song by its place."""

    def __init__(
        self,
        songs: Sequence[int],
        fixed: Collection[int],
        pins: Sequence[Sequence[int]],
        turns: Sequence[Sequence[int]],
        line: _Line,
    ) -> None:
        self.size, self.songs, self.fixed = len(songs), songs, fixed
        self.pins, self.turns, self.line = pins, turns, line
        self.free: list[int] = []  # the last free place up to each place (-1: none)
        for place in range(self.size):
            before = self.free[-1] if self.free else -1
            self.free.append(before if place in fixed else place)
        # How many free places there are up to each place.
        self.room = list(accumulate(place not in fixed for place in range(self.size)))

    def latest(self, distance: int) -> list[list[int]]:
        """The latest place of each song that a group still has to place, so that it and those
        after it stand ``distance`` apart and as far from the pinned ones (-1: there is none)."""

        free, common = self.free, list[int]()
        place = self.size - 1
        for _song in range(max(map(len, self.turns), default=0)):
            common.append(free[place] if place >= 0 else -1)
            place = common[-1] - distance
        common.reverse()
        found: list[list[int]] = []
        for turns, pins in zip(self.turns, self.pins, strict=True):
            if not pins or not turns:
                found.append(common[len(common) - len(turns) :])
                continue
            own, place, ahead = list[int](), self.size - 1, len(pins) - 1
            for _song in turns:
                place = free[place] if place >= 0 else -1
                while ahead >= 0 and pins[ahead] > place - distance:
                    if pins[ahead] < place + distance:
                        place = pins[ahead] - distance
                        place = free[place] if place >= 0 else -1
                    ahead -= 1
                own.append(place)
                place -= distance
            found.append(own[::-1])
        return found

    def has_room(self, distance: int) -> bool:
        """Whether all songs that must stand by a place find one until there."""

        must = [0] * self.size
        for latest in self.latest(distance):
            if latest and latest[0] < 0:
                return False
            for place in latest:
                must[place] += 1
        return all(songs <= room for songs, room in zip(accumulate(must), self.room, strict=True))


class _Fill:
    """One pass over the list (see :meth:`_Line.fill`). ``due``: when each song would like to
    stand, for every group."""

    def __init__(self, side: _Side, due: Sequence[Sequence[float]], distance: int) -> None:
        self.side, self.due, self.distance = side, due, distance
        latest = side.latest(distance)
        places = sorted({place for own in latest for place in own}, reverse=True)
        number = {place: level for level, place in enumerate(places)}
        # Songs with the same latest place share a level; level 0 is the end of the list.
        self.level = [[number[place] for place in own] for own in latest]
        waiting = [0] * len(places)
        for own in self.level:
            for level in own:
                waiting[level] += 1
        self.room = _Room([side.room[p] if p >= 0 else 0 for p in places], waiting)
        self.taken = [0] * len(latest)
        self.last = [-distance] * len(latest)  # where the group last stood
        self.heard = [-distance - 2] * side.line.names  # and was heard, as a guest too
        self.ahead = [list(reversed(pins)) for pins in side.pins]  # the next one last
        self.ready = _Waiting(len(places))
        self.resting: list[tuple[int, int]] = []  # (when it is free again, group)
        for index in range(len(latest)):
            self._wait(index)

    def run(self) -> list[int]:
        side, order = self.side, list[int]()
        for now in range(side.size):
            if now in side.fixed:
                song = side.songs[now]
                index = side.line.group[song]
            else:
                while self.resting and self.resting[0][0] <= now:
                    self._wait(heappop(self.resting)[1])
                chosen = self._free_group(now, self.room.tight())
                if chosen is None:
                    chosen = self._free_group(now, 0)
                index = self._oldest_group(now) if chosen is None else chosen
                song = side.turns[index][self.taken[index]]
                self.room.take(self.level[index][self.taken[index]])
                self.taken[index] += 1
                heappush(self.resting, (now + self.distance, index))
            self.last[index] = now
            for name in side.line.heard_as[song]:
                self.heard[name] = now
            order.append(song)
        return order

    def _wait(self, index: int) -> None:
        taken = self.taken[index]
        if taken < len(self.due[index]):
            self.ready.add((self.due[index][taken], index, self.level[index][taken]))

    def _pins_ahead(self, index: int, now: int) -> list[int]:
        """The group's pinned places after ``now``, the next one last."""

        ahead = self.ahead[index]
        while ahead and ahead[-1] <= now:
            ahead.pop()
        return ahead

    def _free_at(self, index: int, now: int) -> int:
        """The first place from ``now`` on that is far enough from the group's last song and
        from its pinned songs further on."""

        at = max(now, self.last[index] + self.distance)
        for pin in reversed(self._pins_ahead(index, now)):
            if pin >= at + self.distance:
                break
            at = pin + self.distance
        return at

    def _free_group(self, now: int, tight: int) -> int | None:
        """The group that has waited longest, or one soon after it whose guests weren't just
        heard. Its next song is of the ``tight`` level or a nearer one."""

        gap = max(2, self.distance // 2)  # two songs with the same guest stand half as far apart
        aside: list[_Entry] = []
        best, cost, passed = None, 0.0, 0
        while (entry := self.ready.first(tight)) is not _NOBODY:
            due, index, _level = entry
            if best is not None and (due >= cost or passed >= _LOOK):
                break
            self.ready.take(entry)
            if (at := self._free_at(index, now)) > now:
                heappush(self.resting, (at, index))
                continue
            aside.append(entry)
            song = self.side.turns[index][self.taken[index]]
            names = self.side.line.heard_as[song]
            close = max(gap - now + max([self.heard[name] for name in names]), 0)
            price = due + self.distance * close
            passed += close > 0
            if best is None or price < cost:
                best, cost = index, price
        for entry in aside:
            if entry[1] != best:
                self.ready.add(entry)
        return best

    def _oldest_group(self, now: int) -> int:
        """No group is free: the one that stands furthest from its own songs here goes."""

        def apart(entry: tuple[int, int]) -> int:
            ahead = self._pins_ahead(entry[1], now)
            behind = now - self.last[entry[1]]
            return min(behind, ahead[-1] - now) if ahead else behind

        looked: list[tuple[int, int]] = []
        while self.resting and len(looked) < _FORCED:
            entry = heappop(self.resting)
            if self.taken[entry[1]] < len(self.due[entry[1]]):
                looked.append(entry)
        chosen = max(looked, key=apart)
        for entry in looked:
            if entry is not chosen:
                heappush(self.resting, entry)
        return chosen[1]


class _Waiting:
    """The groups that may go now, by the level of their next song. A tree over the levels finds
    the one that has waited longest from any level on in log(levels)."""

    def __init__(self, levels: int) -> None:
        self.levels: list[list[_Entry]] = [[] for _ in range(levels)]
        self.width = 1
        while self.width < levels:
            self.width *= 2
        self.tree = [_NOBODY] * (2 * self.width)

    def add(self, entry: _Entry) -> None:
        waiting = self.levels[entry[2]]
        heappush(waiting, entry)
        if waiting[0] is entry:
            self._tell(entry[2])

    def take(self, entry: _Entry) -> None:
        heappop(self.levels[entry[2]])
        self._tell(entry[2])

    def _tell(self, level: int) -> None:
        tree, node = self.tree, self.width + level
        tree[node] = self.levels[level][0] if self.levels[level] else _NOBODY
        while node := node // 2:
            tree[node] = min(tree[2 * node], tree[2 * node + 1])

    def first(self, level: int) -> _Entry:
        """The one that has waited longest from this level on."""

        if not level:
            return self.tree[1]
        node = self.width + level
        found = self.tree[node]
        while node > 1:
            if not node % 2:
                found = min(found, self.tree[node + 1])
            node //= 2
        return found


class _Room:
    """For each latest place: the free places left until there, less the songs that must stand by
    then. Level 0 is the end of the list, higher levels are nearer.

    A place filled takes one from every level, and a song gives one back to its own level and
    those nearer to the end. A tree over the steps between levels finds the highest full level
    in log(levels)."""

    def __init__(self, room: Sequence[int], waiting: list[int]) -> None:
        self.waiting, self.last = waiting, len(waiting) - 1
        self.width = 1
        while self.width < len(waiting):
            self.width *= 2
        slack, must = [0] * len(waiting), 0
        for level in range(len(waiting) - 1, 0, -1):
            must += waiting[level]
            slack[level] = room[level] - must
        self.step = [0] * (2 * self.width)
        self.low = [_NEVER] * (2 * self.width)
        for level in range(1, len(waiting)):
            node = self.width + level
            self.step[node] = self.low[node] = slack[level] - slack[level - 1]
        for node in range(self.width - 1, 0, -1):
            self._join(node)

    def _join(self, node: int) -> None:
        left, right = 2 * node, 2 * node + 1
        self.step[node] = self.step[left] + self.step[right]
        self.low[node] = min(self.low[left], self.step[left] + self.low[right])

    def _from(self, level: int, change: int) -> None:
        """Add ``change`` to this level and all above it."""

        if level >= len(self.waiting):
            return
        node = self.width + level
        self.step[node] += change
        self.low[node] += change
        while node := node // 2:
            self._join(node)

    def take(self, level: int) -> None:
        """A song of this level stands now."""

        self._from(level + 1, -1)
        self.waiting[level] -= 1
        while self.last and not self.waiting[self.last]:
            self._from(self.last, _NEVER)  # nobody must stand by then any more
            self.last -= 1

    def tight(self) -> int:
        """The highest level without room (0: every level has some)."""

        if self.low[1] > 0:
            return 0
        node, before = 1, 0
        while node < self.width:
            node *= 2
            if before + self.step[node] + self.low[node + 1] <= 0:
                before += self.step[node]
                node += 1
        return node - self.width


__all__ = [
    "DEFAULT_STRENGTH",
    "ArrangeOptions",
    "PictureMark",
    "PlaylistArrangement",
    "PlaylistPicture",
    "PlaylistSong",
    "PlaylistSpacing",
    "arrange_playlist",
    "fewest_moves",
    "order_stays",
    "playlist_picture",
    "playlist_repeats",
    "playlist_spacing",
    "random_playlist_order",
]
