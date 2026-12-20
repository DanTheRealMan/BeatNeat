"""Read-only, bounded SMB reliability probes and fault-matrix evidence."""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath
from typing import Protocol

from beatneat.audio.media import is_library_media_path

_MAXIMUM_ENTRIES = 200
_MAXIMUM_READ_BYTES = 4096


class SmbProbeBackend(Protocol):
    def list_entries(self, root: Path, limit: int) -> tuple[Path, ...]: ...

    def identity(self, path: Path) -> tuple[int, int]: ...

    def read_prefix(self, path: Path, maximum_bytes: int) -> int: ...


class FileSystemSmbBackend:
    def list_entries(self, root: Path, limit: int) -> tuple[Path, ...]:
        entries: list[Path] = []
        with os.scandir(root) as iterator:
            for entry in iterator:
                if len(entries) >= limit:
                    break
                if entry.is_file(follow_symlinks=False) and is_library_media_path(entry.name):
                    entries.append(Path(entry.path))
        return tuple(entries)

    def identity(self, path: Path) -> tuple[int, int]:
        value = path.stat(follow_symlinks=False)
        return value.st_size, value.st_mtime_ns

    def read_prefix(self, path: Path, maximum_bytes: int) -> int:
        with path.open("rb") as handle:
            return len(handle.read(maximum_bytes))


@dataclass(frozen=True, slots=True)
class SmbReliabilityReport:
    status: str
    entry_count: int
    readable_count: int
    changed_identity_count: int
    case_collision_count: int
    longest_path_characters: int
    list_latency_ms: int
    reconnected_after_retry: bool
    write_attempted: bool = False
    error_kind: str | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


def probe_smb_root(
    root: Path,
    *,
    backend: SmbProbeBackend | None = None,
    require_unc: bool = True,
) -> SmbReliabilityReport:
    """Probe enumeration, reconnection, reads, and stale identities without writing."""
    if require_unc and not _is_unc_path(root):
        raise ValueError("SMB validation requires an absolute UNC share path.")
    implementation = backend or FileSystemSmbBackend()
    started = time.monotonic()
    reconnected = False
    try:
        entries = implementation.list_entries(root, _MAXIMUM_ENTRIES)
    except OSError as first_error:
        try:
            entries = implementation.list_entries(root, _MAXIMUM_ENTRIES)
        except OSError as second_error:
            return SmbReliabilityReport(
                status="unavailable",
                entry_count=0,
                readable_count=0,
                changed_identity_count=0,
                case_collision_count=0,
                longest_path_characters=0,
                list_latency_ms=round((time.monotonic() - started) * 1000),
                reconnected_after_retry=False,
                error_kind=type(second_error).__name__ or type(first_error).__name__,
            )
        reconnected = True
    list_latency = round((time.monotonic() - started) * 1000)
    readable = 0
    changed = 0
    identities: dict[str, str] = {}
    collisions = 0
    longest = 0
    permission_error = False
    for path in entries:
        path_text = str(path)
        longest = max(longest, len(path_text))
        normalized = path_text.casefold()
        previous = identities.get(normalized)
        if previous is not None and previous != path_text:
            collisions += 1
        identities[normalized] = path_text
        try:
            before = implementation.identity(path)
            implementation.read_prefix(path, _MAXIMUM_READ_BYTES)
            after = implementation.identity(path)
        except PermissionError:
            permission_error = True
            continue
        except OSError:
            continue
        readable += 1
        if before != after:
            changed += 1
    if changed:
        status = "identity_changed"
    elif permission_error:
        status = "permission_limited"
    elif collisions:
        status = "case_collision"
    elif reconnected:
        status = "reconnected"
    else:
        status = "ready"
    return SmbReliabilityReport(
        status=status,
        entry_count=len(entries),
        readable_count=readable,
        changed_identity_count=changed,
        case_collision_count=collisions,
        longest_path_characters=longest,
        list_latency_ms=list_latency,
        reconnected_after_retry=reconnected,
    )


def run_bounded_smb_probe(root: Path, *, timeout_seconds: float = 30.0) -> SmbReliabilityReport:
    """Run the potentially blocking operating-system SMB call in a killable child process."""
    if timeout_seconds <= 0 or timeout_seconds > 120:
        raise ValueError("SMB probe timeout must be between 0 and 120 seconds.")
    command = (
        [sys.executable, "smb-probe-worker", "--root", str(root)]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "beatneat", "smb-probe-worker", "--root", str(root)]
    )
    creation_flags = 0x08000000 if sys.platform == "win32" else 0
    try:
        # The argv prefix is fixed above; only the separately validated UNC root is data.
        result = subprocess.run(  # nosec B603
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_seconds,
            check=False,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired:
        return SmbReliabilityReport(
            status="timeout",
            entry_count=0,
            readable_count=0,
            changed_identity_count=0,
            case_collision_count=0,
            longest_path_characters=0,
            list_latency_ms=round(timeout_seconds * 1000),
            reconnected_after_retry=False,
            error_kind="TimeoutExpired",
        )
    if result.returncode not in (0, 1) or len(result.stdout) > 16_384:
        return SmbReliabilityReport(
            status="failed",
            entry_count=0,
            readable_count=0,
            changed_identity_count=0,
            case_collision_count=0,
            longest_path_characters=0,
            list_latency_ms=0,
            reconnected_after_retry=False,
            error_kind="WorkerFailure",
        )
    try:
        document = json.loads(result.stdout)
        return SmbReliabilityReport(**document)
    except (TypeError, ValueError, json.JSONDecodeError):
        return SmbReliabilityReport(
            status="failed",
            entry_count=0,
            readable_count=0,
            changed_identity_count=0,
            case_collision_count=0,
            longest_path_characters=0,
            list_latency_ms=0,
            reconnected_after_retry=False,
            error_kind="InvalidWorkerResponse",
        )


def _is_unc_path(path: Path) -> bool:
    windows = PureWindowsPath(str(path))
    return bool(windows.drive.startswith("\\\\") and windows.root == "\\")
