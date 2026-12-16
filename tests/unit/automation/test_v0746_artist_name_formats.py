"""0.7.46: a unification writes only the artist fields, in every format's own keys, and Undo
restores the exact original bytes.

MP3 and MP2: ID3 TPE1/TPE2; M4A: MP4 \u00a9ART/aART; FLAC and Ogg Vorbis: Vorbis ARTIST/
ALBUMARTIST; APE: Artist/Album Artist; WMA: ASF Author/WM/AlbumArtist. Every other tag, the
cover and the audio payload stay. Synthetic fixtures only (the M4A needs ffmpeg).
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path
from typing import Any

import mutagen
import pytest
from mutagen.id3 import ID3

from beatneat.application.uat_seed import UAT_MEDIA_FORMATS, seed_synthetic_uat
from beatneat.audio.media import inspect_media, media_audio_payload_digest
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.service import AutomationService

CANONICAL = "MP3 CLEANER UAT"
# The keys each format stores the track artist and the album artist under.
ARTIST_KEYS: dict[str, tuple[str, str]] = {
    "mp3": ("TPE1", "TPE2"),
    "mp2": ("TPE1", "TPE2"),
    "flac": ("artist", "albumartist"),
    "ogg": ("artist", "albumartist"),
    "opus": ("artist", "albumartist"),
    "ape": ("Artist", "Album Artist"),
    "wma": ("Author", "WM/AlbumArtist"),
    "m4a": ("\u00a9ART", "aART"),
}


def _text(tags: Any, key: str) -> list[str]:
    value = tags.get(key)
    if value is None:
        return []
    items = value if isinstance(value, list) else getattr(value, "text", [value])
    return [str(item) for item in items]


def _tags(path: Path) -> Any:
    if path.suffix.casefold() in {".mp3", ".mp2"}:
        return ID3(path)  # the synthetic MP3 payload is no decodable stream
    return mutagen.File(path).tags  # type: ignore[attr-defined]


def _snapshot(path: Path) -> dict[str, list[str]]:
    tags = _tags(path)
    snapshot: dict[str, list[str]] = {}
    for key in list(tags.keys()):
        if str(key).upper().startswith(("APIC", "METADATA_BLOCK_PICTURE", "COVER ART", "COVR")):
            continue
        if str(key) in {"WM/Picture", "covr"}:
            continue
        snapshot[str(key)] = _text(tags, key)
    return snapshot


def _m4a(path: Path) -> Path:
    executable = shutil.which("ffmpeg")
    if executable is None:
        pytest.skip("ffmpeg is required for the synthetic M4A fixture")
    subprocess.run(  # nosec B603
        [
            executable,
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
            "96k",
            "-metadata",
            "title=Synthetic Source",
            "-metadata",
            "artist=MP3 Cleaner UAT",
            "-metadata",
            "album_artist=MP3 Cleaner UAT",
            "-metadata",
            "album=Synthetic Source Album",
            "-metadata",
            "genre=Synthetic",
            str(path),
        ],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return path


@pytest.mark.parametrize("media_format", [*UAT_MEDIA_FORMATS, "m4a"])
def test_unify_writes_each_formats_artist_keys_only_and_undo_restores_the_bytes(
    tmp_path: Path, media_format: str
) -> None:
    invalidate_artist_name_model_cache()
    seeded = seed_synthetic_uat(
        tmp_path / f"mp3-cleaner-uat-v0746-{media_format}",
        media_format="mp3" if media_format == "m4a" else media_format,
    )
    service = AutomationService.open(seeded.app_paths)
    try:
        source = seeded.source_path
        if media_format == "m4a":
            source = _m4a(seeded.media_directory / "Synthetic M4A Source.m4a")
            seeded.source_path.unlink()
            service.scan(selected_files=[source])
            service.scan(roots=[seeded.media_directory])
        service.update_settings(
            {
                "backup_directory": str(seeded.backup_directory),
                "path_update_mode": "keep_current",
            }
        )
        original = source.read_bytes()
        audio = media_audio_payload_digest(source)
        before = _snapshot(source)
        artist_key, album_artist_key = ARTIST_KEYS[media_format]
        assert _text(_tags(source), artist_key) == ["MP3 Cleaner UAT"]
        service.set_artist_name_override(CANONICAL)

        preview = service.preview_artist_name_unify(identity_ids=["k:mp3cleaneruat"])
        result = service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=["k:mp3cleaneruat"]
        )
        assert result["file_count"] == 1 and result["rename_count"] == 0
        after = _snapshot(source)
        metadata = inspect_media(source).metadata

        assert metadata.artists == (CANONICAL,) and metadata.album_artist == CANONICAL
        assert after[artist_key] == [CANONICAL] and after[album_artist_key] == [CANONICAL]
        unchanged = {
            key: value for key, value in before.items() if key not in {artist_key, album_artist_key}
        }
        assert {key: after.get(key) for key in unchanged} == unchanged
        assert media_audio_payload_digest(source) == audio

        undone = service.undo_artist_name_unify(result["operation_id"])
        assert undone["restored_count"] == 1
        assert source.read_bytes() == original
    finally:
        service.close()
