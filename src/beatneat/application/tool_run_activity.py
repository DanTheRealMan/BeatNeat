"""Activity's row for a tool run that left files out (0.8.x, unreleased; migration 0086).

One file a write refuses never stops a run (the over-long paths rule, setting
``over_long_paths``): the genre repair and the bulk tools leave such a file out on its own and go
on. Such a file is never written, so no transaction journal names it. ``record_left_out``
appends one ``tool_run`` workflow outcome per run that left files out ("Genre repair left 2 files
out"); its terminal event's message lists each file and its reason, and Activity reads them back
(``left_out_tracks``) as the row's tracks. The events are append-only, like every workflow event.

0.8.58: ``record_summary`` appends the same kind of outcome for a run that ends with a summary
(a spreadsheet tag import): the row's title, its one-line summary and each entry (a spreadsheet
row and its reason). An entry that is not a file path has no path in Activity.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any, Final
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

KIND: Final = "tool_run"
# Between the files of the message, and between a file's path and its reason. Neither is a
# character a library path uses in practice; a path holding one is shown as written.
_ENTRY: Final = " ‖ "
_REASON: Final = " ⇒ "
_MESSAGE_LIMIT: Final = 4_000
_MAX_LISTED: Final = 40


@dataclass(frozen=True, slots=True)
class LeftOutFile:
    """One file a run left out, as Activity lists it."""

    path: str
    reason: str

    @property
    def name(self) -> str:
        return PureWindowsPath(self.path).name or self.path


def left_out_files(items: Sequence[Mapping[str, Any]]) -> list[LeftOutFile]:
    """The planners' ``refused`` / ``failed_files`` items as files with a reason (deduplicated
    by path, the first reason kept)."""

    seen: set[str] = set()
    files: list[LeftOutFile] = []
    for item in items:
        path = str(item.get("path") or "").strip()
        if not path or path.casefold() in seen:
            continue
        seen.add(path.casefold())
        reason = " ".join(str(item.get("message") or item.get("reason") or "left out").split())
        files.append(LeftOutFile(path, reason[:300]))
    return files


def record_left_out(
    session_factory: sessionmaker[Session],
    *,
    tool: str,
    items: Sequence[Mapping[str, Any]],
) -> str | None:
    """Append the run's Activity row when it left files out; its operation id, else ``None``.

    Best effort: History never makes a finished run fail, so a refused append returns ``None``.
    """

    files = left_out_files(items)
    if not files:
        return None
    count = len(files)
    noun = "file" if count == 1 else "files"
    title = f"{tool} left {count:,} {noun} out"
    listed: list[str] = []
    length = len(title) + 2
    for file in files[:_MAX_LISTED]:
        entry = f"{file.path}{_REASON}{file.reason}"
        if length + len(entry) + len(_ENTRY) > _MESSAGE_LIMIT:
            break
        listed.append(entry)
        length += len(entry) + len(_ENTRY)
    more = count - len(listed)
    message = f"{title}: " + _ENTRY.join(listed) + (f"{_ENTRY}and {more:,} more" if more else "")
    operation_id = uuid4().hex
    store = WorkflowActivityEventStore(session_factory)
    try:
        store.append(
            operation_kind=KIND,
            event_type="STARTED",
            source_path=tool,
            message=f"{title}.",
            operation_id=operation_id,
        )
        store.append(
            operation_kind=KIND,
            event_type="COMPLETED",
            source_path=tool,
            message=message,
            operation_id=operation_id,
        )
    except Exception:  # History is evidence: a run that finished is never failed by it
        return None
    return operation_id


def record_summary(
    session_factory: sessionmaker[Session],
    *,
    tool: str,
    title: str,
    summary: str,
    entries: Sequence[tuple[str, str]],
    fence: Callable[[Session], bool] | None = None,
) -> str | None:
    """Append a run's Activity row with its summary and entries; its operation id, else
    ``None`` (best effort, like ``record_left_out``). ``summary`` never holds ': '."""

    line = summary.replace(": ", " · ")
    listed: list[str] = []
    length = len(line) + 2
    for label, reason in entries:
        entry = f"{' '.join(label.split())}{_REASON}{' '.join(reason.split())[:300]}"
        if length + len(entry) + len(_ENTRY) > _MESSAGE_LIMIT:
            break
        listed.append(entry)
        length += len(entry) + len(_ENTRY)
    more = len(entries) - len(listed)
    message = (
        f"{line}: " + _ENTRY.join(listed) + (f"{_ENTRY}and {more:,} more" if more else "")
        if listed
        else f"{line}."
    )
    operation_id = uuid4().hex
    store = WorkflowActivityEventStore(session_factory)
    try:
        store.append(
            operation_kind=KIND,
            event_type="STARTED",
            source_path=tool,
            message=f"{title}.",
            operation_id=operation_id,
            fence=fence,
        )
        store.append(
            operation_kind=KIND,
            event_type="COMPLETED",
            source_path=tool,
            message=message,
            operation_id=operation_id,
            fence=fence,
        )
    except Exception:  # History is evidence: a run that finished is never failed by it
        return None
    return operation_id


def is_summary(first_message: str, last_message: str) -> bool:
    """Whether a ``tool_run`` row is a summary (``record_summary``) rather than a list of
    files left out, whose last message repeats its title."""

    return not last_message.startswith(first_message.rstrip("."))


def summary_line(message: str) -> str:
    """The one-line summary of a ``record_summary`` message."""

    return message.partition(": ")[0].rstrip(".")


def left_out_tracks(message: str) -> tuple[tuple[str, str, str | None], ...]:
    """``(title, detail, path)`` of each file a ``tool_run`` message lists (``record_left_out``)."""

    _title, separator, body = message.partition(": ")
    if not separator:
        return ()
    tracks: list[tuple[str, str, str | None]] = []
    for entry in body.split(_ENTRY.strip()):
        path, found, reason = entry.strip().partition(_REASON.strip())
        if not found:
            if entry.strip():
                tracks.append((entry.strip(), "", None))
            continue
        clean = path.strip()
        if not clean.startswith("/") and not PureWindowsPath(clean).is_absolute():
            # 0.8.58: a summary's entry (a spreadsheet row, an album by AC/DC) is not a file.
            tracks.append((clean, reason.strip(), None))
            continue
        tracks.append((PureWindowsPath(clean).name or clean, reason.strip(), clean))
    return tuple(tracks)


__all__ = [
    "KIND",
    "LeftOutFile",
    "is_summary",
    "left_out_files",
    "left_out_tracks",
    "record_left_out",
    "record_summary",
    "summary_line",
]
