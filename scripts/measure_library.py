"""Read-only timings of the Library and Duplicates reads (0.8.10).

Times, on an inventory database opened strictly read-only, the reads the refreshed Library and
Duplicates workspaces make, with the same repository and audit code the window runs:

* the Library header's pipeline counts (scanned, fingerprinted, identified, ready to identify:
  ``pipeline_summary`` and the two counts of ``_refresh_summary``);
* the first inventory page (the count and the first 500 rows the table model reads) under no
  filter, under each State choice and each Format choice;
* one text search;
* the sorts by Year, Length and Format;
* the Duplicates page's group read (``library.duplicates.audit`` of copies, the first 200
  look-alike groups, as the page reads it) and one group's copy details (the database part of
  the removal plan the comparison previews: its rows, ranking and whole-album decision);
* the rail's Duplicates count (now the page's group count, nothing extra) and, for comparison,
  the fingerprint look-alike count Home reads (``DuplicateAnalysisService.count_groups``).

Strictly read-only: the database opens as ``file:<path>?mode=ro&immutable=1`` with ``PRAGMA
query_only=ON``; no ``AutomationService``, no migration, no write. The process refuses (an
``OSError``) every file access off drive C: other than the database itself, every program start
(fpcalc or ffprobe would read media files themselves) and every network connection, so the music
library, network shares and Plex are never read; the reads that would touch a media file (the
integrity check of a kept copy never audited, the audio hash or measured fingerprint of a proof, a
cover) are counted and reported, not timed, so the Duplicates timings are a lower bound. Nothing
but numbers is printed: no title, artist or path.

The Albums view (``--only albums``): the album index the view reads once per refresh
(``album_index.read_album_index``: one read of the Library's tracks, grouped in memory), its
journals' and cover facts' part (``read_album_facts``: Check cover through
``marked_cover_commits``, the pending cover retries, Approved, the cover facts' summary), the
first grid (the read, classifying every album and selecting Needs attention, as the view does
before it paints) and, in memory, each chip switch (one filter's albums and every filter's count)
and each sort, both directions. Counts only.

0.8.12 (the Duplicates comparison at production size): ``--phases`` times the duplicates group
read's parts run by run (``PHASE_TARGETS``; calls, wall time summed over the lanes, thread CPU
time; parts the measured code lacks are skipped, so one script times the code before and after a
change) and ``--outcome-pages 0,200,400`` hashes those pages' outcomes (``page_outcome``: counts
and hashes only).

The cover facts (part AF; ``--only cover_facts``): the Albums view's cover facts reads. On a
database with the ``cover_facts`` table (migration 0083) it times ``cover_facts_coverage``,
``summarize_album_covers`` over every Library album and the read's selection; on an older copy
(no table yet) it times the parts that do not need it: the Library's identities the selection
reads, the album grouping of ``library.cover_facts.summary`` and the scope count, and counts the
tracks with an embedded picture (what a read would store as ``picture``). Numbers only.

Usage: ``uv run python scripts/measure_library.py <inventory.sqlite3> [--repeat 3]
[--search love] [--json timings.json] [--only duplicates] [--only albums] [--phases]
[--outcome-pages 0,200]``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import statistics
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path, PureWindowsPath
from typing import Any, Final, cast

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

# Performance targets, in seconds.
TARGET_HEADER: Final = 1.0
TARGET_PAGE: Final = 1.0
TARGET_SEARCH_SORT: Final = 1.5
TARGET_DUPLICATES: Final = 2.0
# The Albums view's brief: the first grid in 1.5 s warm, a chip switch in 100 ms.
TARGET_ALBUMS_GRID: Final = 1.5
TARGET_ALBUMS_CHIP: Final = 0.1
TARGET_ALBUMS_FACTS: Final = 2.0
PAGE_SIZE: Final = 500
DUPLICATES_PAGE: Final = 200
_SETTINGS_KEY: Final = "user-settings-v1"
TARGET_COVER_SUMMARY: Final = 1.0
# The parts of the measurement (``--only``): the Library's reads, the Duplicates reads, the
# Albums view's reads and the cover facts reads (0.8.14).
SECTIONS: Final = frozenset({"library", "duplicates", "albums", "cover_facts"})


# -- the guard: no file off drive C: but the database, no network -----------------------------


@dataclass
class Guard:
    database: str
    refused: Counter[str] = field(default_factory=Counter)

    def forbidden(self, target: object) -> bool:
        if isinstance(target, int):
            return False
        if isinstance(target, bytes):
            target = target.decode("utf-8", "replace")
        if not isinstance(target, (str, os.PathLike)):
            return False
        value = os.fspath(target)
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        normalized = value.replace("/", "\\")
        if normalized.casefold() == self.database.casefold():
            return False
        if normalized.startswith("\\\\"):
            # UNC paths and \\?\ device paths: only \\?\C:\ is local.
            return not normalized.upper().startswith("\\\\?\\C:")
        drive = PureWindowsPath(normalized).drive.upper()
        return bool(drive) and drive != "C:"

    def check(self, kind: str, target: object) -> None:
        if self.forbidden(target):
            self.refused[kind] += 1
            raise PermissionError(f"measure_library reads no file off drive C: ({kind})")


def install_guard(database: str) -> Guard:
    """Refuse file access off drive C: (but the database) and every network connection."""

    guard = Guard(database)

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "open" and args:
            guard.check("open", args[0])
        elif event in {"os.listdir", "os.scandir"} and args:
            guard.check(event, args[0])
        elif event in {
            "socket.connect",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.sendto",
        }:
            guard.refused["network"] += 1
            raise PermissionError("measure_library makes no network connection")
        elif event in {
            "subprocess.Popen",
            "os.system",
            "os.startfile",
            "os.spawn",
            "os.posix_spawn",
            "os.exec",
            "_winapi.CreateProcess",
        }:
            # A program (fpcalc measuring a fingerprint, ffprobe) would read media files itself,
            # out of this guard's reach: none is started.
            guard.refused["program"] += 1
            raise PermissionError("measure_library starts no program")

    sys.addaudithook(hook)

    def guarded(name: str, function: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any, *args: Any, **kwargs: Any) -> Any:
            guard.check(name, path)
            return function(path, *args, **kwargs)

        return call

    for name in ("stat", "lstat"):
        setattr(os, name, guarded(f"os.{name}", getattr(os, name)))
    for name in ("exists", "isfile", "isdir", "islink", "getsize", "getmtime", "realpath"):
        setattr(ntpath, name, guarded(f"os.path.{name}", getattr(ntpath, name)))
    return guard


# -- the read-only database ---------------------------------------------------------------------


def read_only_factory(database: str, *, shims: Sequence[str] = ()) -> sessionmaker[Session]:
    """Sessions on the database opened read-only (``mode=ro&immutable=1``, ``query_only``).

    ``shims`` (0.8.15, ``scripts/measure_albums.py``): statements run on each new connection
    before ``query_only``, to give an older copy an empty TEMP stand-in for a table the measured
    code reads (TEMP objects live in the connection's memory with ``temp_store = MEMORY``; the
    database file opens immutable and is never written)."""

    from beatneat.db import sqlite_library
    from beatneat.db.engine import register_sqlite_validation_functions

    # The bundled SQLite library, as the application uses by default; no choice file is read.
    sqlite_library.activate(None)
    module = sqlite_library.dbapi()
    # abspath neither stats the file nor resolves a mapped drive, and works on POSIX (CI) too;
    # PureWindowsPath(...).as_uri() refuses a POSIX path.
    uri = Path(os.path.abspath(database)).as_uri() + "?mode=ro&immutable=1"

    def connect() -> Any:
        connection = module.connect(uri, uri=True, check_same_thread=False)
        register_sqlite_validation_functions(connection)
        for statement in shims:
            connection.execute(statement)
        if shims:
            # The stand-ins' rows are the TEMP database's (the pool's reset would roll them back).
            connection.commit()
        connection.execute("PRAGMA query_only=ON")
        return connection

    # The pool a file database gets in the application (a creator on "sqlite://" would get the
    # in-memory database's one-connection-per-thread pool, which the audit's parallel lanes
    # crash: an access violation).
    engine = create_engine("sqlite://", creator=connect, poolclass=QueuePool)
    return sessionmaker(engine, expire_on_commit=False)


def saved_settings(factory: sessionmaker[Session]) -> Any:
    from beatneat.config import UserSettings

    with factory() as session:
        row = session.execute(
            text("SELECT value FROM app_settings WHERE key = :key"), {"key": _SETTINGS_KEY}
        ).first()
    if row is None:
        return UserSettings()
    document = json.loads(row[0])
    known = {key: value for key, value in document.items() if key in UserSettings.model_fields}
    return UserSettings.model_validate(known)


class ReadOnlyService:
    """What the duplicate-copies audit reads of the automation service: the database and the
    saved settings."""

    def __init__(self, factory: sessionmaker[Session], settings: Any) -> None:
        self.session_factory = factory
        self._saved = settings

    def _settings(self) -> Any:
        return self._saved


# -- timing -------------------------------------------------------------------------------------


@dataclass
class Timing:
    label: str
    target: float
    seconds: list[float] = field(default_factory=list)
    detail: str = ""

    @property
    def first(self) -> float:
        return self.seconds[0]

    @property
    def warm(self) -> float:
        rest = self.seconds[1:] or self.seconds
        return statistics.median(rest)

    @property
    def verdict(self) -> str:
        return "ok" if self.warm <= self.target else "OVER"

    def document(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "target_seconds": self.target,
            "first_seconds": round(self.first, 4),
            "warm_median_seconds": round(self.warm, 4),
            "runs": [round(value, 4) for value in self.seconds],
            "detail": self.detail,
            "verdict": self.verdict,
        }


def timed(label: str, target: float, repeat: int, work: Callable[[], str]) -> Timing:
    timing = Timing(label, target)
    for _run in range(repeat):
        started = time.perf_counter()
        timing.detail = work()
        timing.seconds.append(time.perf_counter() - started)
    print(
        f"{label}: {', '.join(f'{value:.3f}' for value in timing.seconds)} s",
        file=sys.stderr,
        flush=True,
    )
    return timing


@dataclass
class Phase:
    """One part of the duplicates audit: its calls, the wall time summed over the parallel lanes
    and the CPU time of the threads that ran it (0.8.12)."""

    calls: int = 0
    wall: float = 0.0
    cpu: float = 0.0

    def document(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "wall_seconds": round(self.wall, 3),
            "cpu_seconds": round(self.cpu, 3),
        }


_DCO: Final = "beatneat.automation.duplicate_copy_operations"
_DC: Final = "beatneat.application.duplicate_copies"
# The parts of the duplicates audit the phase breakdown times (0.8.12, ``--phases``): (label,
# module, attribute, owner class or None). Names the measured code does not have (an older
# version) are skipped, so the same script times the code before and after a change. Parts nest:
# the compares hold the fingerprint, integrity, tag and profile parts, and the tag statuses the
# journal reads.
PHASE_TARGETS: Final = (
    ("load: rows", _DCO, "load_rows", None),
    ("load: clusters", _DCO, "candidate_clusters", None),
    ("load: album index", "beatneat.application.duplicate_albums", "from_rows", "AlbumIndex"),
    ("load: folder index", _DC, "from_rows", "FolderIndex"),
    ("journal: whole", _DC, "load_write_journal", None),
    ("journal: index", _DC, "journal_index", None),
    ("journal: narrowed reads", _DC, "extend_write_journal", None),
    ("compare: page and context", _DCO, "run_audit", None),
    ("context: selection", _DCO, "album_context", None),
    ("album rules", _DCO, "apply_album_rules", None),
    ("tags: statuses", _DC, "statuses", "TagHistory"),
    ("tags: carry values", _DC, "written_values", "TagHistory"),
    ("tags: release types", _DC, "release_types", "TagHistory"),
    ("fingerprints: stored, one", _DC, "stored_fingerprint", "FileReader"),
    ("fingerprints: stored, batch", _DC, "stored_fingerprints", "FileReader"),
    ("fingerprints: decode", _DC, "decompress_fingerprint", None),
    ("fingerprints: decode", _DC, "decompress_packed", None),
    ("fingerprints: compare", _DC, "fingerprint_bit_error_rate", None),
    ("fingerprints: compare", _DC, "packed_bit_error_rate", None),
    ("fingerprints: measured (fpcalc)", _DC, "measured_fingerprint", "FileReader"),
    ("fingerprints: fpcalc lookups", "shutil", "which", None),
    ("integrity: in-memory checks", _DC, "structural_integrity", "FileReader"),
    ("integrity: in-memory checks", _DC, "integrity_check", "FileReader"),
    ("profiles", "beatneat.application.audio_quality", "prefetch", "QualityProfiles"),
    ("profiles", "beatneat.application.audio_quality", "profile", "QualityProfiles"),
    ("folder fit", _DC, "fit", "FolderIndex"),
    ("documents", _DC, "document", "GroupItem"),
)


@contextmanager
def phase_timers() -> Iterator[dict[str, Phase]]:
    """Time the duplicates audit's parts (``PHASE_TARGETS``) while the block runs."""

    import importlib

    phases: dict[str, Phase] = {}
    lock = threading.Lock()
    restore: list[tuple[Any, str, Any]] = []
    for label, module_name, attribute, owner_name in PHASE_TARGETS:
        module = importlib.import_module(module_name)
        owner: Any = module if owner_name is None else getattr(module, owner_name, None)
        if owner is None:
            continue
        raw = (
            owner.__dict__.get(attribute)
            if isinstance(owner, type)
            else getattr(owner, attribute, None)
        )
        if raw is None:
            continue
        phase = phases.setdefault(label, Phase())
        target = raw.__func__ if isinstance(raw, classmethod) else raw

        def timed_call(
            *args: Any, _target: Any = target, _phase: Phase = phase, **kwargs: Any
        ) -> Any:
            wall, cpu = time.perf_counter(), time.thread_time()
            try:
                return _target(*args, **kwargs)
            finally:
                with lock:
                    _phase.calls += 1
                    _phase.wall += time.perf_counter() - wall
                    _phase.cpu += time.thread_time() - cpu

        replacement: Any = classmethod(timed_call) if isinstance(raw, classmethod) else timed_call
        restore.append((owner, attribute, raw))
        setattr(owner, attribute, replacement)
    try:
        yield phases
    finally:
        for owner, attribute, raw in reversed(restore):
            setattr(owner, attribute, raw)


