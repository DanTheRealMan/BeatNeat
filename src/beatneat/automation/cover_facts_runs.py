"""Read cover facts (0.8.14): ``library.cover_facts.read`` / ``.start`` / ``.status`` /
``.cancel`` / ``.summary``.

The Albums view's *Small cover* and *Mixed covers* need each track's picture facts
(``domain/cover_facts``, stored per inventory record in ``cover_facts``, migration 0083). The
*Read cover facts* job reads them:

* **What it reads:** each selected file's tag picture only (``application/cover_fact_reader``):
  the image header for the size, one decode for the difference hash; never the audio. Nothing
  is written next to a file and no media changes; the job writes only the ``cover_facts`` rows.
* **What it selects:** the Library's tracks (the saved roots, available, not hidden, not a
  failed inspection) whose current file has no current facts: never read, or changed since they
  were read (0.8.15: stale facts, ``stale_at``), in folder order;
  optionally only the named ``paths``, ``reread`` (every selected file again),
  ``include_unreadable`` (also the files whose tag or picture did not read last time), ``limit``,
  ``count_only`` (only counts).
* **How:** :data:`CHUNK` files at a time, ``cover_facts_read_workers`` (1-4, default 2) read at
  once. 0.8.36 (part RC): each in a worker process of the shared pool (``parallel_work``; at
  most ``worker_processes``): the tag parse, the picture's header and its difference hash are
  Python and Pillow work that held the caller's interpreter lock on threads (measured on 120
  files: 8 threads 1.20 s with the caller's heartbeat at 28-34 ms, 8 processes 0.88 s at 6 ms);
  a custom reader (the tests') still reads on threads. Each chunk's facts are stored in
  one short transaction, so a stop keeps what was read and a new start reads only the rest. A
  file that changes while it is read is not stored; one whose volume does not answer is left
  for the next start. While a media write runs in this process the job waits between chunks
  (``Waiting for a write to finish``), so it never competes with a write for the share.
* **Stops:** as an operation run (``operations.runs.submit``, or ``library.cover_facts.start``)
  it reports its position and stops between files: ``operations.runs.cancel`` (or
  ``library.cover_facts.cancel``), ``operations.runs.pause`` and a drain; ``operations.runs.resume``
  (or a new start) selects the files still missing. 0.8.62: the desktop's *Read cover facts*
  window runs it as an operation run too (in its own service, or on the automation server), so a
  Pause lets go of the read's workers and is kept for Continue after a restart, and closing the
  window pauses it; the window's own media writes still make it wait between files
  (``desktop_writes_running``).
* **Activity:** a start and its end are recorded as one workflow outcome ("Reading cover facts
  started for N files."), shown in Activity under Scans.

``library.cover_facts.status`` reports the coverage (``application/cover_facts``), the stored
rows by status and source, and the read's active and newest runs. ``library.cover_facts.summary``
compares each Library album's pictures (``summarize_album_covers``) and lists the albums with
mixed covers or a small majority picture. A compilation album (album artist Various Artists) is
not mixed while ``mixed_covers_compilations`` is ``leave`` (0.8.17; ruling (ar)), as the
Albums view counts it.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import and_, literal, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.album_index import is_compilation_album
from beatneat.application.cover_fact_reader import (
    changed_between,
    file_identity,
    read_cover_facts,
)
from beatneat.application.cover_facts import (
    FACTS_TABLE,
    UNREADABLE_STATUSES,
    AlbumCoverSummary,
    cover_facts_coverage,
    current_join_condition,
    library_scope,
    summarize_album_covers,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.parallel_work import configured_worker_processes, ordered_map
from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.db.inventory_selection import InventorySelection, SelectionCancelled
from beatneat.db.models import InventoryRecordModel
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.cover_facts import FACTS_VERSION, CoverFacts

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.cover_facts.read"
START: Final = "library.cover_facts.start"
STATUS: Final = "library.cover_facts.status"
CANCEL: Final = "library.cover_facts.cancel"
SUMMARY: Final = "library.cover_facts.summary"
CHUNK: Final = 32
MIN_WORKERS: Final = 1
MAX_WORKERS: Final = 4
WRITE_WAIT_POLL_SECONDS: Final = 1.0
DEFAULT_SMALL_COVER_PIXELS: Final = 300
MAX_SUMMARY_LIMIT: Final = 500
SUMMARY_FILTERS: Final = ("all", "attention", "mixed", "small")
ACTIVITY_NAME: Final = "Reading cover facts"

type Progress = Callable[[int, int, str], None]


@dataclass(frozen=True, slots=True)
class ReadTarget:
    """One Library file to read: its record and the identity the inventory holds."""

    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int


@dataclass(frozen=True, slots=True)
class Selection:
    """What a read selects (see :func:`select_targets`)."""

    targets: list[ReadTarget]
    in_scope: int
    current: int
    named_not_in_library: int


@dataclass(slots=True)
class ReadControls:
    """How a read is stopped, held and watched (each optional).

    ``is_cancelled``: stop between files (an operation run's cancel, pause or drain).
    ``hold``: called between chunks; blocks while the desktop's read is paused and returns False
    when it should stop. ``writes_running``: a media write runs, so wait before the next chunk.
    ``progress(done, total, text)``: the position. ``stored(count)``: after each chunk's facts were
    stored (the desktop refreshes the Albums view's coverage line).
    """

    is_cancelled: Callable[[], bool] | None = None
    hold: Callable[[], bool] | None = None
    writes_running: Callable[[], bool] | None = None
    progress: Progress | None = None
    stored: Callable[[int], None] | None = None


def clamp_workers(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return 2
    try:
        number = int(value)
    except ValueError:
        return 2
    return max(MIN_WORKERS, min(MAX_WORKERS, number))


def select_targets(
    factory: sessionmaker[Session],
    *,
    paths: Sequence[Path] | None = None,
    reread: bool = False,
    include_unreadable: bool = False,
    is_cancelled: Callable[[], bool] | None = None,
) -> Selection:
    """The Library files to read, in folder order (see the module)."""

    record = InventoryRecordModel
    facts = FACTS_TABLE.c
    with factory() as session:
        where = library_scope(session)
        query = (
            select(
                record.id,
                record.path,
                record.normalized_path,
                record.size_bytes,
                record.modified_time_ns,
                facts.status,
            )
            .select_from(
                InventoryRecordModel.__table__.outerjoin(
                    FACTS_TABLE, current_join_condition(record)
                )
            )
            .where(and_(literal(True), *where))
        )
        scope = InventorySelection(paths, is_cancelled)
        selected: list[ReadTarget] = []
        in_scope = current = 0
        for record_id, path, _normalized, size, mtime, status in scope.rows(session, query):
            in_scope += 1
            if status is not None:
                current += 1
            if (
                reread
                or status is None
                or (include_unreadable and str(status) in UNREADABLE_STATUSES)
            ):
                selected.append(ReadTarget(int(record_id), str(path), int(size), int(mtime)))
    return Selection(
        targets=selected,
        in_scope=in_scope,
        current=current,
        named_not_in_library=scope.unknown,
    )


# One file's outcome: (target, facts or None, the identity read, why not stored).
type _Outcome = tuple[ReadTarget, CoverFacts | None, tuple[int, int] | None, str | None]


def _read_one(
    target: ReadTarget,
    reader: Callable[[str], CoverFacts],
    cancelled: Callable[[], bool],
    hold: Callable[[], bool] | None = None,
) -> _Outcome:
    # A paused read holds here, before the next file (the files being read finish first).
    if cancelled() or (hold is not None and not hold()):
        return target, None, None, "not_processed"
    before = file_identity(target.path)
    if before is None:
        return target, None, None, "unavailable"
    if before[:2] != (target.size_bytes, target.modified_time_ns):
        # The file changed since the scan recorded it: its facts would not be current for the
        # inventory's row (nothing is stored until a scan records the change).
        return target, None, None, "changed_since_scan"
    try:
        facts = reader(target.path)
    except OSError:
        return target, None, None, "unavailable"
    except Exception as error:  # one file's surprise is its outcome, never the job's end
        return target, None, None, f"{type(error).__name__}: {error}"[:300]
    if changed_between(before, file_identity(target.path)):
        return target, None, None, "changed_during_read"
    return target, facts, (before[0], before[1]), None


def _not_cancelled() -> bool:
    return False


def _module_reader(path: str) -> CoverFacts:
    """This module's ``read_cover_facts``, looked up when called."""

    return read_cover_facts(path)


# 0.8.36 (part RC): one file read in a worker process of the shared pool (a cancel or a pause is
# honoured between files by the caller, which stops taking the outcomes).
_read_in_worker: Final = partial(_read_one, reader=_module_reader, cancelled=_not_cancelled)


def _chunks(targets: Sequence[ReadTarget]) -> Iterator[Sequence[ReadTarget]]:
    for start in range(0, len(targets), CHUNK):
        yield targets[start : start + CHUNK]


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}" if count == 1 else f"{count:,} {noun}s"


class _Activity:
    """The read's one workflow outcome in Activity (best effort: a database that refuses the
    note never stops the read; the facts' own writes report that)."""

    def __init__(self, factory: sessionmaker[Session], scope: str, enabled: bool) -> None:
        self._store = WorkflowActivityEventStore(factory) if enabled else None
        self._operation_id = uuid.uuid4().hex
        self._scope = scope
        self._started = False

    def start(self, count: int) -> None:
        if self._store is None:
            return
        try:
            self._store.append(
                operation_kind="research",
                event_type="STARTED",
                source_path=self._scope,
                message=f"{ACTIVITY_NAME} started for {_plural(count, 'file')}.",
                operation_id=self._operation_id,
            )
            self._started = True
        except Exception:  # a refused note is not the read's failure
            self._started = False

    def finish(self, event: str, message: str) -> None:
        if self._store is None or not self._started:
            return
        try:
            self._store.append(
                operation_kind="research",
                event_type=event,  # type: ignore[arg-type]
                source_path=self._scope,
                message=message,
                operation_id=self._operation_id,
            )
        except Exception:  # a refused note is not the read's failure
            return


def read_targets(
    factory: sessionmaker[Session],
    targets: Sequence[ReadTarget],
    *,
    workers: int,
    controls: ReadControls | None = None,
    reader: Callable[[str], CoverFacts] | None = None,
    activity_scope: str = "Library",
    record_activity: bool = True,
) -> dict[str, Any]:
    """Read and store the facts of ``targets`` (see the module); returns the counts."""

    hooks = controls or ReadControls()
    read_file = reader if reader is not None else read_cover_facts
    store = CoverFactsStore(factory)
    total = len(targets)
    outcomes: Counter[str] = Counter()
    failures: list[dict[str, Any]] = []
    done = 0
    stored_total = 0
    write_waits = 0
    write_wait_seconds = 0.0
    stop_reason: str | None = None
    started = time.monotonic()
    worker_count = clamp_workers(workers)
    # 0.8.36 (part RC): the default reader works in that many worker processes.
    processes = min(worker_count, configured_worker_processes()) if reader is None else 1
    activity = _Activity(factory, activity_scope, record_activity and total > 0)

    def cancelled() -> bool:
        return hooks.is_cancelled is not None and bool(hooks.is_cancelled())

    def report(text: str) -> None:
        if hooks.progress is not None:
            hooks.progress(done, total, text)

    def wait_for_writes() -> bool:
        nonlocal write_waits, write_wait_seconds
        if hooks.writes_running is None or not hooks.writes_running():
            return True
        write_waits += 1
        report("Waiting for a write to finish before reading more tracks.")
        before = time.monotonic()
        try:
            while hooks.writes_running():
                if cancelled():
                    return False
                time.sleep(WRITE_WAIT_POLL_SECONDS)
        finally:
            write_wait_seconds += time.monotonic() - before
        return True

    activity.start(total)
    report(f"Reading the cover facts of {_plural(total, 'track')}.")
    stop_event = threading.Event()
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="cover-facts") as pool:
        for chunk in _chunks(targets):
            if cancelled():
                stop_reason = "stopped"
                break
            if hooks.hold is not None and not hooks.hold():
                stop_reason = "stopped"
                break
            if not wait_for_writes():
                stop_reason = "stopped"
                break

            def stop_requested() -> bool:
                return stop_event.is_set() or cancelled()

            entries: list[FactEntry] = []
            outcomes_of_chunk: Iterator[_Outcome]
            # A single file stays on the thread (with its own pause and cancel checks).
            in_workers = processes > 1 and len(chunk) >= 2
            if in_workers:
                outcomes_of_chunk = ordered_map(
                    _read_in_worker,
                    chunk,
                    processes=processes,
                    window=processes,
                    shared_reads=True,
                    chunk_size=1,
                    minimum_items=2,
                    pause=pause_for_gui,
                    on_worker_loss=lambda target, reason: (target, None, None, reason),
                )
            else:
                outcomes_of_chunk = pool.map(
                    lambda item: _read_one(item, read_file, stop_requested, hooks.hold), chunk
                )
            for target, facts, identity, reason in outcomes_of_chunk:
                if in_workers and (
                    stop_requested() or (hooks.hold is not None and not hooks.hold())
                ):
                    # A cancel (or a pause that ended in one) between files: what was read is
                    # stored below, the rest is read by the next start.
                    close = getattr(outcomes_of_chunk, "close", None)
                    if callable(close):
                        close()
                    break
                if reason == "not_processed":
                    continue
                done += 1
                if facts is not None and identity is not None:
                    outcomes[facts.status] += 1
                    entries.append(FactEntry(target.record_id, identity[0], identity[1], facts))
                else:
                    kind = (
                        reason
                        if reason in {"unavailable", "changed_during_read", "changed_since_scan"}
                        else "failed"
                    )
                    outcomes[kind] += 1
                    failures.append({"path": target.path, "reason": reason})
            try:
                stored_now = store.put_many(entries)
            except Exception as error:
                stop_reason = "store_refused"
                activity.finish(
                    "FAILED",
                    f"{ACTIVITY_NAME} stopped: the facts could not be stored ({error}).",
                )
                raise
            stored_total += stored_now
            if stored_now and hooks.stored is not None:
                hooks.stored(stored_now)
            report(f"Read {done:,} of {total:,} tracks.")
            if cancelled():
                stop_reason = "stopped"
                break
        stop_event.set()
    elapsed = time.monotonic() - started
    read_count = sum(outcomes[status] for status in ("picture", "no_picture", *UNREADABLE_STATUSES))
    left = (
        outcomes["unavailable"] + outcomes["changed_during_read"] + outcomes["changed_since_scan"]
    )
    if stop_reason is None:
        activity.finish(
            "COMPLETED",
            f"{ACTIVITY_NAME} finished: {_plural(read_count, 'track')} read"
            + (f", {left:,} left for the next start" if left else "")
            + ". Nothing in the files changed.",
        )
    else:
        activity.finish(
            "CANCELLED",
            f"{ACTIVITY_NAME} stopped after {done:,} of {total:,} tracks; starting it again reads "
            "the rest. Nothing in the files changed.",
        )
    return {
        "status": "completed" if stop_reason is None else "stopped",
        "stop_reason": stop_reason,
        "selected": total,
        "processed": done,
        "not_processed": total - done,
        "stored": stored_total,
        "by_outcome": dict(sorted(outcomes.items())),
        "failures": failures,
        "workers": worker_count,
        "worker_processes": processes if processes > 1 else 0,
        "write_waits": write_waits,
        "write_wait_seconds": round(write_wait_seconds, 1),
        "elapsed_seconds": round(elapsed, 3),
        "seconds_per_file": round(elapsed / done, 4) if done else None,
        "facts_version": FACTS_VERSION,
        "media_changed": False,
    }


