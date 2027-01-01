"""0.9.10: a converted or leveled file is held against the song itself, not against the same filter.

Real ffmpeg on made-up songs. Only the sound is made wrong, by a wrapper of the runner: ``writing``
while the new file is written, ``filter`` in every command with a filter as well (a broken filter
made both the new file and what it was compared with wrong).
"""

from __future__ import annotations

import hashlib
import math
import random
import wave
from array import array
from pathlib import Path
from typing import Any

import pytest

from beatneat.audio import mp2_conversion
from beatneat.audio.decoded_audio import decode_audio, decode_pcm_command
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_codec import FormatConversionCodec, conversion_encoding
from beatneat.audio.format_conversion_verification import ConversionVerificationError
from beatneat.audio.lossless_codec import CompletedRun, FfmpegCodec, run_streaming
from beatneat.audio.song_level import LOSSLESS_ROOM, LOSSY_ROOM, SongLevel, level_fault
from beatneat.audio.song_sound import read_song
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget

RATE = 44_100
SECONDS = 14
DAMAGED = "does not match its own checksum: the file is damaged"
FAULTS = {
    "silent": "volume=0",
    "gap": "volume=enable='between(t,6,7)':volume=0",
    "silent end": "volume=enable='gt(t,12)':volume=0",
    "too quiet": "volume=0.02",
    "a little too quiet": "volume=0.7",
    "too loud": "volume=2",
    "noise over it": "aeval='val(0)+(random(0)-0.5)*0.1':c=same",
}


def _tune(seed: int = 3, seconds: float = SECONDS, rate: int = RATE) -> array[int]:
    rng = random.Random(seed)
    notes = [220 * 2 ** (rng.randrange(30) / 12) for _ in range(int(seconds * 4) + 1)]
    samples, phase = array("h"), 0.0
    for place in range(int(seconds * rate)):
        phase += 2 * math.pi * notes[place * 4 // rate] / rate
        samples.append(int(5_200 * (math.sin(phase) + 0.4 * math.sin(2 * phase)) / 1.4))
    return samples


def _wav(path: Path, samples: array[int], rate: int = RATE) -> Path:
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples.tobytes())
    return path


@pytest.fixture(scope="module")
def ffmpeg() -> str:
    found = FfmpegCodec().availability()
    if not found.available or found.ffmpeg is None:
        pytest.skip("ffmpeg and ffprobe are required for the proof with real sound")
    return found.ffmpeg


