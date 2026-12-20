"""0.7.88 part B: reading a file's audio-quality profile (``audio/quality_analysis``).

Header facts are read without a decoder (a synthetic FLAC, an MP3 whose first frame carries a
LAME tag built byte by byte). The decoded measurements need ffmpeg: those tests generate their
audio with ffmpeg itself (pink noise; an MP3 encoded with a 16 kHz lowpass then decoded into a
FLAC or re-encoded at 320 kbps; a clipped and a truncated file) and are skipped where ffmpeg is
not installed (CI's Linux runners may lack it). Synthetic files only.
"""

from __future__ import annotations

import shutil
import struct
import subprocess  # nosec B404
from pathlib import Path

import pytest

from beatneat.audio import quality_analysis as analysis
from beatneat.audio.synthetic_media import mpeg_frames, write_flac
from beatneat.domain import audio_quality as aq

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


def _ffmpeg(*arguments: str) -> None:
    assert FFMPEG is not None
    subprocess.run(  # nosec B603
        [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-y", *arguments],
        check=True,
        capture_output=True,
    )


def _noise(path: Path, seconds: float = 8.0, amplitude: float = 0.3) -> Path:
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"anoisesrc=d={seconds}:c=pink:r=44100:a={amplitude}",
        "-ac",
        "2",
        str(path),
    )
    return path


def _lame_mp3(path: Path) -> Path:
    """An MP3 whose first frame carries an Info header and a LAME tag: LAME 3.99, VBR (mtrh),
    lowpass 19.6 kHz, quality -V 2 (Xing quality 78), then 120 silent Layer III frames."""

    frames = mpeg_frames(layer=3, frames=121, kbps=128)
    length = len(frames) // 121
    first = bytearray(frames[:length])
    info = b"Info" + struct.pack(">III", 0x1 | 0x2 | 0x8, 120, 120 * length) + struct.pack(">I", 78)
    lame = bytearray(36)
    lame[0:9] = b"LAME3.99r"
    lame[9] = 0x04  # revision 0, VBR method 4 (mtrh)
    lame[10] = 196  # lowpass 19,600 Hz
    lame[20] = 128
    first[36 : 36 + len(info) + 36] = info + bytes(lame)
    path.write_bytes(bytes(first) + frames[length:])
    return path


def test_flac_header_facts_without_a_decoder(tmp_path: Path) -> None:
    flac = write_flac(tmp_path / "a.flac", seconds=2.0, sample_rate=44_100, channels=2)
    header = analysis.read_header(flac)
    assert header.codec == "flac" and header.lossless and header.bits_per_sample == 16
    assert header.sample_rate == 44_100 and header.channels == 2 and header.md5_present
    profile = analysis.analyse_file(flac, ffmpeg=None)
    assert profile.status == "decoder_missing" and profile.decoded is None
    assert profile.header == header
    assert analysis.analyse_file(flac, ffmpeg=None, decode=False).status == "header_only"
    assert analysis.flac_md5(flac) is not None


def test_the_lame_tag_names_the_encoder_mode_preset_and_lowpass(tmp_path: Path) -> None:
    header = analysis.read_header(_lame_mp3(tmp_path / "v2.mp3"))
    assert header.codec == "mp3" and not header.lossless
    assert header.bitrate_mode == "vbr" and header.lowpass_hz == 19_600
    assert header.encoder is not None and header.encoder.startswith("LAME 3.99")
    assert header.encoder_settings is not None and "V 2" in header.encoder_settings.upper()
    assert aq.encoder_tier(header) == 3
    # A frame without a LAME tag: no encoder, no lowpass, and the profile still reads.
    plain = tmp_path / "plain.mp3"
    plain.write_bytes(mpeg_frames(layer=3, frames=60, kbps=192))
    facts = analysis.read_header(plain)
    assert facts.encoder is None and facts.lowpass_hz is None and facts.bitrate_kbps == 192


def test_an_unreadable_file_is_a_failed_profile(tmp_path: Path) -> None:
    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"not audio at all" * 10)
    profile = analysis.analyse_file(broken, ffmpeg=None)
    assert profile.status == "failed" and profile.error and profile.header.codec == "mp3"


