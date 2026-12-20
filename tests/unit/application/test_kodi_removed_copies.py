"""A removed duplicate copy's Kodi history goes to the kept copy (0.8.64, Kodi phase 2).

Every test runs against the fake Kodi JSON-RPC server (``tests/fake_kodi.py``) on 127.0.0.1 and a
synthetic database. The rules are JRiver's (``test_jriver_removed_copies``): Duplicate copies:
user data decides the carry, the old song stays (Kodi's remote control can't remove one song),
a restore gives back exactly what the carry moved, and Undo never loses history.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi, FakeLibrary, history_of

from beatneat.application.kodi_follow_up import KodiFollowUp, ScanTiming
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_server_follow_up import HistoryRow
from beatneat.providers.media_server_kodi import last_played_seconds
from beatneat.ui.kodi_settings import line_text

pytestmark = pytest.mark.allow_loopback
SERVER_ROOT = "smb://nas/Music"
RECEIPT = "a" * 32
RESTORE_RECEIPT = "b" * 32
PLAYED = "2026-10-01 20:15:00"
EARLIER = "2026-09-01 10:00:00"
FAST = ScanTiming(idle=3.0, start=0.2, finish=3.0, appear=0.5, poll=0.02)
REMOVED = ("A", "01 - Song.mp3")
KEPT = ("A", "01 - Song.flac")


class Password:
    def resolve(self, _reference: str) -> str:
        return "test-password"


@dataclass
class World:
    fakes: list[FakeKodi]
    engine: KodiFollowUp
    local: Path
    settings: dict[str, Any]
    exists: set[str] = field(default_factory=set)
    removals: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    restores: dict[tuple[str, str], str] = field(default_factory=dict)
    # 0.8.64: the tags BeatNeat reads per file (album, disc, track, title), and the
    # folders whose other folders hold a copy with another file's tags.
    tags: dict[str, tuple[str, ...]] = field(default_factory=dict)
    near: set[str] = field(default_factory=set)

    @property
    def fake(self) -> FakeKodi:
        return self.fakes[0]

    @property
    def library(self) -> FakeLibrary:
        return self.fakes[0].library

    def local_path(self, *parts: str) -> str:
        return str(self.local.joinpath(*parts))

    def server_path(self, *parts: str) -> str:
        return "/".join((SERVER_ROOT, *parts))

    def remove(
        self,
        removed: tuple[str, ...] = REMOVED,
        kept: tuple[str, ...] = KEPT,
        *,
        receipt: str = RECEIPT,
        playlist_target: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """A duplicate removal took ``removed`` away for ``kept``, and its receipt arrives."""

        path = self.local_path(*removed)
        self.removals[(receipt, path)] = {
            "kept_path": self.local_path(*kept),
            "playlist_target": self.local_path(*(playlist_target or kept)),
            "destination": "managed_recovery",
        }
        self.library.disk.pop(self.server_path(*removed), None)
        self.exists.discard(path)
        return self.engine.queue({receipt: ([(path, "deleted")], [], False)})

    def restore(
        self, restored: tuple[str, ...] = REMOVED, *, receipt: str = RESTORE_RECEIPT
    ) -> dict[str, Any]:
        """Duplicates' Undo puts ``restored`` back, and its receipt arrives."""

        path = self.local_path(*restored)
        self.restores[(receipt, path)] = RECEIPT
        self.exists.add(path)
        self.library.disk[self.server_path(*restored)] = {}
        return self.engine.queue({receipt: ([(path, "created")], [], False)})

    def send(self) -> tuple[dict[str, Any], dict[str, Any]]:
        preview = self.engine.preview()
        return preview, self.engine.send(preview["confirmation_id"])

    def song(self, *parts: str) -> Any:
        return self.library.by_file(self.server_path(*parts))

    def no_violations(self) -> None:
        for fake in self.fakes:
            assert fake.violations == []