# -- the outcome of a page, as hashes (0.8.12) ---------------------------------------------------

# Member fields this work added (how fresh an integrity verdict is); left out so pages hash as
# they did before them.
_NEW_MEMBER_FIELDS: Final = ("integrity_checked",)


def _short_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def page_outcome(result: Mapping[str, Any]) -> dict[str, Any]:
    """One audit page's outcome as counts and hashes only (no name, path or tag): the groups,
    their copies, the kept copies, ``kept_by``, the removal candidates, the refusals and the
    reasons, sorted (``decisions``); every item's whole document (``items``); the summary."""

    items = []
    for item in result.get("items") or []:
        stripped = dict(item)
        stripped["members"] = [
            {key: value for key, value in member.items() if key not in _NEW_MEMBER_FIELDS}
            for member in item.get("members") or []
        ]
        items.append(stripped)
    decisions = sorted(
        (
            {
                "group_id": item.get("group_id"),
                "status": item.get("status"),
                "copies": sorted(member["path"] for member in item.get("members") or []),
                "kept_path": item.get("kept_path"),
                "kept_paths": sorted(item.get("kept_paths") or []),
                "kept_by": item.get("kept_by"),
                "remove_paths": sorted(item.get("remove_paths") or []),
                "album_scope_paths": sorted(item.get("album_scope_paths") or []),
                "removable": item.get("removable"),
                "not_removable": sorted(item.get("not_removable") or []),
                "reasons": sorted(
                    json.dumps(reason, sort_keys=True) for reason in item.get("reasons") or []
                ),
                "album_rule": item.get("album_rule"),
                "carry": item.get("carry"),
            }
            for item in items
        ),
        key=lambda entry: str(entry["group_id"]),
    )
    statuses = Counter(str(item.get("status")) for item in items)
    return {
        "groups": len(items),
        "removable": sum(1 for item in items if item.get("removable")),
        "copies": sum(len(item.get("members") or []) for item in items),
        "statuses": dict(sorted(statuses.items())),
        "decisions_sha": _short_hash(decisions),
        "items_sha": _short_hash(items),
        "summary_sha": _short_hash(result.get("summary")),
    }