def coverage_document(factory: sessionmaker[Session]) -> dict[str, Any]:
    coverage = cover_facts_coverage(factory)
    return {
        "tracks_with_facts": coverage.tracks_with_facts,
        "tracks_in_scope": coverage.tracks_in_scope,
        "tracks_without_facts": coverage.tracks_in_scope - coverage.tracks_with_facts,
        # 0.8.15: of those, the tracks whose file changed since their facts were read
        # (a write, an Undo, a change a scan found); a read selects them with the never-read.
        "tracks_changed_since_read": coverage.tracks_stale,
        "tracks_never_read": coverage.tracks_in_scope
        - coverage.tracks_with_facts
        - coverage.tracks_stale,
        # 0.9.9: of the tracks with facts, those whose tag or picture could not be read, and the
        # files no read opens: the last scan could not read them or could not reach their folder.
        # ``gone``: the files that are no longer in their folder.
        "tracks_unreadable": coverage.tracks_unreadable,
        "scan_errors": coverage.scan_errors,
        "not_found": coverage.not_found,
        "gone": coverage.gone,
        "last_read_at": None
        if coverage.last_read_at is None
        else coverage.last_read_at.isoformat(),
    }


# Albums ----------------------------------------------------------------------------------------


@dataclass(slots=True)
class _Album:
    titles: Counter[str]
    owners: Counter[str]
    ids: list[int]


