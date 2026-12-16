"""0.7.41: discovery inventories every registry format and still skips unsupported audio."""

from __future__ import annotations

from pathlib import Path

from beatneat.audio.formats import SUPPORTED_MEDIA_EXTENSIONS
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_media_files


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def test_discovery_includes_every_supported_extension_in_any_letter_case(tmp_path: Path) -> None:
    expected = {
        _touch(tmp_path / f"track{index}{suffix.upper() if index % 2 else suffix}")
        for index, suffix in enumerate(SUPPORTED_MEDIA_EXTENSIONS)
    }
    for unsupported in ("song.shn", "song.tta", "cover.jpg", "album.cue"):
        _touch(tmp_path / unsupported)
    hex_id = "0123456789abcdef0123456789abcdef"
    _touch(tmp_path / f".song.{hex_id}.stage.flac")
    _touch(tmp_path / f"song.{hex_id}.undo-stage.ogg")

    discovered = set(
        discover_media_files(OperationScope(roots=(ScanRoot(tmp_path, recursive=False),)))
    )

    assert discovered == expected
    assert {".flac", ".ogg", ".opus"} <= {path.suffix.casefold() for path in discovered}
