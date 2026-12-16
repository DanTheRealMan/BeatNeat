"""Check files again (0.8.63): ``library.integrity_recheck.run``.

A saved audio-integrity verdict from an older audit version that today's audit no longer stands
behind is *outdated* (``domain/audit_currency``): the app shows it as "Checked by an older
version: check again", counts it apart from current damage and treats it as unknown in its
decisions. This job audits those files again, so their badges become current.

* **What it selects:** the Library's tracks (the saved roots, available, not hidden, not a failed
  inspection: the scope Tools and Home count) whose saved verdict is outdated
  (``db/audit_currency_sql.outdated_audit_expression``), in folder order; optionally only the
  named ``paths``, at most ``limit``; ``count_only`` only counts.
* **What it does:** each file is audited by today's integrity audit
  (``application/audio_integrity``: bounded reads of its bytes) and the verdict is saved while
  the file is still the inventory's snapshot. Nothing is written to any media file; only the
  saved findings change. A file that changed since the scan is left for the next scan; one
  whose storage does not answer keeps its verdict and is read by the next start.
* **How:** :data:`CHUNK` files at a time, :data:`WORKERS` read at once (file reads overlap; the
  saves are one short transaction each). While a media write runs in this process the job
  waits between chunks, so it never competes with a write for the share.
* **Stops:** as an operation run (``operations.runs.submit``) it reports "X of Y files done"
  and its time left, stops between files (Pause, Cancel, a drain), and Continue (also after a
  restart) selects the files still outdated: the ones already checked are current.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import and_, func, literal, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.audio_integrity import (
    UNREACHABLE_CODE,
    AudioIntegrityAuditService,
    AudioIntegrityResult,
    inspect_audio_integrity,
)
from beatneat.application.cover_facts import library_scope
from beatneat.db.audit_currency_sql import outdated_audit_expression
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository, normalize_path
from beatneat.domain.audit_currency import AUDIT_VERSION

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

OPERATION: Final = "library.integrity_recheck.run"
CHUNK: Final = 32
WORKERS: Final = 4
MAX_NAMED_PATHS: Final = 200_000
MAX_LISTED_FAILURES: Final = 100
WRITE_WAIT_POLL_SECONDS: Final = 1.0
_CHANGED: Final = frozenset({"stale_inventory", "changed_during_audit"})

type Progress = Callable[[int, int, str], None]


def _scope(session: Session) -> Any:
    return and_(literal(True), *library_scope(session), outdated_audit_expression())


def count_outdated(factory: sessionmaker[Session]) -> int:
    """How many Library tracks an older version of the integrity audit checked (Home's count,
    the Check files again page; one indexed count)."""

    with factory() as session:
        return int(
            session.scalar(select(func.count(InventoryRecordModel.id)).where(_scope(session))) or 0
        )


def select_targets(
    factory: sessionmaker[Session], *, paths: Sequence[Path] | None = None
) -> tuple[list[int], int]:
    """The ids of the outdated Library tracks in folder order (or only those of ``paths``), and
    how many named paths are not outdated Library tracks."""

    record = InventoryRecordModel
    with factory() as session:
        rows = session.execute(
            select(record.id, record.normalized_path)
            .where(_scope(session))
            .order_by(record.normalized_path)
        ).all()
    if paths is None:
        return [int(row.id) for row in rows], 0
    named = {normalize_path(Path(path)) for path in paths}
    chosen = [int(row.id) for row in rows if str(row.normalized_path) in named]
    return chosen, len(named) - len(chosen)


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
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> dict[str, Any]:
        if paths is not None and not 1 <= len(paths) <= MAX_NAMED_PATHS:
            raise ValueError(f"paths names 1-{MAX_NAMED_PATHS:,} files.")
        if limit is not None and (isinstance(limit, bool) or not 1 <= int(limit) <= 1_000_000):
            raise ValueError("limit is 1-1,000,000 files.")
        ids, not_outdated = select_targets(self._factory, paths=paths)
        outdated = len(ids)
        if limit is not None:
            ids = ids[: int(limit)]
        base: dict[str, Any] = {
            "outdated": outdated,
            "selected": len(ids),
            "named_not_outdated": not_outdated,
            "audit_version": AUDIT_VERSION,
            "chunk_size": CHUNK,
            "media_changed": False,
        }
        if count_only:
            return {
                "read_only": True,
                **base,
                "next_step": (
                    f"Run {OPERATION} (best as an operation run) to check these files again."
                    if ids
                    else None
                ),
            }
        return {**base, **self._check(ids, is_cancelled=is_cancelled, progress=progress)}

    def _writes_running(self) -> bool:
        registry = self._service.activity
        desktop = getattr(self._service, "desktop_writes_running", None)
        return registry.media_writes_in_flight() > 0 or bool(callable(desktop) and desktop())

    def _check(
        self,
        ids: Sequence[int],
        *,
        is_cancelled: Callable[[], bool] | None,
        progress: Progress | None,
    ) -> dict[str, Any]:
        auditor = AudioIntegrityAuditService(self._factory)
        total = len(ids)
        outcomes: Counter[str] = Counter()
        failures: list[dict[str, Any]] = []
        done = 0
        write_waits = 0
        stop_reason: str | None = None
        started = time.monotonic()

        def cancelled() -> bool:
            return is_cancelled is not None and bool(is_cancelled())

        def report(text: str) -> None:
            if progress is not None:
                progress(done, total, text)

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

        report(f"Checking {total:,} file(s) again with today's integrity audit.")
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
                outcomes["left_the_library"] += len(chunk) - len(ordered)
                done += len(chunk) - len(ordered)
                for record, future in zip(
                    ordered, [pool.submit(audit, record) for record in ordered], strict=True
                ):
                    try:
                        result = future.result()
                    except Exception as error:  # one file's surprise is its outcome
                        done += 1
                        outcomes["failed"] += 1
                        if len(failures) < MAX_LISTED_FAILURES:
                            failures.append({"path": str(record.path), "reason": str(error)[:300]})
                        continue
                    if result is None:
                        continue
                    done += 1
                    outcomes[self._save(auditor, record, result)] += 1
                    report(f"Checked {done:,} of {total:,} files.")
                report(f"Checked {done:,} of {total:,} files.")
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
            "write_waits": write_waits,
            "elapsed_seconds": round(elapsed, 3),
            "seconds_per_file": round(elapsed / done, 4) if done else None,
            "next_step": (
                f"Continue {OPERATION} to check the remaining files."
                if done < total
                else "Library > State > Checked by an older version lists any file that could "
                "not be checked now."
                if checked < total
                else None
            ),
        }

    @staticmethod
    def _save(
        auditor: AudioIntegrityAuditService, record: InventoryRecord, result: AudioIntegrityResult
    ) -> str:
        """Save today's verdict (only the findings; never the media) and name the outcome."""

        codes = {finding.code for finding in result.findings}
        if UNREACHABLE_CODE in codes:
            return "unreachable"  # nothing saved: its storage did not answer
        if codes & _CHANGED or not auditor.persist(record, result):
            return "changed_since_scan"  # left for the next scan
        return result.state


__all__ = [
    "CHUNK",
    "OPERATION",
    "WORKERS",
    "IntegrityRecheckRuns",
    "count_outdated",
    "select_targets",
]
