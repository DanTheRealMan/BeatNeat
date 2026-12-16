"""JRiver phase 2: carry, give-back, playlist repair and Undo never lose or double history
(0.8.64, T1018).

The T1018 review's JRiver cases, against the fake MCWS server (``tests/fake_mcws.py``) on
127.0.0.1 and a synthetic database. Each names the review finding it covers.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.fake_mcws import FakeMCWS
from tests.unit.application import test_jriver_removed_copies as jriver
from tests.unit.automation.test_jriver_playlist_repair import Repair, _songs

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.media_server_follow_up import HistoryRow
from beatneat.providers import media_server_jriver

pytestmark = pytest.mark.allow_loopback


@pytest.fixture
def world(
    tmp_path: Path, jriver_verified_fake_build: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[jriver.World]:
    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)
    fake = FakeMCWS().start()
    world, database = jriver._world(tmp_path, fake)
    try:
        yield world
    finally:
        fake.close()
        database.dispose()


def _follow_up(result: dict) -> str:
    return result["follow_ups"][0]["follow_up_id"]


def _daily_copy(world: jriver.World, server_path: str, key: str) -> None:
    """A finished daily copy holding the removed copy's history (rating 8, 10 plays)."""

    scope = world.engine.view().scope
    copy = world.engine.history.begin("jriver", scope)
    world.engine.history.add(
        copy,
        [HistoryRow(world.local_path(*jriver.SONG), server_path, key, 8.0, 10, 1_600_000_000)],
    )
    world.engine.history.finish(copy, "completed")


def _remove_several(
    world: jriver.World, receipt: str, removed: list[tuple[str, ...]], kept: tuple[str, ...]
) -> list[tuple[str, str]]:
    """One duplicate removal (one receipt) takes several copies away for one kept copy."""

    changes = []
    for parts in removed:
        path = world.local_path(*parts)
        world.removals[(receipt, path)] = {
            "kept_path": world.local_path(*kept),
            "playlist_target": world.local_path(*kept),
            "destination": "managed_recovery",
        }
        world.fake.disk.discard(world.server_path(*parts))
        world.exists.discard(path)
        changes.append((path, "deleted"))
    return changes


def _kept_entry(world: jriver.World, server_path: str) -> int:
    return next(key for key, entry in world.fake.entries.items() if entry.filename == server_path)


# M1 ------------------------------------------------------------------------------------------
def test_two_removals_that_keep_the_same_entry_both_carry(world: jriver.World) -> None:
    _, kept = jriver._two_copies(world)
    second = ("B", "Second.mp3")
    world.fake.add(world.server_path(*second), plays=3)
    world.remove(jriver.SONG, jriver.FLAC)
    world.remove(second, jriver.FLAC, receipt="c" * 32)
    result = world.engine.send(world.engine.preview()["confirmation_id"])
    assert (result["status"], world.fake.entries[kept].plays) == ("completed", 15)


