"""0.9.11: what a second review of the Plex playlist writer found: ways that never come to an end,
and commands that Plex carries out later than anybody thinks."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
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

from beatneat.application import plex_playlist_refill as refill
from beatneat.application.activity_feed import _program_words
from beatneat.application.playlist_contract import PlaylistControls
from beatneat.application.program_activity import read_program_changes
from beatneat.automation import plex_arrange_state as state
from beatneat.automation import plex_playlist_arrange as module
from beatneat.automation.plex_arrange_state import UNCHANGED
from beatneat.ui.program_words import program_words

WANTED = [SONGS[place] for place in NO_REPEAT]
UNTIL = r"\d\d:\d\d( on \d+ [A-Z][a-z]+)?"
LATE = f"Plex may still carry it out until {UNTIL}."


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """Nobody knows yet what this Plex can do."""

    made = new_world(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "_refills", lambda _songs, _wanted, commands: commands > 0)
    monkeypatch.setattr(refill, "PLAYLIST_APPEND_PAGE", 3)
    return made


@pytest.fixture
def small(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return small_world(tmp_path, monkeypatch)


def _copy(world: World) -> Any:
    return next(row for row in world.plex.lists.values() if "BeatNeat copy" in row.title)


def _unfinished(world: World, *, comes: bool = False) -> str:
    """A change that stopped because Plex did not finish the emptying; its ID."""

    world.fresh()
    order = world.order(NO_REPEAT)
    world.plex.empties, world.plex.late = 0, 10_000
    result = world.apply(order)
    assert result.status == "interrupted" and world.songs == SONGS
    world.plex.empties = world.plex.late = None
    if not comes:
        world.plex._waiting = None
    return order.change_id


def _late(world: World, request: str, after: str = "", kind: Any = "late") -> tuple[str, Any]:
    """Apply an order. Plex doesn't answer the first ``request``, or the first one ``after``
    another. The change's ID and what Apply said."""

    world.fresh()
    order = world.order(NO_REPEAT)
    sent = trace(world, order, world.writer().plan(order))
    number = sent.index(request, sent.index(after))
    world.fresh()
    order = world.order(NO_REPEAT)
    plan = world.writer().plan(order)
    world.plex.arm((number, kind))
    result = world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert (kind == "late") == (world.plex._held is not None), world.plex.requests[-1]
    return order.change_id, result


def _choose(world: World, change_id: str, choice: Any) -> Any:
    return world.writer().settle(change_id, choice, PlaylistControls())


# ---- a Plex that can't empty a playlist ---------------------------------------------------------
@pytest.mark.parametrize("code", [400, 404, 405, 501])
def test_a_plex_that_cannot_empty_a_playlist_gets_single_steps(world: World, code: int) -> None:
    world.plex.cannot_empty = code
    order = world.order(TURNED)
    plan = world.writer().plan(order)
    assert plan.method == "refill"
    first = world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    # A person confirmed another way, so the next preview shows this one.
    assert first.status == "refused" and "one by one" in first.help and world.songs == SONGS
    world.tidy()
    assert world.writer().plan(world.order(TURNED)).method == "moves"
    assert world.apply(world.order(TURNED)).status == "applied" and world.songs == SONGS[::-1]
    # Another version may do it.
    world.plex.version, world.plex.cannot_empty = "1.43.0", None
    order = world.order(TURNED)
    assert world.writer().plan(order).method == "refill"
    assert world.apply(order).status == "applied" and world.songs == SONGS


@pytest.mark.parametrize("code", [408, 429, 500, 503])
def test_a_plex_in_trouble_decides_nothing(world: World, code: int) -> None:
    world.plex.cannot_empty = code
    order = world.order(TURNED)
    refused = world.apply(order)
    if refused.status == "interrupted":  # Plex was not there at all
        refused = _choose(world, order.change_id, "put_back")
    assert UNCHANGED in refused.message and world.songs == SONGS
    world.tidy()
    world.plex.cannot_empty = None
    order = world.order(TURNED)
    assert world.writer().plan(order).method == "refill"
    assert world.apply(order).status == "applied" and world.songs == SONGS[::-1]


