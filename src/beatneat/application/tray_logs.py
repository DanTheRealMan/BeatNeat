"""Read a bounded diagnostic tail for local display. Free text never leaves this module."""

from __future__ import annotations

import json
import os
import stat
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

from beatneat.application import recovery_limit
from beatneat.application.run_names import RUN_KINDS
from beatneat.application.volume_reachability import linux_mount_locality
from beatneat.file_locations import DataFolderStartupError, _verify_open
from beatneat.logging import diagnostic_log_files

_PART_BYTES = 64 * 1024
_LINE_BYTES = 8192
_MAX_LINES = 500

# diagnostic_event writes at INFO even for a failed operation. Interpret only known
# fields and values. Never include an event name, logger, exception, or message verbatim.
_EVENTS = {
    "desktop_started": ("Desktop", "Desktop started"),
    "desktop_closed": ("Desktop", "Desktop closed"),
    "desktop_startup_cancelled": ("Desktop", "Startup cancelled"),
    "desktop_startup_failed": ("Desktop", "Desktop startup failed"),
    "desktop_migration_refused": ("Desktop", "Database upgrade refused"),
    "desktop_exit_with_reads_running": ("Desktop", "Closed while reading"),
    "desktop_writer_lease": ("Desktop", "Checked permission to change files"),
    "bundled_fonts_fallback": ("Desktop", "Used alternative fonts"),
    "window_close_jobs": ("Desktop", "Checked running jobs before closing"),
    "window_close_server_run_not_paused": ("Server", "Could not pause the job"),
    "writer_handover": ("Server", "Checked who may change files"),
    "server_restart": ("Server", "Checked whether to restart"),
    "settings_saved": ("Settings", "Settings saved"),
    "settings_refreshed": ("Settings", "Settings refreshed"),
    "settings_refresh_failed": ("Settings", "Settings refresh failed"),
    "settings_conversion_failed": ("Settings", "Settings upgrade failed"),
    "settings_not_saved_safe_mode": ("Settings", "Skipped saving in safe mode"),
    "settings_controls_kept": ("Settings", "Kept the displayed choices"),
    "settings_save_replaced": ("Settings", "Replaced earlier choices"),
    "list_layout_read_failed": ("Desktop", "Reading list layouts failed"),
    "list_layout_save_failed": ("Desktop", "Saving list layouts failed"),
    "list_layout_damaged": ("Desktop", "Could not read a saved list layout"),
    "plex_automatic_lookup": ("Plex", "Automatic lookup"),
    "plex_automatic_sync": ("Plex", "Automatic refresh"),
    "plex_former_folder_rescan": ("Plex", "Checked a previous folder"),
    "plex_removal_rescan": ("Plex", "Checked after removal"),
    "library_statistics_not_taken": ("Library", "Statistics unavailable"),
    "duplicates_job_failed": ("Library", "Duplicate check failed"),
    "database_trigger_missing": ("Library", "A database safeguard is missing"),
    "review_release_trigger_repaired": ("Library", "Review safeguard repaired"),
    "review_spelling_indexes_rebuilt": ("Library", "Review indexes rebuilt"),
    "review_release_projections_repaired": ("Library", "Review records repaired"),
    "review_spelling_index_check_failed": ("Library", "Review index check failed"),
    "review_release_trigger_repair_failed": ("Library", "Review safeguard repair failed"),
    "review_release_trigger_invalidation_failed": ("Library", "Review refresh failed"),
    "workflow_activity_not_recorded": ("Library", "Activity unavailable"),
    "desktop_maintenance_activity_unavailable": ("Library", "Maintenance history unavailable"),
    "startup_recovery_failed": ("Recovery", "Startup recovery failed"),
    "file_recovery_transaction_failed": ("Recovery", "File recovery failed"),
    "recovery_wait_not_recorded": ("Recovery", "Could not record a waiting change"),
    "frame_trim_recovery_failed": ("Recovery", "Audio repair recovery failed"),
    "frame_trim_copies_kept": ("Recovery", "Kept audio repair copies"),
    "frame_trim_moved_aside_kept": ("Recovery", "Kept the earlier audio file"),
    "frame_trim_projection_owed": ("Recovery", "An audio repair needs a library update"),
    "refused_stage_sweep_failed": ("Recovery", "Checking staged copies failed"),
    "refused_stage_not_set_aside": ("Recovery", "A staged copy remains in place"),
    "refused_apply_stage_left": ("Recovery", "Kept a staged Apply copy"),
    "undo_refused_stage_left": ("Recovery", "Kept a staged Undo copy"),
    "bulk_apply_backup_retained": ("Recovery", "Kept a backup after Apply"),
    "stopped_bulk_apply_followup_failed": ("Recovery", "Follow-up after stopping Apply failed"),
}
_JOBS = {
    "metadata_apply": "Apply",
    "bulk_apply": "Bulk Apply",
    "artwork_embed": "Cover embedding",
    "research": "Research",
    "plex_sync": "Plex refresh",
    "backup_clear": "Backup cleanup",
    "full_auto": "Full Auto",
    **{operation: job.name for operation, job in RUN_KINDS.items()},
    **{job.name: job.name for job in RUN_KINDS.values()},
}
_STATES = {
    "STARTED": "started",
    "FAILED": "failed",
    "COMPLETED": "completed",
    "BLOCKED": "blocked",
    "CANCELLED": "cancelled",
}
_ERROR_TYPES = (
    "PermissionError",
    "FileNotFoundError",
    "FileExistsError",
    "NotADirectoryError",
    "IsADirectoryError",
    "TimeoutError",
    "ConnectionError",
    "ConnectionRefusedError",
    "OSError",
    "OperationalError",
    "IntegrityError",
    "DatabaseError",
    "ValueError",
    "RuntimeError",
    "TypeError",
    "UnicodeDecodeError",
)


