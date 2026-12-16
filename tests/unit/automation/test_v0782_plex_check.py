"""0.7.82 part B (roadmap 27): the built-in Plex check against a fake Plex server.

A separate verification script started from the selection's rating key and chased the new item a
rename made Plex add through a title search (217 of 248 tracks of one group), failed on multi-part
items and flagged correct Various Artists originals as "still under VA". ``plex.check`` finds each
file by its exact path (following the Library's path history for a former path), reports the new
key, reads multi-part items part by part, classifies misfiled artists and album splits, and
``plex.check.folder`` diagnoses a folder Plex never adds back (the "Home On The Range" case).
Synthetic MP3 files, a temporary database and a transport-level fake Plex only.
"""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TIT2, TPE1, TPE2, TRCK
from sqlalchemy import select
from tests.unit.automation.plex_fakes import FakePlex

from beatneat.application.plex_integration import PlexClient, PlexPathMapper
from beatneat.application.release_policy import VA_ORIGINAL_MARKER
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path

QUOTE = chr(0x2019)


def _mp3(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str | None = None,
    date: str = "1999",
    number: int = 1,
    marker: bytes = b"AAAA",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    tags.add(TALB(encoding=3, text=[album]))
    tags.add(TPE2(encoding=3, text=[album_artist or artist]))
    tags.add(TDRC(encoding=3, text=[date]))
    tags.add(TRCK(encoding=3, text=[str(number)]))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=120, kbps=128))
    audio[200 : 200 + len(marker)] = marker
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


class _World:
    def __init__(self, service: AutomationService, music: Path, plex: FakePlex) -> None:
        self.service = service
        self.music = music
        self.plex = plex

    def plex_path(self, path: Path) -> str:
        return "/music/" + path.relative_to(self.music).as_posix()

    def scan(self) -> None:
        self.service.scan(roots=[self.music])

    def check(self, paths: list[Path], **arguments: Any) -> dict[str, Any]:
        return self.service.invoke(
            "plex.check",
            {"paths": [str(path) for path in paths], "verify_artwork": False, **arguments},
        )

    def mark_va_original(self, path: Path) -> None:
        with self.service.session_factory.begin() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(path)
                )
            )
            assert record is not None
            session.add(
                IdentificationCandidateModel(
                    id=str(uuid.uuid4()),
                    inventory_record_id=record.id,
                    provider="musicbrainz-deep-research",
                    title="t",
                    artist="a",
                    confidence_score=0.99,
                    rank=1,
                    status="applied",
                    query_summary=f"synthetic; {VA_ORIGINAL_MARKER}",
                    retrieved_at=datetime.now(UTC),
                )
            )

    def rename(self, old: Path, new: Path) -> None:
        """Move a file and its inventory record as a Full Auto rename does (path history)."""

        new.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(old, new)
        with self.service.session_factory.begin() as session:
            record = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(old)
                )
            )
            assert record is not None
            record_path_left(
                session, inventory_record_id=record.id, path=str(old), reason="filename_rename"
            )
            record.path = str(new)
            record.normalized_path = normalize_path(new)
            record.filename = new.name


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
            "plex_check_resync_pause_seconds": 0,
        }
    )
    service.add_root(music)
    plex = FakePlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    mapper = PlexPathMapper(str(music), "/music")
    monkeypatch.setattr(
        service,
        "_configured_plex",
        lambda **_kwargs: (service._settings(), client, mapper),
    )
    try:
        yield _World(service, music, plex)
    finally:
        service.close()


def _item(result: dict[str, Any], path: Path) -> dict[str, Any]:
    return next(
        item
        for item in result["items"]
        if item["requested_path"] == str(path) or item.get("path") == str(path)
    )


# -- found by exact path ---------------------------------------------------------------------