@contextmanager
def counting_media_reads() -> Iterator[Counter[str]]:
    """Count the kept-copy integrity checks the audit would read from disk (the guard refuses
    them; they are not timed)."""

    from beatneat.application.duplicate_copies import DuplicateCopiesAuditor

    counts: Counter[str] = Counter()
    original = DuplicateCopiesAuditor._measure

    def measure(self: Any, member: Any) -> Any:
        counts["integrity_checks"] += 1
        try:
            return original(self, member)
        except OSError:
            counts["integrity_checks_refused"] += 1
            return None

    DuplicateCopiesAuditor._measure = measure  # type: ignore[method-assign]
    try:
        yield counts
    finally:
        DuplicateCopiesAuditor._measure = original  # type: ignore[method-assign]


# -- the measurements ---------------------------------------------------------------------------


def measure(
    database: str,
    *,
    repeat: int,
    search: str,
    sections: frozenset[str] = SECTIONS,
    phases: bool = False,
    outcome_pages: Sequence[int] = (),
) -> tuple[list[Timing], dict[str, Any]]:
    from beatneat.application.duplicate_albums import AlbumIndex, apply_album_rules
    from beatneat.application.duplicate_copies import (
        AuditSettings,
        DuplicateCopiesAuditor,
        TagHistory,
        candidate_clusters,
        load_rows,
        run_audit,
    )
    from beatneat.application.duplicate_service import DuplicateAnalysisService
    from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
    from beatneat.db.repositories import InventoryRepository, RootRepository
    from beatneat.domain import duplicate_albums as albums
    from beatneat.domain.library import InventoryFilter
    from beatneat.domain.scope import ScanRoot
    from beatneat.ui.library_workspace import FORMAT_FILTERS, STATE_FILTERS

    factory = read_only_factory(database)
    user_settings = saved_settings(factory)
    with factory() as session:
        roots = tuple(
            ScanRoot(record.path, record.recursive)
            for record in RootRepository(session).list_roots()
        )
        total_records = int(
            session.execute(text("SELECT count(*) FROM inventory_records")).one()[0]
        )
    # The window's scope: the library folders, current files only (``_apply_inventory_filters``).
    scope = InventoryFilter(
        scope_roots=roots, scope_required=bool(roots), include_unavailable=False
    )
    timings: list[Timing] = []

    def header() -> str:
        # As ``MainWindow._refresh_summary`` reads them: one scan (``pipeline_counts``, 0.8.10
        # part L) where the code has it, else the summary and two counts (v0.8.7).
        with factory() as session:
            inventory = InventoryRepository(session)
            if hasattr(inventory, "pipeline_counts"):
                counts = inventory.pipeline_counts(inventory_filter=scope)
                summary = counts.summary
                ready, identified = counts.ready_to_identify, counts.identified
            else:
                summary = inventory.pipeline_summary(inventory_filter=scope)
                ready = inventory.count(
                    inventory_filter=replace(scope, pipeline="ready_to_identify")
                )
                identified = inventory.count(inventory_filter=replace(scope, pipeline="identified"))
            RootRepository(session).list_roots()
        return (
            f"{summary.total:,} scanned, {summary.fingerprint_ready:,} fingerprinted, "
            f"{identified:,} identified, {ready:,} ready to identify"
        )

    def header_part(name: str) -> Callable[[], str]:
        def work() -> str:
            with factory() as session:
                inventory = InventoryRepository(session)
                if name == "pipeline_summary":
                    return f"{inventory.pipeline_summary(inventory_filter=scope).total:,} files"
                count = inventory.count(inventory_filter=replace(scope, pipeline=cast(Any, name)))
                return f"{count:,} files"

        return work

    if "library" in sections:
        timings.append(timed("header: all counts", TARGET_HEADER, repeat, header))
        for name in ("pipeline_summary", "ready_to_identify", "identified"):
            timings.append(timed(f"header: {name}", TARGET_HEADER, repeat, header_part(name)))

        def page(inventory_filter: InventoryFilter, sort: int = 0, descending: bool = False) -> str:
            # As the Library table's model reads its first page: the count and the page in
            # one scan (``count_and_page``, 0.8.10) where the code has it, else the count
            # and ``list_page`` (v0.8.7).
            with factory() as session:
                inventory = InventoryRepository(session)
                if hasattr(inventory, "count_and_page"):
                    total, rows = inventory.count_and_page(
                        limit=PAGE_SIZE,
                        sort_column=sort,
                        descending=descending,
                        inventory_filter=inventory_filter,
                    )
                else:
                    total = inventory.count(inventory_filter=inventory_filter)
                    rows = inventory.list_page(
                        limit=PAGE_SIZE,
                        offset=0,
                        sort_column=sort,
                        descending=descending,
                        inventory_filter=inventory_filter,
                    )
            return f"{len(rows):,} of {total:,} rows"

        for label, value in STATE_FILTERS:
            state_filter = replace(scope, pipeline=cast(Any, value))
            timings.append(
                timed(f"page: State {label}", TARGET_PAGE, repeat, partial(page, state_filter))
            )
        for label, extensions in FORMAT_FILTERS[1:]:
            format_filter = replace(scope, formats=extensions)
            timings.append(
                timed(f"page: Format {label}", TARGET_PAGE, repeat, partial(page, format_filter))
            )
        search_filter = replace(scope, text=search)
        timings.append(
            timed("search: one word", TARGET_SEARCH_SORT, repeat, lambda: page(search_filter))
        )
        for label, sort in (("Title", 1), ("Year", 15), ("Length", 16), ("Format", 17)):
            for descending in (False, True):
                order = "descending" if descending else "ascending"
                timings.append(
                    timed(
                        f"sort: {label} {order}",
                        TARGET_SEARCH_SORT,
                        repeat,
                        partial(page, scope, sort, descending),
                    )
                )

    media: Counter[str] = Counter()
    phase_runs: list[dict[str, Any]] = []
    outcomes: list[dict[str, Any]] = []
    if "albums" in sections:
        albums_facts(factory, user_settings, repeat, timings, facts_out := {})
    else:
        facts_out = {}

    if "duplicates" in sections:
        # The Duplicates page: the audit of copies the page shows, then one group's details.
        service = ReadOnlyService(factory, user_settings)
        operations = DuplicateCopyOperations(cast(Any, service))
        audit_result: dict[str, Any] = {}
        with counting_media_reads() as media:

            def audit() -> str:
                audit_result.clear()
                if phases:
                    # 0.8.12: the audit's parts, run by run (``--phases``).
                    started = time.perf_counter()
                    with phase_timers() as found:
                        audit_result.update(
                            operations.audit(statuses=["copies"], limit=DUPLICATES_PAGE, offset=0)
                        )
                    phase_runs.append(
                        {
                            "seconds": round(time.perf_counter() - started, 3),
                            "phases": {label: phase.document() for label, phase in found.items()},
                        }
                    )
                else:
                    audit_result.update(
                        operations.audit(statuses=["copies"], limit=DUPLICATES_PAGE, offset=0)
                    )
                items = audit_result.get("items") or []
                removable = sum(1 for item in items if item.get("removable"))
                performance = audit_result.get("performance") or {}
                context = (audit_result.get("album_rules") or {}).get("context_clusters", 0)
                return (
                    f"{len(items):,} groups ({removable:,} removable) from "
                    f"{audit_result.get('scanned', 0):,} of "
                    f"{audit_result.get('clusters_total', 0):,} look-alike groups, "
                    f"{context:,} whole-album context groups; load "
                    f"{performance.get('load_seconds', 0):.1f} s"
                )

            # As Duplicates does: the journal index is read while the copies are compared, so
            # the first group's plan finds it (where the code has it, 0.8.10).
            from beatneat.automation import duplicate_copy_operations

            warm_reads = getattr(duplicate_copy_operations, "warm_plan_reads", None)
            warm = None
            if warm_reads is not None:
                warm = threading.Thread(target=warm_reads, args=(factory,), daemon=True)
                warm.start()
            timings.append(timed("duplicates: group read", TARGET_DUPLICATES, repeat, audit))
            if warm is not None:
                warm.join()
            settings = AuditSettings.from_user_settings(user_settings)
            items = [item for item in audit_result.get("items") or [] if item.get("removable")]
            groups = [[Path(str(member["path"])) for member in item["members"]] for item in items]

            def history() -> Any:
                # As ``library.duplicates.remove.preview`` plans: the journal read only for the
                # plan's paths where the code can (0.8.10), else the whole journal (v0.8.7).
                try:
                    return TagHistory(factory, narrow=True)
                except TypeError:
                    return TagHistory(factory)

            def details(group_paths: list[Path]) -> str:
                rows = load_rows(factory, paths=group_paths)
                clusters = candidate_clusters(rows, tolerance=settings.tolerance)
                auditor = DuplicateCopiesAuditor(factory, settings, history=history())
                found = run_audit(auditor, clusters).items
                copies = [item for item in found if item.status == "copies"]
                if settings.keep_whole_albums:
                    index = AlbumIndex.for_rows(
                        factory, rows, min_tracks=settings.whole_album_min_tracks
                    )
                    named = {albums.path_key(str(path)) for path in group_paths}

                    def complete(unit: str) -> bool:
                        return all(
                            albums.path_key(path) in named for path in index.units[unit].paths
                        )

                    apply_album_rules(auditor, copies, index, complete=complete)
                return f"{len(group_paths)} copies, {len(copies)} group(s)"

            if groups:
                # The first plan of the process (it reads the journal index), then the same group
                # again and the next groups (the index is kept until the journal changes).
                timings.append(
                    timed(
                        "duplicates: one group's details",
                        TARGET_DUPLICATES,
                        repeat,
                        partial(details, groups[0]),
                    )
                )
                for number, group_paths in enumerate(groups[1:4], start=2):
                    timings.append(
                        timed(
                            f"duplicates: group {number}'s details",
                            TARGET_DUPLICATES,
                            1,
                            partial(details, group_paths),
                        )
                    )

            for offset in outcome_pages:
                # 0.8.12: each named page's outcome as hashes and counts (``--outcome-pages``).
                started = time.perf_counter()
                page = operations.audit(
                    statuses=["copies"], limit=DUPLICATES_PAGE, offset=max(0, offset)
                )
                outcomes.append(
                    {
                        "offset": offset,
                        "seconds": round(time.perf_counter() - started, 3),
                        **page_outcome(page),
                    }
                )
                print(f"outcome of page at {offset:,}: {outcomes[-1]}", file=sys.stderr, flush=True)

        def look_alikes() -> str:
            return f"{DuplicateAnalysisService(factory).count_groups():,} groups"

        timings.append(
            timed(
                "rail: Duplicates count (before: Home's look-alike count)",
                TARGET_HEADER,
                repeat,
                look_alikes,
            )
        )
        timings.append(
            Timing(
                "rail: Duplicates count (now: the page's group count)",
                TARGET_HEADER,
                [0.0] * repeat,
                f"{len(audit_result.get('items') or []):,} groups, no read of its own",
            )
        )
    facts = {
        **facts_out,
        "inventory_records": total_records,
        "library_folders": len(roots),
        "media_reads_not_timed": dict(media),
    }
    if "cover_facts" in sections:
        facts["cover_facts"] = measure_cover_facts(factory, timings, repeat=repeat)
    if phase_runs:
        facts["duplicates_phases"] = phase_runs
    if outcomes:
        facts["duplicates_outcomes"] = outcomes
    return timings, facts


