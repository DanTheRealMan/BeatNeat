"""0.9.11: the Plex writer of the Playlists page never loses a song, wherever it breaks off."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from tests.arranged_playlists import (
    NO_REPEAT,
    SONGS,
    TURNED,
    World,
    new_world,
    small_world,
)
from tests.arranged_playlists import half as _half
from tests.arranged_playlists import trace as _trace
from tests.fake_plex_server import Crash, FakePlexServer, Fault

from beatneat.application import plex_playlist_refill as refill
from beatneat.application.playlist_contract import (
    ArrangeOrder,
    PlaylistControls,
)
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
)
from beatneat.application.program_activity import read_program_changes
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation import plex_playlist_arrange as module
from beatneat.automation.playlist_settlements import PlaylistSettlements
from beatneat.automation.plex_arrange_state import UNCHANGED, own_title
from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_arrange_journal import PlexArrangeJournal
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarryStore,
)
from beatneat.db.plex_playlist_recipe_repository import (
    PlaylistRecipeInput,
    PlaylistRecipeRepository,
)
from beatneat.db.plex_repair_journal import PLAYLIST_REPAIR_SPEC, NewJournalEvent, RepairJournal
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.domain.plex_playlist_carry import PlaylistMembership


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return new_world(tmp_path, monkeypatch)


@pytest.fixture
def small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return small_world(tmp_path, monkeypatch)


# ---- when nothing goes wrong --------------------------------------------------------------------
def test_a_few_moves_are_sent_one_by_one(world: World) -> None:
    order = world.order(NO_REPEAT)
    plan = world.writer().plan(order)
    assert (
        plan.method == "moves" and "one by one" in plan.message and "1 repeat out" in plan.message
    )
    result = world.apply(order)
    assert result.status == "applied", result
    assert result.entries == order.after and world.songs == ["16", "15", "14", "13", "12", "11"]
    assert len(world.plex.writes) == plan.steps == 6
    back = world.writer().settle(order.change_id, "undo", PlaylistControls())
    assert back.status == "undone" and world.songs == SONGS
    assert world.writer().change(order.change_id).state == "undone"  # type: ignore[union-attr]
    world.tidy()


def test_a_refill_tries_it_first_and_leaves_nothing_behind(small: World) -> None:
    assert small.songs == SONGS[::-1]
    small.tidy()

    def trials() -> int:
        return sum(title.startswith("BeatNeat trial") for title in small.plex.made)

    assert trials() == 1
    # Undo empties and fills too, without another trial.
    change = small.writer().changes(1)[0]
    assert change.state == "done" and change.choices == ("undo",)
    back = small.writer().settle(change.change_id, "undo", PlaylistControls())
    assert back.status == "undone" and small.songs == SONGS and len(back.entries) == 7
    assert trials() == 1
    small.tidy()


def test_a_plex_that_drops_an_empty_playlist_only_gets_moves(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "SINGLE_LIMIT", 0)
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    world.plex.drops_empty = True
    order = world.order(TURNED)
    result = world.apply(order)
    assert result.status == "refused" and "one by one" in result.help
    assert world.songs == SONGS and UNCHANGED in result.message
    assert world.writer().change(order.change_id).state == "closed"  # type: ignore[union-attr]
    world.tidy()
    order = world.order(TURNED)
    assert world.writer().plan(order).method == "moves"
    assert world.apply(order).status == "applied" and world.songs == SONGS[::-1]
    # A newer Plex is tried again.
    world.plex.version, world.plex.drops_empty = "1.43.0", False
    assert world.writer().plan(world.order(TURNED)).method == "refill"


def test_a_finished_arrangement_is_not_an_unconfirmed_add(world: World) -> None:
    assert world.apply(world.order(NO_REPEAT)).status == "applied"
    service = SimpleNamespace(session_factory=world.factory)
    assert PlaylistSettlements(service).rows() == []


@pytest.mark.parametrize("undo", [False, True])
def test_an_unconfirmed_repair_blocks_arranging_and_undo(world: World, undo: bool) -> None:
    order = world.order(NO_REPEAT)
    if undo:
        assert world.apply(order).status == "applied"
    RepairJournal(world.factory, PLAYLIST_REPAIR_SPEC).append(
        NewJournalEvent(
            "a" * 32,
            "STARTED",
            "b" * 32,
            world.key,
            "Replacing a song.",
            {"playlist_key": world.key, "entry_receipts": True, "adding": True},
        )
    )
    writes = list(world.plex.writes)
    if undo:
        result = world.writer().settle(order.change_id, "undo", PlaylistControls())
        assert result.status == "refused"
    else:
        assert world.writer().plan(order).blocked is not None
    assert world.plex.writes == writes


def test_the_undo_refuses_when_the_playlist_changed_since(small: World) -> None:
    change = small.writer().changes(1)[0]
    small.plex.lists[small.key].rows.pop()
    now = small.songs
    result = small.writer().settle(change.change_id, "undo", PlaylistControls())
    assert result.status == "refused" and result.message == (
        "The playlist changed since, so its old order can't come back. You can arrange it again as "
        "it is now."
    )
    assert small.songs == now and small.writer().change(change.change_id) == change
    # One song has no order.
    del small.plex.lists[small.key].rows[1:]
    result = small.writer().settle(change.change_id, "undo", PlaylistControls())
    assert "changed since" in result.message and "arrange it again" not in result.message


def test_stop_comes_before_the_first_command(world: World) -> None:
    order = world.order(TURNED)
    result = world.apply(order, PlaylistControls(begin_write=lambda _message: False))
    assert result.status == "stopped" and not world.plex.writes
    assert world.writer().change(order.change_id) is None


def test_a_new_playlist_leaves_the_old_one_alone(world: World) -> None:
    order = world.order(TURNED, "Evening Drive 2")
    plan = world.writer().plan(order)
    assert plan.method == "new" and plan.steps == 7
    result = world.apply(order)
    assert result.status == "applied" and world.songs == SONGS
    made = next(row for row in world.plex.lists.values() if row.title == "Evening Drive 2")
    assert made.songs == SONGS[::-1]
    taken = world.writer().plan(world.order(TURNED, "evening drive 2 "))
    assert taken.blocked is not None and taken.blocked.code == "name_taken"
    back = world.writer().settle(order.change_id, "undo", PlaylistControls())
    assert back.status == "undone"
    world.tidy()


# ---- breaking off -------------------------------------------------------------------------------
def _requests(world: World, run: Callable[[], object]) -> int:
    world.plex.arm()
    run()
    return world.plex._count


def _break(world: World, after: Sequence[int], fault: tuple[int, Fault]) -> tuple[str, str]:
    """Break an Apply off at one request; its change ID and what BeatNeat could still say."""

    order = world.order(after)
    writer = world.writer()
    plan = writer.plan(order)
    world.plex.arm(fault)
    world.watch(SONGS)
    said = ""
    with suppress(Crash, PlexIntegrationError):
        result = writer.execute(order, plan, lambda _session: None, PlaylistControls())
        said = f"{result.message} {result.help}"
    return order.change_id, said


FAULTS: tuple[Fault, ...] = (
    "crash_before",
    "crash_after",
    "refused",
    "lost",
    "down",
    "failed",
)


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("way", ["refill", "moves"])
def test_an_apply_that_breaks_off_anywhere_can_go_on_or_back(
    small: World, monkeypatch: pytest.MonkeyPatch, way: str, fault: Fault
) -> None:
    if way == "moves":
        monkeypatch.setattr(module, "_refills", lambda *_values: False)
        monkeypatch.setattr(refill, "READ_EVERY", 2)
    after = NO_REPEAT
    wanted = [SONGS[place] for place in after]
    small.fresh()
    count = _requests(small, lambda: small.apply(small.order(after)))
    assert count > (30 if way == "refill" else 12)
    seen: set[str] = set()
    for number in range(1, count + 1):
        for choice in ("continue", "put_back", "keep"):
            small.fresh()
            change_id, said = _break(small, after, (number, fault))
            writer = small.restart()
            change = writer.change(change_id)
            where = (number, choice, change)
            if change is None or change.state == "closed":
                assert small.songs == SONGS, where
                small.tidy(said, "" if change is None else change.message)
                break
            if change.state == "done":
                assert small.songs == wanted, where
                small.tidy(said, change.message)
                break
            seen.add(change.message.partition(":")[0])
            assert change.choices == ("continue", "put_back", "keep")
            result = small.settle(change_id, choice)
            if choice == "continue":
                assert result.status == "applied" and small.songs == wanted, (where, result)
                assert len(result.entries) == len(wanted)
            elif choice == "put_back":
                assert result.status == "undone" and small.songs == SONGS, (where, result)
            else:
                assert result.status == "kept", (where, result)
            small.tidy(said, result.message)
            ended = small.writer().change(change_id)
            assert ended is not None and ended.state != "open"
    assert any("were checked" in message or "stopped while" in message for message in seen)


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("choice", ["continue", "put_back", "undo"])
def test_the_way_on_or_back_can_break_off_anywhere_too(
    small: World, choice: Any, fault: Fault
) -> None:
    """The first stop came while the playlist was half full (or, for Undo, not at all)."""

    wanted = [SONGS[place] for place in NO_REPEAT]

    def half() -> str:
        small.fresh()
        small.writer().look_again()  # at what an earlier change left, so that both count the same
        order = small.order(NO_REPEAT)
        writer = small.writer()
        plan = writer.plan(order)
        if choice != "undo":
            # The page after the emptying was sent, and its answer never arrived.
            sent = _trace(small, order, plan).index("clear")
            small.fresh()
            order = small.order(NO_REPEAT)
            plan = writer.plan(order)
            small.plex.arm((sent + 4, "crash_after"))
            with pytest.raises(Crash):
                writer.execute(order, plan, lambda _session: None, PlaylistControls())
            assert small.songs == wanted[:3]
        else:
            assert small.apply(order).status == "applied"
        small.restart()
        return order.change_id

    change_id = half()
    count = _requests(small, lambda: small.writer().settle(change_id, choice, PlaylistControls()))
    assert small.songs == (wanted if choice == "continue" else SONGS)
    for number in range(1, count + 1):
        change_id = half()
        small.watch(SONGS)
        small.plex.arm((number, fault))
        said = ""
        with suppress(Crash, PlexIntegrationError):
            said = small.writer().settle(change_id, choice, PlaylistControls()).message
        writer = small.restart()
        change = writer.change(change_id)
        assert change is not None
        if change.state == "open":
            result = small.settle(change_id, "put_back")
            assert result.status == "undone" and small.songs == SONGS, (number, change, result)
            said += result.message
        elif change.state == "done":
            assert small.songs == wanted, (number, change)
        else:
            assert small.songs == SONGS, (number, change)
        small.tidy(said, writer.change(change_id).message)  # type: ignore[union-attr]


@pytest.mark.parametrize("fault", FAULTS)
def test_a_trial_that_breaks_off_is_cleared_up_or_named(
    world: World, fault: Fault, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    count = _requests(world, lambda: world.apply(world.order(TURNED)))
    for number in range(1, count + 1):
        world.plex.machine = f"server-{number}-{fault}"
        world.fresh()
        change_id, said = _break(world, TURNED, (number, fault))
        world.restart()
        change = world.writer().change(change_id)
        if change is not None and change.state == "open":
            if not any("BeatNeat copy" in row.title for row in world.plex.lists.values()):
                assert UNCHANGED in change.message or "new order" in change.message, change
            result = world.settle(change_id, "put_back")
            assert result.status == "undone" and world.songs == SONGS, (number, change, result)
            said += result.message
        world.tidy(said)


@pytest.mark.parametrize("fault", FAULTS)
def test_a_new_playlist_that_breaks_off_is_finished_or_removed(
    world: World, monkeypatch: pytest.MonkeyPatch, fault: Fault
) -> None:
    monkeypatch.setattr(refill, "PLAYLIST_APPEND_PAGE", 3)
    name = "Evening Drive 2"

    def made() -> list[list[str]]:
        return [row.songs for row in world.plex.lists.values() if row.title == name]

    count = _requests(world, lambda: world.apply(world.order(TURNED, name)))
    for number in range(1, count + 1):
        for choice in ("continue", "put_back"):
            world.fresh()
            order = world.order(TURNED, name)
            plan = world.writer().plan(order)
            world.plex.arm((number, fault))
            with suppress(Crash, PlexIntegrationError):
                world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
            writer = world.restart()
            change = writer.change(order.change_id)
            where = (number, choice, change)
            assert world.songs == SONGS, where
            if change is None or change.state == "closed":
                assert not made(), where
                break
            if change.state == "done":
                assert made() == [SONGS[::-1]], where
                break
            result = writer.settle(order.change_id, choice, PlaylistControls())  # type: ignore[arg-type]
            assert world.songs == SONGS
            if result.status == "interrupted":
                # Its number never came, so it may be somebody's own: told, but never deleted.
                assert choice == "continue" and made() == [[]] and name in result.message, where
                world.plex.lists = {
                    key: row for key, row in world.plex.lists.items() if row.title != name
                }
                result = writer.settle(order.change_id, "continue", PlaylistControls())
            if choice == "continue":
                assert result.status == "applied" and made() == [SONGS[::-1]], (where, result)
            else:
                assert result.status == "undone", (where, result)
                assert not made() or (made() == [[]] and name in result.message), (where, result)


def test_a_playlist_deleted_in_plex_leaves_its_songs_in_the_copy(small: World) -> None:
    change_id = _half(small)
    del small.plex.lists[small.key]
    for choice in ("continue", "put_back"):
        result = small.writer().settle(change_id, choice, PlaylistControls())  # type: ignore[arg-type]
        copy = next(row for row in small.plex.lists.values() if "BeatNeat copy" in row.title)
        assert result.status == "refused" and copy.title in result.message, result
        assert result.choices == ("keep",) and sorted(copy.songs) == sorted(SONGS)


# ---- somebody else changes the playlist ---------------------------------------------------------
@pytest.mark.parametrize("what", ["adds", "removes", "moves"])
@pytest.mark.parametrize("way", ["refill", "moves"])
def test_a_change_from_outside_is_never_undone_silently(
    small: World, monkeypatch: pytest.MonkeyPatch, way: str, what: str
) -> None:
    if way == "moves":
        monkeypatch.setattr(module, "_refills", lambda *_values: False)
        monkeypatch.setattr(refill, "READ_EVERY", 2)
    wanted = [SONGS[place] for place in NO_REPEAT]
    small.fresh()
    order = small.order(NO_REPEAT)
    trace = _trace(small, order, small.writer().plan(order))

    def outside() -> None:
        rows = small.plex.lists[small.key].rows
        if what == "adds":
            small.plex.library["99"] = "Guest"
            rows.append((900_000, "99"))
        elif rows:
            row = rows.pop()
            if what == "moves":
                rows.insert(0, row)

    for number, request in enumerate(trace):
        # Plex empties a playlist whatever it holds by then. BeatNeat reads it just before, so
        # only a song that arrives in that very moment can't be seen.
        if number < 3 or (request == "clear" and what == "adds"):
            continue
        for choice in ("continue", "put_back", "keep"):
            small.fresh()
            order = small.order(NO_REPEAT)
            writer = small.writer()
            plan = writer.plan(order)
            small.plex.arm()
            small.plex.between = {number: outside}
            result = writer.execute(order, plan, lambda _session: None, PlaylistControls())
            where = (number, choice, result, small.songs)
            guest = ["99"] if what == "adds" else []
            if result.status == "applied":
                # It came after the last look, so it is somebody's newer change.
                assert set(small.songs) >= {*wanted[:-1], *guest} - {wanted[-1]}, where
                break
            assert guest == [song for song in small.songs if song == "99"], where
            if result.status == "refused":
                assert "Nothing in the playlist was changed." in result.message, where
                small.tidy(result.message, result.help)
                break
            assert result.status == "interrupted", where
            settled = small.settle(order.change_id, choice)
            if settled.status == "refused":
                assert choice == "continue" and settled.choices == ("put_back", "keep"), settled
                assert not guest or "Guest" in settled.message
                settled = small.settle(order.change_id, "put_back")
            if settled.status == "undone":
                untouched = "Nothing in the playlist was changed." in settled.message
                assert untouched or small.songs == [*SONGS, *guest], (where, settled)
            elif settled.status == "applied":
                # A song that somebody took out of a page in that moment looks as if Plex had not
                # taken it. It is named, and the copy has it.
                named = [song for song in wanted if f"Song {song} by" in settled.message]
                assert len(named) <= 1 and (not named or what == "removes"), (where, settled)
                left = [song for song in wanted if song not in named]
                assert small.songs in (wanted, left), (where, settled)
            else:
                assert settled.status == "kept", (where, settled)
            assert guest == [song for song in small.songs if song == "99"], where
            small.tidy(settled.message)


# ---- what stands in the way ---------------------------------------------------------------------
def test_an_unfinished_change_comes_first(small: World) -> None:
    change_id = _half(small)
    blocked = small.writer().plan(small.order([2, 1, 0])).blocked
    assert blocked is not None and (blocked.code, blocked.change_id) == ("open_change", change_id)
    older = small.writer().changes(50)[1]
    assert older.state == "done"
    # The open ones are in the list even when no newest one is asked for.
    assert [one.change_id for one in small.writer().changes(0)] == [change_id]
    refused = small.writer().settle(older.change_id, "undo", PlaylistControls())
    assert refused.status == "refused" and "Finish the change" in refused.message


@pytest.mark.parametrize("there", [True, False])
def test_keep_needs_no_plex_and_names_the_copy(small: World, there: bool) -> None:
    change_id = _half(small)
    small.plex.arm(None if there else (0, "down"))
    kept = small.writer().settle(change_id, "keep", PlaylistControls())
    copy = next(row for row in small.plex.lists.values() if "BeatNeat copy" in row.title)
    said = "stays in Plex" if there else "may still be in Plex"
    assert kept.status == "kept" and f"playlist {copy.title} {said}" in kept.message, kept
    assert sorted(copy.songs) == sorted(SONGS)
    change = small.writer().change(change_id)
    assert change is not None and change.state == "closed" and copy.title in change.message


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_songs_that_plex_lost_are_named_before_they_are_left_out(small: World, choice: Any) -> None:
    change_id = _half(small)
    del small.plex.library["12"]
    for row in small.plex.lists.values():
        row.rows = [entry for entry in row.rows if entry[1] != "12"]
    first = small.writer().settle(change_id, choice, PlaylistControls())
    assert first.status == "interrupted" and "Song 12 by The Lanterns" in first.message
    assert small.songs == ["16", "15", "14"]
    again = small.writer().settle(change_id, choice, PlaylistControls())
    wanted = [SONGS[n] for n in NO_REPEAT] if choice == "continue" else SONGS
    assert again.status == ("applied" if choice == "continue" else "undone"), again
    assert small.songs == [song for song in wanted if song != "12"]
    assert "Song 12" in again.message
    # The copy lost a song too, so it is not the one BeatNeat checked. It stays, and has a name.
    small.tidy(again.message)


def _carry(world: World, song: str, new: str | None = None) -> None:
    """The file of ``song`` moved; with ``new`` its new song is in the playlist already."""

    store = PlexPlaylistCarryStore(world.factory)
    member = PlaylistMembership(world.key, "Evening Drive", 1, 0, song, None, (), ())
    carry = uuid4().hex
    old, there = f"C:\\Music\\{song}.flac", f"C:\\Music\\New\\{song}.flac"
    store.append(
        NewPlexPlaylistCarryEvent(
            carry,
            "CAPTURED",
            "Moved.",
            source_path=old,
            successor_path=there,
            playlist_key=world.key,
            details={"membership": member.document()},
        )
    )
    if new is not None:
        details = {"new_rating_key": new}
        store.append(NewPlexPlaylistCarryEvent(carry, "CARRIED", "Back.", details=details))


def test_a_song_that_is_still_on_its_way_back_waits(small: World) -> None:
    change_id = _half(small)
    _carry(small, "13")
    result = small.writer().settle(change_id, "continue", PlaylistControls())
    assert result.status == "refused" and "Sync with Plex" in result.help
    assert small.songs == ["16", "15", "14"]
    small.writer().settle(change_id, "keep", PlaylistControls())
    blocked = small.writer().plan(small.order([2, 1, 0])).blocked
    assert blocked is not None and blocked.code == "waiting_song"


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_song_whose_file_moved_is_followed(small: World, choice: Any) -> None:
    change_id = _half(small)
    del small.plex.library["13"]
    small.plex.library["77"] = "Song 13"
    for row in small.plex.lists.values():
        row.rows = [(entry, "77" if song == "13" else song) for entry, song in row.rows]
    _carry(small, "13", "77")
    result = small.writer().settle(change_id, choice, PlaylistControls())
    wanted = [SONGS[n] for n in NO_REPEAT] if choice == "continue" else SONGS
    assert result.status == ("applied" if choice == "continue" else "undone"), result
    assert small.songs == ["77" if song == "13" else song for song in wanted]


def _rule(small: World) -> None:
    """A saved rule fills the playlist."""

    with small.factory.begin() as session:
        song = InventoryRecordModel(
            path="C:\\Music\\a.mp3",
            normalized_path="c:\\music\\a.mp3",
            filename="a.mp3",
            discovered_at=datetime.now(UTC),
            size_bytes=1,
            modified_time_ns=1,
            status="ready",
        )
        session.add(song)
        session.flush()
        number = song.id
    rule = PlaylistRecipeInput(name="Drives", track_ids=(number,), playlist_key=small.key)
    PlaylistRecipeRepository(small.factory).save(rule, None)


def test_a_saved_rule_that_fills_the_playlist_is_named(small: World) -> None:
    change_id = _half(small)
    _rule(small)
    result = small.writer().settle(change_id, "continue", PlaylistControls())
    assert result.status == "applied"
    assert "The saved recipe Drives fills this playlist." in result.message
    # Only the rule can give it another order now.
    small.plex.lists[small.key].rows.pop()
    result = small.writer().settle(change_id, "undo", PlaylistControls())
    assert "changed since" in result.message and "arrange it again" not in result.message


def test_another_program_that_took_over_stops_this_one(small: World) -> None:
    """Two programs work on one change: the one that lost the right to write sends nothing."""

    small.fresh()
    order = small.order(NO_REPEAT)
    writer = small.writer()
    plan = writer.plan(order)
    small.plex.arm()

    def take_over() -> None:
        journal = PlexArrangeJournal(small.factory)
        head = journal.head(order.change_id)
        assert head is not None
        journal.close(head, {"phase": "closed", "kept": True, "left": []})

    small.plex.between = {9: take_over}
    sent = len(small.plex.writes)
    result = writer.execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "interrupted" and small.songs == SONGS
    # Another page of the copy at most, but nothing to the playlist.
    assert not [path for _method, path in small.plex.writes[sent:] if small.key in path]
    # The same when another BeatNeat holds the right to write.
    small.fresh()
    order = small.order(NO_REPEAT)

    def lost() -> None:
        raise WriterLeaseUnavailableError("Another BeatNeat program writes now.")

    other = PlexPlaylistWriter(small.factory, small.writer().connect, lost)
    sent = len(small.plex.writes)
    with pytest.raises(WriterLeaseUnavailableError):
        other.execute(order, other.plan(order), lambda _session: None, PlaylistControls())
    assert len(small.plex.writes) == sent and small.songs == SONGS


def test_a_trial_that_can_not_be_removed_is_named(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "SINGLE_LIMIT", 0)
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    real = PlexClient.delete_static_audio_playlist

    def delete(client: PlexClient, key: str) -> None:
        if "trial" in world.plex.lists[key].title:
            raise PlexIntegrationError("Plex refused to delete this playlist.")
        real(client, key)

    monkeypatch.setattr(PlexClient, "delete_static_audio_playlist", delete)
    result = world.apply(world.order(TURNED))
    trial = next(row for row in world.plex.lists.values() if "trial" in row.title)
    assert result.status == "applied" and world.songs == SONGS[::-1]
    assert f"could not remove its playlist {trial.title}." in result.message
    world.tidy(result.message)


def test_a_playlist_of_a_person_with_the_name_of_the_copy_is_not_touched(
    small: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy was asked for and its number never came; another one of that name is there."""

    small.fresh()
    order = small.order(NO_REPEAT)
    plan = small.writer().plan(order)
    title = own_title("copy", "Evening Drive", order.change_id, 0)
    own = small.plex.add(title, ["15"])
    small.plex.arm((6, "refused"))
    result = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert small.songs == SONGS or result.status == "applied"
    if result.status != "applied":
        result = small.writer().settle(order.change_id, "put_back", PlaylistControls())
    assert small.plex.lists[own].songs == ["15"]
    small.tidy(result.message, title)