@pytest.mark.parametrize("choice", ["continue", "put_back"])
@pytest.mark.parametrize("code", [405, 503])
def test_a_choice_has_a_way_after_plex_was_updated(small: World, choice: Any, code: int) -> None:
    change_id = half(small)
    small.plex.version, small.plex.cannot_empty = "2.0", code
    small.watch(SONGS)
    result = _choose(small, change_id, choice)
    assert result.status == ("applied" if choice == "continue" else "undone"), result
    assert small.songs == (WANTED if choice == "continue" else SONGS)
    small.tidy()


def test_only_the_real_playlist_cannot_be_emptied(small: World) -> None:
    """The trial went well, and then Plex says no: the songs are moved instead."""

    small.fresh()
    small.plex.cannot_empty = 405
    first = small.apply(small.order(NO_REPEAT))
    assert first.status == "refused" and UNCHANGED in first.message and small.songs == SONGS
    small.tidy()
    assert small.writer().plan(small.order(NO_REPEAT)).method == "moves"
    assert small.apply(small.order(NO_REPEAT)).status == "applied" and small.songs == WANTED


# ---- songs that Plex takes into no other playlist -----------------------------------------------
@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("refused", [{"11"}, {"12", "14"}, {"11", "12", "13", "14", "15"}])
def test_the_trial_takes_other_songs(world: World, refused: set[str], whole: bool) -> None:
    """A song that Plex refuses never leaves the playlist, and it doesn't stand in the way."""

    world.plex.unwilling, world.plex.all_or_nothing = set(refused), whole
    world.watch(SONGS)
    result = world.apply(world.order(TURNED))
    assert result.status == "applied" and world.songs == SONGS[::-1], result
    assert "one song at a time" in result.message
    assert all(f"Song {song} by The Lanterns" in result.message for song in refused)
    world.tidy()
    world.plex.unwilling = set()
    result = world.apply(world.order(TURNED))
    assert result.status == "applied" and world.songs == SONGS, result
    assert "Song" not in result.message


# ---- keep, while Plex may still empty the playlist ----------------------------------------------
def test_keep_says_until_when_the_copy_must_stay(small: World) -> None:
    change_id = _unfinished(small, comes=True)
    copy = _copy(small).title
    kept = _choose(small, change_id, "keep")
    warning = re.escape(f"Don't delete the copy {copy} before ") + f"({UNTIL})\\."
    said = re.search(warning, kept.message)
    assert kept.status == "kept" and said is not None, kept
    assert "Delete it" not in kept.message and "You can delete" not in kept.message
    # Activity says the same, in both of its texts.
    for words in (_program_words, program_words):
        (row, *_) = read_program_changes(small.factory, limit=50)
        assert re.search(warning, words(row)[1])

    small.plex.finish_emptying()  # it came, and the copy has all songs
    assert small.songs == []
    small.passed += timedelta(minutes=31)
    # The time is over, but nobody looked yet.
    change = small.writer().change(change_id)
    assert change is not None and f"Don't delete the copy {copy} before that." in change.message
    small.writer().look_again()
    change = small.writer().change(change_id)
    assert change is not None and change.state == "closed"
    assert "BeatNeat looked again at" in change.message
    assert "Plex emptied the playlist." in change.message
    assert f"Don't delete the copy {copy}, because it holds what is missing." in change.message
    for words in (_program_words, program_words):
        (row, *_) = read_program_changes(small.factory, limit=50)
        assert "Plex emptied the playlist." in words(row)[1]


def test_a_kept_playlist_that_plex_left_alone_needs_no_copy(small: World) -> None:
    change_id = _unfinished(small)
    copy = _copy(small).title
    _choose(small, change_id, "keep")
    small.writer().look_again()
    before = small.writer().change(change_id)
    assert before is not None and "looked again" not in before.message
    small.passed += timedelta(minutes=31)
    # The next change is a chance too. Its own refill may follow at once.
    order = small.order(NO_REPEAT)
    assert small.apply(order).status == "applied"
    after = small.writer().change(change_id)
    assert after is not None and "The playlist has all its songs." in after.message
    assert f"You can delete the copy {copy} in Plex." in after.message
    small.writer().look_again()
    with small.factory() as session:
        rows = session.scalars(text("SELECT payload_document FROM plex_playlist_recipe_events"))
        assert sum('"arrange_look"' in row for row in rows) == 1  # once is enough
    # An entry of its own is no change that anybody could undo.
    assert [row.change_id for row in small.writer().changes(50)][:2] == [order.change_id, change_id]
    assert len(read_program_changes(small.factory, limit=50)) == 3


