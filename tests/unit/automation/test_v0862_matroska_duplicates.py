"""0.8.62: a Matroska or WebM file with a video track (a music video) takes no part in Duplicates.

It is never grouped with an audio copy of the same recording, never ranked, never removable and
never swapped; it stays a read-only Library row. 0.8.61's video track checks
(``application/video_tracks``) decide it: the Matroska reader is registered under both format
keys and ``matroska_contains_video`` names it in a stored audit. Unlike an MP4 video, it stays out
under *Files with a video track in Duplicates* = Include too. Synthetic files only.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0761_duplicate_copies import (
    _audit,
    _copies,
    _fingerprint,
    library,  # noqa: F401 - the fixture
)
from tests.unit.automation.test_v0861_video_duplicates import with_video_track

from beatneat.application import video_tracks as vt
from beatneat.application.duplicate_copies import load_rows
from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.file_checks import FileCheckMemory, identity_of
from beatneat.audio.synthetic_media import matroska_tag, mp4_aac_bytes, write_matroska
from beatneat.automation.duplicate_audit_memory import clear_audit_memory
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository


@pytest.fixture(autouse=True)
def _fresh_memory() -> Iterator[None]:
    vt.clear_video_track_memory()
    clear_audit_memory()
    yield
    vt.clear_video_track_memory()
    clear_audit_memory()


def _tags() -> list[bytes]:
    return [
        matroska_tag([("TITLE", "Love Shack"), ("ARTIST", "The B-52's")], level=30),
        matroska_tag([("TITLE", "Cosmic Thing")], level=50),
    ]


def _members(items: list[dict[str, Any]]) -> set[str]:
    return {str(member["path"]) for item in items for member in item.get("members", [])}


def _index(service: Any, policy: str) -> vt.VideoTrackIndex:
    return vt.VideoTrackIndex(service.session_factory, policy=policy)


# -- the reader ------------------------------------------------------------------------------


def test_the_matroska_reader_serves_both_formats_and_names_the_video_codec(
    tmp_path: Path,
) -> None:
    video = write_matroska(tmp_path / "clip.mkv", video=True)
    webm = write_matroska(tmp_path / "clip.webm", doc_type="webm", video=True)
    audio = write_matroska(tmp_path / "song.mka")
    broken = tmp_path / "broken.mkv"
    broken.write_bytes(b"\x1a\x45\xdf\xa3" + b"\xff" * 64)

    reader = vt.VIDEO_TRACK_READERS["matroska"]
    assert vt.VIDEO_TRACK_READERS["webm"] is reader
    assert vt.reader_for(str(video)) is vt.reader_for(str(webm)) is vt.reader_for(str(audio))
    assert vt.reader_for(str(audio)) is reader
    assert vt.video_reader_suffixes(read_only=True) == frozenset({".mka", ".mkv", ".webm"})
    assert "matroska_contains_video" in vt.VIDEO_FINDING_CODES
    assert vt.read_video_tracks(str(video)) == vt.VideoTrackFacts(True, ("V_UNCOMPRESSED",))
    assert vt.read_video_tracks(str(webm)) == vt.VideoTrackFacts(True, ("V_UNCOMPRESSED",))
    assert vt.read_video_tracks(str(audio)) == vt.VideoTrackFacts(False)
    # Tracks that cannot be read give no verdict (the file is compared as before).
    assert vt.read_video_tracks(str(broken)) is None


def test_under_include_only_the_read_only_formats_are_decided_in_sql(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    named: dict[str, Path] = {}
    for name, findings in (
        # A Matroska video under an .mp3 name: its stored audit names it.
        ("misnamed.mp3", '[{"code":"matroska_contains_video","severity":"attention"}]'),
        ("clip.m4a", '[{"code":"mp4_contains_video","severity":"attention"}]'),
        ("concert.mkv", None),
        ("video.mp4", None),
    ):
        path = tmp_path / name
        path.write_bytes(b"\0" * 64)
        named[name] = path
        identity = path.stat()
        with factory.begin() as session:
            record = InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            if findings is not None:
                session.execute(
                    text(
                        "UPDATE inventory_records SET audio_integrity_findings = :f WHERE id = :i"
                    ),
                    {"f": findings, "i": record.id},
                )
    # Remembered checks found a video in the .mkv and the .mp4.
    checks = FileCheckMemory(factory, may_store=True)
    for name in ("concert.mkv", "video.mp4"):
        path = named[name]
        checks.remember(
            str(path), vt.CHECK_KIND, vt.VideoTrackFacts(True).document(), identity_of(str(path))
        )
    checks.flush()

    def listed(policy: str) -> set[str]:
        condition = vt.VideoTrackIndex(factory, policy=policy).stored_condition()
        assert condition is not None
        with factory() as session:
            rows = session.execute(
                text(f"SELECT path FROM inventory_records WHERE {condition}")  # nosec B608
            ).all()
        return {Path(str(row[0])).name for row in rows}

    assert listed("leave_out") == set(named)
    assert listed("include") == {"misnamed.mp3", "concert.mkv"}
    assert "LIKE '%.webm'" in vt.video_track_sql(read_only=True)


# -- Duplicates ----------------------------------------------------------------------------------


def test_a_music_video_is_never_grouped_or_removable(library) -> None:  # noqa: F811
    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    video = write_matroska(folder / "Love Shack (video).mkv", video=True, tags=_tags())
    shutil.copy2(video, folder / "Love Shack (video) copy.mkv")
    audio = write_matroska(folder / "Love Shack.mka", tags=_tags())
    shutil.copy2(audio, folder / "Love Shack copy.mka")
    service.scan(roots=[music])
    # The video shares the audio's title, artist and acoustic fingerprint.
    _fingerprint(service, [video, audio, folder / "Love Shack copy.mka"], "f" * 64)

    groups = _copies(_audit(service))
    members = {member["path"] for group in groups for member in group["members"]}
    assert members == {str(audio), str(folder / "Love Shack copy.mka")}
    assert not [path for path in _members(_audit(service)) if path.endswith(".mkv")]

    rows = load_rows(
        service.session_factory, paths=[video, audio], videos=_index(service, "leave_out")
    )
    assert [Path(row.path).name for row in rows] == ["Love Shack.mka"]


def test_under_include_a_matroska_or_webm_video_still_stays_out(library) -> None:  # noqa: F811
    """Such a file remains a read-only row: Include brings back MP4 videos, not these."""

    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    mkv = write_matroska(folder / "Love Shack (video).mkv", video=True, tags=_tags())
    webm = write_matroska(
        folder / "Love Shack (clip).webm", doc_type="webm", video=True, tags=_tags()
    )
    m4a = folder / "Love Shack (video).m4a"
    m4a.write_bytes(with_video_track(mp4_aac_bytes(seconds=10.4, kbps=96, title="Love Shack")))
    copies = {path: path.with_name(f"{path.stem} copy{path.suffix}") for path in (mkv, webm, m4a)}
    for source, copy in copies.items():
        shutil.copy2(source, copy)
    service.update_settings({"duplicate_copies_video_tracks": "include"})
    service.scan(roots=[music])
    matroska = {str(mkv), str(copies[mkv]), str(webm), str(copies[webm])}
    _fingerprint(service, [mkv, copies[mkv], webm, copies[webm]], "a" * 64)
    _fingerprint(service, [m4a, copies[m4a]], "b" * 64)

    # The comparison groups the identical MP4 videos, as before 0.8.61, and none of the others.
    result = service.audit_duplicate_copies(statuses=["copies", "keep_separate", "unproven"])
    (group,) = _copies(result["items"])
    assert {member["path"] for member in group["members"]} == {str(m4a), str(copies[m4a])}
    assert not matroska & _members(result["items"])
    left = result["video_tracks"]
    assert left["setting"] == "include" and left["left_out"] == 4
    assert {entry["path"] for entry in left["files"]} == matroska
    assert "4 files with a video track were left out" in left["line"]
    rows = load_rows(service.session_factory, videos=_index(service, "include"))
    assert not matroska & {row.path for row in rows}

    # A removal that names them refuses them and removes nothing.
    plan = service.preview_duplicate_copies_removal(paths=[mkv, copies[mkv]])
    assert not plan.get("confirmation_id") and not plan["groups"]
    assert {(item["path"], item["reason"]) for item in plan["refused_files"]} == {
        (str(mkv), "video_track"),
        (str(copies[mkv]), "video_track"),
    }
    with pytest.raises(ValueError):
        service.execute_duplicate_copies_removal(paths=[mkv, copies[mkv]], confirmation_id="0" * 64)

    # The look-alikes view lists the MP4 pair only, in SQL and after reading.
    listed = service.list_duplicates()
    assert listed["count"] == 1
    assert {str(member["path"]) for member in listed["items"][0]["members"]} == {
        str(m4a),
        str(copies[m4a]),
    }
    analysis = DuplicateAnalysisService(service.session_factory, video_tracks="include")
    assert analysis.count_groups() == 1
    assert all(path.is_file() for path in (*copies, *copies.values()))


def test_only_matroska_files_with_video_are_left_out(library) -> None:  # noqa: F811
    service, music = library
    audio = write_matroska(music / "track.mka", tags=_tags())
    webm = write_matroska(music / "clip.webm", doc_type="webm", video=True, tags=_tags())
    service.scan(roots=[music])
    for policy in ("leave_out", "include"):
        index = _index(service, policy)
        rows = load_rows(service.session_factory, videos=index)
        assert [Path(row.path).name for row in rows] == ["track.mka"], policy
        assert not index.is_video(rows[0])
        assert [entry.path for entry in index.left_out()] == [str(webm)]
        assert json.dumps(index.document())
    # A record whose file is gone keeps its row (a removed copy waiting in recovery).
    audio.unlink()
    assert [
        Path(row.path).name
        for row in load_rows(
            service.session_factory,
            paths=[audio],
            include_unavailable=True,
            videos=_index(service, "include"),
        )
    ] == ["track.mka"]
    assert webm.exists()


# -- T0994: no verdict is not "no video" -------------------------------------------------------


def _failing_reads(monkeypatch: pytest.MonkeyPatch, *names: str) -> list[str]:
    """``read_video_tracks`` fails (a transient read failure) for the files named ``names``."""

    failed: list[str] = []
    real = vt.read_video_tracks

    def read(path: str, **options: Any) -> vt.VideoTrackFacts | None:
        if Path(path).name in names:
            failed.append(path)
            return None
        return real(path, **options)

    monkeypatch.setattr(vt, "read_video_tracks", read)
    return failed


@pytest.mark.parametrize("policy", ["include", "leave_out"])
def test_a_matroska_file_whose_tracks_cannot_be_read_is_left_out_until_checked(
    library,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    policy: str,
) -> None:
    """T0994 (low): a Matroska or WebM file whose tracks cannot be read has no verdict. It is
    left out until it can be checked, under either setting, the comparison says so in plain
    words and counts it apart, and a removal that names it refuses it."""

    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    song = write_matroska(folder / "Love Shack.mka", tags=_tags())
    copy = folder / "Love Shack copy.mka"
    shutil.copy2(song, copy)
    service.update_settings({"duplicate_copies_video_tracks": policy})
    service.scan(roots=[music])
    failed = _failing_reads(monkeypatch, copy.name)

    result = service.audit_duplicate_copies(statuses=["copies", "keep_separate", "unproven"])
    assert failed and str(copy) not in _members(result["items"])
    left = result["video_tracks"]
    assert (left["left_out"], left["unknown"]) == (1, 1)
    assert left["files"][0]["path"] == str(copy) and left["files"][0]["unknown"] is True
    assert "could not be checked for a video track" in left["line"]
    assert "left out until it can be read" in left["line"]

    plan = service.preview_duplicate_copies_removal(paths=[song, copy])
    assert not plan.get("confirmation_id") and not plan["groups"]
    ((path, reason),) = [(item["path"], item["reason"]) for item in plan["refused_files"]]
    assert (path, reason) == (str(copy), "video_track_unknown")
    assert song.is_file() and copy.is_file()


def test_a_removal_needs_a_verdict_and_its_reread_never_turns_unknown_into_no_video(
    library,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T0994 (low): under Leave out, an M4A copy whose track list cannot be read on the
    removal's own re-read is refused, in the plan and in the batches, even after a comparison
    grouped it."""

    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    first = folder / "Love Shack.m4a"
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_bytes(mp4_aac_bytes(seconds=10.4, kbps=96, title="Love Shack"))
    second = folder / "Love Shack copy.m4a"
    shutil.copy2(first, second)
    service.scan(roots=[music])
    assert service._settings().duplicate_copies_video_tracks == "leave_out"
    (group,) = _copies(_audit(service))
    assert {member["path"] for member in group["members"]} == {str(first), str(second)}

    vt.clear_video_track_memory()
    clear_audit_memory()
    _failing_reads(monkeypatch, second.name)
    plan = service.preview_duplicate_copies_removal(paths=[first, second])
    assert not plan.get("confirmation_id") and not plan["groups"]
    assert [(item["path"], item["reason"]) for item in plan["refused_files"]] == [
        (str(second), "video_track_unknown")
    ]
    batches = service.preview_duplicate_copies_batches([first, second])
    assert (batches["video_tracks"]["left_out"], batches["video_tracks"]["unknown"]) == (1, 1)
    assert batches["files_removed"] == 0 and not batches["confirmation_id"]
    assert first.is_file() and second.is_file()


