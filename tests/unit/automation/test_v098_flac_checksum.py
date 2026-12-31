"""0.9.8: a FLAC whose audio does not match its own checksum is never encoded again by itself.

One damaged byte can decode to wrong samples in the right number. Encoding that audio again gives
a file with a fitting checksum, so the damage would no longer show.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_v0861_repair_on_apply import (
    FLAC_STRUCTURE,
    _candidate,
    _library_service,
    _store_audit,
)

from beatneat.audio.flac_rebuild import inspect_flac_source
from beatneat.automation.apply_repairs import _audio_unproven

needs_ffmpeg = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")


def _with_checksum(path: Path, checksum: bytes) -> Path:
    """The STREAMINFO checksum replaced: 4 bytes marker, 4 header, 18 before the 16 of the MD5."""

    data = bytearray(path.read_bytes())
    assert data[:4] == b"fLaC" and len(checksum) == 16
    data[26:42] = checksum
    path.write_bytes(data)
    return path


@needs_ffmpeg
@pytest.mark.parametrize("checksum", [b"\x5a" * 16, bytes(16)], ids=["differs", "none"])
def test_apply_leaves_a_flac_with_unproven_audio_alone(tmp_path: Path, checksum: bytes) -> None:
    track = _with_checksum(
        fx.junk_flac(tmp_path / "Music" / "The Alders" / "01. Harbor.flac"), checksum
    )
    assert fx.FFMPEG is not None
    facts = inspect_flac_source(track, ffmpeg=fx.FFMPEG)
    assert facts.method == "re_encode"
    assert facts.dropped_samples == 0 and not facts.md5_matches
    before = track.read_bytes()
    service = _library_service(tmp_path)
    with closing(service):
        candidate = _candidate(service, track, "Harbor")
        _store_audit(service, track, FLAC_STRUCTURE)
        preview = service.preview_review_apply(track, candidate)
        assert not (preview.get("repairs") or {}).get("steps")
        assert "does not match the checksum" in str(preview)
        # The tool still offers it, says what is wrong, and waits for the person's choice.
        (item,) = service.preview_flac_rebuild([track])["items"]
        assert item["status"] == "needs_choice"
        assert "may already be damaged" in item["plan"]["message"]
    assert track.read_bytes() == before


@needs_ffmpeg
def test_apply_still_encodes_a_flac_whose_audio_is_proven(tmp_path: Path) -> None:
    track = fx.junk_flac(tmp_path / "Music" / "The Alders" / "02. Lantern.flac")
    service = _library_service(tmp_path)
    with closing(service):
        candidate = _candidate(service, track, "Lantern")
        _store_audit(service, track, FLAC_STRUCTURE)
        preview = service.preview_review_apply(track, candidate)
        (step,) = preview["repairs"]["steps"]
        assert step["plan"]["method"] == "re_encode"


def test_a_metadata_repair_needs_no_checksum() -> None:
    assert not _audio_unproven({"method": "metadata_block_repair", "streaminfo_md5_matches": False})
    assert _audio_unproven({"method": "re_encode"})
