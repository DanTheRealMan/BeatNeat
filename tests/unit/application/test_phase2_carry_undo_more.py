"""Carry Undo next to newer carries, its cost, and the taken-back headlines (bus 0141, T1018y).

Against the fake Kodi JSON-RPC server and the fake MCWS server on 127.0.0.1, with synthetic
databases. ``T1018Y_PERF=1`` also runs the Undo timings at the end (slow).
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi, history_of
from tests.fake_mcws import FakeMCWS
from tests.unit.application import test_jriver_removed_copies as jriver
from tests.unit.application import test_kodi_removed_copies as kodi

from beatneat.application import jriver_follow_up, kodi_follow_up
from beatneat.providers import media_server_jriver

pytestmark = pytest.mark.allow_loopback
COPIES = [("A", "01 - Song.mp3")] + [("A", f"01 - Song ({n}).mp3") for n in range(2, 7)]
C2, C3 = COPIES[1], COPIES[2]
OTHER_KEPT = ("B", "02 - Other.flac")
OTHER_COPY = ("B", "02 - Other.mp3")
REMOVALS = [str(n) * 32 for n in range(1, 7)]
U1, U2 = ("c" * 32, "d" * 32)  # restores
NEWER = "A newer removed copy's carry is still on the kept copy"
STAYS = "so this carry stays until Duplicates restores the copy"
Restores = list[tuple[tuple[str, ...], str]]  # (copy, the removal it came back from)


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


def _removed(
    world: Any, removal: str, pairs: list[tuple[tuple[str, ...], tuple[str, ...]]], *, is_kodi: bool
) -> list[tuple[str, str]]:
    """``pairs``: (removed copy, kept copy)."""

    changes = []
    for parts, kept in pairs:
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


def _jriver_carry(world: jriver.World, removal: str, pairs: list[Any]) -> str:
    changes = _removed(world, removal, pairs, is_kodi=False)
    world.engine.queue({removal: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed", sent
    return _follow_up(sent)


def _jriver_restore(world: jriver.World, receipt: str, copies: Restores) -> None:
    changes = _restored(world, receipt, copies, is_kodi=False)
    world.engine.queue({receipt: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed", sent


def _kodi_carry(world: kodi.World, removal: str, pairs: list[Any]) -> str:
    changes = _removed(world, removal, pairs, is_kodi=True)
    world.engine.queue({removal: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed", sent
    return _follow_up(sent)


def _kodi_restore(world: kodi.World, receipt: str, copies: Restores) -> None:
    changes = _restored(world, receipt, copies, is_kodi=True)
    world.engine.queue({receipt: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed", sent


def _reasons(result: dict) -> list[str]:
    return [str(item.get("reason")) for item in result.get("left_alone") or ()]


def _jriver_world(tmp_path: Path, fake: FakeMCWS, **settings: Any) -> tuple[jriver.World, Any]:
    return jriver._world(tmp_path, fake, **settings)


# ---- the headlines (Y3: "(nothing changes)" in every form) -------------------------------------
GIVE = {"action": "give_back"}
TAKE = {"action": "give_back", "nothing_to_change": True}


@pytest.mark.parametrize(
    ("lines", "jriver_words", "kodi_words"),
    [
        (
            [TAKE],
            "JRiver: take back 1 restored copy's carry (nothing changes).",
            "Kodi: take back 1 restored copy's carry (nothing changes).",
        ),
        (
            [TAKE, TAKE],
            "JRiver: take back 2 restored copies' carries (nothing changes).",
            "Kodi: take back 2 restored copies' carries (nothing changes).",
        ),
        (
            [GIVE, TAKE],
            "JRiver: give back the history carried from 1 restored copy, and take back 1 more "
            "carry (nothing changes).",
            "Kodi: give back what 1 restored copy gave, and take back 1 more carry (nothing "
            "changes).",
        ),
        (
            [GIVE, GIVE, TAKE, TAKE],
            "JRiver: give back the history carried from 2 restored copies, and take back 2 more "
            "carries (nothing changes).",
            "Kodi: give back what 2 restored copies gave, and take back 2 more carries (nothing "
            "changes).",
        ),
    ],
)
def test_taken_back_headlines(lines: list[dict], jriver_words: str, kodi_words: str) -> None:
    assert jriver_follow_up.summarize([dict(line) for line in lines])["headline"] == jriver_words
    assert kodi_follow_up.summarize([dict(line) for line in lines])["headline"] == kodi_words
    counts = jriver_follow_up.summarize([dict(line) for line in lines])["counts"]
    assert counts.get("taken_back") == sum(1 for line in lines if line.get("nothing_to_change"))


def test_a_taken_back_headline_before_other_steps_reads_naturally() -> None:
    lines = [TAKE, {"action": "scan"}]
    assert kodi_follow_up.summarize([dict(line) for line in lines])["headline"] == (
        "Kodi: take back 1 restored copy's carry (nothing changes); scan 1 folder."
    )


# ---- Undo that must still go ahead -------------------------------------------------------------
def test_jriver_one_receipt_two_carries_onto_one_kept_entry_undo(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = _jriver_world(tmp_path, jriver_fake)
    try:
        _, kept = jriver._two_copies(world)
        world.fake.add(world.server_path(*C2), rating=5, plays=3, last_played=1_650_000_000)
        follow_up = _jriver_carry(
            world, REMOVALS[0], [(jriver.SONG, jriver.FLAC), (C2, jriver.FLAC)]
        )
        entry = world.fake.entries[kept]
        assert entry.plays == 15
        undone = world.engine.undo(follow_up)
        assert undone["status"] == "undone", undone
        assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    finally:
        database.dispose()


def test_jriver_one_receipt_coinciding_values_undo(tmp_path: Path, jriver_fake: FakeMCWS) -> None:
    world, database = _jriver_world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        kept = world.fake.add(world.server_path(*jriver.FLAC), rating=2, plays=2)
        world.fake.add(world.server_path(*COPIES[0]), rating=4, plays=0)
        world.fake.add(world.server_path(*C2), rating=2, plays=0)
        follow_up = _jriver_carry(world, REMOVALS[0], [(COPIES[0], jriver.FLAC), (C2, jriver.FLAC)])
        assert world.fake.entries[kept].rating == 2
        undone = world.engine.undo(follow_up)
        assert undone["status"] == "undone", undone
        assert world.fake.entries[kept].rating == 2
    finally:
        database.dispose()


def _jriver_chain(world: jriver.World) -> tuple[int, list[str]]:
    """prefer_removed, unplayed copies: three removals carry 2 -> 4 -> 5 -> 4."""

    kept = world.fake.add(world.server_path(*jriver.FLAC), rating=2, plays=2)
    follow_ups = []
    for index, rating in enumerate((4, 5, 4)):
        world.fake.add(world.server_path(*COPIES[index]), rating=rating, plays=0)
        follow_ups.append(_jriver_carry(world, REMOVALS[index], [(COPIES[index], jriver.FLAC)]))
    assert world.fake.entries[kept].rating == 4
    return kept, follow_ups


def test_jriver_newer_carries_given_back_then_older_undo(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = _jriver_world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        kept, follow_ups = _jriver_chain(world)
        _jriver_restore(world, U1, [(C3, REMOVALS[2]), (C2, REMOVALS[1])])
        assert world.fake.entries[kept].rating == 4
        undone = world.engine.undo(follow_ups[0])
        assert undone["status"] == "undone", undone
        assert world.fake.entries[kept].rating == 2
    finally:
        database.dispose()


def test_jriver_a_newer_carry_onto_another_kept_entry_never_blocks(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = _jriver_world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        kept = world.fake.add(world.server_path(*jriver.FLAC), rating=2, plays=2)
        other = world.fake.add(world.server_path(*OTHER_KEPT), rating=2, plays=2)
        world.fake.add(world.server_path(*COPIES[0]), rating=4, plays=0)
        world.fake.add(world.server_path(*OTHER_COPY), rating=5, plays=0)
        first = _jriver_carry(world, REMOVALS[0], [(COPIES[0], jriver.FLAC)])
        _jriver_carry(world, REMOVALS[1], [(OTHER_COPY, OTHER_KEPT)])
        assert (world.fake.entries[kept].rating, world.fake.entries[other].rating) == (4, 5)
        undone = world.engine.undo(first)
        assert undone["status"] == "undone", undone
        assert (world.fake.entries[kept].rating, world.fake.entries[other].rating) == (2, 5)
    finally:
        database.dispose()


def test_jriver_undo_newest_first_across_removals(tmp_path: Path, jriver_fake: FakeMCWS) -> None:
    world, database = _jriver_world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        kept, follow_ups = _jriver_chain(world)
        for follow_up, rating in zip(reversed(follow_ups), (5, 4, 2), strict=True):
            assert world.engine.undo(follow_up)["status"] == "undone"
            assert world.fake.entries[kept].rating == rating
    finally:
        database.dispose()


# ---- Y1: an older carry left alone stays until Duplicates restores its copy ----------------------
# Adapted from T1018y's two "can be undone once the newer one is" probes: a line left alone is
# journaled ENTRY_UNDO_SKIPPED and never retried, so they now check the wording and that the
# restore still gives the value back.
def test_jriver_an_older_carry_left_alone_is_given_back_by_its_restore(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = _jriver_world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        kept, follow_ups = _jriver_chain(world)
        first = world.engine.undo(follow_ups[0])
        assert first["status"] == "partial"
        assert any(NEWER in reason and STAYS in reason for reason in _reasons(first))
        assert world.engine.undo(follow_ups[2])["status"] == "undone"
        assert world.engine.undo(follow_ups[1])["status"] == "undone"
        assert world.fake.entries[kept].rating == 4
        _jriver_restore(world, U1, [(COPIES[0], REMOVALS[0])])
        assert world.fake.entries[kept].rating == 2
    finally:
        database.dispose()


def test_kodi_an_older_carry_left_alone_is_given_back_by_its_restore(
    tmp_path: Path, kodi_fake: FakeKodi
) -> None:
    world = kodi._world(tmp_path, [kodi_fake], duplicate_copies_user_data_rating="prefer_removed")
    try:
        world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
        world.exists.add(world.local_path(*kodi.KEPT))
        follow_ups = []
        for index, rating in enumerate((8, 9, 8)):
            world.library.add(world.server_path(*COPIES[index]), userrating=rating, playcount=0)
            follow_ups.append(_kodi_carry(world, REMOVALS[index], [(COPIES[index], kodi.KEPT)]))
        first = world.engine.undo(follow_ups[0])
        assert first["status"] == "partial"
        assert any(NEWER in reason and STAYS in reason for reason in _reasons(first))
        assert world.engine.undo(follow_ups[2])["status"] == "undone"
        assert world.engine.undo(follow_ups[1])["status"] == "undone"
        assert world.song(*kodi.KEPT).userrating == 8
        _kodi_restore(world, U1, [(COPIES[0], REMOVALS[0])])
        assert history_of(world.song(*kodi.KEPT))[:2] == (6, 2)
    finally:
        world._database.dispose()


# ---- Y2: the cost of the check (T1018Y_PERF=1) ---------------------------------------------------
@pytest.mark.skipif(not os.environ.get("T1018Y_PERF"), reason="slow timing; set T1018Y_PERF=1")
@pytest.mark.parametrize("lines", [50, 150])
def test_jriver_undo_timing(tmp_path: Path, jriver_fake: FakeMCWS, lines: int) -> None:
    """One removal of ``lines`` copies onto ``lines`` kept entries after 100 one-copy removals
    (journal padding); Undo timed with the check and with it stubbed out."""

    pad = 100
    results: dict[str, float] = {}
    for mode in ("with_check", "without_check"):
        folder = tmp_path / mode
        folder.mkdir()
        fake = FakeMCWS().start()
        world, database = _jriver_world(folder, fake)
        stub = pytest.MonkeyPatch()
        try:
            for index in range(pad):
                old = ("P", f"{index:04d} - Song.mp3")
                new = ("P", f"{index:04d} - Song.flac")
                world.fake.add(world.server_path(*old), rating=3, plays=1)
                world.fake.add(world.server_path(*new), rating=0, plays=1)
                _jriver_carry(world, f"{index:032x}", [(old, new)])
            pairs = []
            for index in range(lines):
                old = ("Q", f"{index:04d} - Song.mp3")
                new = ("Q", f"{index:04d} - Song.flac")
                world.fake.add(world.server_path(*old), rating=3, plays=2)
                world.fake.add(world.server_path(*new), rating=0, plays=1)
                pairs.append((old, new))
            follow_up = _jriver_carry(world, "f" * 32, pairs)
            if mode == "without_check":
                # The check and its one read of the carries (bus 0141), both stubbed out.
                stub.setattr(jriver_follow_up, "_newer_carry_fields", lambda *_a, **_k: [])
                stub.setattr(
                    jriver_follow_up.JRiverFollowUp, "_carry_records", lambda *_a, **_k: []
                )
            began = time.perf_counter()
            undone = world.engine.undo(follow_up)
            results[mode] = time.perf_counter() - began
            assert undone["status"] == "undone", undone
        finally:
            stub.undo()
            fake.close()
            database.dispose()
    print(f"\nUndo of {lines} carry lines after {pad} padding follow-ups:", results)


# ---- Y2: the carries are read once per Undo, whatever the number of carry lines ------------------
def test_jriver_undo_reads_the_carries_once(
    tmp_path: Path, jriver_fake: FakeMCWS, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, database = _jriver_world(tmp_path, jriver_fake)
    try:
        jriver._two_copies(world)
        world.fake.add(world.server_path(*C2), rating=5, plays=3, last_played=1_650_000_000)
        world.fake.add(world.server_path(*OTHER_COPY), rating=4, plays=1)
        world.fake.add(world.server_path(*OTHER_KEPT), rating=0, plays=1)
        follow_up = _jriver_carry(
            world,
            REMOVALS[0],
            [(jriver.SONG, jriver.FLAC), (C2, jriver.FLAC), (OTHER_COPY, OTHER_KEPT)],
        )
        reads: list[int] = []
        original = jriver_follow_up.JRiverFollowUp._carry_records

        def counted(self: Any, *args: Any, **kwargs: Any) -> Any:
            reads.append(1)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(jriver_follow_up.JRiverFollowUp, "_carry_records", counted)
        assert world.engine.undo(follow_up)["status"] == "undone"
        assert len(reads) == 1
    finally:
        database.dispose()


def test_kodi_undo_reads_the_carries_once(
    tmp_path: Path, kodi_fake: FakeKodi, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = kodi._world(tmp_path, [kodi_fake])
    try:
        kodi._two_copies(world)
        world.library.add(world.server_path(*C2), playcount=3)
        follow_up = _kodi_carry(world, REMOVALS[0], [(kodi.REMOVED, kodi.KEPT), (C2, kodi.KEPT)])
        reads: list[int] = []
        original = kodi_follow_up.KodiFollowUp._carry_records

        def counted(self: Any, *args: Any, **kwargs: Any) -> Any:
            reads.append(1)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(kodi_follow_up.KodiFollowUp, "_carry_records", counted)
        assert world.engine.undo(follow_up)["status"] == "undone"
        assert len(reads) == 1
    finally:
        world._database.dispose()