def test_the_note_names_the_files_left_out_unchecked() -> None:
    from beatneat.ui.duplicates_presenter import video_note_text, video_tracks_unknown

    assert vt.left_out_line(1) == "1 file with a video track was left out; it stays in Library."
    assert vt.left_out_line(3, 1).startswith("2 files with a video track were left out")
    assert "1 file could not be checked for a video track" in vt.left_out_line(3, 1)
    assert vt.left_out_line(2, 2).startswith("2 files could not be checked")
    assert video_tracks_unknown({"video_tracks": {"unknown": 2}}) == 2
    assert video_tracks_unknown({"summary": {"video_tracks": {"unknown": 1}}}) == 1
    assert "left out until it can be read" in video_note_text(1, 1)
    assert video_note_text(2).startswith("2 files with a video track were left out")


@pytest.mark.parametrize("policy", ["include", "leave_out"])
def test_the_exact_byte_check_never_groups_a_matroska_video(
    library,  # noqa: F811
    policy: str,
) -> None:
    """T0994 (medium): the read-only exact-byte check (by fingerprint digest or named files)
    applies the shared filter, so two identical .mkv videos are never an exact duplicate group,
    under either setting; identical audio copies still are."""

    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    video = write_matroska(folder / "Love Shack (video).mkv", video=True, tags=_tags())
    video_copy = folder / "Love Shack (video) copy.mkv"
    shutil.copy2(video, video_copy)
    audio = write_matroska(folder / "Love Shack.mka", tags=_tags())
    audio_copy = folder / "Love Shack copy.mka"
    shutil.copy2(audio, audio_copy)
    service.update_settings({"duplicate_copies_video_tracks": policy})
    service.scan(roots=[music])
    _fingerprint(service, [video, video_copy], "c" * 64)

    by_paths = service.verify_duplicates(paths=[video, video_copy])
    by_digest = service.verify_duplicates("c" * 64)
    for result in (by_paths, by_digest):
        assert result["exact_groups"] == [] and result["hashed_members"] == 0
        assert sorted(result["left_out_video_paths"]) == sorted([str(video), str(video_copy)])
    (group,) = service.invoke("duplicates.verify", {"paths": [str(audio), str(audio_copy)]})[
        "exact_groups"
    ]
    assert sorted(group["members"]) == sorted([str(audio), str(audio_copy)])
    assert all(path.is_file() for path in (video, video_copy, audio, audio_copy))