def albums_facts(
    factory: sessionmaker[Session],
    user_settings: Any,
    repeat: int,
    timings: list[Timing],
    facts: dict[str, Any],
) -> None:
    """The Albums view's reads and in-memory steps (``--only albums``); counts only."""

    from beatneat.application import album_index

    rules = album_index.AlbumRules.from_settings(user_settings)
    held: dict[str, Any] = {}

    def index_read() -> str:
        index = album_index.read_album_index(factory)
        held["index"] = index
        one_track = sum(1 for entry in index.albums if entry.tracks == 1)
        return (
            f"{len(index.albums):,} albums from {index.tracks:,} tracks ({one_track:,} of one "
            f"track); {index.tracks_without_album:,} tracks without an album"
        )

    timings.append(timed("albums: index read", TARGET_ALBUMS_GRID, repeat, index_read))

    def journal_read() -> str:
        result = album_index.read_album_facts(factory, held["index"])
        held["facts"] = result
        stand_in = sum(1 for check in result.check.values() if check.stand_in)
        waiting = sum(1 for check in result.check.values() if check.waiting)
        return (
            f"{len(result.check):,} albums Check cover ({stand_in:,} stand-in, {waiting:,} "
            f"waiting); {len(result.approved):,} Approved; cover facts for "
            f"{result.coverage.tracks_with_facts:,} tracks"
        )

    timings.append(
        timed("albums: journals and cover facts", TARGET_ALBUMS_FACTS, repeat, journal_read)
    )

    def first_grid() -> str:
        index = album_index.read_album_index(factory)
        selection = album_index.AlbumSelection(index, album_index.EMPTY_FACTS, rules)
        shown = selection.select(album_filter="needs_attention")
        selection.counts()
        return (
            f"{len(shown):,} albums need attention (before the journals) of {len(index.albums):,}"
        )

    timings.append(timed("albums: first grid", TARGET_ALBUMS_GRID, repeat, first_grid))

    def classify() -> str:
        selection = album_index.AlbumSelection(held["index"], held["facts"], rules)
        held["selection"] = selection
        return f"{len(selection.states):,} albums classified"

    timings.append(timed("albums: classify (in memory)", TARGET_ALBUMS_CHIP, repeat, classify))
    selection = held["selection"]
    counts = selection.counts()
    facts["albums"] = {
        "albums": len(held["index"].albums),
        "tracks": held["index"].tracks,
        "tracks_without_album": held["index"].tracks_without_album,
        "counts": counts,
        "badges": dict(
            Counter(state.badge or "none" for state in selection.states.values()).most_common()
        ),
        "live_shows": sum(1 for state in selection.states.values() if state.live_show),
        "index_seconds_reported": round(held["index"].seconds, 3),
        "facts_seconds_reported": round(held["facts"].seconds, 3),
    }

    for album_filter in album_index.FILTERS:

        def chip(chosen: str = album_filter) -> str:
            shown = selection.select(album_filter=chosen)
            selection.counts()
            return f"{len(shown):,} albums"

        timings.append(
            timed(f"albums: chip {album_filter} (in memory)", TARGET_ALBUMS_CHIP, repeat, chip)
        )
    for sort in album_index.SORTS:
        for descending in (False, True):
            fresh = album_index.AlbumSelection(held["index"], held["facts"], rules)

            def ordered(chosen: str = sort, flag: bool = descending, target: Any = fresh) -> str:
                return f"{len(target.select(sort=chosen, descending=flag)):,} albums"

            direction = "descending" if descending else "ascending"
            timings.append(
                timed(
                    f"albums: sort {sort} {direction} (in memory, first and kept)",
                    TARGET_ALBUMS_CHIP,
                    repeat,
                    ordered,
                )
            )


