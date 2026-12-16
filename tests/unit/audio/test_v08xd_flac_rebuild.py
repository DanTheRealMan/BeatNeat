"""The FLAC repair (0.8.x, part D2), on generated files: a PADDING block the metadata chain forgot
(the Coltrane layout) is joined to the chain by moving the *last* flag (one byte changes, nothing
re-encoded); other junk before the first frame is re-encoded with the same rate, depth and
channels, keeping every comment and picture; both decode to the same samples."""

from __future__ import annotations

from pathlib import Path

import pytest
from mutagen.flac import FLAC
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.audio import tag_preservation
from beatneat.audio.flac_media import audit_flac_structure
from beatneat.audio.flac_rebuild import (
    FlacRebuildError,
    inspect_flac_source,
    rebuild_flac,
    repair_flac_metadata,
)
from beatneat.audio.lossless_codec import read_flac_streaminfo

needs_ffmpeg = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")


def _structure_findings(path: Path) -> int:
    with path.open("rb") as stream:
        return len(audit_flac_structure(stream, path.stat().st_size).findings)


@needs_ffmpeg
def test_a_forgotten_padding_block_is_joined_to_the_chain(tmp_path: Path) -> None:
    source = fx.stray_padding_flac(tmp_path / "01. Part I- Acknowledgement.flac")
    assert fx.FFMPEG is not None
    facts = inspect_flac_source(source, ffmpeg=fx.FFMPEG)

    assert facts.method == "metadata_block_repair"
    assert facts.junk_bytes == 4 + 2_048 and len(facts.stray_padding) == 1
    assert facts.structure_findings and facts.dropped_samples == 0 and facts.md5_matches
    staged = tmp_path / "staged.flac"
    result = repair_flac_metadata(source, staged, facts, ffmpeg=fx.FFMPEG)

    before, after = source.read_bytes(), staged.read_bytes()
    assert len(before) == len(after)
    assert sum(1 for left, right in zip(before, after, strict=True) if left != right) == 1
    assert result.checks["decoded_audio_identical"] and result.checks["decodes_cleanly"]
    assert _structure_findings(staged) == 0
    assert fx.decode(staged)[1] == 0
    tag_preservation.require_preserved(
        tag_preservation.capture(source),
        tag_preservation.capture(staged, ".flac"),
        tag_preservation.WriteScope(frozenset(), "test"),
        label="repaired",
    )


@needs_ffmpeg
def test_other_junk_is_reencoded_keeping_comments_and_pictures(tmp_path: Path) -> None:
    source = fx.junk_flac(tmp_path / "junk.flac")
    assert fx.FFMPEG is not None
    facts = inspect_flac_source(source, ffmpeg=fx.FFMPEG)

    assert facts.method == "re_encode" and facts.junk_bytes == 700
    staged = tmp_path / "staged.flac"
    result = rebuild_flac(source, staged, facts, ffmpeg=fx.FFMPEG, compression_level=5)

    info, original = read_flac_streaminfo(staged), read_flac_streaminfo(source)
    assert (info.sample_rate, info.channels, info.bits_per_sample) == (
        original.sample_rate,
        original.channels,
        original.bits_per_sample,
    )
    assert info.total_samples == facts.decode.sample_frames == result.decoded_samples
    assert info.md5 == facts.decode.md5
    assert all(result.checks.values()), result.checks
    rebuilt = FLAC(staged)
    assert rebuilt["TITLE"] == ["Part I- Acknowledgement"] and len(rebuilt.pictures) == 1
    assert rebuilt.tags is not None and rebuilt.tags.vendor == FLAC(source).tags.vendor  # type: ignore[union-attr]
    assert result.carried_blocks == {"vorbis_comment": 1, "picture": 1}
    assert _structure_findings(staged) == 0


@needs_ffmpeg
def test_a_repair_never_overwrites_the_staging_name(tmp_path: Path) -> None:
    source = fx.stray_padding_flac(tmp_path / "a.flac")
    assert fx.FFMPEG is not None
    facts = inspect_flac_source(source, ffmpeg=fx.FFMPEG)
    taken = tmp_path / "taken.flac"
    taken.write_bytes(b"keep")
    with pytest.raises(FlacRebuildError):
        repair_flac_metadata(source, taken, facts, ffmpeg=fx.FFMPEG)
    with pytest.raises(FlacRebuildError):
        rebuild_flac(source, taken, facts, ffmpeg=fx.FFMPEG, compression_level=5)
    assert taken.read_bytes() == b"keep"


@needs_ffmpeg
def test_a_healthy_flac_needs_no_rebuild(tmp_path: Path) -> None:
    source = fx.write(tmp_path / "fine.flac", fx.flac_with_tags())
    assert fx.FFMPEG is not None
    facts = inspect_flac_source(source, ffmpeg=fx.FFMPEG)
    assert not facts.needs_rebuild and facts.method == "re_encode" and facts.junk_bytes == 0
