"""0.9.11: nobody writes a playlist that Plex may still change for the Playlists page, or one where
a change waits for a choice. Every writer asks the same place, and says when it can be done."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import timedelta
from functools import partial
from typing import Any

import pytest
from tests.arranged_playlists import hold_playlist as hold
from tests.unit.automation.test_m3u_playlists import case  # noqa: F401
from tests.unit.automation.test_plex_playlist_arrange_faults import desk  # noqa: F401
from tests.unit.automation.test_plex_playlist_recipes import playlist_fixture  # noqa: F401
from tests.unit.automation.test_v0745_plex_playlist_carry import (  # noqa: F401
    MACHINE,
    _carries,
    _file,
    setup,
)
from tests.unit.automation.test_v0789_playlist_repair import _past_removal, library  # noqa: F401

from beatneat.application.plex_integration import PlexUnavailableError
from beatneat.automation import plex_arrange_state as state
from beatneat.automation.plex_playlist_hold import playlist_hold
from beatneat.automation.plex_playlist_recipes import PlexPlaylistRecipes
from beatneat.db.writer_lease import WriterLeaseUnavailableError

HELD = r"may still do it\. Try again after \d\d:\d\d"


@pytest.fixture(params=["empty", "step"])
def hold_playlist(request: pytest.FixtureRequest) -> Callable[..., str]:
    """Plex did not answer the emptying, or a single step."""

    return partial(hold, what=request.param)


@pytest.fixture
def half_an_hour(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Lets that time go by."""

    return lambda: monkeypatch.setattr(state, "LATE", timedelta())


def test_only_the_same_server_and_playlist_wait(
    desk: Any,  # noqa: F811
    hold_playlist: Any,
) -> None:
    plex, factory = desk.plex, desk.service.session_factory
    key, other = plex.add("Evening Drive", ["11"]), plex.add("Morning", ["12"])
    hold_playlist(factory, plex.machine, key)
    assert playlist_hold(factory, plex.client(), [other]) is None
    held = playlist_hold(factory, plex.client(), [other, key])
    assert held is not None and re.search(HELD, f"{held.reason} {held.help}")
    plex.machine = "another"
    assert playlist_hold(factory, plex.client(), [key]) is None
    plex.machine = ""  # it doesn't say who it is
    assert playlist_hold(factory, plex.client(), [key]) is not None


