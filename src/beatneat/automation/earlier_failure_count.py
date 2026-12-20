"""One path-free observation per server, after it can answer and has finished recovery."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from datetime import UTC, datetime
from threading import Event, Thread
from typing import Any

from beatneat.db.engine import SessionFactory


class EarlierFailureCount:
    def __init__(
        self,
        factory: SessionFactory,
        *,
        ready: Callable[[], bool],
        writable: Callable[[], bool],
    ) -> None:
        self._factory = factory
        self._ready = ready
        self._writable = writable
        self._closing = Event()
        self._state: dict[str, Any] = {"state": "waiting"}
        self._thread = Thread(target=self._run, name="earlier-failures", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._closing.set()
        # A database query may still be unwinding. Bound the wait on shutdown.
        self._thread.join(timeout=0.5)

    def document(self) -> dict[str, Any]:
        # The worker replaces the whole snapshot. A status read never waits for it.
        return deepcopy(self._state)

    def _cancelled(self) -> bool:
        return self._closing.is_set() or not self._writable()

    def _run(self) -> None:
        try:
            while not self._closing.wait(0.25):
                if self._ready() and self._writable():
                    break
            else:
                return
            from beatneat.db.earlier_failures import count_earlier_failures

            self._state = {"state": "counting"}
            counts = count_earlier_failures(self._factory, cancelled=self._cancelled)
            if self._cancelled():
                raise InterruptedError
            total = sum(counts.values())
            status = "No earlier failures to check."
            if total == 1:
                status = "1 earlier failure. Check it in Activity."
            elif total:
                status = f"{total:,} earlier failures. Check them in Activity."
            self._state = {
                "state": "done",
                "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "total": total,
                "counts": counts,
                "status": status,
            }
        except InterruptedError:
            self._state = {"state": "stopped"}
        except Exception:
            # Do not expose paths from a failed read or affect the writer's recovery state.
            self._state = {"state": "failed"}


def run_check(
    factory: SessionFactory,
    *,
    limit: int,
    offset: int,
    is_cancelled: Callable[[], bool],
    progress: Callable[[int, int, str], None],
    checkpoint: Mapping[str, Any] | None,
    save_checkpoint: Callable[[dict[str, Any]], None],
    restart_count: Callable[[], None],
) -> dict[str, Any]:
    """The user explicitly submitted a long read. Keep counts and position only."""
    from beatneat.application.earlier_failures import (
        EarlierFailure,
        check_earlier_failures,
        empty_counts,
    )

    counts = empty_counts()
    previous = 0
    if checkpoint:
        saved = checkpoint.get("counts")
        checked = checkpoint.get("checked")
        if (
            isinstance(saved, dict)
            and type(checked) is int
            and 0 <= checked <= limit
            and all(type(saved.get(k)) is int and 0 <= saved[k] <= checked for k in counts)
        ):
            previous = checked
            counts.update({k: saved[k] for k in counts})
        else:
            restart_count()

    def record(done: int, total: int, row: EarlierFailure | None) -> None:
        if row is not None:
            counts[row.finding] += 1
        if done:
            save_checkpoint({"checked": previous + done, "counts": dict(counts)})
        progress(previous + done, previous + total, "Checking earlier failures")

    cancelled = False
    checked = previous
    if previous < limit:
        try:
            report = check_earlier_failures(
                factory,
                limit=limit - previous,
                offset=offset + previous,
                cancelled=is_cancelled,
                progress=record,
            )
            checked += report.checked
            cancelled = report.cancelled
        except InterruptedError:
            cancelled = True
        except Exception:
            # An OS or database error can itself contain a file name.
            raise RuntimeError("The check of earlier failures could not finish.") from None
    return {
        "checked": checked,
        "counts": counts,
        "total": sum(counts.values()),
        "cancelled": cancelled,
        "media_changed": False,
    }
