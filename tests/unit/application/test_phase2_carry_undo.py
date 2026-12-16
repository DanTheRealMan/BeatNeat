"""Undo of a removed copy's carry while a newer carry onto the same kept copy stands (bus 0140).

Against the fake Kodi JSON-RPC server and the fake MCWS server on 127.0.0.1, with synthetic
databases. Rating policy ``prefer_removed`` and unplayed removed copies: each carry sets the kept
copy's rating to the removed copy's and changes nothing else, so a newer carry can leave the same
value an older one did.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi
from tests.fake_mcws import FakeMCWS
from tests.unit.application import test_jriver_removed_copies as jriver
from tests.unit.application import test_kodi_removed_copies as kodi
from tests.unit.application.test_phase2_give_back_waiting import (
    COPIES,
    REMOVALS,
    U1,
    _removed,
    _restored,
)

from beatneat.providers import media_server_jriver

pytestmark = pytest.mark.allow_loopback
NEWER = "A newer removed copy's carry is still on the kept copy"


@pytest.fixture
def kodi_world(tmp_path: Path) -> Iterator[kodi.World]:
    fake = FakeKodi().start()
    fake.ignores_empty_last_played = True
    world = kodi._world(tmp_path, [fake], duplicate_copies_user_data_rating="prefer_removed")
    try:
        yield world
    finally:
        fake.close()
        world._database.dispose()


@pytest.fixture
def jriver_world(
    tmp_path: Path, jriver_verified_fake_build: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[jriver.World]:
    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)
    fake = FakeMCWS().start()
    world, database = jriver._world(
        tmp_path, fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        yield world
    finally:
        fake.close()
        database.dispose()


def _kodi_carries(
    world: kodi.World,
    copies: list[dict[str, Any]],
    paths: list[tuple[str, ...]] = COPIES,
) -> list[str]:
    """The kept song (rated 6, 2 plays) gets each copy's carry, one removal each: the follow-ups."""

    world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
    world.exists.add(world.local_path(*kodi.KEPT))
    follow_ups = []
    for index, song in enumerate(copies):
        world.library.add(world.server_path(*paths[index]), **song)
        changes = _removed(world, REMOVALS[index], [paths[index]], kodi.KEPT, is_kodi=True)
        world.engine.queue({REMOVALS[index]: (changes, [], False)})
        _, sent = world.send()
        assert sent["status"] == "completed"
        follow_ups.append(sent["follow_ups"][0]["follow_up_id"])
    return follow_ups


def _jriver_carries(world: jriver.World, copies: list[dict[str, Any]]) -> tuple[int, list[str]]:
    """The kept entry (rated 2, 2 plays) gets each copy's carry, one removal each."""

    kept = world.fake.add(world.server_path(*jriver.FLAC), rating=2, plays=2)
    follow_ups = []
    for index, entry in enumerate(copies):
        world.fake.add(world.server_path(*COPIES[index]), **entry)
        changes = _removed(world, REMOVALS[index], [COPIES[index]], jriver.FLAC, is_kodi=False)
        world.engine.queue({REMOVALS[index]: (changes, [])})
        sent = world.engine.send(world.engine.preview()["confirmation_id"])
        assert sent["status"] == "completed"
        follow_ups.append(sent["follow_ups"][0]["follow_up_id"])
    return kept, follow_ups


def _reasons(undone: dict) -> list[str]:
    return [str(item["reason"]) for item in undone.get("left_alone") or ()]


# The finding -------------------------------------------------------------------------------------
def test_kodi_undo_of_an_older_carry_leaves_a_value_a_newer_standing_carry_set(
    kodi_world: kodi.World,
) -> None:
    world = kodi_world
    follow_ups = _kodi_carries(world, [{"userrating": r, "playcount": 0} for r in (8, 9, 8)])
    assert world.song(*kodi.KEPT).userrating == 8  # copy 3's, standing
    undone = world.engine.undo(follow_ups[0])
    assert undone["status"] == "partial"
    assert any(NEWER in reason and "rating" in reason for reason in _reasons(undone))
    assert world.song(*kodi.KEPT).userrating == 8


