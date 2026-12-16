"""The musical-tag writer stages only the planned tags and verifies the copy."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TBPM, TIT2, TKEY, TMOO, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from beatneat.audio.formats import media_backend
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.musical_tags import (
    musical_tag_write_format,
    read_musical_tags,
    stage_musical_tag_copy,
)
from beatneat.audio.synthetic_media import (
    mpeg_frames,
    write_flac,
    write_m4a,
    write_ogg_opus,
    write_ogg_vorbis,
)
from beatneat.audio.tag_preservation import capture, id3v1_trailer


def _mp3(path: Path) -> Path:
    path.write_bytes(mpeg_frames(layer=3))
    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Synthetic track"]))
    tag.add(TBPM(encoding=3, text=["99"]))
    tag.add(TKEY(encoding=3, text=["Am", "Bbm"]))
    tag.add(TXXX(encoding=3, desc="Private", text=["First", "Second"]))
    tag.save(path, v1=2)
    return path


def test_mp3_only_writes_bpm_and_preserves_the_exact_unselected_tags(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "track.mp3")
    stage = tmp_path / "temp.stage"
    original = source.read_bytes()

    assert read_musical_tags(source) == {"bpm": ("99",), "initial_key": ("Am", "Bbm")}
    assert stage_musical_tag_copy(source, stage, bpm=123, source_snapshot=capture(source)) == stage

    expected = {"bpm": ("123",), "initial_key": ("Am", "Bbm")}
    assert read_musical_tags(stage, capture(stage, ".mp3")) == expected
    assert ID3(stage)["TXXX:Private"].text == ["First", "Second"]
    assert id3v1_trailer(stage, strict=True) == id3v1_trailer(source, strict=True)
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("ext", "factory", "reader"),
    [
        (".flac", write_flac, FLAC),
        (".ogg", write_ogg_vorbis, OggVorbis),
        (".opus", write_ogg_opus, OggOpus),
    ],
)
def test_vorbis_writes_the_key_and_keeps_conflicting_tempo_and_unknown_tags(
    tmp_path: Path, ext: str, factory: Any, reader: Any
) -> None:
    source = factory(tmp_path / f"track{ext}", comments={})
    audio = reader(source)
    if audio.tags is None:
        audio.add_tags()
    audio.tags.extend(
        [
            ("bPm", "100.2"),
            ("BPM", "unknown"),
            ("PRIVATE", "A"),
            ("PRIVATE", "B"),
            ("INITIALKEY", "9A"),
        ]
    )
    audio.save()
    stage = tmp_path / "temp.stage"
    original = source.read_bytes()

    assert read_musical_tags(source) == {"bpm": ("100.2", "unknown")}
    assert stage_musical_tag_copy(source, stage, initial_key="F#m") == stage

    assert read_musical_tags(stage, capture(stage, ext)) == {
        "bpm": ("100.2", "unknown"),
        "initial_key": ("F#m",),
    }
    assert reader(stage).tags["private"] == ["A", "B"]
    assert reader(stage).tags["initialkey"] == ["9A"]
    assert source.read_bytes() == original


def test_mp4_uses_native_atoms_and_keeps_other_tags(tmp_path: Path) -> None:
    source = write_m4a(tmp_path / "track.m4a", title="Synthetic track")
    audio = MP4(source)
    audio.tags["tmpo"] = [99]
    audio.tags["----:com.apple.iTunes:initialkey"] = [MP4FreeForm(b"Am")]
    audio.tags["----:com.apple.iTunes:INITIALKEY"] = [MP4FreeForm(b"9A")]
    audio.tags["----:com.apple.iTunes:PRIVATE"] = [MP4FreeForm(b"A"), MP4FreeForm(b"B")]
    audio.save()
    stage = tmp_path / "temp.stage"
    original = source.read_bytes()

    assert read_musical_tags(source) == {"bpm": ("99",), "initial_key": ("Am",)}
    assert stage_musical_tag_copy(source, stage, bpm=120, initial_key="F#") == stage

    staged = MP4(stage)
    assert staged.tags["tmpo"] == [120]
    assert staged.tags["----:com.apple.iTunes:initialkey"] == [MP4FreeForm(b"F#")]
    assert staged.tags["----:com.apple.iTunes:INITIALKEY"] == [MP4FreeForm(b"9A")]
    assert staged.tags["----:com.apple.iTunes:PRIVATE"] == [MP4FreeForm(b"A"), MP4FreeForm(b"B")]
    fmt = musical_tag_write_format(source)
    assert fmt is not None
    digest = media_backend(fmt).audio_payload_digest
    assert digest(stage) == digest(source)
    assert source.read_bytes() == original


def test_mp4_without_a_metadata_list_can_get_its_first_musical_tag(tmp_path: Path) -> None:
    source = write_m4a(tmp_path / "no-tags.m4a")
    stage = tmp_path / "temp.stage"
    assert read_musical_tags(source) == {}
    stage_musical_tag_copy(source, stage, initial_key="Eb")
    assert read_musical_tags(stage, capture(stage, ".m4a")) == {"initial_key": ("Eb",)}


@pytest.mark.parametrize("version", [3, 4])
def test_add_mood_in_the_existing_mp3_tag_version(tmp_path: Path, version: int) -> None:
    source = _mp3(tmp_path / "track.mp3")
    tag = ID3(source, translate=False)
    tag.save(source, v2_version=version, v23_sep=None)
    before = source.read_bytes()
    destination = tmp_path / "copy.stage"
    stage_musical_tag_copy(source, destination, mood="Calm")
    actual = ID3(destination, translate=False)
    assert actual.version[1] == version
    key = "TMOO" if version == 4 else "TXXX:MOOD"
    assert actual[key].text == ["Calm"]
    assert actual["TBPM"].text == ["99"]
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "alias", [TMOO(text=["A chosen mood"]), TXXX(desc="Mood", text=["A chosen mood"])]
)
def test_existing_id3_mood_refuses_before_staging(tmp_path: Path, alias: Any) -> None:
    source = _mp3(tmp_path / "track.mp3")
    tag = ID3(source)
    tag.add(alias)
    tag.save(source, v2_version=4)
    destination = tmp_path / "copy.stage"
    with pytest.raises(ID3WriteError, match="already has a mood"):
        stage_musical_tag_copy(source, destination, mood="Calm")
    assert not destination.exists()


def test_blank_vorbis_mood_can_be_filled_and_then_cannot_be_replaced(tmp_path: Path) -> None:
    source = write_flac(tmp_path / "track.flac", comments={"MOOD": "  ", "PRIVATE": "Preserve"})
    destination = tmp_path / "copy.flac"
    stage_musical_tag_copy(source, destination, mood="Upbeat")
    assert read_musical_tags(destination, include_mood=True)["mood"] == ("Upbeat",)
    assert FLAC(destination).tags["PRIVATE"] == ["Preserve"]
    with pytest.raises(ID3WriteError, match="already has a mood"):
        stage_musical_tag_copy(destination, tmp_path / "second.flac", mood="Melancholy")


def test_existing_mixed_case_mp4_mood_refuses_before_staging(tmp_path: Path) -> None:
    source = write_m4a(tmp_path / "track.m4a", title="Synthetic track")
    audio = MP4(source)
    audio.tags["----:com.apple.iTunes:Mood"] = [MP4FreeForm(b"An existing mood")]
    audio.save()
    destination = tmp_path / "copy.stage"
    with pytest.raises(ID3WriteError, match="already has a mood"):
        stage_musical_tag_copy(source, destination, mood="Calm")
    assert not destination.exists()


@pytest.mark.parametrize(
    "values",
    [{}, {"bpm": True}, {"bpm": 0}, {"bpm": 1000}, {"bpm": 120.5}, {"initial_key": "Am;B"}],
)
def test_invalid_values_refuse_before_creating_a_copy(
    tmp_path: Path, values: dict[str, Any]
) -> None:
    source = _mp3(tmp_path / "track.mp3")
    stage = tmp_path / "temp.stage"
    with pytest.raises(ID3WriteError):
        stage_musical_tag_copy(source, stage, **values)
    assert not stage.exists()


def test_mislabeled_or_unsupported_formats_have_no_write_authority(tmp_path: Path) -> None:
    bad = write_m4a(tmp_path / "other-codec.mp3")
    unsupported = tmp_path / "audio.wav"
    unsupported.write_bytes(b"synthetic bytes")
    stage = tmp_path / "temp.stage"
    assert musical_tag_write_format(unsupported) is None
    for source in (bad, unsupported):
        with pytest.raises(ID3WriteError):
            stage_musical_tag_copy(source, stage, bpm=120)
        assert not stage.exists()


def test_existing_destination_is_preserved(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "track.mp3")
    stage = tmp_path / "temp.stage"
    stage.write_bytes(b"existing")
    with pytest.raises(ID3WriteError):
        stage_musical_tag_copy(source, stage, bpm=120)
    assert stage.read_bytes() == b"existing"


def test_failed_unmanaged_tag_verification_discards_only_the_created_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.audio import musical_tags

    source = write_flac(tmp_path / "track.flac", comments={"PRIVATE": "Original"})
    stage = tmp_path / "temp.stage"
    original = source.read_bytes()
    write_container = musical_tags._write_container

    def corrupt_tag(path: Path, format_key: str, values: Mapping[str, str]) -> None:
        write_container(path, format_key, values)
        audio = FLAC(path)
        audio.tags["private"] = ["Unexpected"]
        audio.save()

    monkeypatch.setattr(musical_tags, "_write_container", corrupt_tag)
    with pytest.raises(ID3WriteError, match=r"(?i)private"):
        stage_musical_tag_copy(source, stage, bpm=120)

    assert not stage.exists()
    assert source.read_bytes() == original


def test_mood_guard_checks_the_copied_bytes_even_with_an_old_snapshot(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "track.mp3")
    original_snapshot = capture(source)
    tags = ID3(source, translate=False)
    tags.add(TMOO(encoding=3, text=["Custom mood"]))
    tags.save(source, v2_version=4)
    original = source.read_bytes()
    stage = tmp_path / "mood.stage"
    with pytest.raises(ID3WriteError, match="already has a mood"):
        stage_musical_tag_copy(source, stage, mood="Calm", source_snapshot=original_snapshot)
    assert not stage.exists()
    assert source.read_bytes() == original


def test_later_bpm_stage_keeps_the_native_mood_frame(tmp_path: Path) -> None:
    source = _mp3(tmp_path / "track.mp3")
    tags = ID3(source, translate=False)
    tags.add(TMOO(encoding=3, text=["Custom mood"]))
    tags.save(source, v2_version=4)
    stage = tmp_path / "bpm.stage"
    stage_musical_tag_copy(source, stage, bpm=120)
    assert ID3(stage, translate=False)["TMOO"].text == ["Custom mood"]
    assert read_musical_tags(stage, capture(stage, ".mp3"))["bpm"] == ("120",)
