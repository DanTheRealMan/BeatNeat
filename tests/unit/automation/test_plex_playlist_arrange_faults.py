"""0.9.11: what a review of the Plex playlist writer found, one test for each fault.

The rule behind all of them: at every moment one playlist in Plex, which the journal names, holds
all songs. A copy only goes when the playlist proves complete."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing, suppress
from dataclasses import replace
from datetime import timedelta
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
    half,
    new_world,
    small_world,
    trace,
)
from tests.fake_plex_server import Crash, FakePlexServer, Fault

from beatneat.application import plex_playlist_refill as refill
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
)
from beatneat.automation import plex_playlist_arrange as module
from beatneat.automation.plex_arrange_state import UNCHANGED, Log
from beatneat.automation.plex_playlist_arrange import PlexPlaylistWriter
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarryStore,
)
from beatneat.domain.plex_playlist_carry import PlaylistMembership

WANTED = [SONGS[place] for place in NO_REPEAT]
GAP = "A song added to the playlist in Plex during these seconds may be missing."


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return new_world(tmp_path, monkeypatch)


@pytest.fixture
def small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return small_world(tmp_path, monkeypatch)


def _single(monkeypatch: pytest.MonkeyPatch) -> None:
    """From here on, everything goes by single steps, read back after every second one."""

    monkeypatch.setattr(module, "_refills", lambda *_values: False)
    monkeypatch.setattr(refill, "READ_EVERY", 2)


def _copy(world: World) -> Any:
    return next(row for row in world.plex.lists.values() if "BeatNeat copy" in row.title)


def _stop_at_end(world: World, change_id: str, run: Any) -> None:
    """BeatNeat ends just before it writes that the change is done."""

    real = Log.add

    def add(log: Log, events: Any, claim: Any = None) -> None:
        if events[-1][0] in {"EDITED", "UNDONE"} and log.change_id == change_id:
            raise Crash
        real(log, events, claim)

    with pytest.MonkeyPatch.context() as patch, suppress(Crash):
        patch.setattr(Log, "add", add)
        run()
    world.restart()


# ---- the emptying -------------------------------------------------------------------------------
@pytest.mark.parametrize("answer", ["done", "failed", "lost", "crash"])
@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_partly_emptied_playlist_keeps_its_copy(small: World, choice: Any, answer: str) -> None:
    """One old entry that is left doesn't make a playlist untouched."""

    small.fresh()
    order = small.order(NO_REPEAT)
    plan = small.writer().plan(order)
    if answer == "crash":
        sent = trace(small, order, plan).index("clear")
        small.fresh()
        order = small.order(NO_REPEAT)
        plan = small.writer().plan(order)
        small.plex.arm((sent, "crash_after"))
    small.plex.empties = 4
    small.plex.late = 10_000 if answer == "lost" else None
    small.plex.fails = answer == "failed"
    small.watch(SONGS)
    with suppress(Crash):
        result = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
        assert result.status == "interrupted" and UNCHANGED not in result.message
    small.plex.empties = small.plex.late = small.plex._waiting = None
    assert small.songs == SONGS[4:] and _copy(small).songs == SONGS
    change = small.restart().change(order.change_id)
    assert change is not None and change.state == "open"
    assert UNCHANGED not in change.message and _copy(small).title in change.message
    small.plex.fails = False
    if answer == "failed":  # Plex said so, so nothing is on its way any more
        result = small.writer().settle(order.change_id, choice, PlaylistControls())
    else:
        result = small.settle(order.change_id, choice)
    assert small.songs == (WANTED if choice == "continue" else SONGS), result
    assert GAP in result.message  # the emptying was in an earlier start
    small.tidy()


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_an_emptying_may_arrive_long_after_its_timeout(small: World, choice: Any) -> None:
    """Plex did not answer in time, showed the old list, and emptied it at any later moment."""

    seen = set()
    for after in (1, 3, 9, 25, 10_000):
        small.fresh()
        order = small.order(NO_REPEAT)
        plan = small.writer().plan(order)
        small.plex.late = after
        small.watch(SONGS)
        result = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
        small.plex.late = None
        seen.add(result.status)
        if result.status == "applied":
            assert small.songs == WANTED
            continue
        assert result.status == "interrupted"
        assert re.search(r"Plex may still finish that until \d\d:\d\d\.", result.message)
        settled = small.writer().settle(order.change_id, choice, PlaylistControls())
        if settled.status == "refused":
            assert "Choose this again after" in settled.help
            assert _copy(small).title in settled.message and _copy(small).songs == SONGS
            small.plex.finish_emptying()
            assert small.songs == []
            settled = small.writer().settle(order.change_id, choice, PlaylistControls())
        assert small.songs == (WANTED if choice == "continue" else SONGS), (after, settled)
        small.tidy()
    assert seen == {"applied", "interrupted"}