def test_a_kept_playlist_is_looked_at_when_plex_is_there(small: World) -> None:
    change_id = _unfinished(small)
    _choose(small, change_id, "keep")
    small.passed += timedelta(minutes=31)
    small.plex.arm((1, "down"))
    small.writer().look_again()
    small.plex.arm()
    change = small.writer().change(change_id)
    assert change is not None and "BeatNeat looks at it with the next preview" in change.message
    small.writer().look_again()
    change = small.writer().change(change_id)
    assert change is not None and "BeatNeat looked again" in change.message


def test_keep_after_somebody_deleted_the_playlist(small: World) -> None:
    change_id = half(small)
    copy = _copy(small).title
    del small.plex.lists[small.key]
    kept = _choose(small, change_id, "keep")
    assert kept.message == (
        f"The playlist is no longer in Plex. BeatNeat's playlist {copy} stays in Plex. Delete it "
        "there when you don't need its songs."
    )


# ---- the clock ----------------------------------------------------------------------------------
@pytest.mark.parametrize("hours", [-9_000, -1, 1, 9_000])
def test_a_clock_that_is_changed_neither_ends_nor_prolongs_the_wait(
    small: World, hours: int
) -> None:
    change_id = _unfinished(small)
    small.clock = timedelta(hours=hours)
    for minutes in (0, 10, 19):
        small.passed += timedelta(minutes=minutes)
        waits = _choose(small, change_id, "put_back")
        assert waits.status == "refused" and re.search(f"again after {UNTIL}", waits.help), waits
        assert small.writer().plan(small.order(TURNED)).blocked is not None
    small.passed += timedelta(minutes=2)
    assert _choose(small, change_id, "put_back").status == "undone"
    assert small.writer().plan(small.order(TURNED)).blocked is None