def _world(tmp_path: Path, fakes: list[FakeKodi], **settings: Any) -> World:
    database = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(database)
    local = tmp_path / "Music"
    names = ["Living room", "Bedroom"] if len(fakes) > 1 else [""]
    values: dict[str, Any] = {
        "media_server_kodi": [
            {
                "enabled": True,
                "name": names[index],
                "url": fake.url,
                "username": "kodi",
                "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
            }
            for index, fake in enumerate(fakes)
        ],
        **settings,
    }
    exists: set[str] = set()
    removals: dict[tuple[str, str], dict[str, Any]] = {}
    restores: dict[tuple[str, str], str] = {}
    tags: dict[str, tuple[str, ...]] = {}
    near: set[str] = set()
    engine = KodiFollowUp(
        factory,
        lambda: UserSettings.model_validate(values),
        credentials=Password(),
        pace=lambda _per_second: None,
        folder_exists=lambda _path: True,
        file_exists=lambda path: path in exists,
        timing=FAST,
        removal=lambda receipt, path: removals.get((receipt, path)),
        restore=lambda receipt, path: restores.get((receipt, path)),
        tags=lambda path: tags.get(path),
        duplicates_near=lambda parent, _folder: parent in near,
    )
    world = World(fakes, engine, local, values, exists, removals, restores, tags, near)
    world._database = database  # type: ignore[attr-defined]
    return world


@pytest.fixture
def fake() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
    server.ignores_empty_last_played = True  # as Kodi 22 does
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def world(tmp_path: Path, fake: FakeKodi) -> Iterator[World]:
    built = _world(tmp_path, [fake])
    try:
        yield built
    finally:
        built._database.dispose()  # type: ignore[attr-defined]


def _two_copies(world: World) -> tuple[int, int]:
    """The removed copy rated 8 (four stars), played 10 times, last on PLAYED; the kept copy
    unrated, played twice, last on EARLIER."""

    old = world.library.add(
        world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED
    )
    kept = world.library.add(world.server_path(*KEPT), playcount=2, lastplayed=EARLIER)
    world.exists.add(world.local_path(*KEPT))
    return old, kept


def _actions(preview: dict[str, Any]) -> list[str]:
    return [line.get("reason") or line["action"] for line in preview["lines"]]


def _sent_carry(world: World) -> dict[str, Any]:
    _two_copies(world)
    world.remove()
    _preview, sent = world.send()
    assert sent["status"] == "completed"
    return sent


# ---- the carry ---------------------------------------------------------------------------------
def test_a_removed_copy_gives_its_history_to_the_kept_copy_and_undo_takes_it_back(
    world: World,
) -> None:
    old, kept = _two_copies(world)
    queued = world.remove()
    assert queued["status"] == "waiting"
    assert world.fake.requests == []  # queued without a word to Kodi: Duplicates never waits
    preview = world.engine.preview()
    assert _actions(preview) == ["copy_song_stays", "carry"]
    carry = preview["lines"][1]
    assert (carry["file"], carry["from_file"]) == (
        world.local_path(*KEPT),
        world.local_path(*REMOVED),
    )
    assert carry["source"] == {"rating": 8, "plays": 10, "last_played": PLAYED}
    assert carry["new"] == {"rating": 8, "plays": 12, "last_played": PLAYED}
    assert preview["headline"] == "Kodi: give 1 kept copy a removed copy's ratings and plays."
    assert line_text(preview["lines"][0])[3].startswith("The removed copy's song stays in Kodi")
    assert line_text(carry)[1] == "A removed copy's rating, plays and last played"
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert history_of(world.library.songs[kept]) == (8, 12, PLAYED)
    # The old song stays, with its history: no scan of its folder, no Clean.
    assert history_of(world.library.songs[old]) == (8, 10, PLAYED)
    assert world.fake.scans == [] and world.fake.cleans == 0
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone"
    assert history_of(world.library.songs[kept]) == (0, 2, EARLIER)
    world.no_violations()


