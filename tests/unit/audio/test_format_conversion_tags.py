"""Synthetic ID3, Vorbis and MP4 tag transfers on owned converter stages."""

from io import BytesIO
from pathlib import Path

import pytest
from mutagen.id3 import APIC, COMM, POPM, TXXX, USLT
from mutagen.wave import WAVE
from PIL import Image
from tests.unit.audio.test_format_conversion_codec import codec as codec_fixture
from tests.unit.audio.test_format_conversion_codec import pcm_source as pcm_source_fixture

from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
)

codec = codec_fixture
pcm_source = pcm_source_fixture

_ALBUM_ID = "7c4b309e-afe0-4ffa-89eb-ddc3357758a4"


@pytest.mark.parametrize("target", [ConversionTarget.FLAC, ConversionTarget.ALAC])
def test_conversion_tags_round_trip_to_other_tag_systems(
    tmp_path: Path, pcm_source: Path, codec: FfmpegCodec, target: ConversionTarget
) -> None:
    from beatneat.audio.format_conversion_tags import read_conversion_tags, write_conversion_tags

    stage_codec = FormatConversionCodec(codec=codec, fingerprints=ChromaprintAdapter())
    source = tmp_path / ".track.wav"
    source.write_bytes(pcm_source.read_bytes())
    wav = WAVE(source)
    wav.add_tags()
    tags = wav.tags
    tags.add(COMM(encoding=3, lang="eng", desc="", text=["Synthetic comment"]))
    tags.add(USLT(encoding=3, lang="eng", desc="", text="one\nline"))
    tags.add(TXXX(encoding=3, desc="WORK", text=["Synthetic work"]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=[_ALBUM_ID]))
    tags.add(TXXX(encoding=3, desc="Unmapped field", text=["other text"]))
    tags.add(POPM(email="rating@example.invalid", rating=128, count=5))
    # Leveled by 0.9.9 or before: the album mark still has its old name.
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_ALBUM_GAIN", text=["-4.00 dB"]))
    tags.add(TXXX(encoding=3, desc="MP3_CLEANER_REPLAYGAIN_ALBUM_MEMBERSHIP", text=["a" * 64]))
    picture = BytesIO()
    Image.new("RGB", (32, 20), (64, 96, 128)).save(picture, format="PNG")
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=picture.getvalue()))
    wav.save()
    stage = tmp_path / f".converted{target.suffix}"
    recipe = conversion_encoding(
        source, stage, ConversionSourceAudio(48_000, 2, 16, True), ConversionOptions(target)
    )
    stage_codec.encode(recipe, input_path=source)
    planned = read_conversion_tags(source, target)
    assert "Unmapped field" in planned.unmapped
    assert not [name for name in planned.unmapped if "MEMBERSHIP" in name]

    write_conversion_tags(stage, planned, target, cover_max_dimension=16)
    result = read_conversion_tags(stage, target)
    assert result.fields == planned.fields
    assert result.musicbrainz == planned.musicbrainz
    assert result.fields["work"] == ("Synthetic work",)
    assert result.fields["lyrics"] == ("one\nline",)
    assert result.fields["comment"] == ("Synthetic comment",)
    assert result.fields["rating"] == ("0.6",)
    assert result.fields["play count"] == ("5",)
    assert result.loudness == {
        "REPLAYGAIN_ALBUM_GAIN": ("-4.00 dB",),
        "BEATNEAT_REPLAYGAIN_ALBUM_MEMBERSHIP": ("a" * 64,),
    }
    assert result.cover is not None
    with Image.open(BytesIO(result.cover.data)) as image:
        assert image.size == (16, 10)
    assert stage_codec.verify(source, stage, recipe).method == "identical_pcm"
