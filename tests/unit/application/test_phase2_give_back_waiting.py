"""Give-backs that wait together, give back nothing, or meet a newer carry (0.8.64, T1018w).

Against the fake Kodi JSON-RPC server and the fake MCWS server on 127.0.0.1, with synthetic
databases.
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

from beatneat.providers import media_server_jriver

pytestmark = pytest.mark.allow_loopback
COPIES = [("A", "01 - Song.mp3")] + [("A", f"01 - Song ({n}).mp3") for n in range(2, 7)]
C2 = COPIES[1]
REMOVALS = [str(n) * 32 for n in range(1, 7)]
U1, U2, U3, U4 = ("c" * 32, "d" * 32, "e" * 32, "f" * 32)  # restores
LATER = "2026-11-01 09:00:00"
NEWER = "A newer removed copy's carry"
CHANGED = "changed since the carry"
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


def _kodi_carry(world: kodi.World, removal: str, copies: list[tuple[str, ...]]) -> None:
    changes = _removed(world, removal, copies, kodi.KEPT, is_kodi=True)
    world.engine.queue({removal: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"


def _kodi_restore(world: kodi.World, *receipts: tuple[str, Restores]) -> dict:
    """Queue every restore, then preview and send once; the preview."""

    for receipt, copies in receipts:
        changes = _restored(world, receipt, copies, is_kodi=True)
        world.engine.queue({receipt: (changes, [], False)})
    preview, sent = world.send()
    assert sent["status"] == "completed", sent
    return preview


def _jriver_carry(world: jriver.World, removal: str, copies: list[tuple[str, ...]]) -> None:
    changes = _removed(world, removal, copies, jriver.FLAC, is_kodi=False)
    world.engine.queue({removal: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"


def _jriver_restore(world: jriver.World, *receipts: tuple[str, Restores]) -> dict:
    for receipt, copies in receipts:
        changes = _restored(world, receipt, copies, is_kodi=False)
        world.engine.queue({receipt: (changes, [])})
    preview = world.engine.preview()
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed", sent
    return preview


def _notes(preview: dict) -> list[list[tuple[str, str]]]:
    """Each give-back or not-given-back line's (field, message) list."""

    return [
        [(note["field"], note["message"]) for note in line.get("not_reversed") or ()]
        for line in preview["lines"]
        if line.get("action") == "give_back" or line.get("reason") == "not_given_back"
    ]


def _no_field_twice(preview: dict) -> None:
    for notes in _notes(preview):
        fields = [field for field, _ in notes]
        assert len(fields) == len(set(fields)), notes


def _kodi_two_removals(world: kodi.World) -> None:
    """Copy 1 (rated 8, 10 plays, PLAYED) and then copy 2 (unrated, 3 plays, LATER) carry, each
    from its own removal: copy 2 moves the plays and the last played, not the rating."""

    kodi._two_copies(world)
    _kodi_carry(world, REMOVALS[0], [kodi.REMOVED])
    world.library.add(world.server_path(*C2), playcount=3, lastplayed=LATER)
    _kodi_carry(world, REMOVALS[1], [C2])
    assert history_of(world.song(*kodi.KEPT)) == (8, 15, LATER)


def _jriver_two_removals(world: jriver.World) -> int:
    _, kept = jriver._two_copies(world)
    _jriver_carry(world, REMOVALS[0], [jriver.SONG])
    world.fake.add(world.server_path(*C2), plays=3, last_played=1_650_000_000)
    _jriver_carry(world, REMOVALS[1], [C2])
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (4, 15, 1_650_000_000)
    return kept


# W1: two restores waiting together go in one preview --------------------------------------------
@pytest.mark.parametrize("newer_first", [False, True], ids=["older_queued_first", "newer_first"])
def test_kodi_two_restores_sent_in_one_preview(
    tmp_path: Path, kodi_fake: FakeKodi, newer_first: bool
) -> None:
    world = kodi._world(tmp_path, [kodi_fake])
    try:
        _kodi_two_removals(world)
        older = (U1, [(kodi.REMOVED, REMOVALS[0])])
        newer = (U2, [(C2, REMOVALS[1])])
        preview = _kodi_restore(world, *((newer, older) if newer_first else (older, newer)))
        _no_field_twice(preview)
        assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    finally:
        world._database.dispose()


