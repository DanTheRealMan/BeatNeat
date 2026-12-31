"""Integrity check's run: ``library.integrity_recheck.run`` (0.8.63: Check files again).

A saved audio-integrity verdict from an older audit version that today's audit no longer stands
behind is *outdated* (``domain/audit_currency``): the app shows it as "Checked by an older
version: check again", counts it apart from current damage and treats it as unknown in its
decisions. This job audits those files again, so their badges become current.

* **What it selects:** the Library's tracks (the saved roots, available, not hidden: the scope
  Tools and Home count) whose saved verdict is outdated
  (``db/audit_currency_sql.outdated_audit_expression``), in folder order; optionally only the
  named ``paths``, at most ``limit``; ``count_only`` only counts. 0.9.10: ``which`` also takes
  the files never checked, or all of them, and ``folder`` those of one folder. ``checked_before``
  leaves out what was checked since then, so a Continue of ``all`` reads no file twice. The
  files the last scan could not read belong here too: they are the most damaged ones. Those it
  could not reach are only counted (:func:`count_out_of_reach`).
* **What it does:** each file is audited by today's integrity audit
  (``application/audio_integrity``: bounded reads of its bytes) and the verdict is saved while
  the file is still the inventory's snapshot. Nothing is written to any media file; only the
  saved findings change. A file that changed since the scan is left for the next scan; one
  whose storage does not answer keeps its verdict and is read by the next start. 0.9.10: so
  does one that is gone or can't be read: a file that was not read gets no verdict. Every file
  of the scope that got none is counted under its reason (:data:`NOT_CHECKED`) and listed.
* **How:** :data:`CHUNK` files at a time, :data:`WORKERS` read at once (file reads overlap; the
  saves are one short transaction each). While a media write runs in this process the job
  waits between chunks, so it never competes with a write for the share.
* **Stops:** as an operation run (``operations.runs.submit``) it reports "X of Y files done"
  and its time left, stops between files (Pause, Cancel, a drain), and Continue (also after a
  restart) selects the files still outdated or never checked: the ones already checked are
  current (``all`` needs ``checked_before`` for this).
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, get_args

from sqlalchemy import ColumnElement, and_, func, literal, or_, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.audio_integrity import (
    UNREACHABLE_CODE,
    AudioIntegrityAuditService,
    AudioIntegrityResult,
    inspect_audio_integrity,
)
from beatneat.db.audit_currency_sql import outdated_audit_expression
from beatneat.db.inventory_scope import library_files, scope_expressions
from beatneat.db.inventory_selection import InventorySelection, SelectionCancelled
from beatneat.db.left_out_files import left_out_files
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository, normalize_path
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.integrity_recheck.run"
CHUNK: Final = 32
WORKERS: Final = 4
MAX_LISTED_FAILURES: Final = 100
MAX_LISTED_NOT_CHECKED: Final = 1_000
WRITE_WAIT_POLL_SECONDS: Final = 1.0
# Why a file got no verdict, and what the audit had said of it.
NOT_CHECKED: Final[dict[str, frozenset[str]]] = {
    "unreachable": frozenset({UNREACHABLE_CODE}),
    "changed_since_scan": frozenset({"stale_inventory", "changed_during_audit"}),
    "missing": frozenset({"unavailable"}),
    "unreadable": frozenset({"read_failed", "indirect_path", "not_regular"}),
    "failed": frozenset(),
    "left_the_library": frozenset(),
    "not_in_library": frozenset(),
}
_NAMES_AT_ONCE: Final = 500

type Progress = Callable[[int, int, str], None]
type Which = Literal["outdated", "never_checked", "all"]
WHICH: Final[tuple[Which, ...]] = get_args(Which.__value__)


def check_scope(
    session: Session,
    which: Which = "outdated",
    *,
    folder: Path | None = None,
    checked_before: datetime | None = None,
) -> ColumnElement[bool]:
    """The Library tracks one check takes (see the module)."""

    record = InventoryRecordModel
    parts = [literal(True), *library_files(session), *_asked_of(which)]
    if folder is not None:
        below = (ScanRoot(folder, recursive=True),)
        parts += scope_expressions(InventoryFilter(scope_roots=below, scope_required=True))
    if checked_before is not None:
        checked = record.audio_integrity_checked_at
        parts.append(or_(checked.is_(None), checked < checked_before.astimezone(UTC)))
    return and_(*parts)


def _asked_of(which: Which) -> tuple[ColumnElement[bool], ...]:
    """The files ``which`` asks for, by the verdict they have."""

    if which == "outdated":
        return (outdated_audit_expression(),)
    if which == "never_checked":
        return (InventoryRecordModel.audio_integrity_state == "not_checked",)
    return ()


def count_out_of_reach(session: Session, which: Which, *, folder: Path | None = None) -> int:
    """The files ``which`` asks for that the last scan could not reach: a check does not take
    them, and nothing is known of them. One that is gone is not among them."""

    return left_out_files(session, folder=folder, where=_asked_of(which)).unreachable


def count_targets(
    factory: sessionmaker[Session], which: Which = "outdated", *, folder: Path | None = None
) -> int:
    """How many Library tracks a check of ``which`` takes."""

    with factory() as session:
        scope = check_scope(session, which, folder=folder)
        return int(session.scalar(select(func.count(InventoryRecordModel.id)).where(scope)) or 0)


def count_outdated(factory: sessionmaker[Session]) -> int:
    """How many Library tracks an older version of the integrity audit checked (Home's count,
    Integrity check; one indexed count)."""

    return count_targets(factory)


@dataclass(frozen=True, slots=True)
class Targets:
    """The files one start checks, in folder order: their ids and paths. ``unknown`` are the
    named paths outside the check's scope; ``already`` counts the files of the whole check that
    were checked since ``checked_before`` (what a paused check did before its Continue)."""

    ids: tuple[int, ...] = ()
    paths: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()
    already: int = 0


def select_targets(
    factory: sessionmaker[Session],
    *,
    paths: Sequence[Path] | None = None,
    which: Which = "outdated",
    folder: Path | None = None,
    checked_before: datetime | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Targets:
    """The Library tracks to check (or only those of ``paths``)."""

    record = InventoryRecordModel
    with factory() as session:
        scope = check_scope(session, which, folder=folder, checked_before=checked_before)
        query = select(record.id, record.path, record.normalized_path).where(scope)
        matching = check_scope(session, which, folder=folder)
        every = check_scope(session, "all", folder=folder)

        def checked_since(*some: ColumnElement[bool]) -> int:
            if checked_before is None:
                return 0
            since = record.audio_integrity_checked_at >= checked_before.astimezone(UTC)
            found = session.scalar(select(func.count(record.id)).where(every, since, *some))
            return int(found or 0)

        selection = InventorySelection(paths, is_cancelled)
        ids: list[int] = []
        files: list[str] = []
        named = {} if paths is None else {normalize_path(path): str(path) for path in paths}
        for row in selection.rows(session, query):
            ids.append(int(row.id))
            files.append(str(row.path))
            named.pop(str(row.normalized_path), None)
        already = 0
        if selection.keys is None:
            already = checked_since()
        elif checked_before is not None:
            # What this check did before its pause is not outside its scope.
            for start in range(0, len(selection.keys), _NAMES_AT_ONCE):
                selection.check()
                some = record.normalized_path.in_(selection.keys[start : start + _NAMES_AT_ONCE])
                already += checked_since(some)
                for key in session.scalars(select(record.normalized_path).where(matching, some)):
                    named.pop(key, None)
    return Targets(tuple(ids), tuple(files), tuple(named.values()), already)


def count_unchecked(
    factory: sessionmaker[Session],
    which: Which,
    since: datetime,
    *,
    folder: Path | None = None,
    paths: Sequence[Path] | None = None,
) -> int:
    """How many files of a check have no verdict from after its start (``since``)."""

    if paths is not None:
        targets = select_targets(
            factory, paths=paths, which=which, folder=folder, checked_before=since
        )
        return len(targets.ids)
    with factory() as session:
        scope = check_scope(session, which, folder=folder, checked_before=since)
        return int(session.scalar(select(func.count(InventoryRecordModel.id)).where(scope)) or 0)


class IntegrityRecheckRuns:
    """``library.integrity_recheck.run`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    @property
    def _factory(self) -> sessionmaker[Session]:
        return self._service.session_factory

    def run(
        self,
        *,
        paths: Sequence[Path] | None = None,
        limit: int | None = None,
        count_only: bool = False,
        which: Which = "outdated",
        folder: Path | None = None,
        checked_before: datetime | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        if which not in WHICH:
            raise ValueError(f"which is one of {', '.join(WHICH)}.")
        if checked_before is not None and checked_before.tzinfo is None:
            raise ValueError("checked_before needs a time zone, such as 2026-11-01T08:00:00Z.")
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if limit is not None and (isinstance(limit, bool) or int(limit) < 1):
            raise ValueError("Choose a limit of at least one file.")
        try:
            targets = select_targets(
                self._factory,
                paths=paths,
                is_cancelled=is_cancelled,
                which=which,
                folder=folder,
                checked_before=checked_before,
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
        ids, not_named = targets.ids, len(targets.unknown)
        matching = len(ids)
        if limit is not None:
            ids = ids[: int(limit)]
        # The names of 0.8.63 stay for the scope they were made for.
        counts = (
            {"outdated": matching, "named_not_outdated": not_named} if which == "outdated" else {}
        )
        base: dict[str, Any] = {
            **counts,
            "which": which,
            "matching": matching,
            "selected": len(ids),
            "named_not_matching": not_named,
            "already_checked": targets.already,
            "audit_version": AUDIT_VERSION,
            "chunk_size": CHUNK,
            "media_changed": False,
        }
        if count_only:
            return {
                "read_only": True,
                **base,
                "next_step": (
                    f"Run {OPERATION} (best as an operation run) to check these files."
                    if ids
                    else None
                ),
            }
        begin = "Checking {n:,} file(s) with today's integrity check."
        if which == "outdated":
            begin = "Checking {n:,} file(s) again with today's integrity check."
        return {
            **base,
            **self._check(
                ids,
                targets.paths,
                # Of all files, a named one is missing only when the Library does not have it.
                unknown=targets.unknown if which == "all" else (),
                already=targets.already,
                begin=begin.format(n=len(ids)),
                is_cancelled=is_cancelled,
                progress=progress,
            ),
        }

    def _writes_running(self) -> bool:
        registry = self._service.activity
        desktop = getattr(self._service, "desktop_writes_running", None)
        return registry.media_writes_in_flight() > 0 or bool(callable(desktop) and desktop())

    def _check(
        self,
        ids: Sequence[int],
        paths: Sequence[str],
        *,
        unknown: Sequence[str],
        already: int,
        begin: str,
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> dict[str, Any]:
        auditor = AudioIntegrityAuditService(self._factory)
        total = len(ids)
        outcomes: Counter[str] = Counter()
        failures: list[dict[str, Any]] = []
        not_checked: list[dict[str, str]] = []  # 0.9.10: the files without today's verdict
        done = 0
        write_waits = 0
        stop_reason: str | None = None
        started = time.monotonic()
        begun = already + len(unknown)

        def cancelled() -> bool:
            return is_cancelled is not None and bool(is_cancelled())

        def left_out(path: str, reason: str) -> None:
            outcomes[reason] += 1
            if len(not_checked) < MAX_LISTED_NOT_CHECKED:
                not_checked.append({"path": path, "reason": reason})

        def report(text: str = "") -> None:
            # What was checked before a pause counts, so the numbers are the whole check's.
            counted, whole = begun + done, begun + total
            if progress is not None:
                progress(counted, whole, text or f"Checked {counted:,} of {whole:,} files.")

        def wait_for_writes() -> bool:
            nonlocal write_waits
            if not self._writes_running():
                return True
            write_waits += 1
            report("Waiting for a write to finish before checking more files.")
            while self._writes_running():
                if cancelled():
                    return False
                time.sleep(WRITE_WAIT_POLL_SECONDS)
            return True

        def audit(record: InventoryRecord) -> AudioIntegrityResult | None:
            # A pause or a cancel stops before the next file (the ones being read finish).
            if cancelled():
                return None
            return inspect_audio_integrity(record)

        for path in unknown:
            left_out(path, "not_in_library")
        report(begin)
        with ThreadPoolExecutor(
            max_workers=WORKERS, thread_name_prefix="integrity-recheck"
        ) as pool:
            for start in range(0, total, CHUNK):
                if cancelled() or not wait_for_writes():
                    stop_reason = "stopped"
                    break
                chunk = list(ids[start : start + CHUNK])
                with self._factory() as session:
                    records = InventoryRepository(session).get_by_ids(chunk)
                ordered = [records[record_id] for record_id in chunk if record_id in records]
                for offset, record_id in enumerate(chunk):
                    if record_id not in records:
                        done += 1
                        left_out(paths[start + offset], "left_the_library")
                for record, future in zip(
                    ordered, [pool.submit(audit, record) for record in ordered], strict=True
                ):
                    try:
                        result = future.result()
                    except Exception as error:  # one file's surprise is its outcome
                        done += 1
                        left_out(str(record.path), "failed")
                        if len(failures) < MAX_LISTED_FAILURES:
                            failures.append({"path": str(record.path), "reason": str(error)[:300]})
                        continue
                    if result is None:
                        continue
                    done += 1
                    outcome = self._save(auditor, record, result)
                    if outcome in NOT_CHECKED:
                        left_out(str(record.path), outcome)
                    else:
                        outcomes[outcome] += 1
                    report()
                report()
                if cancelled():
                    stop_reason = "stopped"
                    break
        elapsed = time.monotonic() - started
        checked = sum(outcomes[state] for state in ("pass", "attention", "fail"))
        return {
            "status": "completed" if stop_reason is None and done >= total else "stopped",
            "stop_reason": stop_reason,
            "processed": done,
            "not_processed": total - done,
            "checked": checked,
            "by_outcome": dict(sorted(outcomes.items())),
            "failures": failures,
            "not_checked": not_checked,
            "write_waits": write_waits,
            "elapsed_seconds": round(elapsed, 3),
            "seconds_per_file": round(elapsed / done, 4) if done else None,
            "next_step": (
                f"Continue {OPERATION} to check the remaining files."
                if done < total
                else "not_checked lists the files that could not be checked now, with the reason."
                if not_checked
                else None
            ),
        }

    @staticmethod
    def _save(
        auditor: AudioIntegrityAuditService, record: InventoryRecord, result: AudioIntegrityResult
    ) -> str:
        """Save today's verdict (only the findings; never the media) and name the outcome."""

        codes = {finding.code for finding in result.findings}
        for reason, said in NOT_CHECKED.items():
            if codes & said:
                return reason  # nothing saved: the file itself was not judged
        if not auditor.persist(record, result):
            return "changed_since_scan"  # left for the next scan
        return result.state


__all__ = [
    "CHUNK",
    "NOT_CHECKED",
    "OPERATION",
    "WHICH",
    "WORKERS",
    "IntegrityRecheckRuns",
    "Targets",
    "Which",
    "check_scope",
    "count_out_of_reach",
    "count_outdated",
    "count_targets",
    "count_unchecked",
    "select_targets",
]
