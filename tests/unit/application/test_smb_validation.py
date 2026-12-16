import subprocess
from pathlib import Path

import pytest

import beatneat.application.smb_validation as smb
from beatneat.application.smb_validation import (
    FileSystemSmbBackend,
    SmbReliabilityReport,
    probe_smb_root,
    run_bounded_smb_probe,
)


class FakeBackend:
    def __init__(self, *, list_failures: int = 0, changed: bool = False) -> None:
        self.list_failures = list_failures
        self.changed = changed
        self.identity_calls = 0

    def list_entries(self, root: Path, limit: int) -> tuple[Path, ...]:
        if self.list_failures:
            self.list_failures -= 1
            raise OSError("disconnected")
        return root / "Song.mp3", root / "song.mp3"

    def identity(self, path: Path) -> tuple[int, int]:
        self.identity_calls += 1
        return 10, self.identity_calls if self.changed else 20

    def read_prefix(self, path: Path, maximum_bytes: int) -> int:
        return min(10, maximum_bytes)


def test_fault_matrix_reports_reconnection_case_collision_and_no_writes(tmp_path: Path) -> None:
    report = probe_smb_root(
        tmp_path,
        backend=FakeBackend(list_failures=1),
        require_unc=False,
    )

    assert report.status == "case_collision"
    assert report.reconnected_after_retry
    assert report.case_collision_count == 1
    assert report.readable_count == 2
    assert not report.write_attempted


def test_fault_matrix_detects_identity_change_during_read(tmp_path: Path) -> None:
    report = probe_smb_root(tmp_path, backend=FakeBackend(changed=True), require_unc=False)

    assert report.status == "identity_changed"
    assert report.changed_identity_count == 2
    assert not report.write_attempted


def test_fault_matrix_terminalizes_repeated_disconnect(tmp_path: Path) -> None:
    report = probe_smb_root(
        tmp_path,
        backend=FakeBackend(list_failures=2),
        require_unc=False,
    )

    assert report.status == "unavailable"
    assert report.error_kind == "OSError"
    assert not report.write_attempted


class SelectiveFailureBackend(FakeBackend):
    def __init__(self, failure: type[OSError] | None = None) -> None:
        super().__init__()
        self.failure = failure

    def list_entries(self, root: Path, limit: int) -> tuple[Path, ...]:
        return (root / "only.mp3",)

    def identity(self, path: Path) -> tuple[int, int]:
        if self.failure is not None:
            raise self.failure("blocked")
        return 10, 20


def test_fault_matrix_distinguishes_permission_and_transient_read_failures(
    tmp_path: Path,
) -> None:
    denied = probe_smb_root(
        tmp_path,
        backend=SelectiveFailureBackend(PermissionError),
        require_unc=False,
    )
    unreadable = probe_smb_root(
        tmp_path,
        backend=SelectiveFailureBackend(OSError),
        require_unc=False,
    )
    ready = probe_smb_root(
        tmp_path,
        backend=SelectiveFailureBackend(),
        require_unc=False,
    )

    assert denied.status == "permission_limited"
    assert unreadable.status == "ready" and unreadable.readable_count == 0
    assert ready.status == "ready" and ready.readable_count == 1


def test_fault_matrix_reports_clean_reconnection_without_collision(tmp_path: Path) -> None:
    backend = SelectiveFailureBackend()
    backend.list_failures = 1

    def reconnecting_list(root: Path, limit: int) -> tuple[Path, ...]:
        if backend.list_failures:
            backend.list_failures -= 1
            raise OSError("disconnected")
        return (root / "only.mp3",)

    backend.list_entries = reconnecting_list  # type: ignore[method-assign]
    report = probe_smb_root(tmp_path, backend=backend, require_unc=False)
    assert report.status == "reconnected"


def test_filesystem_backend_enumerates_only_bounded_mp3_files(tmp_path: Path) -> None:
    (tmp_path / "first.mp3").write_bytes(b"12345")
    (tmp_path / "SECOND.MP3").write_bytes(b"abcdef")
    (tmp_path / "notes.txt").write_text("ignore", encoding="utf-8")
    (tmp_path / "folder.mp3").mkdir()
    backend = FileSystemSmbBackend()

    entries = backend.list_entries(tmp_path, 1)

    assert len(entries) == 1
    assert entries[0].suffix.casefold() == ".mp3"
    assert backend.identity(entries[0])[0] == entries[0].stat().st_size
    assert backend.read_prefix(entries[0], 2) == 2


def test_smb_probe_requires_unc_by_default_and_serializes_report(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="UNC"):
        probe_smb_root(tmp_path)
    assert smb._is_unc_path(Path(r"\\server\music"))
    assert not smb._is_unc_path(tmp_path)

    report = SmbReliabilityReport(
        status="ready",
        entry_count=1,
        readable_count=1,
        changed_identity_count=0,
        case_collision_count=0,
        longest_path_characters=12,
        list_latency_ms=1,
        reconnected_after_retry=False,
    )
    assert '"write_attempted": false' in report.to_json()


def _worker_report() -> SmbReliabilityReport:
    return SmbReliabilityReport(
        status="ready",
        entry_count=1,
        readable_count=1,
        changed_identity_count=0,
        case_collision_count=0,
        longest_path_characters=10,
        list_latency_ms=3,
        reconnected_after_retry=False,
    )


@pytest.mark.parametrize("timeout", [0, -1, 121])
def test_bounded_worker_validates_timeout(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout"):
        run_bounded_smb_probe(Path(r"\\server\music"), timeout_seconds=timeout)


def test_bounded_worker_handles_timeout_failure_invalid_and_valid_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = Path(r"\\server\music")

    def timeout_run(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired("probe", 2)

    monkeypatch.setattr(subprocess, "run", timeout_run)
    timed_out = run_bounded_smb_probe(root, timeout_seconds=2)
    assert timed_out.status == "timeout" and timed_out.list_latency_ms == 2000

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 7, "", "failed"),
    )
    assert run_bounded_smb_probe(root).error_kind == "WorkerFailure"

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "{" * 20_000, ""),
    )
    assert run_bounded_smb_probe(root).error_kind == "WorkerFailure"

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "not-json", ""),
    )
    assert run_bounded_smb_probe(root).error_kind == "InvalidWorkerResponse"

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args, 0, _worker_report().to_json(), ""
        ),
    )
    assert run_bounded_smb_probe(root).status == "ready"


def test_bounded_worker_uses_frozen_entrypoint_without_visible_console(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def capture(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 1, _worker_report().to_json(), "")

    monkeypatch.setattr(smb.sys, "frozen", True, raising=False)
    monkeypatch.setattr(smb.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", capture)
    report = run_bounded_smb_probe(Path(r"\\server\music"))

    assert report.status == "ready"
    assert captured["command"][1] == "smb-probe-worker"  # type: ignore[index]
    assert captured["creationflags"] == 0x08000000
