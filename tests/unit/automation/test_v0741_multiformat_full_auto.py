"""0.7.41: Full Auto writes a FLAC or Ogg Vorbis source end to end on the synthetic seed.

The source's tags, front cover and standardized name (with its own extension) are written by the
same verified transactions as an MP3, the integrity audit runs the format's structure check, and
Full Auto's item Undo restores the exact original bytes and path. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import mutagen
import pytest
from tests.unit.automation.test_v0738_roll_forward_full_auto import (
    _ONE_PIXEL_PNG,
    _file_events,
    _inventory,
    _run_full_auto,
    _service,
)

from beatneat.application.uat_seed import UAT_MEDIA_FORMATS, seed_synthetic_uat
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
)
from beatneat.cli import build_parser

_NEW_FORMATS = [media_format for media_format in UAT_MEDIA_FORMATS if media_format != "mp3"]


def _private_comment(path: Path) -> Any:
    """The seed's unmanaged marker, read with the file's own tag format."""

    tags = mutagen.File(path).tags  # type: ignore[attr-defined]
    for key in ("MP3-CLEANER-UAT", "TXXX:MP3-CLEANER-UAT"):
        value = tags.get(key)
        if value is not None:
            items = value if isinstance(value, list) else [value]
            return [str(item) for item in items]
    return None


@pytest.mark.parametrize("media_format", _NEW_FORMATS)
def test_full_auto_writes_tags_cover_and_name_and_item_undo_restores_the_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, media_format: str
) -> None:
    seeded = seed_synthetic_uat(
        tmp_path / f"mp3-cleaner-uat-v0741-{media_format}", media_format=media_format
    )
    assert seeded.source_path.suffix == f".{media_format}"
    original = seeded.source_path.read_bytes()
    audio = media_audio_payload_digest(seeded.source_path)
    service = _service(seeded, monkeypatch)
    try:
        result = _run_full_auto(service, seeded, monkeypatch)
        item = result["items"][0]

        assert result["failed_count"] == 0, item
        assert (item["outcome"], item["applied"]) == ("applied", True), item
        target = seeded.media_directory / (
            f"MP3 Cleaner UAT - Synthetic Verified Title.{media_format}"
        )
        assert item["target_path"] == str(target)
        assert target.is_file() and not seeded.source_path.exists()
        metadata = inspect_media(target).metadata
        assert metadata.title == "Synthetic Verified Title"
        assert metadata.artists == ("MP3 Cleaner UAT",)
        assert metadata.album == "Synthetic Verified Album"
        cover = read_media_embedded_front_cover(target)
        assert cover is not None and cover.data == _ONE_PIXEL_PNG
        assert metadata.artwork_count == 1
        assert _private_comment(target) == ["owned-synthetic-fixture"]
        assert media_audio_payload_digest(target) == audio
        operation_id = item["metadata_operation_id"]
        assert _file_events(service, operation_id)[-1] == "COMMITTED"
        record = _inventory(service, target)
        assert record.size_bytes == target.stat().st_size
        assert service.recovery_attention()["count"] == 0

        artwork_operations = [
            value
            for value in (item.get("artwork_operation_ids") or [item.get("artwork_operation_id")])
            if value
        ]
        undo_preview = service.preview_full_auto_item_undo(
            metadata_operation_id=operation_id, artwork_operation_ids=artwork_operations
        )
        service.execute_full_auto_item_undo(
            metadata_operation_id=operation_id,
            artwork_operation_ids=artwork_operations,
            confirmation_id=str(undo_preview["confirmation_id"]),
        )
        assert seeded.source_path.read_bytes() == original
        assert not target.exists()
    finally:
        service.close()


def test_media_formats_capability_lists_the_registry(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0741-formats")
    from beatneat.automation.service import AutomationService

    service = AutomationService.open(seeded.app_paths)
    try:
        catalog = {item["name"]: item for item in service.capabilities()["operations"]}
        assert catalog["system.media_formats"]["mutates_media"] is False
        formats = service.invoke("system.media_formats", {})
        assert formats == service.media_formats()
        keys = [item["key"] for item in formats["items"]]
        assert keys[:4] == ["mp3", "mp4", "flac", "ogg"]
        assert ".flac" in formats["extensions"] and ".ogg" in formats["extensions"]
        flac = next(item for item in formats["items"] if item["key"] == "flac")
        assert flac["lossless"] is True and flac["tag_format"] == "Vorbis comments"
        assert "CRC-16" in flac["integrity_checks"]
        assert flac["combined_tag_and_cover_rewrite"] is False
    finally:
        service.close()


def test_seed_uat_cli_offers_every_seed_format() -> None:
    parser = build_parser()
    action = next(
        action
        for subparsers in parser._subparsers._group_actions  # type: ignore[union-attr]
        for name, sub in subparsers.choices.items()  # type: ignore[union-attr]
        if name == "seed-uat"
        for action in sub._actions
        if action.dest == "media_format"
    )
    assert tuple(action.choices) == UAT_MEDIA_FORMATS  # type: ignore[arg-type]
    assert action.default == "mp3"
