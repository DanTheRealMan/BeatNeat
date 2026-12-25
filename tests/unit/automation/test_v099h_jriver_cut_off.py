"""A JRiver playlist that BeatNeat's own Clear left short (0.9.9).

A repair clears a playlist and adds its songs again. When JRiver stops between the two, the
playlist is empty and BeatNeat's journal knows it: Continue fills it, Undo names it and fills it
with its old order, and neither closes the repair while it is short.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_jriver_give_back import KEPT, OLD, _carry_with_places
from tests.unit.application.test_jriver_removed_copies import World, _world
from tests.unit.automation.test_jriver_playlist_repair import Repair, _songs

from beatneat.application.media_server_follow_up_recovery import discard_media_server_send
from beatneat.automation.runs import self_paused
from beatneat.providers import media_server_jriver as jriver
from beatneat.providers.media_server_http import MediaServerRequestError

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
BUILD = frozenset({(34, 0, 31)})
GONE = MediaServerRequestError("gone", reason="unreachable")
REBUILD = jriver.JRiverClient.rebuild_playlist


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture(autouse=True)
def verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", BUILD)
    monkeypatch.setattr(jriver, "VERIFIED_DELETE_BUILDS", BUILD)


@pytest.fixture
def repair(tmp_path: Path, fake: FakeMCWS) -> Iterator[Repair]:
    world, database = _world(tmp_path, fake, jriver_old_entries="remove")
    try:
        yield Repair(world)
    finally:
        database.dispose()


def _cut(
    monkeypatch: pytest.MonkeyPatch,
    playlist: int,
    added: int = 0,
    error: Exception | None = GONE,
) -> None:
    """JRiver clears ``playlist``, takes its first ``added`` songs, and then stops."""

    def cut(
        self: Any, playlist_id: int, keys: Sequence[int], support: Any, *, clear: bool = True
    ) -> None:
        if playlist_id != playlist:
            REBUILD(self, playlist_id, keys, support, clear=clear)
            return
        if clear or added:
            REBUILD(self, playlist_id, list(keys)[:added], support, clear=clear)
        if error is not None:
            raise error

    monkeypatch.setattr(jriver.JRiverClient, "rebuild_playlist", cut)


def _well(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jriver.JRiverClient, "rebuild_playlist", REBUILD)


def _two(repair: Repair) -> tuple[dict[int, list[int]], dict[int, list[int]], int]:
    """Two playlists: their orders before and after the repair, and the second one's id."""

    old, kept, other = _songs(repair)
    third = repair.world.fake.add(repair.world.server_path("B", "y.mp3"))
    first = repair.world.fake.add_playlist("First", [old])
    second = repair.world.fake.add_playlist("Second", [other, old, third])
    before = {first: [old], second: [other, old, third]}
    return before, {first: [kept], second: [other, kept, third]}, second


def _keys(repair: Repair) -> dict[int, list[int]]:
    return {key: item.keys for key, item in repair.world.fake.playlists.items()}


def _run(repair: Repair) -> tuple[str, dict[str, Any]]:
    confirmation = repair.engine.preview()["confirmation_id"]
    return confirmation, repair.engine.execute(confirmation_id=confirmation)


def _latest(repair: Repair) -> dict[str, Any]:
    return repair.engine.journal()["repairs"][0]


@pytest.mark.parametrize("added", [0, 1, 3])
def test_undo_fills_a_playlist_the_repair_left_short(
    repair: Repair, monkeypatch: pytest.MonkeyPatch, added: int
) -> None:
    before, after, second = _two(repair)
    _cut(monkeypatch, second, added)
    confirmation, sent = _run(repair)
    assert sent["status"] == "paused" and _keys(repair)[second] == after[second][:added]
    assert sent["undo"]["available"] is True
    record = _latest(repair)
    # The journal names both playlists for Undo, and says how the repair goes on.
    assert [(item["name"], item["state"], item["undo"]) for item in record["playlists"]] == [
        ("First", "ENTRY_APPLIED", True),
        ("Second", "cut_off", True),
    ]
    assert record["continue"]["confirmation_id"] == confirmation
    _well(monkeypatch)
    undone = repair.engine.undo(record["operation_id"])
    assert (undone["status"], undone["undone_count"], undone["left_alone"]) == ("undone", 2, [])
    assert _keys(repair) == before
    record = _latest(repair)
    assert record["continue"] is None and not any(item["undo"] for item in record["playlists"])


