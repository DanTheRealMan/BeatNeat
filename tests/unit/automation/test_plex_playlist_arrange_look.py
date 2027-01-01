"""0.9.11: one step that Plex never answered may still arrive when its change has ended. Until then
everybody else waits, and then BeatNeat says what became of the playlist and how to mend it."""

from __future__ import annotations

import re
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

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
from tests.fake_plex_server import Crash

from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexUnavailableError,
    _http_error,
)
from beatneat.application.program_activity import read_program_changes
from beatneat.automation import plex_arrange_state as state
from beatneat.automation import plex_playlist_arrange as module
from beatneat.automation.plex_arrange_state import NEW_ORDER, NEW_THEN, OLD_THEN, UNCHANGED

UPTIME = state.uptime  # a World counts another time
HELD = r"may still do it\. Try again after \d\d:\d\d"
STEP = r"Plex may still carry it out until \d\d:\d\d"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A Plex where the songs are moved one by one."""

    made = new_world(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "_refills", lambda *_values: False)
    return made


@pytest.fixture
def small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return small_world(tmp_path, monkeypatch)


def _choose(world: World, change_id: str, choice: Any) -> Any:
    return world.writer().settle(change_id, choice, PlaylistControls())


def _late(
    world: World, after: Any, request: str, number: int = 1, start: str = ""
) -> tuple[str, Any]:
    """Apply an order. Plex doesn't answer the ``number``-th such request after ``start``. The
    change's ID, and what makes that step arrive."""

    world.fresh()
    order = world.order(after)
    sent = trace(world, order, world.writer().plan(order))
    first = sent.index(start)
    at = [place for place, what in enumerate(sent) if what == request and place > first][number - 1]
    world.fresh()
    order = world.order(after)
    plan = world.writer().plan(order)
    world.plex.arm((at, "late"))
    result = world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "interrupted" and world.plex._held is not None, result
    held, world.plex._held = world.plex._held, None
    world.plex.arm()
    return order.change_id, held[1]


def _no_answer(world: World) -> None:
    """The next page that goes into the playlist gets no answer."""

    real, sent = world.plex.answer, [0]

    def answer(method: str, url: str, *rest: Any) -> bytes:
        if method == "PUT" and f"/playlists/{world.key}/items" in url:
            sent[0] += 1
            if sent[0] == 1:
                world.plex.fault = (world.plex._count + 1, "late")
        return real(method, url, *rest)

    world.plex.answer = answer  # type: ignore[method-assign]


def _held(world: World) -> str:
    """Why nobody else may write the playlist now."""

    blocked = world.writer().plan(world.order(range(len(world.songs))[::-1])).blocked
    return "" if blocked is None else f"{blocked.reason} {blocked.help}"


def _message(world: World, change_id: str) -> str:
    change = world.writer().change(change_id)
    assert change is not None
    return change.message


# ---- what a late step did -----------------------------------------------------------------------
@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("end", ["put_back", "keep"])
def test_a_repeat_that_leaves_late_is_named_and_comes_back(
    world: World, end: str, early: bool
) -> None:
    """A second change would have taken the last one out, and the late step the first."""

    change_id, arrive = _late(world, NO_REPEAT, "DELETE")
    assert re.search(STEP, _choose(world, change_id, end).message)
    assert re.search(HELD, _held(world)) and re.search(STEP, _message(world, change_id))
    # Another playlist is free.
    other = world.key
    world.key = world.other
    assert _held(world) == ""
    world.key = other

    arrive()
    if not early:
        world.passed += timedelta(minutes=31)
    # The step is there, so there is nothing to wait for.
    assert _held(world) == "" and len(world.songs) == 6
    told = _message(world, change_id)
    assert "Plex carried out one of BeatNeat's steps late." in told and UNCHANGED not in told
    assert "The playlist lacks 1 repeat: Song 11 by The Lanterns." in told, told
    assert "You can put the old order back." in told
    rows = read_program_changes(world.factory, limit=10)
    assert any("The playlist lacks 1 repeat" in str(row) for row in rows)

    change = world.writer().change(change_id)
    assert change is not None and change.choices == ("put_back",)
    world.watch(SONGS)
    result = _choose(world, change_id, "put_back")
    assert result.status == "undone" and world.songs == SONGS, result
    assert result.change_id != change_id
    change = world.writer().change(change_id)
    assert change is not None and change.choices == ()
    assert "The old order was put back at" in change.message
    world.tidy()
    assert world.apply(world.order(TURNED)).status == "applied"


