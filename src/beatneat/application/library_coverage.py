"""Library coverage: files the Library never inventoried, and roots that need a rescan (0.7.88 A).

Example: a read-only walk of a real library found that more than a tenth of its supported audio
files were never in ``inventory_records`` (mostly FLAC, then WMA and APE), whole folders among
them (FLAC copies beside inventoried MP3s, bootleg trees). FLAC, WMA and APE became supported
in 0.7.41, but nothing rescanned the library roots afterwards and every later
scan was targeted, so the duplicates planner and the Plex checks never saw most lossless copies.

* :func:`audit_library_coverage` (``library.coverage.audit``, read-only): one bounded, cancellable
  walk of the library roots by the scan's own discovery rules (supported names, hidden and staging
  names skipped, links never followed), compared with the Library: supported files never
  inventoried (or inventoried but marked unavailable), counted by folder and by extension with
  samples, and Library rows whose files are gone although still marked available (proven by the
  listing of their folder, no per-file probe), and the ``library.scan`` that would add them.
* :class:`ScanRules` / :func:`current_scan_rules`: the supported suffixes and the discovery rules
  version, signed. Every completed scan records, per root it walked whole, the signature it walked
  by (:func:`record_completed_scan`, ``db/library_coverage_repository.py``).
* :func:`rescan_status`: a saved root whose last whole scan used other rules (a release added a
  format) or that was never scanned whole is reported as needing a rescan until one runs; the
  desktop shows a notice and ``system.status`` reports it. ``library_rescan_after_rule_change``
  decides whether that rescan is only proposed (default) or started at the next idle time, and
  ``library_coverage_check_days`` proposes a coverage audit when the last whole scan is older.

0.8.62: the walk pauses and continues. ``pause_requested`` ends it at the next folder with
``status: "paused"`` and the walk's position (``walk``: the folders still to list, root by root,
the folders listed, the files found and the counts so far); ``resume`` starts from such a
position, so a Continue lists only the folders left and gives the result an uninterrupted walk
gives. ``checkpoint`` receives the same position every ``checkpoint_seconds`` while it walks,
so a window closed (or a computer turned off) part-way leaves a recent one. A position of other
roots, or of an older walk, is not continued: the walk starts over (``restart_count`` is told).

The position stays small on a large library (version 2): the counts by folder and extension and
the first samples of each kind of file found (not every path), and the Library files of the folders
already listed that were not in their listing (``absent``: few), instead of every file found. The
automation server's ``library.coverage.audit`` run saves it as the run's checkpoint, so its
Continue (after Pause or an interruption) goes on from there too.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.media import (
    is_hidden_or_staging_name,
    is_library_directory_name,
    is_library_media_path,
)
from beatneat.db.library_coverage_repository import CoveredRoot, LibraryCoverageRepository
from beatneat.db.models import InventoryRecordModel, ScanJobModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.scope import OperationScope, ScanRoot

# The discovery rules (filesystem/discovery.py), versioned: 1 every supported name; 2 (0.7.29)
# hidden names and BeatNeat's staging copies are neither yielded nor entered. A release that
# changes which files a scan finds bumps this; adding a format changes the signature by itself.
DISCOVERY_RULES_VERSION: Final = 2
# Rule sets of releases before 0.7.88, which recorded no rules with their scans: a completed whole
# scan of a root since that release counts as walked by those rules. The suffixes are spelled out,
# so a format added later never matches a stale entry here.
_KNOWN_RULE_SETS: Final[Mapping[tuple[tuple[str, ...], int], tuple[str, datetime]]] = {
    (
        (".ape", ".flac", ".m4a", ".mp2", ".mp3", ".mp4", ".ogg", ".wma"),
        2,
    ): ("0.7.41", datetime(2026, 10, 3, 8, 31, 59, tzinfo=UTC)),
}
# The walk's bound (every folder and file it lists counts), as the 0.7.74 recovery walk's.
MAX_AUDIT_ENTRIES: Final = 2_000_000
MAX_SAMPLE_LIMIT: Final = 1_000
MAX_FOLDER_LIMIT: Final = 5_000
# A suggested library.scan names the exact folders up to this many, else the library roots.
MAX_SUGGESTED_FOLDERS: Final = 200
# 0.8.62: the walk's position (``walk``), versioned; a position is written this often. Version 2:
# the compact position (counts and samples, and the absent Library files of the folders listed).
WALK_VERSION: Final = 2
WALK_CHECKPOINT_SECONDS: Final = 30.0
_JOB_HISTORY_LIMIT: Final = 2_000
RescanPolicy = Literal["propose", "automatic"]


@dataclass(frozen=True, slots=True)
class ScanRules:
    """Which files a library scan finds: the supported suffixes and the discovery rules."""

    suffixes: tuple[str, ...]
    discovery_version: int

    @property
    def signature(self) -> str:
        payload = json.dumps(
            {"suffixes": list(self.suffixes), "discovery": self.discovery_version},
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @property
    def known_since(self) -> tuple[str, datetime] | None:
        """The release (and its tag time) since which scans found files by these rules, for
        scans of releases that recorded no rules (None: a rule set this table does not know)."""

        return _KNOWN_RULE_SETS.get((self.suffixes, self.discovery_version))

    def document(self) -> dict[str, Any]:
        since = self.known_since
        return {
            "signature": self.signature,
            "suffixes": list(self.suffixes),
            "discovery_rules_version": self.discovery_version,
            "since_release": None if since is None else since[0],
        }


def current_scan_rules() -> ScanRules:
    return ScanRules(tuple(sorted(SUPPORTED_MEDIA_SUFFIXES)), DISCOVERY_RULES_VERSION)


def canonical_roots(roots: Iterable[ScanRoot]) -> tuple[ScanRoot, ...]:
    """Merge duplicates and drop a root inside another recursive root (path order)."""

    merged: dict[str, ScanRoot] = {}
    for root in roots:
        key = normalize_path(root.path)
        known = merged.get(key)
        merged[key] = (
            root
            if known is None
            else ScanRoot(known.path, recursive=known.recursive or root.recursive)
        )
    kept = [
        root
        for key, root in merged.items()
        if not any(
            other.recursive and other_key != key and _inside(key, other_key)
            for other_key, other in merged.items()
        )
    ]
    return tuple(sorted(kept, key=lambda root: normalize_path(root.path)))


def _inside(child_key: str, parent_key: str) -> bool:
    try:
        return os.path.commonpath((child_key, parent_key)) == parent_key
    except ValueError:
        return False


def _covers(entry_key: str, entry_recursive: bool, root: ScanRoot) -> bool:
    """Whether a whole scan of ``entry`` walked all of ``root``."""

    root_key = normalize_path(root.path)
    if entry_key == root_key:
        return entry_recursive or not root.recursive
    return entry_recursive and _inside(root_key, entry_key)


# -- recording ----------------------------------------------------------------------------------


def record_completed_scan(
    session: Session,
    scope: OperationScope,
    *,
    job_id: str | None,
    completed_at: datetime | None = None,
    rules: ScanRules | None = None,
) -> int:
    """Record, per root a completed scan walked (an existing folder), the rules it walked by.

    Called by ``ScanService`` when a scan completes (never for a cancelled or failed one); the
    caller commits. Returns the number of roots recorded.
    """

    used = rules or current_scan_rules()
    when = completed_at or datetime.now(UTC)
    entries = [
        CoveredRoot(
            path=str(root.path),
            normalized_path=normalize_path(root.path),
            recursive=root.recursive,
            rules_signature=used.signature,
            rules_version=used.discovery_version,
            job_id=job_id,
            completed_at=when,
        )
        for root in scope.roots
        if _is_dir(root.path)
    ]
    if entries:
        LibraryCoverageRepository(session).record(entries)
    return len(entries)


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


# -- the rescan status ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RootCoverage:
    path: str
    recursive: bool
    covered: bool
    basis: Literal["recorded", "scan_history"] | None
    last_whole_scan: datetime | None
    rules_signature: str | None
    reason: str

    def document(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "recursive": self.recursive,
            "covered": self.covered,
            "basis": self.basis,
            "last_whole_scan": None
            if self.last_whole_scan is None
            else self.last_whole_scan.isoformat(),
            "rules_signature": self.rules_signature,
            "reason": self.reason,
        }


def rescan_status(
    session: Session,
    *,
    policy: str = "propose",
    coverage_check_days: int = 0,
    now: datetime | None = None,
    rules: ScanRules | None = None,
) -> dict[str, Any]:
    """Whether the saved library roots need a rescan under the current scan rules (read-only).

    A root is covered by a completed scan that walked it whole (the root itself, or a recursive
    root above it) and recorded the current rules' signature; for scans of releases before 0.7.88
    (no recorded rules), by a completed whole scan since the release that introduced the current
    rules. ``coverage_check_days`` (0: off) also proposes a coverage audit once the oldest whole
    scan of a root is older than that.
    """

    used = rules or current_scan_rules()
    moment = now or datetime.now(UTC)
    saved = [
        ScanRoot(record.path, recursive=record.recursive)
        for record in RootRepository(session).list_roots()
    ]
    roots = canonical_roots(saved)
    recorded = LibraryCoverageRepository(session).load()
    since = used.known_since
    history = _completed_scan_history(session, since[1]) if since is not None else []
    coverage: list[RootCoverage] = []
    for root in roots:
        coverage.append(_root_coverage(root, recorded, history, used))
    to_scan = [item for item in coverage if not item.covered]
    needed = bool(to_scan)
    calls = _scan_calls([ScanRoot(Path(item.path), item.recursive) for item in to_scan])
    if not roots:
        message = "No library roots are saved, so nothing needs a rescan."
    elif needed:
        message = (
            f"{len(to_scan)} of {len(roots)} library root(s) need a rescan: their last whole scan "
            "found files by other rules (a release added a format or changed which files a scan "
            "finds) or they were never scanned whole, so supported files there may be missing "
            "from the Library. "
            + (
                ("Your Rescan after a rule change setting starts the rescan at the next idle time.")
                if policy == "automatic"
                else "Run the Library coverage check to find these files, then scan their folders."
            )
        )
    else:
        message = "Every library root was scanned whole by the current scan rules."
    scanned = [item.last_whole_scan for item in coverage if item.last_whole_scan is not None]
    oldest = min(scanned) if len(scanned) == len(coverage) and scanned else None
    due = bool(
        coverage_check_days
        and roots
        and (oldest is None or moment - oldest >= timedelta(days=coverage_check_days))
    )
    return {
        "needed": needed,
        "policy": policy,
        "rules": used.document(),
        "roots": [item.document() for item in coverage],
        "roots_to_scan": [{"path": item.path, "recursive": item.recursive} for item in to_scan],
        "message": message,
        "next_steps": calls if needed else [],
        "coverage_check": {
            "every_days": coverage_check_days,
            "due": due,
            "oldest_whole_scan": None if oldest is None else oldest.isoformat(),
            "message": (
                "A library coverage check is due: the Library coverage check lists supported files "
                "missing from the Library (read-only)."
                if due
                else "Off."
                if not coverage_check_days
                else "Not due."
            ),
        },
    }


def _root_coverage(
    root: ScanRoot,
    recorded: Mapping[str, CoveredRoot],
    history: Sequence[tuple[datetime, tuple[tuple[str, bool], ...]]],
    rules: ScanRules,
) -> RootCoverage:
    covering = [
        entry
        for entry in recorded.values()
        if _covers(entry.normalized_path, entry.recursive, root)
    ]
    current = [entry for entry in covering if entry.rules_signature == rules.signature]
    if current:
        newest = max(current, key=lambda entry: entry.completed_at)
        return RootCoverage(
            str(root.path),
            root.recursive,
            True,
            "recorded",
            newest.completed_at,
            newest.rules_signature,
            "Scanned whole by the current scan rules.",
        )
    for finished, scope_roots in history:
        if any(_covers(key, recursive, root) for key, recursive in scope_roots):
            return RootCoverage(
                str(root.path),
                root.recursive,
                True,
                "scan_history",
                finished,
                None,
                "Scanned whole since the release of the current scan rules.",
            )
    if covering:
        newest = max(covering, key=lambda entry: entry.completed_at)
        return RootCoverage(
            str(root.path),
            root.recursive,
            False,
            "recorded",
            newest.completed_at,
            newest.rules_signature,
            "Its last whole scan found files by other scan rules (a release added a format or "
            "changed which files a scan finds).",
        )
    return RootCoverage(
        str(root.path),
        root.recursive,
        False,
        None,
        None,
        None,
        "Never scanned whole by the current scan rules (no completed scan of the whole root "
        "since they were introduced).",
    )


def _completed_scan_history(
    session: Session, since: datetime
) -> list[tuple[datetime, tuple[tuple[str, bool], ...]]]:
    """Completed scans since ``since`` (newest first): finish time and their roots."""

    rows = session.execute(
        select(ScanJobModel.scope_snapshot, ScanJobModel.finished_at, ScanJobModel.created_at)
        .where(ScanJobModel.status == "completed")
        .order_by(ScanJobModel.created_at.desc())
        .limit(_JOB_HISTORY_LIMIT)
    ).all()
    found: list[tuple[datetime, tuple[tuple[str, bool], ...]]] = []
    for snapshot, finished, created in rows:
        started = _utc(created)
        if started is None or started < since:
            continue
        try:
            decoded = json.loads(snapshot)
        except (TypeError, ValueError):
            continue
        roots: list[tuple[str, bool]] = []
        for item in decoded.get("roots") or [] if isinstance(decoded, dict) else []:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                roots.append((normalize_path(Path(item["path"])), bool(item.get("recursive"))))
        if roots:
            found.append((_utc(finished) or started, tuple(roots)))
    return found


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _scan_calls(roots: Sequence[ScanRoot]) -> list[dict[str, Any]]:
    """One ``library.scan`` per recursion flag (the operation takes one flag for its roots)."""

    calls: list[dict[str, Any]] = []
    for recursive in (True, False):
        paths = [str(root.path) for root in roots if root.recursive is recursive]
        if paths:
            calls.append(
                {"operation": "library.scan", "arguments": {"roots": paths, "recursive": recursive}}
            )
    return calls


# -- the audit -------------------------------------------------------------------------------


@dataclass(slots=True)
class _Tally:
    count: int = 0
    paths: list[str] = field(default_factory=list)
    folders: Counter[str] = field(default_factory=Counter)
    folder_names: dict[str, str] = field(default_factory=dict)
    extensions: Counter[str] = field(default_factory=Counter)

    def add(self, path: str) -> None:
        self.count += 1
        self.paths.append(path)
        folder = os.path.dirname(path)
        key = normalize_path(Path(folder))
        self.folders[key] += 1
        self.folder_names.setdefault(key, folder)
        self.extensions[PurePath(path).suffix.casefold() or "(none)"] += 1

    def document(self, *, sample_limit: int, folder_limit: int) -> dict[str, Any]:
        folders = sorted(self.folders.items(), key=lambda item: (-item[1], item[0]))
        return {
            "count": self.count,
            "by_extension": dict(sorted(self.extensions.items(), key=lambda i: (-i[1], i[0]))),
            "folder_count": len(self.folders),
            "folders": [
                {"folder": self.folder_names[key], "count": count}
                for key, count in folders[:folder_limit]
            ],
            "folders_truncated": len(folders) > folder_limit,
            "samples": sorted(self.paths, key=str.casefold)[:sample_limit],
        }

    def state(self) -> dict[str, Any]:
        """0.8.62: what a paused walk keeps of this tally: its counts and the first samples a
        document can show (``MAX_SAMPLE_LIMIT``, in its order), not every path."""

        return {
            "count": self.count,
            "folders": dict(self.folders),
            "folder_names": dict(self.folder_names),
            "extensions": dict(self.extensions),
            "samples": sorted(self.paths, key=str.casefold)[:MAX_SAMPLE_LIMIT],
        }

    @classmethod
    def restored(cls, state: object) -> _Tally:
        """A tally a paused walk kept (``state``); the files found from now on are added to it,
        and its document is the one an uninterrupted walk gives."""

        if not isinstance(state, Mapping):
            return cls()
        tally = cls(count=int(state.get("count") or 0))
        tally.paths = [str(path) for path in state.get("samples") or []]
        tally.folders = Counter(
            {str(key): int(value) for key, value in dict(state.get("folders") or {}).items()}
        )
        tally.folder_names = {
            str(key): str(value) for key, value in dict(state.get("folder_names") or {}).items()
        }
        tally.extensions = Counter(
            {str(key): int(value) for key, value in dict(state.get("extensions") or {}).items()}
        )
        return tally


def walk_remaining(walk: Mapping[str, Any]) -> list[str]:
    """0.8.62: the folders a paused walk has still to list, in the order it lists them (the
    current root's pending folders, then every root not started)."""

    roots = [str(item.get("path")) for item in walk.get("roots") or []]
    index = int(walk.get("root_index") or 0)
    return [str(path) for path in walk.get("pending") or []] + roots[index + 1 :]


def audit_library_coverage(
    session_factory: Callable[[], Session],
    roots: Sequence[ScanRoot] | None = None,
    *,
    sample_limit: int = 50,
    folder_limit: int = 200,
    max_entries: int = MAX_AUDIT_ENTRIES,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    include_hidden_folders: bool = False,
    pause_requested: Callable[[], bool] | None = None,
    resume: Mapping[str, Any] | None = None,
    checkpoint: Callable[[dict[str, Any]], None] | None = None,
    checkpoint_seconds: float | None = None,
    restart_count: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Walk the roots once and compare them with the Library (read-only; see the module;
    0.8.62: ``pause_requested``, ``resume`` and ``checkpoint`` pause and continue it;
    ``restart_count`` is told when a ``resume`` can't be used and the walk starts over)."""

    if not 1 <= sample_limit <= MAX_SAMPLE_LIMIT:
        raise ValueError(f"sample_limit is 1-{MAX_SAMPLE_LIMIT:,}.")
    if not 1 <= folder_limit <= MAX_FOLDER_LIMIT:
        raise ValueError(f"folder_limit is 1-{MAX_FOLDER_LIMIT:,}.")
    started = time.monotonic()
    with session_factory() as session:
        if roots is None:
            saved = [
                ScanRoot(record.path, recursive=record.recursive)
                for record in RootRepository(session).list_roots()
            ]
        else:
            saved = list(roots)
        audited = canonical_roots(saved)
        root_keys = {normalize_path(root.path): root for root in audited}
        inventory = _inventory_under(session, root_keys)
    if not audited:
        raise ValueError("No library roots are saved; name the roots to audit.")
    unavailable = [str(root.path) for root in audited if not _is_dir(root.path)]
    missing = _Tally()
    marked_unavailable = _Tally()
    walked_dirs: set[str] = set()
    unreadable: list[str] = []
    entries = 0
    supported = 0
    stopped: str | None = None
    roots_document = [{"path": str(root.path), "recursive": root.recursive} for root in audited]
    # The folder of each Library file (by its key), worked out once when a position needs it.
    parents: dict[str, str] = {}

    def parent_of(key: str, path: str) -> str:
        found = parents.get(key)
        if found is None:
            found = parents[key] = normalize_path(Path(path).parent)
        return found

    # 0.8.62: a paused walk of these roots continues where it paused.
    first_root = 0
    resumed_pending: list[Path] | None = None
    carried_seconds = 0.0
    continued = _resumable(resume, roots_document)
    if resume is not None and continued is None and restart_count is not None:
        restart_count()
    if continued is not None:
        first_root = int(continued["root_index"])
        resumed_pending = [Path(str(path)) for path in continued.get("pending") or []]
        walked_dirs = {str(key) for key in continued.get("walked") or []}
        unreadable = [str(path) for path in continued.get("unreadable") or []]
        entries = int(continued.get("entries") or 0)
        supported = int(continued.get("supported") or 0)
        carried_seconds = float(continued.get("seconds") or 0.0)
        missing = _Tally.restored(continued.get("missing"))
        marked_unavailable = _Tally.restored(continued.get("marked"))
        # The Library files of the folders already listed were found in their listing, but
        # for the few that were not (``absent``): they leave the comparison as the walk left them.
        absent = {str(key) for key in continued.get("absent") or []}
        for key, (_status, path) in list(inventory.items()):
            if key not in absent and parent_of(key, path) in walked_dirs:
                del inventory[key]
    last_checkpoint = time.monotonic()
    # Read when the walk starts (the module's value unless the caller names one).
    every = WALK_CHECKPOINT_SECONDS if checkpoint_seconds is None else checkpoint_seconds

    def position(root_index: int, pending: Sequence[Path]) -> dict[str, Any]:
        return {
            "version": WALK_VERSION,
            "roots": roots_document,
            "root_index": root_index,
            "pending": [str(path) for path in pending],
            "walked": sorted(walked_dirs),
            "unreadable": list(unreadable),
            "entries": entries,
            "supported": supported,
            "missing": missing.state(),
            "marked": marked_unavailable.state(),
            "absent": sorted(
                key
                for key, (_status, path) in inventory.items()
                if parent_of(key, path) in walked_dirs
            ),
            "seconds": round(carried_seconds + time.monotonic() - started, 3),
        }

    walk: dict[str, Any] | None = None
    for root_index, root in enumerate(audited):
        if stopped is not None:
            break
        if root_index < first_root:
            continue
        if root_index == first_root and resumed_pending is not None:
            pending = resumed_pending
        elif not _is_dir(root.path):
            continue
        else:
            pending = [root.path]
        while pending:
            if is_cancelled is not None and is_cancelled():
                stopped = "cancelled"
                break
            if pause_requested is not None and pause_requested():
                stopped = "paused"
                walk = position(root_index, pending)
                break
            if checkpoint is not None and time.monotonic() - last_checkpoint >= every:
                last_checkpoint = time.monotonic()
                checkpoint(position(root_index, pending))
            directory = pending.pop()
            try:
                listing = list(os.scandir(directory))
            except OSError:
                unreadable.append(str(directory))
                continue
            walked_dirs.add(normalize_path(directory))
            for entry in listing:
                entries += 1
                if entries > max_entries:
                    stopped = "bound"
                    break
                try:
                    is_file = entry.is_file(follow_symlinks=False)
                    is_dir = not is_file and entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_file and is_library_media_path(entry.name):
                    supported += 1
                    key = normalize_path(Path(entry.path))
                    known = inventory.pop(key, None)
                    if known is None:
                        missing.add(entry.path)
                    elif known[0] == "unavailable":
                        marked_unavailable.add(entry.path)
                elif (
                    is_dir
                    and root.recursive
                    and is_library_directory_name(entry.name, include_hidden=include_hidden_folders)
                ):
                    pending.append(Path(entry.path))
            if stopped is not None:
                break
            if progress is not None and len(walked_dirs) % 200 == 0:
                progress(
                    supported,
                    0,
                    f"{len(walked_dirs):,} folders, {supported:,} supported files, "
                    f"{missing.count:,} missing from the Library",
                )
    complete = stopped is None
    gone = _Tally()
    hidden = 0
    not_checked = 0
    # A root that is not there (a NAS offline) proves nothing about its rows.
    blocked = [*unreadable, *unavailable]
    for _key, (status, path) in inventory.items():
        if status == "unavailable" or not _supported_name(path):
            continue
        if _hidden_between(path, audited, include_hidden_folders=include_hidden_folders):
            hidden += 1
            continue
        parent = normalize_path(Path(path).parent)
        if parent in walked_dirs or (complete and not _below_unreadable(parent, blocked)):
            gone.add(path)
        else:
            not_checked += 1
    to_scan_folders = sorted(
        {
            *missing.folder_names.values(),
            *marked_unavailable.folder_names.values(),
            *gone.folder_names.values(),
        },
        key=str.casefold,
    )
    suggestion = _suggestion(to_scan_folders, audited)
    elapsed = round(carried_seconds + time.monotonic() - started, 3)
    total_missing = missing.count + marked_unavailable.count
    return {
        "read_only": True,
        "status": "completed" if complete else stopped,
        "complete": complete,
        # 0.8.62: where a paused walk continues (``resume``), and whether this one continued.
        "walk": walk,
        "continued": continued is not None,
        "roots": [{"path": str(root.path), "recursive": root.recursive} for root in audited],
        "unavailable_roots": unavailable,
        "folders_walked": len(walked_dirs),
        "entries_listed": min(entries, max_entries),
        "max_entries": max_entries,
        "supported_files": supported,
        "missing_count": total_missing,
        "missing": missing.document(sample_limit=sample_limit, folder_limit=folder_limit),
        "marked_unavailable": marked_unavailable.document(
            sample_limit=sample_limit, folder_limit=folder_limit
        ),
        "gone": {
            **gone.document(sample_limit=sample_limit, folder_limit=folder_limit),
            "hidden_or_staging": hidden,
            "not_checked": not_checked,
            "note": (
                "Library rows still marked available whose files are not in their folder's "
                "listing (no per-file probe); a scan of the folder marks them unavailable. Rows "
                "under hidden or staging names are retired by the next scan of their root; "
                "rows under a folder the walk could not list (or after a stop) are not checked."
            ),
        },
        "unreadable_folders": {"count": len(unreadable), "samples": unreadable[:sample_limit]},
        "scan_folders": to_scan_folders[:MAX_FOLDER_LIMIT],
        "scan_folders_truncated": len(to_scan_folders) > MAX_FOLDER_LIMIT,
        "next_steps": suggestion,
        "summary": _audit_summary(
            complete=complete,
            stopped=stopped,
            supported=supported,
            missing=missing,
            marked=marked_unavailable,
            gone=gone,
            folders=len(to_scan_folders),
        ),
        "elapsed_seconds": elapsed,
    }


def _resumable(
    resume: Mapping[str, Any] | None, roots: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """``resume`` when it is a paused walk of exactly these roots (None: start over)."""

    if not isinstance(resume, Mapping) or resume.get("version") != WALK_VERSION:
        return None
    if list(resume.get("roots") or []) != list(roots):
        return None
    index = resume.get("root_index")
    if not isinstance(index, int) or not 0 <= index < len(roots):
        return None
    return resume


def _supported_name(path: str) -> bool:
    return is_library_media_path(path)


def _hidden_between(
    path: str, roots: Sequence[ScanRoot], *, include_hidden_folders: bool = False
) -> bool:
    """The file, or a folder between it and the audited root holding it, has a hidden name."""

    candidate = Path(path)
    if is_hidden_or_staging_name(candidate.name):
        return True
    key = normalize_path(candidate.parent)
    for root in roots:
        root_key = normalize_path(root.path)
        if not _inside(key, root_key):
            continue
        relative = os.path.relpath(key, root_key)
        if relative == ".":
            return False
        return any(
            not is_library_directory_name(part, include_hidden=include_hidden_folders)
            for part in Path(relative).parts
        )
    return False


def _below_unreadable(folder_key: str, unreadable: Sequence[str]) -> bool:
    return any(_inside(folder_key, normalize_path(Path(item))) for item in unreadable)


def _inventory_under(
    session: Session, root_keys: Mapping[str, ScanRoot]
) -> dict[str, tuple[str, str]]:
    """Library rows under the audited roots: normalized path -> (status, path)."""

    found: dict[str, tuple[str, str]] = {}
    rows = session.execute(
        select(
            InventoryRecordModel.normalized_path,
            InventoryRecordModel.status,
            InventoryRecordModel.path,
        ).execution_options(yield_per=5_000)
    )
    for normalized, status, path in rows:
        if _under(str(normalized), root_keys):
            found[str(normalized)] = (str(status), str(path))
    return found


def _under(key: str, root_keys: Mapping[str, ScanRoot]) -> bool:
    parent = os.path.dirname(key)
    root = root_keys.get(parent)
    if root is not None:
        return True
    current = parent
    while True:
        above = os.path.dirname(current)
        if above == current:
            return False
        current = above
        root = root_keys.get(current)
        if root is not None and root.recursive:
            return True


def _suggestion(folders: Sequence[str], roots: Sequence[ScanRoot]) -> list[dict[str, Any]]:
    if not folders:
        return []
    if len(folders) <= MAX_SUGGESTED_FOLDERS:
        return [
            {
                "operation": "library.scan",
                "arguments": {"roots": list(folders), "recursive": False},
                "note": (
                    "Scans exactly the folders holding missing files or gone rows (each scanned "
                    "folder is saved as a scan root, as in an ordinary Library scan)."
                ),
            }
        ]
    return [
        {
            **call,
            "note": (
                f"{len(folders):,} folders hold missing files or gone rows: a scan of the whole "
                "library roots finds them all."
            ),
        }
        for call in _scan_calls(roots)
    ]


def _audit_summary(
    *,
    complete: bool,
    stopped: str | None,
    supported: int,
    missing: _Tally,
    marked: _Tally,
    gone: _Tally,
    folders: int,
) -> str:
    if complete:
        head = f"{supported:,} supported files walked"
    elif stopped == "paused":
        # 0.8.62: the counts so far; Continue lists the folders left.
        head = f"Paused after {supported:,} supported files (Continue checks the folders left)"
    else:
        reason = "cancelled" if stopped == "cancelled" else "the walk bound reached"
        head = f"Stopped ({reason}) after {supported:,} supported files"
    parts = [
        f"{missing.count:,} never in the Library",
        f"{marked.count:,} in the Library but marked unavailable",
        f"{gone.count:,} Library rows whose files are gone",
    ]
    extensions = ", ".join(
        f"{count:,} {suffix}" for suffix, count in missing.extensions.most_common(5)
    )
    text = f"{head}: {'; '.join(parts)}."
    if extensions:
        text += f" Missing by extension: {extensions}."
    if folders:
        text += f" {folders:,} folder(s) to scan."
    return text


__all__ = [
    "DISCOVERY_RULES_VERSION",
    "MAX_AUDIT_ENTRIES",
    "RescanPolicy",
    "RootCoverage",
    "ScanRules",
    "audit_library_coverage",
    "canonical_roots",
    "current_scan_rules",
    "record_completed_scan",
    "rescan_status",
    "walk_remaining",
]