def library_albums(factory: sessionmaker[Session]) -> dict[str, _Album]:
    """The Library's albums by the key ``library.albums.list`` groups them with: the album
    artist (else the track artist) and the album title, spacing folded, compared without case."""

    record = InventoryRecordModel
    with factory() as session:
        where = library_scope(session)
        rows = session.execute(
            select(record.id, record.album, record.album_artist, record.artist).where(
                and_(literal(True), *where)
            )
        ).all()
    albums: dict[str, _Album] = {}
    for record_id, album, album_artist, artist in rows:
        title = " ".join(str(album or "").split())
        if not title:
            continue
        owner = " ".join(str(album_artist or artist or "").split())
        key = f"{owner.casefold()}\x1f{title.casefold()}"
        entry = albums.get(key)
        if entry is None:
            entry = albums[key] = _Album(Counter(), Counter(), [])
        entry.titles[title] += 1
        if owner:
            entry.owners[owner] += 1
        entry.ids.append(int(record_id))
    return albums


def _most_common(counter: Counter[str]) -> str | None:
    return counter.most_common(1)[0][0] if counter else None


def summary_document(
    factory: sessionmaker[Session],
    *,
    min_pixels: int,
    filter_name: str = "attention",
    limit: int = 50,
    offset: int = 0,
    compilations: str = "leave",
) -> dict[str, Any]:
    """``library.cover_facts.summary`` (see the module)."""

    if filter_name not in SUMMARY_FILTERS:
        raise ValueError(f"filter is one of: {', '.join(SUMMARY_FILTERS)}.")
    if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_SUMMARY_LIMIT:
        raise ValueError(f"limit must be from 1 to {MAX_SUMMARY_LIMIT}.")
    if isinstance(offset, bool) or int(offset) < 0:
        raise ValueError("offset must not be negative.")
    if isinstance(min_pixels, bool) or not 1 <= int(min_pixels) <= 100_000:
        raise ValueError("min_pixels must be from 1 to 100,000.")
    started = time.monotonic()
    albums = library_albums(factory)
    summaries = summarize_album_covers(factory, {key: album.ids for key, album in albums.items()})
    left_out = 0
    if compilations == "leave":
        # 0.8.17: a compilation's tracks may keep their own covers (ruling (ar)).
        for key, album in albums.items():
            summary = summaries[key]
            if summary.mixed and is_compilation_album(_most_common(album.owners)):
                summaries[key] = AlbumCoverSummary(
                    summary.tracks_with_facts, summary.tracks_total, summary.short_side, False
                )
                left_out += 1

    def small(summary: AlbumCoverSummary) -> bool:
        return summary.short_side is not None and summary.short_side < int(min_pixels)

    def keep(summary: AlbumCoverSummary) -> bool:
        if filter_name == "mixed":
            return summary.mixed
        if filter_name == "small":
            return small(summary)
        if filter_name == "attention":
            return summary.mixed or small(summary)
        return True

    ordered = sorted(
        (
            (_most_common(album.owners) or "", _most_common(album.titles) or "", key)
            for key, album in albums.items()
            if keep(summaries[key])
        ),
        key=lambda item: (item[0].casefold(), item[1].casefold(), item[2]),
    )
    page = ordered[int(offset) : int(offset) + int(limit)]
    rows: list[dict[str, Any]] = []
    for owner, title, key in page:
        summary = summaries[key]
        rows.append(
            {
                "album": title,
                "album_artist": owner or None,
                "tracks": summary.tracks_total,
                "tracks_with_facts": summary.tracks_with_facts,
                "short_side": summary.short_side,
                "mixed": summary.mixed,
                "small": small(summary),
            }
        )
    values = summaries.values()
    return {
        "albums": rows,
        "count": len(rows),
        "total": len(ordered),
        "limit": int(limit),
        "offset": int(offset),
        "filter": filter_name,
        "min_pixels": int(min_pixels),
        "library_albums": len(albums),
        "albums_with_facts": sum(1 for item in values if item.tracks_with_facts),
        "albums_fully_read": sum(
            1 for item in values if item.tracks_with_facts == item.tracks_total
        ),
        "mixed_albums": sum(1 for item in values if item.mixed),
        "mixed_compilations_left_out": left_out,
        "compilations": compilations,
        "small_albums": sum(1 for item in values if small(item)),
        "coverage": coverage_document(factory),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "read_only": True,
    }