def test_an_emptying_that_plex_called_done_may_come_late_too(small: World) -> None:
    """Plex answered at once, and went on to show the old list."""

    small.fresh()
    order = small.order(NO_REPEAT)
    small.plex.empties = 0
    small.watch(SONGS)
    result = small.apply(order)
    small.plex.empties = None
    assert result.status == "interrupted" and UNCHANGED not in result.message
    waits = small.writer().settle(order.change_id, "put_back", PlaylistControls())
    assert waits.status == "refused" and _copy(small).songs == SONGS
    small.plex.lists[small.key].rows.clear()
    result = small.settle(order.change_id, "put_back")
    assert result.status == "undone" and small.songs == SONGS
    small.tidy()


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_an_emptying_that_never_came_is_over_after_a_while(small: World, choice: Any) -> None:
    small.fresh()
    order = small.order(NO_REPEAT)
    small.plex.late = 10_000
    assert small.apply(order).status == "interrupted"
    small.plex.late = small.plex._waiting = None
    # Keep closes it at once. Another change of this playlist still has to wait.
    sent = len(small.plex.writes)
    refused = small.writer().settle(order.change_id, choice, PlaylistControls())
    assert refused.status == "refused" and len(small.plex.writes) == sent
    result = small.settle(order.change_id, choice)
    if choice == "put_back":
        assert UNCHANGED in result.message and small.songs == SONGS
        # Only the time says that nothing comes any more. The copy costs nothing, so it stays.
        assert _copy(small).songs == SONGS
    else:
        assert result.status == "applied" and small.songs == WANTED
    small.tidy(result.message)


def test_keep_says_that_plex_may_still_empty_the_playlist(small: World) -> None:
    small.fresh()
    order = small.order(NO_REPEAT)
    small.plex.late = 10_000
    small.apply(order)
    small.plex.late = None
    kept = small.writer().settle(order.change_id, "keep", PlaylistControls())
    assert kept.status == "kept" and "Plex may still empty it" in kept.message
    small.tidy(kept.message)
    blocked = small.writer().plan(small.order(TURNED)).blocked
    assert blocked is not None and "may still do it" in blocked.reason
    small.passed += timedelta(minutes=31)
    assert small.writer().plan(small.order(TURNED)).blocked is None


def test_an_emptying_that_was_never_sent_leaves_no_doubt(small: World) -> None:
    """Plex was not there, or refused: nothing is on its way, and nothing was changed."""

    small.fresh()
    order = small.order(NO_REPEAT)
    sent = trace(small, order, small.writer().plan(order)).index("clear")
    small.fresh()
    order = small.order(NO_REPEAT)
    plan = small.writer().plan(order)
    small.plex.arm((sent, "down"))
    result = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "interrupted"
    small.restart()
    result = small.writer().settle(order.change_id, "put_back", PlaylistControls())
    assert UNCHANGED in result.message and small.songs == SONGS
    small.tidy()


def test_the_answer_names_the_seconds_nobody_can_see(small: World) -> None:
    small.fresh()
    order = small.order(NO_REPEAT)
    writer = small.writer()
    small.plex.arm()
    result = writer.execute(order, writer.plan(order), lambda _session: None, PlaylistControls())
    assert GAP in result.message
    # The last thing before the emptying is a look at the whole playlist.
    items = f"/playlists/{small.key}/items"
    at = small.plex.requests.index(("DELETE", items))
    assert small.plex.requests[at - 1] == ("GET", items)
    small.fresh([str(20 + number) for number in range(5)])
    moved = small.order([1, 0, 2, 3, 4], "Evening Drive 2")
    assert GAP not in small.apply(moved).message