@pytest.mark.parametrize("policy", ["include", "leave_out"])
def test_look_alikes_pages_and_counts_agree_with_unchecked_videos(
    library,  # noqa: F811
    policy: str,
) -> None:
    """T0994 (medium): the look-alikes view decides the unchecked videos before SQL pages its
    groups and limits their members. A first group of two unchecked .mkv videos no longer leaves
    page 1 empty while the count says a group exists, and a member cap no longer hides a group's
    audio copies behind its videos."""

    service, music = library
    folder = music / "Main Library" / "B-52s" / "Cosmic Thing"
    videos = [
        write_matroska(folder / f"A{number} (video).mkv", video=True, tags=_tags())
        for number in (1, 2, 3)
    ]
    capped = [write_matroska(folder / f"Z{number} Song.mka", tags=_tags()) for number in (1, 2)]
    plain = [write_matroska(folder / f"B{number} Other.mka", tags=_tags()) for number in (1, 2)]
    service.update_settings({"duplicate_copies_video_tracks": policy})
    service.scan(roots=[music])
    # Group "a": two videos only. Group "b": two audio copies. Group "c": a video, then audio.
    _fingerprint(service, videos[:2], "a" * 64)
    _fingerprint(service, plain, "b" * 64)
    _fingerprint(service, [videos[2], *capped], "c" * 64)
    vt.clear_video_track_memory()

    analysis = DuplicateAnalysisService(service.session_factory, video_tracks=policy)
    assert analysis.count_groups() == 2
    (first,) = analysis.list_groups(limit=1, offset=0)
    (second,) = analysis.list_groups(limit=1, offset=1)
    assert first.fingerprint_digest == "b" * 64 and second.fingerprint_digest == "c" * 64
    assert analysis.list_groups(limit=1, offset=2) == ()
    # The member cap holds the group's two audio copies, not the video before them.
    (group,) = analysis.list_groups(limit=1, offset=1, member_limit=2)
    assert [member.path for member in group.members] == capped
    assert group.total_members == 2 and not group.members_truncated
    listed = service.list_duplicates(limit=1, offset=0, member_limit=2)
    assert listed["total"] == 2 and listed["count"] == 1
    assert {str(member["path"]) for member in listed["items"][0]["members"]} == {
        str(path) for path in plain
    }
