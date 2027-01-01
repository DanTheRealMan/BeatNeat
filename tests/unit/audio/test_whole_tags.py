"""A new file of the same format keeps every tag, except what described the old encoding."""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen import File as MutagenFile
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, COMM, GEOB, TIT2, TLEN, TXXX
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from tests.sound_fixtures import write_tone

from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.whole_tags import (
    carry_whole_tags,
    loudness_of,
    places_inside,
    set_loudness,
)

_IMAGE = b"\x89PNG\r\n\x1a\n" + bytes(40)
_CODECS = {
    ".mp3": ("libmp3lame",),
    ".flac": ("flac",),
    ".wav": ("pcm_s16le",),
    ".aiff": ("pcm_s16be",),
    ".m4a": ("aac",),
    ".ogg": ("libvorbis",),
    ".opus": ("libopus", "-ar", "48000"),
}


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    found = FfmpegCodec().availability().ffmpeg
    if found is None:
        pytest.skip("ffmpeg is required to make the files")
    return str(found)


def _pair(ffmpeg: str, folder: Path, suffix: str) -> tuple[Path, Path]:
    """The song, and another encoding of it without any tag."""

    tone = write_tone(folder / "tone.wav", 2)
    made = []
    for name, volume in (("song", "1"), ("new", "0.5")):
        path = folder / f"{name}{suffix}"
        command = [ffmpeg, "-v", "error", "-i", str(tone), "-af", f"volume={volume}"]
        command += ["-fflags", "+bitexact", "-c:a", *_CODECS[suffix], str(path)]
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL)
        made.append(path)
    return made[0], made[1]


def _tag(path: Path) -> None:
    media: Any = MutagenFile(path)
    if media.tags is None:
        media.add_tags()
    tags = media.tags
    if isinstance(media, MP4):
        tags["\xa9nam"] = ["Title"]
        tags["covr"] = [cast(Any, MP4Cover)(_IMAGE, imageformat=MP4Cover.FORMAT_PNG)]
        for name in ("MY OWN", "REPLAYGAIN_TRACK_GAIN", "iTunSMPB"):
            tags[f"----:com.apple.iTunes:{name}"] = [cast(Any, MP4FreeForm)(b"-3.00 dB")]
    elif path.suffix in {".flac", ".ogg", ".opus"}:
        tags.extend([("TITLE", "Title"), ("My Own", "-3.00 dB"), ("ARTIST", "One")])
        tags.extend([("ARTIST", "Two"), ("REPLAYGAIN_TRACK_GAIN", "-3.00 dB")])
        if isinstance(media, FLAC):
            picture = cast(Any, Picture)()
            picture.data, picture.type, picture.mime = _IMAGE, 4, "image/png"
            media.add_picture(picture)
    else:
        for frame in (
            cast(Any, TIT2)(encoding=3, text=["Title"]),
            cast(Any, TLEN)(encoding=0, text=["999000"]),
            cast(Any, TXXX)(encoding=3, desc="My Own", text=["-3.00 dB"]),
            cast(Any, TXXX)(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=["-3.00 dB"]),
            cast(Any, COMM)(encoding=3, lang="eng", desc="iTunNORM", text=[" 0000"]),
            cast(Any, GEOB)(encoding=3, mime="x", filename="f", desc="Notes", data=b"abc"),
            cast(Any, APIC)(encoding=3, mime="image/png", type=4, desc="Back", data=_IMAGE),
        ):
            tags.add(frame)
    media.save()


@pytest.mark.parametrize("suffix", sorted(_CODECS))
def test_every_tag_goes_along_and_the_sound_stays(ffmpeg: str, tmp_path: Path, suffix: str) -> None:
    song, new = _pair(ffmpeg, tmp_path, suffix)
    _tag(song)
    sound = _decoded(ffmpeg, new)
    carry_whole_tags(song, new, milliseconds=2_000)
    assert _decoded(ffmpeg, new) == sound
    text = str(MutagenFile(new).tags)
    assert "Title" in text and "my own" in text.casefold()
    assert not any(name in text.casefold() for name in ("itunsmpb", "itunnorm"))
    assert loudness_of(new) == {}
    if suffix not in {".m4a", ".ogg", ".opus"}:
        assert _IMAGE in new.read_bytes()
    if suffix in {".mp3", ".wav", ".aiff"}:
        assert str(MutagenFile(new).tags["TLEN"].text[0]) == "2000" and b"abc" in new.read_bytes()


@pytest.mark.parametrize("suffix", sorted(_CODECS))
def test_loudness_tags_are_exactly_the_new_ones(ffmpeg: str, tmp_path: Path, suffix: str) -> None:
    song, _new = _pair(ffmpeg, tmp_path, suffix)
    _tag(song)
    assert loudness_of(song) == {"REPLAYGAIN_TRACK_GAIN": "-3.00 dB"}
    values = {"REPLAYGAIN_TRACK_GAIN": "+1.25 dB", "REPLAYGAIN_TRACK_PEAK": "0.500000"}
    set_loudness(song, values)
    assert loudness_of(song) == values
    set_loudness(song, {})
    assert loudness_of(song) == {} and "Title" in str(MutagenFile(song).tags)


def test_a_wav_keeps_its_other_chunks_and_tells_of_markers(ffmpeg: str, tmp_path: Path) -> None:
    song, new = _pair(ffmpeg, tmp_path, ".wav")
    assert places_inside(song) is None
    chunks = struct.pack("<4sI", b"bext", 3) + b"abc\0" + struct.pack("<4sI", b"PEAK", 2) + b"zz"
    data = song.read_bytes() + chunks
    song.write_bytes(data[:4] + struct.pack("<I", len(data) - 8) + data[8:])
    carry_whole_tags(song, new, milliseconds=2_000)
    whole = new.read_bytes()
    assert b"bext\x03\0\0\0abc\0" in whole and b"PEAK" not in whole
    assert struct.unpack("<I", whole[4:8])[0] == len(whole) - 8
    data = song.read_bytes() + struct.pack("<4sI", b"cue ", 4) + bytes(4)
    song.write_bytes(data[:4] + struct.pack("<I", len(data) - 8) + data[8:])
    assert places_inside(song) == "markers"


def test_another_format_is_refused(tmp_path: Path) -> None:
    song = write_tone(tmp_path / "song.wav", 1)
    with pytest.raises(ValueError, match="same format"):
        carry_whole_tags(song, tmp_path / "new.flac", milliseconds=1_000)


def _decoded(ffmpeg: str, path: Path) -> bytes:
    command = [ffmpeg, "-v", "error", "-i", str(path), "-f", "s16le", "pipe:1"]
    return subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=True).stdout