# ---- the copies ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fault", ["crash_before", "crash_after", "refused", "lost", "down", "failed"]
)
def test_an_old_copy_only_goes_when_the_playlist_is_whole(small: World, fault: Fault) -> None:
    """Somebody added a song to the half-filled playlist, and Put back breaks off anywhere."""

    def stopped() -> str:
        change_id = half(small)
        small.plex.library["99"] = "Guest"
        small.plex.lists[small.key].rows.append((900_000, "99"))
        small.plex.arm()
        return change_id

    done = small.writer().settle(stopped(), "put_back", PlaylistControls())
    assert done.status == "undone" and small.songs == [*SONGS, "99"]
    for number in range(1, small.plex._count + 1):
        change_id = stopped()
        small.watch(SONGS)
        small.plex.arm((number, fault))
        with suppress(Crash, PlexIntegrationError):
            small.writer().settle(change_id, "put_back", PlaylistControls())
        change = small.restart().change(change_id)
        assert change is not None
        if change.state == "open":
            result = small.settle(change_id, "put_back")
            assert result.status == "undone", (number, result)
            small.tidy(result.message)
        assert small.songs == [*SONGS, "99"], (number, change)


def test_a_copy_on_its_way_out_is_not_named_again(small: World) -> None:
    """BeatNeat ended just when it had removed the copy. Put back makes another one."""

    def stopped() -> str:
        small.fresh()
        order = small.order(NO_REPEAT)
        plan = small.writer().plan(order)
        paths = [f"/playlists/{key}" for key in (small.key, small.other)]
        small.plex.arm()
        small.plex.check = lambda: None
        start = len(small.plex.requests)
        real = small.plex._do

        def end(method: str, path: str, *rest: Any) -> dict[str, Any]:
            done = real(method, path, *rest)
            if method == "DELETE" and path.count("/") == 2 and path not in paths:
                raise Crash
            return done

        with pytest.MonkeyPatch.context() as patch, pytest.raises(Crash):
            patch.setattr(small.plex, "_do", end)
            small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
        assert len(small.plex.requests) > start and small.songs == WANTED
        small.restart()
        return order.change_id

    done = small.writer().settle(stopped(), "put_back", PlaylistControls())
    assert done.status == "undone" and small.songs == SONGS
    for number in range(1, small.plex._count + 1):
        change_id = stopped()
        small.watch(SONGS)
        small.plex.arm((number, "crash_after"))
        with suppress(Crash):
            small.writer().settle(change_id, "put_back", PlaylistControls())
        change = small.restart().change(change_id)
        assert change is not None
        named = re.findall(r"copy (Evening Drive \(BeatNeat copy .*?\))", change.message)
        if "it removed its copy" not in change.message:
            there = [row.title for row in small.plex.lists.values()]
            assert all(title in there for title in named), (number, change, there)
        if change.state == "open":
            small.settle(change_id, "keep")


def test_a_copy_that_somebody_changed_is_not_trusted(small: World) -> None:
    change_id = half(small)
    copy = _copy(small)
    del copy.rows[1]  # the only 12 in Plex
    result = small.settle(change_id, "put_back")
    assert result.status == "undone" and small.songs == SONGS
    small.tidy(result.message)
    assert copy.title in result.message and "Somebody else changed it." in result.message


# ---- sentences ----------------------------------------------------------------------------------
def test_undo_without_the_playlist_names_no_copy_and_no_dead_end(small: World) -> None:
    change = small.writer().changes(1)[0]
    del small.plex.lists[small.key]
    result = small.writer().settle(change.change_id, "undo", PlaylistControls())
    assert result.status == "refused" and result.choices == ()
    assert "copy" not in f"{result.message} {result.help}"


def test_a_half_filled_playlist_is_never_called_unchanged(small: World) -> None:
    change_id = half(small)
    del small.plex.library["12"]
    for row in small.plex.lists.values():
        row.rows = [entry for entry in row.rows if entry[1] != "12"]
    result = small.writer().settle(change_id, "continue", PlaylistControls())
    change = small.writer().change(change_id)
    assert change is not None and result.status == "interrupted"
    for words in (result.message, change.message):
        assert UNCHANGED not in words and "Nothing" not in words, words


