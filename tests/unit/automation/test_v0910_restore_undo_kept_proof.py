"""0.9.10: the proof that the copy a removal kept is still that recording, before an Undo of a
restore moves the other copy away.

Fingerprints of the whole files, the version and the channels each file names, and tags that other
programs put behind an MP3's audio. Synthetic music and temporary files only.
"""

from __future__ import annotations

import math
import random
import shutil
import subprocess
import wave
from array import array
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.apev2 import APEv2
from mutagen.id3 import ID3, TIT2
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0910_restore_undo import (
    _removed_ids,
    _restore,
    _undo,
)

from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.restore_undo_proof import (
    NOT_PROVEN,
    OTHER_RECORDING,
    KeptCopyProof,
    KeptLink,
    audio_digest,
    audio_digests,
)
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.chromaprint import compress_fingerprint

_RATE = 11025


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _refusal(library: _Library, link: KeptLink, reader: Any = None) -> str | None:
    service = library.service
    proof = KeptCopyProof(service, service._settings(), lambda: False, reader)
    return proof.refusals([link]).get(link.key)


# -- the comparison, with synthetic fingerprints ---------------------------------------------------


def _print(items: int, seed: int) -> list[int]:
    chosen = random.Random(seed)
    return [chosen.getrandbits(32) for _index in range(items)]


_SONG = _print(1600, 1)
_OTHER = _print(1600, 2)


class _Reader:
    """The duplicates check's file reads: fingerprints and integrity, synthetic."""

    def __init__(self, kept: list[int] | None, integrity: str = "pass") -> None:
        self._prints = {"song": _SONG, "kept": kept}
        self._integrity = (integrity, "[]")

    def structural_integrity(self, _path: str) -> tuple[str, str]:
        return self._integrity

    def whole_fingerprint(self, path: str) -> str | None:
        items = self._prints[Path(path).stem]
        return None if items is None else compress_fingerprint(items)


def _link(audio: str | None = None, **kept: Any) -> KeptLink:
    facts = {"title": "Amber Road", "album": "Harbor Lights", "channels": 2}
    song: Any = SimpleNamespace(path=Path("C:/Music/song.mp3"), duration_seconds=200.0, **facts)
    other: Any = SimpleNamespace(
        path=Path("C:/Music/kept.flac"), **{"duration_seconds": 200.5, **facts, **kept}
    )
    return KeptLink(song=song, kept=other, audio=audio)


@pytest.mark.parametrize(
    ("kept_print", "kept", "code"),
    [
        (_SONG, {}, None),
        # A lead-in of 0.6 seconds, and a stretch of noise too short to be another performance.
        ([*_print(5, 3), *_SONG], {}, None),
        ([*_SONG[:900], *_print(8, 4), *_SONG[908:]], {}, None),
        (_OTHER, {}, OTHER_RECORDING),
        # The same first two minutes, then other music, silence, or nothing.
        ([*_SONG[:1100], *_OTHER[1100:]], {}, NOT_PROVEN),
        ([*_SONG[:1400], *_OTHER[1400:]], {}, NOT_PROVEN),
        ([*_SONG[:1560], *([0] * 40)], {}, NOT_PROVEN),
        (_SONG[:1300], {}, NOT_PROVEN),
        # Five seconds in the middle, and a second that is gone (the lengths still agree).
        ([*_SONG[:1000], *_OTHER[1000:1040], *_SONG[1040:]], {}, NOT_PROVEN),
        ([*_SONG[:1200], *_SONG[1208:]], {}, NOT_PROVEN),
        (None, {}, NOT_PROVEN),
        (_SONG, {"duration_seconds": 230.0}, NOT_PROVEN),
        (_SONG, {"title": "Amber Road (Live)"}, NOT_PROVEN),
        (_SONG, {"title": "Amber Road (Clean)"}, NOT_PROVEN),
        (_SONG, {"title": "Amber Road (Remix)"}, NOT_PROVEN),
        (_SONG, {"album": "Harbor Lights (Live)"}, NOT_PROVEN),
        (_SONG, {"title": "Amber Road (2011 Remaster)"}, None),
        (_SONG, {"channels": 1}, NOT_PROVEN),
        (_SONG, {"channels": None}, NOT_PROVEN),
    ],
)
def test_without_recorded_audio_every_part_and_the_version_must_match(
    library: _Library,
    monkeypatch: pytest.MonkeyPatch,
    kept_print: list[int] | None,
    kept: dict[str, Any],
    code: str | None,
) -> None:
    monkeypatch.setattr(
        "beatneat.automation.restore_undo_proof.audio_digest", lambda path: f"audio of {path.stem}"
    )

    assert _refusal(library, _link(**kept), _Reader(kept_print)) == code
    # With the kept copy's audio recorded, other bytes are never enough; only the reason differs.
    recorded = _refusal(library, _link(audio="0" * 64, **kept), _Reader(kept_print))
    assert recorded == (OTHER_RECORDING if code == OTHER_RECORDING else NOT_PROVEN)


