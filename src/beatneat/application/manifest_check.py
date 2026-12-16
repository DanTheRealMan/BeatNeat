"""The Library manifest check: what changed since the last check (0.8.37 part QX, LIB-13).

A few hundred audio files once became 0 bytes in a library and then in every backup, because
each copy copied the empty files and nothing compared the contents (see
``application/library_manifest``). The check catches such a loss before the next backup copy
spreads it: it writes an incremental Library manifest (``library_manifest.export_manifest`` with
``reuse_from`` the previous check's manifest, so only new and changed files are read) and
compares it with the previous one, entry by entry:

* a file that is **empty** now (0 bytes): a ``zero_length`` finding (``since_previous`` says
  whether it had bytes at the previous check);
* a file of the previous manifest that is **gone**: recorded (the app moved, renamed or removed
  it: ``application/library_history``) or a ``missing`` finding;
* a file whose size or SHA-256 **changed**: recorded (an app write, conversion or repair) or a
  ``changed`` finding.

Audio files only become ``missing`` or ``changed`` findings; any file (``library_manifest_scope``)
becomes a ``zero_length`` one. The first check has no previous manifest: it records the baseline
and reports the files that are empty now. Each check keeps its manifest and a report
(``check-<time>.jsonl`` and ``check-<time>.report.json`` in the data folder's
``manifests/checks``); the three newest manifests and twenty newest reports are kept. A stopped
check continues from its ``.partial`` file the next time. Nothing in the Library is written.
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final

from beatneat.application import library_manifest
from beatneat.application.backup_comparison import wanted as audio_file
from beatneat.application.library_history import LibraryHistory, path_key
from beatneat.application.library_manifest import ManifestEntry

REPORT_KIND: Final = "mp3-cleaner-manifest-check"
REPORT_VERSION: Final = 1
FOLDER: Final = Path("manifests") / "checks"
KEEP_MANIFESTS: Final = 3
KEEP_REPORTS: Final = 20
MAX_FINDINGS: Final = 10_000
FINDING_KINDS: Final = ("zero_length", "missing", "changed")


def check_folder(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S%fZ")


def complete_manifests(folder: Path) -> list[Path]:
    """The finished check manifests, oldest first."""

    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("check-*.jsonl") if path.is_file())


def reports(folder: Path) -> list[Path]:
    """The check reports, oldest first."""

    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("check-*.report.json") if path.is_file())


def latest_report(data_dir: Path) -> dict[str, Any] | None:
    """The newest check's report (None when no check has finished)."""

    for path in reversed(reports(check_folder(data_dir))):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(document, dict) and document.get("kind") == REPORT_KIND:
            return document
    return None


def _key(entry: ManifestEntry) -> str:
    return os.path.normcase(entry.root) + "\0" + entry.relative.casefold()


def _path(entry: ManifestEntry) -> str:
    return str(Path(entry.root).joinpath(*PurePosixPath(entry.relative).parts))


def diff(
    previous: Sequence[ManifestEntry] | None,
    current: Sequence[ManifestEntry],
    history: LibraryHistory,
) -> tuple[list[dict[str, Any]], Counter[str]]:
    """The findings and the counted outcomes of one check (see the module)."""

    counts: Counter[str] = Counter()
    findings: list[dict[str, Any]] = []
    now = {_key(entry): entry for entry in current}
    before = {} if previous is None else {_key(entry): entry for entry in previous}
    present_keys = {path_key(_path(entry)) for entry in current}

    def present(key: str) -> bool:
        return key in present_keys

    for key, entry in now.items():
        earlier = before.get(key)
        path = _path(entry)
        if entry.size == 0:
            since = earlier is not None and earlier.size > 0
            findings.append(
                {
                    "kind": "zero_length",
                    "path": path,
                    "size": 0,
                    "previous_size": None if earlier is None else earlier.size,
                    "since_previous": since,
                    "note": (
                        "Empty now; it had bytes at the previous check"
                        if since
                        else "Empty (0 bytes)"
                    ),
                }
            )
            counts["zero_length"] += 1
            continue
        if earlier is None:
            counts["new"] += 1 if previous is not None else 0
            continue
        changed = earlier.size != entry.size or (
            earlier.sha256 is not None
            and entry.sha256 is not None
            and earlier.sha256 != entry.sha256
        )
        if not changed:
            counts["unchanged"] += 1
            continue
        if history.written_any([path_key(path)]):
            counts["written_by_app"] += 1
            continue
        if not audio_file(entry.relative):
            counts["other_files_changed"] += 1
            continue
        counts["changed"] += 1
        findings.append(
            {
                "kind": "changed",
                "path": path,
                "size": entry.size,
                "previous_size": earlier.size,
                "since_previous": True,
                "note": "Changed since the previous check, and no write is recorded",
            }
        )
    for key, earlier in before.items():
        if key in now:
            continue
        path = _path(earlier)
        chain = history.chain(path_key(path), present)
        if len(chain) > 1 and present(chain[-1]):
            counts["moved_by_app"] += 1
            continue
        removal = history.removal_of(chain)
        if removal is not None:
            counts[f"removed_by_app_{removal.reason}"] += 1
            continue
        if not audio_file(earlier.relative):
            counts["other_files_missing"] += 1
            continue
        counts["missing"] += 1
        findings.append(
            {
                "kind": "missing",
                "path": path,
                "size": None,
                "previous_size": earlier.size,
                "since_previous": True,
                "note": "Gone since the previous check, and no move or removal is recorded",
            }
        )
    findings.sort(key=lambda item: (FINDING_KINDS.index(item["kind"]), item["path"].casefold()))
    return findings, counts


