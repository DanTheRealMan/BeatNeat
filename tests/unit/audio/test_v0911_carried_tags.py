"""0.9.11: every tag field goes to every format and back, and what stays behind has a name."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen import File as MutagenFile
from mutagen.id3 import COMM, TBPM, TENC, TMOO, TXXX, UFID
from mutagen.mp4 import MP4, MP4FreeForm
from tests.unit.audio.test_v0911_chapters import codec as codec_fixture
from tests.unit.audio.test_v0911_chapters import made as made_fixture
from tests.unit.audio.test_v0911_chapters import pcm_source as pcm_source_fixture
from tests.unit.audio.test_v0911_chapters import song

from beatneat.audio.format_conversion_tags import (
    _ID3,
    _MP4,
    _VORBIS,
    ConversionTags,
    read_conversion_tags,
    write_conversion_tags,
)
from beatneat.domain.format_conversion import ConversionTarget

codec = codec_fixture
pcm_source = pcm_source_fixture
made = made_fixture

VALUES = {
    **{name: (f"Synthetic {name}",) for name in _VORBIS.values()},
    "date": ("1989-06-01",),
    "original date": ("1979",),
    "track": ("3/12",),
    "disc": ("1/2",),
    "movement number": ("4",),
    "bpm": ("128",),
    "compilation": ("1",),
    "language": ("eng",),
    "rating": ("0.6",),
    "play count": ("5",),
}


def test_every_tag_system_knows_the_same_fields() -> None:
    assert set(_ID3.values()) == set(_VORBIS.values()) == set(_MP4.values())


@pytest.mark.parametrize("source", list(ConversionTarget))
@pytest.mark.parametrize("target", list(ConversionTarget))
def test_every_field_goes_along_and_comes_back(
    tmp_path: Path,
    made: dict[ConversionTarget, bytes],
    source: ConversionTarget,
    target: ConversionTarget,
) -> None:
    original, copy, again = (song(tmp_path, made, it) for it in (source, target, source))
    write_conversion_tags(original, ConversionTags(dict(VALUES), None, None, (), {}), source)
    planned = read_conversion_tags(original, target)
    assert planned.fields == VALUES and planned.unmapped == ()
    write_conversion_tags(copy, planned, target)
    back = read_conversion_tags(copy, source)
    assert back.fields == VALUES and back.unmapped == ()
    write_conversion_tags(again, back, source)
    assert read_conversion_tags(again, target) == planned


def mp3(path: Path, *frames: Any) -> Path:
    media = MutagenFile(path)
    if media.tags is None:
        media.add_tags()
    for frame in frames:
        media.tags.add(frame)
    media.save()
    return path


def test_what_a_field_cant_say_elsewhere_is_named(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = mp3(
        song(tmp_path, made, ConversionTarget.MP3),
        TBPM(encoding=3, text=["127.96"]),
        TENC(encoding=3, text=["A program"]),
        TMOO(encoding=3, text=["Calm"]),
        TXXX(encoding=3, desc="MOOD", text=["Loud"]),
        TXXX(encoding=3, desc="InitialKey", text=["Am"]),
        COMM(encoding=3, lang="eng", desc="iTunNORM", text=[" 000003AF 000003AF"]),
        COMM(encoding=3, lang="eng", desc="iTunes_CDDB_1", text=["1+2+3"]),
        UFID(owner="example.invalid", data=b"1"),
    )
    mp4 = read_conversion_tags(path, ConversionTarget.AAC)
    assert mp4.fields == {"bpm": ("128",), "mood": ("Calm",), "key": ("Am",)}
    left = {
        "Encoded by",
        "MOOD",
        "Identifier of a program",
        "iTunes Sound Check value",
        "iTunes value iTunes_CDDB_1",
    }
    assert set(mp4.unmapped) == {*left, "Decimals of the BPM"}
    flac = read_conversion_tags(path, ConversionTarget.FLAC)
    assert flac.fields["bpm"] == ("127.96",) and set(flac.unmapped) == left


def test_a_value_that_isnt_one_stays_behind_with_its_name(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = song(tmp_path, made, ConversionTarget.OGG_VORBIS)
    media = MutagenFile(path)
    media["BPM"] = ["fast"]
    media["ORIGINALDATE"] = ["70s"]
    media["COMPILATION"] = ["0"]
    media["INITIALKEY"] = ["Am"]
    media["KEY"] = ["Bm"]
    media.save()
    planned = read_conversion_tags(path, ConversionTarget.AAC)
    assert planned.fields == {"key": ("Bm",)}
    assert set(planned.unmapped) == {"BPM fast", "initialkey", "Invalid original date 70s"}


def test_an_mp4s_own_values_are_read_whatever_their_case(
    tmp_path: Path, made: dict[ConversionTarget, bytes]
) -> None:
    path = song(tmp_path, made, ConversionTarget.AAC)
    media = MP4(path)
    media["cpil"] = False
    media["pgap"] = True
    media["tmpo"] = [0]
    media["----:com.apple.iTunes:Mood"] = [MP4FreeForm(b"Calm")]
    media["----:com.apple.iTunes:iTunSMPB"] = [MP4FreeForm(b"0 1 2")]
    media.save()
    planned = read_conversion_tags(path, ConversionTarget.MP3)
    assert planned.fields == {"mood": ("Calm",)}
    assert planned.unmapped == ("Gapless playback mark", "iTunes gapless playback value")
