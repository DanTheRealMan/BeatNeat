"""Verified changes to managed ReplayGain and native Opus R128 fields."""

from pathlib import Path

import pytest
from mutagen.id3 import ID3, TXXX
from mutagen.oggopus import OggOpus

from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.loudness_tags import read_loudness_tags, stage_loudness_copy
from beatneat.audio.media import media_audio_payload_digest
from beatneat.audio.synthetic_media import mpeg_frames, write_ogg_opus
from beatneat.audio.tag_preservation import capture
from beatneat.domain.loudness import (
    ALBUM_GAIN,
    ALBUM_MEMBERSHIP,
    TRACK_GAIN,
    LoudnessTags,
    valid_tag,
)


@pytest.mark.parametrize("name", ["R128_TRACK_GAIN", "R128_ALBUM_GAIN"])
@pytest.mark.parametrize("value", ["-32768", "32767", "+32767", "+00128", "000001", "-0", "0"])
def test_r128_accepts_only_representable_ascii_decimal_gains(name: str, value: str) -> None:
    assert valid_tag(name, value)
    assert LoudnessTags.from_document({name: value}).document() == {name: value}


@pytest.mark.parametrize(
    "value",
    ["-32769", "+32768", "+000128", "1.25", "64 dB", " 64", "64\n", "\uff11\uff12\uff18", "", 64],
)
def test_r128_rejects_nonconforming_gain_values(value: object) -> None:
    assert not valid_tag("R128_TRACK_GAIN", value)


def test_r128_gain_rounds_down_to_the_next_safe_step() -> None:
    from beatneat.domain.loudness import r128_gain_text

    assert r128_gain_text(0.005) == "1"
    assert r128_gain_text(-0.005) == "-2"
    assert r128_gain_text(-128) == "-32768"
    assert r128_gain_text(127.999) == "32767"
    for gain in (128.0, -129.0, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="gain"):
            r128_gain_text(gain)


def test_native_opus_gains_are_written_once_with_the_existing_output_gain(
    tmp_path: Path,
) -> None:
    source = write_ogg_opus(
        tmp_path / "original.opus",
        comments={"COMMENT": "Private text", TRACK_GAIN: "-4 dB", "R128_ALBUM_GAIN": "111"},
        output_gain=64,
    )
    opus = OggOpus(source)
    opus.tags["r128_track_gain"] = ["128", "64"]
    opus.save()
    before = source.read_bytes()
    expected = LoudnessTags.from_document({"R128_TRACK_GAIN": "-573"})
    stage = tmp_path / "stage.opus"
    stage_loudness_copy(
        source,
        stage,
        expected,
        clear=frozenset({TRACK_GAIN, "R128_TRACK_GAIN"}),
    )

    assert read_loudness_tags(stage, include_r128=True) == {
        "R128_TRACK_GAIN": ("-573",),
        "R128_ALBUM_GAIN": ("111",),
    }
    assert read_loudness_tags(stage) == {}
    after = OggOpus(stage)
    assert after.tags["comment"] == ["Private text"]
    staged_bytes = stage.read_bytes()
    head = staged_bytes.index(b"OpusHead")
    assert int.from_bytes(staged_bytes[head + 16 : head + 18], "little", signed=True) == 64
    assert media_audio_payload_digest(stage) == media_audio_payload_digest(source)
    assert source.read_bytes() == before


def _mp3_source(path: Path) -> Path:
    path.write_bytes(mpeg_frames(layer=3))
    id3 = ID3()
    for desc, value in (
        ("Private", "Exact text"),
        (TRACK_GAIN.lower(), "-1 dB"),
        (ALBUM_GAIN, "-4 dB"),
        (ALBUM_MEMBERSHIP, "a" * 64),
    ):
        id3.add(TXXX(encoding=3, desc=desc, text=[value]))
    id3.save(path)
    return path


def test_clear_only_removes_the_named_id3_fields(tmp_path: Path) -> None:
    source = _mp3_source(tmp_path / "original.mp3")
    stage = tmp_path / "stage.mp3"
    before = source.read_bytes()
    stage_loudness_copy(source, stage, None, clear=frozenset({TRACK_GAIN, ALBUM_MEMBERSHIP}))

    assert read_loudness_tags(stage, include_r128=True) == {ALBUM_GAIN: ("-4 dB",)}
    assert ID3(stage)["TXXX:Private"] == ID3(source)["TXXX:Private"]
    assert media_audio_payload_digest(stage) == media_audio_payload_digest(source)
    assert source.read_bytes() == before


def test_clear_that_finds_nothing_copies_the_identical_bytes(tmp_path: Path) -> None:
    source = _mp3_source(tmp_path / "original.mp3")
    stage = tmp_path / "stage.mp3"
    stage_loudness_copy(source, stage, None, clear=frozenset({"R128_ALBUM_GAIN"}))
    assert stage.read_bytes() == source.read_bytes()


def test_write_rejects_r128_for_other_containers(tmp_path: Path) -> None:
    source = _mp3_source(tmp_path / "original.mp3")
    stage = tmp_path / "stage.mp3"
    with pytest.raises(ID3WriteError, match="Opus"):
        stage_loudness_copy(source, stage, LoudnessTags.from_document({"R128_TRACK_GAIN": "0"}))
    assert not stage.exists()


def test_clear_refuses_other_fields_before_creating_a_stage(tmp_path: Path) -> None:
    source = _mp3_source(tmp_path / "original.mp3")
    stage = tmp_path / "stage.mp3"
    with pytest.raises(ID3WriteError, match="managed"):
        stage_loudness_copy(source, stage, None, clear=frozenset({"Private"}))
    assert not stage.exists()


def test_clear_rejects_a_stage_if_the_snapshot_did_not_include_a_present_field(
    tmp_path: Path,
) -> None:
    prior = _mp3_source(tmp_path / "prior.mp3")
    previous = capture(prior)
    source = _mp3_source(tmp_path / "original.mp3")
    tags = ID3(source)
    tags.add(TXXX(encoding=3, desc="R128_TRACK_GAIN", text=["0"]))
    tags.save(source)
    stage = tmp_path / "stage.mp3"
    with pytest.raises(ID3WriteError, match="staged"):
        stage_loudness_copy(
            source,
            stage,
            None,
            clear=frozenset({"R128_TRACK_GAIN"}),
            source_snapshot=previous,
        )
    assert not stage.exists()