@pytest.mark.parametrize("newer_first", [False, True], ids=["older_queued_first", "newer_first"])
def test_jriver_two_restores_sent_in_one_preview(
    tmp_path: Path, jriver_fake: FakeMCWS, newer_first: bool
) -> None:
    world, database = jriver._world(tmp_path, jriver_fake)
    try:
        kept = _jriver_two_removals(world)
        older = (U1, [(jriver.SONG, REMOVALS[0])])
        newer = (U2, [(C2, REMOVALS[1])])
        preview = _jriver_restore(world, *((newer, older) if newer_first else (older, newer)))
        _no_field_twice(preview)
        entry = world.fake.entries[kept]
        assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    finally:
        database.dispose()


# A newer carry holds only the fields it moved -----------------------------------------------------
def test_kodi_a_newer_carry_holds_only_the_fields_it_moved(
    tmp_path: Path, kodi_fake: FakeKodi
) -> None:
    world = kodi._world(tmp_path, [kodi_fake])
    try:
        _kodi_two_removals(world)
        preview = _kodi_restore(world, (U1, [(kodi.REMOVED, REMOVALS[0])]))
        assert history_of(world.song(*kodi.KEPT)) == (0, 5, LATER)
        (notes,) = _notes(preview)
        assert [field for field, _ in notes] == ["lastplayed"], notes
        assert notes[0][1].startswith(NEWER)
        _kodi_restore(world, (U2, [(C2, REMOVALS[1])]))
        assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    finally:
        world._database.dispose()


