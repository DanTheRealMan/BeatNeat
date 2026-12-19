"""0.8.64: "can't be decoded" needs ffmpeg's own words about the input or its stream (T1008c).

Without any audio, "Conversion failed!" alone made a result, so a full disk or a broken output was
stored as a file that can't be decoded. What ffmpeg says about the file is kept: that it could not
open it, found no audio stream, has no decoder for it, could not open the decoder, found no frame
before its end, or gave up because too much of it failed (exit code 69). The lines are recorded
from ffmpeg 8.1; the older wording is ffmpeg 4's. Child processes and synthetic files only.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess  # nosec B404
import sys
from pathlib import Path
from typing import Any

import pytest

from beatneat.audio import decode_verify
from beatneat.domain.decode_verify import verdict

_FOUND = shutil.which("ffmpeg")
FFMPEG = os.path.realpath(_FOUND) if _FOUND else None
OPENED = "Input #0, mp3, from 'case.mp3':"
INVALID = "Invalid data found when processing input"
# ffmpeg 4.4's MP3 demuxer when it finds no frame (recorded on Ubuntu 22.04, as on the Linux CI,
# from text, empty and zero-filled .mp3 files): where it could not seek, then "Invalid argument".
# The replayed file has 880 bytes (_replay).
LOW_SCORE = "[mp3 @ 0x1] Format mp3 detected only with low score of 1, misdetection possible!"
SEEK_FAILED = "[mp3 @ 0x1] Failed to read frame size: Could not seek to {offset}."
TONE = ("-f", "lavfi", "-i", "sine=frequency=997:sample_rate=44100:duration=2.4")


def _major() -> int:
    if FFMPEG is None:
        return 0
    said = subprocess.run(  # nosec B603
        [FFMPEG, "-version"], capture_output=True, text=True, check=False
    ).stdout
    match = re.match(r"ffmpeg version n?(\d+)", said)
    return int(match.group(1)) if match else 0


def _replay(tmp_path: Path, patch: pytest.MonkeyPatch, lines: list[str], code: int) -> Any:
    """verify_file over a child process that writes these lines and ends with this code."""

    path = tmp_path / "case.mp3"
    path.write_bytes(b"Synthetic input for a replayed ffmpeg run. " * 20)
    said = "\n".join(line.replace("SOURCE", str(path)) for line in lines)
    script = (
        f"import os, sys; print({said!r}, file=sys.stderr); sys.stderr.flush(); os._exit({code})"
    )
    run = decode_verify._run

    def replayed(_command: Any, **options: Any) -> Any:
        return run([sys.executable, "-c", script, "-i", str(path)], **options)

    with patch.context() as replacing:
        replacing.setattr(decode_verify, "_run", replayed)
        return decode_verify.verify_file(path, ffmpeg=sys.executable)


INPUT_FINDINGS = {
    "cannot open": [f"[in#0 @ 0x1] Error opening input: {INVALID}"],
    "cannot open, summary": [f"Error opening input files: {INVALID}"],
    "ends at once": ["[in#0 @ 000001f3c53a8f00] Error opening input: End of file"],
    "ffmpeg 4, cannot open": [f"SOURCE: {INVALID}"],
    "ffmpeg 4, ends at once": ["SOURCE: End of file"],
    "ffmpeg 4, an mp3 without a frame": [
        LOW_SCORE,
        SEEK_FAILED.format(offset=1_903),  # past the end: no frame in the whole file
        "SOURCE: Invalid argument",
    ],
    "ffmpeg 4, an empty mp3": [SEEK_FAILED.format(offset=1_026), "SOURCE: Invalid argument"],
    "cannot be split": [OPENED, f"[in#0/wv @ 0x1] Error during demuxing: {INVALID}"],
    "no audio stream": [OPENED, "Stream map '' matches no streams."],
    "no audio stream, prefixed": [
        OPENED,
        "[out#0/s16le @ 0x1] Stream map '0:a:0' matches no streams.",
    ],
    "ffmpeg 4, no stream": [OPENED, "Output file #0 does not contain any stream"],
    "no decoder": [
        OPENED,
        "[aist#0:0/none @ 0x1] Decoding requested, but no decoder found for: none",
        "Error opening output files: Invalid argument",
    ],
    "ffmpeg 4, no decoder": [OPENED, "Decoder (codec none) not found for input stream #0:0"],
    "decoder refuses it": [
        OPENED,
        f"[aist#0:0/flac @ 0x1] [dec:flac @ 0x2] Error while opening decoder: {INVALID}",
        "Error opening output file pipe:1.",
    ],
    "decoder refuses its setup": [
        OPENED,
        "[aist#0:0/alac @ 0x1] [dec:alac @ 0x2] Error while opening decoder: Invalid argument",
    ],
    "ffmpeg 4, decoder refuses it": [
        OPENED,
        f"Error while opening decoder for input stream #0:0 : {INVALID}",
    ],
    "no frame before its end": [
        OPENED,
        "[af#0:0 @ 0x1] Cannot determine format of input 0:0 after EOF",
        "Conversion failed!",
    ],
    "ffmpeg 4, no frame before its end": [
        OPENED,
        "Cannot determine format of input stream 0:0 after EOF",
        "Error marking filters as finished",
        "Conversion failed!",
    ],
}

NO_FINDINGS = {
    "nothing said": [],
    # The seek failed inside the file: it could not be read there.
    "ffmpeg 4, an mp3 that can't be read": [
        LOW_SCORE,
        SEEK_FAILED.format(offset=600),
        "SOURCE: Invalid argument",
    ],
    # "Invalid argument" alone says nothing about the file (an option, a protocol).
    "ffmpeg 4, invalid argument": ["SOURCE: Invalid argument"],
    "conversion failed": ["Conversion failed!"],
    "conversion failed after opening": [OPENED, "Conversion failed!"],
    "disk full": [
        OPENED,
        "[out#1/md5 @ 0x123] Error opening output: No space left on device",
        "Conversion failed!",
    ],
    "output refused": [
        OPENED,
        f"[out#0/s16le @ 0x1] Error opening output file pipe:1: {INVALID}",
        f"Error opening output files: {INVALID}",
    ],
    "output broke": [
        OPENED,
        "[out#0/s16le @ 0x1] Error writing trailer: Broken pipe",
        "Conversion failed!",
    ],
    "encoder failed": [
        OPENED,
        "[aost#0:0/pcm_s16le @ 0x1] [enc:pcm_s16le @ 0x2] Error while opening encoder: Invalid "
        "argument",
        "Conversion failed!",
    ],
    "filter failed": [
        OPENED,
        f"[Parsed_ebur128_0 @ 0x1] {INVALID}",
        "[fc#0 @ 0x1] Error sending frames to consumers: Invalid argument",
        "Conversion failed!",
    ],
    "out of memory": [
        OPENED,
        "[aist#0:0/flac @ 0x1] [dec:flac @ 0x2] Error while opening decoder: Cannot allocate "
        "memory",
    ],
    "one bad frame, then the output": [
        OPENED,
        "[mp3float @ 0x1] Header missing",
        "[aist#0:0/mp3 @ 0x1] [dec:mp3float @ 0x2] Error submitting packet to decoder: " + INVALID,
        "[out#0/s16le @ 0x1] Error muxing a packet: No space left on device",
        "Conversion failed!",
    ],
    "a title that reads like one": [
        OPENED,
        "    title           : Stream map '' matches no streams.",
        "                    : Error opening input files: End of file",
        "Conversion failed!",
    ],
    "a name that reads like one": [
        "Input #0, mp3, from 'Error opening input: End of file.mp3':",
        "Output #0, s16le, to 'Stream map matches no streams.txt':",
        "Conversion failed!",
    ],
}


@pytest.mark.parametrize("said", sorted(INPUT_FINDINGS))
def test_what_ffmpeg_says_about_the_file_is_a_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, said: str
) -> None:
    measurement = _replay(tmp_path, monkeypatch, INPUT_FINDINGS[said], 1)
    assert measurement.status == "undecodable", measurement.error
    assert measurement.failed is None


@pytest.mark.parametrize("said", sorted(NO_FINDINGS))
def test_what_ffmpeg_says_about_its_output_is_no_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, said: str
) -> None:
    measurement = _replay(tmp_path, monkeypatch, NO_FINDINGS[said], 1)
    assert measurement.status == "incomplete" and measurement.failed


@pytest.mark.parametrize("code", [0, 69])
def test_a_run_that_ended_well_without_audio_must_have_opened_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    """69: ffmpeg decoded the file and too much of it failed. Another program in ffmpeg's place
    may end with either code and never opens anything."""

    opened = _replay(tmp_path, monkeypatch, [OPENED, "Conversion failed!"], code)
    assert opened.status == "undecodable" and opened.failed is None
    other = _replay(tmp_path, monkeypatch, ["usage: another program"], code)
    assert other.status == "incomplete" and other.failed
    title = _replay(tmp_path, monkeypatch, ["    title : Input #0, mp3, from 'x':"], code)
    assert title.status == "incomplete"


@pytest.mark.parametrize("code", [None, -9, 0xC0000005])
def test_a_decoder_killed_after_an_input_message_has_no_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int | None
) -> None:
    from beatneat.audio.quality_analysis import _Run

    path = tmp_path / "case.wv"
    path.write_bytes(b"wvpk")
    run = _Run(returncode=code, opened=True, no_audio=True)
    monkeypatch.setattr(decode_verify, "_run", lambda *_args, **_options: run)
    measurement = decode_verify.verify_file(path, ffmpeg="fake")
    assert measurement.status == "incomplete" and measurement.failed


def _ffmpeg(*arguments: str) -> None:
    assert FFMPEG is not None
    subprocess.run(  # nosec B603
        [FFMPEG, "-nostdin", "-v", "error", "-y", *arguments], check=True, capture_output=True
    )


def _tone(path: Path, codec: str) -> bytearray:
    _ffmpeg(*TONE, "-c:a", codec, str(path))
    return bytearray(path.read_bytes())


def _broken(tmp_path: Path, kind: str) -> Path:
    if kind == "lyrics":
        path = tmp_path / "lyrics.mp3"
        path.write_bytes(b"[00:01.00]one line\n[00:02.00]another line\n" * 300)
    elif kind == "flac headers only":
        path = tmp_path / "case.flac"
        path.write_bytes(_tone(path, "flac")[:146])
    elif kind == "flac stream information":
        path = tmp_path / "case.flac"
        data = _tone(path, "flac")
        data[8:26] = bytes(18)
        path.write_bytes(data)
    elif kind == "wavpack cut short":
        path = tmp_path / "case.wv"
        data = _tone(path, "wavpack")
        path.write_bytes(data[: int(len(data) * 0.3)])
    elif kind == "wma cut short":
        path = tmp_path / "case.wma"
        path.write_bytes(_tone(path, "wmav2")[:600])
    elif kind == "wav of an unknown kind":
        path = tmp_path / "case.wav"
        data = _tone(path, "pcm_s16le")
        struct.pack_into("<H", data, 20, 0x1234)
        path.write_bytes(data)
    else:  # a video without sound
        path = tmp_path / "case.m4a"
        video = tmp_path / "case.mp4"
        source = ("-f", "lavfi", "-i", "color=red:size=64x64:duration=1")
        _ffmpeg(*source, "-c:v", "mpeg4", str(video))
        shutil.copyfile(video, path)
    return path


@pytest.mark.skipif(_major() < 7, reason="the recorded lines are those of a newer ffmpeg")
@pytest.mark.parametrize(
    "kind",
    [
        "lyrics",
        "flac headers only",
        "flac stream information",
        "wma cut short",
        "wav of an unknown kind",
        "video only",
    ],
)
def test_files_that_hold_no_audio_ffmpeg_can_decode(tmp_path: Path, kind: str) -> None:
    measurement = decode_verify.verify_file(_broken(tmp_path, kind), ffmpeg=FFMPEG)
    assert measurement.status == "undecodable", (kind, measurement.error)


@pytest.mark.skipif(_major() < 7, reason="the recorded lines are those of a newer ffmpeg")
def test_a_cut_short_wavpack_is_found_even_if_ffmpeg_plays_the_start(tmp_path: Path) -> None:
    measurement = decode_verify.verify_file(_broken(tmp_path, "wavpack cut short"), ffmpeg=FFMPEG)
    assert measurement.header_seconds == 2.4
    judged = verdict(measurement)
    if measurement.status == "undecodable":  # ffmpeg 8.1
        assert measurement.decoded_seconds == 0
        assert judged.verdict == "undecodable"
    else:  # ffmpeg 9.1 can still play part of the file
        assert measurement.status == "decoded", measurement.error
        assert measurement.decoded_seconds and measurement.short_seconds > 1
        assert any(finding.code == "decoded_short" for finding in judged.findings)
        assert judged.verdict in {"attention", "damaged"}


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
def test_an_output_ffmpeg_cannot_write_is_no_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "case.mp3"
    _tone(path, "libmp3lame")
    run = decode_verify._run
    target = str(tmp_path / "no such folder" / "out.pcm")

    def elsewhere(command: Any, **options: Any) -> Any:
        return run([target if part == "pipe:1" else part for part in command], **options)

    monkeypatch.setattr(decode_verify, "_run", elsewhere)
    measurement = decode_verify.verify_file(path, ffmpeg=FFMPEG)
    assert measurement.status == "incomplete" and measurement.failed