def test_a_song_that_is_gone_is_named(world: World) -> None:
    """The late step took out the last one, because a person had taken out the other."""

    change_id, arrive = _late(world, NO_REPEAT, "DELETE")
    assert _choose(world, change_id, "put_back").status == "undone"
    (first, second) = (row for row in world.plex.lists[world.key].rows if row[1] == "11")
    arrive()
    world.plex.lists[world.key].rows = [
        row for row in world.plex.lists[world.key].rows if row not in (first, second)
    ]
    assert re.search(HELD, _held(world))  # nobody knows whether it was that step
    world.passed += timedelta(minutes=31)
    assert _held(world) == ""
    told = _message(world, change_id)
    assert "The playlist lacks 1 song: Song 11 by The Lanterns." in told, told
    assert _choose(world, change_id, "put_back").status == "undone" and world.songs == SONGS


@pytest.mark.parametrize("looked", [True, False])
@pytest.mark.parametrize("end", ["put_back", "continue"])
def test_a_song_that_moves_late_is_named_and_goes_back(
    world: World, end: str, looked: bool
) -> None:
    change_id, arrive = _late(world, TURNED, "PUT", 3)
    ended = _choose(world, change_id, end)
    assert ended.status == ("undone" if end == "put_back" else "applied"), ended
    right = SONGS if end == "put_back" else SONGS[::-1]
    assert world.songs == right and re.search(STEP, ended.message)
    arrive()
    if world.songs == right:
        # It moved a song to where it stands already.
        world.passed += timedelta(minutes=31)
        assert _held(world) == "" and "Nothing in it has changed" in _message(world, change_id)
        return
    if looked or end == "put_back":
        assert _held(world) == ""
        told = _message(world, change_id)
        assert re.search(r"1 song stands in another place: Song 1\d by The Lanterns\.", told), told
        assert (OLD_THEN if end == "put_back" else NEW_THEN) in told and NEW_ORDER not in told
        way = "You can put" if end == "put_back" else "Undo puts"
        assert f"{way} the old order back." in told
    # What BeatNeat's own step did is no reason to refuse the Undo.
    result = _choose(world, change_id, "put_back" if end == "put_back" else "undo")
    assert result.status == "undone" and world.songs == SONGS, result
    assert _held(world) == "" and "may still" not in result.message


def test_each_end_of_a_change_has_a_look_of_its_own(small: World) -> None:
    """Continue ends it and a page comes late; then its Undo ends it, with another open step."""

    change_id, arrive = _late(small, NO_REPEAT, "PUT", start="clear")
    assert _choose(small, change_id, "continue").status == "applied"
    arrive()
    assert _held(small) == "" and len(small.songs) == 9
    told = _message(small, change_id)
    assert "The playlist has 3 songs more: Song 16 by" in told, told
    assert "Undo puts the old order back. To keep the order it has now, take out in Plex" in told

    small.plex._held = None
    _no_answer(small)
    stopped = _choose(small, change_id, "undo")
    assert stopped.status == "interrupted" and small.plex._held is not None, stopped
    small.plex._held = None
    ended = _choose(small, change_id, "put_back")
    assert ended.status == "undone" and small.songs == SONGS, ended
    assert re.search(STEP, _message(small, change_id)) and re.search(HELD, _held(small))
    small.passed += timedelta(minutes=31)
    assert _held(small) == "" and "has changed since" in _message(small, change_id)


def test_a_refused_undo_offers_a_new_order_only_when_one_may_begin(world: World) -> None:
    change_id, _arrive = _late(world, TURNED, "PUT", 3)
    assert _choose(world, change_id, "continue").status == "applied"
    world.plex.lists[world.key].rows.pop()
    waits, again = _choose(world, change_id, "undo"), "You can arrange it again as it is now."
    assert waits.status == "refused" and again not in waits.message and _held(world), waits
    world.passed += timedelta(minutes=31)
    free = _choose(world, change_id, "undo")
    assert free.status == "refused" and again in free.message and not _held(world), free


