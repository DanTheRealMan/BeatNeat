"""0.8.61: files with a video track stay out of Duplicates.

"Leave files with a video track out of Duplicates. They stay in Library, and MP4 videos keep their
tags writable, but they're never grouped, ranked or removed as copies of a song." Setting
``duplicate_copies_video_tracks`` (Files with a video track in Duplicates): ``leave_out`` (the
default) or ``include`` (as before). A synthetic M4A music video (an audio and a video track)
shares its fingerprint, title and length with an MP3 of the song: under Leave out no comparison,
removal, swap, look-alikes view or re-audit groups, ranks, keeps or removes it; under Include they
are grouped as before. Synthetic fixtures only.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.application.test_v0740_mp4_integrity import mp4_bytes
from tests.unit.automation.test_v0761_duplicate_copies import (
    _copies,
    _fingerprint,
    _mp3,
    _scan,
)

from beatneat.application import video_tracks as vt
from beatneat.application.duplicate_copies import AuditSettings, load_rows
from beatneat.audio.synthetic_media import mp4_aac_bytes
from beatneat.automation.duplicate_audit_memory import clear_audit_memory
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def _full_box(kind: bytes, payload: bytes) -> bytes:
    return _box(kind, bytes(4) + payload)


def with_video_track(m4a: bytes, codec: bytes = b"avc1") -> bytes:
    """``m4a`` (one AAC track, as ``synthetic_media.mp4_aac_bytes`` writes it) with a second,
    empty video track appended to its ``moov``: an M4A music video every reader still opens (its
    audio track's chunk offset moved by the bytes added before the media data)."""

    entry = _box(codec, bytes(78))
    stsd = _full_box(b"stsd", struct.pack(">I", 1) + entry)
    tables = (
        _full_box(b"stts", struct.pack(">I", 0))
        + _full_box(b"stsc", struct.pack(">I", 0))
        + _full_box(b"stsz", struct.pack(">II", 0, 0))
        + _full_box(b"stco", struct.pack(">I", 0))
    )
    minf = _box(b"minf", _full_box(b"vmhd", bytes(8)) + _box(b"stbl", stsd + tables))
    hdlr = _full_box(b"hdlr", bytes(4) + b"vide" + bytes(12) + b"VideoHandler\0")
    mdhd = _full_box(b"mdhd", struct.pack(">IIIIHH", 0, 0, 30_000, 0, 0x55C4, 0))
    tkhd = _full_box(b"tkhd", bytes(80))
    trak = _box(b"trak", tkhd + _box(b"mdia", mdhd + hdlr + minf))
    ftyp_size = struct.unpack(">I", m4a[:4])[0]
    moov_size = struct.unpack(">I", m4a[ftyp_size : ftyp_size + 4])[0]
    moov = bytearray(m4a[ftyp_size : ftyp_size + moov_size])
    stco = moov.index(b"stco")
    offset = struct.unpack(">I", moov[stco + 12 : stco + 16])[0]
    moov[stco + 12 : stco + 16] = struct.pack(">I", offset + len(trak))
    moov[0:4] = struct.pack(">I", moov_size + len(trak))
    return m4a[:ftyp_size] + bytes(moov) + trak + m4a[ftyp_size + moov_size :]


_AUDIO_MP4 = mp4_aac_bytes(seconds=10.4, kbps=96, title="Love Shack")
_VIDEO = with_video_track(_AUDIO_MP4)
# The integrity audit's own minimal layouts (box headers only), for the readers.
_BOXES_VIDEO = mp4_bytes((b"soun", b"mp4a"), (b"vide", b"avc1"), media=b"\x02" * 4096)
_BOXES_AUDIO = mp4_bytes((b"soun", b"mp4a"), media=b"\x03" * 4096)


@pytest.fixture(autouse=True)
def _fresh_memory() -> Iterator[None]:
    vt.clear_video_track_memory()
    clear_audit_memory()
    yield
    vt.clear_video_track_memory()
    clear_audit_memory()


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings({"backup_directory": str(tmp_path / "backups")})
    service.add_root(music)
    try:
        yield service, music
    finally:
        service.close()


def _like(service: AutomationService, path: Path, song: Path, *, bitrate: int = 96_000) -> None:
    """Give ``path``'s record the song's tags and audio facts (a music video of the song)."""

    with service.session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(song)
            )
        )
        assert model is not None
        record = InventoryRepository(session).get_by_path(path)
        if record is None:
            stat = path.stat()
            record = InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
            )
        video = session.get(InventoryRecordModel, record.id)
        assert video is not None
        for name in ("title", "artist", "album", "duration_seconds", "sample_rate", "channels"):
            setattr(video, name, getattr(model, name))
        video.status = "ok"
        video.bitrate = bitrate
        video.size_bytes = path.stat().st_size
        video.modified_time_ns = path.stat().st_mtime_ns