@needs_ffmpeg
def test_a_flac_made_from_an_mp3_shows_its_lowpass_and_a_true_flac_does_not(
    tmp_path: Path,
) -> None:
    source = _noise(tmp_path / "noise.wav")
    _ffmpeg("-i", str(source), "-c:a", "flac", str(tmp_path / "real.flac"))
    _ffmpeg(
        "-i",
        str(source),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        "-cutoff",
        "16000",
        str(tmp_path / "low.mp3"),
    )
    _ffmpeg(
        "-i",
        str(tmp_path / "low.mp3"),
        "-c:a",
        "flac",
        "-sample_fmt",
        "s16",
        str(tmp_path / "fake.flac"),
    )
    real = analysis.analyse_file(tmp_path / "real.flac", ffmpeg=FFMPEG)
    fake = analysis.analyse_file(tmp_path / "fake.flac", ffmpeg=FFMPEG)
    assert real.status == "analysed" and fake.status == "analysed"
    assert real.decoded is not None and fake.decoded is not None
    assert real.decoded.md5_ok is True and fake.decoded.md5_ok is True
    assert real.decoded.whole_file and real.decoded.decoded_seconds == pytest.approx(8.0, abs=0.1)
    real_verdict = aq.transcode_assessment(real.header, real.decoded, "balanced")
    fake_verdict = aq.transcode_assessment(fake.header, fake.decoded, "balanced")
    assert real_verdict is not None and not real_verdict.suspected
    assert fake_verdict is not None and fake_verdict.suspected
    assert fake_verdict.implied_kbps == 128
    assert real.decoded.effective_bits == 16 and real.decoded.loudness_lufs is not None
    assert real.decoded.dynamic_range_db is not None and real.decoded.clipped_runs == 0


@needs_ffmpeg
def test_an_upconverted_mp3_and_vbr_against_cbr(tmp_path: Path) -> None:
    source = _noise(tmp_path / "noise.wav")
    _ffmpeg(
        "-i",
        str(source),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        "-cutoff",
        "16000",
        str(tmp_path / "low.mp3"),
    )
    _ffmpeg(
        "-i",
        str(tmp_path / "low.mp3"),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "320k",
        str(tmp_path / "up320.mp3"),
    )
    _ffmpeg("-i", str(source), "-c:a", "libmp3lame", "-q:a", "2", str(tmp_path / "vbr.mp3"))
    upconverted = analysis.analyse_file(tmp_path / "up320.mp3", ffmpeg=FFMPEG)
    assert upconverted.header.bitrate_mode == "cbr" and upconverted.header.bitrate_kbps == 320
    verdict = aq.transcode_assessment(upconverted.header, upconverted.decoded, "balanced")
    assert verdict is not None and verdict.suspected and verdict.implied_kbps == 128
    settings = aq.QualitySettings()
    assert aq.equivalent_kbps(upconverted.header, settings, verdict) == 128
    assert "upconverted, about 128 kbps" in aq.summary(
        upconverted.header, upconverted.decoded, settings
    )
    vbr = analysis.analyse_file(tmp_path / "vbr.mp3", ffmpeg=FFMPEG)
    assert vbr.header.bitrate_mode == "vbr"
    assert vbr.header.encoder is not None and vbr.header.encoder.startswith("LAME")