@pytest.fixture(scope="module")
def songs(ffmpeg: str, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("songs")
    found = {"wav": _wav(folder / "song.wav", _tune())}
    for name, options in {
        "flac": (),
        "wv": (),
        "mp3": ("-c:a", "libmp3lame", "-b:a", "192k"),
    }.items():
        found[name] = folder / f"song.{name}"
        _ffmpeg(ffmpeg, "-i", str(found["wav"]), *options, str(found[name]))
    return found


def _ffmpeg(ffmpeg: str, *arguments: str) -> None:
    run = run_streaming(
        [ffmpeg, "-nostdin", "-v", "error", *arguments],
        timeout=60,
        on_stdout=None,
        is_cancelled=None,
    )
    assert run.returncode == 0 and not run.stderr, run.stderr


def _codec(stage: Path | None = None, fault: str = "", where: str = "") -> FormatConversionCodec:
    def runner(command: Any, **options: Any) -> Any:
        command = list(command)
        filtered = "-filter_complex" in command
        writes = command[-1] == str(stage)
        if fault and (writes or (where == "filter" and filtered)):
            if filtered:
                place = command.index("-filter_complex") + 1
                assert command[place].endswith("[out]")
                command[place] = f"{command[place].removesuffix('[out]')},{fault}[out]"
            else:
                place = command.index("-map") + 2
                command[place:place] = ["-af", fault]
        return run_streaming(command, **options)

    fingerprints = ChromaprintAdapter()
    if not fingerprints.availability().available:
        pytest.skip("fpcalc is required for the proof of a lossy file")
    return FormatConversionCodec(codec=FfmpegCodec(), fingerprints=fingerprints, runner=runner)


def _convert(
    source: Path,
    stage: Path,
    options: ConversionOptions,
    *,
    gain_db: float | None = None,
    fault: str = "",
    where: str = "writing",
) -> Any:
    codec = _codec(stage, fault, where)
    recipe = conversion_encoding(
        source,
        stage,
        codec.probe(source),
        options,
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        gain_db=gain_db,
    )
    codec.encode(recipe, input_path=source)
    return codec.verify(source, stage, recipe)


KINDS = {
    "wav to flac with another rate": (
        "wav",
        ConversionOptions(ConversionTarget.FLAC, sample_rate_cap_hz=22_050),
        None,
    ),
    "wav to mp3": ("wav", ConversionOptions(ConversionTarget.MP3), None),
    "flac to aac": ("flac", ConversionOptions(ConversionTarget.AAC), None),
    "mp3 to opus": ("mp3", ConversionOptions(ConversionTarget.OPUS), None),
    "mp3 to flac": ("mp3", ConversionOptions(ConversionTarget.FLAC), None),
    "leveled wav": ("wav", ConversionOptions(ConversionTarget.WAV), -4.0),
    "leveled flac": ("flac", ConversionOptions(ConversionTarget.FLAC), -4.0),
    "leveled mp3": ("mp3", ConversionOptions(ConversionTarget.MP3), -4.0),
}


@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("kind", KINDS)
def test_wrong_sound_is_refused_even_when_the_filter_itself_is_broken(
    songs: dict[str, Path], tmp_path: Path, kind: str, fault: str
) -> None:
    name, options, gain = KINDS[kind]
    stage = tmp_path / f".stage{options.target.suffix}"
    with pytest.raises(ConversionVerificationError):
        _convert(songs[name], stage, options, gain_db=gain, fault=FAULTS[fault], where="filter")


@pytest.mark.parametrize("kind", KINDS)
def test_the_right_sound_passes(songs: dict[str, Path], tmp_path: Path, kind: str) -> None:
    name, options, gain = KINDS[kind]
    stage = tmp_path / f".stage{options.target.suffix}"
    assert _convert(songs[name], stage, options, gain_db=gain).output_frames


@pytest.mark.parametrize("target", ConversionTarget)
@pytest.mark.parametrize("rate", [8_000, 11_025, 16_000, 22_050, 24_000, 32_000])
def test_a_good_song_of_a_low_rate_is_not_refused(
    tmp_path: Path, target: ConversionTarget, rate: int
) -> None:
    """FFmpeg 9.1 puts 529 silent samples before an MP3 below 32 kHz. The song is all there."""

    song = _wav(tmp_path / "song.wav", _tune(rate=rate), rate)
    stage = tmp_path / f".stage{target.suffix}"
    assert _convert(song, stage, ConversionOptions(target)).output_frames


@pytest.mark.parametrize("fault", ["apad=pad_dur=0.1", "atrim=end=13.95"])
@pytest.mark.parametrize("rate", [16_000, 22_050])
def test_a_low_rate_song_of_another_length_is_refused(
    tmp_path: Path, rate: int, fault: str
) -> None:
    song = _wav(tmp_path / "song.wav", _tune(rate=rate), rate)
    options = ConversionOptions(ConversionTarget.MP3)
    with pytest.raises(ConversionVerificationError):
        _convert(song, tmp_path / ".stage.mp3", options, fault=fault)


@pytest.mark.parametrize("gain", [-16.0, None])
def test_overloaded_float_audio_needs_room_in_an_integer_file(
    ffmpeg: str, tmp_path: Path, gain: float | None
) -> None:
    """Gain may bring the samples back into range before integer conversion."""

    song, stage = tmp_path / "song.ogg", tmp_path / ".stage.flac"
    noise = "aevalsrc='(random(0)-0.5)*5':s=48000:d=8"
    _ffmpeg(ffmpeg, "-f", "lavfi", "-i", noise, "-c:a", "libvorbis", str(song))
    options = ConversionOptions(ConversionTarget.FLAC)
    if gain is None:
        with pytest.raises(ConversionVerificationError, match="clip"):
            _convert(song, stage, options)
        assert not stage.exists()
    else:
        assert _convert(song, stage, options, gain_db=gain).output_frames == 48_000 * 8


def _one_wrong_byte(ffmpeg: str, song: Path, folder: Path) -> Path:
    """A copy that ffmpeg decodes without a word, though one byte of the sound is another."""

    data = song.read_bytes()
    for seed in range(200):
        changed = bytearray(data)
        changed[random.Random(seed).randrange(len(data) // 4, len(data) * 3 // 4)] ^= 0x55
        copy = folder / f"wrong{seed}{song.suffix}"
        copy.write_bytes(changed)
        run = run_streaming(
            [ffmpeg, "-nostdin", "-v", "error", "-i", str(copy), "-f", "null", "-"],
            timeout=60,
            on_stdout=None,
            is_cancelled=None,
        )
        if run.returncode == 0 and not run.stderr:
            return copy
        copy.unlink()
    raise AssertionError("No quiet damage was found.")


@pytest.mark.parametrize("target", ["wav", "mp3", "leveled"])
@pytest.mark.parametrize("name", ["flac", "wv"])
def test_a_song_that_fails_its_own_checksum_is_never_encoded(
    ffmpeg: str, songs: dict[str, Path], tmp_path: Path, name: str, target: str
) -> None:
    source = _one_wrong_byte(ffmpeg, songs[name], tmp_path)
    options = ConversionOptions(ConversionTarget(target if target != "leveled" else "flac"))
    stage = tmp_path / f".stage{options.target.suffix}"
    with pytest.raises(ConversionVerificationError, match=DAMAGED):
        _convert(source, stage, options, gain_db=-4.0 if target == "leveled" else None)
    assert not stage.exists()


def test_a_flac_without_a_checksum_of_its_audio_is_judged_by_its_frames(
    ffmpeg: str, songs: dict[str, Path], tmp_path: Path
) -> None:
    song = tmp_path / "song.flac"
    data = bytearray(songs["flac"].read_bytes())
    data[26:42] = bytes(16)
    song.write_bytes(data)
    options = ConversionOptions(ConversionTarget.WAV)
    assert _convert(song, tmp_path / ".whole.wav", options).method == "identical_pcm"
    wrong = _one_wrong_byte(ffmpeg, song, tmp_path)
    with pytest.raises(ConversionVerificationError, match=DAMAGED):
        _convert(wrong, tmp_path / ".wrong.wav", options)


@pytest.mark.parametrize("bits", [8, 16, 24, 32])
def test_a_wav_is_read_from_the_file_as_ffmpeg_decodes_it(
    ffmpeg: str, songs: dict[str, Path], tmp_path: Path, bits: int
) -> None:
    song = tmp_path / "song.wav"
    encoder = "pcm_u8" if bits == 8 else f"pcm_s{bits}le"
    noise = "aeval='val(0)+(random(0)-0.5)*0.01|val(0)':channel_layout=stereo"
    _ffmpeg(ffmpeg, "-i", str(songs["wav"]), "-af", noise, "-c:a", encoder, str(song))
    asked: list[Any] = []

    def runner(command: Any, **options: Any) -> Any:
        asked.append(command)
        return run_streaming(command, **options)

    shape: dict[str, Any] = {"ffmpeg": ffmpeg, "channels": 2, "sample_rate": RATE}
    pieces: list[bytes] = []
    own = read_song(song, **shape, runner=runner, listener=pieces.append)
    decoded = decode_audio(song, **shape, sample_format="s32le", runner=runner)
    assert len(asked) == 1, "the WAV itself needs no decoder"
    assert (own.sha256, own.sample_frames, own.clean) == (decoded.sha256, SECONDS * RATE, True)
    assert hashlib.sha256(b"".join(pieces)).hexdigest() == own.sha256
    if bits in {16, 24}:  # what ffmpeg can write as FLAC: right by its own checksum
        flac = tmp_path / "song.flac"
        _ffmpeg(ffmpeg, "-i", str(song), "-bits_per_raw_sample", str(bits), str(flac))
        assert read_song(flac, **shape, runner=runner).sha256 == own.sha256


def _level(samples: array[int], *, piece: int = 65_536) -> SongLevel:
    level, wide = SongLevel(1, RATE, RATE), array("i", (value << 16 for value in samples))
    sound = wide.tobytes()
    for start in range(0, len(sound), piece):
        level.feed(sound[start : start + piece])
    return level


def test_the_level_is_the_same_however_the_sound_comes_in_and_names_the_place() -> None:
    tune = _tune(seconds=4.25)
    level = _level(tune)
    assert level.finish().moments == _level(tune, piece=1_001).finish().moments
    assert len(level.moments[0]) == 42
    assert level_fault(level, _level(tune), LOSSLESS_ROOM, bits=16) is None
    for decibels in (-2.2, 2.2):
        other = array("h", (int(value * 10 ** (decibels / 20)) for value in tune))
        assert level_fault(level, _level(other), LOSSLESS_ROOM, bits=16)
        assert level_fault(level, _level(other), LOSSLESS_ROOM, gain_db=decibels, bits=16) is None
    tune[RATE * 2 : RATE * 2 + RATE // 5] = array("h", bytes(RATE // 5 * 2))
    for room, bits in ((LOSSLESS_ROOM, 16), (LOSSY_ROOM, None)):
        fault = level_fault(level, _level(tune), room, bits=bits)
        assert fault == "The new file has a gap, noise or a wrong level at 0:02."


def test_a_silent_copy_of_a_few_clicks_is_seen_too() -> None:
    clicks = array("h", bytes(RATE * 5 * 2))
    for place in (RATE * 2 + 80, RATE * 4 + 5_100):  # between the picks
        clicks[place] = 2_000
    level, silence = _level(clicks), array("h", bytes(len(clicks) * 2))
    assert not any(any(moment) for moment in level.finish().moments[0])
    for room, bits in ((LOSSLESS_ROOM, 16), (LOSSY_ROOM, None)):
        assert level_fault(level, _level(clicks), room, bits=bits) is None
        fault = level_fault(level, _level(silence), room, bits=bits)
        assert fault == "The new file has a gap, noise or a wrong level at 0:02."


@pytest.mark.parametrize("fault", ["", *FAULTS])
def test_mp2_to_mp3_is_held_against_the_song_too(
    ffmpeg: str,
    songs: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    song, copy = tmp_path / "song.mp3", tmp_path / "copy.mp3"
    _ffmpeg(ffmpeg, "-i", str(songs["wav"]), "-c:a", "mp2", "-f", "mp2", str(song))
    facts = mp2_conversion.mpeg_stream_facts(song)
    assert facts is not None and facts.layer == 2
    real = mp2_conversion._run

    def run(arguments: Any, **options: Any) -> Any:
        if fault and arguments[-1] == str(copy):
            arguments = [*arguments[:-1], "-af", FAULTS[fault], arguments[-1]]
        return real(arguments, **options)

    monkeypatch.setattr(mp2_conversion, "_run", run)
    made = mp2_conversion.convert_to_layer3(
        ffmpeg, song, copy, facts=facts, bitrate_choice="cbr_320"
    )
    checked = mp2_conversion.verify_conversion(ffmpeg, song, made)
    assert checked["checks"]["same_level"] is not bool(fault), checked
    assert checked["verified"] is not bool(fault)


@pytest.mark.parametrize("target", ConversionTarget)
@pytest.mark.parametrize("gain", [None, -4.0])
@pytest.mark.parametrize("loud", [False, True])
def test_a_vorbis_song_made_of_a_vorbis_song_is_not_refused(
    ffmpeg: str,
    songs: dict[str, Path],
    tmp_path: Path,
    target: ConversionTarget,
    gain: float | None,
    loud: bool,
) -> None:
    """FFmpeg 4.4 (Ubuntu 22.04) complains about the time stamps of such a file. It is good."""

    first, song = tmp_path / "first.ogg", tmp_path / "song.ogg"
    vorbis = ("-c:a", "libvorbis", "-q:a", "4")
    louder = f"volume={6 if loud else 1}"
    _ffmpeg(ffmpeg, "-i", str(songs["wav"]), "-af", louder, *vorbis, str(first))
    # As another program makes it: 4.4 itself complains here, and its file starts a moment late.
    again = [ffmpeg, "-nostdin", "-v", "error", "-i", str(first), *vorbis, str(song)]
    made = run_streaming(again, timeout=60, on_stdout=None, is_cancelled=None)
    assert made.returncode == 0
    stage = tmp_path / f".stage{target.suffix}"
    assert _convert(song, stage, ConversionOptions(target), gain_db=gain).output_frames


@pytest.mark.parametrize(
    ("said", "counted"),
    [
        ("[s32le @ 0x55] Application provided invalid, non monotonically increasing dts to muxer "
         "in stream 0: 44160 >= 43840\n    Last message repeated 2 times", 0),
        ("[s32le @ 0x55] Application provided invalid, non monotonically increasing dts to muxer "
         "in stream 0: 44160 >= 43840\n[vorbis @ 0x56] Invalid partition order.\n"
         "    Last message repeated 2 times", 2),
        ("[ogg @ 0x55] Application provided invalid, non monotonically increasing dts to muxer "
         "in stream 0: 44160 >= 43840", 1),
    ],
)  # fmt: skip
def test_only_the_time_stamps_of_raw_sound_are_no_complaint(said: str, counted: int) -> None:
    def runner(_command: Any, *, on_stdout: Any, **_more: Any) -> CompletedRun:
        on_stdout(bytes(8))
        return CompletedRun(returncode=0, stderr=said)

    decoded = decode_pcm_command(
        ["ffmpeg"], timeout=1, sample_format="s32le", channels=2, sample_rate=RATE, runner=runner
    )
    assert (decoded.error_lines, decoded.clean) == (counted, not counted)