def test_jriver_undo_of_an_older_carry_leaves_a_value_a_newer_standing_carry_set(
    jriver_world: jriver.World,
) -> None:
    world = jriver_world
    kept, follow_ups = _jriver_carries(world, [{"rating": r, "plays": 0} for r in (4, 5, 4)])
    assert world.fake.entries[kept].rating == 4  # copy 3's, standing
    undone = world.engine.undo(follow_ups[0])
    assert undone["status"] == "partial"
    assert any(NEWER in reason and "rating" in reason for reason in _reasons(undone))
    assert world.fake.entries[kept].rating == 4


# Controls ----------------------------------------------------------------------------------------
def test_kodi_undo_newest_first_then_older_goes_all_the_way_back(kodi_world: kodi.World) -> None:
    world = kodi_world
    follow_ups = _kodi_carries(world, [{"userrating": r, "playcount": 0} for r in (8, 9, 8)])
    for follow_up in reversed(follow_ups):
        assert world.engine.undo(follow_up)["status"] == "undone"
    assert world.song(*kodi.KEPT).userrating == 6


def test_jriver_undo_newest_first_then_older_goes_all_the_way_back(
    jriver_world: jriver.World,
) -> None:
    world = jriver_world
    kept, follow_ups = _jriver_carries(world, [{"rating": r, "plays": 0} for r in (4, 5, 4)])
    for follow_up in reversed(follow_ups):
        assert world.engine.undo(follow_up)["status"] == "undone"
    assert world.fake.entries[kept].rating == 2


def test_kodi_undo_after_the_newer_carry_was_given_back_goes_ahead(kodi_world: kodi.World) -> None:
    """Copy 2 lies in another folder, so the restore's scan of its folder leaves copy 1's old
    song (which Undo of copy 1's carry needs, holding its history) where it is."""

    world = kodi_world
    paths = [COPIES[0], ("B", "01 - Song (2).mp3")]
    follow_ups = _kodi_carries(world, [{"userrating": r, "playcount": 0} for r in (8, 9)], paths)
    changes = _restored(world, U1, [(paths[1], REMOVALS[1])], is_kodi=True)
    world.engine.queue({U1: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"
    assert world.song(*kodi.KEPT).userrating == 8
    assert world.engine.undo(follow_ups[0])["status"] == "undone"
    assert world.song(*kodi.KEPT).userrating == 6


def test_jriver_undo_after_the_newer_carry_was_given_back_goes_ahead(
    jriver_world: jriver.World,
) -> None:
    world = jriver_world
    kept, follow_ups = _jriver_carries(world, [{"rating": r, "plays": 0} for r in (4, 5)])
    changes = _restored(world, U1, [(COPIES[1], REMOVALS[1])], is_kodi=False)
    world.engine.queue({U1: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"
    assert world.fake.entries[kept].rating == 4
    assert world.engine.undo(follow_ups[0])["status"] == "undone"
    assert world.fake.entries[kept].rating == 2


def test_kodi_a_newer_carry_of_another_field_doesn_t_block(kodi_world: kodi.World) -> None:
    """Copy 2 moved only the plays (it has no rating); copy 1 moved only the rating. Copy 2 isn't
    a reason to leave copy 1's line alone; the line is left alone as before only because the
    kept song's plays changed since its carry."""

    world = kodi_world
    follow_ups = _kodi_carries(world, [{"userrating": 8, "playcount": 0}, {"playcount": 3}])
    undone = world.engine.undo(follow_ups[0])
    assert not any(NEWER in reason for reason in _reasons(undone))


def test_jriver_a_newer_carry_of_another_field_doesn_t_block(jriver_world: jriver.World) -> None:
    world = jriver_world
    _kept, follow_ups = _jriver_carries(world, [{"rating": 4, "plays": 0}, {"plays": 3}])
    undone = world.engine.undo(follow_ups[0])
    assert not any(NEWER in reason for reason in _reasons(undone))
