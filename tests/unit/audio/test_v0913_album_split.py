"""0.9.13: a big file is cut to the exact sample, and all songs joined together are the big file."""

from __future__ import annotations

import hashlib
import itertools
import random
import wave
from pathlib import Path
from typing import Any

import pytest
from mutagen.flac import FLAC
from tests.unit.audio import trim_fixtures as fx

from beatneat.audio.album_split import (
    AlbumSplitError,
    JoinedSongs,
    cut_song,
    read_album_audio,
    samples_checksum,
)
from beatneat.audio.lossless_codec import CompletedRun, FfmpegCodec, PcmDigest, run_streaming

needs_ffmpeg = pytest.mark.skipif(fx.FFMPEG is None, reason="ffmpeg is needed to write FLAC")


def _wav(path: Path, *, rate: int, channels: int, bits: int, frames: int) -> bytes:
    """Noise: every sample says where it belongs."""

    data = random.Random(frames).randbytes(frames * channels * bits // 8)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((channels, bits // 8, rate, 0, "NONE", "not compressed"))
        stream.writeframes(data)
    return data


def _flac(wav: Path, *more: str) -> Path:
    target = wav.with_suffix(".flac")
    done = run_streaming(
        [
            str(fx.FFMPEG),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(wav),
            "-c:a",
            "flac",
            *more,
            str(target),
        ],
        timeout=60,
        on_stdout=None,
        is_cancelled=None,
    )
    assert done.returncode == 0, done.stderr
    return target


def _no_ffmpeg(*_command: Any, **_more: Any) -> Any:
    raise AssertionError("ffmpeg must not be needed here")


@needs_ffmpeg
@pytest.mark.parametrize("suffix", [".wav", ".flac"])
@pytest.mark.parametrize(
    ("rate", "channels", "bits"), [(44_100, 2, 16), (96_000, 1, 24), (48_000, 2, 24)]
)
def test_the_joined_songs_are_the_big_file(
    tmp_path: Path, suffix: str, rate: int, channels: int, bits: int
) -> None:
    frames = 11 * rate + 18
    wav = tmp_path / "Album.wav"
    data = _wav(wav, rate=rate, channels=channels, bits=bits, frames=frames)
    source = wav if suffix == ".wav" else _flac(wav)
    audio = read_album_audio(source)
    assert (audio.sample_rate, audio.channels, audio.bits_per_sample) == (rate, channels, bits)
    assert audio.total_samples == frames
    codec = FfmpegCodec()
    whole = samples_checksum(source, audio, codec)
    assert whole == hashlib.md5(data, usedforsecurity=False).hexdigest()

    joined = JoinedSongs(audio, codec)
    # A cut at sample 1, one far inside the file, one in the last block and a last song of 1 sample.
    cuts = [0, 1, 5 * rate + 7, 9 * rate, frames - 1, frames]
    for number, (start, end) in enumerate(itertools.pairwise(cuts)):
        song = tmp_path / f"{number}.flac"
        cut_song(source, song, audio, start, end, ffmpeg=str(fx.FFMPEG), compression_level=5)
        exact = fx.pcm_exact(song, f"s{bits}le")
        assert exact == data[start * audio.frame_bytes : end * audio.frame_bytes]
        assert joined.add(song, start=start, end=end) == hashlib.sha256(exact).hexdigest()
    joined.require(whole)


@needs_ffmpeg
def test_the_way_in_near_the_song_is_used_and_the_whole_way_is_the_way_out(tmp_path: Path) -> None:
    wav = tmp_path / "Album.wav"
    data = _wav(wav, rate=44_100, channels=1, bits=16, frames=10 * 44_100)
    source = _flac(wav)
    audio = read_album_audio(source)
    seen: list[bool] = []

    def runner(command: Any, **more: Any) -> CompletedRun:
        seen.append("-ss" in command)
        if seen[-1] and len(seen) > 1:
            return CompletedRun(returncode=1, stderr="invalid sync code", timed_out=False)
        return run_streaming(command, **more)

    start, end = 6 * 44_100 + 3, 8 * 44_100
    for name in ("near.flac", "whole.flac"):
        cut_song(
            source,
            tmp_path / name,
            audio,
            start,
            end,
            ffmpeg=str(fx.FFMPEG),
            compression_level=5,
            runner=runner,
        )
        assert fx.pcm_exact(tmp_path / name, "s16le") == data[2 * start : 2 * end]
    assert seen == [True, True, False]


def test_a_wav_is_checked_without_ffmpeg(tmp_path: Path) -> None:
    wav = tmp_path / "Album.wav"
    data = _wav(wav, rate=44_100, channels=2, bits=24, frames=70_001)
    audio = read_album_audio(wav)
    codec = FfmpegCodec(executable="no-such-program", runner=_no_ffmpeg)
    assert (
        samples_checksum(wav, audio, codec) == hashlib.md5(data, usedforsecurity=False).hexdigest()
    )


@needs_ffmpeg
def test_a_flac_that_disagrees_with_its_own_checksum_is_refused(tmp_path: Path) -> None:
    wav = tmp_path / "Album.wav"
    data = _wav(wav, rate=44_100, channels=1, bits=16, frames=30_000)
    source = _flac(wav)
    tagged = FLAC(source)
    right = tagged.info.md5_signature
    raw = source.read_bytes()
    at = raw.index(right.to_bytes(16, "big"))
    source.write_bytes(raw[:at] + bytes(range(16)) + raw[at + 16 :])
    with pytest.raises(AlbumSplitError, match="doesn't agree with the checksum"):
        samples_checksum(source, read_album_audio(source), FfmpegCodec())
    # Without a checksum of its own the decoded samples are the measure.
    source.write_bytes(raw[:at] + bytes(16) + raw[at + 16 :])
    audio = read_album_audio(source)
    assert audio.md5 is None
    assert (
        samples_checksum(source, audio, FfmpegCodec())
        == hashlib.md5(data, usedforsecurity=False).hexdigest()
    )


def test_eight_bits_and_a_damaged_file_are_refused(tmp_path: Path) -> None:
    wav = tmp_path / "Old.wav"
    _wav(wav, rate=22_050, channels=1, bits=8, frames=5_000)
    with pytest.raises(AlbumSplitError, match="8 bits"):
        read_album_audio(wav)
    wav.write_bytes(wav.read_bytes()[:-100])
    with pytest.raises(AlbumSplitError):
        read_album_audio(wav)
    broken = tmp_path / "Broken.flac"
    broken.write_bytes(b"fLaC" + bytes(60))
    with pytest.raises(AlbumSplitError):
        read_album_audio(broken)


class _Codec:
    """Decodes nothing: gives the prepared samples of each file."""

    def __init__(self, samples: dict[str, bytes]) -> None:
        self.samples = samples

    def pcm_digest(
        self, path: Path, *, sample_bits: int, is_cancelled: Any = None, also: Any = None
    ) -> PcmDigest:
        data = self.samples[path.name]
        if also is not None:
            also(data)
        return PcmDigest(hashlib.md5(data, usedforsecurity=False).hexdigest(), len(data))


def test_one_wrong_sample_or_a_missing_song_breaks_the_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wav = tmp_path / "Album.wav"
    data = _wav(wav, rate=44_100, channels=1, bits=16, frames=1_000)
    audio = read_album_audio(wav)
    whole = hashlib.md5(data, usedforsecurity=False).hexdigest()
    wrong = data[:1_998] + bytes([data[1_998] ^ 1]) + data[1_999:]
    parts = {"1.flac": data[:1_000], "2.flac": data[1_000:], "wrong.flac": wrong[1_000:]}
    codec = _Codec(parts)

    class _Info:
        def __init__(self, path: Path) -> None:
            self.md5 = hashlib.md5(parts[path.name], usedforsecurity=False).hexdigest()

    monkeypatch.setattr("beatneat.audio.album_split.read_flac_streaminfo", _Info)
    for second, proven in (("2.flac", True), ("wrong.flac", False)):
        joined = JoinedSongs(audio, codec)
        joined.add(Path("1.flac"), start=0, end=500)
        with pytest.raises(AlbumSplitError, match="joined together"):
            joined.require(whole)
        joined.add(Path(second), start=500, end=1_000)
        if proven:
            joined.require(whole)
        else:
            with pytest.raises(AlbumSplitError, match="joined together"):
                joined.require(whole)
    joined = JoinedSongs(audio, codec)
    with pytest.raises(AlbumSplitError, match="one after the other"):
        joined.add(Path("2.flac"), start=500, end=1_000)


@needs_ffmpeg
@pytest.mark.parametrize("rate", [44_100, 48_000, 96_000])
@pytest.mark.parametrize("separate", [False, True])
@pytest.mark.parametrize("pause", ["", "INDEX 00 0:00:00"])
def test_cue_cuts_rejoin_sample_for_sample(
    tmp_path: Path, rate: int, separate: bool, pause: str
) -> None:
    from beatneat.application.cue_segments import plan_cue_album

    source = tmp_path / "Album.wav"
    frames = 3 * rate + 7
    data = _wav(source, rate=rate, channels=2, bits=16, frames=frames)
    audio = read_album_audio(source)
    text = f"""FILE Album.wav WAVE
TRACK 02 AUDIO
PREGAP 0:01:00
{pause}
INDEX 01 0:00:32
INDEX 02 0:01:00
POSTGAP 0:02:00
FILE Album.wav WAVE
TRACK 03 AUDIO
PERFORMER ""
COMPOSER A Writer
TITLE "A "new" song"
PREGAP 0:02:00
INDEX 00 0:02:00
INDEX 01 0:02:00
POSTGAP 0:01:00"""
    cue = plan_cue_album(
        text.encode(),
        source_name=source.name,
        sample_rate=rate,
        total_samples=frames,
        separate_intro=separate,
    )
    assert cue.intro_samples == 32 * rate // 75
    assert [s.number for s in cue.songs] == ([0, 2, 3] if separate else [2, 3])
    assert cue.songs[-2].start_sample == (cue.intro_samples if separate else 0)
    assert cue.songs[-1].start_sample == 2 * rate
    pieces = []
    for segment in cue.songs:
        song = tmp_path / f"{segment.number}.flac"
        cut_song(
            source,
            song,
            audio,
            segment.start_sample,
            segment.end_sample,
            ffmpeg=str(fx.FFMPEG),
            compression_level=5,
        )
        pieces.append(fx.pcm_exact(song, "s16le"))
    assert b"".join(pieces) == data
