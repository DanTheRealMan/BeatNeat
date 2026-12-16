from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from beatneat.application.source_revision import SourceChangedError, source_revision
from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    CompletedRun,
    LosslessCodecError,
)


def _command(path: Path, *, start: str = "12.000") -> list[str]:
    return [
        "fixture-ffmpeg",
        "-nostdin",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        "-ss",
        start,
        "-i",
        str(path.absolute()),
        "-map",
        "0:a:0",
        "-t",
        "12",
        "pipe:1",
    ]


def test_measurement_windows_reuse_the_one_verified_stdio_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import measurement_decode

    source = tmp_path / "source.flac"
    source.write_bytes(b"synthetic PCM input")
    active_handles = []
    seeks = []
    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: True)

    def decode(command, *, stdin, **_options):
        assert stdin is not None
        assert not os.get_inheritable(stdin.fileno())
        assert stdin.tell() == 0
        assert stdin.read(4) == b"synt"
        assert command.count("-i") == 1 and str(source) not in command
        assert command[command.index("-i") + 1] == "fd:"
        assert command[command.index("-fd") + 1] == "0"
        assert command[command.index("-protocol_whitelist") + 1] == "fd"
        options = dict(
            zip(LOCAL_AUDIO_INPUT_OPTIONS[::2], LOCAL_AUDIO_INPUT_OPTIONS[1::2], strict=True)
        )
        assert command[command.index("-format_whitelist") + 1] == options["-format_whitelist"]
        seeks.append(command[command.index("-ss") + 1])
        active_handles.append(stdin)
        return CompletedRun(0, "")

    monkeypatch.setattr(measurement_decode, "run_streaming", decode)
    with measurement_decode.measurement_runner(
        source, ffmpeg="fixture-ffmpeg", expected=source_revision(source)
    ) as runner:
        for start in ["0.000", "12.000", "24.000"]:
            assert runner(
                _command(source, start=start), timeout=1, on_stdout=None, is_cancelled=None
            ) == CompletedRun(0, "")
    assert seeks == ["0.000", "12.000", "24.000"]
    assert len(active_handles) == 3
    assert all(handle is active_handles[0] for handle in active_handles)
    assert active_handles[0].closed


@pytest.mark.parametrize("result", ["short", "extra", "line", "failed", "cancelled", "timeout"])
def test_grouped_windows_accept_only_a_complete_clean_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    import sys

    from beatneat.application import measurement_decode
    from beatneat.audio.measurement_windows import DecodeCancelled

    if sys.platform != "win32":
        pytest.skip("Windows descriptor inheritance")
    from beatneat.application import windows_measurement

    path = tmp_path / "source.flac"
    path.write_bytes(b"same song")
    expected = source_revision(path)
    calls = []

    def grouped(command, descriptors, *, on_stdout, **kwargs):
        calls.append(command)
        assert len(descriptors) == len(set(descriptors)) == 3
        assert [os.read(fd, 4) for fd in descriptors] == [b"same"] * 3
        assert not any(os.get_inheritable(fd) for fd in descriptors)
        assert str(path) not in command and command.count("fd:") == 3
        assert command.count("-protocol_whitelist") == command.count("fd") == 3
        assert command.count("-format_whitelist") == 3
        size = 3 * 15 * 11025 * 2
        on_stdout(bytes(size + {"short": -2, "extra": 2}.get(result, 0)))
        return CompletedRun(
            int(result == "failed"),
            "bad" if result == "line" else "",
            timed_out=result == "timeout",
            cancelled=result == "cancelled",
        )

    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: True)
    monkeypatch.setattr(windows_measurement, "run_three_inputs", grouped)
    with measurement_decode.measurement_runner(
        path, ffmpeg=str(tmp_path / "ffmpeg.exe"), expected=expected
    ) as runner:
        if result == "cancelled":
            with pytest.raises(DecodeCancelled):
                runner.read_three_windows((0.0, 20.0, 40.0))
        else:
            assert runner.read_three_windows((0.0, 20.0, 40.0)) is None
    assert len(calls) == 1 and source_revision(path) == expected