def _partial_output(folder: Path) -> Path | None:
    """A stopped check's manifest name (its ``.partial`` file goes on)."""

    partials = sorted(folder.glob("check-*.jsonl.partial"))
    if not partials:
        return None
    return partials[-1].with_name(partials[-1].name.removesuffix(".partial"))


def _prune(folder: Path) -> None:
    """The check's own files beyond the newest few (never a Library file)."""

    for old in complete_manifests(folder)[:-KEEP_MANIFESTS]:
        old.unlink(missing_ok=True)
    for old in reports(folder)[:-KEEP_REPORTS]:
        old.unlink(missing_ok=True)


def run_check(
    roots: Sequence[Path],
    data_dir: Path,
    history_loader: Callable[[], LibraryHistory],
    *,
    scope: library_manifest.ManifestScope,
    depth: str,
    decode_lossless: bool,
    ffmpeg: str | None,
    trigger: str = "manual",
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int | None, str], None] | None = None,
) -> dict[str, Any]:
    """One check (see the module): the manifest, the comparison, the report."""

    started = time.monotonic()
    folder = check_folder(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    finished = complete_manifests(folder)
    previous_path = finished[-1] if finished else None
    output = _partial_output(folder) or folder / f"check-{_stamp()}.jsonl"
    if output.exists():  # a crashed rename: never over a finished manifest
        output = folder / f"check-{_stamp()}.jsonl"
    summary = library_manifest.export_manifest(
        list(roots),
        output,
        scope=scope,
        decode_lossless=decode_lossless and depth == "hashes",
        ffmpeg=ffmpeg,
        reuse_from=previous_path,
        is_cancelled=is_cancelled,
        progress=progress,
        hash_files=depth == "hashes",
        count_first=True,
    )
    base = {
        "kind": REPORT_KIND,
        "version": REPORT_VERSION,
        "trigger": trigger,
        "roots": [str(root) for root in roots],
        "scope": scope,
        "depth": depth,
        "manifest": summary.get("path"),
        "previous_manifest": None if previous_path is None else str(previous_path),
        "files": summary.get("files"),
        "reused_entries": summary.get("reused_entries"),
        "errors": summary.get("error_count"),
    }
    if summary.get("cancelled"):
        return {
            **base,
            "status": "stopped",
            "complete": False,
            "cancelled": True,
            "note": "Stopped: the next check goes on from the files read so far.",
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    _header, current, _summary = library_manifest.read_manifest(Path(str(summary["path"])))
    previous: list[ManifestEntry] | None = None
    if previous_path is not None:
        _old_header, previous, _old_summary = library_manifest.read_manifest(previous_path)
    if progress is not None:
        progress(len(current), len(current), "Comparing with the previous check")
    findings, counts = diff(previous, current, history_loader())
    report = {
        **base,
        "status": "completed",
        "complete": True,
        "cancelled": False,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "baseline": previous_path is None,
        "counts": dict(sorted(counts.items())),
        "finding_count": len(findings),
        "findings": findings[:MAX_FINDINGS],
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    target = folder / f"{Path(str(summary['path'])).stem}.report.json"
    staging = folder / f".{target.name}.tmp"
    staging.write_text(json.dumps(report, sort_keys=True, indent=1), encoding="utf-8")
    os.replace(staging, target)
    report["report"] = str(target)
    _prune(folder)
    return report


def findings_by_path(report: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """A report's findings by path key."""

    if not report:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for item in report.get("findings") or ():
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            found[path_key(item["path"])] = item
    return found


__all__ = [
    "FINDING_KINDS",
    "FOLDER",
    "KEEP_MANIFESTS",
    "KEEP_REPORTS",
    "REPORT_KIND",
    "check_folder",
    "complete_manifests",
    "diff",
    "findings_by_path",
    "latest_report",
    "reports",
    "run_check",
]