@pytest.mark.parametrize("newer", ["an order", "a song", "nothing"])
def test_putting_back_an_old_change_leaves_a_newer_order_alone(world: World, newer: str) -> None:
    """The button may be there for weeks. What somebody did since then stays, and is named."""

    change_id, arrive = _late(world, TURNED, "PUT", 3)
    assert _choose(world, change_id, "put_back").status == "undone"
    arrive()
    assert _held(world) == "" and world.songs != SONGS
    if newer == "an order":
        second = world.order([3, 0, 5, 1, 6, 2, 4])
        assert world.apply(second).status == "applied"
        said = "stand in other places: Song 1"
    elif newer == "a song":
        rows = world.plex.lists[world.key].rows
        world.plex.library["99"] = "Guest"
        world.plex.lists[world.key].rows = [
            *(row for row in rows if row[1] != "12"),
            (900_000, "99"),
        ]
        said = "The playlist lacks 1 song: Song 12 by The Lanterns. The playlist has 1 song more: "
        said += "Guest by The Lanterns."
    else:
        # In the meantime it had another order, and has other numbers now.
        rows = world.plex.lists[world.key].rows
        world.plex.lists[world.key].rows = [(entry + 5_000, song) for entry, song in rows]
        assert _choose(world, change_id, "put_back").status == "undone"
        assert world.songs == SONGS
        return
    songs, sent = world.songs, world.plex.writes_since(0)
    result = _choose(world, change_id, "put_back")
    assert result.status == "refused" and said in result.message, result
    assert "changed since BeatNeat looked at it" in result.message
    assert "You can arrange it again as it is now." in result.message
    assert world.songs == songs and world.plex.writes_since(0) == sent
    rows = world.plex.lists[world.key].rows
    world.plex.lists[world.key].rows = list(enumerate(SONGS, 6_000))
    again = _choose(world, change_id, "put_back")
    assert again.status == "refused" and "its old order again already" in again.message, again
    world.plex.lists[world.key].rows = rows
    if newer == "an order":
        # With the newer order undone, it is as BeatNeat found it.
        assert _choose(world, second.change_id, "undo").status == "undone"
        assert _choose(world, change_id, "put_back").status == "undone" and world.songs == SONGS


