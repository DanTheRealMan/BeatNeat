"""Kodi phase 2: carry, give-back, scans and Undo never lose or double history (0.8.64, T1018).

The T1018 review's Kodi cases, against the fake Kodi JSON-RPC server (``tests/fake_kodi.py``) on
127.0.0.1 and a synthetic database. Each names the review finding it covers.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.fake_kodi import FakeKodi, history_of
from tests.unit.application import test_kodi_removed_copies as kodi

from beatneat.db.engine import create_database
from beatneat.db.inventory_scope import normalize_path

pytestmark = pytest.mark.allow_loopback
SET_DETAILS = "AudioLibrary.SetSongDetails"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[kodi.World]:
    fake = FakeKodi().start()
    fake.ignores_empty_last_played = True
    world = kodi._world(tmp_path, [fake])
    try:
        yield world
    finally:
        fake.close()
        world._database.dispose()


def _follow_up(result: dict) -> str:
    return result["follow_ups"][0]["follow_up_id"]


def _remove_several(
    world: kodi.World, receipt: str, removed: list[tuple[str, ...]], kept: tuple[str, ...]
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
        world.library.disk.pop(world.server_path(*parts), None)
        world.exists.discard(path)
        changes.append((path, "deleted"))
    return changes


def _refuse_writes_except_to(world: kodi.World, monkeypatch: pytest.MonkeyPatch, file: str) -> None:
    """Kodi answers OK to every SetSongDetails but stores only the ones for ``file``."""

    original = world.fake._AudioLibrary_SetSongDetails

    def accept_without_writing(params: dict) -> str:
        song = world.library.songs[params["songid"]]
        return original(params) if song.file == file else "OK"

    monkeypatch.setattr(world.fake, "_AudioLibrary_SetSongDetails", accept_without_writing)


# M1 ------------------------------------------------------------------------------------------
def test_two_removals_that_keep_the_same_copy_both_carry(world: kodi.World) -> None:
    _, kept = kodi._two_copies(world)
    second = ("B", "Second.mp3")
    world.library.add(world.server_path(*second), playcount=3)
    world.remove()
    world.remove(second, receipt="c" * 32)
    _, result = world.send()
    assert (result["status"], world.library.songs[kept].playcount) == ("completed", 15)


def test_one_removal_of_two_copies_carries_both(world: kodi.World) -> None:
    """Three copies; one Duplicates apply removes two for the third: 2 + 10 + 3 plays."""

    _, kept = kodi._two_copies(world)
    second = ("A", "01 - Song (2).mp3")
    world.library.add(world.server_path(*second), playcount=3)
    changes = _remove_several(world, kodi.RECEIPT, [kodi.REMOVED, second], kodi.KEPT)
    world.engine.queue({kodi.RECEIPT: (changes, [], False)})
    _, sent = world.send()
    assert (sent["status"], world.library.songs[kept].playcount) == ("completed", 15)


# M5 ------------------------------------------------------------------------------------------
def test_undo_of_a_give_back_leaves_it_when_the_restored_copy_was_played_since(
    world: kodi.World,
) -> None:
    kodi._sent_carry(world)
    world.library.clean()
    world.restore()
    _, sent = world.send()
    assert sent["status"] == "completed"
    world.song(*kodi.REMOVED).playcount += 1
    calls = len(world.fake.calls(SET_DETAILS))
    undone = world.engine.undo(_follow_up(sent))
    assert undone["status"] == "partial"
    assert (len(world.fake.calls(SET_DETAILS)), history_of(world.song(*kodi.KEPT))) == (
        calls,
        (0, 2, kodi.EARLIER),
    )


# M6 ------------------------------------------------------------------------------------------
def test_undo_of_a_carry_keeps_it_until_kodi_lists_the_old_song_with_its_history(
    world: kodi.World,
) -> None:
    sent = kodi._sent_carry(world)
    world.library.clean()
    world.restore()  # The audio is back. Kodi hasn't read it or got its plays back.
    assert world.song(*kodi.REMOVED) is None
    result = world.engine.undo(_follow_up(sent))
    assert (result["status"], history_of(world.song(*kodi.KEPT))) == (
        "partial",
        (8, 12, kodi.PLAYED),
    )


# M7 ------------------------------------------------------------------------------------------
def test_a_give_back_re_reads_the_restored_song_when_it_sends(world: kodi.World) -> None:
    kodi._sent_carry(world)
    world.restore()
    preview = world.engine.preview()
    assert preview["lines"][-1]["old_values"] is None
    old = world.song(*kodi.REMOVED)
    old.userrating, old.playcount, old.lastplayed = 0, 0, ""
    result = world.engine.send(preview["confirmation_id"])
    assert (result["status"], history_of(world.song(*kodi.KEPT))) == (
        "partial",
        (8, 12, kodi.PLAYED),
    )


# M9 ------------------------------------------------------------------------------------------
def test_a_parent_folder_is_scanned_once_per_send(world: kodi.World) -> None:
    pairs = [
        (kodi.NESTED_REMOVED, kodi.NESTED_KEPT),
        (("Artist", "Album", "02.mp3"), ("Artist", "Album (copy)", "02.flac")),
    ]
    parent = world.server_path("Artist")
    world.fake.skip_scans.update({parent, world.server_path("Artist", "Album (copy)")})
    for index, (removed, kept) in enumerate(pairs, start=1):
        world.library.add(world.server_path(*removed), playcount=index)
        world.library.disk[world.server_path(*kept)] = {}
        world.remove(removed, kept, receipt=str(index) * 32)
    _, sent = world.send()
    assert sent["status"] == "partial"
    assert [scan.rstrip("/") for scan in world.fake.scans].count(parent) == 1


def test_a_parent_folder_scan_is_previewed_and_journaled(world: kodi.World) -> None:
    world.library.add(
        world.server_path(*kodi.NESTED_REMOVED), userrating=8, playcount=10, lastplayed=kodi.PLAYED
    )
    world.library.disk[world.server_path(*kodi.NESTED_KEPT)] = {}
    world.fake.skip_scans = {world.server_path("Artist", "Album (copy)")}
    world.remove(kodi.NESTED_REMOVED, kodi.NESTED_KEPT)
    preview, sent = world.send()
    parent = world.server_path("Artist")
    assert world.fake.scans[-1] == parent  # the fallback ran
    quoted = (f'"{parent}"', f'"{parent}/"')
    events = world.engine.journal.events(_follow_up(sent))
    journaled = [
        event.event_type
        for event in events
        if any(name in json.dumps(event.details, default=str) for name in quoted)
    ]
    assert any(name in json.dumps(preview["lines"]) for name in quoted)
    assert journaled


@pytest.mark.parametrize("fillers", [10, 20_000])
def test_a_same_tags_copy_past_the_row_limit_still_counts_as_near(
    tmp_path: Path, fillers: int
) -> None:
    from beatneat.application.kodi_follow_up import inventory_duplicates_near
    from beatneat.db.engine import create_session_factory

    database = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(database)
    music = tmp_path / "Music"
    at = datetime.now(UTC)

    def row(path: Path, album: str, track: int, title: str) -> dict[str, object]:
        return {
            "path": str(path),
            "key": normalize_path(path),
            "file": path.name,
            "at": at,
            "album": album,
            "track": track,
            "title": title,
        }

    rows = [
        row(music / "Artist" / "Filler" / f"{index:05d}.mp3", "Filler", 1, f"Filler {index}")
        for index in range(fillers)
    ]
    rows.append(row(music / "Artist" / "Live" / "01.mp3", "Live", 1, "Opening"))
    rows.append(row(music / "Other" / "01.mp3", "Live", 1, "Opening"))
    try:
        with database.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                    "modified_time_ns, status, discovered_at, artwork_count, album, disc_number, "
                    "track_number, title) VALUES (:path, :key, :file, 10, 1, 'ok', :at, 0, "
                    ":album, 1, :track, :title)"
                ),
                rows,
            )
        assert inventory_duplicates_near(
            factory, str(music / "Artist"), str(music / "Artist" / "Album (copy)")
        )
    finally:
        database.dispose()


# L1 ------------------------------------------------------------------------------------------
def test_a_give_back_checks_the_restored_song_kept_it_before_subtracting(
    world: kodi.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    kodi._sent_carry(world)
    world.library.clean()
    world.restore()
    preview = world.engine.preview()
    _refuse_writes_except_to(world, monkeypatch, world.server_path(*kodi.KEPT))
    result = world.engine.send(preview["confirmation_id"])
    assert result["status"] == "partial"
    assert history_of(world.song(*kodi.REMOVED)) == (0, 0, "")
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)


def test_undo_after_a_failed_give_back_leaves_the_kept_song_whole(
    world: kodi.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    kodi._sent_carry(world)
    world.library.clean()
    world.restore()
    preview = world.engine.preview()
    original = world.fake._AudioLibrary_SetSongDetails
    _refuse_writes_except_to(world, monkeypatch, world.server_path(*kodi.KEPT))
    result = world.engine.send(preview["confirmation_id"])
    monkeypatch.setattr(world.fake, "_AudioLibrary_SetSongDetails", original)
    assert result["status"] == "partial"
    world.engine.undo(_follow_up(result))
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)


# L2 ------------------------------------------------------------------------------------------
def test_kodi_s_one_song_keeps_a_history_it_got_after_the_scan(
    world: kodi.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    song_id = kodi._one_song_for_both(world)
    world.remove()
    preview = world.engine.preview()
    original_scan = world.fake._AudioLibrary_Scan

    def scan_then_get_new_rating(params: dict) -> str:
        answer = original_scan(params)
        song = world.library.songs[song_id]
        song.userrating, song.playcount, song.lastplayed = 10, 1, "2026-11-03 11:00:00"
        return answer

    monkeypatch.setattr(world.fake, "_AudioLibrary_Scan", scan_then_get_new_rating)
    world.engine.send(preview["confirmation_id"])
    assert history_of(world.song(*kodi.KEPT)) == (10, 1, "2026-11-03 11:00:00")


# L8 ------------------------------------------------------------------------------------------
def test_a_restore_re_checks_the_folder_mapping_before_it_scans(world: kodi.World) -> None:
    kodi._sent_carry(world)
    world.restore()
    preview = world.engine.preview()
    world.settings["media_server_kodi"][0]["mappings"][0]["server_root"] = "smb://nas/OtherLibrary"
    result = world.engine.send(preview["confirmation_id"])
    assert result["status"] in {"refused", "partial", "waiting"}
    assert world.fake.scans == []


# L9 ------------------------------------------------------------------------------------------
def test_clean_refuses_a_song_id_that_now_names_another_file(world: kodi.World) -> None:
    from beatneat.application.kodi_library import KodiLibrary
    from beatneat.config import UserSettings
    from beatneat.db.engine import create_session_factory

    stale, _ = kodi._two_copies(world)
    world.remove()
    library = KodiLibrary(
        world.engine,
        create_session_factory(world._database),
        lambda: UserSettings.model_validate(world.settings),
    )
    preview = library.preview_clean()
    assert (preview["status"], preview["count"]) == ("ready", 1)
    song = world.library.songs[stale]
    song.file = world.server_path("B", "Changed.mp3")
    world.library._index = world.library._ordered = None
    result = library.clean(preview["confirmation_id"])
    assert (result["status"], world.fake.cleans) == ("refused", 0)


# ---- T1018s: the delta review ------------------------------------------------------------------
SECOND = ("A", "01 - Song (2).mp3")


def _restore_several(
    world: kodi.World, receipt: str, removal: str, restored: list[tuple[str, ...]]
) -> list[tuple[str, str]]:
    """One Duplicates restore (one receipt) brings several copies back."""

    changes = []
    for parts in restored:
        path = world.local_path(*parts)
        world.restores[(receipt, path)] = removal
        world.exists.add(path)
        world.library.disk.setdefault(world.server_path(*parts), {})
        changes.append((path, "created"))
    return changes


def _two_carried(world: kodi.World) -> tuple[int, int, int]:
    """Two removed copies (8/10/PLAYED and 0/3/none) carried to one kept song (0/2/EARLIER) by
    one removal: the kept song holds (8, 15, PLAYED)."""

    old, kept = kodi._two_copies(world)
    second = world.library.add(world.server_path(*SECOND), playcount=3)
    changes = _remove_several(world, kodi.RECEIPT, [kodi.REMOVED, SECOND], kodi.KEPT)
    world.engine.queue({kodi.RECEIPT: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"
    assert history_of(world.library.songs[kept]) == (8, 15, kodi.PLAYED)
    return old, second, kept


# S1: each give-back gives back its own carry's share
def test_both_restored_copies_give_back_their_plays(world: kodi.World) -> None:
    _two_carried(world)
    changes = _restore_several(world, kodi.RESTORE_RECEIPT, kodi.RECEIPT, [kodi.REMOVED, SECOND])
    world.engine.queue({kodi.RESTORE_RECEIPT: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"
    assert history_of(world.song(*kodi.REMOVED)) == (8, 10, kodi.PLAYED)
    assert history_of(world.song(*SECOND))[1] == 3
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_two_carries_are_given_back_one_restore_at_a_time(world: kodi.World) -> None:
    _two_carried(world)
    world.restore(kodi.REMOVED)
    world.send()
    assert history_of(world.song(*kodi.KEPT))[1] == 5
    world.restore(SECOND, receipt="d" * 32)
    world.send()
    assert history_of(world.song(*kodi.KEPT))[1] == 2


# S2: Undo of a give-back whose restored song is gone puts the history back on the kept song
def test_undo_of_a_give_back_restores_the_kept_song_when_the_restored_song_is_gone(
    world: kodi.World,
) -> None:
    kodi._sent_carry(world)
    world.library.clean()
    world.restore()
    _, sent = world.send()
    assert sent["status"] == "completed"
    assert history_of(world.song(*kodi.REMOVED)) == (8, 10, kodi.PLAYED)
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    world.library.disk.pop(world.server_path(*kodi.REMOVED))
    world.library.clean()
    assert world.song(*kodi.REMOVED) is None
    world.engine.undo(_follow_up(sent))
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)


def test_undo_of_a_plain_give_back_restores_the_kept_song_when_the_restored_song_is_gone(
    world: kodi.World,
) -> None:
    kodi._sent_carry(world)
    world.restore()
    _, sent = world.send()
    assert sent["status"] == "completed"
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    world.library.disk.pop(world.server_path(*kodi.REMOVED))
    world.library.clean()
    world.engine.undo(_follow_up(sent))
    assert history_of(world.song(*kodi.KEPT)) == (8, 12, kodi.PLAYED)


def test_undo_of_a_give_back_leaves_both_songs_when_the_restored_song_was_played(
    world: kodi.World,
) -> None:
    kodi._sent_carry(world)
    world.restore()
    _, sent = world.send()
    world.song(*kodi.REMOVED).playcount += 1
    world.engine.undo(_follow_up(sent))
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    assert history_of(world.song(*kodi.REMOVED)) == (8, 11, kodi.PLAYED)


# M1 chains, kept as regression checks
def test_a_chain_whose_first_line_is_refused_writes_nothing(world: kodi.World) -> None:
    old, kept = kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3)
    changes = _remove_several(world, kodi.RECEIPT, [kodi.REMOVED, SECOND], kodi.KEPT)
    world.engine.queue({kodi.RECEIPT: (changes, [], False)})
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]].count("carry") == 2
    world.library.songs[kept].userrating = 10  # rated in Kodi after the preview
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "partial"
    assert history_of(world.library.songs[kept]) == (10, 2, kodi.EARLIER)
    assert world.fake.calls(SET_DETAILS) == []
    assert history_of(world.library.songs[old]) == (8, 10, kodi.PLAYED)


def test_a_chain_waits_and_goes_once_kodi_lists_the_kept_copy(world: kodi.World) -> None:
    world.library.add(
        world.server_path(*kodi.REMOVED), userrating=8, playcount=10, lastplayed=kodi.PLAYED
    )
    world.library.add(world.server_path(*SECOND), playcount=3)
    changes = _remove_several(world, kodi.RECEIPT, [kodi.REMOVED, SECOND], kodi.KEPT)
    world.engine.queue({kodi.RECEIPT: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "partial"
    assert world.engine.waiting()["change_count"] == 2
    kept = world.library.add(world.server_path(*kodi.KEPT), playcount=2, lastplayed=kodi.EARLIER)
    _, sent = world.send()
    assert sent["status"] == "completed"
    assert history_of(world.library.songs[kept]) == (8, 15, kodi.PLAYED)


# ---- T1018t: give-back arithmetic ---------------------------------------------------------------
THIRD = ("A", "01 - Song (3).mp3")
LATER = "2026-11-01 09:00:00"
LATEST = "2026-11-20 09:00:00"


def _carry(world: kodi.World, copies: list[tuple[str, ...]]) -> dict:
    changes = _remove_several(world, kodi.RECEIPT, copies, kodi.KEPT)
    world.engine.queue({kodi.RECEIPT: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"
    return sent


def _give_back(world: kodi.World, copies: list[tuple[str, ...]], receipt: str) -> dict:
    changes = _restore_several(world, receipt, kodi.RECEIPT, copies)
    world.engine.queue({receipt: (changes, [], False)})
    _, sent = world.send()
    return sent


# T1: the kept song's own plays count in the floor
def test_a_kept_song_reset_after_the_carry_keeps_its_new_plays(world: kodi.World) -> None:
    _, kept = kodi._two_copies(world)
    _carry(world, [kodi.REMOVED])
    song = world.library.songs[kept]
    song.userrating, song.playcount, song.lastplayed = 0, 11, LATEST
    _give_back(world, [kodi.REMOVED], kodi.RESTORE_RECEIPT)
    assert history_of(world.song(*kodi.KEPT))[1] == 11


def test_plays_since_the_carries_stay_after_both_give_backs(world: kodi.World) -> None:
    _, kept = kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3)
    _carry(world, [kodi.REMOVED, SECOND])
    world.library.songs[kept].playcount += 4
    world.library.songs[kept].lastplayed = LATEST
    _give_back(world, [kodi.REMOVED, SECOND], kodi.RESTORE_RECEIPT)
    assert history_of(world.song(*kodi.KEPT)) == (0, 6, LATEST)


# T2: last played and rating go back whatever the restore order
def test_last_played_goes_back_whatever_the_restore_order(world: kodi.World) -> None:
    kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3, lastplayed=LATER)
    _carry(world, [kodi.REMOVED, SECOND])
    assert history_of(world.song(*kodi.KEPT)) == (8, 15, LATER)
    _give_back(world, [kodi.REMOVED, SECOND], kodi.RESTORE_RECEIPT)
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_last_played_goes_back_when_the_newest_carry_goes_first(world: kodi.World) -> None:
    kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3, lastplayed=LATER)
    _carry(world, [kodi.REMOVED, SECOND])
    _give_back(world, [SECOND, kodi.REMOVED], kodi.RESTORE_RECEIPT)
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_last_played_goes_back_when_the_oldest_carry_is_restored_alone_first(
    world: kodi.World,
) -> None:
    kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3, lastplayed=LATER)
    _carry(world, [kodi.REMOVED, SECOND])
    _give_back(world, [kodi.REMOVED], kodi.RESTORE_RECEIPT)
    assert history_of(world.song(*kodi.KEPT)) == (0, 5, LATER)
    _give_back(world, [SECOND], "d" * 32)
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_a_rating_goes_back_whatever_the_restore_order(tmp_path: Path) -> None:
    fake = FakeKodi().start()
    fake.ignores_empty_last_played = True
    world = kodi._world(tmp_path, [fake], duplicate_copies_user_data_rating="prefer_highest")
    try:
        world.library.add(world.server_path(*kodi.REMOVED), userrating=6, playcount=10)
        kept = world.library.add(world.server_path(*kodi.KEPT), playcount=2)
        world.exists.add(world.local_path(*kodi.KEPT))
        world.library.add(world.server_path(*SECOND), userrating=10, playcount=3)
        _carry(world, [kodi.REMOVED, SECOND])
        assert world.library.songs[kept].userrating == 10
        _give_back(world, [kodi.REMOVED, SECOND], kodi.RESTORE_RECEIPT)
        song = world.song(*kodi.KEPT)
        assert (song.userrating, song.playcount) == (0, 2)
    finally:
        fake.close()
        world._database.dispose()


def test_three_carries_restored_in_mixed_order(world: kodi.World) -> None:
    _, kept = kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3)
    world.library.add(world.server_path(*THIRD), playcount=5)
    _carry(world, [kodi.REMOVED, SECOND, THIRD])
    assert world.library.songs[kept].playcount == 20
    _give_back(world, [SECOND], kodi.RESTORE_RECEIPT)
    assert world.song(*kodi.KEPT).playcount == 17
    _give_back(world, [THIRD, kodi.REMOVED], "d" * 32)
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    assert [history_of(world.song(*c))[1] for c in (kodi.REMOVED, SECOND, THIRD)] == [10, 3, 5]


def test_undo_of_an_earlier_give_back_after_a_later_one(world: kodi.World) -> None:
    kodi._two_copies(world)
    world.library.add(world.server_path(*SECOND), playcount=3)
    _carry(world, [kodi.REMOVED, SECOND])
    first = _give_back(world, [kodi.REMOVED], kodi.RESTORE_RECEIPT)
    second = _give_back(world, [SECOND], "d" * 32)
    assert world.song(*kodi.KEPT).playcount == 2
    undone = world.engine.undo(_follow_up(first))
    assert undone["status"] == "partial"
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)
    assert history_of(world.song(*kodi.REMOVED)) == (8, 10, kodi.PLAYED)
    assert world.engine.undo(_follow_up(second))["status"] == "undone"
    assert world.song(*kodi.KEPT).playcount == 5


# ---- T1018u: the give-back chain walk -----------------------------------------------------------
# Rating policy prefer_removed lets a later carry put back a value an earlier one replaced, so
# one carry's after can equal another's before by coincidence.
FOURTH = ("A", "01 - Song (4).mp3")
R1, R2, R3, R4 = ("1" * 32, "2" * 32, "3" * 32, "4" * 32)  # removals
U1, U2 = ("c" * 32, "d" * 32)  # restores


@pytest.fixture
def removed_world(tmp_path: Path) -> Iterator[kodi.World]:
    fake = FakeKodi().start()
    fake.ignores_empty_last_played = True
    world = kodi._world(tmp_path, [fake], duplicate_copies_user_data_rating="prefer_removed")
    try:
        yield world
    finally:
        fake.close()
        world._database.dispose()


def _carry_as(world: kodi.World, removal: str, copies: list[tuple[str, ...]]) -> None:
    changes = _remove_several(world, removal, copies, kodi.KEPT)
    world.engine.queue({removal: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed"


def _restore_as(world: kodi.World, receipt: str, copies: list[tuple[tuple[str, ...], str]]) -> None:
    changes = []
    for parts, removal in copies:
        changes += _restore_several(world, receipt, removal, [parts])
    world.engine.queue({receipt: (changes, [], False)})
    _, sent = world.send()
    assert sent["status"] == "completed", sent


def _rating(world: kodi.World) -> tuple[int, int]:
    song = world.song(*kodi.KEPT)
    return song.userrating, song.playcount


def _coincidence(world: kodi.World) -> None:
    """Kept rated 6 (2 plays); copy 1 rated 8 carries 6 -> 8, then copy 2 rated 6 carries 8 -> 6."""

    world.library.add(world.server_path(*kodi.REMOVED), userrating=8, playcount=10)
    world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
    world.exists.add(world.local_path(*kodi.KEPT))
    world.library.add(world.server_path(*SECOND), userrating=6, playcount=3)
    _carry_as(world, R1, [kodi.REMOVED, SECOND])
    assert _rating(world) == (6, 15)


# U1: the walk never jumps to a later carry
def test_the_walk_never_jumps_to_a_later_carry(removed_world: kodi.World) -> None:
    world = removed_world
    _coincidence(world)
    _restore_as(world, U1, [(SECOND, R1)])
    assert _rating(world) == (8, 12)
    _restore_as(world, U2, [(kodi.REMOVED, R1)])
    assert _rating(world) == (6, 2)


def test_coinciding_values_go_back_when_both_copies_are_restored_together(
    removed_world: kodi.World,
) -> None:
    world = removed_world
    _coincidence(world)
    _restore_as(world, U1, [(kodi.REMOVED, R1), (SECOND, R1)])
    assert _rating(world) == (6, 2)


# U2: the walk follows the chain step by step
def _four_carries(world: kodi.World, removals: tuple[str, str, str, str]) -> None:
    world.library.add(world.server_path(*kodi.KEPT), userrating=6, playcount=2)
    world.exists.add(world.local_path(*kodi.KEPT))
    for parts, rating, plays in (
        (kodi.REMOVED, 8, 10),
        (SECOND, 9, 3),
        (THIRD, 8, 5),
        (FOURTH, 5, 4),
    ):
        world.library.add(world.server_path(*parts), userrating=rating, playcount=plays)
    if len(set(removals)) == 1:
        _carry_as(world, removals[0], [kodi.REMOVED, SECOND, THIRD, FOURTH])
    else:
        for parts, removal in zip((kodi.REMOVED, SECOND, THIRD, FOURTH), removals, strict=True):
            _carry_as(world, removal, [parts])
    assert _rating(world) == (5, 24)


def test_four_separate_carries_walk_back_to_the_kept_song_s_own_rating(
    removed_world: kodi.World,
) -> None:
    world = removed_world
    _four_carries(world, (R1, R2, R3, R4))
    _restore_as(world, U1, [(kodi.REMOVED, R1), (SECOND, R2), (THIRD, R3)])
    assert _rating(world) == (5, 6)
    _restore_as(world, U2, [(FOURTH, R4)])
    assert _rating(world) == (6, 2)


def test_four_carries_in_one_removal_walk_back_to_the_kept_song_s_own_rating(
    removed_world: kodi.World,
) -> None:
    world = removed_world
    _four_carries(world, (R1, R1, R1, R1))
    _restore_as(world, U1, [(kodi.REMOVED, R1), (SECOND, R1), (THIRD, R1)])
    _restore_as(world, U2, [(FOURTH, R1)])
    assert _rating(world) == (6, 2)


# U3: a carry given back before the next carry was sent is not in that carry's chain
def _recarry(world: kodi.World) -> None:
    kodi._two_copies(world)
    _carry_as(world, R1, [kodi.REMOVED])
    _restore_as(world, U1, [(kodi.REMOVED, R1)])
    assert world.song(*kodi.KEPT).playcount == 2
    world.library.add(world.server_path(*SECOND), playcount=3)
    _carry_as(world, R2, [SECOND])
    assert world.song(*kodi.KEPT).playcount == 5


def test_a_carry_after_a_give_back_is_given_back_too(world: kodi.World) -> None:
    _recarry(world)
    _restore_as(world, U2, [(SECOND, R2)])
    assert history_of(world.song(*kodi.KEPT)) == (0, 2, kodi.EARLIER)


def test_a_carry_after_a_give_back_keeps_new_plays_after_a_reset(world: kodi.World) -> None:
    _recarry(world)
    song = world.song(*kodi.KEPT)
    song.playcount, song.lastplayed = 4, LATEST
    _restore_as(world, U2, [(SECOND, R2)])
    assert world.song(*kodi.KEPT).playcount == 4


def test_last_played_goes_back_to_what_a_carry_after_a_give_back_replaced(
    world: kodi.World,
) -> None:
    world.library.add(world.server_path(*kodi.REMOVED), playcount=10, lastplayed=kodi.PLAYED)
    world.library.add(world.server_path(*kodi.KEPT), playcount=2)
    world.exists.add(world.local_path(*kodi.KEPT))
    _carry_as(world, R1, [kodi.REMOVED])
    _restore_as(world, U1, [(kodi.REMOVED, R1)])
    assert history_of(world.song(*kodi.KEPT))[1:] == (2, kodi.PLAYED)  # Kodi can't clear it
    world.library.add(world.server_path(*SECOND), playcount=3, lastplayed=LATER)
    _carry_as(world, R2, [SECOND])
    assert history_of(world.song(*kodi.KEPT))[1:] == (5, LATER)
    _restore_as(world, U2, [(SECOND, R2)])
    assert history_of(world.song(*kodi.KEPT))[1:] == (2, kodi.PLAYED)
