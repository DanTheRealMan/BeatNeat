"""Keep Navidrome up to date after writes (0.8.67).

Nothing is queued per write. Our own file journals say what Navidrome hasn't read: every
committed change after the positions its last proven scan covered (``db/navidrome_scan_state``).
One thread per database asks for one scan of everything soon after the last write and waits for
the proof that it ran (``application/navidrome_scans``). A crash, a closed window or a server
that is away loses nothing: the next scan covers it, in whichever program holds writing.

``media_servers.navidrome.scan`` (**Scan now**) does the same at once. It asks again after a
scan problem too, for a drive that has just been connected.
"""

from __future__ import annotations

import logging
import threading
import time
import weakref
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.home_overview import plural
from beatneat.application.media_server_health import save_media_server_health
from beatneat.application.media_server_settings import navidrome_reads_first
from beatneat.application.navidrome_scans import NavidromeScanWorker
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.media_server_follow_up import server_scope
from beatneat.db.navidrome_moves import (
    SongKey,
    moved_paths_since,
    removed_copies,
    tagged_since,
)
from beatneat.db.navidrome_scan_state import (
    InvalidScanState,
    ScanSnapshot,
    read_scan_snapshot,
    waiting_changes,
)
from beatneat.db.writer_lease import started_lease

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from beatneat.application.media_server_settings import NavidromeConnection
    from beatneat.config import UserSettings
    from beatneat.db.engine import SessionFactory
    from beatneat.providers.media_server_navidrome import NavidromeClient

_LOG = logging.getLogger(__name__)
SCAN: Final = "media_servers.navidrome.scan"
# Soon after the last write, and at the latest this long after the first one of a long run.
QUIET_SECONDS: Final = 15.0
LONGEST_SECONDS: Final = 180.0
_IDLE_SECONDS: Final = 300.0
# How long files that should move wait for a scan before they stay where they are.
PATIENCE_SECONDS: Final = 120.0
# What Home and Settings show for the reason the last attempt ended with.
_HEALTH: Final = {
    "busy": "waiting",
    "unconfirmed": "waiting",
    "unreachable": "not_answering",
    "connection": "not_configured",
    "scan_error": "scan_problem",
    "evidence": "failed",
}
_FOLLOWERS: weakref.WeakKeyDictionary[Engine, _Follower] = weakref.WeakKeyDictionary()
_FOLLOWERS_LOCK = threading.Lock()


