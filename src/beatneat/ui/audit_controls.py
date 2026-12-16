"""Pause, Continue and Cancel for a running read-only audit (0.8.20; the words since 0.8.22).

A tool's audit can be paused, continued and cancelled; the controls say Pause, Continue and
Cancel (0.8.61: no Stop, never "Restart"). The Tools workspace's five-step page
(``ui/tool_run.py``) uses this bookkeeping (0.8.37: the Credits window and the windows built on
it retired onto the page; 0.8.62: Read cover facts is an operation run,
``ui/cover_facts_dialog``). ``AuditRun`` is Qt-free: the audit's cancellation (a
``threading.Event`` the worker reads), where it stands, and where a Continue goes on.

* **Pause** asks the audit to end its page at its next safe point (between two chunks of files,
  or at its next progress report). What it found so far stays listed, and the window says so;
  Continue goes on from the first file it did not read (``resume_offset``).
* **Continue** goes on after a Pause. A fresh audit from the first file is the audit button's
  normal job ("Audit"); it asks first when a paused audit could continue.
* **Cancel** ends it the same way, or a paused audit at once, and forgets where a Continue would
  go on: the next audit starts from the first file. What it listed stays visible until then.
  (Before 0.8.61, Stop ended it and kept the place for Continue: that is Pause now; ``stop`` is
  kept as Pause's alias.)

An audit whose operation cannot stop between files is paused at its next progress report
(``guard``): the page it was reading is set aside and a Continue reads that page again.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Final, Literal

AuditState = Literal[
    "idle", "running", "pausing", "stopping", "cancelling", "paused", "stopped", "finished"
]
PAUSE_TEXT: Final = "Pause"
CONTINUE_TEXT: Final = "Continue"
CANCEL_TEXT: Final = "Cancel"
# The audit button's text: a fresh audit from the first file.
AUDIT_TEXT: Final = "Audit"


class AuditInterrupted(Exception):
    """Raised from an audit's progress report once Pause or Cancel was asked for."""


class AuditRun:
    """One window's audit: its cancellation, its state and where a Continue goes on."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._stop_mode: Literal["pause", "cancel"] | None = None
        self.state: AuditState = "idle"
        self.resume_offset: int | None = None

    @property
    def running(self) -> bool:
        return self.state in {"running", "pausing", "stopping", "cancelling"}

    @property
    def paused(self) -> bool:
        return self.state == "paused"

    @property
    def can_continue(self) -> bool:
        """A paused audit knows where to go on."""

        return self.state in {"paused", "stopped"} and self.resume_offset is not None

    def begin(self) -> Callable[[], bool]:
        """A page of the audit starts: its cancellation check (``is_cancelled``)."""

        self._event = threading.Event()
        self._stop_mode = None
        self.state = "running"
        self.resume_offset = None
        return self._event.is_set

    def guard(
        self, progress: Callable[[int, int, str], None], is_cancelled: Callable[[], bool]
    ) -> Callable[[int, int, str], None]:
        """``progress`` that raises ``AuditInterrupted`` once Pause or Cancel was asked for."""

        def report(done: int, total: int, text: str) -> None:
            if is_cancelled():
                raise AuditInterrupted
            progress(done, total, text)

        return report

    def pause(self) -> bool:
        """Ask the running audit to pause; False when nothing runs."""

        if self.state != "running":
            return False
        self._stop_mode = "pause"
        self.state = "pausing"
        self._event.set()
        return True

    def stop(self) -> bool:
        """0.8.61: Stop is Pause (a paused audit stays paused)."""

        return self.state == "paused" or self.pause()

    @property
    def can_cancel(self) -> bool:
        return self.state in {"running", "pausing", "paused", "stopped"}

    def cancel(self) -> bool:
        """0.8.61: end the running audit at its next safe point, or a paused one at once, and
        forget where a Continue would go on; False when neither. The caller asked first."""

        if self.state in {"paused", "stopped"}:
            self.state = "idle"
            self.resume_offset = None
            self._stop_mode = None
            return True
        if self.state not in {"running", "pausing"}:
            return False
        self._stop_mode = "cancel"
        self.state = "cancelling"
        self._event.set()
        return True

    def interrupted(self, resume_offset: int | None) -> AuditState:
        """The page ended early: paused (Continue goes on at ``resume_offset``), or, after a
        Cancel, idle with nothing to continue."""

        if self._stop_mode == "cancel":
            self.state = "idle"
            self.resume_offset = None
        elif resume_offset is not None:
            self.state = "paused"
            self.resume_offset = resume_offset
        else:
            self.state = "stopped"
            self.resume_offset = None
        self._stop_mode = None
        return self.state

    def completed(self) -> None:
        """The page was read to its end (a Pause asked for too late changes nothing)."""

        self.state = "finished"
        self._stop_mode = None
        self.resume_offset = None

    def failed(self) -> None:
        self.state = "stopped" if self.state != "idle" else "idle"
        self._stop_mode = None
        self.resume_offset = None

    def reset(self) -> None:
        self._event.set()
        self.state = "idle"
        self._stop_mode = None
        self.resume_offset = None


__all__ = [
    "AUDIT_TEXT",
    "CANCEL_TEXT",
    "CONTINUE_TEXT",
    "PAUSE_TEXT",
    "AuditInterrupted",
    "AuditRun",
    "AuditState",
]