# The service's side ------------------------------------------------------------------------------


class CoverFactsRuns:
    """The five operations over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    @property
    def _factory(self) -> sessionmaker[Session]:
        return self._service.session_factory

    def _workers(self, workers: int | None) -> int:
        if workers is not None:
            if isinstance(workers, bool) or not MIN_WORKERS <= int(workers) <= MAX_WORKERS:
                raise ValueError(f"workers is {MIN_WORKERS}-{MAX_WORKERS}.")
            return int(workers)
        return clamp_workers(getattr(self._service._settings(), "cover_facts_read_workers", 2))

    def read(
        self,
        *,
        paths: Sequence[Path] | None = None,
        reread: bool = False,
        include_unreadable: bool = False,
        limit: int | None = None,
        workers: int | None = None,
        count_only: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        controls: ReadControls | None = None,
    ) -> dict[str, Any]:
        """``library.cover_facts.read``. ``controls`` (the desktop's window: its pause, stop,
        running writes and refresh) replace ``is_cancelled`` and ``progress``."""

        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if limit is not None and (isinstance(limit, bool) or int(limit) < 1):
            raise ValueError("Choose a limit of at least one file.")
        worker_count = self._workers(workers)
        try:
            selection = select_targets(
                self._factory,
                paths=paths,
                is_cancelled=controls.is_cancelled if controls else is_cancelled,
                reread=reread,
                include_unreadable=include_unreadable,
            )
        except SelectionCancelled:
            return {
                "status": "stopped",
                "cancelled": True,
                "stop_reason": "cancelled",
                "selected": 0,
                "processed": 0,
                "next_step": None,
            }
        targets = selection.targets
        if limit is not None:
            targets = targets[: int(limit)]
        base: dict[str, Any] = {
            "in_scope": selection.in_scope,
            "already_current": selection.current,
            "named_not_in_library": selection.named_not_in_library,
            "chunk_size": CHUNK,
        }
        if count_only:
            return {
                "read_only": True,
                **base,
                "selected": len(targets),
                "workers": worker_count,
                "next_step": ("Start reading cover facts for these files." if targets else None),
            }
        registry = self._service.activity
        hooks = controls or ReadControls(is_cancelled=is_cancelled, progress=progress)
        if hooks.writes_running is None:
            # 0.8.62: the desktop's own media writes too, when the desktop runs the read as an
            # operation run of its own service (``ui/cover_facts_dialog.CoverFactsRead``).
            desktop = getattr(self._service, "desktop_writes_running", None)
            hooks.writes_running = lambda: (
                registry.media_writes_in_flight() > 0 or bool(callable(desktop) and desktop())
            )
        result = read_targets(
            self._factory,
            targets,
            workers=worker_count,
            controls=hooks,
            activity_scope=("Library" if paths is None else f"{_plural(len(paths), 'named file')}"),
        )
        return {
            **base,
            **result,
            "coverage": coverage_document(self._factory),
            "next_step": (
                "Continue reading cover facts for the remaining files."
                if result["processed"] < result["selected"]
                else None
            ),
        }

    def _runs(self, status: str) -> list[dict[str, Any]]:
        listed = self._service.list_operation_runs(status=status, operation=OPERATION, limit=10)
        runs = listed.get("runs")
        if not isinstance(runs, list):
            return []
        return [dict(run) for run in runs if isinstance(run, Mapping)]

    def start(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """``library.cover_facts.start``: the read as an operation run (one at a time)."""

        active = self._runs("active")
        running = [run for run in active if run.get("status") in {"queued", "running"}]
        if running:
            return {
                "started": False,
                "already_running": True,
                "resumed": False,
                "run": running[0],
                "next_step": f"{STATUS} reports its progress; {CANCEL} stops it.",
            }
        if active and not arguments:
            # A paused read continues where it stopped (operations.runs.resume).
            run_id = str(active[0].get("run_id") or "")
            resumed = self._service.resume_operation_run(run_id)
            return {"started": True, "already_running": False, "resumed": True, "run": resumed}
        allowed = {"paths", "reread", "include_unreadable", "limit", "workers"}
        unknown = sorted(set(arguments) - allowed)
        if unknown:
            raise ValueError(f"Unknown argument for {START}: {', '.join(unknown)}")
        run = self._service.submit_operation_run(
            OPERATION, dict(arguments), transport="cover_facts_start"
        )
        return {"started": True, "already_running": False, "resumed": False, "run": run}

    def status(self) -> dict[str, Any]:
        """``library.cover_facts.status``."""

        active = self._runs("active")
        newest = self._runs("completed,failed,cancelled,interrupted")
        return {
            "coverage": coverage_document(self._factory),
            "rows": CoverFactsStore(self._factory).counts(),
            "running": any(run.get("status") in {"queued", "running"} for run in active),
            "paused": any(run.get("status") == "paused" for run in active),
            "active_runs": active,
            "last_run": newest[0] if newest else None,
            "workers": self._workers(None),
            "facts_version": FACTS_VERSION,
            "read_only": True,
        }

    def cancel(self) -> dict[str, Any]:
        """``library.cover_facts.cancel``: stop every active read at its next file."""

        cancelled: list[str] = []
        for run in self._runs("active"):
            run_id = str(run.get("run_id") or "")
            if not run_id:
                continue
            self._service.cancel_operation_run(run_id)
            cancelled.append(run_id)
        return {"cancelled": cancelled, "count": len(cancelled)}

    def summary(
        self,
        *,
        min_pixels: int | None = None,
        filter_name: str = "attention",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``library.cover_facts.summary``."""

        threshold = (
            int(
                getattr(
                    self._service._settings(),
                    "albums_small_cover_min_pixels",
                    DEFAULT_SMALL_COVER_PIXELS,
                )
            )
            if min_pixels is None
            else int(min_pixels)
        )
        compilations = str(getattr(self._service._settings(), "mixed_covers_compilations", "leave"))
        return summary_document(
            self._factory,
            min_pixels=threshold,
            filter_name=filter_name,
            limit=limit,
            offset=offset,
            compilations="include" if compilations == "include" else "leave",
        )


__all__ = [
    "CANCEL",
    "CHUNK",
    "MAX_WORKERS",
    "MIN_WORKERS",
    "OPERATION",
    "START",
    "STATUS",
    "SUMMARY",
    "SUMMARY_FILTERS",
    "CoverFactsRuns",
    "ReadControls",
    "ReadTarget",
    "Selection",
    "clamp_workers",
    "coverage_document",
    "library_albums",
    "read_targets",
    "select_targets",
    "summary_document",
]