def test_a_renamed_file_is_found_by_its_new_path_and_reported_rekeyed(world: _World) -> None:
    old = _mp3(
        world.music / "Unfiled" / "spoon - evah.mp3",
        title=f"Don{QUOTE}t You Evah",
        artist="Spoon",
        album="Kill the Moonlight",
        date="2002",
    )
    world.scan()
    new = (
        world.music
        / "Main Library"
        / "Spoon"
        / "Kill the Moonlight"
        / f"Spoon - Don{QUOTE}t You Evah.mp3"
    )
    world.rename(old, new)
    plex = world.plex
    plex.artist("10", "Spoon")
    plex.album("20", "Kill the Moonlight", "10", year=2002)
    # Plex added a new item for the renamed file; the old item (key 100) is gone.
    plex.track(
        "200",
        [world.plex_path(new)],
        title=f"Don{QUOTE}t You Evah",
        album_key="20",
        artist="Spoon",
        date="2002-01-01",
    )

    result = world.check([old], rating_keys={str(old): "100"})

    item = _item(result, old)
    assert item["followed"] is True
    assert item["path"] == str(new)
    assert item["rating_key"] == "200" and item["rating_key_before"] == "100"
    assert item["rekeyed"] is True
    assert item["status"] == "synchronized", item
    assert result["rekeyed_count"] == 1 and result["followed_count"] == 1
    # Found by its exact path: no title search chased the new key.
    assert not plex.queries("title=")
    assert result["counts"]["synchronized"] == 1


def test_a_path_that_was_never_a_library_file_is_not_in_inventory(world: _World) -> None:
    result = world.check([world.music / "nowhere.mp3"])
    (item,) = result["items"]
    assert item["status"] == "not_in_inventory" and item["path"] is None


def test_differences_name_the_fields_and_feed_the_resync_paths(world: _World) -> None:
    path = _mp3(
        world.music / "Main Library" / "Band" / "Album" / "Band - Song.mp3",
        title="Song",
        artist="Band",
        album="Album",
        date="2001",
    )
    world.scan()
    world.plex.artist("10", "Band")
    world.plex.album("20", "Album", "10", year=2001)
    world.plex.track(
        "30",
        [world.plex_path(path)],
        title="Song (Old)",
        album_key="20",
        artist="Band",
        date="2001-01-01",
    )

    result = world.check([path])

    item = _item(result, path)
    assert item["status"] == "different"
    assert item["different_fields"] == ["title"]
    assert item["differences"]["title"] == {"file": "Song", "plex": "Song (Old)"}
    assert result["resync_paths"] == [str(path)]


# -- multi-part items ------------------------------------------------------------------------


def test_a_stale_part_of_a_renamed_file_is_reported_and_the_item_still_matches(
    world: _World,
) -> None:
    path = _mp3(
        world.music / "Main Library" / "Band" / "Album" / "Band - Song.mp3",
        title="Song",
        artist="Band",
        album="Album",
        date="2001",
    )
    world.scan()
    world.plex.artist("10", "Band")
    world.plex.album("20", "Album", "10", year=2001)
    gone = world.plex_path(path.parent / "01 song.mp3")
    world.plex.track(
        "30",
        [gone, world.plex_path(path)],
        title="Song",
        album_key="20",
        artist="Band",
        date="2001-01-01",
    )

    result = world.check([path])

    item = _item(result, path)
    assert item["status"] == "synchronized"
    assert item["multi_part"] is True
    assert item["part_problem"] == "stale_parts"
    assert item["stale_parts"] == [str(path.parent / "01 song.mp3")]
    assert result["stale_part_count"] == 1


def test_two_files_merged_into_one_item_are_both_found_and_reported_shared(
    world: _World,
) -> None:
    folder = world.music / "Main Library" / "Band" / "Album"
    first = _mp3(folder / "Band - Song.mp3", title="Song", artist="Band", album="Album")
    second = _mp3(
        folder / "Band - Song (copy).mp3",
        title="Song",
        artist="Band",
        album="Album",
        marker=b"BBBB",
    )
    world.scan()
    world.plex.artist("10", "Band")
    world.plex.album("20", "Album", "10", year=1999)
    world.plex.track(
        "30",
        [world.plex_path(first), world.plex_path(second)],
        title="Song",
        album_key="20",
        artist="Band",
        date="1999-01-01",
    )

    result = world.check([first, second])

    for path, other in ((first, second), (second, first)):
        item = _item(result, path)
        assert item["status"] != "not_in_plex", item
        assert item["rating_key"] == "30"
        assert item["part_problem"] == "shared_item"
        assert item["shared_with"] == [str(other)]
    assert result["shared_item_count"] == 2