class NavidromeOperations:
    """Navidrome's scans for one database: after writes, and on request."""

    def __init__(
        self,
        factory: SessionFactory,
        settings: Callable[[], UserSettings],
        connect: Callable[[NavidromeConnection], NavidromeClient],
        *,
        health_data_directory: Path | None = None,
        worker: NavidromeScanWorker | None = None,
    ) -> None:
        self._factory = factory
        self._settings = settings
        self._health = health_data_directory
        self.worker = worker or NavidromeScanWorker(factory, self._connection, connect)

    def _connection(self) -> NavidromeConnection:
        return self._settings().media_server_navidrome

    def enabled(self) -> bool:
        return self._connection().enabled

    # ---- after a write -----------------------------------------------------------------------
    def follow_write(self) -> dict[str, Any]:
        """A write finished. No database write and no network here: wake the thread."""

        if not self.enabled():
            return {"status": "disabled"}
        self._wake(QUIET_SECONDS)
        return {
            "status": "waiting",
            "message": "Navidrome reads the changes after the last write.",
        }

    def start(self) -> None:
        """This program now holds writing: catch up on what an earlier one left."""

        try:
            if self.enabled():
                # A move into a folder that was being read again when the last program ended
                # looks at Navidrome's status first.
                self.worker.resume_move_guard()
                self._wake(QUIET_SECONDS)
        except Exception:  # a database that is being restored, or settings that can't be read
            _LOG.warning("Navidrome's scans could not start.", exc_info=True)

    def stop(self, *, timeout: float = 5.0) -> bool:
        """Writing ends here. An attempt in progress stops without advancing anything."""

        with _FOLLOWERS_LOCK:
            follower = _FOLLOWERS.pop(self._factory.kw["bind"], None)
        return follower is None or follower.close(timeout)

    def _wake(self, quiet: float) -> None:
        engine = self._factory.kw["bind"]
        # Only a program that keeps writing for longer follows up. A single command leaves the
        # change in the journals, for the program that takes writing next.
        if started_lease(engine) is None:
            return
        with _FOLLOWERS_LOCK:
            follower = _FOLLOWERS.get(engine)
            if follower is None or not follower.is_alive():
                follower = _FOLLOWERS[engine] = _Follower(self)
                follower.start()
        follower.wake(quiet)

    def attempt(self, cancelled: Callable[[], bool]) -> dict[str, Any]:
        """One attempt, when something waits and its pause has passed (the follower's)."""

        return self._report(self.worker.scan(cancelled=cancelled))

    # ---- on request --------------------------------------------------------------------------
    def scan_now(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Scan now: one scan of everything and its proof, whatever the last attempt said."""

        if progress is not None:
            progress(0, 1, "Waiting for Navidrome to finish its scan")

        def answer(state: str) -> None:
            if progress is not None:
                progress(
                    0,
                    1,
                    {
                        "before": "Waiting for Navidrome before requesting the scan",
                        "idle": "Navidrome reports no scan running",
                        "running": "Navidrome reports a scan running",
                        "failed": "Navidrome reports a scan problem",
                    }.get(state, "Waiting for Navidrome to confirm the scan"),
                )

        result = self._report(
            self.worker.scan(
                force=True, wait=True, cancelled=is_cancelled or (lambda: False), report=answer
            )
        )
        if progress is not None and result["status"] == "proven":
            progress(1, 1, "Navidrome finished its scan")
        return result

    # ---- before a file moves -----------------------------------------------------------------
    def read_before_moving(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        patience: float = PATIENCE_SECONDS,
    ) -> str | None:
        """Let Navidrome read every change written so far. None once it has (or is off), else why
        not. A song whose tags and place both change between two of its scans loses its plays."""

        waiting = self.waiting()
        if waiting["status"] in {"disabled", "no_changes"}:
            return None
        if not waiting["change_count"]:  # not set up yet, or its positions can't be read
            return str(waiting["message"])
        end = time.monotonic() + patience

        def stopped() -> bool:
            return (is_cancelled is not None and is_cancelled()) or time.monotonic() >= end

        result = self._report(self.worker.scan(force=True, wait=True, cancelled=stopped))
        if result["status"] == "proven":
            return None
        if result["status"] == "stopped":
            return "Navidrome hasn't finished reading the last changes."
        return str(result.get("message") or "Navidrome hasn't read the last changes.")

    def read_tags_first(
        self, paths: Iterable[Path], *, patience: float = PATIENCE_SECONDS
    ) -> str | None:
        """The same, only when these files got new tags since Navidrome last looked."""

        return self._read_first(paths, tagged_since, patience)

    def unread_moves(self, paths: Iterable[Path]) -> frozenset[Path]:
        """Which selected paths still need a scan, without contacting the server."""
        connection = self._connection()
        if not connection.enabled:
            return frozenset()
        selected = {normalize_path(p): p for p in paths if navidrome_reads_first(connection, p)}
        if not selected:
            return frozenset()
        if connection.url:
            with suppress(InvalidScanState, KeyError, TypeError, ValueError):
                snapshot = read_scan_snapshot(
                    self._factory, server_scope("navidrome", connection.url), include_events=False
                )
                return frozenset(
                    selected[key]
                    for path in moved_paths_since(self._factory, snapshot)
                    if (key := normalize_path(path)) in selected
                )
        # Missing evidence for a configured library cannot prove a safe write.
        return frozenset(selected.values())

    def read_moves_first(
        self,
        paths: Iterable[Path],
        *,
        patience: float = PATIENCE_SECONDS,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        before_undo: bool = False,
    ) -> str | None:
        """Require evidence of the last move before the song gets a new identity."""
        selection = tuple(paths)
        waiting = self.unread_moves(selection)
        cancelled = is_cancelled or (lambda: False)
        if not waiting:
            connection = self._connection()
            if (
                before_undo
                and any(navidrome_reads_first(connection, p) for p in selection)
                and not self.worker.answering(cancelled)
            ):
                return "Navidrome isn't answering. Try Undo again when it answers."
            return None
        count = plural(len(waiting), "song")
        start = time.monotonic()
        last = -1

        def check() -> bool:
            nonlocal last
            elapsed = int(time.monotonic() - start)
            if progress is not None and elapsed != last:
                last = elapsed
                progress(
                    elapsed,
                    max(1, int(patience)),
                    f"Waiting for Navidrome to read the move for {count}.",
                )
            return cancelled()

        check()
        problem = self.read_before_moving(is_cancelled=check, patience=patience)
        if cancelled():
            return "Stopped before changing the tags."
        if problem is None and not self.unread_moves(selection):
            return None
        return (
            f"Navidrome hasn't read the move yet. Still waiting for {count}. "
            f"{problem or 'The last scan did not cover this move.'} "
            "Try again after Navidrome finishes scanning."
        )

    def _read_first(
        self,
        paths: Iterable[Path],
        changed: Callable[[SessionFactory, ScanSnapshot, Callable[[str], bool]], bool],
        patience: float,
    ) -> str | None:
        connection = self._connection()
        if not connection.enabled or not connection.url:
            return None
        names = {normalize_path(path) for path in paths if navidrome_reads_first(connection, path)}
        if not names:
            return None
        with suppress(InvalidScanState, KeyError, TypeError, ValueError):
            # What can't be read is treated as changed.
            observed = read_scan_snapshot(
                self._factory, server_scope("navidrome", connection.url), include_events=False
            )
            if not changed(self._factory, observed, lambda path: normalize_path(path) in names):
                return None
        return self.read_before_moving(patience=patience)

    def removed_copies(self, songs: Mapping[Path, SongKey | None]) -> frozenset[Path]:
        """Songs whose plays can go to a removed file with the same tags when they move."""

        connection = self._connection()
        if not connection.enabled or not songs:
            return frozenset()
        return removed_copies(
            self._factory, songs, lambda path: navidrome_reads_first(connection, path)
        )

    # ---- what waits --------------------------------------------------------------------------
    def waiting(self) -> dict[str, Any]:
        """How many committed changes Navidrome hasn't read yet, and why. No network."""

        connection = self._connection()
        if not connection.enabled:
            return {"status": "disabled", "change_count": 0}
        if not connection.url or not connection.username or not connection.mappings:
            return {
                "status": "not_configured",
                "change_count": 0,
                "message": "Complete Navidrome's address, user and folder mappings in Settings.",
            }
        try:
            count, state = waiting_changes(self._factory, server_scope("navidrome", connection.url))
        except InvalidScanState:
            return {"status": "waiting", "change_count": 0, **self.worker.problem("evidence")}
        document: dict[str, Any] = {
            "status": "waiting" if count else "no_changes",
            "change_count": count,
            "last_proven_at": state.proven_at,
        }
        if state.problem:
            document |= self.worker.problem(state.problem)
            document["next_attempt_at"] = state.next_attempt_at
        elif count:
            document["message"] = waiting_words(count)
        else:
            document["message"] = (
                "Navidrome has read every change."
                if state.covered is not None
                else "Navidrome hasn't finished a scan for BeatNeat yet."
            )
        return document

    def _report(self, result: dict[str, object]) -> dict[str, Any]:
        """Keep the outcome for Home. It never changes the result."""

        try:
            if self._health is not None and result["status"] in {"proven", "current", "waiting"}:
                reason = str(result.get("reason") or "")
                count = 0 if result["status"] == "proven" else self.waiting()["change_count"]
                state = _HEALTH.get(reason, "waiting" if count else "ok")
                outcome = {"status": state, "waiting": count}
                save_media_server_health(self._health, self._settings(), {"navidrome": outcome})
        except Exception:  # nosec B110 # the saved health is advisory
            _LOG.debug("Navidrome's state for Home could not be saved.", exc_info=True)
        return dict(result)


def waiting_words(count: int) -> str:
    return f"Navidrome hasn't read {plural(count, 'change')} yet."


class _Follower(threading.Thread):
    """One per database in the program that holds writing. Ends with its writer lease."""

    def __init__(self, operations: NavidromeOperations) -> None:
        super().__init__(name="navidrome-scans", daemon=True)
        self._operations = operations
        self._engine: Engine = operations._factory.kw["bind"]
        self._changed = threading.Condition()
        self._first: float | None = None
        self._due: float | None = None
        self._ended = threading.Event()

    def wake(self, quiet: float) -> None:
        now = time.monotonic()
        with self._changed:
            if self._first is None:
                self._first = now
            self._due = min(now + quiet, self._first + LONGEST_SECONDS)
            self._changed.notify_all()

    def close(self, timeout: float) -> bool:
        self._ended.set()
        with self._changed:
            self._changed.notify_all()
        if self is threading.current_thread():
            return True
        self.join(timeout)
        return not self.is_alive()

    def _lease_ended(self) -> bool:
        return started_lease(self._engine) is None

    def run(self) -> None:
        failures = 0
        while not self._ended.is_set():
            with self._changed:
                remaining = _IDLE_SECONDS if self._due is None else self._due - time.monotonic()
                if self._due is None or remaining > 0:
                    self._changed.wait(min(remaining, _IDLE_SECONDS))
                    if self._lease_ended():
                        return
                    continue
                # A write from here on asks for the next scan.
                self._first = self._due = None
            retry: float | None = None
            try:
                result = self._operations.attempt(self._ended.is_set)
                retry = _IDLE_SECONDS if result["status"] == "stopped" else result.get("retry_in")
                failures = 0
            except Exception:
                _LOG.warning("A Navidrome scan attempt ended unexpectedly.", exc_info=True)
                failures += 1
                retry = min(_IDLE_SECONDS * failures, 3600.0)
            if retry is not None:
                with self._changed:
                    due = time.monotonic() + float(retry)
                    self._due = due if self._due is None else min(self._due, due)


__all__ = ["LONGEST_SECONDS", "QUIET_SECONDS", "SCAN", "NavidromeOperations", "waiting_words"]