def _pair(
    service: AutomationService, music: Path, payload: bytes = _VIDEO, *, bitrate: int = 96_000
) -> tuple[Path, Path]:
    song = _mp3(music / "Albums" / "B-52s" / "Love Shack.mp3", title="Love Shack")
    video = music / "Videos" / "Love Shack.m4a"
    video.parent.mkdir(parents=True)
    video.write_bytes(payload)
    _scan(service, music)
    _like(service, video, song, bitrate=bitrate)
    _fingerprint(service, [song, video], "e" * 64)
    clear_audit_memory()
    return song, video


def _audit(service: AutomationService) -> dict[str, Any]:
    clear_audit_memory()
    return service.audit_duplicate_copies(statuses=["copies", "keep_separate", "unproven"])


def _members(items: list[dict[str, Any]]) -> set[str]:
    return {str(member["path"]) for item in items for member in item["members"]}


# -- the setting -------------------------------------------------------------------------------


def test_the_setting_leaves_videos_out_by_default_and_binds_into_the_comparison() -> None:
    settings = UserSettings()
    assert settings.duplicate_copies_video_tracks == "leave_out"
    assert AuditSettings.from_user_settings(settings).document()["video_tracks"] == "leave_out"
    include = UserSettings(duplicate_copies_video_tracks="include")
    assert AuditSettings.from_user_settings(include).video_tracks == "include"
    with pytest.raises(ValueError):
        UserSettings(duplicate_copies_video_tracks="sometimes")  # type: ignore[arg-type]


# -- the comparison ----------------------------------------------------------------------------


