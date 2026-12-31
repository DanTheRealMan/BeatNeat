"""A background job of the main window, and the controller base for the groups that run one.

A ``WindowJob`` is one job the window runs on a ``QThread``: its thread, its worker, its
cooperative cancellation token, and the progress and ETA bookkeeping the job's labels use (when it
started, how many items it has, the historical seconds per item). A ``JobController`` (a
``WindowController``) owns its jobs and lists them in ``jobs()``. The window then asks its
controllers instead of scanning its own attributes:

* ``MainWindow._release_background_threads`` cancels every running job's token and parks its
  worker when the window is deleted without a close;
* ``MainWindow.closeEvent`` refuses to close while a job with a ``closing_status`` runs (it asks
  the job to stop first, when the job can be cancelled) and says what it waits for;
* ``MainWindow.job_thread(key)`` answers the shell's activity strip and the window's own checks.

**Start, Pause, Continue and Cancel (0.8.22, 0.8.61).** Every long job has the same controls,
the same progress line and the same estimated time left, shown in the job's own place, on Home
and in the activity strip (``ui/job_controls.py``). Jobs offer Pause and Continue
without a Stop or Restart control.

* **Start** is the job's own button. When the job is paused with its work kept, Start asks first:
  "Continue from N of M" (the default) or "Start over" (``ui/job_choices.start_choice``).
* **Pause** holds the job at its next safe point and keeps what is done. A job that can continue
  where it ended (``JobControls.keeps_on_pause``: it can end at a safe point and ``on_continue``
  starts the rest) ends its work there, so it lets go of its workers and the database writer
  (what Stop did before 0.8.61); a job whose own Pause is a server run's (``on_pause``) pauses that
  run, which ends its segment the same way; any other job that can pause holds its worker
  between two items (``ScanCancellationToken.checkpoint`` or ``wait_for_permission``). A job that
  cannot hold part-way says why in its Pause tooltip (``JobControls.pause_note``).
* **Continue** picks up at the next item: a held worker goes on; otherwise ``on_continue``
  starts the rest. It never renews a confirmation: a job that needs a new one says so.
* **Cancel** ends the job at its next safe point and discards its progress and saved position
  (``on_discard``), so the next Start begins fresh; it asks first (``ui/job_choices``). For a
  job that writes files (``JobControls.writes_files``) the writes already made stay done, with
  their Undo, and the question says so. A step that can't end part-way (one verified write, one
  database statement) keeps Cancel disabled with a tooltip that says why.
* **Progress** is "X of Y files done · N%" against the whole scope, counted before the work
  starts (``begin``; ``None`` while counting: "Counting… X so far"), and the time left comes from
  the measured rate with the paused time left out (``application/job_progress.py``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Literal, cast

from PySide6.QtCore import QObject, QThread, Signal, Slot

from beatneat.application.job_progress import ScopeProgress, job_line
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.activity_jobs import job_progress
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.notices import job_notice
from beatneat.ui.window_controller import WindowController

# "stopping" and "stopped": a Pause that ends the work at its next safe point and keeps it for
# Continue (shown as pausing and paused); "cancelling": a Cancel on its way to the next safe point.
type JobState = Literal[
    "idle", "running", "pausing", "paused", "stopping", "stopped", "cancelling", "finished"
]

# The words for the controls (never "Stop", "Resume" or "Restart").
START_TEXT: Final = "Start"
PAUSE_TEXT: Final = "Pause"
CONTINUE_TEXT: Final = "Continue"
CANCEL_TEXT: Final = "Cancel"
START_OVER_TEXT: Final = "Start over"

# Why a job cannot do one of them, in the words its tooltips use.
NOTE_ONE_WRITE: Final = msg.ACTIVITY_CONTROL_WRITE.text
NOTE_ONE_ITEM: Final = msg.ACTIVITY_CONTROL_SINGLE.text
NOTE_NO_PAUSE_REQUEST: Final = msg.ACTIVITY_CONTROL_REQUEST.text
NOTE_FRESH_RUN: Final = msg.ACTIVITY_CONTROL_FRESH.text


def _job_note(note: str) -> str:
    known = {
        NOTE_ONE_WRITE: msg.ACTIVITY_CONTROL_WRITE,
        NOTE_ONE_ITEM: msg.ACTIVITY_CONTROL_SINGLE,
        NOTE_NO_PAUSE_REQUEST: msg.ACTIVITY_CONTROL_REQUEST,
        NOTE_FRESH_RUN: msg.ACTIVITY_CONTROL_FRESH,
        msg.ACTIVITY_CONTROL_UNDO_PAUSE.text: msg.ACTIVITY_CONTROL_UNDO_PAUSE,
        msg.ACTIVITY_CONTROL_UNDO_STOP.text: msg.ACTIVITY_CONTROL_UNDO_STOP,
        msg.ACTIVITY_CONTROL_BATCH_PAUSE.text: msg.ACTIVITY_CONTROL_BATCH_PAUSE,
        msg.ACTIVITY_CONTROL_BATCH_STOP.text: msg.ACTIVITY_CONTROL_BATCH_STOP,
        msg.ACTIVITY_CONTROL_BATCH_RESUME.text: msg.ACTIVITY_CONTROL_BATCH_RESUME,
    }
    return known[note]() if note in known else note


@dataclass(frozen=True, slots=True)
class JobControls:
    """What a job's Pause, Continue and Cancel can do, and why not where they can't.

    ``pause``: the job can hold its worker between items. ``stop``: it can end at its next safe
    point (a Cancel then ends it there; with ``continue_after_stop``, a Pause ends it there and
    keeps what is done for Continue). ``writes_files``: its Cancel question says that the writes
    already made stay done, with their Undo. ``stop_note`` says why a job can't be cancelled
    part-way (or, when it can, what its Cancel keeps).
    """

    pause: bool = False
    stop: bool = False
    # A Pause that ends the work keeps it: Continue starts the rest (``WindowJob.on_continue``).
    continue_after_stop: bool = False
    pause_note: str = ""
    stop_note: str = ""
    continue_note: str = ""
    writes_files: bool = False
    discard_read: bool = False

    @property
    def keeps_on_pause(self) -> bool:
        """Pause ends the work at the next safe point and keeps it for Continue."""

        return self.stop and self.continue_after_stop

    @property
    def can_pause(self) -> bool:
        return self.pause or self.keeps_on_pause

    @property
    def cancel(self) -> bool:
        return self.stop

    def pause_tooltip(self) -> str:
        if self.pause_note:
            return _job_note(self.pause_note)
        if self.keeps_on_pause:
            return msg.ACTIVITY_CONTROL_HOLD()
        return msg.ACTIVITY_CONTROL_HOLD_ITEM() if self.pause else msg.ACTIVITY_CONTROL_REQUEST()

    def cancel_tooltip(self) -> str:
        if self.stop:
            words = (
                _job_note(self.stop_note) if self.stop_note else msg.ACTIVITY_CONTROL_CANCEL_TIP()
            )
            # The original job specification, never its translation, identifies a custom
            # explanation which already describes Undo.
            if self.writes_files and "Undo" not in self.stop_note:
                return msg.ACTIVITY_CONTROL_KEPT(reason=words)
            return words
        if self.stop_note:
            return _job_note(self.stop_note)
        return msg.ACTIVITY_CONTROL_WRITE() if self.writes_files else msg.WORK_NO_STOP()

    # Before 0.8.61 the second control was Stop; its tooltip is now Cancel's.
    stop_tooltip = cancel_tooltip

    def continue_tooltip(self) -> str:
        if self.continue_note:
            return _job_note(self.continue_note)
        return (
            msg.ACTIVITY_CONTROL_RESUME_TIP() if self.can_pause else msg.ACTIVITY_CONTROL_NO_PAUSE()
        )


# A job that pauses at a safe point, keeps what is done and continues from there.
ITEM_LOOP: Final = JobControls(pause=True, stop=True, continue_after_stop=True)


class ProgressRelay(QObject):
    """Carries a job's done and total counts from its worker thread to the GUI thread (its
    signal is emitted on the worker and delivered queued to the relay, which lives on the GUI
    thread)."""

    counted = Signal(int, int)

    def __init__(self, receiver: Callable[[int, int], None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._receiver = receiver
        self.counted.connect(self._deliver)

    def report(self, done: int, total: int) -> None:
        self.counted.emit(done, total)

    @Slot(int, int)
    def _deliver(self, done: int, total: int) -> None:
        self._receiver(done, total)


@dataclass(eq=False)
class WindowJob[W: QObject]:
    """One background job: its thread, worker and cancellation, its controls and progress."""

    key: str
    # What the window's status line says while closing waits for this job; None: closing does
    # not wait for it (a job the window never refuses to close for).
    closing_status: str | None = None
    # Closing disables the shared Cancel button while it waits.
    disables_cancel_button: bool = True
    thread: QThread | None = None
    worker: W | None = None
    cancellation: ScanCancellationToken | None = None
    started_at: float = 0.0
    total: int = 0
    historical_seconds_per_item: float | None = None
    # 0.8.22: the job's name in the activity strip, what it counts, and its controls.
    label: str = ""
    unit: str = "files"
    controls: JobControls = field(default_factory=JobControls)
    # Closing asks the job to stop (False: closing waits for it to finish on its own).
    cancels_on_close: bool = True
    # Run before the job is asked to stop when the window closes (e.g. say why it stops).
    before_close: Callable[[], None] | None = None
    # The operation is still waiting for a server preview. Full Auto checks its write boundary
    # under the worker's lock before allowing the preview to be discarded.
    abandon_before_confirmation: Callable[[], bool] | None = None
    preview_abandoned: bool = False
    # How the job ends at its next safe point (e.g. "stop after the current file"), for a Pause
    # that keeps what is done and for Cancel; default: its token's cancel.
    on_stop: Callable[[], None] | None = None
    # After a Pause that ended the work: start the rest; returns whether it started.
    on_continue: Callable[[], bool] | None = None
    # Whether a paused job has something Continue can start (None: whenever items are left).
    continue_ready: Callable[[], bool] | None = None
    # Told when Pause, Continue or Cancel changes the job (its own page's words).
    on_state: Callable[[JobState], None] | None = None
    # 0.8.61: the job's own Cancel (a server run's cancel); default: ``on_stop`` or its token.
    on_cancel: Callable[[], None] | None = None
    # 0.8.61: forget the saved position after a Cancel, so the next Start begins fresh.
    on_discard: Callable[[], None] | None = None
    # A job that runs on a TaskRunner instead of its own thread: whether it runs now.
    busy: Callable[[], bool] | None = None
    # A tool window's own bar of controls (``ui/job_controls.tool_job``), which the activity
    # strip's timer refreshes once the window joins it.
    bar: QObject | None = None
    # A job whose pause is its own token's (a tool window's): hold and go on.
    on_pause: Callable[[], None] | None = None
    on_resume: Callable[[], None] | None = None
    # 0.8.64 (T1017c): what a Cancel asked now is about (its running segment, or the paused
    # work), read when Cancel's question opens; the Cancel acts only while it is unchanged
    # (``cancel_asked_about``). None: the job itself. Told when such a Cancel found the job
    # moved on and did nothing (its own page's words).
    subject: Callable[[], object] | None = None
    on_cancel_missed: Callable[[], None] | None = None
    state: JobState = "idle"
    progress: ScopeProgress = field(default_factory=ScopeProgress)
    server_line: str = ""
    _server_read_at: float = 0.0
    blocking_run: str = ""
    # The items a stopped run did, when this run continues it (``begin(carried=True)``).
    _offset: int = 0
    _relay: ProgressRelay | None = None
    # 0.8.61: a Cancel was asked for: when the work ends its progress is discarded.
    _cancel_requested: bool = False

    def running(self) -> bool:
        """The job's thread exists and runs."""

        return self.thread is not None and self.thread.isRunning()

    def notify_failure(self, owner: QObject) -> None:
        if (
            not self.cancel_requested
            and not self.preview_abandoned
            and self.state not in {"stopping", "stopped", "paused"}
        ):
            job_notice(owner, self.thread, "failed")

    def active(self) -> bool:
        """The job has a thread (running, pausing, paused or stopping), or its runner is busy."""

        if self.thread is not None:
            return True
        return self.busy is not None and self.busy()

    # ---- progress ---------------------------------------------------------------------------
    def begin(self, total: int | None, *, done: int = 0, carried: bool = False) -> None:
        """The job starts over ``total`` items (None while it is still counting them).

        ``carried``: this run continues what a Stop left (Continue), so the line goes on over
        the whole scope: the items the stopped run did count as done ("41 % · 410 of 1,000").
        """

        self.abandon_before_confirmation = None
        self.preview_abandoned = False
        before = self.progress
        carried_seconds: float | None = None
        if (
            carried
            and total is not None
            and before.started
            and before.total is not None
            and self.state == "stopped"
        ):
            self._offset = before.done
            total = before.done + total
            done = before.done
            # 0.8.x (unreleased, ruling ds): the stopped run's active time, so the estimate
            # covers the whole job (its time between the runs left out).
            carried_seconds = before.elapsed_seconds()
        else:
            self._offset = 0
        self._cancel_requested = False
        self.follow_progress({})
        self.state = "running"
        self.started_at = time.monotonic()
        self.total = 0 if total is None else max(0, int(total))
        self.progress.start(total, done=done, carried_seconds=carried_seconds)

    def advance(self, done: int, total: int | None = None) -> None:
        """``done`` items of this run are done (``total``: this run's counted scope, when it
        changed); a continued run adds the items the stopped run did."""

        done += self._offset
        if total is not None:
            total += self._offset
            self.total = max(0, int(total))
        self.progress.advance(done, total)

    def relay(self, parent: QObject) -> ProgressRelay:
        """The job's relay (made once, a child of ``parent`` on the GUI thread): a worker
        calls ``report(done, total)`` and the job's progress follows."""

        if self._relay is None:
            self._relay = ProgressRelay(self.advance, parent)
        return self._relay

    def follow_progress(self, progress: Mapping[str, Any]) -> None:
        """Use the owning server's clock and follow only an explicitly named blocker."""
        self.server_line = str(progress.get("line") or "") if "waiting_seconds" in progress else ""
        self._server_read_at = self.progress.clock()
        self.blocking_run = ""
        waiting = progress.get("waiting_for")
        if isinstance(waiting, Mapping):
            for conflict in waiting.get("conflicts") or ():
                if isinstance(conflict, Mapping) and isinstance(conflict.get("run_id"), str):
                    self.blocking_run = conflict["run_id"]
                    break

    def server_progress(self) -> str:
        """Do not keep promising the last finish time while a status request hangs."""
        seconds = int(self.progress.clock() - self._server_read_at)
        if self.state == "running" and seconds >= 3:
            return f"{self.progress.text(self.unit, live=True)} · {msg.WORK_QUIET(n=seconds)}"
        return self.server_line

    def line(self, *, now: datetime | None = None) -> str:
        """ "37 % · 54,321 of 147,907 files · about 1 h 20 min left · done around 15:40"."""

        if self.server_line and self.state == "running":
            return self.server_progress()
        state = self.shown_state()
        line = (
            job_progress(self.progress, self.unit, state, now)
            if viewing_draft()
            else job_line(self.progress, unit=self.unit, state=state, now=now)
        )
        if state in {"pausing", "stopping"}:
            why = msg.PAUSE_SCAN() if self.key == "scan" else msg.PAUSE_ITEM()
            return f"{line} · {why}"
        return line

    def shown_state(self) -> JobState:
        """The state to show: "pausing" until the worker holds at its safe point."""

        if self.state == "paused" and self.on_pause is not None:
            return "paused"
        if self.state == "paused" and self.cancellation is not None and self.active():
            return "paused" if self.cancellation.wait_until_paused(timeout=0) else "pausing"
        return self.state

    # ---- the controls ------------------------------------------------------------------------
    def keeps_on_pause(self) -> bool:
        """0.8.61: Pause ends the work at its next safe point and keeps it for Continue (the job
        lets go of its workers and the writer); False: it holds its worker between items, or its
        own Pause (``on_pause``) decides."""

        return (
            self.on_pause is None and self.controls.keeps_on_pause and self.on_continue is not None
        )

    def can_pause(self) -> bool:
        if self.state != "running" or not self.active():
            return False
        return self.controls.pause or self.keeps_on_pause()

    def can_stop(self) -> bool:
        """The work can end at its next safe point now (a Pause that keeps it, a Cancel, or the
        window closing)."""

        return (
            self.controls.stop and self.state in {"running", "pausing", "paused"} and self.active()
        )

    def can_cancel(self) -> bool:
        """0.8.61: Cancel can end the job and discard its progress now: while it runs or is
        paused, and when a Pause left work for Continue."""

        if not self.controls.stop or self.state == "cancelling":
            return False
        if self.state in {"running", "pausing", "paused", "stopping"} and self.active():
            return True
        return self.state == "stopped" and self.can_continue()

    def can_continue(self) -> bool:
        if self.state in {"paused", "pausing"} and self.active():
            return True
        return (
            self.state == "stopped"
            and self.controls.continue_after_stop
            and self.on_continue is not None
            and (
                self.continue_ready()
                if self.continue_ready is not None
                else self.progress.total is not None and self.progress.done < self.progress.total
            )
        )

    def pause(self) -> bool:
        """Pause at the next safe point, keeping what is done; False when it cannot pause now.

        0.8.61: a job that keeps its work on Pause (``keeps_on_pause``) ends it there (what Stop
        did), so it lets go of its workers and the writer and Continue starts the rest; any
        other job that can pause holds its worker before its next item."""

        if self.state in {"paused", "pausing", "stopping", "cancelling"}:
            return False
        if self.keeps_on_pause() and self.state == "running" and self.active():
            return self.stop()
        if not self.controls.pause or (self.cancellation is None and self.on_pause is None):
            return False
        if self.on_pause is not None:
            self.on_pause()
        elif self.cancellation is not None:
            self.cancellation.request_pause()
        self.progress.pause()
        self._set_state("paused")
        return True

    def stop(self) -> bool:
        """End the work at its next safe point and keep what is done (a held job ends at once);
        False when it cannot end now. 0.8.61: not a control of its own: a Pause that keeps the
        work (``pause``), and the window closing (``request_cancel``)."""

        in_hand = self.active() or self.cancellation is not None
        if not self.controls.stop or self.state in {"stopping", "cancelling"} or not in_hand:
            return False
        self._set_state("stopping")
        if self.on_stop is not None:
            self.on_stop()
        elif self.cancellation is not None:
            self.cancellation.request_cancel()
        if self.cancellation is not None:
            # A held worker sees the stop at once.
            self.cancellation.request_resume()
        return True

    def continue_(self) -> bool:
        """Go on: after a Pause the held worker continues; after a Stop the rest starts."""

        if self.state in {"paused", "pausing"} and (self.active() or self.cancellation is not None):
            if self.on_resume is not None:
                self.on_resume()
            elif self.cancellation is not None:
                self.cancellation.request_resume()
            self.progress.resume()
            self._set_state("running")
            return True
        if not self.can_continue() or self.on_continue is None:
            return False
        return self.on_continue()

    def cancel_subject(self) -> object:
        """What a Cancel asked now is about (``subject``; None: the job itself)."""

        return None if self.subject is None else self.subject()

    def cancel_asked_about(self, asked_about: object) -> bool:
        """0.8.64 (T1017c): ``cancel``, bound to ``asked_about``, the ``cancel_subject()`` read
        when Cancel's question opened. When the job moved on meanwhile (the segment asked about
        ended and the next one started), nothing is cancelled and ``on_cancel_missed`` says so.
        A question answered after its comparison finished cancelled the comparison a scan had
        started meanwhile. 0.8.64 (T1017d): also when nothing is left to cancel (the job ended
        while the question was open): such an answer said nothing."""

        if self.cancel_subject() != asked_about:
            if self.on_cancel_missed is not None:
                self.on_cancel_missed()
            return False
        return self.cancel()

    def cancel(self) -> bool:
        """0.8.61: end the job at its next safe point and discard its progress and saved
        position, so the next Start begins fresh (a paused job's at once). The caller asks
        first (``ui/job_choices.confirm_cancel``). False when it cannot be cancelled now."""

        if not self.can_cancel():
            return False
        if self.state == "stopped" or not self.active():
            # Paused with its work kept (nothing runs): discard it now.
            if self.on_cancel is not None:
                self.on_cancel()
            self._discard()
            return True
        self._cancel_requested = True
        if self.cancellation is not None:
            # A server run behind this job is cancelled too, not paused (``server_control``).
            self.cancellation.request_discard()
        self._set_state("cancelling")
        if self.on_cancel is not None:
            self.on_cancel()
        elif self.on_stop is not None:
            self.on_stop()
        elif self.cancellation is not None:
            self.cancellation.request_cancel()
        if self.cancellation is not None:
            # A held worker sees the Cancel at once.
            self.cancellation.request_resume()
        if self.on_discard is not None:
            self.on_discard()
        return True

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_requested

    def _discard(self) -> None:
        """Forget the job's progress and saved position (after a Cancel)."""

        if self.on_discard is not None:
            self.on_discard()
        self._cancel_requested = False
        self._offset = 0
        self.follow_progress({})
        self.progress.reset()
        self._set_state("idle")

    def request_cancel(self) -> None:
        """Ask the job to stop after its current item (nothing for a job without a token)."""

        if self.cancellation is not None:
            if self.state in {"running", "pausing", "paused"}:
                self.state = "stopping"
            self.cancellation.request_cancel()
            self.cancellation.request_resume()

    def _set_state(self, state: JobState) -> None:
        self.state = state
        if self.on_state is not None:
            self.on_state(state)

    def leave_unconfirmed_preview(self) -> bool:
        abandon = self.abandon_before_confirmation
        if self.thread is None or abandon is None or not abandon():
            return False
        self.preview_abandoned = True
        thread_lifetime.leave_behind(self.thread, self.worker)
        self.thread = None
        self.worker = None
        self.release()
        return True

    def release(self) -> None:
        """Release the finished job's worker (``thread_lifetime``) and forget its thread.

        The job's state becomes "stopped" when it was asked to stop (its progress stays, so its
        line reports what is left and Continue can start the rest), else "finished".
        """

        stopped = self.state in {"stopping", "paused", "pausing"} or (
            self.cancellation is not None
            and (self.cancellation.is_cancelled() or self.cancellation.should_stop_after_current())
        )
        thread_lifetime.release_worker(self.thread, self.worker)
        self.thread = None
        self.worker = None
        self.cancellation = None
        if self._cancel_requested:
            # 0.8.61: Cancel discards what the job did so far (its writes stay, with Undo).
            self._discard()
            return
        if self.state != "idle" or self.progress.started:
            self.progress.pause()
            done = self.progress.total is not None and self.progress.done >= self.progress.total
            self.state = "stopped" if stopped and not done else "finished"

    def forget(self) -> None:
        """A finished or stopped job is no longer shown."""

        if not self.active():
            self.state = "idle"
            self.progress.reset()