def test_one_removal_of_two_copies_carries_both(world: jriver.World) -> None:
    _, kept = jriver._two_copies(world)
    second = ("A", "01 - Song (2).mp3")
    world.fake.add(world.server_path(*second), plays=3)
    changes = _remove_several(world, jriver.RECEIPT, [jriver.SONG, second], jriver.FLAC)
    world.engine.queue({jriver.RECEIPT: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert (sent["status"], world.fake.entries[kept].plays) == ("completed", 15)


# M2 ------------------------------------------------------------------------------------------
def test_a_kept_file_with_a_rating_tag_still_gets_its_carry_after_its_import(
    world: jriver.World,
) -> None:
    world.fake.add(world.server_path(*jriver.SONG), rating=4, plays=10, last_played=1_600_000_000)
    kept_file = world.server_path(*jriver.FLAC)
    world.fake.disk.add(kept_file)
    world.fake.tag_file(kept_file, {"Rating": "5"})
    world.exists.add(world.local_path(*jriver.FLAC))
    world.remove(jriver.SONG, jriver.FLAC)
    result = world.engine.send(world.engine.preview()["confirmation_id"])
    kept = world.fake.entries[_kept_entry(world, kept_file)]
    assert (result["status"], kept.rating, kept.plays) == ("completed", 5, 10)


# M3 ------------------------------------------------------------------------------------------
def test_a_restore_gives_back_a_carry_onto_an_entry_the_same_send_imported(
    world: jriver.World,
) -> None:
    world.fake.add(world.server_path(*jriver.SONG), rating=4, plays=10, last_played=1_600_000_000)
    world.fake.disk.add(world.server_path(*jriver.FLAC))
    world.exists.add(world.local_path(*jriver.FLAC))
    world.remove(jriver.SONG, jriver.FLAC)
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["import", "carry"]
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    kept = _kept_entry(world, world.server_path(*jriver.FLAC))
    assert world.fake.entries[kept].plays == 10
    world.restore(jriver.SONG)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[kept].plays == 0


# M4 ------------------------------------------------------------------------------------------
def test_the_daily_copy_carry_goes_once_when_the_old_entry_is_gone(world: jriver.World) -> None:
    kept = world.fake.add(world.server_path(*jriver.FLAC), plays=2)
    _daily_copy(world, world.server_path(*jriver.SONG), "7")
    for _ in range(2):
        world.remove(jriver.SONG, jriver.FLAC)
        world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[kept].plays == 12


def test_a_removal_sent_again_after_its_old_entry_was_removed_is_not_carried_again(
    world: jriver.World,
) -> None:
    world.settings["jriver_old_entries"] = "remove"
    old, kept = jriver._two_copies(world)
    _daily_copy(world, world.server_path(*jriver.SONG), str(old))
    world.remove(jriver.SONG, jriver.FLAC)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed" and old not in world.fake.entries
    assert world.fake.entries[kept].plays == 12
    world.engine.queue({jriver.RECEIPT: ([(world.local_path(*jriver.SONG), "deleted")], [])})
    preview = world.engine.preview()
    if preview.get("confirmation_id"):
        world.engine.send(preview["confirmation_id"])
    assert world.fake.entries[kept].plays == 12


# M5 ------------------------------------------------------------------------------------------
def test_undo_of_a_give_back_never_doubles_plays(world: jriver.World) -> None:
    """Remove mode: the restored copy is played once after the give-back. Undo must not end with
    the 10 carried plays on both entries."""

    world.settings["jriver_old_entries"] = "remove"
    world.fake.revive_deleted_entries = False
    old, kept = jriver._two_copies(world)
    world.remove(jriver.SONG, jriver.FLAC)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed" and old not in world.fake.entries
    world.restore(jriver.SONG)
    given = world.engine.send(world.engine.preview()["confirmation_id"])
    assert given["status"] == "completed" and len(given["follow_ups"]) == 1
    new = _kept_entry(world, world.server_path(*jriver.SONG))
    assert (world.fake.entries[new].plays, world.fake.entries[kept].plays) == (10, 2)
    world.fake.entries[new].plays += 1  # played once since
    world.engine.undo(_follow_up(given))
    total = world.fake.entries[new].plays + world.fake.entries[kept].plays
    assert total == 13, (world.fake.entries[new], world.fake.entries[kept])


# M6 ------------------------------------------------------------------------------------------
def test_undo_of_a_carry_keeps_it_when_jriver_no_longer_lists_the_old_entry(
    world: jriver.World,
) -> None:
    old, kept = jriver._two_copies(world)
    world.remove(jriver.SONG, jriver.FLAC)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[kept].plays == 12
    world.fake.entries.pop(old)  # JRiver no longer lists its Keep entry.
    result = world.engine.undo(_follow_up(sent))
    assert (result["status"], world.fake.entries[kept].plays) == ("partial", 12)


# M8 ------------------------------------------------------------------------------------------
def test_repair_undo_leaves_a_playlist_the_user_shortened(world: jriver.World) -> None:
    repair = Repair(world)
    old, kept, other = _songs(repair)
    road = world.fake.add_playlist("Road trip", [other, old])
    result = repair.engine.execute(confirmation_id=repair.engine.preview()["confirmation_id"])
    assert world.fake.playlists[road].keys == [other, kept]
    world.fake.playlists[road].keys = [other]  # The user removed the replacement.
    undone = repair.engine.undo(result["operation_id"])
    assert (undone["status"], world.fake.playlists[road].keys) == ("partial", [other])


def test_repair_undo_leaves_a_playlist_the_user_emptied(world: jriver.World) -> None:
    repair = Repair(world)
    old, kept, other = _songs(repair)
    road = world.fake.add_playlist("Road trip", [other, old])
    result = repair.engine.execute(confirmation_id=repair.engine.preview()["confirmation_id"])
    assert world.fake.playlists[road].keys == [other, kept]
    world.fake.playlists[road].keys = []
    undone = repair.engine.undo(result["operation_id"])
    assert (undone["status"], world.fake.playlists[road].keys) == ("partial", [])


# L1 ------------------------------------------------------------------------------------------
def test_a_give_back_checks_the_restored_entry_kept_it_before_subtracting(
    world: jriver.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.settings["jriver_old_entries"] = "remove"
    world.fake.revive_deleted_entries = False
    old, kept = jriver._two_copies(world)
    world.remove(jriver.SONG, jriver.FLAC)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed" and old not in world.fake.entries
    world.restore(jriver.SONG)
    preview = world.engine.preview()
    assert "give_back" in [line["action"] for line in preview["lines"]]
    original = world.fake._set_info

    def accept_without_writing_receiver(params: dict) -> tuple:
        return original(params) if params["File"] == str(kept) else world.fake._ok({})

    monkeypatch.setattr(world.fake, "_set_info", accept_without_writing_receiver)
    result = world.engine.send(preview["confirmation_id"])
    assert result["status"] == "partial"
    assert world.fake.entries[kept].plays == 12


# L3 ------------------------------------------------------------------------------------------
def test_a_carry_never_lands_on_its_own_source_entry(world: jriver.World) -> None:
    world.settings["media_server_jriver"]["mappings"] = [
        {"local_root": world.local_path(root), "server_root": jriver.SERVER_ROOT}
        for root in ("Remove", "Keep")
    ]
    key = world.fake.add(world.server_path("Same.mp3"), rating=4, plays=10)
    world.remove(("Remove", "Same.mp3"), ("Keep", "Same.mp3"))
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[key].plays == 10


# L4 ------------------------------------------------------------------------------------------
def test_the_daily_copy_of_another_same_named_library_is_not_carried(
    world: jriver.World,
) -> None:
    from beatneat.application.jriver_library import JRiverLibrary

    source, kept = jriver._two_copies(world)
    with world.engine._factory.begin() as session:
        for parts in (jriver.SONG, jriver.FLAC):
            path = Path(world.local_path(*parts))
            session.execute(
                text(
                    "INSERT INTO inventory_records (path, normalized_path, filename, "
                    "size_bytes, modified_time_ns, status, discovered_at, artwork_count) "
                    "VALUES (:path, :normalized, :name, 10, 1, 'ok', :at, 0)"
                ),
                {
                    "path": str(path),
                    "normalized": normalize_path(path),
                    "name": path.name,
                    "at": datetime.now(UTC),
                },
            )
    library = JRiverLibrary(world.engine, world.engine._factory)
    assert library.copy_history()["entry_count"] == 2
    first_path = world.fake.library_path
    world.fake.library_path = r"M:\Library B"
    world.fake.other_libraries = [(world.fake.library_name, "local", first_path)]
    world.fake.entries.pop(source)
    world.remove(jriver.SONG, jriver.FLAC)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[kept].plays == 2


def test_the_daily_copy_row_of_a_remapped_folder_is_not_carried(world: jriver.World) -> None:
    kept = world.fake.add(world.server_path(*jriver.FLAC), plays=2)
    _daily_copy(world, r"N:\Old library\A\01 - Song.mp3", "7")
    world.remove(jriver.SONG, jriver.FLAC)
    preview = world.engine.preview()
    if preview.get("confirmation_id"):
        world.engine.send(preview["confirmation_id"])
    assert world.fake.entries[kept].plays == 2


# L5 ------------------------------------------------------------------------------------------
def test_a_playlist_line_re_checks_its_target_entry_still_names_the_kept_file(
    world: jriver.World,
) -> None:
    old, kept = jriver._two_copies(world)
    road = world.fake.add_playlist("Road trip", [old])
    world.remove(jriver.SONG, jriver.FLAC)
    preview = world.engine.preview()
    assert "playlist" in [line["action"] for line in preview["lines"]]
    world.fake.entries[kept].filename = world.server_path("B", "Unrelated.mp3")
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "partial"
    assert world.fake.playlists[road].keys == [old]


# L6 ------------------------------------------------------------------------------------------
def test_a_repair_of_some_playlists_keeps_the_others_in_the_next_preview(
    world: jriver.World,
) -> None:
    repair = Repair(world)
    old, kept, other = _songs(repair)
    first = world.fake.add_playlist("First trip", [other, old])
    second = world.fake.add_playlist("Second trip", [old, other])
    preview = repair.engine.preview(playlist_ids=[first])
    result = repair.engine.execute(playlist_ids=[first], confirmation_id=preview["confirmation_id"])
    assert result["status"] == "completed"
    assert world.fake.playlists[first].keys == [other, kept]
    assert world.fake.playlists[second].keys == [old, other]
    assert repair.engine.preview()["counts"]["playlists_to_repair"] == 1


# L7 ------------------------------------------------------------------------------------------
def test_continuing_a_cut_off_import_keeps_a_newer_rating(
    world: jriver.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application import test_jriver_single_file_imports as imports

    from beatneat.providers.media_server_jriver import JRiverClient, JRiverError

    key = imports._song(world)
    path = world.local_path(*imports.SONG)
    world.identities[path] = (100, 1)
    imports._rewrite(world, imports.CORE)
    original = JRiverClient.import_file

    def import_then_lose_response(client: JRiverClient, server: str) -> None:
        original(client, server)
        raise JRiverError("The fake import response was lost.", reason="timeout")

    monkeypatch.setattr(JRiverClient, "import_file", import_then_lose_response)
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "paused"
    assert world.fake.entries[key].rating == 0
    world.fake.entries[key].rating = 5
    world.identities[path] = (120, 2)
    monkeypatch.setattr(JRiverClient, "import_file", original)
    world.engine.continue_stopped()
    assert (len(world.fake.imports), world.fake.entries[key].rating) == (1, 5)


# L10 -----------------------------------------------------------------------------------------
def test_an_import_refuses_a_file_that_became_a_folder(world: jriver.World) -> None:
    from tests.unit.application import test_jriver_single_file_imports as imports

    imports._song(world)
    imports._rewrite(world, imports.CORE)
    preview = world.engine.preview()
    file = world.server_path(*imports.SONG)
    child = file + r"\Another track.mp3"
    Path(world.local_path(*imports.SONG)).mkdir(parents=True)
    world.fake.disk.remove(file)
    world.fake.disk.add(child)
    world.fake.tag_file(child, {"Rating": "5"})
    world.engine.send(preview["confirmation_id"])
    assert world.fake.imports == []
    assert all(entry.filename != child for entry in world.fake.entries.values())


# ---- T1018s: the delta review ------------------------------------------------------------------
SECOND = ("A", "01 - Song (2).mp3")


def _restore_several(
    world: jriver.World, receipt: str, removal: str, restored: list[tuple[str, ...]]
) -> list[tuple[str, str]]:
    """One Duplicates restore (one receipt) brings several copies back."""

    changes = []
    for parts in restored:
        path = world.local_path(*parts)
        world.restores[(receipt, path)] = removal
        world.exists.add(path)
        world.fake.disk.add(world.server_path(*parts))
        changes.append((path, "created"))
    return changes


def _two_carried(world: jriver.World) -> tuple[int, int, int]:
    old, kept = jriver._two_copies(world)
    second = world.fake.add(world.server_path(*SECOND), plays=3)
    changes = _remove_several(world, jriver.RECEIPT, [jriver.SONG, SECOND], jriver.FLAC)
    world.engine.queue({jriver.RECEIPT: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"
    assert world.fake.entries[kept].plays == 15
    return old, second, kept


# S1: each give-back gives back its own carry's share, chained in one preview
def test_both_restored_copies_give_back_their_plays(world: jriver.World) -> None:
    old, second, kept = _two_carried(world)
    changes = _restore_several(world, jriver.RESTORE_RECEIPT, jriver.RECEIPT, [jriver.SONG, SECOND])
    world.engine.queue({jriver.RESTORE_RECEIPT: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert (world.fake.entries[old].plays, world.fake.entries[second].plays) == (10, 3)
    assert (sent["status"], world.fake.entries[kept].plays) == ("completed", 2)


def test_two_carries_are_given_back_one_restore_at_a_time(world: jriver.World) -> None:
    _, _, kept = _two_carried(world)
    world.restore(jriver.SONG)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[kept].plays == 5
    world.restore(SECOND, receipt="d" * 32)
    preview = world.engine.preview()
    if preview.get("confirmation_id"):
        world.engine.send(preview["confirmation_id"])
    assert world.fake.entries[kept].plays == 2


# S3: under Keep, Undo of a give-back leaves both entries when the restored copy was played
def test_undo_of_a_keep_give_back_leaves_both_entries_after_the_restored_copy_was_played(
    world: jriver.World,
) -> None:
    old, kept = jriver._two_copies(world)
    world.remove(jriver.SONG, jriver.FLAC)
    world.engine.send(world.engine.preview()["confirmation_id"])
    assert world.fake.entries[kept].plays == 12
    world.restore(jriver.SONG)
    given = world.engine.send(world.engine.preview()["confirmation_id"])
    assert given["status"] == "completed" and len(given["follow_ups"]) == 1
    assert (world.fake.entries[old].plays, world.fake.entries[kept].plays) == (10, 2)
    world.fake.entries[old].plays += 1
    world.engine.undo(_follow_up(given))
    total = world.fake.entries[old].plays + world.fake.entries[kept].plays
    assert total == 13, (world.fake.entries[old], world.fake.entries[kept])


# S4: a place the repair couldn't fix stays in the next default preview
def test_a_repair_place_whose_kept_copy_was_not_in_jriver_stays_for_the_next_preview(
    world: jriver.World,
) -> None:
    repair = Repair(world)
    fake = world.fake
    old, kept, other = _songs(repair)
    old2 = fake.add(world.server_path("A", "02.mp3"), plays=2)
    fake.disk.discard(world.server_path("A", "02.mp3"))
    repair.removed("02.mp3", "02.flac")
    first = fake.add_playlist("Road trip", [other, old])
    second = fake.add_playlist("Second trip", [old2])
    preview = repair.engine.preview()
    assert preview["counts"]["playlists_to_repair"] == 1
    result = repair.engine.execute(confirmation_id=preview["confirmation_id"])
    assert result["status"] == "completed"
    assert fake.playlists[first].keys == [other, kept]
    fake.add(world.server_path("A", "02.flac"))  # JRiver lists the kept copy now
    again = repair.engine.preview()
    assert again["counts"]["playlists_to_repair"] == 1, fake.playlists[second].keys


# M1 chain, kept as a regression check
def test_a_chain_whose_first_line_is_refused_writes_nothing(world: jriver.World) -> None:
    old, kept = jriver._two_copies(world)
    second = world.fake.add(world.server_path(*SECOND), plays=3)
    changes = _remove_several(world, jriver.RECEIPT, [jriver.SONG, SECOND], jriver.FLAC)
    world.engine.queue({jriver.RECEIPT: (changes, [])})
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]].count("carry") == 2
    world.fake.entries[kept].rating = 5  # rated in JRiver after the preview
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "partial"
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays) == (5, 2)
    assert (world.fake.entries[old].plays, world.fake.entries[second].plays) == (10, 3)


# ---- T1018t: give-back arithmetic ---------------------------------------------------------------
THIRD = ("A", "01 - Song (3).mp3")


def _carry(world: jriver.World, copies: list[tuple[str, ...]]) -> dict:
    changes = _remove_several(world, jriver.RECEIPT, copies, jriver.FLAC)
    world.engine.queue({jriver.RECEIPT: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"
    return sent


def _give_back(world: jriver.World, copies: list[tuple[str, ...]], receipt: str) -> dict:
    changes = _restore_several(world, receipt, jriver.RECEIPT, copies)
    world.engine.queue({receipt: (changes, [])})
    return world.engine.send(world.engine.preview()["confirmation_id"])


# T1: the kept entry's own plays count in the floor
def test_a_kept_entry_reset_after_the_carry_keeps_its_new_plays(world: jriver.World) -> None:
    _, kept = jriver._two_copies(world)
    _carry(world, [jriver.SONG])
    entry = world.fake.entries[kept]
    entry.rating, entry.plays, entry.last_played = 0, 11, 1_700_000_000
    _give_back(world, [jriver.SONG], jriver.RESTORE_RECEIPT)
    assert world.fake.entries[kept].plays == 11


def test_plays_since_the_carries_stay_after_both_give_backs(world: jriver.World) -> None:
    _, kept = jriver._two_copies(world)
    world.fake.add(world.server_path(*SECOND), plays=3)
    _carry(world, [jriver.SONG, SECOND])
    world.fake.entries[kept].plays += 4
    world.fake.entries[kept].last_played = 1_700_000_000
    _give_back(world, [jriver.SONG, SECOND], jriver.RESTORE_RECEIPT)
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 6, 1_700_000_000)


# T2: last played goes back whatever the restore order
def test_last_played_goes_back_whatever_the_restore_order(world: jriver.World) -> None:
    _, kept = jriver._two_copies(world)
    world.fake.add(world.server_path(*SECOND), plays=3, last_played=1_650_000_000)
    _carry(world, [jriver.SONG, SECOND])
    assert world.fake.entries[kept].last_played == 1_650_000_000
    _give_back(world, [jriver.SONG, SECOND], jriver.RESTORE_RECEIPT)
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)


def test_last_played_goes_back_when_the_oldest_carry_is_restored_alone_first(
    world: jriver.World,
) -> None:
    _, kept = jriver._two_copies(world)
    world.fake.add(world.server_path(*SECOND), plays=3, last_played=1_650_000_000)
    _carry(world, [jriver.SONG, SECOND])
    _give_back(world, [jriver.SONG], jriver.RESTORE_RECEIPT)
    assert world.fake.entries[kept].last_played == 1_650_000_000
    _give_back(world, [SECOND], "d" * 32)
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)


def test_three_carries_restored_in_mixed_order(world: jriver.World) -> None:
    old, kept = jriver._two_copies(world)
    c2 = world.fake.add(world.server_path(*SECOND), plays=3)
    c3 = world.fake.add(world.server_path(*THIRD), plays=5)
    _carry(world, [jriver.SONG, SECOND, THIRD])
    assert world.fake.entries[kept].plays == 20
    _give_back(world, [SECOND], jriver.RESTORE_RECEIPT)
    assert world.fake.entries[kept].plays == 17
    _give_back(world, [THIRD, jriver.SONG], "d" * 32)
    entry = world.fake.entries[kept]
    assert (entry.rating, entry.plays, entry.last_played) == (0, 2, 1_500_000_000)
    assert [world.fake.entries[key].plays for key in (old, c2, c3)] == [10, 3, 5]


def test_undo_of_an_earlier_give_back_after_a_later_one(world: jriver.World) -> None:
    old, kept = jriver._two_copies(world)
    world.fake.add(world.server_path(*SECOND), plays=3)
    _carry(world, [jriver.SONG, SECOND])
    first = _give_back(world, [jriver.SONG], jriver.RESTORE_RECEIPT)
    second = _give_back(world, [SECOND], "d" * 32)
    assert first["status"] == "completed", first
    assert second["status"] == "completed", second
    assert world.fake.entries[kept].plays == 2
    undone = world.engine.undo(_follow_up(first))
    assert undone["status"] == "partial"
    assert world.fake.entries[kept].plays == 2 and world.fake.entries[old].plays == 10
    assert world.engine.undo(_follow_up(second))["status"] == "undone"
    assert world.fake.entries[kept].plays == 5


# ---- T1018u: the give-back chain walk -----------------------------------------------------------
FOURTH = ("A", "01 - Song (4).mp3")
R1, R2, R3, R4 = ("1" * 32, "2" * 32, "3" * 32, "4" * 32)  # removals
U1, U2 = ("c" * 32, "d" * 32)  # restores


@pytest.fixture
def removed_world(
    tmp_path: Path, jriver_verified_fake_build: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[jriver.World]:
    build = frozenset({(34, 0, 31)})
    monkeypatch.setattr(media_server_jriver, "VERIFIED_PLAYLIST_EDIT_BUILDS", build)
    monkeypatch.setattr(media_server_jriver, "VERIFIED_DELETE_BUILDS", build)
    fake = FakeMCWS().start()
    world, database = jriver._world(
        tmp_path, fake, duplicate_copies_user_data_rating="prefer_removed"
    )
    try:
        yield world
    finally:
        fake.close()
        database.dispose()


def _carry_as(world: jriver.World, removal: str, copies: list[tuple[str, ...]]) -> None:
    changes = _remove_several(world, removal, copies, jriver.FLAC)
    world.engine.queue({removal: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed"


def _restore_as(
    world: jriver.World, receipt: str, copies: list[tuple[tuple[str, ...], str]]
) -> None:
    changes = []
    for parts, removal in copies:
        changes += _restore_several(world, receipt, removal, [parts])
    world.engine.queue({receipt: (changes, [])})
    sent = world.engine.send(world.engine.preview()["confirmation_id"])
    assert sent["status"] == "completed", sent


# U1: the walk never jumps to a later carry
def test_the_walk_never_jumps_to_a_later_carry(removed_world: jriver.World) -> None:
    world = removed_world
    world.fake.add(world.server_path(*jriver.SONG), rating=4, plays=10)
    kept = world.fake.add(world.server_path(*jriver.FLAC), rating=3, plays=2)
    world.fake.add(world.server_path(*SECOND), rating=3, plays=3)
    _carry_as(world, R1, [jriver.SONG, SECOND])
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (3, 15)
    _restore_as(world, U1, [(SECOND, R1)])
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (4, 12)
    _restore_as(world, U2, [(jriver.SONG, R1)])
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (3, 2)


# U2: the walk follows the chain step by step
def test_four_separate_carries_walk_back_to_the_kept_entry_s_own_rating(
    removed_world: jriver.World,
) -> None:
    world = removed_world
    kept = world.fake.add(world.server_path(*jriver.FLAC), rating=2, plays=2)
    for parts, rating, plays, removal in (
        (jriver.SONG, 4, 10, R1),
        (SECOND, 5, 3, R2),
        (THIRD, 4, 5, R3),
        (FOURTH, 1, 4, R4),
    ):
        world.fake.add(world.server_path(*parts), rating=rating, plays=plays)
        _carry_as(world, removal, [parts])
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (1, 24)
    _restore_as(world, U1, [(jriver.SONG, R1), (SECOND, R2), (THIRD, R3)])
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (1, 6)
    _restore_as(world, U2, [(FOURTH, R4)])
    assert (world.fake.entries[kept].rating, world.fake.entries[kept].plays) == (2, 2)
