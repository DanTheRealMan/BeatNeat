"""0.9.9: Repair files never calls a FLAC complete whose audio frames are damaged.

A changed byte in a frame mostly decodes without a word: FFmpeg gives wrong samples in the right
number. The file's MD5 shows it, and without a fitting MD5 the checksum of each frame does. Real
FFmpeg and synthetic audio, no mocks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v08xd_audio_repairs import _service

from beatneat.audio.flac_rebuild import frames_pass, inspect_flac_source

pytestmark = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")


def _with_checksum(data: bytes, checksum: bytes) -> bytes:
    """STREAMINFO's MD5 replaced: 4 bytes of marker, 4 of header and 18 before its 16."""

    assert data[:4] == b"fLaC" and len(checksum) == 16
    return data[:26] + checksum + data[42:]


def _quietly_damaged(folder: Path, data: bytes, wanted: int = 6) -> list[Path]:
    """Copies with one changed byte that FFmpeg decodes in full and without a word, but wrongly."""

    assert fx.FFMPEG is not None
    start = fx._audio_offset(data)
    found: list[Path] = []
    for number in range(1, 60):
        at = start + (len(data) - start) * number // 60
        song = fx.write(
            folder / f"{number:02}.flac", data[:at] + bytes((data[at] ^ 0x10,)) + data[at + 1 :]
        )
        facts = inspect_flac_source(song, ffmpeg=fx.FFMPEG)
        if facts.decode.clean and not facts.needs_rebuild and not facts.md5_matches:
            found.append(song)
        else:
            song.unlink()
        if len(found) == wanted:
            break
    return found


def _items(tmp_path: Path, *songs: Path) -> dict[str, Any]:
    service = _service(tmp_path)
    try:
        preview = service.preview_flac_rebuild(list(songs))
        assert preview["confirmation_id"] is None or any(
            item["status"] == "ready" for item in preview["items"]
        )
        return {Path(item["path"]).name: item for item in preview["items"]}
    finally:
        service.close()


@pytest.mark.parametrize("own_checksum", [True, False], ids=["md5_differs", "no_md5"])
def test_a_flac_with_a_changed_byte_is_not_called_complete(
    tmp_path: Path, own_checksum: bool
) -> None:
    data = fx.flac_with_tags()
    songs = _quietly_damaged(tmp_path / "Music", data)
    assert songs, "no changed byte decoded quietly"
    if not own_checksum:
        for song in songs:
            song.write_bytes(_with_checksum(song.read_bytes(), bytes(16)))
    before = {song.name: song.read_bytes() for song in songs}

    items = _items(tmp_path, *songs)

    for song in songs:
        item = items[song.name]
        assert (item["status"], item["reason"]) == ("refused", "damaged_audio_frames"), item
        assert item["facts"]["streaminfo_md5_matches"] is False
        assert song.read_bytes() == before[song.name]


@pytest.mark.parametrize("checksum", [None, bytes(16), b"\x5a" * 16], ids=["own", "none", "wrong"])
def test_a_flac_whose_frames_are_whole_still_needs_no_repair(
    tmp_path: Path, checksum: bytes | None
) -> None:
    """Some encoders write no MD5, and a tool can write a wrong one: the frames decide."""

    data = fx.flac_with_tags()
    song = fx.write(
        tmp_path / "Music" / "Harbor.flac",
        data if checksum is None else _with_checksum(data, checksum),
    )

    item = _items(tmp_path, song)["Harbor.flac"]

    assert (item["status"], item["reason"]) == ("not_needed", "frames_verify"), item


def test_only_a_file_without_a_fitting_checksum_is_decoded_again(tmp_path: Path) -> None:
    assert fx.FFMPEG is not None
    song = fx.write(tmp_path / "Harbor.flac", fx.flac_with_tags())
    facts = inspect_flac_source(song, ffmpeg=fx.FFMPEG)

    assert facts.md5_matches and frames_pass(song, facts, ffmpeg="no such program")
