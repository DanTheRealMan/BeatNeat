"""A removed copy's places in JRiver's static playlists go to the kept copy (0.8.64).

The removal's follow-up gives each static playlist place of the removed copy's old entry to the
kept copy at the same position, before the old entry can go. Every test runs against the fake
MCWS server, which fails and records any playlist call on a Smartlist, any delete with a mode
and any change without the "don't touch the file" flag.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_jriver_removed_copies import World, _two_copies, _world

from beatneat.providers import media_server_jriver
from beatneat.providers.media_server_jriver import DELETE, PLAYLIST_CLEAR

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake's build as if the real-install check had verified deletes and playlist edits."""

    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)


@pytest.fixture
def world(tmp_path: Path, fake: FakeMCWS) -> Iterator[World]:
    built, database = _world(tmp_path, fake, jriver_old_entries="remove")
    try:
        yield built
    finally:
        database.dispose()


def _calls(world: World, path: str) -> list[dict[str, str]]:
    return [params for called, params in world.fake.requests if called == path]


def _actions(preview: dict[str, Any]) -> list[str]:
    return [line["action"] for line in preview["lines"]]


@pytest.mark.usefixtures("verified")
def test_the_removed_copys_places_go_to_the_kept_copy_before_its_old_entry_goes(
    world: World,
) -> None:
    old, kept = _two_copies(world)
    other = world.fake.add(world.server_path("B", "x.mp3"))
    road = world.fake.add_playlist("Road trip", [other, old, other, old])
    smart = world.fake.add_playlist("Top rated", [old], kind="Smartlist")
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    assert _actions(preview) == ["carry", "playlist", "report", "forget"]
    playlist = preview["lines"][1]
    # The first place goes to the kept copy, the second goes: never a second copy.
    assert playlist["changes"] == [[1, old, kept], [3, old, None]]
    assert preview["lines"][2]["reason"] == "smartlists_not_edited"
    assert preview["lines"][2]["playlists"] == ["Top rated"]
    assert "check rules that name a folder yourself" in preview["lines"][2]["note"]
    assert "give removed copies' places in 1 playlist" in preview["headline"]

    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert world.fake.playlists[road].keys == [other, kept, other]
    assert old not in world.fake.entries  # it held no place any more, so it went
    assert world.fake.playlists[smart].keys == [old]  # a Smartlist is never touched
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    backup = next(
        event
        for event in world.engine.journal.events(follow_up)
        if event.event_type == "ENTRY_BACKUP" and event.details["n"] == 1
    )
    # The playlist's full order was journaled before the change, and reads back.
    values = backup.details["values"]
    assert world.engine.snapshots.load(values["snapshot_id"], values["sha256"]) == [
        other,
        old,
        other,
        old,
    ]
    assert len(_calls(world, PLAYLIST_CLEAR)) == 1
    assert world.fake.violations == []


