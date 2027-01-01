"""Synthetic ReplayGain regressions."""

import math
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.audio.loudness import (
    LoudnessMeasurement,
    R128Meter,
    combine_loudness,
    measure_loudness,
)
from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.domain.loudness import LoudnessTags


def test_album_loudness_apply_gate_to_member_blocks() -> None:
    loud = LoudnessMeasurement(((-10000, 10),), 0.5)
    quiet = LoudnessMeasurement(((-40000, 100),), 0.25)
    combined = combine_loudness([loud, quiet])
    assert combined.integrated_lufs == pytest.approx(-10.0)
    assert combined.peak == 0.5
    assert LoudnessTags.measured(
        loud.integrated_lufs, loud.peak, reference_lufs=-18
    ).document() == {
        "REPLAYGAIN_TRACK_GAIN": "-8.00 dB",
        "REPLAYGAIN_TRACK_PEAK": "0.500000",
    }


def test_measure_real_tone_without_mutating_file(tmp_path: Path) -> None:
    import wave

    ffmpeg = resolve_ffmpeg(None)
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for the synthetic tone")

    path = tmp_path / "tone.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        output.writeframes(
            b"".join(
                struct.pack("<h", int(10000 * math.sin(2 * math.pi * 1000 * n / 48000)))
                for n in range(48000)
            )
        )
    before = path.read_bytes()
    sample = measure_loudness(path, ffmpeg=ffmpeg, true_peak=False)
    true = measure_loudness(path, ffmpeg=ffmpeg, true_peak=True)
    assert sample.integrated_lufs == pytest.approx(-13.3, abs=0.5)
    assert true.integrated_lufs == pytest.approx(sample.integrated_lufs, abs=0.01)
    assert sample.peak == pytest.approx(10000 / 32768, abs=0.0001)
    assert true.peak == pytest.approx(sample.peak, abs=0.004)
    assert path.read_bytes() == before


@pytest.mark.parametrize("proven", [True, False])
def test_silence_that_ffmpeg_reads_as_no_number_has_no_loudness(proven: bool) -> None:
    """In digital silence after music, its sum can end a rounding below zero: ``nan``."""

    said = ["-70.0", "-20.0", "-20.0", "-20.0", "-20.0", "nan", "nan", "-inf"]
    meter = R128Meter(False)
    for number, reading in enumerate(said):
        meter.feed(f"frame:{number} pts:{number * 4800}\nlavfi.r128.M={reading}\n".encode())
        # Break only the last window in the negative case. Both NaNs still have
        # four independently silent intervals.
        rms = "-20" if number < 2 or (number == 7 and not proven) else "-inf"
        meter.feed(f"lavfi.astats.Overall.RMS_level={rms}\n".encode())
    run = SimpleNamespace(
        cancelled=False, timed_out=False, returncode=0, errors=0, tail=["Peak level dB: -17.0"]
    )
    if proven:
        assert meter.result(run).blocks == ((-20_000, 2),)  # type: ignore[arg-type]
    else:
        with pytest.raises(ValueError, match="invalid loudness"):
            meter.result(run)  # type: ignore[arg-type]


def test_reported_nan_samples_explain_an_invalid_measurement() -> None:
    meter = R128Meter(False)
    meter.feed(b"frame:0 pts:0\nlavfi.r128.M=nan\nlavfi.astats.Overall.RMS_level=nan\n")
    run = SimpleNamespace(
        cancelled=False, timed_out=False, returncode=0, errors=0, tail=["Number of NaNs: 12"]
    )
    with pytest.raises(ValueError, match="samples of this song are not numbers"):
        meter.result(run)  # type: ignore[arg-type]


def test_a_song_with_samples_that_are_no_numbers_is_refused(tmp_path: Path) -> None:
    ffmpeg = resolve_ffmpeg(None)
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for the synthetic tone")
    rate = 48_000
    sound = [0.3 * math.sin(2 * math.pi * 440 * n / rate) for n in range(2 * rate)]
    for name, broken in (("whole", 0), ("broken", 1)):
        samples = [*sound[:rate], *[math.nan] * broken, *sound[rate:]]
        data = struct.pack(f"<{len(samples)}f", *samples)
        head = struct.pack("<HHIIHH", 3, 1, rate, rate * 4, 4, 32)
        (tmp_path / f"{name}.wav").write_bytes(
            b"RIFF"
            + struct.pack("<I", 36 + len(data))
            + b"WAVEfmt "
            + struct.pack("<I", len(head))
            + head
            + b"data"
            + struct.pack("<I", len(data))
            + data
        )
    measured = measure_loudness(tmp_path / "whole.wav", ffmpeg=ffmpeg, true_peak=False)
    assert measured.integrated_lufs == pytest.approx(-13.5, abs=1)
    for true_peak in (False, True):
        with pytest.raises(ValueError, match="not numbers"):
            measure_loudness(tmp_path / "broken.wav", ffmpeg=ffmpeg, true_peak=true_peak)