def test_the_carry_follows_duplicate_copies_user_data(tmp_path: Path, fake: FakeKodi) -> None:
    world = _world(
        tmp_path,
        [fake],
        duplicate_copies_user_data_rating="prefer_highest",
        duplicate_copies_user_data_play_counts="highest",
        duplicate_copies_user_data_target="same_class",
    )
    try:
        world.library.add(
            world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED
        )
        kept = world.library.add(world.server_path(*KEPT), userrating=6, playcount=2)
        target = world.library.add(world.server_path("B", "Other.flac"), playcount=1)
        world.remove(playlist_target=("B", "Other.flac"))
        preview, sent = world.send()
        assert sent["status"] == "completed"
        # same_class: the copy it was removed for, not the playlist target; the higher rating;
        # the higher play count.
        assert history_of(world.library.songs[kept]) == (8, 10, PLAYED)
        assert history_of(world.library.songs[target]) == (0, 1, "")
        assert preview["lines"][-1]["rating_policy"] == "prefer_highest"
        world.no_violations()
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_nothing_is_carried_while_duplicate_copies_user_data_is_off(
    tmp_path: Path, fake: FakeKodi
) -> None:
    world = _world(tmp_path, [fake], duplicate_copies_carry_user_data="off")
    try:
        _two_copies(world)
        world.remove()
        preview = world.engine.preview()
        assert _actions(preview) == ["copy_carry_off"]
        assert "user data is Off" in line_text(preview["lines"][0])[3]
        assert fake.calls("AudioLibrary.SetSongDetails") == []
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_the_daily_copy_gives_the_history_when_kodi_has_no_song_for_the_removed_copy(
    world: World,
) -> None:
    kept = world.library.add(world.server_path(*KEPT), playcount=2)
    view = world.engine.devices()[0]
    copy = world.engine.history.begin("kodi", view.scope)
    world.engine.history.add(
        copy,
        [
            HistoryRow(
                local_path=world.local_path(*REMOVED),
                server_path=world.server_path(*REMOVED),
                entry_key="9",
                rating=8.0,
                plays=10,
                last_played=last_played_seconds(PLAYED),
            )
        ],
    )
    world.engine.history.finish(copy, "completed")
    world.remove()
    preview, sent = world.send()
    assert _actions(preview) == ["carry"] and preview["lines"][0]["origin"] == "copy"
    assert sent["status"] == "completed"
    assert history_of(world.library.songs[kept]) == (8, 12, PLAYED)


def test_the_same_removal_is_never_carried_twice(world: World) -> None:
    _sent_carry(world)
    world.engine.queue({RECEIPT: ([(world.local_path(*REMOVED), "deleted")], [], False)})
    preview = world.engine.preview()
    assert _actions(preview) == ["carried_already"]


def test_a_kept_copy_kodi_does_not_list_is_scanned_first(world: World) -> None:
    world.library.add(world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED)
    world.library.disk[world.server_path(*KEPT)] = {}  # on disk, not in Kodi yet
    world.remove()
    preview, sent = world.send()
    assert _actions(preview) == ["copy_song_scanned", "scan", "carry"]
    assert sent["status"] == "completed"
    assert history_of(world.song(*KEPT)) == (8, 10, PLAYED)


def test_a_kept_copy_kodi_still_does_not_list_waits_and_goes_once_it_does(world: World) -> None:
    world.library.add(world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED)
    world.remove()
    _preview, sent = world.send()
    assert sent["status"] == "partial"  # refused: Kodi doesn't list the kept copy yet
    refused = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert refused.details["reason"] == "waiting"
    waiting = world.engine.waiting()
    assert waiting["status"] == "waiting" and waiting["change_count"] == 1
    world.library.add(world.server_path(*KEPT), playcount=2)  # Kodi lists it now
    _preview, sent = world.send()
    assert sent["status"] == "completed"
    assert history_of(world.song(*KEPT)) == (8, 12, PLAYED)
    assert world.engine.waiting()["status"] == "clear"


def test_a_device_sharing_the_library_reports_and_the_first_device_carries(
    tmp_path: Path,
) -> None:
    shared = FakeLibrary()
    first, second = FakeKodi(library=shared).start(), FakeKodi(library=shared).start()
    world = _world(tmp_path, [first, second])
    try:
        _two_copies(world)
        world.remove()
        preview, sent = world.send()
        by_device: dict[str, list[str]] = {}
        for line in preview["lines"]:
            by_device.setdefault(line["device"], []).append(line.get("reason") or line["action"])
        assert by_device == {"Living room": ["copy_song_stays", "carry"], "Bedroom": ["shared"]}
        assert sent["status"] == "completed"
        assert len(first.calls("AudioLibrary.SetSongDetails")) == 1
        assert second.calls("AudioLibrary.SetSongDetails") == []  # never added twice
    finally:
        first.close()
        second.close()
        world._database.dispose()  # type: ignore[attr-defined]


