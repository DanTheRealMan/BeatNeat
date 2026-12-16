"""Local-only crash evidence and unclean-session recovery markers."""

from __future__ import annotations

import json
import os
import platform
import sys
import threading
import traceback
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any
from uuid import uuid4

from beatneat import __version__
from beatneat.process_alive import process_is_running, process_started_at

_MAX_REPORT_BYTES = 256_000
_MAX_FRAMES = 80


@dataclass(frozen=True, slots=True)
class SessionRecoveryNotice:
    """Privacy-safe summary of abandoned sessions found at startup."""

    abandoned_sessions: int = 0
    crash_report_available: bool = False

    @property
    def recovery_recommended(self) -> bool:
        return self.abandoned_sessions > 0


class CrashReportStore:
    """Write bounded reports without exception messages, locals, secrets, or full paths."""

    def __init__(self, log_dir: Path) -> None:
        self._log_dir = log_dir.resolve()
        self.report_path = self._log_dir / "crash-report.json"
        self._session_token = uuid4().hex
        self._session_path = self._log_dir / f"session-{os.getpid()}-{self._session_token}.json"
        self._previous_sys_hook: Any = None
        self._previous_thread_hook: Any = None

    def begin_session(self, *, safe_mode: bool) -> SessionRecoveryNotice:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        abandoned = 0
        for marker in self._log_dir.glob("session-*.json"):
            if marker == self._session_path or marker.is_symlink():
                continue
            pid, started = _marker_identity(marker)
            if pid is not None and process_is_running(pid) and not _id_reused(pid, started):
                continue
            abandoned += 1
            marker.unlink(missing_ok=True)
        _atomic_json_write(
            self._session_path,
            {
                "schema_version": 1,
                "pid": os.getpid(),
                # 0.8.65 review: when this process started, so a later process given the same id
                # doesn't hold the crash notice back.
                "process_started": process_started_at(os.getpid()),
                "session_token": self._session_token,
                "started_at": datetime.now(UTC).isoformat(),
                "safe_mode": safe_mode,
            },
        )
        return SessionRecoveryNotice(
            abandoned_sessions=abandoned,
            crash_report_available=(
                self.report_path.is_file() and not self.report_path.is_symlink()
            ),
        )

    def install_exception_hooks(self, *, safe_mode: bool) -> None:
        self._previous_sys_hook = sys.excepthook
        self._previous_thread_hook = threading.excepthook

        def system_hook(
            exception_type: type[BaseException],
            exception: BaseException,
            trace: TracebackType | None,
        ) -> None:
            self.record_exception(exception_type, trace, thread_name="main", safe_mode=safe_mode)
            if self._previous_sys_hook is not None:
                self._previous_sys_hook(exception_type, exception, trace)

        def thread_hook(arguments: threading.ExceptHookArgs) -> None:
            self.record_exception(
                arguments.exc_type,
                arguments.exc_traceback,
                thread_name=arguments.thread.name if arguments.thread is not None else "worker",
                safe_mode=safe_mode,
            )
            if self._previous_thread_hook is not None:
                self._previous_thread_hook(arguments)

        sys.excepthook = system_hook
        threading.excepthook = thread_hook

    def restore_exception_hooks(self) -> None:
        if self._previous_sys_hook is not None:
            sys.excepthook = self._previous_sys_hook
        if self._previous_thread_hook is not None:
            threading.excepthook = self._previous_thread_hook

    def record_exception(
        self,
        exception_type: type[BaseException],
        trace: TracebackType | None,
        *,
        thread_name: str,
        safe_mode: bool,
    ) -> None:
        frames = traceback.extract_tb(trace, limit=_MAX_FRAMES) if trace is not None else []
        frame_documents: list[dict[str, object]] = [
            {
                "module": Path(frame.filename).name,
                "function": _bounded_label(frame.name, fallback="unknown"),
                "line": max(0, frame.lineno or 0),
            }
            for frame in frames
        ]
        document = {
            "schema_version": 1,
            "recorded_at": datetime.now(UTC).isoformat(),
            "application_version": __version__,
            "python_version": platform.python_version(),
            "platform": platform.system(),
            "safe_mode": safe_mode,
            "thread": _bounded_label(thread_name, fallback="worker"),
            "exception_type": _bounded_label(exception_type.__name__, fallback="Exception"),
            "frames": frame_documents,
            "privacy": "No exception messages, locals, credentials, or full paths are collected.",
        }
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
        if len(encoded) > _MAX_REPORT_BYTES:
            document["frames"] = frame_documents[-20:]
        _atomic_json_write(self.report_path, document)

    def complete_session(self) -> None:
        try:
            document = json.loads(self._session_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return
        if document.get("session_token") == self._session_token:
            self._session_path.unlink(missing_ok=True)

    def clear_report(self) -> bool:
        if self.report_path.is_symlink():
            raise OSError("Crash report path is a symbolic link.")
        existed = self.report_path.is_file()
        self.report_path.unlink(missing_ok=True)
        return existed


def _atomic_json_write(path: Path, document: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    if len(payload) > _MAX_REPORT_BYTES:
        raise ValueError("Crash evidence exceeded its safe size limit.")
    try:
        with temporary.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _marker_identity(path: Path) -> tuple[int | None, int | None]:
    """The marker's process id and, when it recorded one, when that process started."""

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        value = document.get("pid")
        started = document.get("process_started")
    except (OSError, ValueError, AttributeError, json.JSONDecodeError):
        return None, None
    pid = value if _positive_int(value) else None
    return pid, started if _positive_int(started) else None


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _id_reused(pid: int, started: int | None) -> bool:
    """Whether the running process with ``pid`` is another one than the marker's: both start
    times are known and differ. When either is unknown (an older marker, no access) the marker's
    session is assumed to run, as before."""

    if started is None:
        return False
    now = process_started_at(pid)
    return now is not None and now != started


def _bounded_label(value: str, *, fallback: str) -> str:
    normalized = " ".join(value.split()).strip()
    return (normalized or fallback)[:120]