def test_a_time_that_is_not_today_has_its_date(
    small: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_id = _unfinished(small)
    now = state.now().astimezone()
    evening = now.replace(hour=23, minute=50, second=0, microsecond=0)
    small.clock += evening - now
    waits = _choose(small, change_id, "put_back")
    assert re.search(r"Choose this again after 00:\d\d on \d+ [A-Z][a-z]+\.", waits.help), waits
    kept = _choose(small, change_id, "keep")
    assert re.search(r"before 00:\d\d on \d+ [A-Z][a-z]+\.", kept.message), kept


@pytest.mark.parametrize("minutes", [5, 90])
def test_after_a_restart_of_the_computer_only_the_time_since_then_counts(
    small: World, monkeypatch: pytest.MonkeyPatch, minutes: int
) -> None:
    """How long it was off, nobody knows for certain. Once the wait is over, it stays over."""

    running = [timedelta(minutes=minutes).total_seconds()]
    monkeypatch.setattr(state, "uptime", lambda: running[0])
    change_id = _unfinished(small)
    monkeypatch.setattr(state, "_WAITS", {})
    running[0] = 60.0
    assert _choose(small, change_id, "keep").status == "kept"
    assert small.writer().plan(small.order(TURNED)).blocked is not None
    for later in (31, minutes + 1, minutes + 20):
        running[0] = timedelta(minutes=max(later, 31)).total_seconds()
        assert small.writer().plan(small.order(TURNED)).blocked is None


def test_another_computer_waits_from_its_first_look(
    small: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_id = _unfinished(small)
    monkeypatch.setattr(state, "_COMPUTER", "another one")
    monkeypatch.setattr(state, "_WAITS", {})
    for minutes in (0, 29):
        small.passed += timedelta(minutes=minutes)
        assert _choose(small, change_id, "put_back").status == "refused"
    small.passed += timedelta(minutes=2)
    assert _choose(small, change_id, "put_back").status == "undone"


# ---- other changes in that time -----------------------------------------------------------------
@pytest.mark.parametrize("kept", [True, False])
def test_the_undo_of_an_older_change_waits_too(small: World, kept: bool) -> None:
    small.fresh()
    older = small.order(TURNED)
    assert small.apply(older).status == "applied"
    order = small.order([0, 2, 1, 3, 4, 5, 6])
    small.plex.empties, small.plex.late = 0, 10_000
    assert small.apply(order).status == "interrupted"
    small.plex.empties = small.plex.late = small.plex._waiting = None
    if kept:
        _choose(small, order.change_id, "keep")
    sent = len(small.plex.writes)
    refused = _choose(small, older.change_id, "undo")
    assert refused.status == "refused" and len(small.plex.writes) == sent
    assert re.search(f"Try again after {UNTIL}", refused.help), refused
    small.passed += timedelta(minutes=31)
    if not kept:
        _choose(small, order.change_id, "put_back")
    assert _choose(small, older.change_id, "undo").status == "undone" and small.songs == SONGS


# ---- the same choice again ----------------------------------------------------------------------
def test_the_other_choice_tries_refused_songs_again(small: World) -> None:
    """Plex was in trouble for a moment. Who puts the old order back gets the song back."""

    change_id = half(small)
    small.plex.unwilling = {"12"}
    first = _choose(small, change_id, "continue")
    assert first.status == "interrupted" and "Song 12 by The Lanterns" in first.message
    assert "Continue goes on without them, and Put back tries them again." in first.message
    back = _choose(small, change_id, "put_back")
    # Nobody has heard yet that Put back doesn't get it either.
    assert back.status == "interrupted" and "Put back goes on without them." in back.message
    small.plex.unwilling = set()
    result = _choose(small, change_id, "put_back")
    assert result.status == "undone" and small.songs == SONGS, result
    small.tidy()


def test_all_refused_songs_are_named_at_once(small: World) -> None:
    change_id = half(small)
    small.plex.unwilling, small.plex.all_or_nothing = {"11", "12", "13"}, True
    first = _choose(small, change_id, "continue")
    assert first.status == "interrupted"
    assert all(f"Song {song} by" in first.message for song in ("11", "12", "13")), first
    result = _choose(small, change_id, "continue")
    assert result.status == "applied" and small.songs == ["16", "15", "14"], result
    assert _copy(small).songs == SONGS and _copy(small).title in result.message


# ---- single steps and pages that come late ------------------------------------------------------
@pytest.mark.parametrize("way", ["moves", "refill"])
@pytest.mark.parametrize("comes", ["never", "soon", "after the end"])
def test_a_late_step_is_never_passed_over(
    small: World, monkeypatch: pytest.MonkeyPatch, way: str, comes: str
) -> None:
    if way == "moves":
        monkeypatch.setattr(module, "_refills", lambda *_values: False)
    # The removal of the repeat, or the first page after the emptying.
    change_id, result = _late(small, *(("DELETE", "") if way == "moves" else ("PUT", "clear")))
    assert result.status == "interrupted", result
    held, small.plex._held = small.plex._held, None
    if comes == "soon":
        # Just before the sentence is final.
        real = refill.pause
        monkeypatch.setattr(
            refill, "pause", lambda seconds: held[1]() if seconds == 10 else real(seconds)
        )
    small.watch(SONGS)
    back = _choose(small, change_id, "put_back")
    if comes == "soon":
        assert back.status == "interrupted" and "carried out an earlier step only now" in (
            back.message
        ), back
        assert f"It has {len(small.songs)} songs: Song 11 by The Lanterns" in back.message
        back = _choose(small, change_id, "put_back")
        assert back.status == "undone" and small.songs == SONGS, back
        # The late page is BeatNeat's own, so nobody else is said to have added it.
        assert "came in between" not in back.message
        assert ("3 songs stood in the playlist once more" in back.message) == (way == "refill")
        return
    assert back.status == "undone" and small.songs == SONGS, back
    assert re.search(LATE, back.message), back
    if comes == "after the end":
        held[1]()
        assert small.songs != SONGS
        change = small.writer().change(change_id)
        assert change is not None and "After that BeatNeat looks again" in change.message
        assert re.search(LATE, change.message)


@pytest.mark.parametrize("choice", ["continue", "put_back"])
def test_a_late_page_of_a_new_playlist_is_told_too(small: World, choice: Any) -> None:
    small.fresh()
    order = small.order(TURNED, "Night")
    sent = trace(small, order, small.writer().plan(order)).index("PUT")
    small.fresh()
    order = small.order(TURNED, "Night")
    plan = small.writer().plan(order)
    small.plex.arm((sent, "late"))
    result = small.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    assert result.status == "interrupted" and small.plex._held is not None
    held, small.plex._held = small.plex._held, None
    night = next(row for row in small.plex.lists.values() if row.title == "Night")
    if choice == "put_back":
        night.rows.append((1, "14"))  # somebody else's, so it can't be removed
    ended = _choose(small, order.change_id, choice)
    assert ended.status == ("applied" if choice == "continue" else "undone"), ended
    assert re.search(LATE, ended.message), ended
    held[1]()
    assert small.songs == SONGS and night.songs[-3:] == ["16", "15", "14"]


def test_a_step_that_nobody_waits_for_is_not_mentioned(small: World) -> None:
    """After half an hour nothing comes any more, and a step that was seen is done."""

    for kind in ("lost", "late"):
        change_id, result = _late(small, "PUT", "clear", kind)
        # A lost Add reply never authorizes entry IDs from a later look.
        assert result.status == "interrupted", result
        if kind == "late":
            small.plex._held = None
            small.passed += timedelta(minutes=31)
        result = _choose(small, change_id, "continue")
        assert result.status == "applied" and "may still" not in result.message, result


# ---- playlists whose number never arrived -------------------------------------------------------
@pytest.mark.parametrize("kind", ["copy", "trial", "new"])
def test_a_playlist_is_announced_before_it_is_made(world: World, kind: str) -> None:
    """BeatNeat ended before it could note the number. Its name is known, so it can be told."""

    if kind != "trial":
        assert world.apply(world.order(TURNED)).status == "applied"
        world.fresh()
    name = "Night" if kind == "new" else None
    order = world.order(TURNED, name)
    plan = world.writer().plan(order)
    sent = trace(world, order, plan).index("POST")
    world.fresh()
    order = world.order(TURNED, name)
    plan = world.writer().plan(order)
    world.plex.arm((sent, "crash_after"))
    with pytest.raises(Crash):
        world.writer().execute(order, plan, lambda _session: None, PlaylistControls())
    world.restart()
    (own,) = (
        row.title for key, row in world.plex.lists.items() if key not in {world.key, world.other}
    )
    result = _choose(world, order.change_id, "put_back")
    assert result.status == "undone" and own in result.message, result
    assert world.songs == SONGS and own in {row.title for row in world.plex.lists.values()}
    change = world.writer().change(order.change_id)
    assert change is not None and own in change.message


@pytest.mark.parametrize("choice", ["put_back", "keep"])
def test_a_playlist_that_may_still_appear_is_told(small: World, choice: Any) -> None:
    """Plex did not answer, and shows no such playlist yet."""

    change_id, stopped = _late(small, "POST")
    assert stopped.status == "interrupted"
    result = _choose(small, change_id, choice)
    small.plex.finish_emptying()
    title = _copy(small).title
    assert f"BeatNeat's playlist {title} may still appear in Plex." in result.message, result
    assert small.songs == SONGS


def test_who_cannot_note_a_playlist_says_its_name(
    small: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another BeatNeat took over in the very moment when the copy was made."""

    small.fresh()
    order = small.order(NO_REPEAT)
    real = state.Log.step

    def step(log: Any, phase: str, **details: Any) -> None:
        if phase == "own_made":
            raise ValueError("Another BeatNeat program has gone on with this change.")
        real(log, phase, **details)

    with monkeypatch.context() as now:
        now.setattr(state.Log, "step", step)
        result = small.apply(order)
    small.tidy(result.message)
    small.tidy(_choose(small, order.change_id, "put_back").message)