# -- Various Artists originals and misfiled artists --------------------------------------------


def _va_track(world: _World, *, original: bool) -> Path:
    path = _mp3(
        world.music / "Soundtracks" / "Hercules" / "Michael Bolton - Go the Distance.mp3",
        title="Go the Distance",
        artist="Michael Bolton",
        album="Hercules",
        album_artist="Various Artists",
        date="1997",
    )
    world.scan()
    if original:
        world.mark_va_original(path)
    world.plex.artist("21", "Various Artists")
    world.plex.album("40", "Hercules", "21", year=1997)
    world.plex.track(
        "41",
        [world.plex_path(path)],
        title="Go the Distance",
        album_key="40",
        artist="Michael Bolton",
        date="1997-01-01",
    )
    return path


def test_a_va_original_by_decision_is_correct_under_various_artists(world: _World) -> None:
    path = _va_track(world, original=True)

    item = _item(world.check([path]), path)

    assert item["va_original"] is True
    assert item["misfile"]["misfiled"] is False and item["misfile"]["reason"] == "va_original"
    assert item["status"] == "synchronized", item


def test_a_va_original_is_reported_misfiled_when_the_setting_is_off(world: _World) -> None:
    path = _va_track(world, original=True)
    world.service.update_settings({"plex_check_va_originals_correct": False})

    item = _item(world.check([path]), path)

    assert item["status"] == "misfiled"
    assert item["misfile"]["reason"] == "va_original_under_various_artists"


def test_a_compilation_track_that_is_no_original_is_not_misfiled_under_va(
    world: _World,
) -> None:
    path = _va_track(world, original=False)

    item = _item(world.check([path]), path)

    # 0.7.89 (plex_various_artists_tag_authority enforce): a Various Artists album stays under
    # Various Artists, so the track is synchronized there.
    assert item["misfile"]["misfiled"] is False
    assert item["status"] == "synchronized", item

    # allow_track_artist (the 0.7.82-0.7.88 rule): plex.sync would file it under its own act.
    world.service.update_settings({"plex_various_artists_tag_authority": "allow_track_artist"})
    item = _item(world.check([path]), path)
    assert item["misfile"]["misfiled"] is False
    assert item["status"] == "different" and "album_artist" in item["different_fields"]


def test_a_track_under_an_unrelated_artist_is_misfiled(world: _World) -> None:
    folder = world.music / "Main Library" / "Theory of a Deadman" / "Gasoline"
    unrelated = _mp3(
        folder / "Theory of a Deadman - Hello.mp3",
        title="Hello",
        artist="Theory of a Deadman",
        album="Gasoline",
    )
    under_va = _mp3(
        folder / "Theory of a Deadman - Santa Monica.mp3",
        title="Santa Monica",
        artist="Theory of a Deadman",
        album="Gasoline",
        marker=b"CCCC",
        number=2,
    )
    variant = _mp3(
        folder / "Theory of a Deadman - No Surprise.mp3",
        title="No Surprise",
        artist="Theory of a Deadman",
        album="Gasoline",
        marker=b"DDDD",
        number=3,
    )
    world.scan()
    plex = world.plex
    plex.artist("50", "Frou Frou")
    plex.artist("21", "Various Artists")
    plex.artist("51", "Theory Of A Deadman")
    plex.album("60", "Gasoline", "50")
    plex.album("61", "Away From the Sun", "21")
    plex.album("62", "Gasoline", "51")
    plex.track("70", [world.plex_path(unrelated)], title="Hello", album_key="60")
    plex.track("71", [world.plex_path(under_va)], title="Santa Monica", album_key="61")
    plex.track("72", [world.plex_path(variant)], title="No Surprise", album_key="62")

    result = world.check([unrelated, under_va, variant])

    assert _item(result, unrelated)["status"] == "misfiled"
    assert _item(result, unrelated)["misfile"]["reason"] == "unrelated_artist"
    assert _item(result, under_va)["status"] == "misfiled"
    assert _item(result, under_va)["misfile"]["reason"] == "real_artist_under_various_artists"
    assert _item(result, variant)["misfile"]["misfiled"] is False
    assert _item(result, variant)["status"] != "misfiled"
    assert set(result["resync_paths"]) >= {str(unrelated), str(under_va)}


