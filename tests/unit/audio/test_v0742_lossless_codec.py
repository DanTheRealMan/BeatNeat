"""ffmpeg adapter of the lossless conversion (0.7.42), without needing ffmpeg.

A recording runner stands in for the process: it checks the argument list (never a shell string,
never an overwrite) and feeds stdout the way ffmpeg would. ``run_streaming`` itself is exercised
with the Python interpreter as the child process.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from tests.unit.application.lossless_conversion_support import fake_flac_bytes, wav_bytes

from beatneat.audio.lossless_codec import (
    CompletedRun,
    FfmpegCodec,
    LosslessCodecCancelled,
    LosslessCodecError,
    LosslessDecodeError,
    read_flac_streaminfo,
    read_flac_vorbis_comments,
    read_wav_info_tags,
    run_streaming,
)


class Runner:
    def __init__(
        self,
        *,
        stdout: bytes = b"",
        returncode: int = 0,
        stderr: str = "",
        timed_out: bool = False,
        cancelled: bool = False,
        error: OSError | None = None,
    ) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.timed_out = timed_out
        self.cancelled = cancelled
        self.error = error
        self.commands: list[list[str]] = []
        self.timeouts: list[float] = []

    def __call__(
        self,
        command: Sequence[str],
        *,
        timeout: float,
        on_stdout: Callable[[bytes], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        if self.error is not None:
            raise self.error
        assert isinstance(command, list) and all(isinstance(part, str) for part in command)
        self.commands.append(command)
        self.timeouts.append(timeout)
        if on_stdout is not None:
            for start in range(0, len(self.stdout), 7):
                on_stdout(self.stdout[start : start + 7])
        return CompletedRun(
            returncode=self.returncode,
            stderr=self.stderr,
            timed_out=self.timed_out,
            cancelled=self.cancelled,
        )


def _which(found: dict[str, str]) -> Callable[[str], str | None]:
    return lambda name: found.get(name)


FFMPEG = str(Path("/opt/ffmpeg/bin/ffmpeg"))
FFPROBE = str(Path(FFMPEG).with_name("ffprobe"))
FOUND = {"ffmpeg": FFMPEG, FFPROBE: FFPROBE}


def test_availability_needs_ffmpeg_and_ffprobe() -> None:
    missing = FfmpegCodec(which=_which({})).availability()
    assert missing.available is False and missing.ffmpeg is None
    assert "ffmpeg executable 'ffmpeg' was not found" in missing.reason
    assert "disabled" in missing.reason
    no_probe = FfmpegCodec(which=_which({"ffmpeg": "/x/ffmpeg"})).availability()
    assert no_probe.available is False and no_probe.ffmpeg == "/x/ffmpeg"
    assert "ffprobe was not found" in no_probe.reason
    on_path = FfmpegCodec(which=_which({"ffmpeg": "/x/ffmpeg", "ffprobe": "/y/ffprobe"}))
    assert on_path.availability().ffprobe == "/y/ffprobe"
    sibling = FfmpegCodec(executable=" ", which=_which(FOUND)).availability()
    assert sibling.available is True
    assert (sibling.ffmpeg, sibling.ffprobe) == (FFMPEG, FFPROBE)
    with pytest.raises(LosslessCodecError, match="not found"):
        FfmpegCodec(which=_which({})).probe(Path("a.wav"))


def test_probe_reads_the_first_audio_stream() -> None:
    document = {
        "streams": [
            {
                "codec_name": "pcm_s24le",
                "sample_fmt": "s32",
                "sample_rate": "96000",
                "channels": 2,
                "bits_per_sample": 24,
                "bits_per_raw_sample": "24",
            }
        ],
        "format": {"duration": "12.5", "format_name": "wav"},
    }
    runner = Runner(stdout=json.dumps(document).encode())

    facts = FfmpegCodec(which=_which(FOUND), runner=runner).probe(Path("in.wav"))

    assert (facts.codec_name, facts.sample_format, facts.sample_rate) == ("pcm_s24le", "s32", 96000)
    assert (facts.channels, facts.bits_per_sample, facts.duration_seconds) == (2, 24, 12.5)
    assert runner.commands[0][0] == FFPROBE
    assert runner.commands[0][-1] == "in.wav"
    assert "a:0" in runner.commands[0]


@pytest.mark.parametrize(
    ("runner", "error", "message"),
    [
        (Runner(stdout=b'{"streams": []}'), LosslessDecodeError, "no audio stream"),
        (Runner(returncode=1, stderr="Invalid data"), LosslessDecodeError, "Invalid data"),
        (Runner(stdout=b"not json"), LosslessCodecError, "invalid JSON"),
        (Runner(stdout=b"[1]"), LosslessCodecError, "unexpected document"),
        (
            Runner(stdout=b'{"streams": [{"codec_name": "pcm_s16le"}]}'),
            LosslessDecodeError,
            "format",
        ),
        (Runner(stdout=b"x" * 300_000), LosslessCodecError, "oversized"),
        (Runner(error=FileNotFoundError("gone")), LosslessCodecError, "could not start"),
    ],
)
def test_probe_failures(runner: Runner, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        FfmpegCodec(which=_which(FOUND), runner=runner).probe(Path("in.wav"))


def test_encode_runs_one_decode_for_the_flac_and_the_reference_pcm(tmp_path: Path) -> None:
    source = tmp_path / "-odd name.wav"
    source.write_bytes(b"RIFF")
    pcm = bytes(range(256)) * 9
    runner = Runner(stdout=pcm)

    digest = FfmpegCodec(which=_which(FOUND), runner=runner).encode_flac(
        source,
        tmp_path / ".stage.flac",
        sample_bits=24,
        compression_level=8,
        comments=(("TITLE", 'Say "Hi"; rm -rf'), ("TRACKNUMBER", "3")),
    )

    assert digest.md5 == hashlib.md5(pcm).hexdigest() and digest.byte_count == len(pcm)
    command = runner.commands[0]
    assert command[0] == FFMPEG
    assert "-n" in command and "-nostdin" in command and "-xerror" in command
    assert command[command.index("-i") + 1] == str(source)
    assert command.count("-map_metadata") == 2
    assert command[command.index("-metadata") : command.index("-metadata") + 2] == [
        "-metadata",
        'TITLE=Say "Hi"; rm -rf',
    ]
    assert command[command.index("-compression_level") + 1] == "8"
    assert str(tmp_path / ".stage.flac") in command
    assert command[-3:] == ["-f", "s24le", "pipe:1"]
    assert "pcm_s24le" in command
    assert runner.timeouts[0] >= 120.0


def test_encode_and_decode_refuse_what_they_cannot_do_losslessly(tmp_path: Path) -> None:
    codec = FfmpegCodec(which=_which(FOUND), runner=Runner(stdout=b"x"))
    with pytest.raises(LosslessCodecError, match="between 0 and 8"):
        codec.encode_flac(
            tmp_path / "a.wav",
            tmp_path / "b.flac",
            sample_bits=16,
            compression_level=12,
            comments=(),
        )
    with pytest.raises(LosslessCodecError, match="32-bit"):
        codec.pcm_digest(tmp_path / "a.wav", sample_bits=32)
    eight = Runner(stdout=b"\x80\x81")
    FfmpegCodec(which=_which(FOUND), runner=eight).pcm_digest(tmp_path / "a.wav", sample_bits=8)
    assert eight.commands[0][-5:] == ["-c:a", "pcm_u8", "-f", "u8", "pipe:1"]


@pytest.mark.parametrize(
    ("runner", "error", "message"),
    [
        (Runner(stdout=b"pcm", returncode=1, stderr="corrupt"), LosslessDecodeError, "exit code 1"),
        (Runner(stdout=b"pcm", stderr="Packet corrupt"), LosslessDecodeError, "Packet corrupt"),
        (Runner(), LosslessDecodeError, "no decodable audio"),
        (Runner(stdout=b"pcm", timed_out=True), LosslessCodecError, "time limit"),
        (Runner(stdout=b"pcm", cancelled=True), LosslessCodecCancelled, "cancelled"),
        (Runner(error=PermissionError("denied")), LosslessCodecError, "could not start"),
    ],
)
def test_decode_failures(runner: Runner, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        FfmpegCodec(which=_which(FOUND), runner=runner).pcm_digest(Path("a.flac"), sample_bits=16)


def test_flac_streaminfo_and_vorbis_comments_are_read_from_the_bytes(tmp_path: Path) -> None:
    pcm = bytes(range(200)) * 4
    flac = tmp_path / "a.flac"
    flac.write_bytes(
        fake_flac_bytes(
            pcm,
            rate=48_000,
            channels=2,
            bits=24,
            comments=(("title", "A=B"), ("ARTIST", "Ünïcode")),
        )
    )

    info = read_flac_streaminfo(flac)

    assert (info.sample_rate, info.channels, info.bits_per_sample) == (48_000, 2, 24)
    assert info.total_samples == len(pcm) // 6
    assert info.md5 == hashlib.md5(pcm).hexdigest()
    assert read_flac_vorbis_comments(flac) == (("TITLE", "A=B"), ("ARTIST", "Ünïcode"))
    no_comments = tmp_path / "b.flac"
    streaminfo_only = bytearray(flac.read_bytes()[:42])
    streaminfo_only[4] = 0x80  # last metadata block
    no_comments.write_bytes(bytes(streaminfo_only))
    assert read_flac_vorbis_comments(no_comments) == ()
    broken = tmp_path / "c.flac"
    broken.write_bytes(b"fLaC" + bytes([0x84, 0, 0, 8]) + b"\xff\xff\xff\x7f\0\0\0\0")
    with pytest.raises(LosslessCodecError, match="malformed"):
        read_flac_vorbis_comments(broken)
    for bad in (b"ID3\x04" + bytes(60), b"fLaC" + bytes([1, 0, 0, 34]) + bytes(34)):
        other = tmp_path / "bad.flac"
        other.write_bytes(bad)
        with pytest.raises(LosslessCodecError):
            read_flac_streaminfo(other)
    with pytest.raises(LosslessCodecError, match="FLAC stream marker"):
        read_flac_vorbis_comments(_write(tmp_path / "id3.flac", b"ID3"))


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_wav_info_tags_are_read_wherever_the_list_chunk_is(tmp_path: Path) -> None:
    before = _write(
        tmp_path / "before.wav",
        wav_bytes(b"\0\0\0\0\0", info={"INAM": "Title", "IART": "Artist"}),
    )
    after = _write(
        tmp_path / "after.wav",
        wav_bytes(b"\0\0", info={"ICMT": "Café"}, info_after_data=True),
    )
    latin = bytearray(wav_bytes(b"\0\0", info={"IPRD": "Caf?"}))
    latin[latin.index(b"Caf?") + 3] = 0xE9  # "Café" written in Windows-1252
    latin_path = _write(tmp_path / "latin.wav", bytes(latin))

    assert read_wav_info_tags(before) == {"INAM": "Title", "IART": "Artist"}
    assert read_wav_info_tags(after) == {"ICMT": "Café"}
    assert read_wav_info_tags(latin_path) == {"IPRD": "Café"}
    assert read_wav_info_tags(_write(tmp_path / "x.wav", b"ajkg not riff")) == {}
    assert read_wav_info_tags(tmp_path / "missing.wav") == {}


def test_run_streaming_streams_stdout_and_bounds_stderr() -> None:
    chunks: list[bytes] = []
    script = (
        "import sys; sys.stdout.buffer.write(b'x' * 3_000_000); sys.stdout.flush();"
        "sys.stderr.write('e' * 100_000); sys.exit(3)"
    )

    completed = run_streaming(
        [sys.executable, "-c", script], timeout=60, on_stdout=chunks.append, is_cancelled=None
    )

    assert sum(len(chunk) for chunk in chunks) == 3_000_000
    assert completed.returncode == 3
    assert len(completed.stderr) == 64_000
    assert completed.timed_out is False and completed.cancelled is False


def test_run_streaming_kills_a_process_at_its_deadline_or_on_cancel() -> None:
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]

    timed_out = run_streaming(sleeper, timeout=0.5, on_stdout=None, is_cancelled=None)
    cancelled = run_streaming(sleeper, timeout=60, on_stdout=None, is_cancelled=lambda: True)

    assert timed_out.timed_out is True and timed_out.returncode != 0
    assert cancelled.cancelled is True and cancelled.returncode != 0