# -- the comparison, with real encoders ------------------------------------------------------------


def _music(
    path: Path, *, seed: int = 1, seconds: int = 150, other_after: int | None = None
) -> Path:
    """Chords and a melody; one seed is one composition."""

    chosen, samples = random.Random(seed), array("h")
    beat, scale = _RATE // 2, (0, 2, 4, 5, 7, 9, 11)
    while len(samples) < seconds * _RATE:
        if other_after is not None and len(samples) >= other_after * _RATE:
            chosen, other_after = random.Random(seed + 100), None
        root = chosen.choice(scale)
        notes = [110 * 2 ** ((root + step) / 12) for step in (0, 4, 7)]
        notes.append(220 * 2 ** ((chosen.choice(scale) + 12) / 12))
        turns = [2 * math.pi * note / _RATE for note in notes]
        samples.extend(
            int(3500 * math.exp(-2 * index / _RATE) * sum(math.sin(turn * index) for turn in turns))
            for index in range(beat)
        )
    del samples[seconds * _RATE :]
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(_RATE)
        out.writeframes(samples.tobytes())
    return path


def test_real_encodings_of_one_song_match_and_other_endings_do_not(
    library: _Library, tmp_path: Path
) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None or shutil.which("fpcalc") is None:
        pytest.skip("ffmpeg and fpcalc are not installed")
    folder = library.music / "Main Library" / "Marble Kite"
    folder.mkdir(parents=True)

    def encoded(source: Path, name: str, *options: str) -> Path:
        target = folder / name
        command = [ffmpeg, "-v", "error", "-y", "-i", str(source), *options, str(target)]
        subprocess.run(command, check=True)
        return target

    one = _music(tmp_path / "one.wav")
    song = encoded(one, "song.mp3", "-b:a", "128k", "-ac", "2")
    stereo = ("-b:a", "192k", "-ac", "2")
    better = encoded(one, "better.mp3", *stereo)
    damaged = folder / "damaged.mp3"
    data = better.read_bytes()
    damaged.write_bytes(data[: len(data) * 4 // 5] + bytes(len(data) - len(data) * 4 // 5))
    expected = {
        better: None,
        encoded(one, "better.flac", "-ac", "2"): None,
        encoded(one, "small.mp3", "-b:a", "32k", "-ac", "2"): None,
        encoded(one, "mono.mp3", "-b:a", "96k", "-ac", "1"): NOT_PROVEN,
        encoded(_music(tmp_path / "two.wav", seed=2), "two.mp3", *stereo): OTHER_RECORDING,
        encoded(_music(tmp_path / "end.wav", other_after=130), "end.mp3", *stereo): NOT_PROVEN,
        damaged: NOT_PROVEN,
    }
    library.service.scan(selected_files=[song, *expected])
    with library.service.session_factory() as session:
        records = InventoryRepository(session)
        found = {path: records.get_by_path(path) for path in (song, *expected)}

    first: Any = found[song]
    kept: dict[Path, Any] = {path: found[path] for path in expected}
    assert {
        path.name: _refusal(library, KeptLink(song=first, kept=record))
        for path, record in kept.items()
    } == {path.name: code for path, code in expected.items()}


# -- tags other programs put behind an MP3's audio -------------------------------------------------


def _gain(path: Path, value: str = "-3 dB") -> None:
    tags = APEv2()
    tags["REPLAYGAIN_TRACK_GAIN"] = value
    tags.save(str(path))


def _lyrics(path: Path) -> None:
    text = b"LYRICSBEGIN" + b"IND0000200" + b"LYR00012" + b"Amber road  "
    with path.open("ab") as stream:
        stream.write(text + b"%06d" % len(text) + b"LYRICS200" + b"TAG" + bytes(125))


def _old_lyrics(path: Path) -> None:
    with path.open("ab") as stream:
        stream.write(b"LYRICSBEGIN" + b"Amber road" + b"LYRICSEND" + b"TAG" + bytes(125))


def _old_tag_and_gain(path: Path) -> None:
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=["Amber Road"]))
    tags.save(path, v2_version=3, v1=2)
    _gain(path)


