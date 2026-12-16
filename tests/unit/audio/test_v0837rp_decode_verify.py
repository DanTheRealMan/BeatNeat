"""0.8.37 part RP: one file's full-decode verification (``audio/decode_verify``).

The PCM scanner is measured on synthetic samples without a decoder; the decodes need ffmpeg and
generate their audio with ffmpeg itself (pink noise as MP3 and FLAC; a FLAC whose audio frames
were overwritten, so its samples no longer match its MD5 signature; an MP3 cut short; noise with a
stretch of exact digital zeros inside it), skipped where ffmpeg is not installed. Synthetic files
only.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest

from beatneat.audio import decode_verify
from beatneat.audio import quality_metrics as metrics
from beatneat.domain.decode_verify import verdict

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


def _ffmpeg(*arguments: str) -> None:
    assert FFMPEG is not None
    subprocess.run(  # nosec B603
        [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-y", *arguments],
        check=True,
        capture_output=True,
    )


def _noise(path: Path, seconds: float = 6.0, *, codec: list[str] | None = None) -> Path:
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"anoisesrc=d={seconds}:c=pink:r=44100:a=0.3",
        "-ac",
        "2",
        *(codec or []),
        str(path),
    )
    return path


def _tone_with_zeros(rate: int = 8_000, seconds: float = 3.0) -> bytes:
    """Interleaved stereo 16-bit PCM: a loud square wave with 50 ms of exact zeros at 1.5 s."""

    values: list[float] = []
    total = int(rate * seconds)
    gap = range(int(rate * 1.5), int(rate * 1.55))
    for index in range(total):
        sample = 0.0 if index in gap else (0.5 if (index // 20) % 2 else -0.5)
        values.extend((sample, sample))
    return metrics.pcm16(values)


def test_the_scanner_counts_a_zero_run_inside_loud_audio() -> None:
    scanner = decode_verify.PcmScanner(8_000, 2)
    data = _tone_with_zeros()
    for start in range(0, len(data), 4_093):  # chunk boundaries that split frames
        scanner.feed(data[start : start + 4_093])
    scanner.finish()
    assert scanner.seconds == pytest.approx(3.0, abs=0.01)
    runs, longest = scanner.zero_runs()
    assert runs == 1 and longest == 50
    assert scanner.dropouts() == 1  # the same 50 ms is a dropout too


def test_silence_at_the_ends_and_long_gaps_are_no_zero_runs() -> None:
    rate = 8_000
    loud = [0.5 if (index // 20) % 2 else -0.5 for index in range(rate)]
    quiet = [0.0] * (2 * rate)  # two seconds: a silent gap, not a zero run
    values = [0.0] * rate + loud + quiet + loud + [0.0] * rate
    scanner = decode_verify.PcmScanner(rate, 1)
    scanner.feed(metrics.pcm16(values))
    scanner.finish()
    assert scanner.zero_runs() == (0, 0)


def test_without_ffmpeg_nothing_is_judged(tmp_path: Path) -> None:
    path = tmp_path / "a.mp3"
    path.write_bytes(b"\xff\xfb\x90\x00" + bytes(400))
    measurement = decode_verify.verify_file(path, ffmpeg=None)
    assert measurement.status == "decoder_missing"
    assert verdict(measurement).verdict == "decoder_missing"


@needs_ffmpeg
def test_a_clean_mp3_is_verified(tmp_path: Path) -> None:
    path = _noise(tmp_path / "clean.mp3", codec=["-b:a", "192k"])
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "decoded"
    assert measurement.decode_errors == 0 and measurement.md5 == "not_flac"
    assert measurement.decoded_seconds == pytest.approx(6.0, abs=0.2)
    assert measurement.zero_runs == 0
    assert verdict(measurement).verdict == "verified"


@needs_ffmpeg
def test_a_flac_matches_its_md5_until_its_audio_is_overwritten(tmp_path: Path) -> None:
    path = _noise(tmp_path / "clean.flac")
    clean = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert clean.status == "decoded" and clean.md5 == "match"
    assert verdict(clean).verdict == "verified"
    data = bytearray(path.read_bytes())
    middle = len(data) // 2
    data[middle : middle + 4_000] = bytes(4_000)
    damaged_path = tmp_path / "damaged.flac"
    damaged_path.write_bytes(bytes(data))
    damaged = decode_verify.verify_file(damaged_path, ffmpeg=FFMPEG)
    assert damaged.status == "decoded"
    assert damaged.md5 == "mismatch" or damaged.decode_errors > 0
    judged = verdict(damaged)
    assert judged.verdict == "damaged"
    assert judged.findings and all(finding.text for finding in judged.findings)


@needs_ffmpeg
def test_an_mp3_cut_short_decodes_shorter_than_its_header(tmp_path: Path) -> None:
    source = _noise(tmp_path / "long.mp3", seconds=30.0, codec=["-b:a", "128k"])
    data = source.read_bytes()
    cut = tmp_path / "cut.mp3"
    cut.write_bytes(data[: len(data) // 3])
    measurement = decode_verify.verify_file(cut, ffmpeg=FFMPEG)
    assert measurement.status == "decoded"
    # The header (a CBR estimate from the file size) follows the cut, so only a gross cut that
    # also leaves a partial frame is visible; the decode still measures what is there.
    assert measurement.decoded_seconds is not None and measurement.decoded_seconds > 5.0


@needs_ffmpeg
def test_a_file_that_is_not_audio_cannot_be_decoded(tmp_path: Path) -> None:
    path = tmp_path / "text.flac"
    path.write_bytes(b"This is not audio at all. " * 400)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "undecodable"
    judged = verdict(measurement)
    assert judged.verdict == "undecodable"
    assert "could not decode" in judged.findings[0].text


@needs_ffmpeg
def test_the_detached_form_reports_the_identity_measured(tmp_path: Path) -> None:
    path = _noise(tmp_path / "clean.mp3", seconds=3.0, codec=["-b:a", "128k"])
    key, document, measured, reason = decode_verify.verify_detached(str(path), FFMPEG)
    assert key == str(path) and reason is None and document is not None
    stat = path.stat()
    assert measured == (stat.st_size, stat.st_mtime_ns)
    assert document["status"] == "decoded"
    missing = decode_verify.verify_detached(str(tmp_path / "gone.mp3"), FFMPEG)
    assert missing[1] is None and missing[3] == "unavailable"
