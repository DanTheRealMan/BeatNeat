"""A Duplicates restore gives back the JRiver history its removal carried (0.8.64, phase 2).

A removal carries the removed copy's rating, plays, last played and own fields to the kept
copy's entry; when Duplicates' Undo brings the copy back, JRiver reads it again (MC 34.0.71
revives its old entry, history and all), so the same plays would count twice. The restore's
waiting changes give the kept entry back exactly what the carry moved. Every test runs against
the fake MCWS server (``tests/fake_mcws.py``) and a synthetic database.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.fake_mcws import FakeMCWS
from tests.unit.application.test_jriver_removed_copies import World, _two_copies, _world

from beatneat.application.jriver_follow_up import duplicate_restore
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.providers import media_server_jriver
from beatneat.providers.media_server_jriver import SET_INFO
from beatneat.ui.jriver_settings import line_text

pytestmark = [pytest.mark.allow_loopback, pytest.mark.usefixtures("jriver_verified_fake_build")]
OLD = ("A", "01 - Song.mp3")
KEPT = ("A", "01 - Song.flac")
CARRIED = (4, 12, 1_600_000_000)  # the kept copy after the carry: 2 plays of its own, 10 given
KEPT_OWN = (0, 2, 1_500_000_000)
OLD_OWN = (4, 10, 1_600_000_000)


@pytest.fixture
def fake() -> Iterator[FakeMCWS]:
    server = FakeMCWS().start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def make_world(tmp_path: Path, fake: FakeMCWS) -> Iterator[Callable[..., World]]:
    databases: list[Any] = []

    def build(**settings: Any) -> World:
        world, database = _world(tmp_path, fake, **settings)
        databases.append(database)
        return world

    yield build
    for database in databases:
        database.dispose()


@pytest.fixture
def deletes_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", frozenset({(34, 0, 31)}))


@pytest.fixture
def places_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", frozenset({(34, 0, 31)}))
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )


def _one(preview: Mapping[str, Any], action: str) -> dict[str, Any]:
    """The preview's one line of ``action`` (0.8.64, bus 0120: a restored copy JRiver lists is
    not read again, so a give-back is not always the second line)."""

    [line] = [line for line in preview["lines"] if line["action"] == action]
    return dict(line)


def _carry_with_places(world: World) -> tuple[int, int, int, int, int, str]:
    """The removed copy held two places in "Road trip": the kept copy took the first, and the
    second went (a playlist never gets a second copy)."""

    old, kept = _two_copies(world)
    other = world.fake.add(world.server_path("B", "x.mp3"))
    second = world.fake.add(world.server_path("B", "y.mp3"))
    road = world.fake.add_playlist("Road trip", [other, old, second, old])
    world.remove(OLD, KEPT)
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry", "playlist", "forget"]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert world.fake.playlists[road].keys == [other, kept, second]
    return old, kept, other, second, road, sent["follow_ups"][0]["follow_up_id"]


@pytest.mark.usefixtures("places_verified")
@pytest.mark.parametrize("revived", [True, False])
def test_the_playlist_places_go_back_to_the_restored_copy(
    make_world: Callable[..., World], revived: bool
) -> None:
    world = make_world(jriver_old_entries="remove")
    world.fake.revive_deleted_entries = revived
    old, kept, other, second, road, _carried = _carry_with_places(world)
    world.restore(OLD)
    preview = world.engine.preview()
    give = preview["lines"][1]
    assert give["action"] == "give_back"
    assert [(item["playlist_id"], item["name"], item["places"]) for item in give["playlists"]] == [
        (road, "Road trip", 2)
    ]
    assert line_text(give)[1].endswith("Playlist places")
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    back = world.fake.by_name(world.server_path(*OLD))
    assert back is not None and (back.key == old) is revived
    # Both places, at the same positions, in the same playlist.
    assert world.fake.playlists[road].keys == [other, back.key, second, back.key]
    assert road in world.fake.playlists
    assert _history(world, kept) == KEPT_OWN
    # Undo restores the order the give-back found, from the journal.
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    assert world.fake.playlists[road].keys == [other, kept, second]
    assert _history(world, kept) == CARRIED
    assert world.fake.violations == []


@pytest.mark.usefixtures("places_verified")
def test_a_playlist_changed_since_the_carry_keeps_the_kept_copy_there(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    old, kept, other, second, road, _carried = _carry_with_places(world)
    world.fake.playlists[road].keys.append(other)  # someone added a track in JRiver
    world.restore(OLD)
    preview, sent = _send(world)
    give = preview["lines"][1]
    assert give["playlists"] == []
    assert give["not_reversed"][-1] == {
        "field": "Playlist Road trip",
        "message": '"Road trip" changed in JRiver since the carry, so the kept copy keeps its '
        "places there.",
    }
    assert sent["status"] == "completed"
    assert world.fake.playlists[road].keys == [other, kept, second, other]
    assert _history(world, kept) == KEPT_OWN and _history(world, old) == OLD_OWN


@pytest.mark.usefixtures("places_verified")
def test_only_this_removals_playlist_lines_go_back_when_a_key_was_removed_before(
    make_world: Callable[..., World],
) -> None:
    # The re-verify on the fake: a first removal's carry and places were left by an Undo while
    # the copy was in recovery; the copy came back at the same path some other way (JRiver
    # revived key 50), went into the playlist again and was removed again. Its restore gives
    # back only the second removal's places, once.
    world = make_world(jriver_old_entries="remove")
    old, kept, other, second, road, first = _carry_with_places(world)
    assert world.engine.undo(first)["status"] == "partial"  # the copy was in recovery
    world.exists.add(world.local_path(*OLD))
    world.fake.disk.add(world.server_path(*OLD))
    assert world.fake.auto_import(world.server_path(*OLD)) == old  # revived, same key
    world.fake.playlists[road].keys = [other, old, second]
    world.remove(OLD, KEPT, receipt="c" * 32)
    again = world.engine.preview()
    assert [line["action"] for line in again["lines"]] == ["carry", "playlist", "forget"]
    world.engine.send(again["confirmation_id"])
    assert world.fake.playlists[road].keys == [other, kept, second]
    world.restore(OLD, receipt="d" * 32, removal="c" * 32)
    preview, sent = _send(world)
    give = preview["lines"][1]
    assert [(item["playlist_id"], item["places"]) for item in give["playlists"]] == [(road, 1)]
    assert sent["status"] == "completed"
    assert world.fake.playlists[road].keys == [other, old, second]
    assert world.fake.violations == []


def test_places_a_playlist_repair_gave_go_back_too(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_jriver_playlist_repair import Repair

    world = make_world()
    old, kept = _two_copies(world)
    other = world.fake.add(world.server_path("B", "x.mp3"))
    road = world.fake.add_playlist("Road trip", [other, old])
    world.remove(OLD, KEPT)  # playlist edits wait for a verified build: the place stays
    _send(world)
    assert world.fake.playlists[road].keys == [other, old]
    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", frozenset({(34, 0, 31)})
    )
    repair = Repair(world)
    repair.removed("01 - Song.mp3", "01 - Song.flac")
    planned = repair.engine.preview()
    assert repair.engine.execute(confirmation_id=planned["confirmation_id"])["status"] == (
        "completed"
    )
    assert world.fake.playlists[road].keys == [other, kept]
    world.restore(OLD)
    preview, sent = _send(world)
    give = _one(preview, "give_back")
    assert [(item["playlist_id"], item["places"]) for item in give["playlists"]] == [(road, 1)]
    assert sent["status"] == "completed"
    assert world.fake.playlists[road].keys == [other, old]
    assert _history(world, kept) == KEPT_OWN
    assert world.fake.violations == []


@pytest.mark.usefixtures("places_verified")
def test_a_playlist_changed_after_the_preview_refuses_the_give_back(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    _old, kept, other, _second, road, _carried = _carry_with_places(world)
    world.restore(OLD)
    preview = world.engine.preview()
    world.fake.playlists[road].keys.append(other)
    sent = world.engine.send(preview["confirmation_id"])
    follow_up = sent["follow_ups"][0]
    assert follow_up["refused"] == 1
    assert _history(world, kept) == CARRIED  # nothing of the line was changed


def _carry(world: World) -> tuple[int, int, str]:
    old, kept = _two_copies(world)
    world.remove(OLD, KEPT)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"
    assert _history(world, kept) == CARRIED
    return old, kept, sent["follow_ups"][0]["follow_up_id"]


def _history(world: World, key: int) -> tuple[int, int, int]:
    entry = world.fake.entries[key]
    return entry.rating, entry.plays, entry.last_played


def _changed_keys(world: World, since: int) -> set[str]:
    return {params["File"] for path, params in world.fake.requests[since:] if path == SET_INFO}


def _send(world: World) -> tuple[dict[str, Any], dict[str, Any]]:
    preview = world.engine.preview()
    return preview, world.engine.send(preview["confirmation_id"])


@pytest.mark.usefixtures("deletes_verified")
def test_a_restore_after_a_carry_gives_the_history_back(make_world: Callable[..., World]) -> None:
    world = make_world(jriver_old_entries="remove")
    old, kept, _carried = _carry(world)
    assert old not in world.fake.entries
    world.restore(OLD)
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["import", "give_back"]
    give = preview["lines"][1]
    assert (give["key"], give["file"], give["from_file"]) == (
        kept,
        world.local_path(*KEPT),
        world.local_path(*OLD),
    )
    assert give["now"] == {"Rating": "4", "Number Plays": "12", "Last Played": "1600000000"}
    assert give["new"] == {"Rating": "", "Number Plays": "2", "Last Played": "1500000000"}
    assert give["not_reversed"] == []
    assert "give back the history carried from 1 restored copy" in preview["headline"]
    start = len(world.fake.requests)
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    # Read again without it, the revived entry held 10 plays and the kept one 12: twice.
    assert _history(world, kept) == KEPT_OWN
    # Revived under its old key with its plays and last played; its rating, saved in file tags,
    # came back empty from the file, so the give-back put it back.
    assert _history(world, old) == OLD_OWN
    assert _changed_keys(world, start) == {str(kept), str(old)}
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_plays_the_kept_copy_gathered_after_the_carry_stay(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    _old, kept, _carried = _carry(world)
    entry = world.fake.entries[kept]
    entry.plays, entry.last_played = 15, 1_700_000_000  # played three times since
    world.restore(OLD)
    preview = world.engine.preview()
    give = preview["lines"][1]
    assert give["new"] == {"Rating": "", "Number Plays": "5", "Last Played": "1700000000"}
    assert [item["field"] for item in give["not_reversed"]] == ["Last Played"]
    assert give["not_reversed"][0]["message"] == (
        "The kept copy was played since the carry, so its last played time stays."
    )
    world.engine.send(preview["confirmation_id"])
    assert _history(world, kept) == (0, 5, 1_700_000_000)
    assert world.fake.violations == []


def test_with_old_entries_kept_the_old_entry_is_left_as_it_is(
    make_world: Callable[..., World],
) -> None:
    world = make_world()  # JRiver: Old entries of removed copies = Keep
    old, kept, _carried = _carry(world)
    assert old in world.fake.entries
    world.restore(OLD)
    start = len(world.fake.requests)
    preview, sent = _send(world)
    # 0.8.64 (bus 0120): JRiver still lists the restored copy's old entry, so its file (back
    # byte for byte) isn't read again and the old entry is left as it is.
    assert [line["action"] for line in preview["lines"]] == ["give_back"]
    assert sent["status"] == "completed"
    assert _history(world, kept) == KEPT_OWN and _history(world, old) == OLD_OWN
    assert _changed_keys(world, start) == {str(kept)}
    assert world.fake.violations == []


@pytest.mark.parametrize("rereads", [False, True])
def test_keep_mode_gives_back_even_if_the_import_reads_the_rating_from_the_file_again(
    make_world: Callable[..., World], rereads: bool
) -> None:
    # MC 34.0.71 (bus 0113): Library/Import reads the rating of an entry that was never deleted
    # from its file again too (the copy's file has none). 0.8.64 (bus 0120): JRiver lists the
    # old entry under Keep, so the restored file (back byte for byte) isn't read again at
    # all; either way the give-back goes. The kept copy is in another folder, as in the
    # re-verify.
    world = make_world()
    world.fake.import_rereads_tag_fields = rereads
    old = world.fake.add(world.server_path(*OLD), rating=4, plays=10, last_played=1_600_000_000)
    kept = world.fake.add(
        world.server_path("B", "01 - Song.flac"), plays=2, last_played=1_500_000_000
    )
    world.remove(OLD, ("B", "01 - Song.flac"))
    assert world.engine.send(world.engine.preview()["confirmation_id"])["status"] == "completed"
    assert _history(world, kept) == CARRIED
    world.restore(OLD)
    preview, sent = _send(world)
    assert _one(preview, "give_back")["old_values"] == {
        "Rating": "4",
        "Number Plays": "10",
        "Last Played": "1600000000",
    }
    assert sent["status"] == "completed"
    assert _history(world, kept) == KEPT_OWN and _history(world, old) == OLD_OWN
    applied = [
        event.details
        for event in world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])
        if event.event_type == "ENTRY_APPLIED" and "old_written" in event.details
    ]
    # 0.8.64 (bus 0120): JRiver lists the old entry, so its file isn't read again either way.
    assert applied[0]["old_written"] == []
    assert world.fake.violations == []


def test_a_rating_changed_since_the_carry_stays_on_the_kept_copy(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    _old, kept, _carried = _carry(world)
    world.fake.entries[kept].rating = 5
    world.restore(OLD)
    preview, _sent = _send(world)
    give = _one(preview, "give_back")
    assert give["new"] == {"Rating": "5", "Number Plays": "2", "Last Played": "1500000000"}
    assert give["not_reversed"] == [
        {
            "field": "Rating",
            "message": "The kept copy's rating changed since the carry, so it stays.",
        }
    ]
    assert _history(world, kept) == (5, 2, 1_500_000_000)


def test_a_history_that_changed_everywhere_is_reported_and_left_alone(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    _old, kept, _carried = _carry(world)
    entry = world.fake.entries[kept]
    entry.rating, entry.plays, entry.last_played = 5, 3, 1_550_000_000
    world.restore(OLD)
    start = len(world.fake.requests)
    preview, _sent = _send(world)
    # 0.8.64 (bus 0120): the restored copy JRiver lists isn't read again. T1018w: the give-back
    # line still goes, writing nothing, so its carry counts as taken back.
    assert [line["action"] for line in preview["lines"]] == ["give_back"]
    report = preview["lines"][0]
    assert report["nothing_to_change"] is True and report["new"] == report["now"]
    assert [item["field"] for item in report["not_reversed"]] == [
        "Rating",
        "Number Plays",
        "Last Played",
    ]
    assert "fewer plays than the carry left it" in report["not_reversed"][1]["message"]
    # 0.8.64 (bus 0120): no file is read again, so the kept copy keeps all it holds.
    assert _history(world, kept) == (5, 3, 1_550_000_000)
    assert _changed_keys(world, start) == set()


@pytest.mark.usefixtures("deletes_verified")
def test_a_new_entry_for_the_restored_copy_gets_the_history_put_back(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    world.fake.revive_deleted_entries = False  # a build that makes a new entry
    old, kept, _carried = _carry(world)
    world.restore(OLD)
    preview, sent = _send(world)
    assert preview["lines"][1]["old_values"] == {
        "Rating": "4",
        "Number Plays": "10",
        "Last Played": "1600000000",
    }
    assert sent["status"] == "completed"
    back = world.fake.by_name(world.server_path(*OLD))
    assert back is not None and back.key != old
    assert _history(world, back.key) == OLD_OWN and _history(world, kept) == KEPT_OWN
    # Undo takes back exactly that: the kept copy its carried history, the new entry what it got.
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    assert _history(world, kept) == CARRIED and _history(world, back.key) == (0, 0, 0)
    assert world.fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_a_give_back_cut_off_after_the_new_entry_got_its_history_finishes(
    make_world: Callable[..., World], fake: FakeMCWS
) -> None:
    world = make_world(jriver_old_entries="remove")
    fake.revive_deleted_entries = False
    fake.everyone_can_read = True
    _old, kept, _carried = _carry(world)
    world.restore(OLD)
    preview = world.engine.preview()
    # The new entry gets its three fields, then the kept entry's first change gets 401 (another
    # program logged in without a password): the line is read again and finishes.
    fake.anonymous_login_before_change = [fake.changes + 3]
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed" and fake.anonymous_login_before_change == []
    back = world.fake.by_name(world.server_path(*OLD))
    assert back is not None and _history(world, back.key) == OLD_OWN
    assert _history(world, kept) == KEPT_OWN
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone"
    assert _history(world, kept) == CARRIED and _history(world, back.key) == (0, 0, 0)
    assert fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
@pytest.mark.parametrize("keeps_rating", [False, True])
def test_undo_of_the_give_back_restores_exactly_what_it_changed(
    make_world: Callable[..., World], keeps_rating: bool
) -> None:
    # The re-verify on MC 34.0.71 (2026-11-29): JRiver revived key 50 with its plays, last
    # played and note but read its rating from the file again (empty), so the give-back put
    # Rating 4 back on it (its journal: old.values Rating "", old_written ["Rating"]) and its
    # Undo took exactly that back. When the revived entry holds all of it, nothing is written
    # to it and Undo leaves it alone.
    world = make_world(jriver_old_entries="remove")
    world.fake.revive_keeps_tag_fields = keeps_rating
    old, kept, _carried = _carry(world)
    world.restore(OLD)
    _preview, sent = _send(world)
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    applied = [
        event.details
        for event in world.engine.journal.events(follow_up)
        if event.event_type == "ENTRY_APPLIED" and event.details.get("old_key") == old
    ]
    assert applied[0]["old_written"] == ([] if keeps_rating else ["Rating"])
    assert _history(world, old) == OLD_OWN and _history(world, kept) == KEPT_OWN
    start = len(world.fake.requests)
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    assert _history(world, kept) == CARRIED
    # The revived entry is as it was just before the give-back.
    assert _history(world, old) == (OLD_OWN if keeps_rating else (0, 10, 1_600_000_000))
    written = [
        (params["File"], params["Field"])
        for path, params in world.fake.requests[start:]
        if path == SET_INFO and params["File"] == str(old)
    ]
    assert written == ([] if keeps_rating else [(str(old), "Rating")])
    assert world.fake.violations == []


def test_own_fields_the_carry_gave_are_given_back(
    make_world: Callable[..., World], fake: FakeMCWS
) -> None:
    fake.user_field("Mood Notes")
    world = make_world(jriver_history_to_carry="also_own_fields", jriver_own_fields="Mood Notes")
    old, kept = _two_copies(world)
    fake.set_field(old, "Mood Notes", "rainy day")
    world.remove(OLD, KEPT)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert fake.entries[kept].tags["Mood Notes"] == "rainy day"
    world.restore(OLD)
    preview, sent = _send(world)
    give = _one(preview, "give_back")
    assert give["fields"] == ["Mood Notes"] and give["new"]["Mood Notes"] == ""
    assert sent["status"] == "completed"
    assert fake.entries[kept].tags.get("Mood Notes", "") == ""
    assert fake.entries[old].tags["Mood Notes"] == "rainy day"
    assert fake.violations == []


@pytest.mark.usefixtures("deletes_verified")
def test_a_carry_given_back_is_carried_again_when_the_copy_goes_again(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    old, kept, _carried = _carry(world)
    world.restore(OLD)
    _send(world)
    world.remove(OLD, KEPT, receipt="c" * 32)  # a later run removes the copy again
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["carry", "forget"]
    assert (preview["lines"][0]["source_key"], preview["lines"][0]["key"]) == (old, kept)


def test_a_carry_undone_before_the_restore_gives_nothing_back(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    _old, kept, carried = _carry(world)
    assert world.engine.undo(carried)["status"] == "undone"
    world.restore(OLD)
    preview, _sent = _send(world)
    # 0.8.64 (bus 0120): nothing to give back, and the listed copy isn't read again.
    assert preview["lines"] == []
    assert _history(world, kept) == KEPT_OWN


@pytest.mark.usefixtures("deletes_verified")
def test_a_carry_an_undo_left_while_the_copy_was_in_recovery_is_given_back(
    make_world: Callable[..., World],
) -> None:
    world = make_world(jriver_old_entries="remove")
    old, kept, carried = _carry(world)
    assert world.engine.undo(carried)["status"] == "partial"  # the copy was still in recovery
    world.restore(OLD)
    preview, sent = _send(world)
    assert [line["action"] for line in preview["lines"]] == ["import", "give_back"]
    assert sent["status"] == "completed"
    assert _history(world, kept) == KEPT_OWN and _history(world, old) == OLD_OWN


def test_a_restore_that_is_not_a_duplicates_restore_is_only_read_again(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    _old, kept, _carried = _carry(world)
    world.exists.add(world.local_path(*OLD))
    world.fake.disk.add(world.server_path(*OLD))
    # 0.8.64 (bus 0120, 0121): a restore some other way records nothing yet: reported.
    world.fields.unknown.add("d" * 32)
    world.engine.queue({"d" * 32: ([(world.local_path(*OLD), "created")], [])})
    preview, _sent = _send(world)
    assert [(line["action"], line.get("reason")) for line in preview["lines"]] == [
        ("report", "fields_unknown")
    ]
    assert _history(world, kept) == CARRIED


def test_the_restore_journal_names_the_removal_it_undoes(tmp_path: Path) -> None:
    database = create_database(tmp_path / "inventory.sqlite3")
    try:
        factory = create_session_factory(database)
        store = DuplicateRecoveryEventStore(factory)
        restored = str(tmp_path / "Music" / "A" / "01.mp3")
        removal, restore = "c" * 32, "e" * 32
        for event_type in ("STARTED", "COMPLETED"):
            store.append(
                operation_id=restore,
                transaction_kind="duplicate_restore",
                event_type=event_type,  # type: ignore[arg-type]
                source_path=restored,
                message="Restored a duplicate copy.",
                details={"parent_operation_id": removal} if event_type == "COMPLETED" else None,
            )
        assert duplicate_restore(factory, restore, restored) == removal
        assert duplicate_restore(factory, restore, restored + ".other") is None
        assert duplicate_restore(factory, "f" * 32, restored) is None
    finally:
        database.dispose()


def test_the_desktop_names_what_is_given_back() -> None:
    file, field, now, new = line_text(
        {
            "action": "give_back",
            "file": "kept.flac",
            "now": {"Rating": "4", "Number Plays": "12", "Last Played": "1700000000"},
            "new": {"Rating": "", "Number Plays": "2", "Last Played": "1700000000"},
            "not_reversed": [
                {
                    "field": "Last Played",
                    "message": "The kept copy was played since the carry, so its last played "
                    "time stays.",
                }
            ],
        }
    )
    assert (file, field) == ("kept.flac", "Rating, Number Plays")
    assert now == "Rating 4, Number Plays 12"
    assert new.startswith("Rating -, Number Plays 2. Given back to the restored copy")
    assert "played since the carry" in new
    report = line_text(
        {
            "action": "report",
            "file": "kept.flac",
            "reason": "not_given_back",
            "not_reversed": [
                {"field": "Rating", "message": "The kept copy's rating changed since the carry."}
            ],
        }
    )
    assert report[1] == "Reported" and "rating changed since the carry" in report[3]
