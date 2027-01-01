"""0.9.11: repeats leave, songs are mixed, and two songs of one group never lie closer than
wanted. The lists are made up; the checks compare with the best order there is."""

from __future__ import annotations

import random
import sys
from bisect import bisect_left
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from itertools import combinations, pairwise, permutations
from types import CodeType

import pytest

from beatneat.domain import playlist_arrange
from beatneat.domain.playlist_arrange import (
    ArrangeOptions,
    PictureMark,
    PlaylistArrangement,
    PlaylistSong,
    arrange_playlist,
    fewest_moves,
    playlist_picture,
    playlist_repeats,
    playlist_spacing,
    random_playlist_order,
)


def _songs(groups: str | list[str | None], **more: object) -> list[PlaylistSong]:
    return [PlaylistSong(number, group, **more) for number, group in enumerate(groups, 1)]  # type: ignore[arg-type]


def _list(rng: random.Random, sizes: list[int], *, mixed: bool = True) -> list[str | None]:
    groups: list[str | None] = [
        f"Artist {index}" for index, size in enumerate(sizes) for _song in range(size)
    ]
    if mixed:
        rng.shuffle(groups)
    return groups


def _spread(
    songs: list[PlaylistSong], strength: int = 70, *, pinned: tuple[int, ...] = (), seed: int = 0
) -> PlaylistArrangement:
    options = ArrangeOptions(spread=True, strength=strength, seed=seed)
    return arrange_playlist(songs, options, pinned)


# ---- repeats ------------------------------------------------------------------------------------
def test_a_repeat_leaves_and_the_first_place_or_the_last_or_a_pinned_one_stays() -> None:
    songs = [7, 8, 7, "outside", 7, "outside"]
    assert playlist_repeats(songs) == ((2, 0), (4, 0), (5, 3))
    assert playlist_repeats(songs, keep="last") == ((0, 4), (2, 4), (3, 5))
    assert playlist_repeats(songs, pinned={4}) == ((2, 0), (5, 3))

    playlist = [PlaylistSong(song, "One") for song in songs]
    arranged = arrange_playlist(playlist, ArrangeOptions(remove_repeats=True))
    assert arranged.order == (0, 1, 3) and arranged.moved == 1 and not arranged.unchanged
    assert arranged.wanted is None
    assert arranged.before.songs == 6 and arranged.after.songs == 3
    assert arrange_playlist(playlist, ArrangeOptions()).unchanged


# ---- shuffle ------------------------------------------------------------------------------------
def test_shuffle_draws_the_order_a_saved_rule_draws() -> None:
    numbers = [*range(300, 0, -1)]
    arranged = arrange_playlist(_songs(["x"] * 300), ArrangeOptions(shuffle=True, seed=49))
    assert [place + 1 for place in arranged.order] == list(random_playlist_order(numbers, 49))
    songs = [PlaylistSong(number) for number in numbers]
    other_way = arrange_playlist(songs, ArrangeOptions(shuffle=True, seed=49))
    assert [numbers[place] for place in other_way.order] == [p + 1 for p in arranged.order]


def test_shuffle_mixes_repeats_and_songs_outside_the_library_too() -> None:
    songs = [PlaylistSong(number % 100 or "outside") for number in range(400)]
    options = ArrangeOptions(shuffle=True, seed=3)
    order = arrange_playlist(songs, options).order
    assert sorted(order) == list(range(400))
    assert sum(songs[a].song == songs[b].song for a, b in pairwise(order)) < 15
    # A song that leaves takes only its own place with it.
    fewer = arrange_playlist(songs[:399], options).order
    assert fewer == tuple(place for place in order if place != 399)
    assert arrange_playlist(songs, ArrangeOptions(shuffle=True, seed=4)).order != order


def test_repeats_leave_room_for_the_original_numbers_of_kept_songs() -> None:
    songs = [PlaylistSong(name, name) for name in "AABC"]
    for mix in (False, True):
        options = ArrangeOptions(remove_repeats=True, shuffle=mix, spread=mix)
        assert arrange_playlist(songs, options, {2}).order[2] == 2
    options = ArrangeOptions(remove_repeats=True)
    assert arrange_playlist(songs, options, {2, 3}).order == (0, 3, 2)
    assert arrange_playlist(songs, options, {3}).order == (0, 2, 3)


