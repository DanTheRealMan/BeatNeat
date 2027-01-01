"""One file boundary for planned writes. A checkpoint can only omit work, never approve it."""

from __future__ import annotations

import errno
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

from beatneat.application.backup_policy import BackupPolicyError
from beatneat.automation.writer_permit import WriterPermitRefused
from beatneat.config import UserSettings
from beatneat.db.writer_lease import WriterLeaseUnavailableError

Action = Literal["go", "skip", "stop"]
THRESHOLD = "failure_threshold"
_ACTIVE: ContextVar[BatchFailures | None] = ContextVar("batch_files", default=None)
_PREVIOUS: ContextVar[Mapping[str, Any] | None] = ContextVar("batch_previous", default=None)


def policy_settings(settings: UserSettings) -> dict[str, Any]:
    """Keep existing plan digests. Only the pause policy uses the limit."""
    values: dict[str, Any] = {"batch_failure_policy": settings.batch_failure_policy}
    if settings.batch_failure_policy == "pause":
        values["batch_failure_limit"] = settings.batch_failure_limit
    return values


@contextmanager
def continuation(segments: Sequence[Any]) -> Iterator[None]:
    previous = (
        segments[-1].get("result") if segments and isinstance(segments[-1], Mapping) else None
    )
    token = _PREVIOUS.set(
        previous
        if isinstance(previous, Mapping)
        and (
            previous.get("stop_reason") == THRESHOLD
            or (
                segments[-1].get("status") == "paused"
                and (previous.get("full_auto_remaining") or previous.get("file_run") == "resync")
            )
        )
        else None
    )
    try:
        yield
    finally:
        _PREVIOUS.reset(token)


def unsafe(error: object) -> str | None:
    """Prefer typed causes. Some older transaction receipts retain only a diagnostic."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, (WriterLeaseUnavailableError, WriterPermitRefused)):
            return "writer_unavailable"
        if isinstance(error, OSError) and (
            error.errno == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112)
        ):
            return "disk_full"
        if isinstance(error, BackupPolicyError):
            return "unsafe_backup"
        if isinstance(error, Mapping):
            if error.get("recovery_required") or error.get("backup_verified") is False:
                return "unsafe_backup"
            message = " ".join(
                str(error.get(k) or "") for k in ("code", "reason", "error", "message")
            )
        else:
            message = str(error)
        message = message.casefold().replace("_", " ")
        if any(
            word in message
            for word in (
                "writer lease",
                "writer unavailable",
                "writerleaseunavailable",
                "writerpermitrefused",
                "write ownership",
            )
        ):
            return "writer_unavailable"
        if any(
            word in message
            for word in (
                "no space left",
                "disk full",
                "disk is full",
                "not enough space",
                "errno 28",
                "winerror 112",
                "sqlite full",
            )
        ):
            return "disk_full"
        if any(
            word in message
            for word in ("backup", "back-up", "recovery required", "recovery copy", "recovery file")
        ):
            return "unsafe_backup"
        error = error.__cause__ or error.__context__ if isinstance(error, BaseException) else None
    return None


class BatchFailures:
    """Count each planned file once, across batches. Continue gets a new allowance."""

    def __init__(self, settings: UserSettings, total: int, kind: str) -> None:
        self.policy = settings.batch_failure_policy
        self.limit = settings.batch_failure_limit
        self.total = total
        self.kind = kind
        previous = _PREVIOUS.get()
        self.previous = previous if previous and previous.get("file_run") == kind else {}
        self.start = int(self.previous.get("file_position", 0)) if kind != "restore" else 0
        self.done = self.start
        self.failed = self.skipped = 0
        self.reason: str | None = None
        self.changed_song: str | None = None
        self.failed_removals: dict[str, dict[str, Any]] = {}

    @property
    def per_file(self) -> bool:
        return self.policy not in ("stop", "continue")

    @contextmanager
    def listen(self) -> Iterator[None]:
        token = _ACTIVE.set(self)
        try:
            yield
        finally:
            _ACTIVE.reset(token)

    def plex_steps(self, folders: list[list[str]]) -> tuple[list[list[str]], set[int]]:
        """Keep the folder pacing. Only the new policies serialize Plex's concurrent edits."""
        if not self.per_file:
            return folders, set(range(1, len(folders)))
        steps: list[list[str]] = []
        pauses: set[int] = set()
        for folder in folders:
            if steps:
                pauses.add(len(steps))
            steps.extend([path] for path in folder)
        return steps, pauses

    def record(
        self, error: object = None, *, skipped: bool = False, count: int = 1, batch: bool = False
    ) -> Action:
        if count <= 0:
            return "go"
        self.done += count
        if error is None:
            if skipped:
                self.skipped += count
                return "skip"
            return "go"
        self.failed += count
        self.reason = unsafe(error) or self.reason
        if not self.reason:
            if self.policy == "stop_file":
                self.reason = "file_failed"
            elif self.policy == "pause" and self.failed >= self.limit and self.done < self.total:
                self.reason = THRESHOLD
            elif batch and self.policy == "stop":
                self.reason = "batch_failed"
        return "stop" if self.reason else "skip"

    def document(self, status: str, stop: str | None) -> dict[str, Any]:
        remaining = max(0, self.total - self.done)
        reason = self.reason or stop
        result: dict[str, Any] = {
            "file_counts": {
                "failed": self.failed,
                "skipped": self.skipped,
                "not_started": remaining,
            },
            "stop_reason": reason,
            "status": status,
        }
        if reason == THRESHOLD and remaining:
            result.update(status="paused", paused=True, file_position=self.done, file_run=self.kind)
        elif status == "completed" and (self.failed or remaining or reason):
            result["status"] = "failed" if self.failed == self.done - self.start else "partial"
        return result


def active() -> BatchFailures | None:
    return _ACTIVE.get()