# ---- the give-back -----------------------------------------------------------------------------
def test_a_restore_gives_back_what_the_carry_moved_and_plays_since_stay(world: World) -> None:
    _sent_carry(world)
    kept = world.song(*KEPT)
    kept.playcount += 3  # played three times since the carry
    world.restore()
    preview, sent = world.send()
    assert _actions(preview) == ["scan", "give_back"]
    give = preview["lines"][1]
    assert give["now"] == {"userrating": 8, "playcount": 15, "lastplayed": PLAYED}
    assert give["new"] == {"userrating": 0, "playcount": 5, "lastplayed": EARLIER}
    assert give["old_values"] is None  # the old song still holds its history
    assert line_text(give)[1] == "Give back the removed copy's history"
    assert sent["status"] == "completed"
    assert history_of(world.song(*KEPT)) == (0, 5, EARLIER)
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)
    # Given back once: the same restore again gives nothing more.
    world.engine.queue({RESTORE_RECEIPT: ([(world.local_path(*REMOVED), "created")], [], False)})
    assert _actions(world.engine.preview()) == ["scan"]
    world.no_violations()


def test_kodi_can_t_clear_a_last_played_time_so_the_kept_copy_keeps_the_carried_one(
    world: World,
) -> None:
    world.library.add(world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED)
    world.library.add(world.server_path(*KEPT), playcount=2)  # never played until the carry
    world.exists.add(world.local_path(*KEPT))
    world.remove()
    world.send()
    world.restore()
    preview, sent = world.send()
    give = preview["lines"][1]
    assert give["new"] == {"userrating": 0, "playcount": 2, "lastplayed": PLAYED}
    assert give["not_reversed"] == [
        {
            "field": "lastplayed",
            "message": "Kodi can't clear a last-played time, so the kept copy keeps the "
            "carried one.",
        }
    ]
    assert "Kodi can't clear a last-played time" in line_text(give)[3]
    assert sent["status"] == "completed"
    assert history_of(world.song(*KEPT)) == (0, 2, PLAYED)


def test_a_restored_copy_kodi_no_longer_had_gets_its_history_put_back(world: World) -> None:
    _sent_carry(world)
    world.library.clean()  # a Clean took the removed copy's song
    assert world.song(*REMOVED) is None
    world.restore()
    preview, sent = world.send()
    give = preview["lines"][-1]
    assert give["action"] == "give_back"
    assert give["old_values"] == {"userrating": 8, "playcount": 10, "lastplayed": PLAYED}
    assert sent["status"] == "completed"
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)  # its new song, after the scan
    assert history_of(world.song(*KEPT)) == (0, 2, EARLIER)
    world.no_violations()


def test_a_rating_changed_since_the_carry_stays_on_the_kept_copy(world: World) -> None:
    _sent_carry(world)
    world.song(*KEPT).userrating = 10
    world.restore()
    preview, sent = world.send()
    give = preview["lines"][-1]
    assert give["new"] == {"userrating": 10, "playcount": 2, "lastplayed": EARLIER}
    assert [item["field"] for item in give["not_reversed"]] == ["userrating"]
    assert sent["status"] == "completed"
    assert history_of(world.song(*KEPT)) == (10, 2, EARLIER)


def test_undo_of_the_give_back_restores_exactly_what_it_changed(world: World) -> None:
    _sent_carry(world)
    world.restore()
    _preview, sent = world.send()
    assert history_of(world.song(*KEPT)) == (0, 2, EARLIER)
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "undone"
    assert history_of(world.song(*KEPT)) == (8, 12, PLAYED)
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)


def test_a_carry_undone_before_the_restore_gives_nothing_back(world: World) -> None:
    sent = _sent_carry(world)
    world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    world.restore()
    assert _actions(world.engine.preview()) == ["scan"]


# ---- Undo never loses history ---------------------------------------------------------------
def test_undo_keeps_the_carried_history_while_kodi_no_longer_lists_the_removed_copy(
    world: World,
) -> None:
    sent = _sent_carry(world)
    world.library.clean()  # the removed copy's song went with a Clean; the copy is in recovery
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert undone["status"] == "partial"
    assert "its history stays on the kept copy" in undone["left_alone"][0]["reason"]
    assert history_of(world.song(*KEPT)) == (8, 12, PLAYED)