def test_a_music_video_is_never_grouped_with_its_song_and_include_groups_them(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    song, video = _pair(service, music)

    result = _audit(service)

    assert str(video) not in _members(result["items"])
    assert not _copies(result["items"])
    left = result["video_tracks"]
    assert left["setting"] == "leave_out" and left["left_out"] == 1
    assert [entry["path"] for entry in left["files"]] == [str(video)]
    assert left["files"][0]["title"] == "Love Shack"
    assert result["summary"]["video_tracks"]["left_out"] == 1
    assert "1 file with a video track was left out" in left["line"]

    service.update_settings({"duplicate_copies_video_tracks": "include"})
    (group,) = _copies(_audit(service)["items"])
    assert {member["path"] for member in group["members"]} == {str(song), str(video)}
    assert group["proof_kind"] == "same_fingerprint"


def test_an_audio_only_m4a_is_grouped_as_before(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    song, audio = _pair(service, music, _AUDIO_MP4)

    result = _audit(service)

    (group,) = _copies(result["items"])
    assert {member["path"] for member in group["members"]} == {str(song), str(audio)}
    assert result["video_tracks"]["left_out"] == 0


def test_the_saved_comparison_counts_the_files_left_out_and_offers_no_pattern_removal(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    _song, video = _pair(service, music)

    page = service.audit_duplicate_copies(patterns="compare", limit=50)

    assert page["compared"] and not page["items"]
    assert page["summary"]["video_tracks"]["left_out"] == 1
    # Reopening the saved comparison keeps the note.
    saved = service.audit_duplicate_copies(patterns="saved", limit=50)
    assert saved["summary"]["video_tracks"]["files"][0]["path"] == str(video)
    assert all(not entry["removable_groups"] for entry in saved["summary"]["patterns"])


# -- removals ----------------------------------------------------------------------------------


def test_a_removal_naming_the_video_refuses_it_and_never_keeps_or_removes_it(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    song, video = _pair(service, music)

    plan = service.preview_duplicate_copies_removal(paths=[song, video])

    assert not plan.get("confirmation_id")
    assert not plan["groups"]
    (refused,) = plan["refused_files"]
    assert refused["path"] == str(video) and refused["reason"] == "video_track"
    assert "video track" in refused["message"] and "duplicate_copies" not in refused["message"]
    with pytest.raises(ValueError):
        service.execute_duplicate_copies_removal(paths=[song, video], confirmation_id="0" * 64)
    assert song.is_file() and video.is_file()

    # Include: the plan removes one copy, as before 0.8.61.
    service.update_settings({"duplicate_copies_video_tracks": "include"})
    plan = service.preview_duplicate_copies_removal(paths=[song, video])
    (group,) = plan["groups"]
    assert plan["confirmation_id"]
    assert {group["kept_path"], *group["remove_paths"]} == {
        str(song),
        str(video),
    }


def test_the_video_is_never_the_kept_copy_a_user_chooses(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    service.update_settings({"duplicate_copies_video_tracks": "include"})
    song, video = _pair(service, music)
    (group,) = service.preview_duplicate_copies_removal(paths=[song, video])["groups"]
    service.update_settings({"duplicate_copies_video_tracks": "leave_out"})

    try:
        plan = service.preview_duplicate_copies_removal(
            paths=[song, video], keep={str(group["group_id"]): video}
        )
    except ValueError:
        plan = None
    assert plan is None or not plan.get("confirmation_id")
    assert song.is_file() and video.is_file()


def test_a_batched_removal_lists_the_video_it_left_out(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    song, video = _pair(service, music)

    plan = service.preview_duplicate_copies_batches([song, video])

    assert plan["video_tracks"]["left_out"] == 1
    assert plan["video_tracks"]["files"][0]["path"] == str(video)
    assert not plan["confirmation_id"]
    assert plan["files_removed"] == 0


def test_whole_album_units_of_a_removal_plan_leave_the_video_out(
    library: tuple[AutomationService, Path], tmp_path: Path
) -> None:
    from beatneat.application.duplicate_albums import AlbumIndex

    service, music = library
    folder = music / "Albums" / "Whole"
    tracks = [
        _mp3(folder / f"0{number} Song {number}.mp3", title=f"Song {number}", track=number)
        for number in range(1, 5)
    ]
    video = folder / "05 Song 5.m4a"
    video.write_bytes(_VIDEO)
    _scan(service, music)
    _like(service, video, tracks[0])
    with service.session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(video)
            )
        )
        assert model is not None
        model.track_number = 5
    factory = service.session_factory
    rows = load_rows(factory, paths=tracks)
    videos = vt.VideoTrackIndex(factory, remember=False)

    with_video = AlbumIndex.for_rows(factory, rows, min_tracks=4)
    without = AlbumIndex.for_rows(factory, rows, min_tracks=4, videos=videos)

    assert any(str(video) in unit.paths for unit in with_video.units.values())
    assert without.units
    assert all(str(video) not in unit.paths for unit in without.units.values())


# -- the look-alikes view ----------------------------------------------------------------------


def test_the_look_alikes_view_never_offers_the_video(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    _song, video = _pair(service, music)

    listed = service.list_duplicates()
    assert listed["count"] == 0 and listed["total"] == 0
    with pytest.raises(ValueError):
        service.preview_duplicate_recycle("e" * 64, video)
    with pytest.raises(ValueError, match="No current duplicate groups"):
        service.preview_auto_deduplicate()

    service.update_settings({"duplicate_copies_video_tracks": "include"})
    listed = service.list_duplicates()
    assert listed["count"] == 1
    assert str(video) in {str(member["path"]) for member in listed["items"][0]["members"]}


def test_a_known_video_is_left_out_of_the_look_alikes_counts_in_sql(
    library: tuple[AutomationService, Path],
) -> None:
    from beatneat.application.duplicate_service import DuplicateAnalysisService

    service, music = library
    _song, _video = _pair(service, music)
    factory = service.session_factory
    # A comparison by a process that may store remembers the verdict by file version.
    _audit(service)
    with factory() as session:
        stored = session.execute(
            select(InventoryRecordModel.id).where(InventoryRecordModel.status != "unavailable")
        ).all()
    assert len(stored) == 2
    assert DuplicateAnalysisService(factory, video_tracks="leave_out").count_groups() == 0
    assert DuplicateAnalysisService(factory, video_tracks="include").count_groups() == 1


# -- the re-audit of past removals ---------------------------------------------------------------


@pytest.mark.parametrize("video_kept", [False, True], ids=["video_removed", "video_kept"])
def test_the_reaudit_leaves_a_past_removal_of_a_video_as_it_is(
    library: tuple[AutomationService, Path], video_kept: bool
) -> None:
    service, music = library
    service.update_settings({"duplicate_copies_video_tracks": "include"})
    # Removed before 0.8.61: the video (the lower bit rate) or the song (the video ranked first).
    song, video = _pair(service, music, bitrate=320_000 if video_kept else 96_000)
    plan = service.preview_duplicate_copies_removal(paths=[song, video])
    service.execute_duplicate_copies_removal(
        paths=[song, video], confirmation_id=plan["confirmation_id"]
    )
    (group,) = plan["groups"]
    assert group["remove_paths"] == [str(song if video_kept else video)]

    service.update_settings({"duplicate_copies_video_tracks": "leave_out"})
    preview = service.preview_duplicates_reaudit(require_analysis=False)

    assert preview["by_verdict"] == {"video_track": 1}
    assert preview["not_listed"] == {"video_track": 1}
    assert not preview["items"] and not preview["confirmation_id"]
    message = preview["verdict_messages"]["video_track"]
    assert "video track" in message and "duplicate_copies" not in message
    # Include: the past removal is compared again as before.
    service.update_settings({"duplicate_copies_video_tracks": "include"})
    assert (
        "video_track"
        not in service.preview_duplicates_reaudit(require_analysis=False)["by_verdict"]
    )
    # The removal stays as it is: nothing is restored or removed.
    assert sum(1 for path in (song, video) if path.is_file()) == 1


# -- the Library filter ------------------------------------------------------------------------


def test_library_lists_the_files_with_a_video_track(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    _song, video = _pair(service, music)
    _audit(service)

    listed = service.invoke("library.inventory.list", {"pipeline": "video_track"})

    assert [item["path"] for item in listed["items"]] == [str(video)]


def test_a_read_only_process_lists_the_videos_it_found(
    library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, music = library
    _song, video = _pair(service, music)
    monkeypatch.setattr(type(service), "derived_writes_allowed", lambda _self: False)

    assert _audit(service)["video_tracks"]["left_out"] == 1
    with service.session_factory() as session:
        stored = session.execute(
            select(InventoryRecordModel.id).where(
                InventoryRecordModel.normalized_path == normalize_path(video)
            )
        ).scalar_one()
    assert stored
    listed = service.invoke("library.inventory.list", {"pipeline": "video_track"})
    assert [item["path"] for item in listed["items"]] == [str(video)]
    vt.clear_video_track_memory()
    assert not service.invoke("library.inventory.list", {"pipeline": "video_track"})["items"]


# -- interfaces --------------------------------------------------------------------------------


@pytest.mark.allow_loopback
def test_every_interface_reads_and_writes_the_setting(
    library: tuple[AutomationService, Path],
) -> None:
    import asyncio

    from fastapi.testclient import TestClient
    from mcp import Client

    from beatneat.automation.api import create_api_app
    from beatneat.automation.mcp_server import create_mcp_server

    service, music = library
    _song, video = _pair(service, music)
    headers = {"Authorization": "Bearer video-token"}
    with TestClient(create_api_app(service, api_token="video-token")) as client:
        current = client.get("/v1/settings", headers=headers)
        assert current.json()["duplicate_copies_video_tracks"] == "leave_out"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"duplicate_copies_video_tracks": "include"}},
            headers=headers,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["duplicate_copies_video_tracks"] == "include"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"duplicate_copies_video_tracks": "maybe"}},
            headers=headers,
        )
        assert invalid.status_code == 400

    async def mcp_call(name: str, arguments: dict[str, Any]) -> Any:
        async with Client(create_mcp_server(service)) as client:
            return await client.call_tool(name, arguments)

    updated = asyncio.run(
        mcp_call("settings_update", {"changes": {"duplicate_copies_video_tracks": "leave_out"}})
    )
    assert not updated.is_error, updated
    # The generic call (``beatneat automation call``) reaches the same operations.
    assert service.invoke("settings.get", {})["duplicate_copies_video_tracks"] == "leave_out"
    clear_audit_memory()
    audit = service.invoke("library.duplicates.audit", {"statuses": ["copies"]})
    assert audit["video_tracks"]["files"][0]["path"] == str(video)
    generic = service.invoke(
        "settings.update", {"changes": {"duplicate_copies_video_tracks": "include"}}
    )
    assert generic["duplicate_copies_video_tracks"] == "include"
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"duplicate_copies_video_tracks": "maybe"}})


