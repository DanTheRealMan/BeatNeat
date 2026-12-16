"""Pure rules of the WAV/SHN -> FLAC conversion (0.7.42)."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

import pytest

from beatneat.audio.media import is_hidden_or_staging_name
from beatneat.domain.lossless_conversion import (
    MAXIMUM_VORBIS_VALUE_CHARS,
    clean_tag_value,
    conversion_source_format,
    flac_sample_bits,
    flac_target_path,
    is_lossless_conversion_source,
    is_sidecar_name,
    lossless_sample_bits,
    staging_path,
    unsupported_codec_reason,
    vorbis_comments_from_info,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Song.wav", True),
        ("Ambrosia - Mama Frog.WAV", True),
        ("gd85-09-03d2t01.shn", True),
        ("t01.SHN", True),
        (".hidden.wav", False),
        ("song.mp3", False),
        ("song.flac", False),
        ("song.wav.txt", False),
    ],
)
def test_conversion_sources_are_wav_and_shn_by_suffix(name: str, expected: bool) -> None:
    assert is_lossless_conversion_source(name) is expected
    assert is_lossless_conversion_source(PureWindowsPath("M:/Music") / name) is expected


def test_formats_targets_and_staging_names() -> None:
    assert conversion_source_format("a.WAV") == "wav"
    assert conversion_source_format(Path("b.shn")) == "shn"
    with pytest.raises(ValueError, match="Only WAV and SHN"):
        conversion_source_format("c.mp3")
    source = Path("music") / "Ambrosia - Mama Frog in process.WAV"
    target = flac_target_path(source)
    assert target == Path("music") / "Ambrosia - Mama Frog in process.flac"
    stage = staging_path(target, "a" * 32)
    assert stage.parent == target.parent
    assert stage.name == f".Ambrosia - Mama Frog in process.{'a' * 32}.convert-stage.flac"
    # Hidden on the NAS and skipped by every Library scan.
    assert is_hidden_or_staging_name(stage.name)


def test_sidecars_are_reported_checksum_info_and_cue_files() -> None:
    assert all(is_sidecar_name(name) for name in ("show.txt", "x.MD5", "y.ffp", "z.cue"))
    assert not any(is_sidecar_name(name) for name in (".x.txt", "a.wav", "a.flac", "a.jpg"))


def test_info_tags_map_to_vorbis_comments() -> None:
    mapping = vorbis_comments_from_info(
        {
            "INAM": " Green Onions\x00",
            "IART": "Roy Buchanan",
            "IPRD": "Guitar On Fire",
            "ICRD": "1993-04-20",
            "IGNR": "Blues",
            "ITRK": "4 / 12",
            "IPRT": "9",
            "ICMT": "line one\nline two",
            "IRTD": "80",
            "IENG": "",
        }
    )
    assert dict(mapping.comments) == {
        "TITLE": "Green Onions",
        "ARTIST": "Roy Buchanan",
        "ALBUM": "Guitar On Fire",
        "DATE": "1993-04-20",
        "GENRE": "Blues",
        "TRACKNUMBER": "4",
        "TRACKTOTAL": "12",
    }
    # Comments and other INFO fields stay in the journal (no managed FLAC field).
    assert dict(mapping.unmapped) == {"ICMT": "line one line two", "IRTD": "80"}
    not_a_number = vorbis_comments_from_info({"ITRK": "side A"})
    assert not_a_number.comments == () and not_a_number.unmapped == (("ITRK", "side A"),)
    assert len(clean_tag_value("x" * 5000)) == MAXIMUM_VORBIS_VALUE_CHARS


@pytest.mark.parametrize(
    ("codec", "sample_format", "bits"),
    [
        ("pcm_s16le", "s16", 16),
        ("pcm_s24le", "s32", 24),
        ("pcm_u8", "u8", 8),
        ("shorten", "s16p", 16),
        ("shorten", "u8p", 8),
        ("pcm_f32le", "flt", None),
        ("pcm_s32le", "s32", None),
        ("adpcm_ima_wav", "s16p", None),
        ("mp3", "fltp", None),
        ("shorten", "s32p", None),
    ],
)
def test_lossless_sample_formats(codec: str, sample_format: str, bits: int | None) -> None:
    assert lossless_sample_bits(codec, sample_format=sample_format) == bits
    if bits is None:
        assert "left as it is" in unsupported_codec_reason(codec, sample_format=sample_format)


def test_eight_bit_audio_becomes_16_bit_flac() -> None:
    assert [flac_sample_bits(bits) for bits in (8, 16, 24)] == [16, 16, 24]
    assert "Floating-point" in unsupported_codec_reason("pcm_f64le")
    assert "32-bit" in unsupported_codec_reason("pcm_s32le")
    assert "not plain integer PCM" in unsupported_codec_reason("adpcm_ima_wav")
