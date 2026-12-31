"""Fingerprint look-alikes asks the file itself whether an .m4a, .wma, .wv, .ogg or .mka file is
lossless when no audio analysis has said so (0.9.10).

The ending doesn't tell an ALAC file from an AAC file. Unread, an ALAC file made from an AAC file
counted as another lossy copy with a higher bit rate: it was "Sure", and the AAC file was marked.
The files are real ones that FFmpeg encodes here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0910w_look_alikes_origins import Shelf
from tests.unit.audio.aac_gain_support import require_ffmpeg, write_wav

from beatneat.application import duplicate_service
from beatneat.application.duplicate_copies import FileReader
from beatneat.application.look_alikes import LookAlike
from beatneat.audio.lossless_codec import run_streaming
from beatneat.ui.look_alikes_cards import suggestion_words
from beatneat.ui.look_alikes_page import LookAlikesPage

Encode = Callable[..., Path]
_ENCODERS = {
    "aac": (".m4a", ("-c:a", "aac", "-b:a", "96k")),
    "alac": (".m4a", ("-c:a", "alac")),
    "mp3": (".mp3", ("-c:a", "libmp3lame", "-b:a", "128k")),
    # ffmpeg 9 makes the first piece of an MP3 (47 samples) the block size: too small for WavPack.
    "wavpack": (".wv", ("-c:a", "wavpack", "-frame_size", "4096")),
    "wma": (".wma", ("-c:a", "wmav2", "-b:a", "96k")),
    "flac": (".mka", ("-c:a", "flac")),
    "opus": (".mka", ("-c:a", "libopus", "-b:a", "64k")),
    "vorbis": (".ogg", ("-c:a", "libvorbis", "-q:a", "2")),
    "flac in ogg": (".ogg", ("-c:a", "flac")),
}


@pytest.fixture
def shelf(tmp_path: Path, qtbot: Any) -> Iterator[Shelf]:
    duplicate_service._codec_is_lossless.cache_clear()
    made = Shelf(tmp_path, qtbot)
    try:
        yield made
    finally:
        made.service.close()


@pytest.fixture
def encode(shelf: Shelf, tmp_path: Path) -> Encode:
    """``encode(folder, codec, source)``: a file of the library, made from a sound or a file."""

    ffmpeg = require_ffmpeg()
    sound = write_wav(tmp_path / "sound.wav", rate=44_100, channels=2, seconds=1.0, clicks=False)

    def made(folder: str, codec: str, source: Path = sound) -> Path:
        ending, options = _ENCODERS[codec]
        path = shelf.music / folder / f"Low Tide{ending}"
        path.parent.mkdir()
        result = run_streaming(
            [ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(source), *options, str(path)],
            timeout=30,
            on_stdout=None,
            is_cancelled=None,
        )
        assert result.returncode == 0, result.stderr
        return path

    return made


def _group(shelf: Shelf, *paths: Path) -> tuple[LookAlike, LookAlikesPage]:
    shelf.groups.append(paths)
    (found,) = shelf.check()
    return found, shelf.page((found,))


def _planned(shelf: Shelf) -> list[str]:
    """What Remove duplicates of the API would take by itself."""

    plan = shelf.service.preview_auto_deduplicate()["plan"]
    return [path for group in plan["groups"] for path in group["remove_paths"]]


def _undecided(shelf: Shelf, *paths: Path) -> LookAlike:
    """Nothing is suggested, sure, marked or planned: a person chooses."""

    found, page = _group(shelf, *paths)
    page.bar.all_button.click()  # Keep suggested in the sure groups
    assert (found.suggested, found.sure, found.held) == (None, False, "kept_copy_origin_unclear")
    assert page.model.marks() == ()
    assert _planned(shelf) == []
    return found


@pytest.mark.parametrize("turned", [False, True], ids=["original ahead", "made one ahead"])
@pytest.mark.parametrize(
    ("original", "made"),
    [
        ("aac", "alac"),
        ("mp3", "alac"),
        ("mp3", "wavpack"),
        ("opus", "flac"),
        ("vorbis", "flac in ogg"),
        ("mp3", "flac in ogg"),
    ],
)
def test_a_lossless_file_made_from_the_lossy_one_beside_it_is_never_sure(
    shelf: Shelf, encode: Encode, original: str, made: str, turned: bool
) -> None:
    source = encode("B first" if turned else "A first", original)
    copy = encode("A copy" if turned else "B copy", made, source)
    found = _undecided(shelf, source, copy)
    # BeatNeat can't read the length of FLAC in an .ogg file, which is one more doubt.
    known = {"format", "held"} | ({"length_unknown"} if made == "flac in ogg" else set())
    assert {doubt.kind for doubt in found.doubts} <= known
    assert "may have been made from the lossy one" in suggestion_words(found)


def test_a_genuine_alac_file_beside_its_mp3_file_waits_for_a_person(
    shelf: Shelf, encode: Encode
) -> None:
    """Nothing in the files tells it from an ALAC file made from that MP3 file."""

    genuine = encode("A album", "alac")
    _undecided(shelf, genuine, encode("B phone", "mp3", genuine))


def test_two_files_of_the_same_kind_are_as_sure_as_before(shelf: Shelf, encode: Encode) -> None:
    for codec in ("aac", "alac", "wma", "vorbis"):
        first = encode(f"A {codec}", codec)
        other = shelf.music / f"B {codec}" / first.name
        other.parent.mkdir()
        other.write_bytes(first.read_bytes())
        shelf.groups.append((first, other))
    found = shelf.check()
    assert [each.sure for each in found] == [True] * 4
    assert len(_planned(shelf)) == 4


@pytest.mark.parametrize("ending", [".m4a", ".wma", ".wv", ".ogg"])
@pytest.mark.parametrize("beside", ["mp3", "the same kind"])
def test_a_file_that_cannot_be_opened_is_never_suggested_marked_or_removed(
    shelf: Shelf, encode: Encode, ending: str, beside: str
) -> None:
    paths = [shelf.music / folder / f"Low Tide{ending}" for folder in ("B lost", "C lost")]
    for path in paths:
        path.parent.mkdir()
        path.write_bytes(b"no header of any kind" * 400)
    if beside == "mp3":
        paths[1] = encode("A phone", "mp3")
    found = _undecided(shelf, *paths)
    assert suggestion_words(found) == (
        "No suggestion: a copy could not be opened, so nobody knows whether it is lossless."
    )


def test_a_file_that_opens_again_is_read_again(
    shelf: Shelf, encode: Encode, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A drive that was away for a moment is not remembered as an unreadable file."""

    first = encode("A first", "aac")
    other = shelf.music / "B copy" / first.name
    other.parent.mkdir()
    other.write_bytes(first.read_bytes())
    with monkeypatch.context() as away:
        away.setattr(FileReader, "codec_is_lossless", lambda *_: None)
        _undecided(shelf, first, other)
    (found,) = shelf.read()
    assert found.sure


def test_each_header_is_read_once(
    shelf: Shelf, encode: Encode, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    read = FileReader.codec_is_lossless

    def counted(self: FileReader, path: str, family: str) -> bool | None:
        asked.append(path)
        return read(self, path, family)

    monkeypatch.setattr(FileReader, "codec_is_lossless", counted)
    original = encode("A first", "aac")
    shelf.groups.append((original, encode("B copy", "alac", original)))
    shelf.check()
    shelf.read()
    assert len(asked) == len(set(asked)) == 2
