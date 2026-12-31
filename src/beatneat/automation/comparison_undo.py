"""Undo for "Use this file from now on" on *Files that changed by themselves* (0.9.10).

The decision replaces a track's comparison record: BeatNeat then compares with the present file.
Since 0.9.10 the earlier record is kept (``db/comparison_decisions``), and this Undo brings it
back: the result shows again as it did before the decision, and the next check compares with the
earlier record. No music file is read whole or changed.

It is refused, per file and with the reason, when the file or its record changed since: the
record must still be the one the decision made, and the file must have the size and date that
were agreed to. A change that keeps both is not lost: the next check compares every byte with the
earlier record that came back. Decisions made before 0.9.10 kept no earlier record: no Undo.

The confirmation binds the exact decisions of the preview. Each one can be undone once, so it is
of no use afterwards; after a Pause it still names the decisions that are left.
"""

from __future__ import annotations

import hashlib
import os
import stat
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.automation.writer_permit import WriterPermitRefused
from beatneat.db import comparison_decisions as db
from beatneat.db.write_lock_wait import WriteLockWait

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PREVIEW: Final = "library.changed_files.undo.preview"
EXECUTE: Final = "library.changed_files.undo.execute"
NO_UNDO: Final = "This decision has no Undo. It was made before BeatNeat kept the earlier record."
REFUSALS: Final[Mapping[str, str]] = {
    "already_undone": "This decision was already undone.",
    "gone": "The file is no longer in the Library.",
    "newer_result": (
        "A later check or decision has a newer result for this file. That result stays."
    ),
    "file_changed": "The file was saved again after this decision. Its record stays.",
    "not_scanned": (
        "The Library still has the file from before it was saved. Scan it, then undo again."
    ),
    "unreadable": "The file can't be read now. Its record stays. Try again later.",
}
CHANGED: Final = (
    "The files or their records changed since the preview. Nothing was changed. "
    "Preview the Undo again."
)
NOTHING: Final = "Nothing of this decision can be undone now."
UNKNOWN: Final = "No such decision with an Undo was found."
_LISTED: Final = 100
_MAX_CHOSEN: Final = 500
_MAX_ID: Final = 2**63 - 1

type Progress = Callable[[int, int, str], None]


def _date(value: int) -> str:
    return datetime.fromtimestamp(value / 1e9, UTC).isoformat()


def _refusal(row: Mapping[str, Any]) -> str | None:
    """Why the decision can't be undone, from the database alone."""

    if row["undo_id"] is not None:
        return "already_undone"
    if row["path"] is None or row["status"] == "unavailable":
        return "gone"
    if not row["stands"] or row["outcome"] not in ("accepted", "same"):
        return "newer_result"
    if (row["scan_size"], row["scan_time"]) != (row["size_bytes"], row["modified_time_ns"]):
        # An older date is the file as the last scan saw it, before the accepted save.
        older = row["scan_time"] < row["modified_time_ns"]
        return "not_scanned" if older else "file_changed"
    return None


def _on_disk(row: Mapping[str, Any]) -> str | None:
    """Whether the accepted file is still there, as the comparison looks at it (no link)."""

    try:
        found = os.lstat(row["path"])
    except (OSError, ValueError):
        return "unreadable"
    if not stat.S_ISREG(found.st_mode):
        return "unreadable"
    if (found.st_size, found.st_mtime_ns) != (row["size_bytes"], row["modified_time_ns"]):
        return "file_changed"
    return None


def _document(row: Mapping[str, Any], results: Mapping[str, str]) -> dict[str, Any]:
    return {
        "decision": row["decision_id"],
        "path": row["path"] or row["decided_path"],
        "decided_at": _date(row["decided_at_ns"]),
        "earlier_outcome": row["earlier_outcome"],
        "earlier_result": results[row["earlier_outcome"]],
    }


def check_selection(operation: str, values: Mapping[str, Any]) -> None:
    """The arguments of either operation, before any work and before a run is queued."""

    execute = operation == EXECUTE
    if set(values) - {"run_id", "decisions", *(["confirmation_id"] if execute else [])}:
        raise ValueError("Choose one run of decisions or the decisions to undo.")
    run_id, decisions = values.get("run_id"), values.get("decisions")
    if run_id is not None and decisions is not None:
        raise ValueError("Choose one run of decisions or the decisions to undo.")
    if execute and run_id is None and decisions is None:
        raise ValueError("Choose one run of decisions or the decisions to undo.")
    if run_id is not None and not _hex(run_id, 32):
        raise ValueError("Choose a saved run of decisions.")
    if decisions is not None and (
        type(decisions) is not list
        or not 1 <= len(decisions) <= _MAX_CHOSEN
        or not all(type(item) is int and 0 < item <= _MAX_ID for item in decisions)
        or len(set(decisions)) != len(decisions)
    ):
        raise ValueError("Choose between 1 and 500 different decisions.")
    if execute and not _hex(values.get("confirmation_id"), 64):
        raise ValueError(CHANGED)


def _hex(value: object, length: int) -> bool:
    return (
        isinstance(value, str) and len(value) == length and not set(value) - set("0123456789abcdef")
    )


