"""0.8.61: finding a video track once per file version (``application/video_tracks``).

The Duplicates comparison leaves files with a video track out (Files with a video track in
Duplicates = Leave out). It reads a file's track list only when nothing tells it yet: the stored
integrity audit's video note, this process's earlier read, or a remembered check of that file
version (``file_check_memory``). Files never checked are read many at once, with progress, and a
changed file is read again. Synthetic files only.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.application.test_v0740_mp4_integrity import mp4_bytes

from beatneat.application import video_tracks as vt
from beatneat.application.audio_integrity import mp4_video_tracks
from beatneat.application.duplicate_copies import load_rows
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository

_VIDEO = mp4_bytes((b"soun", b"mp4a"), (b"vide", b"hvc1"), media=b"\x02" * 2048)
_AUDIO = mp4_bytes((b"soun", b"mp4a"), media=b"\x03" * 2048)


@pytest.fixture(autouse=True)
def _fresh_memory() -> Iterator[None]:
    vt.clear_video_track_memory()
    yield
    vt.clear_video_track_memory()


@pytest.fixture
def factory(tmp_path: Path) -> Any:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _file(
    folder: Path, name: str, payload: bytes, factory: Any, findings: str | None = None
) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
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
                text("UPDATE inventory_records SET audio_integrity_findings = :f WHERE id = :i"),
                {"f": findings, "i": record.id},
            )
    return path


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    reads: list[str] = []
    real = vt.read_video_tracks

    def counted(path: str, **options: Any) -> vt.VideoTrackFacts | None:
        reads.append(path)
        return real(path, **options)

    monkeypatch.setattr(vt, "read_video_tracks", counted)
    return reads


def test_the_box_walk_names_the_video_tracks_and_reads_no_media(tmp_path: Path) -> None:
    import io

    assert mp4_video_tracks(io.BytesIO(_VIDEO), len(_VIDEO)) == ("H.265/HEVC",)
    assert mp4_video_tracks(io.BytesIO(_AUDIO), len(_AUDIO)) == ()
    # No moov box: the tracks are unknown, never "audio only".
    assert mp4_video_tracks(io.BytesIO(b"\0\0\0\x08free"), 8) is None
    video = tmp_path / "clip.m4a"
    video.write_bytes(_VIDEO)
    assert vt.read_video_tracks(str(video)) == vt.VideoTrackFacts(True, ("H.265/HEVC",))
    flac = tmp_path / "song.flac"
    flac.write_bytes(b"fLaC")
    assert vt.reader_for(str(flac)) is None
    assert vt.read_video_tracks(str(flac)) is None
    assert vt.read_video_tracks(str(tmp_path / "missing.m4a")) is None
    # 0.8.62 adds Matroska and WebM (tests/unit/automation/test_v0862_matroska_duplicates.py).
    assert vt.video_reader_suffixes() == frozenset(
        {".m4a", ".mp4", ".wma", ".mka", ".mkv", ".webm"}
    )


def test_a_wma_file_with_a_video_stream_is_a_video(tmp_path: Path) -> None:
    from beatneat.audio.synthetic_media import asf_bytes

    video = tmp_path / "clip.wma"
    video.write_bytes(asf_bytes(video=True))
    audio = tmp_path / "song.wma"
    audio.write_bytes(asf_bytes())
    broken = tmp_path / "broken.wma"
    broken.write_bytes(b"not an ASF header" * 4)

    assert vt.read_video_tracks(str(video)) == vt.VideoTrackFacts(True, ("Windows Media Video",))
    assert vt.read_video_tracks(str(audio)) == vt.VideoTrackFacts(False)
    assert vt.read_video_tracks(str(broken)) is None
    assert vt.stored_video_finding('[{"code":"asf_contains_video","severity":"attention"}]')


def test_a_file_version_is_read_once_and_remembered(
    tmp_path: Path, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = _file(tmp_path, "Videos/clip.m4a", _VIDEO, factory)
    audio = _file(tmp_path, "Music/song.m4a", _AUDIO, factory)
    _file(tmp_path, "Music/song.mp3", b"ID3" + bytes(64), factory)
    reads = _counting(monkeypatch)
    rows = load_rows(factory)

    first = vt.VideoTrackIndex(factory, may_store=True)
    kept = first.leave_out(rows)

    assert [row.path for row in kept] == sorted(
        (str(audio), str(tmp_path / "Music" / "song.mp3")), key=str.casefold
    )
    assert [entry.path for entry in first.left_out()] == [str(video)]
    assert sorted(reads) == sorted([str(video), str(audio)])  # the MP3 is never read
    with factory() as session:
        stored = session.execute(
            text(
                "SELECT normalized_path, result FROM file_check_memory "
                "WHERE check_kind = 'video_track' ORDER BY normalized_path"
            )
        ).all()
    assert {json.loads(result)["video"] for _path, result in stored} == {True, False}

    # The same process: its memory answers.
    reads.clear()
    assert len(vt.VideoTrackIndex(factory).leave_out(rows)) == 2
    assert not reads
    # A new process (memory cleared): the remembered checks answer, one query, no read.
    vt.clear_video_track_memory()
    again = vt.VideoTrackIndex(factory)
    assert [entry.path for entry in (again.leave_out(rows) and again.left_out())] == [str(video)]
    assert not reads and again.recalled == 2
    # A removal plan reads its files again and remembers nothing.
    plan = vt.VideoTrackIndex(factory, remember=False)
    assert len(plan.leave_out(rows)) == 2
    assert sorted(reads) == sorted([str(video), str(audio)])


def test_a_changed_file_is_read_again(
    tmp_path: Path, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = _file(tmp_path, "clip.m4a", _VIDEO, factory)
    vt.VideoTrackIndex(factory, may_store=True).leave_out(load_rows(factory))
    vt.clear_video_track_memory()
    # The file was re-encoded without its video (another version, scanned again).
    clip.write_bytes(_AUDIO)
    os.utime(clip, ns=(clip.stat().st_atime_ns, clip.stat().st_mtime_ns + 10_000_000_000))
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=clip,
            size_bytes=clip.stat().st_size,
            modified_time_ns=clip.stat().st_mtime_ns,
            status="ok",
        )
    reads = _counting(monkeypatch)

    index = vt.VideoTrackIndex(factory, may_store=True)
    rows = load_rows(factory)

    assert index.leave_out(rows) == rows
    assert reads == [str(clip)] and index.recalled == 0


def test_a_stored_audit_note_decides_without_a_read_even_under_another_name(
    tmp_path: Path, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = json.dumps(
        [{"code": "mp4_contains_video", "severity": "attention", "summary": "a video track"}],
        separators=(",", ":"),
    )
    misnamed = _file(tmp_path, "clip.mp3", _VIDEO, factory, findings=note)
    reads = _counting(monkeypatch)
    index = vt.VideoTrackIndex(factory)

    assert index.leave_out(load_rows(factory)) == []
    assert [entry.path for entry in index.left_out()] == [str(misnamed)]
    assert not reads and index.stored_findings == 1
    with factory() as session:
        found = session.execute(
            text(f"SELECT path FROM inventory_records WHERE {vt.video_track_sql()}")
        ).all()
    assert [row[0] for row in found] == [str(misnamed)]


def test_include_reads_nothing_and_leaves_nothing_out(
    tmp_path: Path, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _file(tmp_path, "clip.m4a", _VIDEO, factory)
    reads = _counting(monkeypatch)
    rows = load_rows(factory)
    index = vt.VideoTrackIndex(factory, policy="include")

    assert index.leave_out(rows) == rows
    assert not index.is_video(rows[0]) and not reads
    assert index.document()["left_out"] == 0 and index.document()["line"] is None
    with pytest.raises(ValueError):
        vt.VideoTrackIndex(factory, policy="sometimes")


def test_unchecked_files_are_read_in_bulk_with_progress(
    tmp_path: Path, factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(40):
        _file(tmp_path, f"clip{number:02}.m4a", _VIDEO if number % 4 == 0 else _AUDIO, factory)
    monkeypatch.setattr(vt, "_PROGRESS_SECONDS", 0.0)
    reports: list[tuple[int, int | None, str]] = []
    index = vt.VideoTrackIndex(
        factory, progress=lambda done, total, words: reports.append((done, total, words))
    )

    kept = index.leave_out(load_rows(factory))

    assert len(kept) == 30 and len(index.left_out()) == 10
    assert reports[0][:2] == (0, 40) and reports[-1][:2] == (40, 40)
    assert reports[-1][2] == "Checking files for a video track: 40 of 40."
    assert index.read == 40


def test_a_failed_progress_report_stops_the_reads(tmp_path: Path, factory: Any) -> None:
    for number in range(30):
        _file(tmp_path, f"clip{number:02}.m4a", _AUDIO, factory)

    class Stop(Exception):
        pass

    def stop(done: int, _total: int | None, _words: str) -> None:
        if done:
            raise Stop

    with pytest.raises(Stop):
        vt.VideoTrackIndex(factory, progress=stop).leave_out(load_rows(factory))


def test_a_removed_copy_is_read_where_it_waits(tmp_path: Path, factory: Any) -> None:
    _file(tmp_path, "Music/clip.m4a", _VIDEO, factory)
    (row,) = load_rows(factory)
    recovery = tmp_path / "Recovery" / "clip.m4a"
    recovery.parent.mkdir()
    (tmp_path / "Music" / "clip.m4a").replace(recovery)
    index = vt.VideoTrackIndex(factory, remember=False)

    assert not index.is_video(row)  # nothing to read at the Library path any more
    assert index.is_video(row, at=str(recovery))


def test_the_left_out_line_is_plain_words() -> None:
    assert vt.left_out_line(0) == "No file with a video track was left out."
    assert vt.left_out_line(1) == "1 file with a video track was left out; it stays in Library."
    assert vt.left_out_line(1_200).startswith("1,200 files with a video track were left out")
    for line in (vt.left_out_line(3), vt.SETTING_LABEL):
        assert "_" not in line
