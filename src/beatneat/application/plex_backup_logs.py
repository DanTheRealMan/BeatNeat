"""Plex's scheduled database backups judged from Plex's own logs (0.8.1).

Example: Plex's Butler task ``BackupDatabase`` (every three days at about 02:03) left 0-byte
``com.plexapp.plugins.library.db-YYYY-MM-DD-tmp`` files twice in a row.
:func:`beatneat.application.plex_health.check_database_backups` lists Plex's ``Databases``
folder, but on the QNAP that folder is not a Windows share, so the check
reports ``not_configured``. This module is the read-only fallback: Plex's own log download
(``GET /diagnostics/logs``, what Plex Web's Settings > Troubleshooting > Download Logs fetches: a
zip of ``Plex Media Server.log``, ``Plex Media Server.1.log`` ... ``.5.log`` and other logs,
possibly in a folder) and Plex's scheduled-task list (``GET /butler``, ``PlexClient.butler_tasks``).

* :func:`backup_runs_from_logs` opens the zip with bounds (entry count, the declared uncompressed
  size of the logs read, lines, line length; stored or deflated entries only), reads only the
  ``Plex Media Server*.log`` entries line by line and groups the database-backup lines into runs.
* :func:`backup_status_from_logs` judges the runs in the shape of ``check_database_backups``
  (``status``, ``message``, ``next_steps``, ``last_good``, ``last_good_age_days``,
  ``failed_since_last_good``, ``max_age_days``) with ``source: "plex_logs"``: ``ok``,
  ``failing`` (the newest run failed or never finished), ``stale`` (the newest successful run is
  older than ``max_age_days``), ``none`` (the Butler task is turned off or absent) or ``unknown``
  (no backup run in the logs read, or the download could not be used).

Pure: bytes in, a document out; no network and nothing written. Every log line returned is
redacted (:func:`redact_log_line`: tokens, passwords, secrets) and at most 300 characters; no
unredacted line is kept in the scan or returned.

Plex logs its local time without a zone; the ages and the "still running" test compare it with
this computer's local time (Plex and BeatNeat run in the same house and time zone).
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import PurePosixPath
from typing import IO, Any, Final

MAX_ARCHIVE_ENTRIES: Final = 2_000
"""More entries than this in the log download is refused (Plex's has a few dozen)."""
MAX_LOG_UNCOMPRESSED_BYTES: Final = 256 * 1024 * 1024
"""The ``Plex Media Server*.log`` entries' declared uncompressed sizes, in total (a zip bomb)."""
DEFAULT_MAX_LINES: Final = 2_000_000
"""Lines read across all the logs; the newest logs are read first."""
MAX_LINE_BYTES: Final = 64 * 1024
"""The rest of a longer physical line is dropped."""
MAX_RETURNED_LINE_CHARS: Final = 300
MAX_RUNS_RETURNED: Final = 20
RUN_GAP: Final = timedelta(hours=2)
"""Backup lines within this of the run's previous backup line belong to that run."""
IN_PROGRESS_WINDOW: Final = timedelta(hours=1)
"""The newest run, unfinished, whose last line is this recent is still running, not failing."""

_RESTART_GAP: Final = timedelta(minutes=5)
_ATTACH_WINDOW: Final = timedelta(minutes=30)
_MAX_RUNS_KEPT: Final = 200
_MAX_EVENTS: Final = 50_000
_MAX_HEAD_EVIDENCE: Final = 5
_MAX_OUTCOME_EVIDENCE: Final = 5
_MAX_SAMPLES: Final = 5
_MAX_CONTINUATION_LINES: Final = 20
_MAX_RECORD_CHARS: Final = 4_000
_MAX_FILES_PER_RUN: Final = 6
_MAX_NAME_CHARS: Final = 200

# ---------------------------------------------------------------------------------------------
# Patterns. Plex's log-line format is known; so is its wording for a successful backup.
# ---------------------------------------------------------------------------------------------

PATTERNS_VERIFIED: Final = True
"""Checked (0.8.6) against a real Plex Media Server 1.43.5 log of a Butler run on a
QNAP NAS. The run logs, for each database (the library, then its blobs):

    [Database backup/com.plexapp.plugins.library.db] Activity: registered new activity … "Database"
    [Database backup/com.plexapp.plugins.library.db] Beginning database backup
    [Database backup/com.plexapp.plugins.library.db] Captured session 0.        (one per session)
    [Database backup/com.plexapp.plugins.library.db] Database backup completed: 0
    Butler: backed up your database

``BACKUP_TASK`` matches every one of them ("Database backup", "backed up your database"),
``RUN_START`` the "Beginning" line, ``RUN_SUCCESS`` the "completed" and "backed up" lines, and the
two databases' lines (seconds apart) make one run. The number after "completed:" is the copy's
result code: 0 on success, so any other number fails the run (``RESULT_CODE``). Plex's wording
for a failed copy has not been seen yet (the failed runs of 10-31 and 11-03 had rotated out of the
logs), so failures are still recognised by that code, a line logged at ERROR or WARN, or the
inferred ``RUN_FAILURE`` and ``STORAGE_FAILURE`` wording.
"""

RESULT_CODE: Final = re.compile(r"\bbackup\s+completed:\s*(?P<code>-?\d+)\b", re.IGNORECASE)
"""Verified: "Database backup completed: 0"; a result code other than 0 is a failed copy."""

LOG_LINE: Final = re.compile(
    r"^﻿?(?P<month>[A-Za-z]{3})[A-Za-z]{0,6}\.?\s+(?P<day>\d{1,2}),\s*(?P<year>\d{4})\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})(?:[.,](?P<fraction>\d{1,6}))?\s+"
    r"\[(?P<thread>[^\]]{0,64})\]\s+(?P<level>[A-Za-z]{3,9})\s+-\s?(?P<message>.*)$"
)
"""A PMS 1.3x-1.4x log line: ``Nov 03, 2026 02:03:01.123 [140234567890] INFO - message`` (the
thread also as ``[0x7f...]`` or ``[12345]``). A line that does not match continues the previous
line (a multi-line message)."""

BACKUP_TASK: Final = re.compile(
    r"backup[\s_-]?database"
    r"|database[\s_-]?backup"
    r"|back(?:ing|ed|s)?[\s_-]?up(?:\s+of)?\s+(?:the\s+)?(?:[\w'.]+\s+){0,3}?database",
    re.IGNORECASE,
)
"""Inferred: the Butler task ``BackupDatabase`` (any case), "Backup Database", "database
backup", "backing up the database", "backup (of) the (library) database"."""

BACKUP_FILE: Final = re.compile(
    r"(?<![\w.])(?:com\.plexapp\.plugins\.)?library(?:\.blobs)?\.db-"
    r"(?P<date>\d{4}-\d{2}-\d{2})(?P<tmp>-tmp)?(?![\w-])",
    re.IGNORECASE,
)
"""Inferred: a backup file's name, ``com.plexapp.plugins.library(.blobs).db-YYYY-MM-DD(-tmp)``."""

RUN_START: Final = re.compile(
    r"\b(?:start(?:s|ed|ing)?|begin(?:s|ning)?|began|running|runs?\s+(?:the\s+)?task"
    r"|execut(?:e|es|ed|ing)|launch(?:es|ed|ing)?|kick(?:ed|ing)?\s+off|triggered)\b",
    re.IGNORECASE,
)
"""Inferred: a backup line that starts a run ("Starting task BackupDatabase", "Running ...")."""

RUN_SUCCESS: Final = re.compile(
    r"\b(?:complete[sd]?|completion|finish(?:es|ed)?|succeed(?:s|ed)?|success(?:ful(?:ly)?)?"
    r"|done|backed\s+up)\b",
    re.IGNORECASE,
)
"""Inferred: a backup line that says the run succeeded (when no line of the run failed)."""

RUN_FAILURE: Final = re.compile(
    r"fail|error|exception|unable|could\s*n[o']t|cannot|can't|no\s+space"
    r"|not\s+enough\s+(?:disk\s+|free\s+)?space|insufficient|disk\s+(?:is\s+)?full|corrupt"
    r"|malformed|sqlite_(?!ok\b|done\b|row\b)|abort|denied|read-only"
    r"|\b(?:not|never)\s+(?:been\s+)?(?:complete|finish|succeed)",
    re.IGNORECASE,
)
"""Inferred: a backup line that says the run failed (so does a backup line logged at ERROR or
WARN). Benign phrases ("0 errors", "without errors") are removed first (``_BENIGN``)."""

NOTICE: Final = re.compile(
    r"\bschedul(?:e|ed|es|ing)\b|\bnext\s+run\b|\bwill\s+run\b|\bnot\s+(?:yet\s+)?due\b"
    r"|\bskipp(?:ed|ing)\b|\binterval\b|\bprefs?\b|\bpreferences?\b|\bsettings?\b"
    r"|\benabled\b|\bdisabled\b",
    re.IGNORECASE,
)
"""Inferred: a backup line about the schedule or settings ("scheduled for", "next run"), not a
run, when it neither starts, succeeds nor fails; counted in ``other_mentions``."""

STORAGE_FAILURE: Final = re.compile(
    r"no\s+space\s+left|not\s+enough\s+(?:disk\s+|free\s+)?space"
    r"|insufficient\s+(?:disk\s+|free\s+)?space|disk\s+(?:is\s+)?full"
    r"|database\s+or\s+disk\s+is\s+full|sqlite_(?:full|ioerr|corrupt|cantopen|readonly)"
    r"|disk\s+i/o\s+error|database\s+disk\s+image\s+is\s+malformed|read-only\s+file\s+system",
    re.IGNORECASE,
)
"""Inferred: a line that does not name the backup but reports a storage failure; it fails the
open run it falls in (within 30 minutes of the run's last backup line, before its outcome)."""

HTTP_ACCESS: Final = re.compile(r"^(?:\[Req#[^\]]*\]\s*)?(?:Request|Completed):\s", re.IGNORECASE)
"""Plex's own request log ("Request: [ip] PUT /butler/BackupDatabase", "Completed: ... 200"):
an HTTP request's completion is not the task's, so these lines never decide an outcome."""

HTTP_TRIGGER: Final = re.compile(
    r"^(?:\[Req#[^\]]*\]\s*)?Request:.*?\b(?:PUT|POST)\s+/butler/BackupDatabase\b", re.IGNORECASE
)
"""A request that runs the backup now (Settings > Scheduled Tasks, or the API): a run start."""

_BENIGN: Final = re.compile(
    r"\b(?:0|no|zero|without)\s+(?:errors?|failures?|exceptions?)\b", re.IGNORECASE
)
_FAILURE_LEVELS: Final = frozenset({"ERROR", "WARN", "WARNING", "FATAL", "CRITICAL", "CRIT"})
_MONTHS: Final = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
_LOG_NAME: Final = re.compile(r"^plex media server.*\.log$", re.IGNORECASE)
_ROTATION: Final = re.compile(r"^plex media server(?:\.(?P<index>\d{1,3}))?\.log$", re.IGNORECASE)

# Redaction (applied to every line, file name and message this module returns).
_SECRET_ASSIGNMENT: Final = re.compile(
    r"(?P<key>[a-z0-9_.-]{0,40}token|(?<![a-z0-9])(?:password|passwd|secret|api[_-]?key"
    r"|signature|authorization|auth|sig))"
    r"(?P<sep>[\"']?\s*(?:=|:|%3d)\s*[\"']?)"
    r"(?P<value>(?:bearer\s+|basic\s+)?[^\s&\"'<>,;)\]}|]+)",
    re.IGNORECASE,
)
_SECRET_HEADER: Final = re.compile(
    r"(?P<key>x-plex-token|plexonlinetoken|authorization)(?P<sep>\s+)"
    r"(?P<value>(?:bearer\s+|basic\s+)?[A-Za-z0-9_~+/.=-]{6,})",
    re.IGNORECASE,
)
_JWT: Final = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_REDACTED: Final = "REDACTED"

_EOCD: Final = b"PK\x05\x06"
_ZIP64_EOCD: Final = b"PK\x06\x06"
_ZIP64_LOCATOR: Final = b"PK\x06\x07"
_ZIP_ERRORS: Final = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    zlib.error,
    OSError,
    EOFError,
    ValueError,
    RuntimeError,
    NotImplementedError,
    struct.error,
)