# -- album splits ----------------------------------------------------------------------------


def test_one_folders_album_in_two_plex_containers_is_an_album_split(world: _World) -> None:
    folder = world.music / "Main Library" / "Blink 182" / "Buddha"
    paths = [
        _mp3(
            folder / f"Blink 182 - Track {number}.mp3",
            title=f"Track {number}",
            artist="Blink 182",
            album="Buddha",
            number=number,
            marker=f"T{number:03d}".encode(),
        )
        for number in (1, 2, 3)
    ]
    world.scan()
    plex = world.plex
    plex.artist("80", "Blink 182")
    plex.album("81", "Buddha", "80", year=1999)
    plex.album("82", "Buddha", "80", year=1999)
    for number, path in enumerate(paths, start=1):
        plex.track(
            str(90 + number),
            [world.plex_path(path)],
            title=f"Track {number}",
            album_key="81" if number < 3 else "82",
            artist="Blink 182",
            date="1999-01-01",
        )

    result = world.check(paths)

    assert {_item(result, path)["status"] for path in paths} == {"album_split"}
    (split,) = result["album_splits"]
    assert [container["track_count"] for container in split["containers"]] == [2, 1]


# -- the folder Plex never adds back -----------------------------------------------------------


def _home_on_the_range(world: _World) -> Path:
    folder = world.music / "Soundtracks" / "Disney" / "Misc" / "Home On The Range"
    for number, title in enumerate(
        (
            "Little Patch of Heaven",
            "Will the Sun Ever Shine Again",
            "(You Ain't) Home on the Range",
            "Anytime You Need a Friend",
            "Wherever the Trail May Lead",
        ),
        start=1,
    ):
        _mp3(
            folder / f"Alan Menken - {title}.mp3",
            title=title,
            artist="k.d. lang" if number == 1 else "Bonnie Raitt",
            album="Home on the Range",
            album_artist="Alan Menken",
            date="2004",
            number=number,
            marker=f"H{number:03d}".encode(),
        )
    sibling = _mp3(
        world.music / "Soundtracks" / "Disney" / "Misc" / "Hercules" / "Go the Distance.mp3",
        title="Go the Distance",
        artist="Michael Bolton",
        album="Hercules",
        date="1997",
        marker=b"SIBL",
    )
    world.scan()
    plex = world.plex
    plex.artist("100", "Michael Bolton")
    plex.album("101", "Hercules", "100", year=1997)
    plex.track("102", [world.plex_path(sibling)], title="Go the Distance", album_key="101")
    return folder


def test_a_folder_plex_never_adds_back_is_diagnosed_with_what_to_try(world: _World) -> None:
    folder = _home_on_the_range(world)
    files = sorted(folder.glob("*.mp3"))

    check = world.check(files)
    assert check["counts"]["not_in_plex"] == 5
    assert check["not_in_plex_folders"] == [str(folder)]
    assert check["folder_diagnosis"] == {
        "operation": "plex.check.folder",
        "arguments": {"folders": [str(folder)]},
    }

    result = world.service.invoke("plex.check.folder", {"folders": [str(folder)]})

    (diagnosis,) = result["folders"]
    evidence = diagnosis["evidence"]
    assert evidence["audio_file_count"] == 5 and evidence["inventory_count"] == 5
    assert evidence["plex_files_found"] == 0 and evidence["plex_tracks_in_folder"] == 0
    assert evidence["sibling_folders_in_plex"] == 1
    assert evidence["in_library_locations"] is True
    assert evidence["plexignore_files"] == []
    assert diagnosis["plex_folder"] == "/music/Soundtracks/Disney/Misc/Home On The Range"
    codes = diagnosis["suggestion_codes"]
    assert codes[:4] == [
        "scan_exact_folder",
        "refresh_folder_forced",
        "scanner_log",
        "rename_folder_round_trip",
    ]
    scan = diagnosis["suggestions"][0]
    assert scan["operation"] == "plex.sync.preview"
    assert scan["arguments"]["scan_roots"] == [str(folder)]
    assert sorted(scan["arguments"]["paths"]) == [str(path) for path in files]
    assert "5 audio file(s) present (5 in the Library)" in diagnosis["summary"]
    assert result["read_only"] is True
    # Read-only: only GET requests reached Plex.
    assert all(request.startswith("GET ") for request in world.plex.requests)