@pytest.mark.parametrize("when", ["before", "after"])
def test_grouped_decode_refuses_one_changed_handle_and_closes_all_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    import sys
    from contextlib import contextmanager

    from beatneat.application import measurement_decode

    if sys.platform != "win32":
        pytest.skip("Windows descriptor inheritance")
    from beatneat.application import windows_measurement

    path = tmp_path / "source.flac"
    changed = tmp_path / "other.flac"
    path.write_bytes(b"AAAA")
    changed.write_bytes(b"BBBB")
    expected = source_revision(path)
    descriptors = []
    calls = []
    real_reopen = windows_measurement.reopened

    @contextmanager
    def reopen(fd):
        with real_reopen(fd) as opened:
            descriptors.append(opened)
            yield opened

    def switch():
        with changed.open("rb") as replacement:
            os.dup2(replacement.fileno(), descriptors[1], inheritable=False)

    def decode(command, handles, *, on_stdout, **kwargs):
        calls.append(command)
        on_stdout(bytes(3 * 15 * 11025 * 2))
        switch()
        return CompletedRun(0, "")

    @contextmanager
    def substituting(fd):
        with reopen(fd) as descriptor:
            if len(descriptors) == 3 and when == "before":
                switch()
            yield descriptor

    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: True)
    monkeypatch.setattr(windows_measurement, "run_three_inputs", decode)
    monkeypatch.setattr(windows_measurement, "reopened", substituting)
    with (
        measurement_decode.measurement_runner(
            path, ffmpeg=str(tmp_path / "ffmpeg.exe"), expected=expected
        ) as runner,
        pytest.raises(SourceChangedError),
    ):
        runner.read_three_windows((0.0, 20.0, 40.0))
    assert len(calls) == int(when == "after")
    assert len(descriptors) == 3
    for fd in descriptors:
        with pytest.raises(OSError):
            os.fstat(fd)


def test_a_lost_revision_check_cannot_be_treated_as_an_unsupported_decoder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from beatneat.application import measurement_decode

    if sys.platform != "win32":
        pytest.skip("Windows descriptor inheritance")
    from beatneat.application import windows_measurement

    path = tmp_path / "source.mp3"
    path.write_bytes(b"source")
    checks = set()

    def check(path, descriptor):
        if descriptor in checks:
            raise PermissionError("Read interrupted")
        checks.add(descriptor)
        return source_revision(path)

    def decode(command, descriptors, *, on_stdout, **kwargs):
        on_stdout(bytes(3 * 15 * 11025 * 2))
        return CompletedRun(0, "")

    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: True)
    monkeypatch.setattr(windows_measurement, "run_three_inputs", decode)
    with (
        measurement_decode.measurement_runner(
            path, ffmpeg=str(tmp_path / "ffmpeg.exe"), expected=source_revision(path)
        ) as runner,
        monkeypatch.context() as context,
    ):
        context.setattr(measurement_decode, "opened_source_revision", check)
        with pytest.raises(PermissionError, match="Read interrupted"):
            runner.read_three_windows((0.0, 20.0, 40.0))


def test_measurement_runner_uses_guarded_path_on_older_ffmpeg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import measurement_decode

    source = tmp_path / "source.mp3"
    source.write_bytes(b"synthetic PCM input")
    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: False)
    calls = []

    def decode(command, **options):
        assert options.get("stdin") is None
        calls.append(command)
        return CompletedRun(0, "")

    monkeypatch.setattr(measurement_decode, "run_streaming", decode)
    with measurement_decode.measurement_runner(
        source, ffmpeg="fixture-ffmpeg", expected=source_revision(source)
    ) as runner:
        original = _command(source)
        runner(original, timeout=1, on_stdout=None, is_cancelled=None)

        with pytest.raises(LosslessCodecError, match="measurement input"):
            runner(_command(tmp_path / "other.mp3"), timeout=1, on_stdout=None, is_cancelled=None)
    assert calls == [original]


def test_measurement_runner_refuses_replacement_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import measurement_decode

    path = tmp_path / "source.flac"
    path.write_bytes(b"AAAA")
    source_stat = path.stat()
    expected = source_revision(path)
    replacement = tmp_path / "replacement.flac"
    replacement.write_bytes(b"BBBB")
    os.utime(replacement, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
    replacement.replace(path)

    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: True)
    with (
        pytest.raises(SourceChangedError),
        measurement_decode.measurement_runner(path, ffmpeg="fixture-ffmpeg", expected=expected),
    ):
        pytest.fail("A changed source acquired a decoder.")