def redact_log_line(text: str, *, limit: int = MAX_RETURNED_LINE_CHARS) -> str:
    """``text`` with every token-like value replaced by ``REDACTED`` and cut to ``limit``.

    Redacted: the value after a key ending in ``token`` (``X-Plex-Token``, ``PlexOnlineToken``,
    ``token``, ``authToken`` ...) or named ``password``/``passwd``/``secret``/``api_key``/
    ``signature``/``sig``/``authorization``/``auth``, separated by ``=``, ``:``, ``%3D`` (with
    optional quotes: URLs, headers, JSON, XML attributes); ``X-Plex-Token``, ``PlexOnlineToken``
    or ``Authorization`` followed by a space and a token-like value; a JWT. Control characters
    become ``?``. Redaction runs before the cut, so a cut never exposes part of a value.
    """

    bounded = text[:_MAX_RECORD_CHARS]
    bounded = _SECRET_ASSIGNMENT.sub(
        lambda match: f"{match['key']}{match['sep']}{_REDACTED}", bounded
    )
    bounded = _SECRET_HEADER.sub(lambda match: f"{match['key']}{match['sep']}{_REDACTED}", bounded)
    bounded = _JWT.sub(_REDACTED, bounded)
    bounded = _CONTROL.sub("?", bounded)
    if len(bounded) > limit:
        bounded = bounded[: max(0, limit - 3)] + "..."
    return bounded