def measure_cover_facts(
    factory: sessionmaker[Session], timings: list[Timing], *, repeat: int
) -> dict[str, Any]:
    """The cover facts reads (part AF; see the module): numbers only."""

    from sqlalchemy import and_, func, literal, select

    from beatneat.application.cover_facts import library_scope
    from beatneat.automation.cover_facts_runs import library_albums
    from beatneat.db.models import InventoryRecordModel

    record = InventoryRecordModel
    with factory() as session:
        has_table = (
            session.execute(
                text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cover_facts'")
            ).first()
            is not None
        )
    counts: dict[str, Any] = {"cover_facts_table": has_table}

    def scope_count() -> str:
        with factory() as session:
            where = library_scope(session)
            total, covered = session.execute(
                select(
                    func.count(),
                    func.count().filter(record.artwork_count > 0),
                ).where(and_(literal(True), *where))
            ).one()
        counts["tracks_in_scope"] = int(total)
        counts["tracks_with_an_embedded_picture"] = int(covered)
        return f"{int(total):,} tracks, {int(covered):,} with a picture"

    def identities() -> str:
        with factory() as session:
            where = library_scope(session)
            rows = session.execute(
                select(
                    record.id,
                    record.path,
                    record.normalized_path,
                    record.size_bytes,
                    record.modified_time_ns,
                ).where(and_(literal(True), *where))
            ).all()
        return f"{len(rows):,} identities"

    albums_found: dict[str, Any] = {}

    def grouping() -> str:
        albums = library_albums(factory)
        albums_found.clear()
        albums_found.update({key: album.ids for key, album in albums.items()})
        counts["library_albums"] = len(albums)
        return f"{len(albums):,} albums"

    timings.append(timed("cover facts: Library scope count", TARGET_HEADER, repeat, scope_count))
    timings.append(
        timed("cover facts: the selection's identities", TARGET_SEARCH_SORT, repeat, identities)
    )
    timings.append(
        timed("cover facts: the summary's album grouping", TARGET_SEARCH_SORT, repeat, grouping)
    )
    if not has_table:
        return counts
    from beatneat.application.cover_facts import cover_facts_coverage, summarize_album_covers
    from beatneat.automation.cover_facts_runs import select_targets

    def coverage() -> str:
        found = cover_facts_coverage(factory)
        return f"{found.tracks_with_facts:,} of {found.tracks_in_scope:,} tracks"

    def summary() -> str:
        summaries = summarize_album_covers(factory, albums_found)
        mixed = sum(1 for item in summaries.values() if item.mixed)
        return f"{len(summaries):,} albums, {mixed:,} mixed"

    def selection() -> str:
        return f"{len(select_targets(factory).targets):,} files to read"

    timings.append(timed("cover facts: coverage", TARGET_HEADER, repeat, coverage))
    timings.append(
        timed("cover facts: every album summarized", TARGET_COVER_SUMMARY, repeat, summary)
    )
    timings.append(
        timed("cover facts: the read's selection", TARGET_SEARCH_SORT, repeat, selection)
    )
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("database", help="the inventory.sqlite3 to read (read-only)")
    parser.add_argument("--repeat", type=int, default=3, help="runs per read (default 3)")
    parser.add_argument("--search", default="love", help="the text search's word")
    parser.add_argument("--json", type=Path, help="also write the timings to this file (on C:)")
    parser.add_argument(
        "--only",
        choices=sorted(SECTIONS),
        action="append",
        help="measure only this part (library, duplicates, albums or cover_facts; may repeat)",
    )
    parser.add_argument(
        "--phases",
        action="store_true",
        help="time the parts of each duplicates group read (load, journal, compares, ...)",
    )
    parser.add_argument(
        "--outcome-pages",
        default="",
        help="comma-separated page offsets whose audit outcome is hashed (e.g. 0,200,400)",
    )
    arguments = parser.parse_args(argv)
    database = os.path.abspath(arguments.database)
    guard = install_guard(database)
    started = time.perf_counter()
    timings, facts = measure(
        database,
        repeat=max(1, arguments.repeat),
        search=arguments.search,
        sections=frozenset(arguments.only or SECTIONS),
        phases=arguments.phases,
        outcome_pages=[int(value) for value in arguments.outcome_pages.split(",") if value.strip()],
    )
    facts["files_refused_by_kind"] = dict(guard.refused)
    facts["total_seconds"] = round(time.perf_counter() - started, 2)
    width = max(len(timing.label) for timing in timings)
    print(f"{'read'.ljust(width)}  first s  warm s  target  verdict  detail")
    for timing in timings:
        print(
            f"{timing.label.ljust(width)}  {timing.first:7.3f}  {timing.warm:6.3f}  "
            f"{timing.target:6.1f}  {timing.verdict:7}  {timing.detail}"
        )
    print(json.dumps(facts, indent=2))
    if arguments.json is not None:
        arguments.json.write_text(
            json.dumps(
                {"facts": facts, "timings": [timing.document() for timing in timings]}, indent=2
            )
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