def test_the_left_out_files_are_json_ready(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    _pair(service, music)

    assert json.loads(json.dumps(_audit(service)["video_tracks"]))["left_out"] == 1


def test_the_command_line_reads_and_changes_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from beatneat.cli import main

    paths = AppPaths.from_base(tmp_path / "app")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))

    changes = {"changes": {"duplicate_copies_video_tracks": "include"}}
    assert main(["automation", "call", "settings.update", "--input", json.dumps(changes)]) == 0
    assert json.loads(capsys.readouterr().out)["duplicate_copies_video_tracks"] == "include"
    assert main(["automation", "call", "settings.get"]) == 0
    assert json.loads(capsys.readouterr().out)["duplicate_copies_video_tracks"] == "include"
    listed = {"pipeline": "video_track"}
    assert (
        main(["automation", "call", "library.inventory.list", "--input", json.dumps(listed)]) == 0
    )
    assert json.loads(capsys.readouterr().out)["items"] == []


def test_full_auto_never_offers_a_video_as_a_damaged_songs_replacement(
    library: tuple[AutomationService, Path],
) -> None:
    from beatneat.application.replacement_copies import replacement_candidates

    service, music = library
    song, video = _pair(service, music)

    (entry,) = replacement_candidates(service.session_factory, [song])
    assert entry["candidates"] == [] and entry["left_out_video"] == 1
    assert "follow_up" not in entry

    (entry,) = replacement_candidates(service.session_factory, [song], video_tracks="include")
    assert [candidate["path"] for candidate in entry["candidates"]] == [str(video)]
    assert entry["follow_up"]["arguments"]["paths"] == [str(song), str(video)]