@pytest.mark.parametrize(
    "suffix", [".mp3", ".mp2", ".flac", ".ogg", ".opus", ".ape", ".wma", ".m4a"]
)
def test_staged_write_keeps_exact_unrelated_tags_and_audio(tmp_path: Path, suffix: str) -> None:
    from mutagen.id3 import ID3, TXXX

    from beatneat.audio.id3_writer import ManagedID3Values, stage_id3_copy
    from beatneat.audio.loudness_tags import read_loudness_tags, stage_loudness_copy
    from beatneat.audio.media import media_audio_payload_digest
    from beatneat.audio.synthetic_media import (
        mp4_aac_bytes,
        mpeg_frames,
        write_ape,
        write_flac,
        write_mp2,
        write_ogg_opus,
        write_ogg_vorbis,
        write_wma,
    )
    from beatneat.audio.tag_preservation import capture

    source = tmp_path / f"original{suffix}"
    if suffix == ".mp3":
        source.write_bytes(mpeg_frames(layer=3))
        tag = ID3()
        tag.add(TXXX(encoding=3, desc="Private", text=["one", "two"]))
        tag.save(source)
    elif suffix == ".m4a":
        source.write_bytes(mp4_aac_bytes())
    elif suffix == ".opus":
        write_ogg_opus(source, comments={"R128_TRACK_GAIN": "128"}, output_gain=64)
    else:
        fixtures = {
            ".mp2": write_mp2,
            ".flac": write_flac,
            ".ogg": write_ogg_vorbis,
            ".ape": write_ape,
            ".wma": write_wma,
        }
        fixtures[suffix](source)
    destination = tmp_path / f"staged{suffix}"
    loudness = LoudnessTags.measured(-14.0, 0.5, reference_lufs=-18)
    values = ManagedID3Values(
        title=None,
        artist=None,
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        date=None,
        genre=None,
        loudness_tags=loudness,
    )
    before = source.read_bytes()
    digest = media_audio_payload_digest(source)
    original_tags = capture(source)
    stage_id3_copy(source, destination, values)
    assert source.read_bytes() == before
    assert media_audio_payload_digest(destination) == digest
    assert read_loudness_tags(destination) == {name: (value,) for name, value in loudness.items}
    after = capture(destination)
    for key, values_by_key in original_tags.values_by_key().items():
        assert after.values_by_key()[key] == values_by_key

    cleared = tmp_path / f"cleared{suffix}"
    stage_loudness_copy(
        destination, cleared, None, clear=frozenset(name for name, _ in loudness.items)
    )
    expected = {"R128_TRACK_GAIN": ("128",)} if suffix == ".opus" else {}
    assert read_loudness_tags(cleared, include_r128=True) == expected
    assert media_audio_payload_digest(cleared) == digest
    cleared_tags = capture(cleared).values_by_key()
    for key, values_by_key in original_tags.values_by_key().items():
        assert cleared_tags[key] == values_by_key


@pytest.mark.parametrize("true_peak", [False, True])
def test_full_decode_can_measure_on_the_same_ffmpeg_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    true_peak: bool,
) -> None:
    import hashlib

    from beatneat.audio import decode_verify
    from beatneat.audio.synthetic_media import write_flac

    ffmpeg = resolve_ffmpeg(None)
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for the synthetic tone")
    path = write_flac(tmp_path / "tone.flac", seconds=2.0, sample_rate=48_000)
    expected = measure_loudness(path, ffmpeg=ffmpeg, true_peak=true_peak)
    calls = []
    run = decode_verify._run

    def invoke(command, **options):
        calls.append(command)
        return run(command, **options)

    monkeypatch.setattr(decode_verify, "_run", invoke)
    _, document, identity, reason = decode_verify.verify_detached(
        str(path),
        ffmpeg,
        loudness_true_peak=true_peak,
    )
    assert identity is not None and reason is None and document is not None
    assert document["decode_errors"] == 0 and document["md5"] == "match"
    assert len(calls) == 1
    digest, blocks, peak = document["_reusable_loudness"]
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    assert blocks == expected.blocks
    assert peak == pytest.approx(expected.peak, abs=0.0001)


def test_failed_loudness_filter_keeps_the_independent_full_decode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.audio import decode_verify
    from beatneat.audio.quality_analysis import _Run
    from beatneat.audio.synthetic_media import write_flac

    ffmpeg = resolve_ffmpeg(None)
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for the synthetic tone")
    path = write_flac(tmp_path / "tone.flac")
    normal = decode_verify._run

    def invoke(command, **options):
        if options.get("on_stderr") is not None:
            return _Run(returncode=1, tail=["Synthetic optional filter failure."])
        return normal(command, **options)

    monkeypatch.setattr(decode_verify, "_run", invoke)
    _, document, identity, reason = decode_verify.verify_detached(
        str(path),
        ffmpeg,
        loudness_true_peak=True,
    )
    assert identity is not None and reason is None and document is not None
    assert document["status"] == "decoded" and document["md5"] == "match"
    assert "_reusable_loudness" not in document
