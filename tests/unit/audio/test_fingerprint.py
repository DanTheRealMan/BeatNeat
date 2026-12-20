"""Chromaprint fpcalc adapter behavior."""

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest

from beatneat.audio import fingerprint as fingerprint_module
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintDecodeError,
    FingerprintGenerationError,
    _run_command,
)


def test_unavailable_fpcalc_is_reported_without_running_a_command(tmp_path: Path) -> None:
    adapter = ChromaprintAdapter(executable="missing-fpcalc", which=lambda _name: None)

    availability = adapter.availability()

    assert not availability.available
    assert "missing-fpcalc" in availability.reason
    with pytest.raises(FingerprintGenerationError, match="not available"):
        adapter.fingerprint(tmp_path / "song.mp3")


@pytest.mark.parametrize(
    ("version", "platform", "expected_upgrade"),
    [
        ("1.6.0", "win32", "winget upgrade AcoustID.Chromaprint"),
        ("1.6.1", "darwin", "brew upgrade chromaprint"),
        ("1.5.1", "linux", "sudo apt install --only-upgrade libchromaprint-tools"),
        ("1.6.2", "win32", None),
        ("1.10.0", "win32", None),
    ],
)
def test_fpcalc_version_status_caches_the_probe_by_resolved_executable(
    version: str, platform: str, expected_upgrade: str | None
) -> None:
    calls: list[list[str]] = []

    def runner(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        assert kwargs["timeout"] == 3
        return subprocess.CompletedProcess(
            command, 0, stdout=f"fpcalc version {version} (FFmpeg synthetic)", stderr=""
        )

    probe = fingerprint_module.ChromaprintVersionProbe(
        which=lambda name: "resolved-fpcalc", runner=runner
    )
    status = probe.status("fpcalc", platform=platform)

    assert probe.status("alias-for-fpcalc", platform=platform) == status
    assert calls == [["resolved-fpcalc", "-version"]]
    assert status["version"] == version
    assert status["recommended_version"] == "1.6.2"
    if expected_upgrade:
        assert expected_upgrade in status["upgrade_commands"]
        assert "Fingerprinting still works" in (status["warning"] or "")
    else:
        assert status["warning"] is None


def test_fpcalc_version_timeout_is_cached_and_never_disables_fingerprinting() -> None:
    calls: list[list[str]] = []

    def runner(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[-1] == "-version":
            raise subprocess.TimeoutExpired(command, 3)
        return subprocess.CompletedProcess(
            command, 0, stdout='{"duration": 181.25, "fingerprint": "AQADtM"}', stderr=""
        )

    probe = fingerprint_module.ChromaprintVersionProbe(which=lambda _name: "fpcalc", runner=runner)
    adapter = ChromaprintAdapter(which=lambda _name: "fpcalc", runner=runner)
    for _ in range(2):
        status = probe.status("fpcalc")
        assert status["available"]
        assert status["version"] is None
    assert calls == [["fpcalc", "-version"]]
    assert adapter.fingerprint(Path("synthetic.flac")).fingerprint == "AQADtM"


def test_fpcalc_uses_json_mode_without_shell_and_parses_result(tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"not-real-audio")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def runner(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"duration": 181.25, "fingerprint": "AQADtM..."}),
            stderr="",
        )

    adapter = ChromaprintAdapter(
        executable="fpcalc",
        which=lambda _name: r"C:\Tools\fpcalc.exe",
        runner=runner,
    )

    result = adapter.fingerprint(song)

    assert result.duration_seconds == 181.25
    assert result.fingerprint == "AQADtM..."
    command, kwargs = calls[0]
    assert command == [
        r"C:\Tools\fpcalc.exe",
        "-json",
        "-algorithm",
        "2",
        str(song),
    ]
    assert "shell" not in kwargs
    assert kwargs["timeout"] == 120.0