class ControllerJobAttribute[T]:
    """A window attribute that names a controller job's field (0.8.22).

    Every job moved onto the job base; the window's old names (``window._plex_sync_thread``,
    ``window._identification_cancellation`` ...) still read and write the controller's job, so
    the code and tests that use them keep working. Before the controller exists (the window's
    own state is set up first) a read is None and setting None does nothing.
    """

    def __init__(self, controller: str, job: str, field_name: str) -> None:
        self._controller = controller
        self._job = job
        self._field = field_name

    def _job_of(self, window: object) -> WindowJob[Any] | None:
        controller = vars(window).get(self._controller)
        if controller is None:
            return None
        job = getattr(controller, self._job, None)
        return job if isinstance(job, WindowJob) else None

    def __get__(self, window: object | None, owner: type | None = None) -> T:
        job = None if window is None else self._job_of(window)
        return cast(T, None if job is None else getattr(job, self._field))

    def __set__(self, window: object, value: T) -> None:
        job = self._job_of(window)
        if job is None:
            if value is None:
                return
            raise AttributeError(f"{self._controller} does not exist yet")
        setattr(job, self._field, value)


class JobController(WindowController):
    """A group of the window's slots that runs background jobs (``WindowJob``)."""

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        """The jobs this controller runs, in the order the window's close checks them."""

        return ()


__all__ = [
    "CANCEL_TEXT",
    "CONTINUE_TEXT",
    "ITEM_LOOP",
    "NOTE_FRESH_RUN",
    "NOTE_NO_PAUSE_REQUEST",
    "NOTE_ONE_ITEM",
    "NOTE_ONE_WRITE",
    "PAUSE_TEXT",
    "START_OVER_TEXT",
    "START_TEXT",
    "ControllerJobAttribute",
    "JobController",
    "JobControls",
    "JobState",
    "ProgressRelay",
    "WindowJob",
]