class ComparisonUndo:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._factory = service.session_factory

    def _rows(
        self, run_id: str | None, decisions: Sequence[int] | None
    ) -> Iterator[dict[str, Any]]:
        pages = db.decisions(self._factory, run_id=run_id, ids=decisions or ())
        found = 0
        for page in pages:
            found += len(page)
            yield from page
        if not found or (decisions is not None and found != len(decisions)):
            raise ValueError(UNKNOWN)

    def preview(
        self, *, run_id: str | None = None, decisions: list[int] | None = None
    ) -> dict[str, Any]:
        """What the Undo would bring back; without a choice, of the newest run of decisions."""

        from beatneat.automation.changed_files import RESULTS

        check_selection(PREVIEW, {"run_id": run_id, "decisions": decisions})
        if run_id is None and decisions is None:
            newest = db.latest(self._factory)
            if newest is None:
                raise ValueError(UNKNOWN)
            run_id = newest["run_id"]
        digest = hashlib.sha256(EXECUTE.encode())
        items: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        count = 0
        reasons: Counter[str] = Counter()
        results: Counter[str] = Counter()
        for row in self._rows(run_id, decisions):
            code = _refusal(row)
            if code is None:
                digest.update(b"%d\n" % row["decision_id"])
                count += 1
                results[row["earlier_outcome"]] += 1
                if len(items) < _LISTED:
                    items.append(_document(row, RESULTS))
            else:
                reasons[code] += 1
                if len(refused) < _LISTED:
                    refused.append(
                        {**_document(row, RESULTS), "code": code, "message": REFUSALS[code]}
                    )
        return {
            "read_only": True,
            "run_id": run_id,
            "decisions": decisions,
            "count": count,
            "items": items,
            "earlier_results": dict(results),
            "refused": refused,
            "refused_count": reasons.total(),
            "refused_reasons": dict(reasons),
            "confirmation_id": digest.hexdigest() if count else None,
            "media_changed": False,
            "note": (
                "The earlier records come back. Each file's size and date are checked again first. "
                "No music file is changed."
            ),
        }

    def _confirmed(
        self, run_id: str | None, decisions: list[int] | None, confirmation_id: str
    ) -> tuple[int, int]:
        """The decisions the confirmation names, and how many of them were undone with it before
        a Pause. Anything else needs a new preview."""

        digest = hashlib.sha256(EXECUTE.encode())
        total = done = 0
        for row in self._rows(run_id, decisions):
            if row["undo_id"] == confirmation_id[:32]:
                done += 1
            elif _refusal(row) is not None:
                continue
            digest.update(b"%d\n" % row["decision_id"])
            total += 1
        if total == done:
            raise ValueError(NOTHING)
        if digest.hexdigest() != confirmation_id:
            raise ValueError(CHANGED)
        return total, done

    def execute(
        self,
        *,
        confirmation_id: str,
        run_id: str | None = None,
        decisions: list[int] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
        controls: Any = None,
    ) -> dict[str, Any]:
        """Bring the earlier records of the previewed decisions back, in short transactions."""

        from beatneat.automation.changed_files import RESULTS
        from beatneat.automation.tempo_key_batch import admit_writes

        check_selection(
            EXECUTE,
            {"run_id": run_id, "decisions": decisions, "confirmation_id": confirmation_id},
        )
        holds_lease = admit_writes(
            self._service, controls, "The Library writer is needed to undo this decision."
        )
        total, before = self._confirmed(run_id, decisions, confirmation_id)
        undo_id = confirmation_id[:32]
        wait = WriteLockWait()
        undone = 0
        reasons: Counter[str] = Counter()
        refused: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        stopped = False

        def refuse(row: Mapping[str, Any], code: str) -> None:
            reasons[code] += 1
            if len(refused) < _LISTED:
                refused.append({**_document(row, RESULTS), "code": code, "message": REFUSALS[code]})

        def flush() -> None:
            nonlocal undone
            if not pending:
                return
            with self._factory.begin() as session:
                wait.begin_immediate(session)
                if not holds_lease(session):
                    raise WriterPermitRefused("The Library writer changed.")
                done = db.undo(session, undo_id, pending, time.time_ns())
            for row in pending:
                if row["decision_id"] not in done:
                    refuse(row, "newer_result")
            undone += len(done)
            pending.clear()
            if progress is not None:
                progress(before + undone + reasons.total(), total, "")

        for row in self._rows(run_id, decisions):
            if _refusal(row) is not None:
                continue
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            code = _on_disk(row)
            if code is not None:
                refuse(row, code)
                continue
            pending.append(row)
            if len(pending) >= db.PAGE:
                flush()
        flush()
        refused_count = reasons.total()
        return {
            "status": "stopped"
            if stopped
            else "completed"
            if not refused_count
            else "partial"
            if undone + before
            else "failed",
            "run_id": run_id,
            "undone_count": before + undone,
            "refused": refused,
            "refused_count": refused_count,
            "refused_reasons": dict(reasons),
            "remaining_count": total - before - undone - refused_count if stopped else 0,
            "cancelled": stopped,
            "media_changed": False,
            "next_step": "Compare the files again to check them against their earlier records.",
        }


def decision_run(run_id: str | None) -> str:
    """The name an operation run's decision is kept under; a direct call gets its own."""

    return run_id if run_id is not None and _hex(run_id, 32) else uuid4().hex


def receipt(run_id: str | None, counts: Mapping[str, int]) -> dict[str, Any]:
    """The ``undo`` of a decision's result: where its Undo starts, once a file was accepted."""

    if run_id is None:
        return {}
    return {
        "undo": {"available": bool(counts.get("accepted")), "operation": PREVIEW, "run_id": run_id}
    }


def undo_note(decision: int | None) -> dict[str, Any]:
    """What a page of results says about the Undo of an accepted record."""

    return {"decision": decision, "message": None if decision is not None else NO_UNDO}


__all__ = [
    "EXECUTE",
    "NO_UNDO",
    "PREVIEW",
    "REFUSALS",
    "ComparisonUndo",
    "check_selection",
    "decision_run",
    "receipt",
    "undo_note",
]