# ---- through the service ------------------------------------------------------------------------
@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    forget_playlist_indexes()
    plex = FakePlexServer()
    settings = SimpleNamespace(plex_library_key="1", plex_windows_root=str(tmp_path))
    mapper = PlexPathMapper(str(tmp_path), "/music")
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "test-app"))) as service:
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, plex.client(), mapper))
        yield SimpleNamespace(plex=plex, service=service)
    forget_playlist_indexes()


def test_preview_apply_stop_and_undo_through_the_service(desk: Any) -> None:
    plex, invoke = desk.plex, desk.service.invoke
    key = plex.add("Evening Drive", [str(n) for n in range(1, 301)])
    asked = {"playlists": [f"plex:{key}"], "shuffle": True, "seed": 3, "include_order": True}
    row = invoke("library.playlists.arrange.preview", asked)["playlists"][0]
    assert row["status"] == "ready", row
    done = invoke(
        "library.playlists.arrange.execute", {"confirmation_ids": [row["confirmation_id"]]}
    )
    assert done["all_applied"], done
    change = done["playlists"][0]["change_id"]
    assert len(plex.lists) == 1 and sorted(map(int, plex.lists[key].songs)) == list(range(1, 301))
    assert plex.lists[key].songs != [str(n) for n in range(1, 301)]

    # The recipe history leaves it to the Playlists page. Activity shows it with its one Undo.
    assert invoke("plex.playlists.recipes.list", {})["changes"] == []
    with pytest.raises(ValueError, match="Playlists page"):
        invoke("plex.playlists.recipes.undo", {"change_id": change})
    shown = read_program_changes(desk.service.session_factory, limit=20)
    assert [(entry.source, entry.count, entry.before) for entry in shown] == [
        ("plex_arranged", 300, 300)
    ]
    assert shown[0].undo_operation == "library.playlists.arrange.undo"

    # A second change breaks off. It is there after the next start, and nowhere is an Undo.
    asked["seed"] = 4
    row = invoke("library.playlists.arrange.preview", asked)["playlists"][0]
    plex.arm((22, "down"))
    ask = {"confirmation_ids": [row["confirmation_id"]]}
    stopped = invoke("library.playlists.arrange.execute", ask)["playlists"][0]
    assert stopped["status"] == "interrupted", stopped
    plex.arm()
    recovered = recover_media_transactions(desk.service.session_factory)
    assert recovered is not None
    listed = invoke("library.playlists.arrange.changes", {})["changes"]
    assert listed[0]["state"] == "open"
    shown = read_program_changes(desk.service.session_factory, limit=20)
    assert shown[0].state == "open" and shown[0].undo_operation is None
    back = invoke(
        "library.playlists.arrange.resolve",
        {"change_id": listed[0]["change_id"], "choice": "put_back"},
    )
    assert back["status"] == "undone", back
    assert len(plex.lists) == 1
    result = invoke("library.playlists.arrange.undo", {"change_id": change})
    # The numbers of its entries are new, but the songs stand as the first change left them.
    assert result["status"] == "undone", result
    assert plex.lists[key].songs == [str(n) for n in range(1, 301)]


def test_ten_thousand_songs_take_pages_not_songs(world: World) -> None:
    """The commands and reads are counted, so a longer way than pages can't come back."""

    songs = [str(100_000 + n % 9_000) for n in range(10_000)]  # 1,000 songs stand twice
    world.fresh(songs)
    order = world.order(sorted(range(10_000), key=lambda place: (place * 7_919) % 10_007))
    wanted = [songs[int(place)] for place in _places(order)]
    plan = world.writer().plan(order)
    # A copy, emptying and filling, with the trial on a playlist of BeatNeat's own.
    assert plan.method == "refill" and plan.steps == 20_000
    start = len(world.plex.requests)
    result = world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "applied" and world.songs == wanted
    sent = [method for method, _path in world.plex.requests[start:]]
    writes = len(sent) - sent.count("GET")
    assert writes < 110 and len(sent) < 400, (writes, len(sent))
    world.tidy()
    heads = world.writer().changes(50)
    assert len(heads) == 1 and heads[0].choices == ("undo",)


def _places(order: ArrangeOrder) -> list[int]:
    place = {entry: number for number, (entry, _song) in enumerate(order.before)}
    return [place[entry] for entry in order.after]
