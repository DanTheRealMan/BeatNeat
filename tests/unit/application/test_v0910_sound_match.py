"""0.9.10: whether two files hold the same sound, with other tags around it."""

from __future__ import annotations

import random
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from mutagen._file import File as open_tags
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3, TIT2

from beatneat.application.backup_comparison import wanted
from beatneat.application.sound_match import same_recording, same_sound
from beatneat.audio import synthetic_media as media
from beatneat.domain.chromaprint import compress_fingerprint

LONGER = "A much longer title than it had before " * 20
MAKERS: dict[str, Callable[[Path], Path]] = {
    "mp3": lambda path: media.write_mp2(path, layer=3),
    "mp2": media.write_mp2,
    "flac": media.write_flac,
    "ogg": lambda path: media.write_ogg_vorbis(path, comments={"title": "One"}),
    "opus": lambda path: media.write_ogg_opus(path, comments={"title": "One"}),
    "ape": media.write_ape,
    "wma": media.write_wma,
    "m4a": lambda path: media.write_m4a(path, title="One"),
    "wav": media.write_wav,
}


def _retag(path: Path) -> None:
    if path.suffix in {".mp3", ".mp2"}:
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[LONGER]))
        tags.save(path)
        return
    found: Any = open_tags(path)
    if path.suffix == ".wav":
        if found.tags is None:
            found.add_tags()
        found.tags.add(TIT2(encoding=3, text=[LONGER]))
    else:
        key = {".wma": "Title", ".m4a": "\xa9nam"}.get(path.suffix, "title")
        found[key] = LONGER
    found.save()


@pytest.mark.parametrize("whole", [False, True], ids=["sizes", "contents"])
@pytest.mark.parametrize("kind", list(MAKERS))
def test_new_tags_leave_the_sound_and_a_cut_does_not(
    tmp_path: Path, kind: str, whole: bool
) -> None:
    copy = MAKERS[kind](tmp_path / f"copy.{kind}")
    song = Path(shutil.copy(copy, tmp_path / f"song.{kind}"))
    _retag(song)
    assert song.stat().st_size != copy.stat().st_size
    assert same_sound(str(song), str(copy), whole=whole) is True
    data, length = song.read_bytes(), copy.stat().st_size
    # The new tag can stand at the end: the cut goes past it.
    song.write_bytes(data[: length - length // 12])
    assert same_sound(str(song), str(copy), whole=whole) is False


def test_a_tag_behind_the_audio_of_an_mp3_is_no_sound(tmp_path: Path) -> None:
    copy = media.write_mp2(tmp_path / "copy.mp3", layer=3)
    song = Path(shutil.copy(copy, tmp_path / "song.mp3"))
    tag = APEv2()
    tag["Title"] = LONGER
    tag.save(song)
    for whole in (False, True):
        assert same_sound(str(song), str(copy), whole=whole) is True


def test_only_the_contents_tell_two_recordings_of_one_length_apart(tmp_path: Path) -> None:
    copy = media.write_mp2(tmp_path / "copy.mp3", layer=3)
    data = bytearray(copy.read_bytes())
    data[-40] ^= 0xFF
    song = tmp_path / "song.mp3"
    song.write_bytes(data)
    assert same_sound(str(song), str(copy), whole=False) is True
    assert same_sound(str(song), str(copy), whole=True) is False


def test_a_frame_that_beatneat_cut_off_is_no_lost_part(tmp_path: Path) -> None:
    """BeatNeat repairs a last frame that is cut in two. The backup copy still has its bytes."""

    copy = media.write_mp2(tmp_path / "copy.mp3", layer=3)
    data = copy.read_bytes()
    copy.write_bytes(data + data[-417:-300])
    song = tmp_path / "song.mp3"
    song.write_bytes(data)
    for whole in (False, True):
        assert same_sound(str(song), str(copy), whole=whole) is False
        assert same_sound(str(song), str(copy), whole=whole, trims=(0, 117)) is True
    song.write_bytes(data[:-500] + bytes(500))
    assert same_sound(str(song), str(copy), whole=True, trims=(0, 117)) is False


def test_a_copy_that_does_not_open_says_nothing(tmp_path: Path) -> None:
    song = media.write_flac(tmp_path / "song.flac")
    broken = tmp_path / "copy.flac"
    broken.write_bytes(b"not a FLAC file")
    assert same_sound(str(song), str(broken), whole=False) is None
    assert same_sound(str(song), str(tmp_path / "gone.flac"), whole=True) is None
    assert same_sound(str(song), str(media.write_wav(tmp_path / "copy.wav")), whole=False) is None


def test_audio_of_every_kind_is_compared() -> None:
    """Endings of the formats that BeatNeat, players and rippers know."""

    lines = (
        "3ga 3gp 8svx aa aac aax ac3 adts aif aifc aiff alac amr ape asf au awb caf dff dsf dts",
        "eac3 flac gsm kar la m4a m4b m4p m4r mid midi mka mlp mod mp+ mp1 mp2 mp3 mp4 mpa mpc",
        "mpga mpp oga ogg ogx ofr opus ra ram rf64 rm s3m shn snd spx tak thd truehd tta voc vqf",
        "w64 wav weba wma wv xm",
    )
    known = [kind for line in lines for kind in line.split()]
    assert [kind for kind in known if not wanted(f"song.{kind.upper()}")] == []
    assert not any(wanted(name) for name in ("cover.jpg", "list.m3u8", "song.lrc", "disc.cue"))


_DRAW = random.Random(910)
_SONG = [_DRAW.getrandbits(32) for _item in range(1_000)]
_OTHER = [_DRAW.getrandbits(32) for _item in range(1_000)]


@pytest.mark.parametrize(
    ("ours", "same"),
    [
        (_SONG, True),
        ([item ^ 1 for item in _SONG], True),  # another encoder
        ([*_OTHER[:3], *_SONG], True),
        (_SONG[:-3], True),
        (_SONG[:-15], None),  # two seconds: silence, or a lost end
        (_SONG[15:], None),
        (_SONG[:-40], False),
        ([*_SONG[:900], *([627_964_279] * 100)], None),
        ([*_SONG[:500], *_OTHER[:50], *_SONG[550:]], None),
        (_OTHER, False),
        (_OTHER * 2, False),
        (None, None),
    ],
    ids=[
        "same",
        "bits",
        "longer",
        "end",
        "two-less",
        "start",
        "cut",
        "silent",
        "middle",
        "another",
        "long",
        "unread",
    ],
)
def test_two_encodings_are_one_recording_only_from_start_to_end(
    ours: list[int] | None, same: bool | None
) -> None:
    heard = {
        "ours": None if ours is None else compress_fingerprint(ours),
        "theirs": compress_fingerprint(_SONG),
    }
    assert same_recording("ours", "theirs", heard.__getitem__) is same


def test_a_very_short_sound_proves_nothing() -> None:
    short = compress_fingerprint(_SONG[:39])
    assert same_recording("ours", "theirs", lambda _path: short) is None
