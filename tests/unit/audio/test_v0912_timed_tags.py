"""0.9.12: times in the tags of an Ogg, Opus or M4A file hold a cut, as in an MP3 or FLAC file."""

from __future__ import annotations

from pathlib import Path

import pytest
from mutagen import File as MutagenFile
from mutagen.mp4 import MP4
from tests.unit.audio.test_format_conversion_codec import codec as codec_fixture
from tests.unit.audio.test_format_conversion_codec import pcm_source as pcm_source_fixture
from tests.unit.audio.test_v0911_chapters import made as made_fixture

from beatneat.audio import tag_preservation
from beatneat.audio.trim_tags import TimedTagError, require_no_moved_times
from beatneat.domain.format_conversion import ConversionTarget

codec, made, pcm_source = codec_fixture, made_fixture, pcm_source_fixture
TARGETS = [
    ConversionTarget.FLAC,
    ConversionTarget.ALAC,
    ConversionTarget.AAC,
    ConversionTarget.OPUS,
    ConversionTarget.OGG_VORBIS,
]


def tagged(
    folder: Path,
    made: dict[ConversionTarget, bytes],
    target: ConversionTarget,
    name: str,
    text: str,
) -> Path:
    path = folder / f"song{target.suffix}"
    path.write_bytes(made[target])
    if target in {ConversionTarget.ALAC, ConversionTarget.AAC}:
        song = MP4(path)
        if song.tags is None:
            song.add_tags()
        key = "\xa9lyr" if name == "LYRICS" else f"----:com.apple.iTunes:{name}"
        song[key] = [text] if name == "LYRICS" else [text.encode()]
        song.save()
    else:
        other = MutagenFile(path)
        assert other is not None
        other[name] = [text]
        other.save()
    return path


def held(path: Path, *, cuts_start: bool, kept_seconds: float) -> str:
    tags = tag_preservation.capture(path)
    try:
        require_no_moved_times(tags, cuts_start=cuts_start, kept_seconds=kept_seconds)
    except TimedTagError as error:
        return error.code
    return ""


@pytest.mark.parametrize("target", TARGETS)
def test_lyrics_with_times_hold_a_cut_at_the_start(
    tmp_path: Path, made: dict[ConversionTarget, bytes], target: ConversionTarget
) -> None:
    song = tagged(tmp_path, made, target, "LYRICS", "[00:01.20]a line\n[00:02.00]another")
    assert held(song, cuts_start=True, kept_seconds=60) == "timed_lyrics"
    assert held(song, cuts_start=False, kept_seconds=1.5) == "timed_lyrics"
    assert held(song, cuts_start=False, kept_seconds=2.5) == ""


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("CUESHEET", "cue_sheet"),
        ("SERATO_MARKERS2", "cue_points"),
        ("SYNCEDLYRICS", "timed_lyrics"),
        ("CHAPTER001", ""),  # a FLAC and an Ogg file: moved with the cut
    ],
)
def test_other_times_hold_every_cut(
    tmp_path: Path,
    made: dict[ConversionTarget, bytes],
    target: ConversionTarget,
    name: str,
    code: str,
) -> None:
    if not code and target in {ConversionTarget.ALAC, ConversionTarget.AAC}:
        code = "chapters"
    text = {"SYNCEDLYRICS": "[00:01.20]a line", "CHAPTER001": "00:00:01.000"}.get(name, "INDEX 01")
    song = tagged(tmp_path, made, target, name, text)
    assert held(song, cuts_start=True, kept_seconds=60) == code


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("name", ["LYRICS", "SERATO_PLAYCOUNT", "MOOD"])
def test_what_holds_no_time_holds_no_cut(
    tmp_path: Path, made: dict[ConversionTarget, bytes], target: ConversionTarget, name: str
) -> None:
    song = tagged(tmp_path, made, target, name, "La la la (3:20)")
    assert held(song, cuts_start=True, kept_seconds=1) == ""


def test_seratos_own_names_in_an_m4a_hold_a_cut(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    for name, code in (("markersv2", "cue_points"), ("beatgrid", "cue_points"), ("playcount", "")):
        path = tmp_path / f"{name}.m4a"
        path.write_bytes(made[ConversionTarget.AAC])
        song = MP4(path)
        song[f"----:com.serato.dj:{name}"] = [b"application/octet-stream"]
        song.save()
        assert held(path, cuts_start=True, kept_seconds=60) == code