def test_songs_that_move_count_new_numbers_including_after_removal() -> None:
    songs = [PlaylistSong(c) for c in "ABCDEF"]
    mixed = arrange_playlist(songs, ArrangeOptions(shuffle=True, seed=16))
    assert mixed.moved == sum(i != p for i, p in enumerate(mixed.order)) == 6
    fewer = arrange_playlist([songs[0], *songs], ArrangeOptions(remove_repeats=True))
    assert fewer.moved == 5


def test_shuffle_leaves_pinned_songs_where_they_are() -> None:
    pinned = {0, 7, 19}
    order = arrange_playlist(_songs(["x"] * 20), ArrangeOptions(shuffle=True), pinned).order
    assert all(order[place] == place for place in pinned)
    assert sorted(order) == list(range(20)) and order != tuple(range(20))


# ---- spread -------------------------------------------------------------------------------------
def test_the_largest_possible_distance_is_the_true_one() -> None:
    for text in ("aab", "aabb", "aabbb", "aaabbc", "aabbccd", "aaaabc", "abcabc", "aaabbbc"):
        orders = {playlist_spacing(order).between for order in set(permutations(text))}
        assert playlist_spacing(text).possible == max(b for b in orders if b is not None), text


@pytest.mark.parametrize("strength", [1, 25, 50, 70, 100])
def test_two_songs_of_an_artist_never_lie_closer_than_wanted(strength: int) -> None:
    rng = random.Random(strength)
    for turn in range(300):
        sizes = [1 + int(rng.random() ** 2 * 18) for _ in range(rng.randint(2, 14))]
        groups = _list(rng, sizes, mixed=turn % 3 > 0)
        songs = [
            PlaylistSong(
                number,
                group,
                also=(f"Artist {rng.randrange(20)}",) if rng.random() < 0.2 else (),
                within=f"Album {rng.randrange(3)}" if turn % 2 else None,
            )
            for number, group in enumerate(groups)
        ]
        arranged = _spread(songs, strength, seed=turn)
        assert sorted(arranged.order) == list(range(len(songs)))
        if arranged.wanted is None:
            assert max(sizes) == 1 and arranged.unchanged
            continue
        after = arranged.after
        assert after.between is not None and after.possible is not None
        assert arranged.wanted <= after.between <= after.possible, sizes
        assert after.between >= (arranged.before.between or 0)


