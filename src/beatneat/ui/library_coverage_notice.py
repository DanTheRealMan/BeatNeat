"""The library coverage needs in plain words, and the coverage audit's result (0.7.88 part A).

The library roots need a rescan after a scan-rule change
(``application.library_coverage.rescan_status``), or a coverage check is due. Home's
Configuration and health lists both as needs (``ui/home_configuration.coverage_rows``): Scan
library roots starts the scan of exactly the roots that need it (:func:`rescan_roots`), Check
coverage runs ``library.coverage.audit`` in the background. Since 0.8.61
the Library page no longer repeats them in a notice above its tables. Home is the one
place, and the check's progress and Cancel Check are under Settings > Library and scanning >
Library coverage. :func:`coverage_audit_details` writes an audit's counts by extension and folder
with samples; since 0.8.15 a finished check's findings are a banner that offers the scan it
proposes (``ui/window_banners.py``), not a modal box.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from beatneat.domain.scope import ScanRoot

AuditDecision = Literal["scan", "close"]


def rescan_need(status: Mapping[str, Any]) -> tuple[str, str] | None:
    """The rescan the status asks for in plain words: the need as a sentence and why (0.8.60,
    Home's Configuration and health). None: no rescan."""

    if not status.get("needed"):
        return None
    to_scan = [item for item in status.get("roots_to_scan") or [] if isinstance(item, Mapping)]
    roots = [item for item in status.get("roots") or [] if isinstance(item, Mapping)]
    count = len(to_scan)
    total = max(len(roots), count)
    need = (
        f"{count:,} of {total:,} library {'root' if total == 1 else 'roots'} "
        f"{'needs' if count == 1 else 'need'} a rescan"
    )
    subject = f"{to_scan[0].get('path') or 'This root'} has" if count == 1 else "They have"
    why = (
        f"{subject} not been scanned whole since a release changed which files a scan finds "
        "(it added formats), so supported files there may be missing from the Library."
    )
    if status.get("policy") == "automatic":
        why += " The rescan starts by itself the next time BeatNeat is idle."
    else:
        why += " A scan reads the files and changes none of them."
    return need, why


def coverage_check_need(status: Mapping[str, Any]) -> tuple[str, str] | None:
    """A coverage check that is due (the Coverage check setting) in plain words: the need and
    why. None: not due."""

    check = status.get("coverage_check")
    if not isinstance(check, Mapping) or not check.get("due"):
        return None
    days = int(check.get("every_days") or 0)
    why = "The check lists supported files that are missing from the Library and changes nothing."
    if days:
        why = (
            f"Coverage check asks for one when a library root's last whole scan is {days:,} "
            f"days old or more. {why}"
        )
    return "A library coverage check is due", why


def rescan_roots(status: Mapping[str, Any] | None) -> list[ScanRoot]:
    """The roots a ``rescan_status`` document asks to scan again (none when no rescan is
    needed, or before the first read)."""

    if not status or not status.get("needed"):
        return []
    return [
        ScanRoot(Path(str(item["path"])), recursive=bool(item.get("recursive", True)))
        for item in status.get("roots_to_scan") or []
        if isinstance(item, Mapping) and item.get("path")
    ]


def scan_roots_of(calls: Sequence[Mapping[str, Any]]) -> list[ScanRoot]:
    """The roots of proposed ``library.scan`` calls (each call has one recursion flag)."""

    roots: list[ScanRoot] = []
    for call in calls:
        arguments = call.get("arguments")
        if call.get("operation") != "library.scan" or not isinstance(arguments, Mapping):
            continue
        recursive = bool(arguments.get("recursive", True))
        for path in arguments.get("roots") or []:
            if isinstance(path, str) and path:
                roots.append(ScanRoot(Path(path), recursive=recursive))
    return roots


def coverage_audit_details(result: Mapping[str, Any]) -> str:
    """The audit's counts by extension and folder, samples and gone rows, as plain text."""

    lines: list[str] = []
    missing = result.get("missing")
    if isinstance(missing, Mapping) and missing.get("count"):
        lines.append(f"Never in the Library: {int(missing['count']):,} files")
        for suffix, count in dict(missing.get("by_extension") or {}).items():
            lines.append(f"  {suffix}: {int(count):,}")
        lines.append("Folders (most missing first):")
        for item in list(missing.get("folders") or [])[:50]:
            lines.append(f"  {int(item['count']):,}  {item['folder']}")
        lines.append("Samples:")
        lines.extend(f"  {path}" for path in list(missing.get("samples") or [])[:20])
    marked = result.get("marked_unavailable")
    if isinstance(marked, Mapping) and marked.get("count"):
        lines.append(f"In the Library but marked unavailable: {int(marked['count']):,} files")
        lines.extend(f"  {path}" for path in list(marked.get("samples") or [])[:10])
    gone = result.get("gone")
    if isinstance(gone, Mapping) and gone.get("count"):
        lines.append(f"Library rows whose files are gone: {int(gone['count']):,}")
        lines.extend(f"  {path}" for path in list(gone.get("samples") or [])[:10])
    unreadable = result.get("unreadable_folders")
    if isinstance(unreadable, Mapping) and unreadable.get("count"):
        lines.append(f"Folders that could not be listed: {int(unreadable['count']):,}")
    return "\n".join(lines) or "Nothing is missing."
