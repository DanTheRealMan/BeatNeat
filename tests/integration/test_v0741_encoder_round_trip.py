"""0.7.41: tag and cover writes leave real encoder output decoding to the same audio.

Each fixture is encoded by ffmpeg (FLAC, Ogg Vorbis, MP2 and WMA; ffmpeg has no Monkey's Audio
encoder), written through the staged writers, and decoded again: the decoded PCM must be
identical and ffprobe must read the written tags. Skipped when ffmpeg is not installed.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

from beatneat.application.audio_integrity import inspect_audio_integrity
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ManagedID3Values,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository

_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415408d763f8cfc0f01f00050001ff89993d1d0000000049454e44ae426082"
)
_ENCODERS = {
    ".flac": ["-c:a", "flac"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "3"],
    ".mp2": ["-c:a", "mp2", "-b:a", "192k"],
    ".wma": ["-c:a", "wmav2", "-b:a", "128k"],
}


def _ffmpeg() -> str:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the encoder round-trip fixtures")
    return executable


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603
        list(arguments),
        check=True,
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _encode(path: Path, suffix: str) -> Path:
    _run(
        _ffmpeg(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=12",
        "-ac",
        "2",
        *_ENCODERS[suffix],
        "-metadata",
        "title=Encoder Title",
        "-metadata",
        "artist=Encoder Artist",
        "-metadata",
        "comment=keep me",
        str(path),
    )
    return path


def _decoded_md5(path: Path) -> str:
    return _run(
        _ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:a", "-f", "hash", "-hash", "md5", "-"
    ).stdout.strip()


@pytest.mark.parametrize("suffix", sorted(_ENCODERS))
def test_real_encoder_output_keeps_its_decoded_audio_through_tag_and_cover_writes(
    tmp_path: Path, suffix: str
) -> None:
    source = _encode(tmp_path / f"source{suffix}", suffix)
    if inspect_media(source).status == "error":
        pytest.skip(f"this ffmpeg build produced an unreadable {suffix} fixture")
    tagged = tmp_path / f"tagged{suffix}"
    covered = tmp_path / f"covered{suffix}"

    stage_id3_copy(
        source,
        tagged,
        ManagedID3Values(
            title="Written Title",
            artist="Written Artist",
            album_artist="Written Artist",
            album="Written Album",
            track_number=7,
            track_total=9,
            disc_number=1,
            disc_total=1,
            date="2003",
            genre="Rock",
        ),
    )
    stage_artwork_copy(tagged, covered, EmbeddedArtwork(_PNG, "image/png"))

    assert _decoded_md5(covered) == _decoded_md5(source)
    metadata = inspect_media(covered).metadata
    assert (metadata.title, metadata.album, metadata.track_number) == (
        "Written Title",
        "Written Album",
        7,
    )
    cover = read_media_embedded_front_cover(covered)
    assert cover is not None and cover.data == _PNG
    probed = _run(
        shutil.which("ffprobe") or "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format_tags:stream_tags",
        "-of",
        "default=noprint_wrappers=1",
        str(covered),
    ).stdout.casefold()
    assert "written title" in probed

    identity = covered.stat()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        record = InventoryRepository(session).upsert_discovered_file(
            path=covered,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()
    result = inspect_audio_integrity(record)
    assert result.state in {"pass", "attention"}, result.findings
    assert not [item for item in result.findings if item.severity == "fail"]