@pytest.mark.parametrize("way", ["refill", "moves"])
def test_a_stop_after_the_last_step_tells_what_is_true(
    small: World, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    if way == "moves":
        _single(monkeypatch)
    small.fresh()
    order = small.order(NO_REPEAT)
    _stop_at_end(small, order.change_id, lambda: small.apply(order))
    change = small.writer().change(order.change_id)
    assert change is not None and change.state == "open" and small.songs == WANTED
    assert "None" not in change.message and "new order" in change.message
    kept = small.writer().settle(order.change_id, "keep", PlaylistControls())
    assert "stays in Plex" not in kept.message, kept
    small.tidy()


@pytest.mark.parametrize("choice", ["continue", "put_back", "undo"])
def test_a_renamed_playlist_is_found_by_its_number(small: World, choice: Any) -> None:
    if choice == "undo":
        small.fresh()
        order = small.order(NO_REPEAT)
        assert small.apply(order).status == "applied"
        change_id = order.change_id
    else:
        change_id = half(small)
    small.plex.lists[small.key].title = "Night Drive"
    result = small.settle(change_id, choice)
    assert small.songs == (WANTED if choice == "continue" else SONGS), result
    assert small.plex.lists[small.key].title == "Night Drive" and "Night Drive" in result.message
    small.tidy(result.message)


@pytest.mark.parametrize("choice", ["continue", "put_back", "undo"])
def test_a_new_address_of_the_same_plex_is_the_same_plex(small: World, choice: Any) -> None:
    change_id = small.writer().changes(1)[0].change_id if choice == "undo" else half(small)
    client = PlexClient("https://10.0.0.9:32400", token="t", transport=small.plex.answer)
    moved = PlexPlaylistWriter(small.factory, lambda: (None, client, None))  # type: ignore[arg-type, return-value]
    if choice != "undo":
        blocked = moved.plan(small.order([0, 2, 1])).blocked
        assert blocked is not None and blocked.change_id == change_id
    result = moved.settle(change_id, choice, PlaylistControls())
    assert small.songs == (WANTED if choice == "continue" else SONGS), result
    # Another Plex at the old address is another Plex.
    small.plex.machine = "server-2"
    change_id = small.writer().changes(1)[0].change_id
    if choice == "continue":
        result = small.writer().settle(change_id, "undo", PlaylistControls())
        assert result.status == "refused" and "another Plex server" in result.message


# ---- what somebody else does meanwhile ----------------------------------------------------------
@pytest.mark.parametrize("what", ["removes", "repeats", "adds", "moves"])
@pytest.mark.parametrize("way", ["refill", "moves"])
def test_a_change_during_the_trial_stops_this_one(
    world: World, monkeypatch: pytest.MonkeyPatch, way: str, what: str
) -> None:
    monkeypatch.setattr(refill, "PLAYLIST_APPEND_PAGE", 3)
    refills = way == "refill"
    monkeypatch.setattr(module, "_refills", lambda _s, _w, commands: refills and commands > 0)
    order = world.order(TURNED)
    first = trace(world, order, world.writer().plan(order))
    world.plex.machine = "server-2"  # so that the trial is made again
    world.fresh()
    order = world.order(TURNED)
    plan = world.writer().plan(order)
    now: list[str] = []

    def outside() -> None:
        rows = world.plex.lists[world.key].rows
        if what == "removes":
            rows.pop()
        elif what == "repeats":
            rows.append((900_001, "15"))
        elif what == "adds":
            world.plex.library["99"] = "Guest"
            rows.append((900_000, "99"))
        else:
            rows.insert(0, rows.pop())
        now.extend(world.songs)

    # In the middle of the trial; without one, just after the comparison with the preview.
    number = first.index("POST") + 3 if refills else first.index("PUT") - 2
    world.plex.arm()
    world.plex.between = {number: outside}
    result = world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "refused" and "Somebody else changed" in result.message, result
    assert UNCHANGED in result.message and world.songs == now
    world.tidy(result.message)


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_continue_leaves_the_order_of_a_person_alone(
    small: World, monkeypatch: pytest.MonkeyPatch, choice: Any
) -> None:
    """Between two starts somebody sorted the half-moved playlist by hand."""

    _single(monkeypatch)
    small.fresh()
    order = small.order(TURNED)
    writer = small.writer()
    plan = writer.plan(order)
    small.plex.arm((9, "crash_after"))
    with pytest.raises(Crash):
        writer.execute(order, plan, lambda _session: None, PlaylistControls())
    small.restart()
    rows = small.plex.lists[small.key].rows
    rows.insert(0, rows.pop())
    rows.insert(0, rows.pop(3))
    own = small.songs
    result = small.writer().settle(order.change_id, choice, PlaylistControls())
    if choice == "continue":
        assert result.status == "refused" and result.choices == ("put_back", "keep")
        assert small.songs == own
    else:
        assert result.status == "undone" and small.songs == SONGS


# ---- songs and answers that Plex does not give --------------------------------------------------
def test_errors_in_the_trial_do_not_decide_for_good(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The change goes by single steps this time, and the next one tries again."""

    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    real, left = world.plex.answer, [3]

    def answer(method: str, url: str, *rest: Any) -> bytes:
        if method == "PUT" and left[0]:
            left[0] -= 1
            error = PlexIntegrationError("Plex rejected the request with HTTP 500.")
            error.status = 500
            raise error
        return real(method, url, *rest)

    monkeypatch.setattr(world.plex, "answer", answer)
    order = world.order(TURNED)
    result = world.apply(order)
    assert result.status in {"applied", "refused"}, result
    assert result.status == "applied" or UNCHANGED in result.message
    world.tidy(result.message)
    back = world.songs == SONGS
    order = world.order(TURNED)
    assert world.writer().plan(order).method == "refill"
    assert world.apply(order).status == "applied"
    assert world.songs == (SONGS[::-1] if back else SONGS)


@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_song_that_plex_does_not_take_is_named_and_left_out(
    small: World, choice: Any, whole: bool
) -> None:
    """Plex still lists it, but adds it to no playlist. Every way must come to an end."""

    change_id = half(small)
    small.plex.unwilling.add("12")
    small.plex.all_or_nothing = whole
    small.watch(SONGS)
    first = small.settle(change_id, choice)
    assert first.status == "interrupted" and "Song 12 by The Lanterns" in first.message
    assert "did not take" in first.message
    again = small.settle(change_id, choice)
    wanted = WANTED if choice == "continue" else SONGS
    assert again.status == ("applied" if choice == "continue" else "undone"), again
    assert small.songs == [song for song in wanted if song != "12"]
    # It is still in the copy, so the copy stays and says why.
    copy = _copy(small)
    assert copy.songs == SONGS and copy.title in again.message
    assert "Song 12" in again.message and "no longer has" not in again.message


def test_a_song_that_leaves_once_and_stays_once_is_not_given_up(small: World) -> None:
    """Its repeat was confirmed to leave. The copy still is the only place that holds the song."""

    small.fresh(["11", "12", "13", "12"])
    order = small.order([2, 0, 1])  # 12 comes last, and its repeat leaves
    small.plex.late = 10_000
    small.apply(order)
    small.plex.late = None
    small.later()
    small.plex.unwilling.add("12")
    assert small.settle(order.change_id, "continue").status == "interrupted"
    result = small.settle(order.change_id, "continue")
    assert result.status == "applied" and small.songs == ["13", "11"]
    assert "12" in _copy(small).songs and _copy(small).title in result.message


@pytest.mark.parametrize("way", ["refill", "moves"])
def test_a_repeat_under_another_number_leaves_and_comes_back(
    small: World, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """Plex has one song twice, and both stand in the playlist: 77 is a repeat of 11."""

    if way == "moves":
        _single(monkeypatch)
    small.fresh(["11", "12", "77", "13"])
    order = small.order([3, 1, 0, 2])
    order = replace(order, after=order.after[:3], leaves=((order.after[3], order.after[2]),))
    result = small.apply(order)
    assert result.status == "applied" and small.songs == ["13", "12", "11"], result
    small.tidy()
    back = small.settle(order.change_id, "undo")
    assert back.status == "undone" and small.songs == ["11", "12", "77", "13"]
    small.tidy()


def test_a_song_that_goes_into_no_copy_is_moved_one_by_one(small: World) -> None:
    """Without a whole copy the playlist is never emptied, so it is arranged by single steps."""

    small.fresh()
    small.plex.unwilling.add("12")
    order = small.order(NO_REPEAT)
    items = f"/playlists/{small.key}/items"
    start = len(small.plex.requests)
    result = small.apply(order)
    assert result.status == "applied" and small.songs == WANTED and GAP not in result.message
    assert ("DELETE", items) not in small.plex.requests[start:]
    small.tidy(result.message)
    back = small.settle(order.change_id, "undo")
    assert small.songs == [*SONGS] or "Song 12" in back.message, back


@pytest.mark.parametrize("way", ["refill", "moves"])
def test_a_playlist_of_another_user_stays_as_it_is(
    small: World, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    """Plex shows it, but refuses every change to it."""

    if way == "moves":
        _single(monkeypatch)
    small.fresh()
    small.plex.foreign.add(small.key)
    order = small.order(TURNED)
    result = small.apply(order)
    assert result.status == "refused" and UNCHANGED in result.message, result
    assert small.songs == SONGS
    small.tidy(result.message)
    change = small.writer().change(order.change_id)
    assert change is not None and change.state == "closed"


# ---- beside other tools -------------------------------------------------------------------------
def _moved(world: World, song: str, new: str, playlist: str, *, carried: bool) -> None:
    """The file of ``song`` moved. ``carried``: its new song is back in this playlist."""

    store = PlexPlaylistCarryStore(world.factory)
    title = world.plex.lists[playlist].title
    member = PlaylistMembership(playlist, title, 1, 0, song, None, (), ())
    carry = uuid4().hex
    store.append(
        NewPlexPlaylistCarryEvent(
            carry,
            "CAPTURED",
            "Moved.",
            source_path=f"C:\\Music\\{song}.flac",
            successor_path=f"C:\\Music\\New\\{song}.flac",
            playlist_key=playlist,
            details={"membership": member.document()},
        )
    )
    rows = world.plex.lists[playlist].rows
    if carried:
        details = {"new_rating_key": new}
        store.append(NewPlexPlaylistCarryEvent(carry, "CARRIED", "Back.", details=details))
        rows[:] = [(entry, new if key == song else key) for entry, key in rows]
    else:
        rows[:] = [row for row in rows if row[1] != song]


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_file_that_moves_during_a_change_is_followed_through_the_copy(
    small: World, choice: Any
) -> None:
    """The half-filled playlist lacks the song still: only the copy tells of its new number."""

    change_id = half(small)
    copy = next(key for key, row in small.plex.lists.items() if "BeatNeat copy" in row.title)
    del small.plex.library["12"]
    small.plex.library["77"] = "Song 12"
    _moved(small, "12", "77", copy, carried=False)
    waits = small.writer().settle(change_id, choice, PlaylistControls())
    assert waits.status == "refused" and "Sync with Plex" in waits.help
    small.plex.lists[copy].rows.insert(1, (900_002, "12"))
    _moved(small, "12", "77", copy, carried=True)
    for carry in PlexPlaylistCarryStore(small.factory).open_carries():
        PlexPlaylistCarryStore(small.factory).append(
            NewPlexPlaylistCarryEvent(
                carry.carry_id, "CARRIED", "Back.", details={"new_rating_key": "77"}
            )
        )
    result = small.settle(change_id, choice)
    wanted = WANTED if choice == "continue" else SONGS
    assert small.songs == ["77" if song == "12" else song for song in wanted], result
    small.tidy(result.message)


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_file_that_moves_between_single_steps_is_followed(
    small: World, monkeypatch: pytest.MonkeyPatch, choice: Any
) -> None:
    _single(monkeypatch)
    small.fresh()
    order = small.order(TURNED)
    writer = small.writer()
    plan = writer.plan(order)
    small.plex.arm((9, "crash_after"))
    with pytest.raises(Crash):
        writer.execute(order, plan, lambda _session: None, PlaylistControls())
    small.restart()
    del small.plex.library["13"]
    small.plex.library["77"] = "Song 13"
    _moved(small, "13", "77", small.key, carried=True)
    result = small.settle(order.change_id, choice)
    wanted = SONGS[::-1] if choice == "continue" else SONGS
    assert small.songs == ["77" if song == "13" else song for song in wanted], result
    if choice == "continue":
        assert small.settle(order.change_id, "undo").status == "undone"
        assert small.songs == ["77" if song == "13" else song for song in SONGS]


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    plex = FakePlexServer()
    settings = SimpleNamespace(
        plex_library_key="1",
        plex_windows_root=str(tmp_path),
        plex_playlist_repeat_write_enabled=True,
        plex_playlist_repeat_keep="first",
    )
    mapper = PlexPathMapper(str(tmp_path), "/music")
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "test-app"))) as service:
        monkeypatch.setattr(service, "_configured_plex", lambda: (settings, plex.client(), mapper))
        monkeypatch.setattr(service, "_settings", lambda: settings)
        yield SimpleNamespace(plex=plex, service=service)


def test_an_older_undo_leaves_a_refilled_playlist_alone(
    desk: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plex repeats took a repeat out, then the playlist was refilled: its entries have new
    numbers, so the older Undo can't find its places. It must say so and send nothing."""

    plex, invoke = desk.plex, desk.service.invoke
    key = plex.add("Evening Drive", ["11", "12", "13", "11", "14", "15"])
    asked = {"playlist_key": key}
    test = invoke("plex.playlists.repeats.verify.preview", asked)
    ask = {**asked, "confirmation_id": test["confirmation_id"]}
    invoke("plex.playlists.repeats.verify.execute", ask)
    preview = invoke("plex.playlists.repeats.preview", asked)
    ready = invoke("plex.playlists.repeats.prepare", {**asked, "plan_id": preview["plan_id"]})
    ask = {**asked, "confirmation_id": ready["confirmation_id"]}
    done = invoke("plex.playlists.repeats.execute", ask)
    assert plex.lists[key].songs == ["11", "12", "13", "14", "15"]

    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    order = {"playlists": [f"plex:{key}"], "shuffle": True, "seed": 3}
    row = invoke("library.playlists.arrange.preview", order)["playlists"][0]
    ask = {"confirmation_ids": [row["confirmation_id"]]}
    applied = invoke("library.playlists.arrange.execute", ask)["playlists"][0]
    assert applied["status"] == "applied" and GAP in applied["message"]
    for back in (False, True):
        if back:
            # Even with its old order back, the entries are others.
            undo = {"change_id": applied["change_id"]}
            assert invoke("library.playlists.arrange.undo", undo)["status"] == "undone"
        rows, sent = list(plex.lists[key].rows), len(plex.writes)
        with pytest.raises(ValueError, match="changed"):
            invoke("plex.playlists.repeats.undo", {"change_id": done["change_id"]})
        assert plex.lists[key].rows == rows and len(plex.writes) == sent


# ---- many songs ---------------------------------------------------------------------------------
@pytest.mark.parametrize("newer", [False, True])
def test_putting_ten_thousand_songs_back_takes_pages_too(world: World, newer: bool) -> None:
    """Also when Plex was updated since: the new version is tried, and not given up on."""

    songs = [str(100_000 + number % 9_000) for number in range(10_000)]
    places = sorted(range(10_000), key=lambda place: (place * 7_919) % 10_007)
    world.fresh(songs)
    order = world.order(places)
    writer = world.writer()
    plan = writer.plan(order)

    # Read windows and verification requests vary. Disconnect on a checked part of
    # the original playlist, independently of the number of requests its copy took.
    def disconnect() -> None:
        if len(world.plex.lists[world.key].rows) == 5_000 and world.plex.requests[-1][0] == "GET":
            world.plex.check = lambda: None
            world.plex.arm((1, "down"))

    world.plex.check = disconnect
    result = writer.execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "interrupted" and 0 < len(world.songs) < 10_000, len(world.songs)
    if newer:
        world.plex.version = "1.43.0"
    world.restart()
    start = len(world.plex.requests)
    result = world.settle(order.change_id, "put_back")
    assert result.status == "undone" and world.songs == songs
    assert len(world.plex.requests) - start < 400
    world.tidy()