def test_measurement_runner_detects_same_size_same_mtime_write_during_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import measurement_decode

    path = tmp_path / "source.flac"
    path.write_bytes(b"AAAA")
    # Two immediate writes can share one tick of the file clock (4 to 10 ms on Linux). Let the
    # initial fixture age before the measurement starts, then rewrite during the read.
    time.sleep(0.020)
    source_stat = path.stat()
    expected = source_revision(path)
    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: True)

    def decode(_command, **_options):
        path.write_bytes(b"BBBB")
        os.utime(path, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
        changed = source_revision(path)
        assert changed[:4] == expected[:4] and changed[-1] != expected[-1]
        return CompletedRun(0, "")

    monkeypatch.setattr(measurement_decode, "run_streaming", decode)
    with (
        pytest.raises(SourceChangedError),
        measurement_decode.measurement_runner(
            path, ffmpeg="fixture-ffmpeg", expected=expected
        ) as runner,
    ):
        runner(_command(path), timeout=1, on_stdout=None, is_cancelled=None)


def test_already_cancelled_measurement_does_not_probe_or_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import measurement_decode

    def forbidden(*_args, **_options):
        pytest.fail("A stopped measurement started an input operation.")

    missing = tmp_path / "missing.flac"
    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", forbidden)
    monkeypatch.setattr(measurement_decode, "run_streaming", forbidden)
    with measurement_decode.measurement_runner(
        missing, ffmpeg="fixture-ffmpeg", expected=(0, 0, 0, 0, 0), is_cancelled=lambda: True
    ) as runner:
        assert runner(_command(missing), timeout=1, on_stdout=None, is_cancelled=None).cancelled


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        (b"Supported file protocols:\nInput:\n  fd\n  pipe\nOutput:\n  pipe\n", True),
        (b"Supported file protocols:\nInput:\n  pipe\nOutput:\n  fd\n  pipe\n", False),
        (b"Malformed output\n  fd\n", False),
    ],
)
def test_capability_requires_the_input_fd_protocol(
    report: bytes, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import measurement_decode

    def support(command, *, on_stdout, **_options):
        assert command == ["probe-ffmpeg", "-nostdin", "-hide_banner", "-protocols"]
        on_stdout(report)
        return CompletedRun(0, "")

    monkeypatch.setattr(measurement_decode, "run_streaming", support)
    capability = measurement_decode._supports_seekable_fd.__wrapped__
    assert capability("probe-ffmpeg") is expected


@pytest.mark.parametrize("suffix", [".mp3", ".flac"])
def test_three_fd_seeks_keep_path_decoder_pcm_on_real_audio(tmp_path: Path, suffix: str) -> None:
    import shutil
    import subprocess

    from beatneat.application import measurement_decode
    from beatneat.audio.lossless_codec import run_streaming

    executable = shutil.which("ffmpeg")
    if executable is None or not measurement_decode._supports_seekable_fd(executable):
        pytest.skip("The installed FFmpeg lacks seekable descriptor input.")

    path = tmp_path / f"synthetic{suffix}"
    subprocess.run(
        [
            executable,
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0.4*sin(300*t*(1+t/40))|0.2*cos(270*t):d=66:s=44100",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )

    def extract(run, start: int) -> bytes:
        command = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            *LOCAL_AUDIO_INPUT_OPTIONS,
            "-ss",
            str(start),
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-t",
            "15",
            "-ac",
            "1",
            "-ar",
            "11025",
            "-f",
            "s16le",
            "-c:a",
            "pcm_s16le",
            "pipe:1",
        ]
        pcm = bytearray()
        assert run(command, timeout=10, on_stdout=pcm.extend, is_cancelled=None) == CompletedRun(
            0, ""
        )
        assert len(pcm) == 15 * 11_025 * 2
        return bytes(pcm)

    starts = (0, 22, 44)
    reference = [extract(run_streaming, offset) for offset in starts]
    with measurement_decode.measurement_runner(
        path, ffmpeg=executable, expected=source_revision(path)
    ) as bounded:
        assert [extract(bounded, offset) for offset in starts] == reference