def test_a_give_back_cut_off_after_the_restored_copy_got_its_history_finishes(
    world: World,
) -> None:
    _sent_carry(world)
    world.library.clean()
    world.restore()
    preview = world.engine.preview()
    world.fake.drop_after_changes = world.fake.changes + 1  # the restored copy's, then a drop
    stopped = world.engine.send(preview["confirmation_id"])
    assert stopped["status"] == "stopped"
    world.fake.wait_closed()
    world.fake.drop_after_changes = None
    world.fake.reopen()
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)
    assert history_of(world.song(*KEPT)) == (8, 12, PLAYED)
    finished = world.engine.continue_stopped()
    assert finished["status"] == "completed"
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)  # never given twice
    assert history_of(world.song(*KEPT)) == (0, 2, EARLIER)
    world.no_violations()


def test_undo_of_a_give_back_that_put_history_on_the_restored_copy_keeps_its_last_played(
    world: World,
) -> None:
    _sent_carry(world)
    world.library.clean()
    world.restore()
    _preview, sent = world.send()
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    # The kept copy gets the carried history again; the restored copy's song gives up its
    # rating and plays, and Kodi can't clear its last played time (the Undo's own words).
    assert undone["status"] == "partial"
    assert undone["left_alone"][0]["reason"] == (
        "Rating and plays were restored; Kodi kept its newer last played time."
    )
    assert history_of(world.song(*KEPT)) == (8, 12, PLAYED)
    assert history_of(world.song(*REMOVED)) == (0, 0, PLAYED)


def test_under_kodi_rating_field_rating_the_carry_and_give_back_use_rating(
    tmp_path: Path, fake: FakeKodi
) -> None:
    world = _world(tmp_path, [fake], kodi_rating_field="rating")
    try:
        world.library.add(world.server_path(*REMOVED), rating=7.5, playcount=4, lastplayed=PLAYED)
        kept = world.library.add(world.server_path(*KEPT), playcount=1, lastplayed=EARLIER)
        world.exists.add(world.local_path(*KEPT))
        world.remove()
        preview, sent = world.send()
        assert preview["lines"][-1]["field"] == "rating"
        assert sent["status"] == "completed"
        song = world.library.songs[kept]
        assert (song.rating, song.userrating, song.playcount) == (7.5, 0, 5)
        world.restore()
        preview, sent = world.send()
        give = preview["lines"][-1]
        assert give["new"] == {"rating": 0.0, "playcount": 1, "lastplayed": EARLIER}
        assert sent["status"] == "completed"
        song = world.song(*KEPT)
        assert (song.rating, song.playcount, song.lastplayed) == (0.0, 1, EARLIER)
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


# ---- one Kodi song for two files with the same tags (the real Kodi 22.0 RC2) ---------------------
TAGS = {"album": "Second Album", "track": 4, "title": "Second Album Track 4"}


def _one_song_for_both(world: World) -> int:
    """Both copies hold the same album, track and title, and Kodi lists one song, at the removed
    copy's path; the kept copy is on disk but not listed."""

    world.library.tag(world.server_path(*REMOVED), **TAGS)
    song = world.library.add(
        world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED
    )
    world.library.tag(world.server_path(*KEPT), **TAGS)
    world.exists.add(world.local_path(*KEPT))
    return song


def test_kodi_s_one_song_moved_and_cleared_by_the_scan_gets_its_own_history_back(
    world: World,
) -> None:
    song = _one_song_for_both(world)
    world.remove()
    preview, sent = world.send()
    assert _actions(preview) == ["copy_song_scanned", "scan", "carry"]
    assert sent["status"] == "completed"
    # The scan moved Kodi's one song to the kept copy and cleared it (the real Kodi 22.0
    # RC2): it gets exactly its own history back, never a second share of plays.
    moved = world.song(*KEPT)
    assert moved is not None and moved.songid == song
    assert history_of(moved) == (8, 10, PLAYED)
    [put] = world.fake.calls("AudioLibrary.SetSongDetails")
    assert (put["userrating"], put["playcount"], put["lastplayed"]) == (8, 10, PLAYED)
    events = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])
    backup = next(event for event in events if event.event_type == "ENTRY_BACKUP")
    assert backup.details["values"] == {"userrating": 0, "playcount": 0, "lastplayed": ""}
    applied = events[-2]
    assert applied.event_type == "ENTRY_APPLIED"
    assert (applied.details["same_song"], applied.details["kodi_cleared"]) == (True, True)
    assert applied.message == (
        "Kodi moved its one song for both files here and cleared its history; BeatNeat put it back."
    )
    # Undo follows the journal: undoing the put-back would only clear the song again.
    undone = world.engine.undo(sent["follow_ups"][0]["follow_up_id"])
    assert (undone["status"], undone["undone_count"]) == ("undone", 0)
    assert history_of(world.song(*KEPT)) == (8, 10, PLAYED)
    world.no_violations()