@pytest.mark.parametrize("before", ["_anew", "_put_back", "_began", "_arrange"])
def test_a_way_back_that_ends_at_its_start_can_be_taken_again(
    world: World, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    """BeatNeat ends in one of the moments before the first command to Plex."""

    change_id, arrive = _late(world, TURNED, "PUT", 3)
    assert _choose(world, change_id, "put_back").status == "undone"
    arrive()
    assert _held(world) == "" and world.songs != SONGS
    songs = world.songs

    def crash(*_values: Any) -> None:
        raise Crash

    with monkeypatch.context() as now, pytest.raises(Crash):
        now.setattr(module.PlexPlaylistWriter, before, crash)
        _choose(world, change_id, "put_back")
    writer = world.restart()
    assert world.songs == songs
    left = [change for change in writer.changes(9) if "put_back" in change.choices]
    # The new change when it was under way, otherwise the old one.
    new = [change for change in left if change.state == "open"]
    assert bool(new) == (before in {"_began", "_arrange"}) and left, left
    result = _choose(world, (new or left)[0].change_id, "put_back")
    assert result.status == "undone" and world.songs == SONGS, result
    assert not [change for change in writer.changes(9) if change.state == "open"]


def test_a_step_that_never_comes_ends_with_a_look(world: World) -> None:
    change_id, _arrive = _late(world, NO_REPEAT, "DELETE")
    assert _choose(world, change_id, "put_back").status == "undone"
    world.passed += timedelta(minutes=29)
    assert re.search(HELD, _held(world))
    world.passed += timedelta(minutes=2)
    sent = world.plex.writes_since(0)
    world.writer().look_again()
    change = world.writer().change(change_id)
    assert change is not None and change.choices == ()
    assert change.message.startswith(UNCHANGED) and "has changed since" in change.message
    assert _held(world) == "" and world.plex.writes_since(0) == sent


def test_a_song_from_somebody_else_does_not_end_the_wait(world: World) -> None:
    """It is no sign that the step has arrived, neither afterwards nor just before the end."""

    change_id, arrive = _late(world, NO_REPEAT, "DELETE")

    def add(song: str, entry: int) -> None:
        world.plex.library[song] = f"Guest {song}"
        world.plex.lists[world.key].rows.append((entry, song))

    pause = module.refill.pause
    try:
        module.refill.pause = lambda seconds: add("99", 900_000) if seconds == 10 else None
        stopped = _choose(world, change_id, "put_back")
    finally:
        module.refill.pause = pause
    assert stopped.status == "interrupted", stopped
    assert "Somebody changed the playlist just now. It has 8 songs" in stopped.message
    ended = _choose(world, change_id, "put_back")
    assert ended.status == "undone" and re.search(STEP, ended.message), ended
    add("98", 900_001)
    assert re.search(HELD, _held(world))
    arrive()
    world.passed += timedelta(minutes=31)
    assert _held(world) == "" and "lacks 1 repeat: Song 11" in _message(world, change_id)
    assert _choose(world, change_id, "put_back").status == "undone"
    assert world.songs == [*SONGS, "99", "98"]


@pytest.mark.parametrize("guest", ["99", "15"])
def test_an_unanswered_page_is_no_refusal(small: World, guest: str) -> None:
    """Somebody adds a song in the moment in which Plex doesn't answer a page. It may be one of the
    page."""

    small.fresh()
    order = small.order(NO_REPEAT)
    sent = trace(small, order, small.writer().plan(order))
    page = sent.index("PUT", sent.index("clear"))
    small.fresh()
    order = small.order(NO_REPEAT)
    plan = small.writer().plan(order)
    small.plex.arm((page, "late"))
    small.plex.library["99"] = "Guest"

    def add() -> None:
        small.plex.lists[small.key].rows.append((900_000, guest))

    small.plex.between = {page + 1: add}
    result = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    held, small.plex._held = small.plex._held, None
    assert result.status == "interrupted" and held is not None, result
    assert "did not take" not in result.message
    back = _choose(small, order.change_id, "put_back")
    assert back.status == "undone" and small.songs[:7] == SONGS, back
    assert small.songs[7:] == (["99"] if guest == "99" else [])
    assert re.search(STEP, back.message) and re.search(HELD, _held(small))
    held[1]()
    small.passed += timedelta(minutes=31)
    assert _held(small) == ""
    told = _message(small, order.change_id)
    assert "The playlist has 3 songs more: Song 16 by" in told, told
    assert "You can put the old order back." in told and "Take out" not in told
    # BeatNeat takes its own page out again, and leaves what somebody else added.
    back = _choose(small, order.change_id, "put_back")
    assert back.status == "undone" and small.songs[:7] == SONGS, back
    assert small.songs[7:] == (["99"] if guest == "99" else [])
    assert "so 3 songs stood in the playlist once more than before." in back.message
    assert ("that came in between" in back.message) == (guest == "99")


@pytest.mark.parametrize("guest", [False, True])
def test_a_page_that_comes_while_beatneat_works_is_its_own(
    small: World, monkeypatch: pytest.MonkeyPatch, guest: bool
) -> None:
    """It comes just before the end of the way back. BeatNeat doesn't take it for songs that
    somebody added, and takes it out."""

    change_id, arrive = _late(small, NO_REPEAT, "PUT", start="clear")

    def pause(seconds: float) -> None:
        if seconds == 10 and len(small.songs) == 7:
            arrive()
            if guest:
                small.plex.library["99"] = "Guest"
                small.plex.lists[small.key].rows.append((900_000, "99"))

    with monkeypatch.context() as now:
        now.setattr(module.refill, "pause", pause)
        stopped = _choose(small, change_id, "put_back")
    assert stopped.status == "interrupted" and len(small.songs) == (11 if guest else 10), stopped
    small.passed += timedelta(minutes=31)
    small.watch(SONGS)
    result = _choose(small, change_id, "put_back")
    assert result.status == "undone", result
    assert small.songs == ([*SONGS, "99"] if guest else SONGS)
    assert ("1 song that came in between" in result.message) == guest
    assert "so 3 songs stood in the playlist once more than before." in result.message
    small.tidy()


def test_a_late_page_that_fills_a_gap_is_known_by_its_places(small: World) -> None:
    """Its first song is one that the half-filled playlist still lacks, so only two are too many."""

    change_id, arrive = _late(small, NO_REPEAT, "PUT", start="clear")
    small.plex.library["500"] = "Guest"
    row = small.plex.lists[small.key]
    row.rows = list(enumerate(["11", "12", "13", "11", "14", "15", "500"], 7_000))
    arrive()
    assert small.songs[-4:] == ["500", "16", "15", "14"]
    result = _choose(small, change_id, "put_back")
    assert result.status == "undone" and small.songs == [*SONGS, "500"], result
    assert "At its end is 1 song that came in between." in result.message
    assert "so 2 songs stood in the playlist once more than before." in result.message


def test_a_single_late_song_may_be_somebody_elses(small: World) -> None:
    """Nobody can tell, so it stays, and BeatNeat says both."""

    small.fresh(["11", "12", "13", "14"])
    order = small.order([3, 2, 1, 0])
    sent = trace(small, order, small.writer().plan(order))
    pages = [
        place for place, what in enumerate(sent) if what == "PUT" and place > sent.index("clear")
    ]
    small.fresh(["11", "12", "13", "14"])
    order = small.order([3, 2, 1, 0])
    plan = small.writer().plan(order)
    small.plex.arm((pages[1], "late"))
    stopped = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    held, small.plex._held = small.plex._held, None
    assert stopped.status == "interrupted" and held is not None, stopped
    small.plex.lists[small.key].rows = list(enumerate(["11", "12", "13", "14"], 7_000))
    held[1]()
    result = _choose(small, order.change_id, "put_back")
    assert result.status == "undone" and small.songs == ["11", "12", "13", "14", "11"], result
    assert "At its end is 1 song that somebody added, or one of BeatNeat's steps late." in (
        result.message
    )


def test_continue_knows_a_late_page_of_its_own(
    small: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_id, arrive = _late(small, NO_REPEAT, "PUT", start="clear")

    def pause(seconds: float) -> None:
        if seconds == 10 and len(small.songs) == 6:
            arrive()

    with monkeypatch.context() as now:
        now.setattr(module.refill, "pause", pause)
        assert _choose(small, change_id, "continue").status == "interrupted"
    result = _choose(small, change_id, "continue")
    assert result.status == "refused" and "BeatNeat had not put" not in result.message, result
    assert "one of BeatNeat's steps late, so 3 songs are there once more: Song 1" in result.message
    assert _choose(small, change_id, "put_back").status == "undone" and small.songs == SONGS


def test_a_song_left_out_keeps_its_copy_after_the_look(small: World) -> None:
    change_id = half(small)
    small.plex.unwilling = {"12"}
    small.plex.arm()
    stopped = _choose(small, change_id, "put_back")
    assert stopped.status == "interrupted" and "Song 12 by The Lanterns" in stopped.message
    _no_answer(small)
    stopped = _choose(small, change_id, "put_back")
    assert stopped.status == "interrupted" and small.plex._held is not None, stopped
    small.plex._held = None
    result = _choose(small, change_id, "put_back")
    assert result.status == "undone" and re.search(STEP, result.message), result
    small.passed += timedelta(minutes=31)
    small.writer().look_again()
    told = _message(small, change_id)
    (copy,) = (row for row in small.plex.lists.values() if "BeatNeat copy" in row.title)
    assert "12" in copy.songs and "12" not in small.songs
    assert f"You can delete the copy {copy.title}" not in told and copy.title in told, told


# ---- a Plex that says no ------------------------------------------------------------------------
@pytest.mark.parametrize("code", [400, 404, 500])
@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_no_that_took_songs_out_is_told(
    small: World, monkeypatch: pytest.MonkeyPatch, code: int, choice: str
) -> None:
    small.fresh()
    real, path = small.plex.answer, f"/playlists/{small.key}/items"

    def answer(method: str, url: str, *rest: Any) -> bytes:
        if method == "DELETE" and url.partition("?")[0].endswith(path):
            del small.plex.lists[small.key].rows[3:]
            error = PlexIntegrationError(f"Plex rejected the request with HTTP {code}.")
            error.status = code
            raise error
        return real(method, url, *rest)

    small.watch(SONGS)
    order = small.order(TURNED)
    with monkeypatch.context() as now:
        now.setattr(small.plex, "answer", answer)
        result = small.apply(order)
    assert result.status == "interrupted" and len(small.songs) == 3, result
    for words in (result.message, _message(small, order.change_id)):
        assert "Nothing in the playlist was changed" not in words and "left alone" not in words
        assert "all songs of the old order into its copy" in words
    # Plex answered, so nothing is on its way.
    ended = _choose(small, order.change_id, choice)
    assert ended.status == ("applied" if choice == "continue" else "undone"), ended
    assert small.songs == (SONGS[::-1] if choice == "continue" else SONGS)


@pytest.mark.parametrize("answer", ["nothing", 400])
def test_a_trial_whose_repeat_is_refused_says_no(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    """Such a Plex can't take the repeats of a playlist back either, so the songs are moved."""

    world = new_world(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    real = world.plex.answer

    def no_repeats(method: str, url: str, *rest: Any) -> bytes:
        key = url.partition("/playlists/")[2].partition("/")[0]
        song = url.partition("metadata%2F")[2].partition("&")[0]
        if method == "PUT" and key in world.plex.lists and song in world.plex.lists[key].songs:
            if answer == "nothing":
                return b'{"MediaContainer": {}}'
            error = PlexIntegrationError(f"Plex rejected the request with HTTP {answer}.")
            error.status = answer
            raise error
        return real(method, url, *rest)

    monkeypatch.setattr(world.plex, "answer", no_repeats)
    first = world.apply(world.order(TURNED))
    assert first.status == "refused" and "one by one" in first.help, first
    assert world.songs == SONGS
    world.tidy()
    assert world.writer().plan(world.order(TURNED)).method == "moves"
    assert world.apply(world.order(TURNED)).status == "applied" and world.songs == SONGS[::-1]


@pytest.mark.parametrize("page", ["the repeat", "the new order"])
@pytest.mark.parametrize("trouble", [500, 503, "no answer"])
def test_a_plex_in_trouble_during_the_trial_is_asked_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trouble: Any, page: str
) -> None:
    """Only a clear no is remembered. An error may be over a minute later."""

    world = new_world(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    real, pages, filled = world.plex.answer, [0], 1 if page == "the repeat" else 2

    def answer(method: str, url: str, *rest: Any) -> bytes:
        if method == "PUT" and re.search(r"/items\?", url):
            pages[0] += 1
            if pages[0] > filled:
                if trouble == "no answer":
                    raise PlexUnavailableError("no response within 10 s", cause="timeout")
                raise _http_error(trouble)
        return real(method, url, *rest)

    with monkeypatch.context() as now:
        now.setattr(world.plex, "answer", answer)
        order = world.order(TURNED)
        first = world.apply(order)
    assert first.status in {"refused", "interrupted"} and world.songs == SONGS, first
    assert UNCHANGED in first.message and "This version of Plex" not in first.message
    if first.status == "interrupted":
        assert _choose(world, order.change_id, "put_back").status == "undone"
    assert world.writer().plan(world.order(TURNED)).method == "refill"
    assert world.apply(world.order(TURNED)).status == "applied" and world.songs == SONGS[::-1]


# ---- the wait -----------------------------------------------------------------------------------
@pytest.mark.parametrize("kept", [True, False])
@pytest.mark.parametrize("where", ["another computer", "after a restart"])
def test_short_calls_get_to_the_end_too(
    world: World, monkeypatch: pytest.MonkeyPatch, where: str, kept: bool
) -> None:
    """Every call is a new BeatNeat, which remembers only what the journal holds."""

    change_id, _arrive = _late(world, NO_REPEAT, "DELETE")
    if kept:
        assert _choose(world, change_id, "keep").status == "kept"
    if where == "another computer":
        monkeypatch.setattr(state, "_COMPUTER", "another one")
    else:
        monkeypatch.setattr(state, "uptime", lambda: world.running.total_seconds() - begin)
        begin = world.running.total_seconds()
    seen = []
    for minutes in (0, 10, 10, 9, 2):
        monkeypatch.setattr(state, "_WAITS", {})
        world.passed += timedelta(minutes=minutes)
        if kept:
            seen.append(re.search(HELD, _held(world)) is not None)
        else:
            world.writer().look_again()
            head = world.writer().journal.head(change_id)
            assert head is not None
            seen.append(state.pending_until(head.latest["facts"]) is not None)
    assert seen == [True, True, True, True, False]


def test_the_time_a_computer_sleeps_does_not_count() -> None:
    """A Plex on the same computer slept too."""

    assert 0 < UPTIME() <= time.monotonic() + 1
    before = UPTIME()
    time.sleep(0.05)
    assert 0.01 < UPTIME() - before < 5