def test_full_track_fingerprint_disables_fpcalcs_default_prefix_limit(tmp_path: Path) -> None:
    song = tmp_path / "long recording.flac"

    def runner(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert command == ["fpcalc", "-json", "-algorithm", "2", "-length", "0", str(song)]
        return subprocess.CompletedProcess(
            command, 0, stdout='{"duration": 310, "fingerprint": "AQADtM..."}', stderr=""
        )

    adapter = ChromaprintAdapter(which=lambda _name: "fpcalc", runner=runner)
    assert adapter.fingerprint(song, full_track=True).duration_seconds == 310


def _chunk(start: float, seconds: float, fingerprint: str) -> str:
    return json.dumps({"timestamp": start, "duration": seconds, "fingerprint": fingerprint})


@pytest.mark.parametrize("tail", [1.0, 30.0])
def test_review_uses_the_first_print_and_the_whole_decoded_time(tail: float) -> None:
    chunks = []

    def runner(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert command[4:6] == ["-length", "0"] and command[6] == "-chunk"
        chunks.append(int(command[7]))
        if chunks[-1] == 120:
            output = _chunk(0, 120, "first")
            # fpcalc omits a last chunk too short to fingerprint.
            if tail > 3:
                output += "\n" + _chunk(120, tail, "rest")
        else:
            assert chunks[-1] > 120 + tail
            output = _chunk(0, 120 + tail, "longer")
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

    adapter = ChromaprintAdapter(which=lambda _name: "fpcalc", runner=runner)
    adapter.measure_duration = True
    result = adapter.fingerprint(Path("song.flac"))
    assert result.fingerprint == "first" and result.duration_seconds == 120 + tail
    assert len(chunks) == (2 if tail < 3 else 1)


@pytest.mark.parametrize(
    "output",
    [
        '{"duration": 118, "fingerprint": "estimated"}',
        _chunk(1, 50, "late"),
        _chunk(0, 120, "first") + "\n" + _chunk(121, 15, "gap"),
        _chunk(0, 70, "short") + "\n" + _chunk(70, 15, "unexpected"),
        _chunk(0, 120, "first") + "\n" + _chunk(120, 20, ""),
    ],
)
def test_review_refuses_unmeasured_or_incomplete_fpcalc_results(output: str) -> None:
    def runner(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr="")

    adapter = ChromaprintAdapter(which=lambda _name: "fpcalc", runner=runner)
    adapter.measure_duration = True
    with pytest.raises(FingerprintGenerationError):
        adapter.fingerprint(Path("song.flac"))


@pytest.mark.parametrize(
    ("return_code", "stdout", "stderr", "message"),
    [
        (1, "", "decoder failed", "decoder failed"),
        (0, "not-json", "", "invalid JSON"),
        (0, '{"duration": 10}', "", "fingerprint"),
        (0, '{"duration": -1, "fingerprint": "abc"}', "", "duration"),
        (0, '{"duration": 0, "fingerprint": "abc"}', "", "duration"),
        (0, '{"duration": NaN, "fingerprint": "abc"}', "", "duration"),
        (0, '{"duration": Infinity, "fingerprint": "abc"}', "", "duration"),
    ],
)
def test_fpcalc_failures_are_explainable(
    tmp_path: Path,
    return_code: int,
    stdout: str,
    stderr: str,
    message: str,
) -> None:
    def runner(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, return_code, stdout=stdout, stderr=stderr)

    adapter = ChromaprintAdapter(
        executable="fpcalc",
        which=lambda _name: "fpcalc",
        runner=runner,
    )

    with pytest.raises(FingerprintGenerationError, match=message):
        adapter.fingerprint(tmp_path / "song.mp3")


def test_only_an_fpcalc_error_exit_is_a_decode_failure(tmp_path: Path) -> None:
    """0.7.18: a non-zero exit (fpcalc read the file and failed) may use a repaired copy."""

    def adapter(return_code: int, stdout: str, stderr: str) -> ChromaprintAdapter:
        def runner(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(command, return_code, stdout=stdout, stderr=stderr)

        return ChromaprintAdapter(executable="fpcalc", which=lambda _name: "fpcalc", runner=runner)

    partial = json.dumps({"duration": 301.69, "fingerprint": "AQAALkmU"})
    error = "ERROR: Error reading from the audio source (Invalid data found when processing input)"
    with pytest.raises(FingerprintDecodeError, match="Invalid data found"):
        # fpcalc 1.6 prints a partial fingerprint of the audio before the error; it is not used.
        adapter(3, partial, error).fingerprint(tmp_path / "song.mp3")
    with pytest.raises(FingerprintGenerationError) as invalid_json:
        adapter(0, "not-json", "").fingerprint(tmp_path / "song.mp3")
    assert not isinstance(invalid_json.value, FingerprintDecodeError)


def test_fpcalc_rejects_oversized_fingerprint_payload(tmp_path: Path) -> None:
    def runner(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"duration": 180, "fingerprint": "A" * 1_000_001}),
            stderr="",
        )

    adapter = ChromaprintAdapter(
        executable="fpcalc",
        which=lambda _name: "fpcalc",
        runner=runner,
    )

    with pytest.raises(FingerprintGenerationError, match="too large"):
        adapter.fingerprint(tmp_path / "song.mp3")


def test_default_runner_bounds_real_subprocess_output() -> None:
    completed = _run_command(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(b'x' * 2_000_001)",
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=10.0,
    )

    assert completed.returncode != 0
    assert completed.stdout == ""
    assert "safe size limit" in completed.stderr


def test_default_runner_suppresses_windows_console_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each fpcalc child uses CREATE_NO_WINDOW on Windows."""

    observed: dict[str, object] = {}

    class FakeProcess:
        stdout = BytesIO(b'{"duration": 1, "fingerprint": "abc"}')
        stderr = BytesIO()

        def wait(self, *, timeout: float | None = None) -> int:
            observed["timeout"] = timeout
            return 0

        def kill(self) -> None:
            observed["killed"] = True

    def fake_popen(command: list[str], **kwargs: object) -> FakeProcess:
        observed["command"] = command
        observed.update(kwargs)
        return FakeProcess()

    monkeypatch.setattr(fingerprint_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(fingerprint_module.sys, "platform", "win32")
    monkeypatch.setattr(
        fingerprint_module.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False
    )

    completed = _run_command(
        ["fpcalc", "song.mp3"],
        capture_output=True,
        check=False,
        text=True,
        timeout=10.0,
    )

    assert completed.returncode == 0
    assert observed["creationflags"] == 0x08000000
    assert observed["shell"] is False