def test_the_song_at_the_kept_path_named_by_the_daily_copy_is_never_carried_twice(
    world: World,
) -> None:
    kept = world.library.add(
        world.server_path(*KEPT), userrating=8, playcount=11, lastplayed=PLAYED
    )
    world.exists.add(world.local_path(*KEPT))
    view = world.engine.devices()[0]
    copy = world.engine.history.begin("kodi", view.scope)
    world.engine.history.add(
        copy,
        [
            HistoryRow(
                local_path=world.local_path(*REMOVED),
                server_path=world.server_path(*REMOVED),
                entry_key=str(kept),  # the same song, before Kodi moved it to the kept copy
                rating=8.0,
                plays=10,
                last_played=last_played_seconds(PLAYED),
            )
        ],
    )
    world.engine.history.finish(copy, "completed")
    world.remove()
    preview, sent = world.send()
    assert _actions(preview) == ["same_song"]
    assert "Kodi keeps one song for both files" in line_text(preview["lines"][0])[3]
    assert sent["status"] == "completed"
    assert history_of(world.library.songs[kept]) == (8, 11, PLAYED)
    assert world.fake.calls("AudioLibrary.SetSongDetails") == []


def test_a_restore_after_one_song_for_both_gives_nothing_back_and_scans_nothing(
    world: World,
) -> None:
    song = _one_song_for_both(world)
    world.remove()
    world.send()
    scans = list(world.fake.scans)
    world.restore()
    preview, sent = world.send()
    assert _actions(preview) == ["same_song_restored"]
    assert (
        "BeatNeat doesn't scan the restored copy, so the song and its history stay with "
        "the kept copy" in (line_text(preview["lines"][0])[3])
    )
    assert sent["status"] == "completed"
    assert world.fake.scans == scans  # a scan would move Kodi's one song away and clear it
    kept = world.song(*KEPT)
    assert kept is not None and kept.songid == song and history_of(kept) == (8, 10, PLAYED)
    assert len(world.fake.calls("AudioLibrary.SetSongDetails")) == 1  # the carry's only


def test_a_restore_after_a_same_song_report_scans_nothing_either(world: World) -> None:
    test_the_song_at_the_kept_path_named_by_the_daily_copy_is_never_carried_twice(world)
    scans = list(world.fake.scans)
    world.restore()
    preview, _sent = world.send()
    assert _actions(preview) == ["same_song_restored"]
    assert world.fake.scans == scans


def test_a_restored_copy_whose_tags_match_the_kept_copy_s_is_never_scanned(
    world: World,
) -> None:
    """Two Kodi songs at the carry, but the copies' tags match now (as BeatNeat reads
    them): a scan of the restored copy would move Kodi's kept song there and clear it."""

    _sent_carry(world)
    world.library.clean()  # a Clean took the removed copy's song
    world.library.tag(world.server_path(*KEPT), **TAGS)
    identity = ("second album", "1", "4", "second album track 4")
    world.tags.update({world.local_path(*KEPT): identity, world.local_path(*REMOVED): identity})
    scans = list(world.fake.scans)
    world.restore()
    world.library.tag(world.server_path(*REMOVED), **TAGS)
    preview, sent = world.send()
    assert _actions(preview) == ["same_song_restored"]
    assert sent["status"] == "completed"
    assert world.fake.scans == scans
    assert history_of(world.song(*KEPT)) == (8, 12, PLAYED)  # its history stays


