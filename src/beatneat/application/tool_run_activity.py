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

import json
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
_QUOTED: Final = "recovery-path-json="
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
    return _append_summary(session_factory, tool, title, message, fence)


def _place_text(label: str, detail: str) -> str:
    """Quote separators, whitespace and undecodable filename bytes before SQLite sees them."""
    item = f"{label}{_REASON}{detail}"
    if (
        " ".join(item.split()) != item
        or "‖" in label + detail
        or "⇒" in label + detail
        or any("\ud800" <= char <= "\udfff" for char in item)
    ):
        return _QUOTED + json.dumps([label, detail], separators=(",", ":")).replace(" ", r"\u0020")
    return item


def record_places(
    session_factory: sessionmaker[Session],
    *,
    tool: str,
    title: str,
    summary: str,
    entries: Sequence[tuple[str, str]],
) -> set[int]:
    """Page exact recovery paths across Activity rows. Only acknowledge completed rows."""
    recorded: set[int] = set()
    page: list[str] = []
    indices: list[int] = []
    length = 0

    def finish() -> None:
        if page and _append_summary(
            session_factory, tool, title, summary + ": " + _ENTRY.join(page), None
        ):
            recorded.update(indices)

    capacity = _MESSAGE_LIMIT - len(summary) - 2
    for index, (label, detail) in enumerate(entries):
        # Workflow messages collapse whitespace. Escape just the exceptional paths and decode
        # them when the row opens, including names containing the Activity separators.
        item = _place_text(label, detail)
        if length + len(item) > capacity:
            finish()
            page, indices, length = [], [], 0
        if len(item) > capacity:
            # One unusually long path. Keep every part, even when a page fails to save.
            # JSON can need two six-character escapes per character.
            size = (capacity - 64) // (12 if item.startswith(_QUOTED) else 1)
            parts = [detail[n : n + size] for n in range(0, len(detail), size)]
            if all(
                _append_summary(
                    session_factory,
                    tool,
                    title,
                    f"{summary}: " + _place_text(f"{n}/{len(parts)}", part),
                    None,
                )
                for n, part in enumerate(parts, 1)
            ):
                recorded.add(index)
            continue
        page.append(item)
        indices.append(index)
        length += len(item) + len(_ENTRY)
    finish()
    return recorded


def _append_summary(
    session_factory: sessionmaker[Session],
    tool: str,
    title: str,
    message: str,
    fence: Callable[[Session], bool] | None,
) -> str | None:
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
        if entry.strip().startswith(_QUOTED):
            try:
                pair = json.loads(entry.strip().removeprefix(_QUOTED))
            except (ValueError, RecursionError):
                pair = None
            if isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair):
                tracks.append((pair[0], pair[1], None))
                continue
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
    "record_places",
    "record_summary",
    "summary_line",
]