def test_a_program_that_may_not_write_can_ask_too(
    desk: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A preview then shows what it knows, and the program that writes looks first."""

    plex, factory = desk.plex, desk.service.session_factory
    key = plex.add("Evening Drive", ["11", "12"])
    hold_playlist(factory, plex.machine, key)
    with monkeypatch.context() as now:

        def refuse(*_args: Any, **_kwargs: Any) -> None:
            raise WriterLeaseUnavailableError("This background server is read-only.")

        now.setattr(state.PlexArrangeJournal, "add", refuse)
        now.setattr(state, "_COMPUTER", "another one")
        now.setattr(state, "_WAITS", {})
        held = playlist_hold(factory, plex.client(), [key])
        assert held is not None and re.search(HELD, f"{held.reason} {held.help}")
        half_an_hour()
        assert playlist_hold(factory, plex.client(), [key]) is None
        assert state.PlexArrangeJournal(factory).waiting()
    half_an_hour()
    assert playlist_hold(factory, plex.client(), [key]) is None
    assert not state.PlexArrangeJournal(factory).waiting()


def test_without_a_look_nobody_writes(
    desk: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the next change nobody could tell what became of the playlist."""

    plex, factory = desk.plex, desk.service.session_factory
    key = plex.add("Evening Drive", ["11", "12"])
    hold_playlist(factory, plex.machine, key)
    half_an_hour()
    client = plex.client()

    def fail(*_args: Any) -> None:
        raise PlexUnavailableError("Plex server is unavailable.", cause="timeout")

    monkeypatch.setattr(client, "list_playlist_items", fail)
    with pytest.raises(PlexUnavailableError):
        playlist_hold(factory, client, [key])


def test_a_saved_rule_and_its_undo_wait(
    playlist_fixture: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
) -> None:
    service, plex, settings, ids, _ = playlist_fixture
    settings.plex_playlist_refresh_existing = True
    plex.lists["9"] = ("Personal", [plex._item("101")])
    ops = PlexPlaylistRecipes(service)
    recipe = ops.save({"name": "New mix", "track_ids": list(ids), "playlist_key": "9"})["recipe_id"]
    preview = ops.preview(recipe)

    hold_playlist(service.session_factory, "synthetic", "9")
    for ask in (
        lambda: ops.preview(recipe),
        lambda: ops.execute(recipe, preview["confirmation_id"]),
    ):
        with pytest.raises(ValueError, match=HELD):
            ask()
    assert [row.rating_key for row in plex.list_playlist_items("9")] == ["101"]
    half_an_hour()
    applied = ops.execute(recipe, preview["confirmation_id"])
    assert [row.rating_key for row in plex.list_playlist_items("9")] == ["101", "102"]

    waits = hold_playlist(service.session_factory, "synthetic", "9", kept=False)
    with pytest.raises(ValueError, match="stopped"):
        ops.undo(applied["change_id"])
    assert [row.rating_key for row in plex.list_playlist_items("9")] == ["101", "102"]
    journal = state.PlexArrangeJournal(service.session_factory)
    journal.close(journal.head(waits), {"phase": "closed", "kept": True})  # type: ignore[arg-type]
    ops.undo(applied["change_id"])
    assert [row.rating_key for row in plex.list_playlist_items("9")] == ["101"]


def test_the_undo_of_a_playlist_made_from_a_file_waits(
    case: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
) -> None:
    preview = case.ops.preview(path=str(case.source))
    applied = case.ops.execute(preview["confirmation_id"])
    sent = list(case.client.writes)
    hold_playlist(case.service.session_factory, case.client.machine, applied["playlist_key"])
    with pytest.raises(ValueError, match=HELD):
        case.ops.undo(applied["change_id"])
    assert case.client.writes == sent
    half_an_hour()
    assert case.ops.undo(applied["change_id"])["status"] == "undone"


def test_repeats_and_their_undo_wait(
    desk: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    half_an_hour: Any,
    hold_playlist: Any,
) -> None:
    plex, invoke, factory = desk.plex, desk.service.invoke, desk.service.session_factory
    repeats = "plex.playlists.repeats"
    songs = ["11", "12", "13", "11", "14", "15"]
    key = plex.add("Evening Drive", songs)
    asked = {"playlist_key": key}
    test = invoke(f"{repeats}.verify.preview", asked)
    invoke(f"{repeats}.verify.execute", {**asked, "confirmation_id": test["confirmation_id"]})
    plan = {**asked, "plan_id": invoke(f"{repeats}.preview", asked)["plan_id"]}
    ready = invoke(f"{repeats}.prepare", plan)
    ask = {**asked, "confirmation_id": ready["confirmation_id"]}

    hold_playlist(factory, plex.client().status().machine_identifier, key)
    held = invoke(f"{repeats}.preview", asked)
    assert held["plan_id"] is None and not held["removal_available"]
    assert "may still do it. Try again after" in held["reason"] and held["remove_count"] == 1
    for name, values in (("prepare", plan), ("execute", ask)):
        with pytest.raises(ValueError):
            invoke(f"{repeats}.{name}", values)
    assert plex.lists[key].songs == songs
    with monkeypatch.context() as now:
        now.setattr(state, "LATE", timedelta())
        done = invoke(f"{repeats}.execute", ask)
    assert plex.lists[key].songs == ["11", "12", "13", "14", "15"]
    hold_playlist(factory, plex.client().status().machine_identifier, key)
    with pytest.raises(ValueError, match=HELD):
        invoke(f"{repeats}.undo", {"change_id": done["change_id"]})
    half_an_hour()
    invoke(f"{repeats}.undo", {"change_id": done["change_id"]})
    assert plex.lists[key].songs == songs


def test_the_repair_after_removed_duplicates_and_its_undo_wait(
    library: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
) -> None:
    songs = ["p", library.keys["mp3_copy"], "q"]
    library.plex.add_playlist("900", "Party", songs)
    library.plex.add_playlist("901", "Other", songs)
    _past_removal(library)
    invoke, repair = library.service.invoke, "plex.playlists.duplicate_removals.repair"
    ask = {"confirmation_id": invoke(f"{repair}.preview", {})["confirmation_id"]}
    hold_playlist(library.service.session_factory, MACHINE, "900")
    result = invoke(f"{repair}.execute", ask)
    # The other playlist isn't held up.
    assert result["counts"] == {"failed": 1, "replaced": 1}
    held = next(row for row in result["items"] if row["playlist_key"] == "900")
    assert held["result"] == "held" and "Try again after" in held["message"]
    fixed = ["p", library.keys["flac"], "q"]
    assert library.plex.keys("900") == songs and library.plex.keys("901") == fixed

    hold_playlist(library.service.session_factory, MACHINE, "901")
    undo = {"operation_id": result["undo"]["operation_id"]}
    refused = invoke(f"{repair}.undo", undo)
    assert refused["counts"] == {"undo_failed": 1} and library.plex.keys("901") == fixed
    assert "Try again after" in refused["items"][0]["message"]
    half_an_hour()
    assert invoke(f"{repair}.undo", undo)["counts"] == {"undone": 1}
    assert library.plex.keys("901") == songs


@pytest.mark.parametrize("chance", ["preview", "sync"])
def test_the_next_preview_or_sync_says_what_became_of_it(
    desk: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
    chance: str,
) -> None:
    plex, service = desk.plex, desk.service
    key = plex.add("Evening Drive", ["11", "12"])
    machine = plex.client().status().machine_identifier
    change_id = hold_playlist(service.session_factory, machine, key)

    def look() -> str:
        if chance == "preview":
            order = {"playlists": [f"plex:{key}"], "shuffle": True, "seed": 3}
            service.invoke("library.playlists.arrange.preview", order)
        else:
            assert service._plex_playlists().apply_after_sync({"items": []}) is None
        (row,) = service.invoke("library.playlists.arrange.changes", {})["changes"]
        assert row["change_id"] == change_id
        return str(row["message"])

    assert re.search("Plex may still (empty it|carry it out until)", look())
    half_an_hour()
    sent = list(plex.writes)
    assert "BeatNeat looked again at" in look() and plex.writes == sent


@pytest.mark.parametrize("kept", [True, False])
def test_the_songs_of_moved_files_wait_only_for_plex(
    setup: Any,  # noqa: F811
    half_an_hour: Any,
    hold_playlist: Any,
    kept: bool,
) -> None:
    """The choice about a change waits for them, so they can't wait for the choice."""

    service, folder, plex = setup
    old, new = _file(folder, "Old.mp3"), folder / "New.mp3"
    plex.add_track("64637", "/music/Old.mp3")
    plex.add_track("a", "/music/a.mp3")
    plex.add_playlist("143136", "Mellow", ["a", "64637"])
    plex.add_playlist("143140", "Other", ["64637", "a"])
    with service._plex_playlists().scope([old], operation_kind="review.apply") as carry:
        os.rename(old, new)
        carry.moved(old, new)
    plex.purge("64637")
    plex.add_track("275862", "/music/New.mp3")
    synced = {"items": [{"source_path": str(new), "rating_key": "275862"}]}
    hold_playlist(service.session_factory, MACHINE, "143136", kept=kept)

    first = service._plex_playlists().apply_after_sync(synced)
    assert first["counts"] == {
        "carried": 1,
        "waiting_for_plex": 1,
        "failed": 0,
        "source_still_present": 0,
    }
    assert plex.keys("143136") == ["a"] and plex.keys("143140") == ["275862", "a"]
    waits = next(row for row in first["items"] if row["playlist_key"] == "143136")
    assert "may still do it" in waits["message"]
    assert {row["state"] for row in _carries(service)} == {"CARRIED", "RETARGETED"}
    half_an_hour()
    assert service._plex_playlists().apply_after_sync(synced)["counts"]["carried"] == 1
    assert plex.keys("143136") == ["a", "275862"]