def test_the_diagnosis_names_old_items_and_plexignore(world: _World) -> None:
    folder = _home_on_the_range(world)
    (folder.parent / ".plexignore").write_text("*.tmp\n", encoding="utf-8")
    # Plex still holds an item of the name before a rename (that file is gone).
    world.plex.artist("110", "Alan Menken")
    world.plex.album("111", "Home on the Range", "110")
    world.plex.track(
        "112",
        [world.plex_path(folder / "01 Little Patch of Heaven.mp3")],
        title="Little Patch of Heaven",
        album_key="111",
    )

    diagnosis = world.service.invoke("plex.check.folder", {"folders": [str(folder)]})["folders"][0]

    codes = diagnosis["suggestion_codes"]
    assert "plexignore" in codes
    assert "same_title_elsewhere" in codes
    stale = diagnosis["evidence"]["same_title_elsewhere"]
    assert [item["rating_key"] for item in stale] == ["112"]
    assert stale[0]["exists"] is False


def test_a_file_plex_holds_as_another_items_part_is_named_in_the_diagnosis(
    world: _World,
) -> None:
    folder = _home_on_the_range(world)
    files = sorted(folder.glob("*.mp3"))
    world.plex.artist("120", "Alan Menken")
    world.plex.album("121", "Home on the Range", "120")
    elsewhere = world.music / "Unfiled" / "Little Patch of Heaven.mp3"
    _mp3(elsewhere, title="Little Patch of Heaven", artist="k.d. lang", album="x", marker=b"ELSE")
    world.plex.track(
        "122",
        [world.plex_path(elsewhere), world.plex_path(files[0])],
        title="Little Patch of Heaven",
        album_key="121",
    )

    diagnosis = world.service.invoke("plex.check.folder", {"folders": [str(folder)]})["folders"][0]

    assert "held_as_parts_elsewhere" in diagnosis["suggestion_codes"]
    held = diagnosis["evidence"]["held_as_parts_elsewhere"]
    assert [item["rating_key"] for item in held] == ["122"]
    assert diagnosis["evidence"]["plex_files_found"] == 1


# -- the paced re-sync -----------------------------------------------------------------------