@pytest.mark.parametrize("add", [_gain, _lyrics, _old_lyrics, _old_tag_and_gain])
def test_a_tag_behind_the_audio_is_not_audio(tmp_path: Path, add: Any) -> None:
    path = tmp_path / "Amber Road.mp3"
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Amber Road"]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(mpeg_frames(layer=3, frames=60, kbps=128))
    before = audio_digest(path)
    assert audio_digests(path) == {before}

    add(path)

    assert audio_digest(path) != before and before in audio_digests(path)
    # A changed byte of the audio is still a changed file.
    data = bytearray(path.read_bytes())
    data[-2000] ^= 0xFF
    path.write_bytes(data)
    assert before not in audio_digests(path)


@pytest.mark.parametrize(
    "tail",
    [
        b"APETAGEX" + bytes(24),  # no size
        b"APETAGEX" + b"\xd0\x07\0\0" + b"\xff\xff\xff\x7f" + bytes(16),  # longer than the file
        b"999999LYRICS200",
        b"000020LYRICS200",  # nothing begins there
        b"LYRICSEND",
    ],
)
def test_the_name_of_a_tag_alone_is_audio(tmp_path: Path, tail: bytes) -> None:
    path = tmp_path / "Amber Road.mp3"
    path.write_bytes(mpeg_frames(layer=3, frames=60, kbps=128) + tail)

    assert audio_digests(path) == {audio_digest(path)}


@pytest.mark.parametrize("add", [_gain, _lyrics])
def test_a_tag_another_program_added_does_not_stop_the_undo(library: _Library, add: Any) -> None:
    service = library.service
    service.update_settings({"duplicate_copies_carry_user_data": "off"})
    playlist = library.music / "Mix.m3u8"
    playlist.write_bytes(b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\n")
    restored = _restore(service, _removed_ids(library.remove()))
    add(library.kept)
    service.scan(selected_files=[library.kept])

    # The removal recorded the kept copy's audio, because it changed a playlist.
    result = _undo(service, str(restored["restore_run_id"]))

    assert result["status"] == "completed" and not library.removed.exists()
    assert playlist.read_bytes().endswith(b"High Hopes.mp3\r\n")


def test_a_tag_that_was_there_and_changed_leaves_the_songs_own_audio(library: _Library) -> None:
    """The recorded audio counts the tag it had then; without it, both files hold the same audio."""

    service = library.service
    service.update_settings({"duplicate_copies_carry_user_data": "off"})
    for path in (library.kept, library.removed):
        _gain(path)
    service.scan(selected_files=[library.kept, library.removed])
    (library.music / "Mix.m3u8").write_bytes(b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\n")
    restored = _restore(service, _removed_ids(library.remove()))
    _gain(library.kept, "-4.5 dB")
    service.scan(selected_files=[library.kept])

    assert _undo(service, str(restored["restore_run_id"]))["status"] == "completed"
