"""When a start-up count of the recovery folder stops, and how that is said (0.8.63).

The desktop (``ui/recovery_count.py``) and the automation API server
(``automation/recovery_count_start.py``) each count the recovery folder soon after they start,
so their first write's check finds figures instead of waiting for a whole count. Each count stops
cleanly at its next folder (a walk in a child process is ended at once) when its owner goes away
or a deploy begins (:class:`RecoveryCountStop`), and what was counted before stays.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from beatneat.application.upgrade_reservation import UpgradeReservationStore

# How often (s) a running count looks for a deploy's restart reservation (one file's metadata).
DEPLOY_POLL_SECONDS: Final = 2.0

STOPPED_CLOSING: Final = "closing"
STOPPED_DEPLOY: Final = "deploy"
STOPPED_DRAIN: Final = "drain"
STOPPED_SHUTDOWN: Final = "shutdown"


class RecoveryCountStop:
    """When a count of the recovery folder stops (any thread may ask; no GUI work).

    Called with no arguments it answers whether the count should stop now: its owner stopped it
    (:meth:`stop`) or is gone (``gone``, said as ``gone_reason``), or a deploy has begun (the
    automation server's restart reservation in the data folder, looked at every
    :data:`DEPLOY_POLL_SECONDS`). :attr:`reason` says which stopped it last."""

    def __init__(
        self,
        gone: Callable[[], bool],
        data_dir: Path | None,
        *,
        gone_reason: str = STOPPED_CLOSING,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._gone = gone
        self._gone_reason = gone_reason
        self._reservation = None if data_dir is None else UpgradeReservationStore(data_dir)
        self._clock = clock
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._deploy_seen_at: float | None = None
        self._deploy_pending = False
        self.reason: str | None = None

    def stop(self, reason: str = STOPPED_CLOSING) -> None:
        """Stop every count from now on (the owner is closing)."""

        self.reason = reason
        self._stopped.set()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def __call__(self) -> bool:
        if self._stopped.is_set():
            return True
        if self._gone():
            self.reason = self.reason or self._gone_reason
            return True
        if self._deploy_begun():
            self.reason = STOPPED_DEPLOY
            return True
        return False

    def _deploy_begun(self) -> bool:
        if self._reservation is None:
            return False
        now = self._clock()
        with self._lock:
            seen = self._deploy_seen_at
            if seen is not None and 0 <= now - seen < DEPLOY_POLL_SECONDS:
                return self._deploy_pending
            self._deploy_seen_at = now
        pending = self._reservation.pending()
        with self._lock:
            self._deploy_pending = pending
        return pending


def stopped_text(reason: str | None) -> str:
    """What a stopped count says (Settings' backup usage, the server's status reads)."""

    if reason == STOPPED_DEPLOY:
        return "Counting stopped: BeatNeat is being updated"
    if reason in {STOPPED_DRAIN, STOPPED_SHUTDOWN}:
        return "Counting stopped: the automation server is stopping"
    return "Counting stopped"


__all__ = [
    "DEPLOY_POLL_SECONDS",
    "STOPPED_CLOSING",
    "STOPPED_DEPLOY",
    "STOPPED_DRAIN",
    "STOPPED_SHUTDOWN",
    "RecoveryCountStop",
    "stopped_text",
]