# ---------------------------------------------------------------------------------------------
# The scan.
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LogEvidence:
    """One log line (redacted, at most 300 characters) and where it came from."""

    at: datetime | None
    level: str | None
    file: str
    line: int
    kind: str  # "backup", "storage_error" or "mention"
    text: str

    def document(self) -> dict[str, Any]:
        return {
            "at": None if self.at is None else self.at.isoformat(),
            "level": self.level,
            "file": self.file,
            "line": self.line,
            "kind": self.kind,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class BackupRun:
    """One run of Plex's database backup, from its log lines (Plex's local time)."""

    started_at: datetime
    last_line_at: datetime
    finished_at: datetime | None
    outcome: str  # "succeeded", "failed" or "unfinished"
    start_line_seen: bool
    backup_files: tuple[str, ...]
    lines: int
    evidence: tuple[LogEvidence, ...]

    @property
    def day(self) -> date:
        return self.started_at.date()

    def document(self, *, in_progress: bool = False) -> dict[str, Any]:
        return {
            "date": self.day.isoformat(),
            "started_at": self.started_at.isoformat(),
            "finished_at": None if self.finished_at is None else self.finished_at.isoformat(),
            "last_line_at": self.last_line_at.isoformat(),
            "outcome": self.outcome,
            "in_progress": in_progress,
            "start_line_seen": self.start_line_seen,
            "backup_files": list(self.backup_files),
            "lines": self.lines,
            "evidence": [item.document() for item in self.evidence],
        }


@dataclass(frozen=True, slots=True)
class LogFileRead:
    """One ``Plex Media Server*.log`` entry of the download, as read."""

    name: str
    lines: int
    dated_lines: int
    backup_lines: int
    first_at: datetime | None
    last_at: datetime | None
    truncated: bool
    error: str | None

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "lines": self.lines,
            "dated_lines": self.dated_lines,
            "backup_lines": self.backup_lines,
            "first_at": None if self.first_at is None else self.first_at.isoformat(),
            "last_at": None if self.last_at is None else self.last_at.isoformat(),
            "truncated": self.truncated,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class BackupLogScan:
    """What :func:`backup_runs_from_logs` found: the runs (oldest first), the logs read (oldest
    first), other lines that mention the backup, or why the download could not be used."""

    runs: tuple[BackupRun, ...] = ()
    logs_read: tuple[LogFileRead, ...] = ()
    archive_entries: int = 0
    other_mentions: int = 0
    other_samples: tuple[LogEvidence, ...] = ()
    error: str | None = None  # empty, not_a_zip, too_many_entries, too_large, no_plex_logs
    error_message: str | None = None

    @property
    def first_at(self) -> datetime | None:
        values = [item.first_at for item in self.logs_read if item.first_at is not None]
        return min(values) if values else None

    @property
    def last_at(self) -> datetime | None:
        values = [item.last_at for item in self.logs_read if item.last_at is not None]
        return max(values) if values else None


@dataclass(slots=True)
class _Record:
    at: datetime
    level: str
    file: str
    line: int
    parts: list[str]
    size: int = 0

    def add(self, text: str) -> None:
        if len(self.parts) > _MAX_CONTINUATION_LINES or self.size >= _MAX_RECORD_CHARS:
            return
        stripped = text.strip()
        if stripped:
            self.parts.append(stripped)
            self.size += len(stripped) + 3

    @property
    def text(self) -> str:
        return " | ".join(self.parts)[:_MAX_RECORD_CHARS]


@dataclass(slots=True)
class _Event:
    at: datetime
    kind: str
    start: bool
    success: bool
    failure: bool
    files: tuple[str, ...]
    evidence: LogEvidence
    sequence: int = 0


@dataclass(slots=True)
class _FileResult:
    name: str
    index: int
    lines: int = 0
    dated: int = 0
    backup_lines: int = 0
    first_at: datetime | None = None
    last_at: datetime | None = None
    truncated: bool = False
    error: str | None = None
    events: list[_Event] = field(default_factory=list)

    def read(self) -> LogFileRead:
        return LogFileRead(
            name=self.name,
            lines=self.lines,
            dated_lines=self.dated,
            backup_lines=self.backup_lines,
            first_at=self.first_at,
            last_at=self.last_at,
            truncated=self.truncated,
            error=self.error,
        )


@dataclass(slots=True)
class _Budget:
    lines: int
    events: int = 0
    dropped: int = 0


def _header(line: str) -> tuple[datetime, str, str] | None:
    match = LOG_LINE.match(line)
    if match is None:
        return None
    month = _MONTHS.get(match["month"].casefold())
    if month is None:
        return None
    fraction = match["fraction"] or "0"
    try:
        at = datetime(  # naive: Plex logs its local time without a zone
            int(match["year"]),
            month,
            int(match["day"]),
            int(match["hour"]),
            int(match["minute"]),
            int(match["second"]),
            int(fraction.ljust(6, "0")[:6]),
        )
    except ValueError:
        return None
    return at, match["level"].upper(), match["message"]


def _physical_lines(stream: IO[bytes]) -> Iterator[str]:
    """Decoded lines (UTF-8, invalid bytes replaced), CR/LF stripped, each at most
    :data:`MAX_LINE_BYTES` (the rest of a longer line is dropped)."""

    overflow = False
    while True:
        chunk = stream.readline(MAX_LINE_BYTES)
        if not chunk:
            return
        ended = chunk.endswith(b"\n")
        if overflow:
            overflow = not ended
            continue
        overflow = not ended and len(chunk) >= MAX_LINE_BYTES
        text = chunk.decode("utf-8", errors="replace").rstrip("\r\n")
        if "\r" in text:
            yield from text.split("\r")
        else:
            yield text


def _may_mention_backup(lowered: str) -> bool:
    """A cheap prefilter (plain substring tests) before :data:`BACKUP_TASK`/:data:`BACKUP_FILE`."""

    return (
        "backup" in lowered
        or "back up" in lowered
        or "back-up" in lowered
        or "back_up" in lowered
        or "backing" in lowered
        or "backed" in lowered
        or ".db-" in lowered
    )


def _may_report_storage(lowered: str) -> bool:
    """A cheap prefilter before :data:`STORAGE_FAILURE`."""

    return (
        "space" in lowered
        or "full" in lowered
        or "sqlite_" in lowered
        or "i/o" in lowered
        or "malformed" in lowered
        or "read-only" in lowered
    )


def _classify(record: _Record) -> _Event | None:
    text = record.text
    lowered = text.lower()
    if _may_mention_backup(lowered):
        files = tuple(dict.fromkeys(match.group(0) for match in BACKUP_FILE.finditer(text)))
        if files or BACKUP_TASK.search(text) is not None:
            return _backup_event(record, text, files[:_MAX_FILES_PER_RUN])
    if _may_report_storage(lowered) and STORAGE_FAILURE.search(text) is not None:
        return _Event(
            at=record.at,
            kind="storage_error",
            start=False,
            success=False,
            failure=True,
            files=(),
            evidence=_evidence(record, text, "storage_error"),
        )
    return None


def _backup_event(record: _Record, text: str, files: tuple[str, ...]) -> _Event:
    message = record.parts[0] if record.parts else ""
    if HTTP_ACCESS.match(message) is not None:
        start = HTTP_TRIGGER.match(message) is not None
        kind = "backup" if start else "mention"
        return _Event(
            at=record.at,
            kind=kind,
            start=start,
            success=False,
            failure=False,
            files=files if start else (),
            evidence=_evidence(record, text, kind),
        )
    judged = _BENIGN.sub(" ", text)
    failure = record.level in _FAILURE_LEVELS or RUN_FAILURE.search(judged) is not None
    success = RUN_SUCCESS.search(judged) is not None
    result = RESULT_CODE.search(judged)
    if result is not None and int(result.group("code")) != 0:
        failure, success = True, False
    start = RUN_START.search(judged) is not None
    kind = (
        "mention"
        if not (failure or success or start) and NOTICE.search(judged) is not None
        else "backup"
    )
    return _Event(
        at=record.at,
        kind=kind,
        start=start and kind == "backup",
        success=success and kind == "backup",
        failure=failure and kind == "backup",
        files=files if kind == "backup" else (),
        evidence=_evidence(record, text, kind),
    )


def _evidence(record: _Record, text: str, kind: str) -> LogEvidence:
    return LogEvidence(
        at=record.at,
        level=record.level,
        file=record.file,
        line=record.line,
        kind=kind,
        text=redact_log_line(text),
    )


def _flush(record: _Record | None, result: _FileResult, budget: _Budget) -> None:
    if record is None:
        return
    event = _classify(record)
    if event is None:
        return
    if event.kind != "storage_error":
        result.backup_lines += 1
    if budget.events >= _MAX_EVENTS:
        budget.dropped += 1
        return
    budget.events += 1
    result.events.append(event)


def _scan_entry(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, result: _FileResult, budget: _Budget
) -> None:
    if info.flag_bits & 0x1:
        result.error = "encrypted: not read"
        return
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        result.error = f"compression method {info.compress_type} is not read"
        return
    record: _Record | None = None
    try:
        with archive.open(info) as stream:
            for number, line in enumerate(_physical_lines(stream), start=1):
                if budget.lines <= 0:
                    result.truncated = True
                    break
                budget.lines -= 1
                result.lines += 1
                header = _header(line)
                if header is None:
                    if record is not None:
                        record.add(line)
                    continue
                _flush(record, result, budget)
                at, level, message = header
                result.dated += 1
                if result.first_at is None:
                    result.first_at = at
                result.last_at = at
                record = _Record(
                    at=at, level=level, file=result.name, line=number, parts=[message.strip()]
                )
    except _ZIP_ERRORS as error:
        result.error = redact_log_line(f"{type(error).__name__}: {error}")
    _flush(record, result, budget)


def _declared_entry_count(data: bytes) -> int | None:
    """The entry count the zip's end record declares (zip64 too), before ``ZipFile`` parses
    the central directory; ``None`` when it cannot be read (``ZipFile`` decides then)."""

    position = data.rfind(_EOCD, max(0, len(data) - 65_557))
    if position < 0 or len(data) - position < 22:
        return None
    (count,) = struct.unpack_from("<H", data, position + 10)
    if count != 0xFFFF:
        return int(count)
    locator = position - 20
    if locator < 0 or data[locator : locator + 4] != _ZIP64_LOCATOR:
        return None
    record = data.rfind(_ZIP64_EOCD, 0, locator)
    if record < 0 or locator - record < 56:
        return None
    (total,) = struct.unpack_from("<Q", data, record + 32)
    return int(total)


def _failed_scan(code: str, message: str, *, entries: int = 0) -> BackupLogScan:
    return BackupLogScan(
        archive_entries=entries, error=code, error_message=redact_log_line(message)
    )


def backup_runs_from_logs(zip_bytes: bytes, *, max_lines: int = DEFAULT_MAX_LINES) -> BackupLogScan:
    """The database-backup runs in Plex's log download (the bytes of ``GET /diagnostics/logs``).

    Never raises for a bad payload: an empty or non-zip payload, more than
    :data:`MAX_ARCHIVE_ENTRIES` entries, ``Plex Media Server*.log`` entries declaring more than
    :data:`MAX_LOG_UNCOMPRESSED_BYTES` in total (a zip bomb) or no such entry give a scan with
    ``error`` set and nothing read. Encrypted entries and entries neither stored nor deflated are
    skipped (their ``error`` says so). At most ``max_lines`` lines are read in all, the newest log
    first; the rest is marked ``truncated``.
    """

    if max_lines < 1:
        raise ValueError("max_lines must be at least 1.")
    if not zip_bytes:
        return _failed_scan("empty", "Plex's log download was empty.")
    try:
        declared = _declared_entry_count(zip_bytes)
    except struct.error:
        declared = None
    if declared is not None and declared > MAX_ARCHIVE_ENTRIES:
        return _failed_scan(
            "too_many_entries",
            f"Plex's log download declares {declared:,} files (more than "
            f"{MAX_ARCHIVE_ENTRIES:,}); refused as unsafe.",
            entries=declared,
        )
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                return _failed_scan(
                    "too_many_entries",
                    f"Plex's log download holds {len(infos):,} files (more than "
                    f"{MAX_ARCHIVE_ENTRIES:,}); refused as unsafe.",
                    entries=len(infos),
                )
            logs: list[tuple[int, str, zipfile.ZipInfo]] = []
            for info in infos:
                if info.is_dir():
                    continue
                base = PurePosixPath(info.filename.replace("\\", "/")).name
                if _LOG_NAME.match(base) is None:
                    continue
                rotation = _ROTATION.match(base)
                index = (
                    int(rotation["index"] or 0) if rotation is not None else 1_000
                )  # unusual names last
                logs.append((index, info.filename, info))
            if not logs:
                names = ", ".join(info.filename for info in infos[:6])
                return _failed_scan(
                    "no_plex_logs",
                    f"Plex's log download holds {len(infos)} file(s) but no 'Plex Media "
                    f"Server*.log'" + (f" ({names})." if names else "."),
                    entries=len(infos),
                )
            declared_bytes = sum(info.file_size for _, _, info in logs)
            if declared_bytes > MAX_LOG_UNCOMPRESSED_BYTES:
                return _failed_scan(
                    "too_large",
                    f"Plex's logs in the download declare {declared_bytes:,} bytes uncompressed "
                    f"(more than {MAX_LOG_UNCOMPRESSED_BYTES:,}); refused as a possible zip "
                    "bomb.",
                    entries=len(infos),
                )
            logs.sort(key=lambda item: (item[0], item[1]))
            budget = _Budget(lines=max_lines)
            results: list[_FileResult] = []
            for index, filename, info in logs:
                result = _FileResult(
                    name=redact_log_line(filename, limit=_MAX_NAME_CHARS), index=index
                )
                results.append(result)
                if budget.lines <= 0:
                    result.truncated = True
                    result.error = "not read: the line limit was reached"
                    continue
                _scan_entry(archive, info, result, budget)
            entries = len(infos)
    except _ZIP_ERRORS as error:
        return _failed_scan(
            "not_a_zip",
            f"Plex's log download is not a readable zip ({type(error).__name__}: {error}).",
        )
    results.sort(
        key=lambda item: (
            item.first_at is None,
            item.first_at or datetime.min,
            -item.index,
            item.name,
        )
    )
    return _group(results, entries=entries, dropped=budget.dropped)


@dataclass(slots=True)
class _RunBuilder:
    started_at: datetime
    last_at: datetime
    lines: int = 0
    start_seen: bool = False
    success: bool = False
    failure: bool = False
    finished_at: datetime | None = None
    files: dict[str, None] = field(default_factory=dict)
    head: list[_Event] = field(default_factory=list)
    outcomes: deque[_Event] = field(default_factory=lambda: deque(maxlen=_MAX_OUTCOME_EVIDENCE))
    tail: _Event | None = None

    @property
    def concluded(self) -> bool:
        return self.success or self.failure

    @property
    def qualifies(self) -> bool:
        return self.start_seen or self.success or self.failure or bool(self.files)

    def add(self, event: _Event) -> None:
        self.lines += 1
        if event.kind == "backup":
            self.last_at = max(self.last_at, event.at)
        self.start_seen = self.start_seen or event.start
        if event.success or event.failure:
            self.success = self.success or event.success
            self.failure = self.failure or event.failure
            self.finished_at = event.at
        for name in event.files:
            if len(self.files) < _MAX_FILES_PER_RUN:
                self.files.setdefault(name, None)
        if len(self.head) < _MAX_HEAD_EVIDENCE:
            self.head.append(event)
        elif event.success or event.failure:
            self.outcomes.append(event)
        self.tail = event

    def evidence(self) -> tuple[LogEvidence, ...]:
        chosen = {item.sequence: item for item in (*self.head, *self.outcomes)}
        if self.tail is not None:
            chosen[self.tail.sequence] = self.tail
        return tuple(chosen[key].evidence for key in sorted(chosen))

    def build(self) -> BackupRun:
        outcome = "failed" if self.failure else "succeeded" if self.success else "unfinished"
        return BackupRun(
            started_at=self.started_at,
            last_line_at=self.last_at,
            finished_at=self.finished_at if outcome != "unfinished" else None,
            outcome=outcome,
            start_line_seen=self.start_seen,
            backup_files=tuple(self.files),
            lines=self.lines,
            evidence=self.evidence(),
        )


def _group(results: Sequence[_FileResult], *, entries: int, dropped: int) -> BackupLogScan:
    runs: deque[BackupRun] = deque(maxlen=_MAX_RUNS_KEPT)
    samples: deque[LogEvidence] = deque(maxlen=_MAX_SAMPLES)
    mentions = dropped
    seen: set[tuple[datetime, str, str]] = set()
    current: _RunBuilder | None = None
    sequence = 0

    def close(builder: _RunBuilder | None) -> int:
        if builder is None:
            return 0
        if builder.qualifies:
            runs.append(builder.build())
            return 0
        samples.extend(builder.evidence())
        return builder.lines

    for result in results:
        for event in result.events:
            key = (event.at, event.kind, event.evidence.text)
            if key in seen:  # the same log twice in the download
                continue
            seen.add(key)
            sequence += 1
            event.sequence = sequence
            if event.kind == "mention":
                mentions += 1
                samples.append(event.evidence)
                continue
            if event.kind == "storage_error":
                if (
                    current is not None
                    and not current.concluded
                    and abs(event.at - current.last_at) <= _ATTACH_WINDOW
                ):
                    current.add(event)
                continue
            if current is not None:
                gap = abs(event.at - current.last_at)
                if gap > RUN_GAP or (event.start and current.concluded and gap > _RESTART_GAP):
                    mentions += close(current)
                    current = None
            if current is None:
                current = _RunBuilder(started_at=event.at, last_at=event.at)
            current.add(event)
    mentions += close(current)
    return BackupLogScan(
        runs=tuple(runs),
        logs_read=tuple(result.read() for result in results),
        archive_entries=entries,
        other_mentions=mentions,
        other_samples=tuple(samples),
    )


# ---------------------------------------------------------------------------------------------
# The status.
# ---------------------------------------------------------------------------------------------


def _normalized(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _backup_task(
    butler: Sequence[Mapping[str, Any]] | None,
) -> tuple[str, dict[str, Any] | None]:
    """``("not_read" | "absent" | "enabled" | "disabled", document)``."""

    if butler is None:
        return "not_read", None
    for task in butler:
        name, title = task.get("name"), task.get("title")
        if _normalized(name) != "backupdatabase" and not _normalized(title).startswith(
            "backupdatabase"
        ):
            continue
        raw = task.get("enabled")
        enabled = raw is True or str(raw).casefold() in {"1", "true"}
        interval = task.get("interval_days")
        return ("enabled" if enabled else "disabled"), {
            "found": True,
            "name": redact_log_line(str(name or ""), limit=_MAX_NAME_CHARS),
            "title": redact_log_line(str(title or ""), limit=_MAX_NAME_CHARS),
            "enabled": enabled,
            "interval_days": interval if isinstance(interval, int) else None,
            "schedule_randomized": task.get("schedule_randomized") is True,
        }
    return "absent", {"found": False, "tasks_listed": len(butler)}


def _local(moment: datetime) -> datetime:
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo is not None else moment


def _when(moment: datetime | None) -> str:
    return "?" if moment is None else f"{moment:%Y-%m-%d %H:%M}"


def _logs_described(scan: BackupLogScan) -> str:
    names = [item.name for item in scan.logs_read]
    listed = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    lines = sum(item.lines for item in scan.logs_read)
    dated = sum(item.dated_lines for item in scan.logs_read)
    if scan.first_at is None or scan.last_at is None:
        return (
            f"{listed or 'no log'}: none of their {lines:,} line(s) has Plex's log-line format"
            if lines
            else f"{listed or 'no log'}: no lines"
        )
    days = (scan.last_at - scan.first_at).total_seconds() / 86_400
    return (
        f"{listed}: {dated:,} dated lines from {_when(scan.first_at)} to "
        f"{_when(scan.last_at)}, {days:.1f} days"
    )


def backup_status_from_logs(
    scan: BackupLogScan,
    *,
    butler: Sequence[Mapping[str, Any]] | None,
    max_age_days: int,
    today: date | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Plex's scheduled database backups judged from ``scan`` and Plex's scheduled-task list
    (``PlexClient.butler_tasks()``; ``None`` when not read), in the shape of
    ``check_database_backups`` with ``source: "plex_logs"`` (see the module).

    ``now`` is the moment of the check in Plex's local time (an aware value is converted to this
    computer's local time; default: now); ``today`` defaults to its date. The newest run, when
    unfinished and its last line is less than :data:`IN_PROGRESS_WINDOW` old, is still running:
    the runs before it decide.
    """

    reference = _local(now) if now is not None else datetime.now()  # Plex's local time
    day = today or reference.date()
    max_age = int(max_age_days)
    task_state, task = _backup_task(butler)
    interval = None if task is None else task.get("interval_days")
    newest_first = list(reversed(scan.runs))
    newest = newest_first[0] if newest_first else None
    in_progress = (
        newest is not None
        and newest.outcome == "unfinished"
        and reference - newest.last_line_at <= IN_PROGRESS_WINDOW
    )
    concluded = newest_first[1:] if in_progress else newest_first
    newest_good = next((run for run in concluded if run.outcome == "succeeded"), None)
    failed: list[str] = []
    for run in reversed(concluded):
        if run.outcome == "succeeded":
            continue
        if newest_good is not None and run.started_at <= newest_good.started_at:
            continue
        if run.day.isoformat() not in failed:
            failed.append(run.day.isoformat())
    age = None if newest_good is None else (day - newest_good.day).days
    document: dict[str, Any] = {
        "source": "plex_logs",
        "last_good": None if newest_good is None else newest_good.day.isoformat(),
        "last_good_age_days": age,
        "failed_since_last_good": failed,
        "max_age_days": max_age,
        "runs": [
            run.document(in_progress=in_progress and position == 0)
            for position, run in enumerate(newest_first[:MAX_RUNS_RETURNED])
        ],
        "butler_task": task,
        "logs_read": [item.document() for item in scan.logs_read],
        "logs_span": {
            "first_at": None if scan.first_at is None else scan.first_at.isoformat(),
            "last_at": None if scan.last_at is None else scan.last_at.isoformat(),
        },
        "archive_entries": scan.archive_entries,
        "other_mentions": {
            "count": scan.other_mentions,
            "samples": [item.document() for item in scan.other_samples],
        },
        "patterns_verified": PATTERNS_VERIFIED,
    }
    if scan.error is not None:
        document["error"] = {"code": scan.error, "message": scan.error_message}
    running = (
        f" A backup that started at {_when(newest.started_at)} is still running."
        if in_progress and newest is not None
        else ""
    )
    every = f" (Plex runs it every {interval} days)" if isinstance(interval, int) else ""
    steps: list[str]
    if task_state in {"disabled", "absent"}:
        status = "none"
        message = (
            "Plex's scheduled database backup (the Butler task 'BackupDatabase') is turned off."
            if task_state == "disabled"
            else "Plex's scheduled-task list has no database backup task ('BackupDatabase')."
        )
        if newest_good is not None:
            message += (
                f" The newest successful backup in its log is {newest_good.day} ({age} days old)."
            )
        steps = [
            "Turn on Plex's 'Backup database every three days' (Settings > Scheduled Tasks).",
        ]
    elif scan.error is not None:
        status = "unknown"
        message = f"Plex's log download could not be used: {scan.error_message}"
        steps = [
            "Download the logs from Plex Web (Settings > Troubleshooting > Download Logs) to "
            "check that they open, then run the check again.",
            (
                "Or choose Plex's 'Plug-in Support\\Databases' folder for the Plex database "
                "folder setting if this computer can reach it. The backups will be listed "
                "directly."
            ),
        ]
    elif failed:
        status = "failing"
        listed = " and ".join(failed[-4:])
        message = (
            f"Plex's log shows its database backups of {listed} failed or never finished"
            + (
                f"; the last good backup in the log is {newest_good.day} ({age} days old)."
                if newest_good is not None
                else f"; no successful backup is in the logs read ({_logs_described(scan)})."
            )
            + running
        )
        steps = [
            "Check the free space of the volume that holds Plex's data (a backup needs about "
            "the size of the live database) and the log lines in this check's runs (evidence).",
            "Run Plex's database backup again (Settings > Scheduled Tasks) once the cause is "
            "fixed, and confirm a new backup has the live database's size.",
        ]
        if newest_good is not None:
            steps.append(
                f"Copy the {newest_good.day} backup somewhere safe until a new one succeeds "
                "(Plex removes the oldest backups as it makes new ones)."
            )
    elif newest_good is None:
        status = "unknown"
        if in_progress and newest is not None:
            message = (
                f"A Plex database backup that started at {_when(newest.started_at)} is still "
                f"running, and no earlier run is in the logs read ({_logs_described(scan)})."
            )
        else:
            message = (
                "No database-backup run is in Plex's logs read ("
                + _logs_described(scan)
                + f"): the logs may have rotated past the last backup{every}, or Plex words it "
                "differently than BeatNeat expects."
            )
            if scan.other_mentions:
                message += (
                    f" {scan.other_mentions} line(s) mention the backup without saying it "
                    f"started, finished or failed."
                )
        steps = [
            "Check Plex's Settings > Scheduled Tasks and the newest "
            "'com.plexapp.plugins.library.db-YYYY-MM-DD' file in Plex's Databases folder on the "
            "NAS by hand, or run the check again soon after the next scheduled backup.",
            "If Plex's log does mention the backup, confirm BeatNeat's backup patterns with "
            "those lines: they are inferred, not yet verified against Plex's wording.",
        ]
    elif age is not None and age > max_age:
        status = "stale"
        message = (
            f"Plex's newest successful database backup in its log is {newest_good.day}, {age} "
            f"days old (more than {max_age})." + running
        )
        steps = [
            "Check that Plex's scheduled tasks run (Settings > Scheduled Tasks: the maintenance "
            "window and 'Backup database every three days').",
        ]
    else:
        status = "ok"
        message = (
            f"Plex's newest database backup in its log succeeded on {newest_good.day} "
            f"({age} day(s) old)." + running
        )
        steps = []
    return {**document, "status": status, "message": message, "next_steps": steps}


__all__ = [
    "BACKUP_FILE",
    "BACKUP_TASK",
    "DEFAULT_MAX_LINES",
    "HTTP_ACCESS",
    "HTTP_TRIGGER",
    "IN_PROGRESS_WINDOW",
    "LOG_LINE",
    "MAX_ARCHIVE_ENTRIES",
    "MAX_LINE_BYTES",
    "MAX_LOG_UNCOMPRESSED_BYTES",
    "MAX_RETURNED_LINE_CHARS",
    "MAX_RUNS_RETURNED",
    "NOTICE",
    "PATTERNS_VERIFIED",
    "RUN_FAILURE",
    "RUN_GAP",
    "RUN_START",
    "RUN_SUCCESS",
    "STORAGE_FAILURE",
    "BackupLogScan",
    "BackupRun",
    "LogEvidence",
    "LogFileRead",
    "backup_runs_from_logs",
    "backup_status_from_logs",
    "redact_log_line",
]
