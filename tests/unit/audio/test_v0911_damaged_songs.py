"""A song that fails a checksum of its own is refused by name, before the Sound workshop reads on.

Real ffmpeg on made-up songs. One byte of the sound is another, and ffmpeg decodes it without a
word. The new file would hold the wrong sound exactly, so nothing after it could tell."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from tests.sound_fixtures import loudness
from tests.unit.audio.test_sound_engine import FLAC, planned
from tests.unit.audio.test_v0910_conversion_proof import _ffmpeg, _one_wrong_byte, _tune, _wav

from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.sound_engine import FfmpegSoundEngine
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget
from beatneat.domain.sound_plan import Context, Neighbour, SampleRange, SoundEngineError

DAMAGED = "'s audio does not match its own checksum: the file is damaged"


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    found = FfmpegCodec().availability()
    if not found.available or found.ffmpeg is None:
        pytest.skip("ffmpeg and ffprobe are required for the real sound engine")
    return found.ffmpeg


@pytest.fixture
def engine() -> FfmpegSoundEngine:
    return FfmpegSoundEngine(codec=FfmpegCodec(), fingerprints=ChromaprintAdapter())


@pytest.fixture(scope="module")
def songs(ffmpeg: str, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("songs")
    sound = _wav(folder / "song.wav", _tune(seconds=6))
    for name in ("flac", "wv"):
        _ffmpeg(ffmpeg, "-i", str(sound), str(folder / f"song.{name}"))
    # Some programs write no checksum of the whole sound. Then those of the frames count.
    bare = bytearray((folder / "song.flac").read_bytes())
    bare[26:42] = bytes(16)
    (folder / "bare.flac").write_bytes(bare)
    return {name: folder / name for name in ("song.flac", "song.wv", "bare.flac")}


@pytest.mark.parametrize("name", ["song.flac", "song.wv", "bare.flac"])
def test_a_damaged_song_is_refused_by_name(
    ffmpeg: str, engine: FfmpegSoundEngine, songs: dict[str, Path], tmp_path: Path, name: str
) -> None:
    whole = engine.look(songs[name])
    assert whole.samples == 6 * whole.audio.sample_rate_hz
    wrong = _one_wrong_byte(ffmpeg, songs[name], tmp_path)
    with pytest.raises(SoundEngineError, match=DAMAGED):
        engine.look(wrong)
    with pytest.raises(SoundEngineError, match=DAMAGED):
        engine.measure(wrong)


@pytest.mark.parametrize(
    ("target", "gain"),
    [(ConversionTarget.ALAC, 0.0), (ConversionTarget.MP3, 0.0), (ConversionTarget.FLAC, -3.0)],
)
def test_a_song_damaged_after_the_check_never_becomes_a_new_file(
    ffmpeg: str,
    engine: FfmpegSoundEngine,
    songs: dict[str, Path],
    tmp_path: Path,
    target: ConversionTarget,
    gain: float,
) -> None:
    song, stage = tmp_path / "song.flac", tmp_path / f"stage{target.suffix}"
    song.write_bytes(songs["song.flac"].read_bytes())
    steps = (loudness(),) if gain else ()
    plan = planned(engine, song, ConversionOptions(target), *steps, gain_db=gain)
    wrong = _one_wrong_byte(ffmpeg, song, tmp_path)
    song.write_bytes(wrong.read_bytes())
    later = song.stat().st_mtime_ns + 2_000_000_000
    os.utime(song, ns=(later, later))
    with pytest.raises(SoundEngineError, match=DAMAGED):
        engine.render(song, stage, plan)
    assert not stage.exists()


def test_a_damaged_song_before_it_is_not_said_to_be_the_song(
    ffmpeg: str, engine: FfmpegSoundEngine, songs: dict[str, Path], tmp_path: Path
) -> None:
    song = songs["song.flac"]
    plan = planned(engine, song, FLAC, loudness(), gain_db=-3)
    wrong = _one_wrong_byte(ffmpeg, song, tmp_path)
    before = Neighbour(wrong, SampleRange(0, plan.source.samples))
    with pytest.raises(SoundEngineError, match="The song before or after is damaged"):
        engine.render(song, tmp_path / "stage.flac", plan, context=Context(before=before))
