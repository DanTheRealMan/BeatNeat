"""Kodi keeps up with moves: waiting, exact preview, scans, the carry, Continue and Undo (0.8.63).

Every test runs against the fake Kodi JSON-RPC server (``tests/fake_kodi.py``) on 127.0.0.1 and a
synthetic database. The fake behaves as Kodi's scanner does: a scanned folder's songs come back
with new song ids and a moved file is a new song with no history. It fails, and records, any
call outside the documented set, a tag field, a scan while Kodi scans and a Clean while it
scans, so each test ends by checking it recorded none.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from tests.fake_kodi import FakeKodi, FakeLibrary, history_of, wrap_music

from beatneat.application.jriver_follow_up import FollowUpRefused
from beatneat.application.kodi_follow_up import (
    KodiFollowUp,
    ScanTiming,
    carry_history,
    kodi_rating,
    stars_label,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_server_follow_up import HistoryRow
from beatneat.domain.listener_history import points_to_stars, stars_to_points
from beatneat.providers.media_server_http import MediaServerRequestError

pytestmark = pytest.mark.allow_loopback
SERVER_ROOT = "smb://nas/Music"
PLAYED = "2026-10-01 20:15:00"
FAST = ScanTiming(idle=3.0, start=0.2, finish=3.0, appear=0.5, poll=0.02)


class Password:
    def resolve(self, _reference: str) -> str:
        return "test-password"


@dataclass
class World:
    fakes: list[FakeKodi]
    engine: KodiFollowUp
    local: Path
    settings: dict[str, Any]
    folders: set[str] = field(default_factory=set)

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

    def move(
        self, old: tuple[str, ...], new: tuple[str, ...], receipt: str = "a" * 32
    ) -> dict[str, Any]:
        """BeatNeat moved a file: the fake's disk follows, Kodi's song still names it."""

        self.library.move_on_disk(self.server_path(*old), self.server_path(*new))
        before, after = self.local_path(*old), self.local_path(*new)
        self.folders.add(str(Path(after).parent))
        return self.engine.queue(
            {receipt: ([(before, "deleted"), (after, "created")], [(before, after)], False)}
        )

    def no_violations(self) -> None:
        for fake in self.fakes:
            assert fake.violations == []


def _device(fake: FakeKodi, local: Path, name: str = "") -> dict[str, Any]:
    return {
        "enabled": True,
        "name": name,
        "url": fake.url,
        "username": "kodi",
        "mappings": [{"local_root": str(local), "server_root": SERVER_ROOT}],
    }


def _world(tmp_path: Path, fakes: list[FakeKodi], **settings: Any) -> World:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    local = tmp_path / "Music"
    names = ["Living room", "Bedroom", "Kitchen"] if len(fakes) > 1 else [""]
    values: dict[str, Any] = {
        "media_server_kodi": [_device(fake, local, names[i]) for i, fake in enumerate(fakes)],
        **settings,
    }
    folders: set[str] = set()
    follow_up = KodiFollowUp(
        factory,
        lambda: UserSettings.model_validate(values),
        credentials=Password(),
        pace=lambda _per_second: None,
        folder_exists=lambda path: path in folders,
        timing=FAST,
    )
    world = World(fakes, follow_up, local, values, folders)
    world._database = engine  # type: ignore[attr-defined]
    return world


@pytest.fixture
def fake() -> Iterator[FakeKodi]:
    server = FakeKodi().start()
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


def _events(world: World, follow_up: str) -> list[str]:
    return [event.event_type for event in world.engine.journal.events(follow_up)]


def test_a_moved_file_keeps_its_history_through_scans_and_a_carry(world: World) -> None:
    old = world.library.add(
        world.server_path("A", "01 - Song.mp3"), userrating=8, playcount=37, lastplayed=PLAYED
    )
    world.folders.add(world.local_path("A"))
    queued = world.move(("A", "01 - Song.mp3"), ("B", "01 - Song.mp3"))
    assert queued["status"] == "waiting"
    assert world.fake.requests == []  # waiting needs no request to Kodi
    assert world.engine.waiting()["headline"] == "Kodi: 1 change waiting"

    preview = world.engine.preview()
    actions = [(line["action"], line.get("role")) for line in preview["lines"]]
    assert actions == [("scan", "new"), ("scan", "old"), ("carry", None)]
    carry = preview["lines"][2]
    # The old song's history is journaled in the preview, before any scan can drop it.
    assert carry["source"] == {"rating": 8, "plays": 37, "last_played": PLAYED}
    assert carry["now"] is None and carry["new"] == carry["source"]
    assert preview["headline"] == (
        "Kodi: give 1 renamed song their ratings and plays; scan 2 folders."
    )
    assert world.fake.calls("AudioLibrary.Scan") == []  # the preview changed nothing

    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed", sent
    assert [call["directory"] for call in world.fake.calls("AudioLibrary.Scan")] == [
        world.server_path("B"),
        world.server_path("A"),
    ]
    assert world.library.by_file(world.server_path("A", "01 - Song.mp3")) is None
    moved = world.library.by_file(world.server_path("B", "01 - Song.mp3"))
    assert moved is not None and moved.songid != old
    assert history_of(moved) == (8, 37, PLAYED)
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert _events(world, follow_up) == [
        "STARTED",
        "PREVIEWED",
        "ENTRY_APPLIED",
        "ENTRY_APPLIED",
        "ENTRY_BACKUP",
        "ENTRY_APPLIED",
        "COMPLETED",
    ]
    # Only the four history fields were ever set.
    for call in world.fake.calls("AudioLibrary.SetSongDetails"):
        assert set(call) <= {"songid", "userrating", "playcount", "lastplayed"}

    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone" and undone["undone_count"] == 1
    assert history_of(world.library.by_file(world.server_path("B", "01 - Song.mp3"))) == (0, 0, "")
    world.no_violations()


def test_a_rename_in_one_folder_scans_it_once_and_still_carries(world: World) -> None:
    world.library.add(world.server_path("A", "01 - Song.mp3"), userrating=6, playcount=4)
    world.move(("A", "01 - Song.mp3"), ("A", "01 - Song (Remastered).mp3"))
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["scan", "carry"]
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    renamed = world.library.by_file(world.server_path("A", "01 - Song (Remastered).mp3"))
    assert history_of(renamed) == (6, 4, "")
    assert len(world.fake.calls("AudioLibrary.Scan")) == 1
    world.no_violations()


def test_the_new_songs_own_rating_from_its_tags_wins_and_plays_are_added(world: World) -> None:
    world.library.add(
        world.server_path("A", "01.mp3"), userrating=4, playcount=10, lastplayed=PLAYED
    )
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    world.library.disk[world.server_path("A", "02.mp3")] = {"userrating": 9}
    preview = world.engine.preview()
    world.engine.send(preview["confirmation_id"])
    assert history_of(world.library.by_file(world.server_path("A", "02.mp3"))) == (9, 10, PLAYED)
    world.no_violations()


def test_an_old_song_already_gone_takes_its_history_from_the_copy(world: World) -> None:
    # Kodi's own scan at start-up dropped the old song before BeatNeat reached it.
    view = world.engine.devices()[0]
    copy = world.engine.history.begin("kodi", view.scope)
    world.engine.history.add(
        copy,
        [
            HistoryRow(
                local_path=world.local_path("A", "01.mp3"),
                server_path=world.server_path("A", "01.mp3"),
                entry_key="5",
                rating=7.0,
                plays=12,
                last_played=None,
            )
        ],
    )
    world.engine.history.finish(copy, "completed")
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    carry = next(line for line in preview["lines"] if line["action"] == "carry")
    assert carry["origin"] == "copy"
    assert carry["source"] == {"rating": 7, "plays": 12, "last_played": ""}
    world.engine.send(preview["confirmation_id"])
    assert history_of(world.library.by_file(world.server_path("B", "01.mp3"))) == (7, 12, "")
    world.no_violations()


def test_a_song_gone_after_the_preview_still_gets_the_journaled_history(world: World) -> None:
    old = world.library.add(world.server_path("A", "01.mp3"), userrating=10, playcount=3)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    del world.library.songs[old]  # someone ran Kodi's Clean in between
    world.library._index = world.library._ordered = None
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    assert history_of(world.library.by_file(world.server_path("B", "01.mp3"))) == (10, 3, "")
    world.no_violations()


def test_a_history_changed_since_the_preview_sends_nothing(world: World) -> None:
    old = world.library.add(world.server_path("A", "01.mp3"), userrating=8, playcount=37)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    world.library.songs[old].playcount = 38  # played once more in Kodi
    refused = world.engine.send(preview["confirmation_id"])
    assert refused["status"] == "refused"
    assert "changed since the preview" in refused["message"]
    assert world.fake.calls("AudioLibrary.Scan") == []
    # A fresh preview carries the new count.
    again = world.engine.preview()
    assert world.engine.send(again["confirmation_id"])["status"] == "completed"
    assert history_of(world.library.by_file(world.server_path("B", "01.mp3")))[1] == 38
    world.no_violations()


def test_a_scan_waits_while_kodi_scans_and_never_interrupts_it(world: World) -> None:
    import time

    world.library.add(world.server_path("A", "01.mp3"), playcount=2)
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    preview = world.engine.preview()
    world.fake.scanning_until = time.monotonic() + 0.3  # Kodi's own scan is running
    world.fake.scan_seconds = 0.1
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    world.no_violations()


def test_kodi_busy_too_long_stops_the_batch_and_continue_finishes(world: World) -> None:
    import time

    world.library.add(world.server_path("A", "01.mp3"), playcount=2)
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    preview = world.engine.preview()
    world.fake.scanning_until = time.monotonic() + 60
    stopped = world.engine.send(preview["confirmation_id"])
    assert stopped["status"] == "stopped"
    follow_up = stopped["follow_ups"][0]["follow_up_id"]
    assert world.engine.journal.events(follow_up)[-1].details["reason"] == "busy"
    assert world.engine.waiting()["items"][0]["state"] == "stopped"
    world.fake.scanning_until = 0.0
    assert world.engine.continue_stopped()["status"] == "completed"
    assert history_of(world.library.by_file(world.server_path("A", "02.mp3")))[1] == 2
    world.no_violations()


def test_a_pause_keeps_progress_and_continue_picks_up_at_the_next_line(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), playcount=5)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    asked = iter([False, True])
    paused = world.engine.send(preview["confirmation_id"], is_cancelled=lambda: next(asked, True))
    assert paused["status"] == "stopped" and paused["done_count"] == 1
    finished = world.engine.continue_stopped()
    assert finished["status"] == "completed"
    # The finished scan of B was not sent again.
    scans = [call["directory"] for call in world.fake.calls("AudioLibrary.Scan")]
    assert scans.count(world.server_path("B")) == 1
    world.no_violations()


def test_kodi_closed_keeps_the_changes_waiting(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), playcount=5)
    world.fake.close()
    assert world.move(("A", "01.mp3"), ("B", "01.mp3"))["status"] == "waiting"
    with pytest.raises(MediaServerRequestError):
        world.engine.preview()
    assert world.engine.waiting()["change_count"] == 1
    world.fake.reopen()  # Kodi started again on the same port
    preview = world.engine.preview()
    assert world.engine.send(preview["confirmation_id"])["status"] == "completed"
    assert world.engine.waiting()["change_count"] == 0
    assert history_of(world.library.by_file(world.server_path("B", "01.mp3")))[1] == 5
    world.no_violations()


def test_a_dropped_connection_mid_batch_stops_and_continue_never_resends_blindly(
    world: World,
) -> None:
    for index in range(3):
        world.library.add(world.server_path("A", f"0{index}.mp3"), playcount=index + 1)
    receipts = {}
    for index in range(3):
        old, new = ("A", f"0{index}.mp3"), ("B", f"0{index}.mp3")
        world.library.move_on_disk(world.server_path(*old), world.server_path(*new))
        before, after = world.local_path(*old), world.local_path(*new)
        receipts[f"{index:x}" * 32] = (
            [(before, "deleted"), (after, "created")],
            [(before, after)],
            False,
        )
    world.engine.queue(receipts)
    preview = world.engine.preview()
    world.fake.drop_after_changes = 1
    stopped = world.engine.send(preview["confirmation_id"])
    assert stopped["status"] == "stopped"
    world.fake.wait_closed()
    port = world.fake.port
    world.fake.drop_after_changes = None
    world.fake.reopen()
    assert world.fake.port == port
    finished = world.engine.continue_stopped()
    assert finished["status"] == "completed"
    plays = sorted(
        history_of(world.library.by_file(world.server_path("B", f"0{i}.mp3")))[1] for i in range(3)
    )
    assert plays == [1, 2, 3]
    world.no_violations()


def test_the_cover_refresh_previews_what_is_removed_and_needs_no_backup(world: World) -> None:
    path = world.server_path("A", "01.mp3")
    world.library.add(path, playcount=1)
    cached = world.fake.cache(wrap_music(path), "a/abc123.jpg")
    other = world.fake.cache(wrap_music(world.server_path("B", "09.mp3")))
    world.engine.queue({"b" * 32: ([(world.local_path("A", "01.mp3"), "modified")], [], True)})
    preview = world.engine.preview()
    covers = [line for line in preview["lines"] if line["action"] == "cover"]
    assert covers == [
        {
            "action": "cover",
            "file": world.local_path("A", "01.mp3"),
            "url": wrap_music(path),
            "textures": [{"textureid": cached, "cachedurl": "a/abc123.jpg"}],
            "n": covers[0]["n"],
            "follow_up_id": covers[0]["follow_up_id"],
            "device": "",
        }
    ]
    assert world.fake.calls("Textures.RemoveTexture") == []
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed"
    assert world.fake.calls("Textures.RemoveTexture") == [{"textureid": cached}]
    assert other in world.fake.textures and cached not in world.fake.textures
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    assert "ENTRY_BACKUP" not in _events(world, follow_up)
    assert world.engine.undo(follow_up)["undone_count"] == 0
    world.no_violations()


def test_a_tag_only_write_scans_without_a_cover_refresh(world: World) -> None:
    path = world.server_path("A", "01.mp3")
    world.library.add(path, userrating=5, playcount=9)
    world.fake.cache(wrap_music(path))
    world.engine.queue({"c" * 32: ([(world.local_path("A", "01.mp3"), "modified")], [], False)})
    preview = world.engine.preview()
    assert [line["action"] for line in preview["lines"]] == ["scan"]
    world.engine.send(preview["confirmation_id"])
    # The unchanged full path keeps its history through Kodi's rescan.
    assert history_of(world.library.by_file(path)) == (5, 9, "")
    world.no_violations()


def test_an_untested_kodi_version_keeps_its_changes_waiting(tmp_path: Path) -> None:
    fake = FakeKodi(interface=(14, 0, 0), version=(23, 0)).start()
    world = _world(tmp_path, [fake])
    try:
        world.library.add(world.server_path("A", "01.mp3"), playcount=5)
        world.move(("A", "01.mp3"), ("B", "01.mp3"))
        preview = world.engine.preview()
        assert preview["versions"]["Kodi"]["state"] == "untested"
        assert preview["sends"] is False
        waited = world.engine.send(preview["confirmation_id"])
        assert (waited["status"], waited["reason"]) == ("waiting", "version_not_tested")
        assert fake.calls("AudioLibrary.Scan") == []
    finally:
        fake.close()
        world._database.dispose()  # type: ignore[attr-defined]


def test_devices_sharing_one_library_are_written_through_the_first_only(tmp_path: Path) -> None:
    shared = FakeLibrary()
    first, second = FakeKodi(library=shared).start(), FakeKodi(library=shared).start()
    world = _world(tmp_path, [first, second])
    try:
        path = world.server_path("A", "01.mp3")
        shared.add(path, userrating=8, playcount=37)
        second.cache(wrap_music(world.server_path("B", "01.mp3")))
        queued = world.move(("A", "01.mp3"), ("B", "01.mp3"))
        assert len(queued["follow_up_ids"]) == 2  # waiting for each device
        preview = world.engine.preview()
        by_device: dict[str, list[str]] = {}
        for line in preview["lines"]:
            by_device.setdefault(line["device"], []).append(line.get("reason") or line["action"])
        # The old folder is gone, so its stale song stays for a Clean on request.
        assert by_device["Living room"] == ["old_song_stays", "scan", "carry"]
        assert by_device["Bedroom"] == ["shared"]
        shared_line = next(line for line in preview["lines"] if line["device"] == "Bedroom")
        assert shared_line["through"] == "Living room"
        sent = world.engine.send(preview["confirmation_id"])
        assert sent["status"] == "completed"
        # One scan and one history change, through the first device: the plays are not doubled.
        assert len(first.calls("AudioLibrary.Scan")) == 1
        assert second.calls("AudioLibrary.Scan") == []
        assert len(first.calls("AudioLibrary.SetSongDetails")) == 1
        assert second.calls("AudioLibrary.SetSongDetails") == []
        assert history_of(shared.by_file(world.server_path("B", "01.mp3"))) == (8, 37, "")
        assert first.violations == second.violations == []
    finally:
        first.close()
        second.close()
        world._database.dispose()  # type: ignore[attr-defined]


def test_a_second_device_waits_while_the_first_does_not_answer(tmp_path: Path) -> None:
    shared = FakeLibrary()
    first, second = FakeKodi(library=shared).start(), FakeKodi(library=shared).start()
    world = _world(tmp_path, [first, second])
    try:
        shared.add(world.server_path("A", "01.mp3"), playcount=3)
        world.move(("A", "01.mp3"), ("B", "01.mp3"))
        first.close()
        preview = world.engine.preview()
        assert preview["waiting_devices"] == [
            {"device": "Living room", "reason": "not_answering"},
            {"device": "Bedroom", "reason": "not_answering"},
        ]
        assert preview["confirmation_id"] is None
        assert second.calls("AudioLibrary.Scan") == []
    finally:
        second.close()
        world._database.dispose()  # type: ignore[attr-defined]


def test_separate_libraries_are_each_written(tmp_path: Path) -> None:
    first, second = FakeKodi().start(), FakeKodi().start()
    world = _world(tmp_path, [first, second])
    try:
        first.library.add(world.server_path("A", "01.mp3"), playcount=3)
        second.library.add(world.server_path("A", "01.mp3"), playcount=4)
        second.library.add(world.server_path("A", "09.mp3"))  # a different library
        for fake in (first, second):
            fake.library.move_on_disk(
                world.server_path("A", "01.mp3"), world.server_path("B", "01.mp3")
            )
        before, after = world.local_path("A", "01.mp3"), world.local_path("B", "01.mp3")
        world.engine.queue(
            {"d" * 32: ([(before, "deleted"), (after, "created")], [(before, after)], False)}
        )
        preview = world.engine.preview()
        assert not any(line.get("reason") == "shared" for line in preview["lines"])
        world.engine.send(preview["confirmation_id"])
        assert history_of(first.library.by_file(world.server_path("B", "01.mp3")))[1] == 3
        assert history_of(second.library.by_file(world.server_path("B", "01.mp3")))[1] == 4
    finally:
        first.close()
        second.close()
        world._database.dispose()  # type: ignore[attr-defined]


def test_undo_leaves_a_song_changed_in_kodi_since_alone(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), userrating=8, playcount=37)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    sent = world.engine.send(preview["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    song = world.library.by_file(world.server_path("B", "01.mp3"))
    assert song is not None
    song.playcount = 40  # played since in Kodi
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "partial"
    assert "changed in Kodi since" in undone["left_alone"][0]["reason"]
    assert song.playcount == 40
    with pytest.raises(FollowUpRefused):
        world.engine.undo(follow_up)  # already undone
    world.no_violations()


def test_the_carry_can_be_off_and_moved_files_are_only_scanned(
    tmp_path: Path, fake: FakeKodi
) -> None:
    world = _world(tmp_path, [fake], kodi_carry_history="off", kodi_scan_old_folders=False)
    try:
        world.library.add(world.server_path("A", "01.mp3"), userrating=8, playcount=37)
        world.folders.add(world.local_path("A"))
        world.move(("A", "01.mp3"), ("B", "01.mp3"))
        preview = world.engine.preview()
        reasons = [line.get("reason") or line["action"] for line in preview["lines"]]
        assert reasons == ["old_song_stays", "carry_off", "scan"]
        world.engine.send(preview["confirmation_id"])
        assert fake.calls("AudioLibrary.SetSongDetails") == []
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_ratings_round_to_whole_stars_and_kodi_keeps_its_own_points() -> None:
    # One star is two points; an odd Kodi value rounds to the nearest star, a half up.
    assert [points_to_stars(points) for points in (1, 2, 3, 7, 9, 10)] == [1, 1, 2, 4, 5, 5]
    assert stars_label(7) == "7 (4 stars)" and stars_label(1) == "1 (1 star)"
    assert stars_label(None) == "no rating"
    # Kodi to Kodi keeps the exact points; a JRiver star becomes two points.
    assert kodi_rating(7.0, "userrating") == 7
    assert kodi_rating(stars_to_points(4), "userrating") == 8
    assert kodi_rating(7.5, "userrating") == 8  # a scraped half point rounds up
    assert kodi_rating(7.5, "rating") == 7.5
    # Under "prefer kept" the kept song's own rating wins; plays are added.
    kept = {"rating": 3, "plays": 2, "last_played": ""}
    source = {"rating": 9, "plays": 5, "last_played": PLAYED}
    assert carry_history(kept, source, "userrating") == {
        "rating": 3,
        "plays": 7,
        "last_played": PLAYED,
    }
    assert (
        carry_history({"rating": None, "plays": 0, "last_played": ""}, source, "userrating")[
            "rating"
        ]
        == 9
    )


def test_ratings_can_go_to_kodis_rating_field(tmp_path: Path, fake: FakeKodi) -> None:
    world = _world(tmp_path, [fake], kodi_rating_field="rating")
    try:
        world.library.add(world.server_path("A", "01.mp3"), rating=6.5, userrating=2)
        world.move(("A", "01.mp3"), ("A", "02.mp3"))
        preview = world.engine.preview()
        world.engine.send(preview["confirmation_id"])
        song = world.library.by_file(world.server_path("A", "02.mp3"))
        assert song is not None and song.rating == 6.5 and song.userrating == 0
        for call in fake.calls("AudioLibrary.SetSongDetails"):
            assert "userrating" not in call
    finally:
        world._database.dispose()  # type: ignore[attr-defined]


def test_a_batch_cut_off_mid_send_is_offered_for_continue(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), userrating=4, playcount=6)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    follow_up = preview["follow_up_ids"][0]
    # The process ended (a power cut) right after the first scan, before any STOPPED event.
    world.fake.library.scan_folder(world.server_path("B"))
    scope = world.engine.devices()[0].scope
    world.engine.journal.append(follow_up, scope, "ENTRY_APPLIED", "Scanned.", {"n": 0})
    assert world.engine.waiting()["items"][0]["state"] == "stopped"
    assert world.engine.preview()["stopped_follow_up_ids"] == [follow_up]
    assert world.engine.continue_stopped()["status"] == "completed"
    assert history_of(world.library.by_file(world.server_path("B", "01.mp3"))) == (4, 6, "")
    world.no_violations()


@pytest.mark.parametrize("head", ["ENTRY_BACKUP", "ENTRY_APPLIED"])
@pytest.mark.parametrize("cancel", [False, True])
def test_a_cut_off_carry_stays_undoable(
    world: World, monkeypatch: pytest.MonkeyPatch, head: str, cancel: bool
) -> None:
    world.library.add(world.server_path("A", "01.mp3"), userrating=4, playcount=6)
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    preview = world.engine.preview()
    follow_up = preview["follow_up_ids"][0]
    carry = next(line["n"] for line in preview["lines"] if line["action"] == "carry")
    append = world.engine.journal.append

    def interrupt(*args: Any, **kwargs: Any) -> Any:
        if args[2] != "ENTRY_APPLIED" or args[4].get("n") != carry:
            return append(*args, **kwargs)
        if head == "ENTRY_APPLIED":
            append(*args, **kwargs)
        raise RuntimeError("simulated exit")

    with monkeypatch.context() as disruption:
        disruption.setattr(world.engine.journal, "append", interrupt)
        with pytest.raises(RuntimeError, match="simulated exit"):
            world.engine.send(preview["confirmation_id"])

    path = world.server_path("A", "02.mp3")
    assert history_of(world.library.by_file(path)) == (4, 6, "")
    assert _events(world, follow_up)[-1] == head
    assert world.engine.waiting()["items"][0]["follow_up_id"] == follow_up
    if cancel:
        world.engine.cancel(follow_up)
        assert world.engine.waiting()["items"] == []
        assert world.engine.continue_stopped()["status"] == "no_changes"
    result = world.engine.undo(follow_up)
    assert result["undone_count"] == 1
    assert history_of(world.library.by_file(path)) == (0, 0, "")
    assert _events(world, follow_up).count("ENTRY_BACKUP") == 1
    assert "STOPPED" in _events(world, follow_up)
    assert _events(world, follow_up)[-1] == "UNDONE"
    assert len(world.fake.calls("AudioLibrary.SetSongDetails")) == 2
    world.no_violations()


def test_automatic_updates_wait_for_a_verified_build(world: World) -> None:
    world.settings["kodi_update_mode"] = "with_apply"
    world.library.add(world.server_path("A", "01.mp3"), userrating=6, playcount=4)
    world.move(("A", "01.mp3"), ("A", "02.mp3"))

    assert world.engine.send_waiting_automatically()["status"] == "on_request"
    assert not world.fake.calls("AudioLibrary.Scan")
    assert not world.fake.calls("AudioLibrary.SetSongDetails")
    assert world.engine.waiting()["change_count"] == 1


def test_a_change_cut_off_after_its_backup_is_never_added_twice(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), userrating=8, playcount=37)
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    preview = world.engine.preview()
    follow_up = preview["follow_up_ids"][0]
    scope = world.engine.devices()[0].scope
    # The scan ran, the backup was journaled and the change reached Kodi, but its answer was
    # lost: the batch stopped as "not answering" before the line was marked done.
    world.library.scan_folder(world.server_path("A"))
    new = world.library.by_file(world.server_path("A", "02.mp3"))
    assert new is not None
    world.engine.journal.append(follow_up, scope, "ENTRY_APPLIED", "Scanned.", {"n": 0})
    world.engine.journal.append(
        follow_up,
        scope,
        "ENTRY_BACKUP",
        "Read just before the change.",
        {
            "n": 1,
            "songid": new.songid,
            "file": new.file,
            "values": {"userrating": 0, "playcount": 0, "lastplayed": ""},
        },
    )
    new.userrating, new.playcount = 8, 37
    world.engine.journal.append(
        follow_up, scope, "STOPPED", "Kodi stopped answering.", {"at": 1, "reason": "unreachable"}
    )
    finished = world.engine.continue_stopped()
    assert finished["status"] == "completed"
    assert history_of(world.library.by_file(world.server_path("A", "02.mp3"))) == (8, 37, "")
    assert world.fake.calls("AudioLibrary.SetSongDetails") == []  # nothing was sent again
    world.no_violations()


def test_a_cut_off_change_that_never_reached_kodi_is_sent_once(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), userrating=8, playcount=37)
    world.move(("A", "01.mp3"), ("A", "02.mp3"))
    preview = world.engine.preview()
    follow_up = preview["follow_up_ids"][0]
    scope = world.engine.devices()[0].scope
    world.library.scan_folder(world.server_path("A"))
    new = world.library.by_file(world.server_path("A", "02.mp3"))
    assert new is not None
    world.engine.journal.append(follow_up, scope, "ENTRY_APPLIED", "Scanned.", {"n": 0})
    world.engine.journal.append(
        follow_up,
        scope,
        "ENTRY_BACKUP",
        "Read just before the change.",
        {
            "n": 1,
            "songid": new.songid,
            "file": new.file,
            "values": {"userrating": 0, "playcount": 0, "lastplayed": ""},
        },
    )
    assert world.engine.continue_stopped()["status"] == "completed"
    assert history_of(world.library.by_file(world.server_path("A", "02.mp3"))) == (8, 37, "")
    assert len(world.fake.calls("AudioLibrary.SetSongDetails")) == 1
    world.no_violations()


def test_a_song_listed_before_the_preview_is_found_by_its_file_after_its_rescan(
    world: World,
) -> None:
    # Kodi already listed the new file before the preview; the scan gives it a new id.
    world.library.add(world.server_path("A", "01.mp3"), userrating=6, playcount=4)
    world.library.move_on_disk(world.server_path("A", "01.mp3"), world.server_path("B", "01.mp3"))
    world.library.scan_folder(world.server_path("B"))
    listed = world.library.by_file(world.server_path("B", "01.mp3"))
    assert listed is not None
    before, after = world.local_path("A", "01.mp3"), world.local_path("B", "01.mp3")
    world.engine.queue(
        {"e" * 32: ([(before, "deleted"), (after, "created")], [(before, after)], False)}
    )
    preview = world.engine.preview()
    carry = next(line for line in preview["lines"] if line["action"] == "carry")
    assert carry["songid"] == listed.songid and carry["now"] == {
        "rating": None,
        "plays": 0,
        "last_played": "",
    }
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed", sent
    moved = world.library.by_file(world.server_path("B", "01.mp3"))
    assert moved is not None and moved.songid != listed.songid
    assert history_of(moved) == (6, 4, "")
    world.no_violations()


def test_undo_finds_the_song_by_its_file_never_by_an_old_id(world: World) -> None:
    world.library.add(world.server_path("A", "01.mp3"), userrating=8, playcount=37)
    world.move(("A", "01.mp3"), ("B", "01.mp3"))
    preview = world.engine.preview()
    sent = world.engine.send(preview["confirmation_id"])
    follow_up = sent["follow_ups"][0]["follow_up_id"]
    carried = world.library.by_file(world.server_path("B", "01.mp3"))
    assert carried is not None
    old_id = carried.songid
    # A later rescan of B gives the song a new id; another file takes the old id.
    world.library.scan_folder(world.server_path("B"))
    other = world.library.songs.setdefault(
        old_id, type(carried)(old_id, world.server_path("C", "other.mp3"), 8, 0.0, 37, "")
    )
    undone = world.engine.undo(follow_up)
    assert undone["status"] == "undone"
    assert history_of(world.library.by_file(world.server_path("B", "01.mp3"))) == (0, 0, "")
    assert (other.userrating, other.playcount) == (8, 37)  # the other file was left alone
    world.no_violations()


def test_a_moved_file_kodi_s_scan_keeps_as_the_same_song_gets_no_second_carry(world: World) -> None:
    """0.8.64 (the real Kodi 22.0 RC2): Kodi keeps one song for two files with the same tags, so
    the scan of a moved file's new folder moves the song itself there, and clears its history.
    The carry compares song ids and puts back exactly its own history, never a second share."""

    old_path = world.server_path("A", "01 - Song.mp3")
    world.library.tag(old_path, album="Album", track=1, title="Song")
    old = world.library.add(old_path, userrating=8, playcount=37, lastplayed=PLAYED)
    world.folders.add(world.local_path("A"))
    world.move(("A", "01 - Song.mp3"), ("B", "01 - Song.mp3"))
    preview = world.engine.preview()
    sent = world.engine.send(preview["confirmation_id"])
    assert sent["status"] == "completed", sent
    moved = world.library.by_file(world.server_path("B", "01 - Song.mp3"))
    assert moved is not None and moved.songid == old
    assert history_of(moved) == (8, 37, PLAYED)  # its own history, not 74 plays
    [put] = world.fake.calls("AudioLibrary.SetSongDetails")
    assert put["playcount"] == 37
    applied = world.engine.journal.events(sent["follow_ups"][0]["follow_up_id"])[-2]
    assert applied.details["kodi_cleared"] is True
    world.no_violations()