def test_a_give_back_finds_kodi_moved_the_kept_song_to_the_restored_copy_and_subtracts_nothing(
    world: World,
) -> None:
    """BeatNeat can't read the copies' tags, so the restore is scanned, and Kodi moves its
    kept song there: nothing is subtracted from it (Kodi cleared it itself)."""

    _sent_carry(world)
    world.library.clean()
    world.library.tag(world.server_path(*KEPT), **TAGS)
    kept = world.song(*KEPT).songid
    world.restore()
    world.library.tag(world.server_path(*REMOVED), **TAGS)  # the restored file's own tags
    preview, sent = world.send()
    assert _actions(preview) == ["scan", "give_back"]
    assert sent["status"] == "completed"
    applied = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert applied.details["same_song"] is True
    moved = world.song(*REMOVED)
    assert moved is not None and moved.songid == kept
    assert world.song(*KEPT) is None
    assert len(world.fake.calls("AudioLibrary.SetSongDetails")) == 1  # the carry's only


def test_a_give_back_planned_after_kodi_moved_the_kept_song_is_a_plain_line(
    world: World,
) -> None:
    _sent_carry(world)
    world.library.clean()
    kept = world.song(*KEPT)
    world.restore()
    kept.file = world.server_path(*REMOVED)  # Kodi moved the kept song to the restored copy
    preview, sent = world.send()
    assert _actions(preview) == ["scan", "same_song_restored"]
    assert sent["status"] == "completed"
    assert history_of(world.song(*REMOVED)) == (8, 12, PLAYED)
    assert world.fake.calls("AudioLibrary.SetSongDetails")[-1]["playcount"] == 12  # the carry's


# ---- the real Kodi 22.0 RC2 run of d269277ec ----------------------------------------------------
def _clean(world: World) -> dict[str, Any]:
    """Kodi's Clean on request, through its own preview and follow-up (a kind of its own)."""

    from beatneat.application.kodi_library import KodiLibrary
    from beatneat.db.engine import create_session_factory

    library = KodiLibrary(
        world.engine,
        create_session_factory(world._database),  # type: ignore[attr-defined]
        lambda: UserSettings.model_validate(world.settings),
    )
    preview = library.preview_clean()
    assert preview["status"] == "ready", preview.get("reasons")
    done = library.clean(preview["confirmation_id"])
    assert done["status"] == "completed"
    return done


def test_a_restore_after_kodi_s_clean_gives_the_new_song_its_history(world: World) -> None:
    """The Clean's own follow-up, whose lines have no line number, sits between the carry and
    the restore: the give-back's preview reads past it."""

    _sent_carry(world)
    _clean(world)
    assert world.song(*REMOVED) is None
    world.restore()
    preview, sent = world.send()
    assert _actions(preview) == ["scan", "give_back"]
    assert preview["lines"][1]["old_values"] == {
        "userrating": 8,
        "playcount": 10,
        "lastplayed": PLAYED,
    }
    assert sent["status"] == "completed"
    assert history_of(world.song(*REMOVED)) == (8, 10, PLAYED)
    assert history_of(world.song(*KEPT)) == (0, 2, EARLIER)
    world.no_violations()


NESTED_REMOVED = ("Artist", "Album", "01 - Song.mp3")
NESTED_KEPT = ("Artist", "Album (copy)", "01 - Song.flac")


def test_a_folder_scan_kodi_skips_is_followed_by_one_scan_of_its_parent(world: World) -> None:
    """Kodi 22 sometimes logs "does not exist - skipping scan" for a folder that exists; a scan
    of its parent (inside the mapped folder) finds the file at once."""

    world.library.add(
        world.server_path(*NESTED_REMOVED), userrating=8, playcount=10, lastplayed=PLAYED
    )
    world.library.disk[world.server_path(*NESTED_KEPT)] = {}  # on disk, not listed
    world.fake.skip_scans = {world.server_path("Artist", "Album (copy)")}
    world.remove(NESTED_REMOVED, NESTED_KEPT)
    preview, sent = world.send()
    # T1018: the scan of the folder above is a previewed line of its own, sent only when Kodi
    # skips the folder's scan.
    assert _actions(preview) == ["copy_song_stays", "scan", "scan", "carry"]
    parent = preview["lines"][2]
    assert (parent["role"], parent["folder"]) == ("parent", world.server_path("Artist"))
    assert sent["status"] == "completed"
    assert world.fake.skipped == [world.server_path("Artist", "Album (copy)")]
    assert world.fake.scans[-1] == world.server_path("Artist")  # the parent, once
    assert history_of(world.song(*NESTED_KEPT)) == (8, 10, PLAYED)
    world.no_violations()


