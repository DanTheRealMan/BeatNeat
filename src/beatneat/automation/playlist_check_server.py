"""The automation API server's checks of the whole library for new playlists (0.8.64).

Check for new playlists (``playlist_index_check_mode``) applies to the server as to the desktop
(``application/playlist_check.py``). :class:`ServerPlaylistChecks` looks at the schedule every
:data:`TICK_SECONDS` on a daemon thread and runs a due check there:

* only while the server is quiet: no write in flight and no operation run queued or running;
* it steps aside (as a pause, started again later) as soon as one starts, and an Apply of this
  process waiting for the playlist index makes it step aside at once;
* never beside another process's whole check (the index's claim; the desktop's, say);
* Network share: files read at once folders at a time.

The playlist check operations (``playlists.check.*``) read its state, start a check now, and
pause, continue or cancel it. A Pause holds: no scheduled check starts until Continue. It stops
for good at a drain, a deploy and the server's shutdown (:meth:`ServerPlaylistChecks.close`).
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.application.playlist_check import (
    CheckOutcome,
    CheckSchedule,
    check_mode,
    checks_enabled,
    run_whole_check,
)
from beatneat.application.playlist_index import playlist_index_for, progress_words
from beatneat.application.recovery_count import (
    STOPPED_DRAIN,
    STOPPED_SHUTDOWN,
    RecoveryCountStop,
)

TICK_SECONDS: Final = 30.0
CLOSE_WAIT_SECONDS: Final = 3.0


class ServerPlaylistChecks:
    """One server's schedule of whole checks, and the check that runs (see the module)."""

    def __init__(
        self,
        service: Any,
        *,
        tick_seconds: float = TICK_SECONDS,
        clock: Any = time.monotonic,
    ) -> None:
        self._service = service
        self._tick = tick_seconds
        self._clock = clock
        readiness = getattr(service, "writer_readiness", None)
        paths = getattr(service, "paths", None)
        self.stop = RecoveryCountStop(
            lambda: bool(getattr(readiness, "draining", False)),
            getattr(paths, "data_dir", None),
            gone_reason=STOPPED_DRAIN,
        )
        self.schedule = CheckSchedule(started=clock())
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._asked = False
        self._held = False
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._running = False
        self._done = 0
        self._total: int | None = None
        self._reason = ""
        self._last: dict[str, Any] | None = None
        self._thread: threading.Thread | None = None

    # -- the thread -----------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="mp3-cleaner-playlist-checks", daemon=True
        )
        self._thread.start()

    def close(self, *, wait_seconds: float = 0.0) -> None:
        """The server is shutting down: a running check pauses at its next answer (what it
        checked is kept) and none starts."""

        self.stop.stop(STOPPED_SHUTDOWN)
        self._wake.set()
        if wait_seconds > 0 and self._thread is not None:
            self._thread.join(wait_seconds)

    def _run(self) -> None:
        while not self.stop():
            self._wake.wait(self._tick)
            self._wake.clear()
            if self.stop():
                return
            try:
                self.look()
            except Exception as error:  # the next look tries again
                self._finish(CheckOutcome("failed", message=f"The playlist check failed: {error}"))

    def look(self) -> str | None:
        """One look at the schedule (the thread's, and tests'): the check it ran, if any."""

        settings = self._service._settings()
        with self._lock:
            asked = self._asked
            held = self._held
        if self.stop() or held or not checks_enabled(settings) or self.server_busy():
            return None
        index = playlist_index_for(self._service.session_factory)
        reason = "asked" if asked else None
        if reason is None:
            reason = self.schedule.due(
                check_mode(settings),
                now=self._clock(),
                whole_check_ns=index.whole_check_ns(),
                now_ns=time.time_ns(),
            )
        if reason is None:
            return None
        self._check(settings, reason)
        return reason

    def server_busy(self) -> bool:
        """A write is in flight or an operation run is queued or running here (0.9.7: not
        the background BPM, key and mood tag read, a low-priority read beside the check)."""

        activity = getattr(self._service, "activity", None)
        writes = getattr(activity, "writes_in_flight", None)
        if callable(writes) and writes(include_background=False):
            return True
        runs = getattr(getattr(self._service, "operation_runs", None), "live_run_count", None)
        return bool(callable(runs) and runs(include_background=False))

    def _check(self, settings: Any, reason: str) -> None:
        with self._lock:
            self._running = True
            self._asked = False
            self._done = 0
            self._total = None
            self._reason = reason
            self._pause.clear()
            self._cancel.clear()
        stepped_aside = [False]

        def paused() -> bool:
            if self._pause.is_set() or self.stop():
                return True
            if self.server_busy():
                stepped_aside[0] = True
                return True
            return False

        def progress(done: int, total: int | None) -> None:
            with self._lock:
                self._done = done
                self._total = total

        try:
            outcome = run_whole_check(
                self._service.session_factory,
                settings,
                cancelled=self._cancel.is_set,
                paused=paused,
                progress=progress,
            )
        finally:
            with self._lock:
                self._running = False
        if outcome.state == "paused" and not self._pause.is_set() and not self.stop():
            stepped_aside[0] = True
        if stepped_aside[0] and reason == "asked":
            # An asked check is asked again: it starts once the server is quiet.
            with self._lock:
                self._asked = True
        self._finish(outcome, stepped_aside=stepped_aside[0])

    def _finish(self, outcome: CheckOutcome, *, stepped_aside: bool = False) -> None:
        self.schedule.finished(outcome.state, now=self._clock())
        with self._lock:
            if outcome.state == "paused" and not stepped_aside and not self.stop():
                self._held = True
            self._last = {
                "state": "stepped_aside" if stepped_aside else outcome.state,
                "message": (
                    "The check stepped aside for other work and starts again when the server "
                    "is quiet."
                    if stepped_aside
                    else outcome.message
                ),
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
            }

    # -- the controls ---------------------------------------------------------------------------
    def check_now(self) -> dict[str, Any]:
        """Start a whole check at the next quiet moment (at once when the server is quiet)."""

        with self._lock:
            running = self._running
            if not running:
                self._asked = True
                self._held = False
        if not running:
            self._wake.set()
        return self.state()

    def pause(self) -> dict[str, Any]:
        """Pause the running check (what it checked is kept); no scheduled check starts until
        Continue."""

        with self._lock:
            self._held = True
            if self._running:
                self._pause.set()
        return self.state()

    def continue_(self) -> dict[str, Any]:
        """Go on after a Pause: the check starts again at the next quiet moment."""

        with self._lock:
            was_held = self._held
            self._held = False
            if was_held and not self._running:
                self._asked = True
        self._wake.set()
        return self.state()

    def cancel(self) -> dict[str, Any]:
        """End the running check and keep nothing it found this time (a held check is let go;
        the next scheduled check is a whole interval later)."""

        with self._lock:
            running = self._running
            self._held = False
            self._asked = False
            if running:
                self._cancel.set()
        if not running:
            self.schedule.finished("cancelled", now=self._clock())
        return self.state()

    def state(self) -> dict[str, Any]:
        """What the checks are doing, in plain words (no I/O)."""

        with self._lock:
            running = self._running
            pausing = self._pause.is_set() or self._cancel.is_set()
            held = self._held
            asked = self._asked
            done = self._done
            total = self._total
            last = None if self._last is None else dict(self._last)
        if self.stop.stopped or self.stop.reason:
            state, status = "stopped", "Playlist checks stopped with the server."
        elif running:
            state = "pausing" if pausing else "checking"
            status = (
                f"Checking every library folder for new playlists · {progress_words(done, total)}"
            )
        elif held:
            state, status = "paused", "The check for new playlists is paused; Continue goes on."
        elif asked:
            state, status = "waiting", "A check for new playlists starts when the server is quiet."
        else:
            state, status = "idle", "No check for new playlists is running."
        document: dict[str, Any] = {"state": state, "status": status}
        if running:
            document["folders_checked"] = done
            document["folders_to_check"] = total
        if last is not None:
            document["last_check"] = last
        return document


__all__ = ["CLOSE_WAIT_SECONDS", "TICK_SECONDS", "ServerPlaylistChecks"]
