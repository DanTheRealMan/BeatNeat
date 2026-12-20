"""Native M4A inspection and byte-preserving mutation integration tests."""

from __future__ import annotations

import hashlib
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    replace_artwork_in_staged_copy,
    stage_artwork_copy,
    stage_id3_copy,
)
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.audio.mp4_writer import mp4_media_payload_digest

_ONE_PIXEL_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415408d763f8cfc0f01f00050001ff89993d1d0000000049454e44ae426082"
)


def _ffmpeg() -> str:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the native M4A integration fixture")
    return executable


def _m4a_fixture(path: Path) -> Path:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(  # nosec B603
        [
            _ffmpeg(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-metadata",
            "title=Native M4A",
            "-metadata",
            "artist=MP3 Cleaner",
            "-metadata",
            "composer=Existing Composer",
            str(path),
        ],
        check=True,
        creationflags=flags,
    )
    return path


def test_m4a_metadata_stage_preserves_compressed_media_payload(tmp_path: Path) -> None:
    source = _m4a_fixture(tmp_path / "source.m4a")
    staged = tmp_path / "staged.m4a"
    before = mp4_media_payload_digest(source)

    stage_id3_copy(
        source,
        staged,
        ManagedID3Values(
            title="Verified Title",
            artist="Verified Artist",
            album_artist="Verified Artist",
            album="Verified Album",
            track_number=2,
            track_total=10,
            disc_number=1,
            disc_total=1,
            date="2026-08-19",
            genre="Rock",
            composer="Composer",
            producer="Producer",
            publisher="Publisher",
        ),
    )

    inspected = inspect_media(staged)
    assert inspected.status == "ok"
    assert inspected.metadata.title == "Verified Title"
    assert inspected.metadata.producer == "Producer"
    assert mp4_media_payload_digest(staged) == before
    assert (
        hashlib.sha256(staged.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest()
    )


def test_m4a_artwork_stage_is_readable_and_preserves_media_payload(tmp_path: Path) -> None:
    source = _m4a_fixture(tmp_path / "source.m4a")
    staged = tmp_path / "artwork.m4a"
    before = mp4_media_payload_digest(source)

    stage_artwork_copy(
        source,
        staged,
        EmbeddedArtwork(data=_ONE_PIXEL_PNG, mime_type="image/png"),
    )

    preview = read_media_embedded_front_cover(staged)
    assert preview is not None
    assert preview.data == _ONE_PIXEL_PNG
    assert mp4_media_payload_digest(staged) == before


def test_m4a_optional_credits_are_preserved_when_apply_does_not_manage_them(
    tmp_path: Path,
) -> None:
    source = _m4a_fixture(tmp_path / "source.m4a")
    staged = tmp_path / "preserved.m4a"

    stage_id3_copy(
        source,
        staged,
        ManagedID3Values(
            title="Native M4A",
            artist="MP3 Cleaner",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
        ),
    )

    assert inspect_media(staged).metadata.composer == "Existing Composer"


def test_mp4_bytes_mislabeled_as_mp3_are_not_treated_as_mp4_write_authority(
    tmp_path: Path,
) -> None:
    actual = _m4a_fixture(tmp_path / "actual.m4a")
    mislabeled_stage = tmp_path / "mislabeled.stage"
    shutil.copy2(actual, mislabeled_stage)

    with pytest.raises(ID3WriteError, match="not a verified MPEG Layer III"):
        replace_artwork_in_staged_copy(
            mislabeled_stage,
            EmbeddedArtwork(data=_ONE_PIXEL_PNG, mime_type="image/png"),
            expected_media_suffix=".mp3",
        )
