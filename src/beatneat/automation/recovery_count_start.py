"""The automation API server's start-up count of the recovery folder (0.8.63).

The recovery folder's figures live in each process, so a freshly started server had none, and its
first write's capacity check walked the whole folder first (production's NAS folder: 176,482
folders, about 107 s with 0.8.63's lanes, 274 s before). Every deploy restarts the server.

:class:`ServerRecoveryCount` counts it once, :data:`START_DELAY_SECONDS` after the server starts
(never during start-up), in a child process at below-normal priority on Windows, through the same
single-flight walk the checks use (``AutomationService.warm_recovery_figures``). The first write's
check then waits for that walk or reuses its figures under the existing rule, instead of walking
again. It stops cleanly at its next folder (the child is ended) when:

* the server drains (a desktop taking over writing, a restart for an update);
* a deploy begins (``server-restart-pending.json`` in the data folder);
* the server shuts down (:meth:`ServerRecoveryCount.close`).

``system.activity`` > ``recovery_usage`` > ``start_up_count`` says what it is doing in plain words
("Counting the recovery folder… 12,400 files so far", "Counting stopped: BeatNeat is being
updated"), and each folder's ``last_background_walk`` says the same of a stopped walk.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from beatneat.application.recovery_capacity import (
    recovery_usage_state,
    recovery_walk_counts,
    recovery_walk_in_flight,
)
from beatneat.application.recovery_count import (
    STOPPED_DRAIN,
    STOPPED_SHUTDOWN,
    RecoveryCountStop,
    stopped_text,
)

# How long (s) after the server starts its count begins: after its start-up recovery, the
# statistics refresh and Review's warming, before anyone is likely to ask for a write.
START_DELAY_SECONDS: Final = 15.0
# 0.8.63 (T1005 finding 11): once stopped, how long (s) the count waits for its own walk to end
# (the walk stops at its next folder, a child process is ended at once), and how long the
# server's shutdown waits for the count before it tears the service down.
OWNED_STOP_WAIT_SECONDS: Final = 2.0
CLOSE_WAIT_SECONDS: Final = 3.0


class ServerRecoveryCount:
    """One server's start-up count of the recovery folder (see the module)."""

    def __init__(self, service: Any, *, delay_seconds: float = START_DELAY_SECONDS) -> None:
        self._service = service
        self._delay = delay_seconds
        self._closing = threading.Event()
        readiness = getattr(service, "writer_readiness", None)
        paths = getattr(service, "paths", None)
        self.stop = RecoveryCountStop(
            lambda: bool(getattr(readiness, "draining", False)),
            getattr(paths, "data_dir", None),
            gone_reason=STOPPED_DRAIN,
        )
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {"state": "waiting", "status": "Counting soon after start"}
        self._root: Path | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the count's thread (it waits :data:`START_DELAY_SECONDS` first)."""

        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="mp3-cleaner-recovery-count", daemon=True
        )
        self._thread.start()

    def close(self, *, wait_seconds: float = 0.0) -> None:
        """The server is shutting down: the count stops at its next folder, none starts.
        0.8.63 (T1005 finding 11): ``wait_seconds`` bounds the wait for the count (and the walk it
        owns) to end, so the server's teardown follows it (``CLOSE_WAIT_SECONDS``)."""

        self._closing.set()
        self.stop.stop(STOPPED_SHUTDOWN)
        if wait_seconds > 0:
            self.join(wait_seconds)

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def state(self) -> dict[str, Any]:
        """What the count is doing, for ``system.activity`` (no I/O)."""

        with self._lock:
            state = dict(self._state)
            root = self._root
        if state.get("state") == "counting" and root is not None:
            counted = recovery_walk_counts(root)
            if counted is not None and counted[1] is not None:
                state["status"] = f"Counting the recovery folder… {counted[1]:,} files so far"
                state["counted_so_far"] = {"folders": counted[0], "files": counted[1]}
        return state

    def _set(self, **values: Any) -> None:
        with self._lock:
            self._state = {**values, "at": datetime.now(UTC).isoformat(timespec="seconds")}

    def _run(self) -> None:
        if self._closing.wait(self._delay) or self.stop():
            self._set(state="stopped", status=stopped_text(self.stop.reason))
            return
        started = time.monotonic()
        try:
            settings = self._service._settings()
            if not settings.backup_directory:
                self._set(state="skipped", status="No backup directory to count")
                return
            self._root = Path(settings.backup_directory).expanduser().absolute()
            self._set(state="counting", status="Counting the recovery folder…")
            warmed = self._service.warm_recovery_figures(cancelled=self.stop, in_child_process=True)
            if warmed is None:
                self._set(state="skipped", status="Every write counts the folder itself")
                return
            if warmed.get("status") in {"started", "walk_in_flight"} and not self._wait_for_walk(
                self._root, owned=warmed.get("status") == "started"
            ):
                seconds = round(time.monotonic() - started, 1)
                self._set(state="stopped", status=stopped_text(self.stop.reason), seconds=seconds)
                return
            self._finish(warmed, started)
        except Exception as error:  # the next write's own check counts, as before
            self._set(state="failed", status="Counting failed", error=str(error)[:300])

    def _wait_for_walk(self, root: Path, *, owned: bool) -> bool:
        """Until the walk ends (at most an hour); False when the count stopped first.

        0.8.63 (T1005 finding 11): once the count is stopped (a drain, a deploy, the shutdown), a
        walk it does not own (another caller's, with its own stop) is left at once; its own walk
        ends at its next folder (its child process is ended) and is waited for at most
        :data:`OWNED_STOP_WAIT_SECONDS`. Before, it waited up to an hour on another caller's
        walk after the server was told to stop."""

        deadline = time.monotonic() + 3600.0
        stopped_at: float | None = None
        while recovery_walk_in_flight(root) and time.monotonic() < deadline:
            if self.stop():
                if not owned:
                    return False
                now = time.monotonic()
                if stopped_at is None:
                    stopped_at = now
                elif now - stopped_at > OWNED_STOP_WAIT_SECONDS:
                    return False
                time.sleep(0.05)
                continue
            self._closing.wait(0.1)
        return True

    def _finish(self, warmed: dict[str, object], started: float) -> None:
        root = self._root
        state = next(iter(recovery_usage_state(root)), {}) if root is not None else {}
        last = state.get("last_background_walk")
        seconds = round(time.monotonic() - started, 1)
        if isinstance(last, dict) and last.get("stopped"):
            self._set(state="stopped", status=str(last.get("status")), seconds=seconds)
        elif self.stop.stopped:
            self._set(state="stopped", status=stopped_text(self.stop.reason), seconds=seconds)
        elif isinstance(last, dict) and last.get("ok") is False:
            self._set(state="failed", status="Counting failed", error=last.get("error"))
        else:
            files = state.get("file_count")
            self._set(
                state="done",
                status=(
                    "Counted the recovery folder"
                    if not isinstance(files, int)
                    else f"Counted the recovery folder: {files:,} files"
                ),
                seconds=seconds,
                warm_up=warmed.get("status"),
            )


__all__ = [
    "CLOSE_WAIT_SECONDS",
    "OWNED_STOP_WAIT_SECONDS",
    "START_DELAY_SECONDS",
    "ServerRecoveryCount",
]