def test_the_parent_scan_is_never_the_whole_mapped_folder(world: World) -> None:
    world.library.add(world.server_path(*REMOVED), userrating=8, playcount=10, lastplayed=PLAYED)
    world.library.disk[world.server_path(*KEPT)] = {}
    world.fake.skip_scans = {world.server_path("A")}  # its parent is the mapped folder itself
    world.remove()
    _preview, sent = world.send()
    assert sent["status"] == "partial"  # waits on the waiting list instead
    assert SERVER_ROOT not in world.fake.scans
    assert world.engine.waiting()["change_count"] == 1


def test_the_parent_scan_is_skipped_where_another_folder_holds_a_copy_with_the_same_tags(
    world: World,
) -> None:
    """A scan of the parent also scans its other folders: a file there with another file's tags
    would take that song over in Kodi and clear its history."""

    world.library.add(
        world.server_path(*NESTED_REMOVED), userrating=8, playcount=10, lastplayed=PLAYED
    )
    world.library.disk[world.server_path(*NESTED_KEPT)] = {}
    world.fake.skip_scans = {world.server_path("Artist", "Album (copy)")}
    world.near.add(world.local_path("Artist"))
    world.remove(NESTED_REMOVED, NESTED_KEPT)
    _preview, sent = world.send()
    assert sent["status"] == "partial"
    assert world.server_path("Artist") not in world.fake.scans
    refused = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert refused.details["reason"] == "waiting"
    assert world.engine.waiting()["change_count"] == 1


def test_the_send_says_why_the_parent_is_not_scanned() -> None:
    from beatneat.application.kodi_follow_up import DUPLICATES_NEAR_MESSAGE

    assert "Run Kodi's own library update" in DUPLICATES_NEAR_MESSAGE
    assert "clear its history" in DUPLICATES_NEAR_MESSAGE


def test_mp3_cleaner_s_own_tags_tell_copies_kodi_keeps_as_one_song(tmp_path: Path) -> None:
    """The inventory reads behind the restore's and the parent scan's checks."""

    from datetime import UTC, datetime

    from sqlalchemy import text

    from beatneat.application.kodi_follow_up import (
        inventory_duplicates_near,
        inventory_tags,
    )
    from beatneat.db.engine import create_session_factory
    from beatneat.db.inventory_scope import normalize_path

    database = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(database)
    music = tmp_path / "Music"
    rows = {
        music / "Artist" / "Album" / "04.mp3": ("Second Album", 1, 4, "Track 4"),
        music / "Artist" / "Album (copy)" / "04.flac": ("second album", None, 4, "TRACK 4"),
        music / "Artist" / "Live" / "01.mp3": ("Live", 1, 1, "Opening"),
        music / "Other" / "01.mp3": ("Elsewhere", 1, 1, "Opening"),
    }
    try:
        with database.begin() as connection:
            for path, (album, disc, track, title) in rows.items():
                connection.execute(
                    text(
                        "INSERT INTO inventory_records (path, normalized_path, filename, "
                        "size_bytes, modified_time_ns, status, discovered_at, artwork_count, "
                        "album, disc_number, track_number, title) VALUES (:path, :key, :file, 10, "
                        "1, 'ok', :at, 0, :album, :disc, :track, :title)"
                    ),
                    {
                        "path": str(path),
                        "key": normalize_path(path),
                        "file": path.name,
                        "at": datetime.now(UTC),
                        "album": album,
                        "disc": disc,
                        "track": track,
                        "title": title,
                    },
                )
        mp3 = inventory_tags(factory, str(music / "Artist" / "Album" / "04.mp3"))
        flac = inventory_tags(factory, str(music / "Artist" / "Album (copy)" / "04.flac"))
        assert mp3 == flac == ("second album", "1", "4", "track 4")
        assert inventory_tags(factory, str(music / "gone.mp3")) is None
        artist = str(music / "Artist")
        # Album (copy)'s parent holds Album, whose 04.mp3 shares the copy's tags.
        assert inventory_duplicates_near(factory, artist, str(music / "Artist" / "Album (copy)"))
        # Other and Live hold no file whose album, disc, track and title another file shares.
        assert not inventory_duplicates_near(factory, str(music / "Other"), str(music / "Nothing"))
        assert not inventory_duplicates_near(
            factory, str(music / "Artist" / "Live"), str(music / "x")
        )
    finally:
        database.dispose()