def test_a_group_with_more_than_half_of_the_songs_gets_the_shortest_runs() -> None:
    rng = random.Random(8)
    for turn in range(200):
        others = rng.randrange(20)
        most = others + 2 + rng.randrange(40)
        groups = _list(rng, [most, *([1] * (others // 2)), others - others // 2])
        after = _spread(_songs(groups), seed=turn).after
        assert (after.largest_songs, after.possible) == (most, 0)
        assert after.side_by_side == most - others - 1
        assert after.longest_run == -(-most // (others + 1))


def test_pinned_songs_stay_and_the_rest_comes_as_close_to_the_wanted_distance_as_it_can() -> None:
    rng = random.Random(4)
    reached = 0
    for turn in range(200):
        songs = _songs(_list(rng, [9, 8, 7, 6, 5, 4, 3, 3, 2, 2, *([1] * 11)]))
        pinned = (0, 59, rng.randrange(1, 59))
        arranged = _spread(songs, pinned=pinned, seed=turn)
        assert all(arranged.order[place] == place for place in pinned)
        assert sorted(arranged.order) == list(range(60))
        assert arranged.after.side_by_side == 0
        reached += arranged.after.between == arranged.wanted
    assert reached > 150
    # Pins side by side can't be helped; everything else is still apart.
    songs = _songs(["Duo", "Duo", *["Duo"] * 4, *[f"Solo {n}" for n in range(24)]])
    beside = _spread(songs, 100, pinned=(0, 1))
    assert (beside.after.between, beside.after.side_by_side) == (0, 1)
    duo = [place for place, song in enumerate(beside.order) if songs[song].group == "Duo"]
    assert min(b - a for a, b in pairwise(duo[1:])) >= 5


def test_pins_leave_the_runs_of_a_very_large_group_short() -> None:
    songs = _songs(["Big"] * 20 + ["Big" if n % 2 else f"Solo {n}" for n in range(20)])
    for pinned, longest in (((0, 39), 4), ((0, 38), 3), ((20, 22, 39), 5), (range(12), 13)):
        arranged = _spread(songs, pinned=tuple(pinned))
        assert all(arranged.order[place] == place for place in pinned)
        assert sorted(arranged.order) == list(range(40))
        assert arranged.after.longest_run <= longest
        assert arranged.after.side_by_side == 19  # as few as without pins


def test_strength_goes_from_the_present_order_to_the_largest_distance() -> None:
    groups = _list(random.Random(2), [12, 10, 9, 7, 5, 4, *([1] * 20)])
    results = [_spread(_songs(groups), strength) for strength in (0, 10, 50, 100)]
    assert results[0].unchanged and results[0].wanted is None
    assert results[1].after.between == 1 and results[1].moved < results[3].moved
    assert results[3].after.between == results[3].after.possible == 5
    # A list that is already apart isn't pulled together again.
    even = _songs(["a", "b", "c", "d"] * 6)
    assert {_spread(even, strength).after.between for strength in (1, 40, 100)} == {3}


def test_songs_without_an_artist_are_not_a_group() -> None:
    songs = _songs([None, None, None, "a", "a", None])
    spacing = playlist_spacing([song.group for song in songs])
    assert (spacing.songs, spacing.groups, spacing.side_by_side, spacing.longest_run) == (
        6,
        1,
        1,
        2,
    )
    assert _spread(songs, 100).after.between == 4
    assert _spread(_songs([None] * 5), 100).unchanged


def test_an_artists_albums_take_turns_and_a_guest_is_kept_apart_where_possible() -> None:
    songs = [PlaylistSong(n, "Star", within="Old" if n < 6 else "New") for n in range(12)]
    songs += [PlaylistSong(100 + n, f"Solo {n}") for n in range(24)]
    order = _spread(songs, 100).order
    albums = [songs[place].within for place in order if place < 12]
    assert all(one != other for one, other in pairwise(albums))

    beside = {True: 0, False: 0}
    for turn in range(15):
        kinds = random.Random(turn).sample(["guest"] * 10 + ["star"] * 10 + ["other"] * 100, 120)
        for known in beside:
            songs = [
                PlaylistSong(
                    n,
                    "Star" if kind == "star" else f"Solo {n % 13}",
                    also=("Star",) if known and kind == "guest" else (),
                )
                for n, kind in enumerate(kinds)
            ]
            heard = [kinds[place] != "other" for place in _spread(songs).order]
            beside[known] += sum(one and other for one, other in pairwise(heard))
    assert beside[True] * 5 < beside[False]


def test_the_order_is_the_same_on_every_computer() -> None:
    """Written down, so another system, Python or release can't make another order."""

    songs = _songs(["a"] * 5 + ["b"] * 4 + ["c"] * 3)
    options = ArrangeOptions(shuffle=True, spread=True, strength=70, seed=11)
    arranged = arrange_playlist(songs, options)
    assert arranged.order == (8, 9, 1, 5, 10, 0, 7, 3, 11, 4, 6, 2)
    assert (arranged.before.between, arranged.wanted, arranged.after.between) == (0, 1, 1)


def test_ten_thousand_songs() -> None:
    rng = random.Random(1)
    songs = _songs([f"Artist {int(rng.random() ** 2.2 * 1500)}" for _ in range(10_000)])
    options = ArrangeOptions(remove_repeats=True, shuffle=True, spread=True, strength=100)
    arranged = arrange_playlist(songs, options)
    assert sorted(arranged.order) == list(range(10_000))
    assert arranged.after.between == arranged.after.possible
    assert arranged.after.possible is not None and arranged.after.possible > 15


@pytest.mark.parametrize("groups", ["", "a", "ab"])
def test_a_list_with_nothing_to_arrange_stays(groups: str) -> None:
    options = ArrangeOptions(remove_repeats=True, spread=True)
    arranged = arrange_playlist(_songs(groups), options)
    assert arranged.unchanged and arranged.after.between is None
    assert arranged.after.possible is None and arranged.after.largest_songs == bool(groups)


def test_what_can_not_be_asked_for_is_refused() -> None:
    with pytest.raises(ValueError, match="0 to 100"):
        ArrangeOptions(strength=101)
    with pytest.raises(ValueError, match="seed"):
        ArrangeOptions(seed=-1)
    with pytest.raises(ValueError, match="keep in place"):
        arrange_playlist(_songs("ab"), ArrangeOptions(), {2})


# ---- moves and picture --------------------------------------------------------------------------
def test_the_fewest_moves_make_the_new_order() -> None:
    rng = random.Random(6)
    for size in (0, 1, 2, 5, 30, 200):
        before = [*range(size)]
        after = rng.sample(before, size)
        moves = fewest_moves(before, after)
        current = list(before)
        for place, behind in moves:
            current.remove(place)
            current.insert(0 if behind is None else current.index(behind) + 1, place)
        assert current == after
        ends: list[int] = []  # the longest run already in order
        for place in after:
            at = bisect_left(ends, place)
            ends[at : at + 1] = [place]
        assert len(moves) == size - len(ends)
    with pytest.raises(ValueError, match="same places"):
        fewest_moves([1, 2], [1, 3])


def test_the_picture_colours_the_same_groups_before_and_after() -> None:
    songs = [PlaylistSong(n, g) for n, g in zip((1, 2, 1, 3, 4, 5, 6), "aabbbcd", strict=True)]
    arranged = arrange_playlist(songs, ArrangeOptions(remove_repeats=True, spread=True), {6})
    picture = playlist_picture(songs, arranged, {6}, largest=2)
    assert picture.largest == ("b", "a")
    assert picture.now[:4] == (
        PictureMark(1, False, False, False),
        PictureMark(1, True, False, False),
        PictureMark(0, False, True, False),
        PictureMark(0, True, False, False),
    )
    assert picture.now[5:] == (
        PictureMark(-1, False, False, False),
        PictureMark(-1, False, False, True),
    )
    assert len(picture.after) == 6 and picture.after[-1].pinned
    assert not any(mark.follows_own or mark.leaves for mark in picture.after)
    colours = Counter(mark.group for mark in picture.after)
    assert colours == {0: 2, 1: 2, -1: 2}


SEEDS = (*range(60), *(random.Random(5).getrandbits(32) for _ in range(60)))


@pytest.mark.parametrize(
    "groups", ["abcabc", "abcabcabca", "abcdeabcde", "aba", "abab", "aabaa", "aabaabaa", "aaaa"]
)
def test_an_order_that_can_not_get_better_stays_for_every_seed(groups: str) -> None:
    for strength in (1, 40, 70, 100):
        for seed in SEEDS:
            options = ArrangeOptions(spread=True, strength=strength, seed=seed)
            assert arrange_playlist(_songs(groups), options).unchanged, (strength, seed)
    # Shuffle is still free to draw another order.
    mixed = {
        arrange_playlist(_songs(groups), ArrangeOptions(shuffle=True, spread=True, seed=s)).order
        for s in SEEDS
    }
    assert len(mixed) > 1


def test_what_spread_made_stays_at_the_same_or_a_lower_strength() -> None:
    rng = random.Random(6)
    for turn in range(60):
        sizes = [1 + int(rng.random() ** 2 * 15) for _ in range(rng.randint(2, 12))]
        songs = _songs(_list(rng, sizes))
        again = [songs[place] for place in _spread(songs, 70, seed=turn).order]
        for seed in rng.sample(SEEDS, 12):
            assert _spread(again, 70, seed=seed).unchanged, sizes
            assert _spread(again, 30, seed=seed).unchanged, sizes


def test_pinned_songs_that_stand_close_do_not_count_against_the_rest() -> None:
    # The two pinned ones can't be helped, and everything else has the wanted distance.
    good = _songs(["Duo", "Duo", *(["A", "B", "C", "Duo"] * 4)])
    for seed in SEEDS:
        assert _spread(good, 100, pinned=(0, 1), seed=seed).unchanged
    # Here the others can still get further apart.
    near = _songs(["Duo", "Duo", "A", "Duo", "B", "Duo", *(f"Solo {n}" for n in range(20))])
    for seed in SEEDS:
        after = _spread(near, 100, pinned=(0, 1), seed=seed)
        duo = [place for place, song in enumerate(after.order) if near[song].group == "Duo"]
        assert duo[:2] == [0, 1] and min(b - a for a, b in pairwise(duo[1:])) > 2


def test_pins_never_make_an_order_worse_than_it_was() -> None:
    rng = random.Random(7)
    stayed = 0
    for turn in range(400):
        songs = _songs(_list(rng, [rng.randint(1, 6) for _ in range(rng.randint(2, 6))]))
        pinned = rng.sample(range(len(songs)), rng.randint(1, len(songs)))
        arranged = _spread(songs, 100, pinned=tuple(pinned), seed=turn)
        assert all(arranged.order[place] == place for place in pinned)
        now, after = arranged.before, arranged.after
        assert (after.between or 0) >= (now.between or 0)
        if after.between == now.between:
            assert after.side_by_side <= now.side_by_side
        stayed += arranged.unchanged
    assert 0 < stayed < 400


# ---- the best order around pins ------------------------------------------------------------------
def _groups(songs: list[PlaylistSong], arranged: PlaylistArrangement) -> list[str | None]:
    return [songs[place].group for place in arranged.order]


def _gap(groups: list[str | None], pinned: Collection[int]) -> int:
    """The songs between the closest two of a group, but not between two pinned ones."""

    last: dict[str, int] = {}
    gap = len(groups)
    for place, group in enumerate(groups):
        if group is None:
            continue
        before = last.get(group)
        if before is not None and not (place in pinned and before in pinned):
            gap = min(gap, place - before - 1)
        last[group] = place
    return gap


def _beside(groups: list[str | None]) -> int:
    return sum(one is not None and one == other for one, other in pairwise(groups))


def _around(good: list[str | None], pinned: list[int], rng: random.Random) -> list[str | None]:
    """A list whose pinned songs stand as in ``good``, so that order is possible."""

    rest = [group for place, group in enumerate(good) if place not in pinned]
    rng.shuffle(rest)
    return [group if place in pinned else rest.pop() for place, group in enumerate(good)]


def test_an_order_that_fits_the_pins_is_found() -> None:
    assert _spread(_songs("CAACBB"), 100, pinned=(4,)).after.between == 2
    rng = random.Random(126)
    for size in range(3, 13):
        good: list[str | None] = [f"Artist {number}" for number in range(size)] * 2
        for turn in range(60):
            pinned = sorted(rng.sample(range(size * 2), rng.randint(1, size + 1)))
            songs = _songs(_around(good, pinned, rng))
            arranged = _spread(songs, 100, pinned=tuple(pinned), seed=turn)
            assert all(arranged.order[place] == place for place in pinned)
            assert arranged.after.between == size - 1, (_groups(songs, arranged), pinned)


def test_more_strength_never_reaches_less_around_pins() -> None:
    songs = _songs("AABBCCDDEEFFGGHHII")
    for strength, reached in ((70, 6), (100, 8)):
        for seed in range(1000, 1040):
            after = _spread(songs, strength, pinned=(7, 9, 11, 13, 17), seed=seed).after
            assert after.between == reached
    rng = random.Random(2602)
    total = [0] * 11
    for turn in range(150):
        size = rng.randint(6, 30)
        groups = [str(rng.randrange(rng.randint(3, size - 1))) for _ in range(size)]
        pinned = tuple(rng.sample(range(size), rng.randint(1, size // 3)))
        if len(set(groups)) == size:
            continue
        most = 0
        for step in range(11):
            arranged = _spread(_songs(groups), step * 10, pinned=pinned, seed=turn)
            gap = _gap(_groups(_songs(groups), arranged), pinned)
            wanted = min(gap, arranged.wanted or 0)
            assert wanted >= most, (groups, pinned, step)
            most = wanted
            total[step] += gap
    assert total == sorted(total)


def test_one_exchange_never_parts_what_is_left_side_by_side() -> None:
    rng = random.Random(77)
    left = 0
    for turn in range(400):
        size, kinds = rng.randint(4, 24), rng.randint(2, 9)
        power = rng.choice((1, 2, 4))  # up to lists with one very large group
        songs = _songs([str(int(rng.random() ** power * kinds)) for _ in range(size)])
        pinned = set(rng.sample(range(size), rng.randint(1, max(1, size // 3))))
        arranged = _spread(songs, rng.choice((30, 70, 100)), pinned=tuple(pinned), seed=turn)
        if arranged.wanted is None:
            continue
        groups = _groups(songs, arranged)
        gap, beside = _gap(groups, pinned), _beside(groups)
        left += beside > 0
        for one, other in combinations([p for p in range(size) if p not in pinned], 2):
            tried = list(groups)
            tried[one], tried[other] = tried[other], tried[one]
            assert _beside(tried) >= beside, (groups, pinned, one, other)
            assert min(_gap(tried, pinned), arranged.wanted) <= gap, (groups, pinned, one, other)
    assert left > 50


def test_a_very_large_group_has_the_fewest_neighbours_around_pins() -> None:
    rng = random.Random(73)
    for size in (5, 10, 20):
        good: list[str | None] = [*("AAB" * (size - 1) + "AB" * (size + 1) + "A")]
        for turn in range(40):
            pinned = sorted(rng.sample(range(size * 5), rng.randint(1, size * 3)))
            arranged = _spread(
                _songs(_around(good, pinned, rng)), 100, pinned=tuple(pinned), seed=turn
            )
            assert arranged.after.side_by_side == size - 1

    def runs(groups: Sequence[str | None]) -> tuple[int, int]:
        spacing = playlist_spacing(groups)
        return spacing.side_by_side, spacing.longest_run

    longer = 0
    for turn in range(150):  # every other place for the few songs of others
        size = rng.randint(5, 10)
        others = rng.randint(1, (size - 1) // 2)
        groups = [*(f"Solo {number}" for number in range(others)), *["Big"] * (size - others)]
        rng.shuffle(groups)
        pinned = rng.sample(range(size), rng.randint(1, size // 2))
        arranged = _spread(_songs(groups), 100, pinned=tuple(pinned), seed=turn)
        free = [place for place in range(size) if place not in pinned]
        solo = sum(groups[place] != "Big" for place in free)
        best = min(
            runs(
                [
                    "Big"
                    if (groups[p] == "Big" if p in pinned else p not in taken)
                    else f"Solo {p}"
                    for p in range(size)
                ]
            )
            for taken in combinations(free, solo)
        )
        found = runs(_groups(_songs(groups), arranged))
        assert found[0] == best[0] and found[1] <= best[1] + 1
        longer += found[1] > best[1]
    assert longer < 5
    # The runs are even too, and not only as short as the pinned ones.
    songs = _songs(["Big"] * 32 + [f"Solo {number}" for number in range(6)])
    order = _groups(songs, _spread(songs, 100, pinned=tuple(range(15, 23))))
    lengths = [len(run) for run in "".join("." if g == "Big" else "|" for g in order).split("|")]
    assert sorted(lengths)[-1] >= 8 and max(sorted(lengths)[:-1]) <= 5


# ---- guests --------------------------------------------------------------------------------------
def _heard_again(songs: Sequence[PlaylistSong]) -> int:
    """How often a song follows another with the same guest, or a guest their own song."""

    return sum(
        not {one.group, *one.also}.isdisjoint({other.group, *other.also})
        for one, other in pairwise(songs)
    )


def test_spread_finds_room_around_locks() -> None:
    pins = (1, 3, 9, 11, 13)
    songs = _songs(list("ACAEDAABECEBCDEA"))
    arranged = _spread(songs, 100, pinned=pins, seed=16)
    assert arranged.after.between == 2
    assert all(arranged.order[i] == i for i in pins)


def test_spread_can_stop_the_extra_search_without_using_a_partial_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pins = (1, 3, 9, 11, 13)
    songs = _songs("ACAEDAABECEBCDEA")
    times = iter([0, 0.001, 0.002, 0.003])
    monkeypatch.setattr(playlist_arrange, "monotonic", lambda: next(times, 0.051))
    arranged = _spread(songs, 100, pinned=pins, seed=16)
    assert sorted(arranged.order) == list(range(len(songs)))
    assert arranged.after.between == 1 and all(arranged.order[p] == p for p in pins)


def test_spread_can_separate_guests_even_when_one_exchange_does_not_help() -> None:
    songs = [PlaylistSong(c, c, ("Guest",) if c in "ABD" else ()) for c in "ABCDE"]
    arranged = _spread(songs, 100, seed=16)
    assert _heard_again([songs[p] for p in arranged.order]) == 0


def test_a_guest_is_not_heard_twice_in_a_row_where_one_exchange_helps() -> None:
    for groups, between in (("ABCDA", 3), ("ABCDE", None)):
        songs = [PlaylistSong(n, g, also=("X",) if n < 2 else ()) for n, g in enumerate(groups)]
        arranged = _spread(songs, 100)
        assert _heard_again([songs[place] for place in arranged.order]) == 0
        assert arranged.after.between == between and arranged.moved == 2
        kept = _spread(songs, 100, pinned=(0, 1))
        assert kept.unchanged  # nothing may part two pinned ones
    rng = random.Random(5)
    for turn in range(60):
        size, kinds = rng.randint(8, 40), rng.randint(3, 20)
        songs = [
            PlaylistSong(
                number,
                str(rng.randrange(kinds)),
                also=(str(rng.randrange(kinds)),) if rng.random() < 0.3 else (),
            )
            for number in range(size)
        ]
        arranged = _spread(songs, 100, seed=turn)
        # The songs of the artists themselves are as far apart as without guests.
        assert arranged.after.between == arranged.after.possible
        order = [songs[place] for place in arranged.order]
        again = _heard_again(order)
        for one, other in combinations(range(size), 2):
            tried = list(order)
            tried[one], tried[other] = tried[other], tried[one]
            if playlist_spacing([song.group for song in tried]).between == arranged.after.between:
                assert _heard_again(tried) >= again, (turn, one, other)


def test_a_guest_never_brings_a_very_large_group_together() -> None:
    rng = random.Random(9)
    for turn in range(120):
        others = rng.randint(2, 15)
        big = others + rng.randint(2, 20)
        songs = [
            PlaylistSong(
                number, group, also=(rng.choice(["Big", "Guest"]),) if rng.random() < 0.4 else ()
            )
            for number, group in enumerate(["Big"] * big + [f"Solo {n % 4}" for n in range(others)])
        ]
        rng.shuffle(songs)
        after = _spread(songs, 100, seed=turn).after
        assert after.side_by_side == big - others - 1
        assert after.longest_run == -(-big // (others + 1))


# ---- cost ----------------------------------------------------------------------------------------
def _shape(kind: str, size: int) -> list[str | None]:
    rng = random.Random(601)
    if kind == "singles and pairs":
        half = size // 2
        return [f"Solo {n}" for n in range(half)] + [f"Duo {n // 2}" for n in range(half)]
    if kind in {"half", "majority"}:
        big = size // 2 if kind == "half" else size * 3 // 5
        return ["Big"] * big + [f"Solo {n}" for n in range(size - big)]
    return [f"Artist {rng.randrange(size // 20)}" for _ in range(size)]


@pytest.mark.parametrize("pins", [0, 5])
@pytest.mark.parametrize(
    "kind", ["many artists", "guests", "singles and pairs", "half", "majority"]
)
def test_the_work_grows_about_like_the_list(
    monkeypatch: pytest.MonkeyPatch, kind: str, pins: int
) -> None:
    """Counted and not timed: the lines of the module that run, and the numbers it adds up."""

    counted = [0]

    def adding(numbers: Iterable[int], start: int = 0) -> int:
        listed = list(numbers)
        counted[0] += len(listed)
        return sum(listed, start)

    monkeypatch.setattr(playlist_arrange, "sum", adding, raising=False)
    watch = sys.monitoring
    tool = next(number for number in range(5, -1, -1) if watch.get_tool(number) is None)

    def line(code: CodeType, _line: int) -> object:
        if code.co_filename != playlist_arrange.__file__:
            return watch.DISABLE
        counted[0] += 1
        return None

    def work(size: int) -> int:
        songs = _songs(_shape(kind, size))
        if kind == "guests":  # every fourth song has one of the same few guests
            songs = [
                PlaylistSong(n, song.group, also=(f"Artist {n % 8}",) if n % 4 == 1 else ())
                for n, song in enumerate(songs)
            ]
        pinned = tuple(range(0, size, max(1, size // pins))) if pins else ()
        counted[0] = 0
        arranged = _spread(songs, 100, pinned=pinned)
        assert sorted(arranged.order) == list(range(size))
        return counted[0]

    watch.use_tool_id(tool, "steps of a playlist order")
    try:
        watch.register_callback(tool, watch.events.LINE, line)
        watch.set_events(tool, watch.events.LINE)
        small, large = 0 if pins else work(500), work(4000)
    finally:
        watch.set_events(tool, 0)
        watch.free_tool_id(tool)
    if pins:
        # Exchanges of songs around pins may look at so many places and no more.
        assert large < 12_000_000
    else:
        # Eight times the songs: 8 times the work, or 11 times with n log n.
        assert large < 11 * small