def _error_detail(data: dict[str, object]) -> str:
    """Only a known exception class and bounded integer codes, never exception text."""
    detail = ""
    for key in ("error_type", "error_kind", "error"):
        value = data.get(key)
        if isinstance(value, str) and value in _ERROR_TYPES:
            detail = f" · {value}"
            break
    for field, label in (
        ("winerror", "Windows error"),
        ("errno", "System error"),
        ("error_number", "Error"),
        ("error_code", "Error"),
    ):
        number = data.get(field)
        if type(number) is int and 0 < number <= 65535:
            return f"{detail} · {label} {number}"
    return detail


@dataclass(frozen=True, slots=True)
class LogLine:
    time: datetime
    kind: str
    topic: str
    summary: str

    @property
    def day(self) -> str:
        return self.time.date().isoformat()

    @property
    def text(self) -> str:
        return f"{self.day} {self.time:%H:%M:%S}   {self.kind}   {self.topic} · {self.summary}"


@dataclass(frozen=True, slots=True)
class LogTail:
    lines: tuple[LogLine, ...]
    incomplete: bool = False


def _line(raw: bytes) -> LogLine | None:
    if not raw or len(raw) > _LINE_BYTES:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("event"), str):
            return None
        when = datetime.fromisoformat(data["timestamp"])
        if when.tzinfo is None:
            return None
        local = when.astimezone()
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError, OSError):
        return None

    event = data["event"]
    topic, summary = _EVENTS.get(event, ("Desktop", "Other diagnostic event"))
    level = data.get("level")
    kind = "Information"
    if level in ("warning", "warn") or event in (
        "window_close_server_run_not_paused",
        "settings_not_saved_safe_mode",
        "list_layout_damaged",
        "desktop_migration_refused",
        "workflow_activity_not_recorded",
    ):
        kind = "Warning"
    if level in ("critical", "error", "exception") or (
        event in _EVENTS and event.endswith(("_failed", "_missing"))
    ):
        kind = "Error"
    if event in ("workflow_activity", "desktop_maintenance"):
        maintenance = event == "desktop_maintenance"
        operation = data.get("action" if maintenance else "operation_kind")
        state = data.get("event_type")
        summary = "Maintenance" if maintenance else "Job"
        for key in (operation, data.get("operation")):
            if isinstance(key, str) and key in _JOBS:
                summary = _JOBS[key]
                break
        topic = "Plex" if operation == "plex_sync" else "Library"
        if isinstance(state, str) and state in _STATES:
            summary += " " + _STATES[state]
            if state == "FAILED":
                kind = "Error"
            elif state == "BLOCKED" and kind != "Error":
                kind = "Warning"
    if kind in ("Error", "Warning"):
        summary += _error_detail(data)
    return LogLine(local, kind, topic, summary)


def check_folder(folder: Path) -> Path:
    """Accept a plain local folder, never a redirected parent or mapped share."""
    if not folder.is_absolute() or ".." in folder.parts or str(folder).startswith(("\\\\", "//")):
        raise OSError("Not a local folder")
    volume = recovery_limit.recovery_volume_kind(folder)
    if (
        volume == "network"
        or (os.name == "nt" and volume != "local")
        or (sys.platform == "linux" and linux_mount_locality(folder) == "remote")
    ):
        raise OSError("Not a local folder")
    for path in (*reversed(folder.parents), folder):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or _redirected(info):
            raise OSError("Not a plain folder")
    return folder


def _redirected(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _read_part(path: Path, seen: set[tuple[int, int]]) -> bytes:
    before = path.lstat()
    identity = (before.st_dev, before.st_ino)
    if (
        not stat.S_ISREG(before.st_mode)
        or _redirected(before)
        or before.st_nlink != 1
        or identity in seen
    ):
        raise OSError("Log part changed")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb", buffering=0) as stream:
        _verify_open(stream.fileno(), path)
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened) or opened.st_nlink != 1:
            raise OSError("Log part changed")
        start = max(0, opened.st_size - _PART_BYTES)
        stream.seek(start)
        raw = stream.read(opened.st_size - start)
        current = path.lstat()
        if (
            not os.path.samestat(opened, current)
            or current.st_nlink != 1
            or current.st_size < opened.st_size
            or len(raw) != opened.st_size - start
        ):
            raise OSError("Log part changed")
    seen.add(identity)
    return raw.partition(b"\n")[2] if start else raw


def read_logs(folder: Path, cancelled: Event | None = None) -> LogTail:
    check_folder(folder)
    lines: list[LogLine] = []
    incomplete = False
    seen: set[tuple[int, int]] = set()
    for path in diagnostic_log_files(folder):
        if cancelled is not None and cancelled.is_set():
            return LogTail(())
        try:
            check_folder(folder)
            raw = _read_part(path, seen)
        except (DataFolderStartupError, OSError):
            incomplete = True
            continue
        # The writer may still be appending the final line.
        for chunk in raw.split(b"\n")[:-1][-_MAX_LINES:]:
            if item := _line(chunk):
                lines.append(item)
            elif chunk:
                incomplete = True
    lines.sort(key=lambda item: item.time.astimezone(UTC), reverse=True)
    return LogTail(tuple(lines[:_MAX_LINES]), incomplete)