@needs_ffmpeg
def test_clipping_and_missing_audio_are_measured(tmp_path: Path) -> None:
    loud = _noise(tmp_path / "loud.wav", seconds=6.0, amplitude=1.0)
    _ffmpeg("-i", str(loud), "-af", "volume=12dB", "-c:a", "flac", str(tmp_path / "clipped.flac"))
    clipped = analysis.analyse_file(tmp_path / "clipped.flac", ffmpeg=FFMPEG)
    assert clipped.decoded is not None and clipped.decoded.clipped_runs_per_minute > 50
    _ffmpeg("-i", str(_noise(tmp_path / "long.wav", seconds=20.0)), str(tmp_path / "long.flac"))
    data = (tmp_path / "long.flac").read_bytes()
    cut = tmp_path / "cut.flac"
    cut.write_bytes(data[: len(data) // 2])
    profile = analysis.analyse_file(cut, ffmpeg=FFMPEG)
    assert profile.decoded is not None
    missing = aq.missing_seconds(profile.decoded, profile.header.duration_seconds)
    assert missing > 5.0
    assert "s of audio missing" in aq.summary(profile.header, profile.decoded, aq.QualitySettings())


@needs_ffmpeg
def test_padded_bit_depth_upsampling_mono_content_and_a_damaged_flac(tmp_path: Path) -> None:
    # The noise source is mono duplicated into two channels: mono content in a stereo file.
    source = _noise(tmp_path / "noise.wav")
    hires = ("-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24")
    _ffmpeg("-i", str(source), *hires, str(tmp_path / "pad24.flac"))
    _ffmpeg("-i", str(source), "-ar", "96000", *hires, str(tmp_path / "up96.flac"))
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=8:c=pink:r=44100:a=0.3:seed=1",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=8:c=pink:r=44100:a=0.3:seed=2",
        "-filter_complex",
        "[0][1]amerge=inputs=2",
        *hires,
        str(tmp_path / "true24.flac"),
    )
    padded = analysis.analyse_file(tmp_path / "pad24.flac", ffmpeg=FFMPEG)
    true24 = analysis.analyse_file(tmp_path / "true24.flac", ffmpeg=FFMPEG)
    upsampled = analysis.analyse_file(tmp_path / "up96.flac", ffmpeg=FFMPEG)
    assert padded.header.bits_per_sample == 24 and true24.header.bits_per_sample == 24
    assert aq.effective_bits(padded.header, padded.decoded) == 16
    assert aq.effective_bits(true24.header, true24.decoded) == 24
    assert aq.effective_channels(padded.header, padded.decoded) == 1
    assert aq.effective_channels(true24.header, true24.decoded) == 2
    assert upsampled.header.sample_rate == 96_000
    # ffmpeg's default resampler leaks the CD band's edge up to about 25 kHz, then a brick wall.
    assert aq.effective_sample_rate(upsampled.header, upsampled.decoded) in {44_100, 48_000}
    # A damaged FLAC: the decoder reports the CRC error and the MD5 no longer matches.
    _ffmpeg("-i", str(source), "-c:a", "flac", str(tmp_path / "ok.flac"))
    data = bytearray((tmp_path / "ok.flac").read_bytes())
    middle = len(data) // 2
    data[middle : middle + 64] = bytes(byte ^ 0x5A for byte in data[middle : middle + 64])
    (tmp_path / "damaged.flac").write_bytes(bytes(data))
    damaged = analysis.analyse_file(tmp_path / "damaged.flac", ffmpeg=FFMPEG)
    assert damaged.decoded is not None and damaged.decoded.md5_ok is False
    assert damaged.decoded.decode_errors >= 1 and aq.decoder_damage(damaged.decoded)
    assert aq.error_score(damaged.decoded) < aq.error_score(padded.decoded)  # type: ignore[arg-type]


@needs_ffmpeg
def test_three_windows_read_the_start_the_middle_and_the_end(tmp_path: Path) -> None:
    source = _noise(tmp_path / "long.wav", seconds=30.0)
    _ffmpeg("-i", str(source), "-c:a", "libmp3lame", "-b:a", "192k", str(tmp_path / "a.mp3"))
    profile = analysis.analyse_file(tmp_path / "a.mp3", ffmpeg=FFMPEG, seconds=9)
    assert profile.decoded is not None and not profile.decoded.whole_file
    assert profile.decoded.seconds == pytest.approx(9.0, abs=0.5)
    assert profile.decoded.tail_start_seconds is not None and profile.decoded.tail_seconds
    assert aq.missing_seconds(profile.decoded, 30.0) < 1.0
    assert profile.decoded.md5_ok is None and profile.decoded.cutoff_hz is not None