@pytest.mark.usefixtures("verified")
@pytest.mark.parametrize("revived", [True, False])
def test_undo_rebuilds_the_playlist_exactly_once_the_copy_is_back(
    world: World, revived: bool
) -> None:
    # MC 34.0.71 brings a deleted entry back under its old key on re-import; the order is
    # rebuilt with whichever key the restored copy's entry has.
    world.fake.revive_deleted_entries = revived
    old, kept = _two_copies(world)
    other = world.fake.add(world.server_path("B", "x.mp3"))
    road = world.fake.add_playlist("Road trip", [other, old, other])
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    world.exists.add(world.local_path("A", "01 - Song.mp3"))
    world.fake.disk.add(world.server_path("A", "01 - Song.mp3"))
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 3
    back = world.fake.by_name(world.server_path("A", "01 - Song.mp3"))
    assert back is not None and back.plays == 10 and (back.key == old) is revived
    # Rebuilt in its journaled order, the restored copy's entry at the old entry's place.
    assert world.fake.playlists[road].keys == [other, back.key, other]
    assert world.fake.entries[kept].plays == 2
    assert world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_a_rebuild_cut_by_an_anonymous_log_in_after_its_clear_adds_the_rest(
    world: World,
) -> None:
    world.fake.everyone_can_read = True
    old, kept = _two_copies(world)
    other = world.fake.add(world.server_path("B", "x.mp3"))
    road = world.fake.add_playlist("Road trip", [other, old, other])
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    # Three history fields, then the playlist's Clear: its AddFiles gets 401.
    world.fake.anonymous_login_before_change = [4]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed" and world.fake.anonymous_login_before_change == []
    assert world.fake.playlists[road].keys == [other, kept, other]
    assert old not in world.fake.entries
    clears = [path for path, _params in world.fake.requests if path == PLAYLIST_CLEAR]
    assert len(clears) == 1  # the rest was added after what the Clear left
    assert world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_undo_leaves_a_playlist_alone_while_its_old_entry_cannot_come_back(
    world: World,
) -> None:
    old, kept = _two_copies(world)
    road = world.fake.add_playlist("Road trip", [old])
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "partial" and undone["undone_count"] == 0
    assert "restore the removed copy first" in undone["left_alone"][1]["reason"]
    assert world.fake.playlists[road].keys == [kept] and world.fake.entries[kept].plays == 12
    assert world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_a_playlist_changed_since_the_preview_is_refused_and_keeps_the_old_entry(
    world: World,
) -> None:
    old, kept = _two_copies(world)
    road = world.fake.add_playlist("Road trip", [old])
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    other = world.fake.add(world.server_path("B", "x.mp3"))
    world.fake.playlists[road].keys.append(other)  # edited in JRiver since the preview
    sent = world.engine.send(preview["confirmation_id"])
    events = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])
    reasons = [
        event.details.get("reason") for event in events if event.event_type == "ENTRY_REFUSED"
    ]
    assert reasons == ["changed", "in_playlists"]
    assert world.fake.playlists[road].keys == [old, other] and old in world.fake.entries
    assert _calls(world, PLAYLIST_CLEAR) == [] and _calls(world, DELETE) == []
    assert world.fake.entries[kept].plays == 12  # the history still went
    assert world.fake.violations == []


def test_playlist_edits_wait_for_a_verified_build(world: World) -> None:
    old, _kept = _two_copies(world)
    road = world.fake.add_playlist("Road trip", [old])
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    waits = [line for line in preview["lines"] if line.get("reason") == "edit_not_verified"]
    assert len(waits) == 1 and waits[0]["file"] == "Road trip" and waits[0]["places"] == 1
    assert "playlist" not in _actions(preview)
    world.engine.send(preview["confirmation_id"])
    assert world.fake.playlists[road].keys == [old] and _calls(world, PLAYLIST_CLEAR) == []
    assert world.fake.violations == []


@pytest.mark.usefixtures("verified")
def test_a_rebuild_cut_off_after_its_clear_continues_with_the_rest(world: World) -> None:
    old, kept = _two_copies(world)
    others = [world.fake.add(world.server_path("B", f"{n:03}.mp3")) for n in range(300)]
    road = world.fake.add_playlist("Long", [*others[:150], old, *others[150:]])
    world.remove(("A", "01 - Song.mp3"), ("A", "01 - Song.flac"))
    preview = world.engine.preview()
    # Three history fields, the Clear and the first AddFiles go, then JRiver drops.
    world.fake.drop_after_changes = 5
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "paused"
    world.fake.wait_closed()
    assert 0 < len(world.fake.playlists[road].keys) < 301
    world.fake.drop_after_changes = None
    world.fake.reopen()
    world.settings["media_server_jriver"]["url"] = world.fake.url
    resumed = world.engine.continue_stopped()
    assert resumed["status"] == "completed"
    assert world.fake.playlists[road].keys == [*others[:150], kept, *others[150:]]
    assert world.fake.violations == []
