"""0.8.62: ``matroska_media.has_only_audio_tracks``, which decides which .webm and .mkv files are
proposed the .mka name (``matroska_rename_to_mka``).

True only when every track is audio; False for a video, subtitle or other track; None when the
tracks cannot be read. Synthetic files from the branch's EBML writer
(``audio/synthetic_media.matroska_bytes``) and, where ``MP3_CLEANER_MATROSKA_TEST_FILES`` names
a folder holding them, the pinned files of ``tests/fixtures/matroska/manifest.json``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from tests.unit.audio.test_v0862_matroska_tools import _pinned

from beatneat.audio import matroska_media
from beatneat.audio.matroska_media import has_only_audio_tracks, has_video_track
from beatneat.audio.synthetic_media import matroska_bytes, write_matroska


@pytest.mark.parametrize(
    ("name", "options", "expected"),
    [
        ("song.mka", {}, True),
        ("song.webm", {"doc_type": "webm"}, True),
        ("two.mka", {"second_audio": True}, True),
        ("crc.mkv", {"crc": True}, True),
        ("video.mkv", {"video": True}, False),
        ("video.webm", {"doc_type": "webm", "video": True}, False),
        ("subtitles.mkv", {"subtitle": True}, False),
        ("both.mkv", {"video": True, "subtitle": True}, False),
    ],
)
def test_every_track_must_be_audio(
    tmp_path: Path, name: str, options: dict[str, object], expected: bool
) -> None:
    path = write_matroska(tmp_path / name, **options)
    assert has_only_audio_tracks(path) is expected
    # The Duplicates exclusion is unchanged: subtitles alone are no video.
    assert has_video_track(path) is bool(options.get("video"))


def test_the_subtitle_track_is_a_real_text_track(tmp_path: Path) -> None:
    path = write_matroska(tmp_path / "subtitles.mkv", subtitle=True)
    kinds = [track.kind for track in matroska_media.read_file(path).tracks]
    codecs = [track.codec for track in matroska_media.read_file(path).tracks]
    assert kinds == [2, 0x11]
    assert codecs == ["A_PCM/INT/LIT", "S_TEXT/UTF8"]


def test_unreadable_tracks_are_none(tmp_path: Path) -> None:
    missing = tmp_path / "missing.webm"
    assert has_only_audio_tracks(missing) is None
    other = tmp_path / "not-matroska.mkv"
    other.write_bytes(b"ID3" + bytes(64))
    assert has_only_audio_tracks(other) is None
    header_only = tmp_path / "header-only.webm"
    data = matroska_bytes(doc_type="webm")
    header_only.write_bytes(data[:40])
    assert has_only_audio_tracks(header_only) is None
    # A Segment without a Tracks element (its ID made an unknown one; the first occurrence of
    # the ID is the SeekHead's entry, the second the element): the tracks cannot be told.
    tracks_id = b"\x16\x54\xae\x6b"
    at = data.index(tracks_id, data.index(tracks_id) + 1)
    no_tracks = tmp_path / "no-tracks.mka"
    no_tracks.write_bytes(data[:at] + b"\x1f\x43\xb6\x76" + data[at + 4 :])
    assert has_only_audio_tracks(no_tracks) is None


def test_a_changed_file_is_read_again(tmp_path: Path) -> None:
    path = write_matroska(tmp_path / "song.mkv")
    assert has_only_audio_tracks(path) is True
    replaced = tmp_path / "replacement.mkv"
    write_matroska(replaced, video=True, seconds=2.0)
    os.replace(replaced, path)
    assert has_only_audio_tracks(path) is False


@pytest.mark.parametrize(
    "pinned", _pinned() or [None], ids=lambda item: item[0].name if item else "none"
)
def test_the_pinned_files(pinned: tuple[Path, str] | None) -> None:
    """The manifest's audio files (``write``) are audio only; its video files (``read_only``:
    the Matroska test suite, DivX video with MP3 audio, one with subtitle tracks) and its damaged
    file (``refused``) never are. Read in place: the check only reads."""

    if pinned is None:
        pytest.skip("MP3_CLEANER_MATROSKA_TEST_FILES names no folder with the pinned files")
    source, expect = pinned
    before = source.stat()
    found = has_only_audio_tracks(source)
    after = source.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    if expect == "write":
        assert found is True
    else:
        assert found is not True
        if expect == "read_only":
            assert found is False
