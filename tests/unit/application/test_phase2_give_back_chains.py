"""Give-backs along long carry chains, in Kodi and JRiver (0.8.64, the T1018v review).

Against the fake Kodi JSON-RPC server and the fake MCWS server on 127.0.0.1, with synthetic
databases. The long chains use the rating policy ``prefer_removed``: each carry sets the kept
copy's rating to the removed copy's, so values repeat along the chain. With every value carried
and nothing edited by hand, the kept copy holds the newest standing carry's rating, or its own.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi, history_of
from tests.fake_mcws import FakeMCWS
from tests.unit.application import test_jriver_removed_copies as jriver
from tests.unit.application import test_kodi_removed_copies as kodi

from beatneat.application import jriver_follow_up
from beatneat.providers import media_server_jriver
from beatneat.providers.media_server_jriver import LAST_PLAYED, PLAYS, RATING

pytestmark = pytest.mark.allow_loopback
COPIES = [("A", "01 - Song.mp3")] + [("A", f"01 - Song ({n}).mp3") for n in range(2, 7)]
C2 = COPIES[1]
REMOVALS = [str(n) * 32 for n in range(1, 7)]
U1, U2, U3, U4 = ("c" * 32, "d" * 32, "e" * 32, "f" * 32)  # restores
LATER = "2026-11-01 09:00:00"
LATEST = "2026-11-20 09:00:00"
Restores = list[tuple[tuple[str, ...], str]]  # (copy, the removal it came back from)
KODI_RATINGS = (8, 6, 8, 9, 6, 7)  # kept 6: 6 -> 8 -> 6 -> 8 -> 9 -> 6 -> 7
JRIVER_RATINGS = (4, 2, 4, 5, 2, 3)  # kept 2: 2 -> 4 -> 2 -> 4 -> 5 -> 2 -> 3


@pytest.fixture
def kodi_fake() -> Iterator[FakeKodi]:
    fake = FakeKodi().start()
    fake.ignores_empty_last_played = True  # Kodi 22 can't clear a last-played time
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
def jriver_fake(
    jriver_verified_fake_build: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[FakeMCWS]:
    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)
    fake = FakeMCWS().start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
def kodi_world(tmp_path: Path, kodi_fake: FakeKodi) -> Iterator[kodi.World]:
    world = kodi._world(tmp_path, [kodi_fake])
    try:
        yield world
    finally:
        world._database.dispose()


@pytest.fixture
def kodi_removed_world(tmp_path: Path, kodi_fake: FakeKodi) -> Iterator[kodi.World]:
    world = kodi._world(tmp_path, [kodi_fake], duplicate_copies_user_data_rating="prefer_removed")
    try:
        yield world
    finally:
        world._database.dispose()


@pytest.fixture
def jriver_world(tmp_path: Path, jriver_fake: FakeMCWS) -> Iterator[jriver.World]:
    world, database = jriver._world(tmp_path, jriver_fake)
    try:
        yield world
    finally:
        database.dispose()


@pytest.fixture
def jriver_removed_world(tmp_path: Path, jriver_fake: FakeMCWS) -> Iterator[jriver.World]:
    world, database = jriver._world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        yield world
    finally:
        database.dispose()


# ---- each removal and each restore under its own receipt ---------------------------------------
def _removed(
    world: Any, removal: str, copies: list[tuple[str, ...]], kept: tuple[str, ...], *, is_kodi: bool
) -> list[tuple[str, str]]:
    changes = []
    for parts in copies:
        path = world.local_path(*parts)
        world.removals[(removal, path)] = {
            "kept_path": world.local_path(*kept),
            "playlist_target": world.local_path(*kept),
            "destination": "managed_recovery",
        }
        server = world.server_path(*parts)
        if is_kodi:
            world.library.disk.pop(server, None)
        else:
            world.fake.disk.discard(server)
        world.exists.discard(path)
        changes.append((path, "deleted"))
    return changes


def _restored(
    world: Any, receipt: str, copies: Restores, *, is_kodi: bool
) -> list[tuple[str, str]]:
    changes = []
    for parts, removal in copies:
        path = world.local_path(*parts)
        world.restores[(receipt, path)] = removal
        world.exists.add(path)
        server = world.server_path(*parts)
        if is_kodi:
            world.library.disk.setdefault(server, {})
        else:
            world.fake.disk.add(server)
        changes.append((path, "created"))
    return changes


def _follow_up(result: dict) -> str:
    return result["follow_ups"][0]["follow_up_id"]


def _kodi_carry(world: kodi.World, removal: str, copies: list[tuple[str, ...]]) -> dict:
    changes = _removed(world, removal, copies, kodi.KEPT, is_kodi=True)
    world.engine.queue({removal: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"
    return sent


def _kodi_restore(world: kodi.World, receipt: str, copies: Restores) -> dict:
    changes = _restored(world, receipt, copies, is_kodi=True)
    world.engine.queue({receipt: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed", sent
    return sent


def _jriver_carry(world: jriver.World, removal: str, copies: list[tuple[str, ...]]) -> dict:
    changes = _removed(world, removal, copies, jriver.FLAC, is_kodi=False)
    world.engine.queue({removal: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"
    return sent


def _jriver_restore(world: jriver.World, receipt: str, copies: Restores) -> dict:
    changes = _restored(world, receipt, copies, is_kodi=False)
    world.engine.queue({receipt: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed", sent
    return sent


def _kodi_kept(world: kodi.World) -> tuple[int, int]:
    song = world.song(*kodi.KEPT)
    return song.userrating, song.playcount


def _jriver_kept(world: jriver.World, kept: int) -> tuple[int, int]:
    entry = world.fake.entries[kept]
    return entry.rating, entry.plays


def _kodi_six(world: kodi.World) -> None:
    world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
    world.exists.add(world.local_path(*kodi.KEPT))
    for index, (parts, rating) in enumerate(zip(COPIES, KODI_RATINGS, strict=True)):
        world.library.add(world.server_path(*parts), userrating=rating, playcount=index + 1)
        _kodi_carry(world, REMOVALS[index], [parts])
    assert _kodi_kept(world) == (7, 23)


def _jriver_six(world: jriver.World) -> int:
    kept = world.fake.add(world.server_path(*jriver.FLAC), rating=2, plays=2)
    for index, (parts, rating) in enumerate(zip(COPIES, JRIVER_RATINGS, strict=True)):
        world.fake.add(world.server_path(*parts), rating=rating, plays=index + 1)
        _jriver_carry(world, REMOVALS[index], [parts])
    assert _jriver_kept(world, kept) == (3, 23)
    return kept


def _back(*numbers: int) -> Restores:
    return [(COPIES[n - 1], REMOVALS[n - 1]) for n in numbers]


# ---- six carries from six removals, values repeating ---------------------------------------------
def test_kodi_six_carries_restored_in_mixed_order(kodi_removed_world: kodi.World) -> None:
    """{3, 5}, then 1, then {6, 2}, then 4: 7, 7, 9 (copy 4's), 6 (its own)."""

    world = kodi_removed_world
    _kodi_six(world)
    _kodi_restore(world, U1, _back(3, 5))
    assert _kodi_kept(world) == (7, 15)
    _kodi_restore(world, U2, _back(1))
    assert _kodi_kept(world) == (7, 14)
    _kodi_restore(world, U3, _back(6, 2))
    assert _kodi_kept(world) == (9, 6)
    _kodi_restore(world, U4, _back(4))
    assert _kodi_kept(world) == (6, 2)


def test_jriver_six_carries_restored_in_mixed_order(jriver_removed_world: jriver.World) -> None:
    world = jriver_removed_world
    kept = _jriver_six(world)
    _jriver_restore(world, U1, _back(3, 5))
    assert _jriver_kept(world, kept) == (3, 15)
    _jriver_restore(world, U2, _back(1))
    assert _jriver_kept(world, kept) == (3, 14)
    _jriver_restore(world, U3, _back(6, 2))
    assert _jriver_kept(world, kept) == (5, 6)
    _jriver_restore(world, U4, _back(4))
    assert _jriver_kept(world, kept) == (2, 2)


def test_kodi_six_carries_restored_together_in_shuffled_order(
    kodi_removed_world: kodi.World,
) -> None:
    world = kodi_removed_world
    _kodi_six(world)
    _kodi_restore(world, U1, _back(2, 5, 1, 6, 3, 4))
    assert _kodi_kept(world) == (6, 2)


def test_jriver_six_carries_restored_together_in_shuffled_order(
    jriver_removed_world: jriver.World,
) -> None:
    world = jriver_removed_world
    kept = _jriver_six(world)
    _jriver_restore(world, U1, _back(2, 5, 1, 6, 3, 4))
    assert _jriver_kept(world, kept) == (2, 2)


# V2: a newer standing carry that left the same value keeps it
def test_kodi_a_newer_standing_carry_that_left_the_same_value_keeps_it(
    kodi_removed_world: kodi.World,
) -> None:
    world = kodi_removed_world
    _kodi_six(world)
    _kodi_restore(world, U1, _back(6))
    assert _kodi_kept(world) == (6, 17)
    _kodi_restore(world, U2, _back(2))
    assert _kodi_kept(world) == (6, 15)


def test_jriver_a_newer_standing_carry_that_left_the_same_value_keeps_it(
    jriver_removed_world: jriver.World,
) -> None:
    world = jriver_removed_world
    kept = _jriver_six(world)
    _jriver_restore(world, U1, _back(6))
    assert _jriver_kept(world, kept) == (2, 17)
    _jriver_restore(world, U2, _back(2))
    assert _jriver_kept(world, kept) == (2, 15)


# ---- when a give-back was sent ------------------------------------------------------------------
def test_kodi_a_give_back_undone_then_given_back_again(kodi_world: kodi.World) -> None:
    world = kodi_world
    kodi._two_copies(world)
    _kodi_carry(world, REMOVALS[0], [kodi.REMOVED])
    first = _kodi_restore(world, U1, [(kodi.REMOVED, REMOVALS[0])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    assert world.engine.undo(_follow_up(first))["status"] == "undone"
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)
    world.library.add(world.server_path(*C2), playcount=3, lastplayed=LATER)
    _kodi_carry(world, REMOVALS[1], [C2])
    assert history_of(world.song(*kodi.KEPT)) == (8, 15, LATER)
    _kodi_restore(world, U2, [(kodi.REMOVED, REMOVALS[0])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 5, LATER)
    _kodi_restore(world, U3, [(C2, REMOVALS[1])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_jriver_a_give_back_undone_then_given_back_again(jriver_world: jriver.World) -> None:
    world = jriver_world
    _, kept = jriver._two_copies(world)
    _jriver_carry(world, REMOVALS[0], [jriver.SONG])
    first = _jriver_restore(world, U1, [(jriver.SONG, REMOVALS[0])])
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    assert world.engine.undo(_follow_up(first))["status"] == "undone"
    assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    world.fake.add(world.server_path(*C2), plays=3, last_played=1_650_000_000)
    _jriver_carry(world, REMOVALS[1], [C2])
    assert (entry.rating, entry.plays, entry.last_played) == (4, 15, 1_650_000_000)
    _jriver_restore(world, U2, [(jriver.SONG, REMOVALS[0])])
    assert (entry.rating, entry.plays, entry.last_played) == (0, 5, 1_650_000_000)
    _jriver_restore(world, U3, [(C2, REMOVALS[1])])
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)


def _kodi_two_removals(world: kodi.World) -> tuple[str, str]:
    """Copy 1 and then copy 2 carry, each from its own removal: their follow-ups."""

    kodi._two_copies(world)
    first = _kodi_carry(world, REMOVALS[0], [kodi.REMOVED])
    world.library.add(world.server_path(*C2), playcount=3, lastplayed=LATER)
    second = _kodi_carry(world, REMOVALS[1], [C2])
    assert history_of(world.song(*kodi.KEPT)) == (8, 15, LATER)
    return _follow_up(first), _follow_up(second)


def test_kodi_a_partly_refused_give_back_then_the_newer_one(kodi_world: kodi.World) -> None:
    world = kodi_world
    _kodi_two_removals(world)
    world.song(*kodi.KEPT).playcount = 1
    _kodi_restore(world, U1, [(kodi.REMOVED, REMOVALS[0])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 1, LATER)
    _kodi_restore(world, U2, [(C2, REMOVALS[1])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 1, kodi.EARLIER)


def test_kodi_a_wholly_refused_give_back_then_the_newer_one(kodi_world: kodi.World) -> None:
    world = kodi_world
    _kodi_two_removals(world)
    song = world.song(*kodi.KEPT)
    song.userrating, song.playcount, song.lastplayed = 4, 1, LATEST
    _kodi_restore(world, U1, [(kodi.REMOVED, REMOVALS[0])])
    _kodi_restore(world, U2, [(C2, REMOVALS[1])])
    assert history_of(world.song(*kodi.KEPT)) == (4, 1, LATEST)
    assert history_of(world.song(*kodi.REMOVED)) == (8, 10, kodi.PLAYED)
    assert history_of(world.song(*C2))[1:] == (3, LATER)


def test_kodi_an_earlier_carry_undo_refused_after_a_later_give_back(
    kodi_world: kodi.World,
) -> None:
    world = kodi_world
    first, _ = _kodi_two_removals(world)
    _kodi_restore(world, U1, [(C2, REMOVALS[1])])
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)
    assert world.engine.undo(first)["status"] == "partial"
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)
    _kodi_restore(world, U2, [(kodi.REMOVED, REMOVALS[0])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_jriver_an_earlier_carry_undone_after_a_later_give_back(
    jriver_world: jriver.World,
) -> None:
    world = jriver_world
    _, kept = jriver._two_copies(world)
    first = _jriver_carry(world, REMOVALS[0], [jriver.SONG])
    world.fake.add(world.server_path(*C2), plays=3, last_played=1_650_000_000)
    _jriver_carry(world, REMOVALS[1], [C2])
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 15, 1_650_000_000)
    _jriver_restore(world, U1, [(C2, REMOVALS[1])])
    assert (entry.rating, entry.plays, entry.last_played) == (4, 12, 1_600_000_000)
    assert world.engine.undo(_follow_up(first))["status"] == "undone"
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    _jriver_restore(world, U2, [(jriver.SONG, REMOVALS[0])])
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)


def test_kodi_a_later_carry_undone_after_an_earlier_give_back(kodi_world: kodi.World) -> None:
    world = kodi_world
    _, second = _kodi_two_removals(world)
    _kodi_restore(world, U1, [(kodi.REMOVED, REMOVALS[0])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 5, LATER)
    assert world.engine.undo(second)["status"] == "partial"
    assert history_of(world.song(*kodi.KEPT)) == (0, 5, LATER)
    _kodi_restore(world, U2, [(C2, REMOVALS[1])])
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


# V1: a field one carry in the chain never read ---------------------------------------------------
def test_jriver_the_walk_never_returns_none_for_an_unread_field() -> None:
    """Copy 1's carry (given back) read no Mood; copy 2's carried Mood "Happy" over an empty one.
    Walking back through copy 1 keeps the value: a carry that didn't read a field didn't change
    it."""

    records = [
        {
            "id": ("first", 1),
            "key": "k",
            "moved": 10,
            "before": {RATING: "0", PLAYS: "2", LAST_PLAYED: "1"},
            "after": {RATING: "4", PLAYS: "12", LAST_PLAYED: "2"},
            "sequence": 10,
            "given": True,
            "given_at": 30,
        },
        {
            "id": ("second", 1),
            "key": "k",
            "moved": 3,
            "before": {RATING: "4", PLAYS: "12", LAST_PLAYED: "2", "Mood": ""},
            "after": {RATING: "4", PLAYS: "15", LAST_PLAYED: "3", "Mood": "Happy"},
            "sequence": 20,
            "given": False,
            "given_at": None,
        },
    ]
    chain = jriver_follow_up._carry_chain(records, "k", ("second", 1), set())
    assert chain.walk("Mood", "") == ""
    second = records[1]
    new, _ = jriver_follow_up._give_back(
        second["before"],
        second["after"],
        dict(second["after"]),
        ["Mood"],
        others=2 + chain.standing_plays,
        walk=chain.walk,
        standing=chain.standing,
        newer=chain.newer,
    )
    assert new["Mood"] == ""


def test_jriver_an_own_field_only_the_newer_carry_gave_goes_back_empty(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    jriver_fake.user_field("Mood Notes")
    world, database = jriver._world(
        tmp_path,
        jriver_fake,
        jriver_history_to_carry="also_own_fields",
        jriver_own_fields="Mood Notes",
    )
    try:
        _, kept = jriver._two_copies(world)
        _jriver_carry(world, REMOVALS[0], [jriver.SONG])
        second = world.fake.add(world.server_path(*C2), plays=3, last_played=1_650_000_000)
        jriver_fake.set_field(second, "Mood Notes", "calm")
        _jriver_carry(world, REMOVALS[1], [C2])
        assert world.fake.entries[kept].tags.get("Mood Notes") == "calm"
        _jriver_restore(world, U1, [(jriver.SONG, REMOVALS[0])])
        _jriver_restore(world, U2, [(C2, REMOVALS[1])])
        entry = world.fake.entries[kept]
        assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
        assert entry.tags.get("Mood Notes", "") == ""
    finally:
        database.dispose()