def test_the_resync_runs_plex_sync_in_paced_batches_of_whole_folders(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = [world.music / "Main Library" / "Band" / f"Album {index}" for index in range(3)]
    paths = [
        _mp3(
            folder / f"Band - Song {number}.mp3",
            title=f"Song {number}",
            artist="Band",
            album=folder.name,
            number=number,
            marker=f"{index}{number:03d}".encode(),
        )
        for index, folder in enumerate(folders)
        for number in (1, 2)
    ]
    world.scan()
    world.plex.artist("10", "Band")
    for index in range(len(folders)):
        world.plex.album(str(20 + index), "Wrong", "10")
    for position, path in enumerate(paths):
        world.plex.track(
            str(100 + position),
            [world.plex_path(path)],
            title=f"Song {position % 2 + 1}",
            album_key=str(20 + position // 2),
            artist="Band",
            date="1999-01-01",
        )
    world.service.update_settings(
        {"plex_check_resync_batch_size": 3, "plex_check_resync_verify": True}
    )
    synced: list[list[str]] = []
    monkeypatch.setattr(
        world.service,
        "preview_plex_sync",
        lambda batch, **_kwargs: {"confirmation_id": f"c{len(synced)}"},
    )

    def execute(batch: list[Path], **kwargs: Any) -> dict[str, Any]:
        assert kwargs["confirmation_id"] == f"c{len(synced)}"
        synced.append([str(path) for path in batch])
        return {"status": "completed", "metadata_update_count": len(batch)}

    monkeypatch.setattr(world.service, "execute_plex_sync", execute)

    preview = world.service.invoke(
        "plex.check.resync.preview", {"paths": [str(path) for path in paths]}
    )
    assert preview["resync_count"] == 6
    assert [batch["path_count"] for batch in preview["batches"]] == [2, 2, 2]
    with pytest.raises(ValueError, match="changed since the preview"):
        world.service.invoke(
            "plex.check.resync.execute",
            {"paths": preview["resync_paths"][:5], "confirmation_id": preview["confirmation_id"]},
        )
    result = world.service.invoke(
        "plex.check.resync.execute",
        {"paths": preview["resync_paths"], "confirmation_id": preview["confirmation_id"]},
    )

    # Whole folders per batch (3 files per batch at most: one folder of 2 each time).
    assert [len(batch) for batch in synced] == [2, 2, 2]
    for batch in synced:
        assert len({str(Path(path).parent) for path in batch}) == 1
    assert result["status"] == "completed"
    assert result["batches_run"] == 3
    # The re-check ran (the fake Plex still differs: the albums are wrong).
    assert result["verification"]["remaining_count"] == 6


def test_a_failed_batch_stops_the_resync_unless_the_policy_continues(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operations = world.service._plex_check()
    batches_seen: list[int] = []

    def preview(batch: list[Path], **_kwargs: Any) -> dict[str, Any]:
        batches_seen.append(len(batch))
        if len(batches_seen) == 1:
            raise ValueError("Plex connection test failed")
        return {"confirmation_id": "c"}

    monkeypatch.setattr(world.service, "preview_plex_sync", preview)
    monkeypatch.setattr(
        world.service, "execute_plex_sync", lambda batch, **_k: {"status": "completed"}
    )
    paths = [str(world.music / f"f{index}" / "a.mp3") for index in range(3)]

    stopped = operations.resync_paths(
        paths, fields=None, batch_size=1, pause_seconds=0, verify=False
    )
    assert stopped["stop_reason"] == "batch_failed" and stopped["batches_run"] == 1
    assert len(stopped["remaining_batches"]) == 3

    world.service.update_settings({"batch_failure_policy": "continue"})
    batches_seen.clear()
    went_on = operations.resync_paths(
        paths, fields=None, batch_size=1, pause_seconds=0, verify=False
    )
    assert went_on["batches_run"] == 3 and went_on["batches_failed"] == 1
    assert went_on["status"] == "partial"


# -- the misfile audit for any artist ----------------------------------------------------------


def test_the_misfile_audit_lists_files_under_artists_their_tags_do_not_name(
    world: _World,
) -> None:
    folder = world.music / "Main Library" / "Mark-Almond"
    right = _mp3(
        folder / "Mark-Almond - The City.mp3",
        title="The City",
        artist="Mark-Almond",
        album="Mark-Almond",
    )
    wrong = _mp3(
        folder / "Mark-Almond - Journey.mp3",
        title="Journey",
        artist="Mark-Almond",
        album="Mark-Almond",
        marker=b"JRNY",
        number=2,
    )
    world.scan()
    plex = world.plex
    plex.artist("200", "Mark-Almond", guid="plex://artist/1", added_at=100)
    plex.artist("201", "C l i m a t e", guid="plex://artist/2", added_at=2_000_000_000)
    plex.album("210", "Mark-Almond", "200")
    plex.album("211", "Mark-Almond", "201")
    plex.track("220", [world.plex_path(right)], title="The City", album_key="210")
    plex.track("221", [world.plex_path(wrong)], title="Journey", album_key="211")

    named = world.service.invoke("plex.misfiled.audit", {"artists": ["c l i m a t e"]})
    assert named["scope"] == "artists" and named["paths"] == [str(wrong)]
    assert named["items"][0]["plex_artist"] == "C l i m a t e"
    assert named["items"][0]["reason"] == "unrelated_artist"

    library = world.service.invoke("plex.misfiled.audit", {})
    assert library["scope"] == "library" and library["misfiled_count"] == 1
    assert library["counts"]["tracks"] == 2

    recent = world.service.invoke("plex.misfiled.audit", {"added_since": "2033-01-01"})
    assert recent["scope"] == "added_since"
    assert [item["title"] for item in recent["unrelated_agent_matches"]] == ["C l i m a t e"]

    reported = world.service.invoke("plex.misfiled.audit", {"report": True, "limit": 1})
    assert Path(reported["report"]["path"]).is_file()
    assert reported["report"]["items_written"] == 1