def test_jriver_a_newer_carry_holds_only_the_fields_it_moved(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = jriver._world(tmp_path, jriver_fake)
    try:
        kept = _jriver_two_removals(world)
        preview = _jriver_restore(world, (U1, [(jriver.SONG, REMOVALS[0])]))
        entry = world.fake.entries[kept]
        assert (entry.rating, entry.plays, entry.last_played) == (0, 5, 1_650_000_000)
        (notes,) = _notes(preview)
        assert [field for field, _ in notes] == ["Last Played"], notes
        assert notes[0][1].startswith(NEWER)
        _jriver_restore(world, (U2, [(C2, REMOVALS[1])]))
        assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    finally:
        database.dispose()


# W3: a value the owner set after a newer carry stays, said as changed since -----------------------
def test_kodi_a_value_the_owner_set_after_a_newer_carry_stays(
    tmp_path: Path, kodi_fake: FakeKodi
) -> None:
    world = kodi._world(tmp_path, [kodi_fake], duplicate_copies_user_data_rating="prefer_removed")
    try:
        world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
        world.exists.add(world.local_path(*kodi.KEPT))
        world.library.add(world.server_path(*COPIES[0]), userrating=8, playcount=1)
        _kodi_carry(world, REMOVALS[0], [COPIES[0]])
        world.library.add(world.server_path(*C2), userrating=9, playcount=2)
        _kodi_carry(world, REMOVALS[1], [C2])
        world.song(*kodi.KEPT).userrating = 5  # the owner's rating since
        first = _kodi_restore(world, (U1, [(COPIES[0], REMOVALS[0])]))
        _kodi_restore(world, (U2, [(C2, REMOVALS[1])]))
        song = world.song(*kodi.KEPT)
        assert (song.userrating, song.playcount) == (5, 2)
        (notes,) = _notes(first)
        rating = [message for field, message in notes if field == "userrating"]
        assert len(rating) == 1 and CHANGED in rating[0] and not rating[0].startswith(NEWER)
    finally:
        world._database.dispose()


# W2: a give-back with nothing to write still takes its carry back --------------------------------
def test_jriver_an_older_rating_only_carry_restored_first_is_still_taken_back(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = jriver._world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_highest"
    )
    try:
        kept = world.fake.add(world.server_path(*jriver.FLAC), rating=0, plays=2)
        world.fake.add(world.server_path(*COPIES[0]), rating=4, plays=0)
        _jriver_carry(world, REMOVALS[0], [COPIES[0]])
        world.fake.add(world.server_path(*C2), rating=5, plays=0)
        _jriver_carry(world, REMOVALS[1], [C2])
        assert world.fake.entries[kept].rating == 5
        first = _jriver_restore(world, (U1, [(COPIES[0], REMOVALS[0])]))
        (line,) = [line for line in first["lines"] if line.get("action") == "give_back"]
        assert line["new"] == line["now"]  # nothing on the kept entry needs changing
        _jriver_restore(world, (U2, [(C2, REMOVALS[1])]))
        assert world.fake.entries[kept].rating == 0
    finally:
        database.dispose()


def test_kodi_an_older_rating_only_carry_restored_first_is_still_taken_back(
    tmp_path: Path, kodi_fake: FakeKodi
) -> None:
    world = kodi._world(tmp_path, [kodi_fake], duplicate_copies_user_data_rating="prefer_highest")
    try:
        world.library.add(world.server_path(*kodi.KEPT), playcount=2)
        world.exists.add(world.local_path(*kodi.KEPT))
        world.library.add(world.server_path(*COPIES[0]), userrating=6, playcount=0)
        _kodi_carry(world, REMOVALS[0], [COPIES[0]])
        world.library.add(world.server_path(*C2), userrating=10, playcount=0)
        _kodi_carry(world, REMOVALS[1], [C2])
        assert world.song(*kodi.KEPT).userrating == 10
        _kodi_restore(world, (U1, [(COPIES[0], REMOVALS[0])]))
        _kodi_restore(world, (U2, [(C2, REMOVALS[1])]))
        assert world.song(*kodi.KEPT).userrating == 0
    finally:
        world._database.dispose()


def test_undo_of_a_give_back_with_nothing_to_write_changes_nothing(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = jriver._world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_highest"
    )
    try:
        kept = world.fake.add(world.server_path(*jriver.FLAC), rating=0, plays=2)
        world.fake.add(world.server_path(*COPIES[0]), rating=4, plays=0)
        _jriver_carry(world, REMOVALS[0], [COPIES[0]])
        world.fake.add(world.server_path(*C2), rating=5, plays=0)
        _jriver_carry(world, REMOVALS[1], [C2])
        changes = _restored(world, U1, [(COPIES[0], REMOVALS[0])], is_kodi=False)
        world.engine.queue({U1: (changes, [])})
        sent = world.engine.send(world.engine.preview()["confirmation_id"])
        assert sent["status"] == "completed"
        before = world.fake.entries[kept]
        held = (before.rating, before.plays, before.last_played)
        world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
        after = world.fake.entries[kept]
        assert (after.rating, after.plays, after.last_played) == held
    finally:
        database.dispose()


# JRiver own fields: the no-None guard never clears the owner's value ---------------------------
@pytest.mark.parametrize("value", ["mine", ""], ids=["filled_in", "emptied"])
@pytest.mark.parametrize("older_first", [True, False], ids=["older_first", "newer_only"])
def test_jriver_an_own_field_the_owner_changed_after_the_carry_stays(
    tmp_path: Path, jriver_fake: FakeMCWS, value: str, older_first: bool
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
        jriver_fake.set_field(kept, "Mood Notes", value)  # the owner's own value since
        if older_first:
            _jriver_restore(world, (U1, [(jriver.SONG, REMOVALS[0])]))
        _jriver_restore(world, (U2, [(C2, REMOVALS[1])]))
        assert world.fake.entries[kept].tags.get("Mood Notes", "") == value
    finally:
        database.dispose()


# Six carries in mixed order: never two notes for one field ----------------------------------------
def test_kodi_six_carries_notes_never_name_a_field_twice(
    tmp_path: Path, kodi_fake: FakeKodi
) -> None:
    world = kodi._world(tmp_path, [kodi_fake], duplicate_copies_user_data_rating="prefer_removed")
    try:
        world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
        world.exists.add(world.local_path(*kodi.KEPT))
        for index, (parts, rating) in enumerate(zip(COPIES, (8, 6, 8, 9, 6, 7), strict=True)):
            world.library.add(
                world.server_path(*parts),
                userrating=rating,
                playcount=index + 1,
                lastplayed=f"2026-10-0{index + 1} 10:00:00",
            )
            _kodi_carry(world, REMOVALS[index], [parts])
        seen: list[list[tuple[str, str]]] = []
        for receipt, numbers in ((U1, (3, 5)), (U2, (1,)), (U3, (6, 2)), (U4, (4,))):
            preview = _kodi_restore(
                world, (receipt, [(COPIES[n - 1], REMOVALS[n - 1]) for n in numbers])
            )
            _no_field_twice(preview)
            seen.extend(_notes(preview))
        song = world.song(*kodi.KEPT)
        assert (song.userrating, song.playcount) == (6, 2)
        assert any(message.startswith(NEWER) for notes in seen for _, message in notes)
    finally:
        world._database.dispose()


# T1018x L1: a give-back with nothing to write is counted and worded as taken back --------------
TAKEN = "Nothing changed on the kept copy; the carry is taken back."


def _applied_messages(engine: Any, follow_up: str) -> list[str]:
    return [
        event.message
        for event in engine.journal.events(follow_up)
        if event.event_type == "ENTRY_APPLIED"
    ]


def test_jriver_a_carry_taken_back_with_nothing_to_write_is_counted_and_said_so(
    tmp_path: Path, jriver_fake: FakeMCWS
) -> None:
    world, database = jriver._world(
        tmp_path, jriver_fake, duplicate_copies_user_data_rating="prefer_highest"
    )
    try:
        world.fake.add(world.server_path(*jriver.FLAC), rating=0, plays=2)
        world.fake.add(world.server_path(*COPIES[0]), rating=4, plays=0)
        _jriver_carry(world, REMOVALS[0], [COPIES[0]])
        world.fake.add(world.server_path(*C2), rating=5, plays=0)
        _jriver_carry(world, REMOVALS[1], [C2])
        changes = _restored(world, U1, [(COPIES[0], REMOVALS[0])], is_kodi=False)
        world.engine.queue({U1: (changes, [])})
        preview = world.engine.preview()
        assert preview["counts"].get("taken_back") == 1
        assert "give_back" not in preview["counts"]
        assert "take back 1 restored copy's carry (nothing changes)" in preview["headline"]
        sent = world.engine.send(preview["confirmation_id"])
        assert _applied_messages(world.engine, sent["follow_ups"][0]["follow_up_id"]) == [TAKEN]
    finally:
        database.dispose()


def test_kodi_a_carry_taken_back_with_nothing_to_write_is_counted_and_said_so(
    tmp_path: Path, kodi_fake: FakeKodi
) -> None:
    world = kodi._world(tmp_path, [kodi_fake], duplicate_copies_user_data_rating="prefer_highest")
    try:
        world.library.add(world.server_path(*kodi.KEPT), playcount=2)
        world.exists.add(world.local_path(*kodi.KEPT))
        world.library.add(world.server_path(*COPIES[0]), userrating=6, playcount=0)
        _kodi_carry(world, REMOVALS[0], [COPIES[0]])
        world.library.add(world.server_path(*C2), userrating=10, playcount=0)
        _kodi_carry(world, REMOVALS[1], [C2])
        changes = _restored(world, U1, [(COPIES[0], REMOVALS[0])], is_kodi=True)
        world.engine.queue({U1: (changes, [], False)})
        preview, sent = world.send()
        assert preview["counts"].get("taken_back") == 1
        assert "give_back" not in preview["counts"]
        assert "take back 1 restored copy's carry (nothing changes)" in preview["headline"]
        follow_up = sent["follow_ups"][0]["follow_up_id"]
        assert TAKEN in _applied_messages(world.engine, follow_up)
    finally:
        world._database.dispose()


def test_a_mixed_preview_gives_back_and_takes_back_in_one_sentence() -> None:
    from beatneat.application import jriver_follow_up, kodi_follow_up

    lines = [
        {"action": "give_back", "n": 1},
        {"action": "give_back", "n": 2, "nothing_to_change": True},
    ]
    jriver_summary = jriver_follow_up.summarize(lines)
    assert jriver_summary["counts"] == {"give_back": 1, "taken_back": 1}
    assert jriver_summary["headline"] == (
        "JRiver: give back the history carried from 1 restored copy, and take back 1 more carry "
        "(nothing changes)."
    )
    kodi_summary = kodi_follow_up.summarize(lines)
    assert kodi_summary["counts"] == {"give_back": 1, "taken_back": 1}
    assert kodi_summary["headline"] == (
        "Kodi: give back what 1 restored copy gave, and take back 1 more carry (nothing changes)."
    )
    plural = jriver_follow_up.summarize([lines[1], {**lines[1], "n": 3}])
    assert plural["headline"] == "JRiver: take back 2 restored copies' carries (nothing changes)."