def test_continue_fills_it_and_the_repair_can_still_be_undone(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, after, second = _two(repair)
    _cut(monkeypatch, second)
    confirmation, _sent = _run(repair)
    _well(monkeypatch)
    sent = repair.engine.execute(confirmation_id=confirmation)
    assert sent["status"] == "completed" and _keys(repair) == after
    assert _latest(repair)["continue"] is None
    assert repair.engine.undo(sent["operation_id"])["status"] == "undone"
    assert _keys(repair) == before


@pytest.mark.parametrize(
    "error", [jriver.JRiverError("JRiver refused to add the playlist's entries."), None]
)
def test_a_playlist_jriver_did_not_fill_pauses_the_repair(
    repair: Repair, monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> None:
    """JRiver answers, but the playlist stays short: the repair isn't done with it."""

    _before, after, second = _two(repair)
    _cut(monkeypatch, second, 1, error)
    confirmation, sent = _run(repair)
    assert sent["status"] == "paused" and self_paused(sent) == "jriver_playlist_short"
    assert "Second" in sent["message"] and "Continue" in sent["message"]
    assert _latest(repair)["playlists"][1]["state"] == "cut_off"
    _well(monkeypatch)
    assert repair.engine.execute(confirmation_id=confirmation)["status"] == "completed"
    assert _keys(repair) == after


def test_a_newer_jriver_keeps_the_repair_open_until_its_playlist_is_filled(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, _after, second = _two(repair)
    _cut(monkeypatch, second)
    confirmation, _sent = _run(repair)
    _well(monkeypatch)
    monkeypatch.setattr(jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset())
    again = repair.engine.execute(confirmation_id=confirmation)
    assert again["status"] == "paused" and "Second" in again["message"]
    undone = repair.engine.undo(again["operation_id"])
    assert undone["status"] == "stopped"
    ((name, reason),) = [(item["name"], item["reason"]) for item in undone["unfinished"]]
    assert name == "Second" and "wait until this JRiver build is verified" in reason
    record = _latest(repair)
    assert record["playlists"][1]["undo"] is True and record["continue"] is None
    monkeypatch.setattr(jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", BUILD)
    assert repair.engine.undo(again["operation_id"])["status"] in {"undone", "partial"}
    assert _keys(repair)[second] == before[second]


def test_an_undo_that_jriver_leaves_short_stays_open(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, _after, second = _two(repair)
    _confirmation, sent = _run(repair)
    assert sent["status"] == "completed"
    _cut(monkeypatch, second, 1, None)  # Undo's own Clear, and then not every song
    undone = repair.engine.undo(sent["operation_id"])
    assert undone["status"] == "stopped" and [i["name"] for i in undone["unfinished"]] == ["Second"]
    assert _latest(repair)["playlists"][1]["undo"] is True
    _well(monkeypatch)
    undone = repair.engine.undo(sent["operation_id"])
    assert (undone["status"], undone["undone_count"]) == ("undone", 2)
    assert _keys(repair) == before


def test_a_gone_old_entry_never_leaves_the_playlist_empty(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, after, second = _two(repair)
    old = before[second][1]
    _cut(monkeypatch, second)
    _confirmation, sent = _run(repair)
    _well(monkeypatch)
    repair.world.fake.entries.pop(old)
    undone = repair.engine.undo(sent["operation_id"])
    assert undone["status"] == "partial"
    assert ["restore the removed copy" in item["reason"] for item in undone["left_alone"]] == [
        True,
        True,
    ]
    assert _keys(repair)[second] == after[second]  # with the kept copy, and every other song


def test_a_playlist_the_person_emptied_or_changed_stays_theirs(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, _after, second = _two(repair)
    (first,) = [key for key in before if key != second]
    third = before[second][2]
    _cut(monkeypatch, second)
    _confirmation, sent = _run(repair)
    _well(monkeypatch)
    fake = repair.world.fake
    fake.playlists[first].keys = []  # repaired whole: only the person can have emptied it
    fake.playlists[second].keys = [third, third]  # filled by hand since
    undone = repair.engine.undo(sent["operation_id"])
    assert undone["status"] == "partial" and undone["undone_count"] == 0
    assert all("changed in JRiver since" in item["reason"] for item in undone["left_alone"])
    assert (fake.playlists[first].keys, fake.playlists[second].keys) == ([], [third, third])


def test_undo_takes_back_the_order_a_failed_repair_left(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failed repair promises its Undo, so Undo has to know what the repair left."""

    before, _after, second = _two(repair)

    def mixed(self: Any, playlist: int, keys: Sequence[int], support: Any, **more: Any) -> None:
        REBUILD(self, playlist, [*keys][::-1] if playlist == second else keys, support, **more)

    monkeypatch.setattr(jriver.JRiverClient, "rebuild_playlist", mixed)
    _confirmation, sent = _run(repair)
    assert sent["status"] == "partial" and sent["counts"]["failed"] == 1
    assert _latest(repair)["playlists"][1]["undo"] is True
    _well(monkeypatch)
    assert repair.engine.undo(sent["operation_id"])["status"] == "undone"
    assert _keys(repair) == before


def test_a_second_undo_says_that_it_is_undone_already(repair: Repair) -> None:
    before, _after, _second = _two(repair)
    confirmation, sent = _run(repair)
    assert repair.engine.undo(sent["operation_id"])["status"] == "undone"
    again = repair.engine.undo(sent["operation_id"])
    assert (again["status"], again["undone_count"]) == ("already_undone", 0)
    # A run that was still paused in Activity repairs nothing again.
    late = repair.engine.execute(confirmation_id=confirmation)
    assert late["message"] == "This repair was undone. Nothing was changed."
    assert _keys(repair) == before


def test_undo_drops_the_playlists_the_stopped_repair_never_reached(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, _kept, _other = _songs(repair)
    fake = repair.world.fake
    ids = [fake.add_playlist(f"List {number:02}", [old]) for number in range(12)]
    _cut(monkeypatch, ids[0])
    confirmation, sent = _run(repair)
    assert sent["status"] == "paused"
    _well(monkeypatch)
    assert repair.engine.undo(sent["operation_id"])["status"] == "undone"
    assert _latest(repair)["continue"] is None
    repair.engine.execute(confirmation_id=confirmation)
    assert all(fake.playlists[item].keys == [old] for item in ids)


def test_a_cancelled_repair_still_fills_its_empty_playlist_with_undo(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, _after, second = _two(repair)
    _cut(monkeypatch, second)
    confirmation, sent = _run(repair)
    _cancel(repair.world, confirmation, sent)
    _well(monkeypatch)
    record = _latest(repair)
    assert record["continue"] is None and record["playlists"][1]["undo"] is True
    assert repair.engine.undo(record["operation_id"])["status"] == "undone"
    assert _keys(repair) == before


def _cancel(world: World, confirmation: str, sent: dict[str, Any]) -> None:
    with world.engine.journal._factory() as session:
        discard_media_server_send(
            session.connection(), {"confirmation_id": confirmation}, dict(sent)
        )
        session.commit()


@pytest.mark.parametrize("added", [0, 2])
def test_a_new_repair_leaves_a_playlist_that_is_still_short(
    repair: Repair, monkeypatch: pytest.MonkeyPatch, added: int
) -> None:
    """It would keep the short list as the old order, and the missing songs were lost."""

    before, _after, second = _two(repair)
    _confirmation, sent = _run(repair)
    _cut(monkeypatch, second, added)  # its Undo stops; the removed copy's place may be back
    assert repair.engine.undo(sent["operation_id"])["status"] == "stopped"
    _well(monkeypatch)
    short = _keys(repair)[second]
    assert short == before[second][:added]
    preview = repair.engine.preview(all_removals=True)
    assert "Second" not in [item["name"] for item in preview["playlists"]]
    assert preview["unfinished_playlists"] == ["Second"]
    if preview["confirmation_id"]:
        repair.engine.execute(confirmation_id=preview["confirmation_id"], all_removals=True)
    assert _keys(repair)[second] == short
    repair.engine.undo(sent["operation_id"])
    assert _keys(repair)[second] == before[second]
    assert repair.engine.preview(all_removals=True)["unfinished_playlists"] == []


def test_a_cancelled_repair_is_not_a_finished_one(
    repair: Repair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next check looks at the same removals again, and names the playlist left short."""

    _before, after, second = _two(repair)
    third = repair.world.fake.add_playlist("Third", [_before[second][1]])
    _cut(monkeypatch, second)
    confirmation, sent = _run(repair)
    _cancel(repair.world, confirmation, sent)
    _well(monkeypatch)
    preview = repair.engine.preview()
    assert [item["name"] for item in preview["playlists"]] == ["Third"]
    assert preview["unfinished_playlists"] == ["Second"]
    # The next whole repair still isn't the last word on these removals.
    done = repair.engine.execute(confirmation_id=preview["confirmation_id"])
    assert done["status"] == "completed" and _keys(repair)[third] == [after[second][1]]
    assert repair.engine.undo(sent["operation_id"])["status"] == "undone"
    assert [item["name"] for item in repair.engine.preview()["playlists"]] == ["First", "Second"]


# -- the places a restored copy gets back ---------------------------------------------------------
@pytest.fixture
def make_world(tmp_path: Path, fake: FakeMCWS) -> Iterator[Callable[..., World]]:
    databases = []

    def build(**settings: Any) -> World:
        world, database = _world(tmp_path, fake, **settings)
        databases.append(database)
        return world

    try:
        yield build
    finally:
        for database in databases:
            database.dispose()


@pytest.mark.parametrize("way", ["continue", "undo", "refused"])
def test_a_give_back_never_leaves_its_playlist_empty(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    world = make_world(jriver_old_entries="remove")
    old, kept, other, second, road, _carried = _carry_with_places(world)
    held = list(world.fake.playlists[road].keys)
    world.restore(OLD)
    preview = world.engine.preview()
    _cut(monkeypatch, road)
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "paused" and world.fake.playlists[road].keys == []
    _well(monkeypatch)
    if way == "undo":
        assert world.engine.undo(sent["follow_ups"][0]["follow_up_id"])["status"] == "undone"
        assert world.fake.playlists[road].keys == held
        return
    if way == "refused":
        world.fake.entries[kept].plays += 7  # played since: its history stays as it is
    done = world.engine.continue_stopped()
    assert done["status"] == ("partial" if way == "refused" else "completed")
    # The restored copy has both of its places again.
    assert world.fake.playlists[road].keys == [other, old, second, old]


def test_a_waiting_change_leaves_a_playlist_that_is_still_short(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(jriver_old_entries="remove")
    old, _kept, other, _second, road, _carried = _carry_with_places(world)
    held = list(world.fake.playlists[road].keys)
    world.restore(OLD)
    confirmation = world.engine.preview()["confirmation_id"]
    _cut(monkeypatch, road, 2)
    sent = world.engine.send(confirmation)
    assert world.fake.playlists[road].keys == [other, old]
    _cancel(world, confirmation, sent)
    _well(monkeypatch)
    world.remove(OLD, KEPT)
    lines = world.engine.preview()["lines"]
    told = [(line["action"], line.get("reason")) for line in lines if line["file"] == "Road trip"]
    assert told == [("report", "playlist_unfinished")]
    world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert world.fake.playlists[road].keys == held
