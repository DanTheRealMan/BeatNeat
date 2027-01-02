"""Run selected-track preparation on the verified automation writer.

0.8.61 (Pause, Continue and Cancel; no Stop): a Pause of a run that can continue pauses the
server's run (its progress kept for Continue); only Cancel cancels it, which discards its
progress (``control``).

0.8.62: closing the window applies "When you close the window during a server job" to the run
(it is one of ``FOLLOWED_RUNS``, ``ui/close_policy.py``): it keeps running on the server, or it
is paused there. ``shutdown`` only stops delivering its result to the closed window.

0.8.62 (round 2): a paused track-menu job survives a restart. When its run pauses (a Pause, or
closing the window with "Pause it"), the run's id, its operation, the tracks and how many were
done go to disk (``ui/durable_job``, job ``track_server_run``). At the next start the track menu
and the activity strip show it paused at "N of M tracks done":

* **Continue** (the menu's item, the strip, or Start of the same job, which asks Continue or
  Start over) checks that the run is still paused on the automation server, then continues that
  same run. A run that is no longer paused (continued elsewhere, cancelled, finished, gone, or a
  server that no longer holds the writer) is forgotten here, with a plain reason.
* **Start over** cancels the paused run on the server, then starts the job fresh.
* **Cancel** cancels the paused run on the server and forgets it.

Home's Running and next still lists the paused run. The server's single-winner Continue means
only one of the two goes on with it; the other is told it was continued elsewhere.

0.8.62 (round 3): the track menu keeps every paused track-menu job it knows, as Home's Running
and next does. Starting another track job no longer forgets a paused one: the paused job moves to
the shelf (``shelf``, each kept on disk under its own job key, ``track_server_run_<id>``), keeps
its own Continue and Cancel in the track menu and the activity strip, and stays paused on the
server. Starting the same operation on the same tracks asks Continue or Start over for that one.
Continue of a shelved job brings it back to the front (the job paused there, if any, goes to the
shelf) and continues its run; Cancel cancels its run on the server.

0.8.62 (round 4, review T0991): every paused job is bound to the exact segment that paused.

* **Cancel and Start over** end only that segment (the server's ``paused_segment`` guard), so a
  stale entry can never cancel a segment another client continued meanwhile. Nothing is
  discarded here, and no success is shown, until the server confirms the Cancel: without the
  writer, when the server can't be reached or refuses, or while another Cancel is on its way, the
  job stays paused here and the status line says what happened. Start over starts the fresh run
  only once the paused segment has ended.
* **Continue** checks that the run is still paused on the same segment. A run another client
  continued and that paused again under the same id is not continued silently: the entry takes
  its new counts and the status line says so; Continue again goes on from there.
* A Cancel asked while a Pause was on its way is sent against the segment that paused
  (``DesktopServer.run_operation``); a paused answer to a Cancel keeps the job paused and says so.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import QObject, Signal, Slot

from beatneat.application.job_checkpoints import JobCheckpoint, checkpoint_now
from beatneat.automation.desktop_server import (
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerRefused,
    DesktopServerUnavailable,
    RunContinuedElsewhere,
)
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.job_choices import start_choice
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_jobs import JobControls, WindowJob

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


JOB_KEY: Final = "track_server_run"
# 0.8.62 (round 3): the shelved paused jobs' checkpoints, one per run.
SHELF_PREFIX: Final = f"{JOB_KEY}_"
_LABELS: Final = {
    "library.fingerprint": "Fingerprinting",
    "library.identify": "Identifying tracks",
    "library.deep_research": "Deep research",
    "library.process": "Processing to approval",
    "library.integrity_audit": "Checking audio integrity",
}
_PAUSABLE: Final = frozenset({"library.identify", "library.deep_research", "library.process"})
# Why a paused track-menu job can no longer continue from here, by the run's status now.
_NOT_PAUSED: Final = {
    "completed": "it finished on the background server meanwhile",
    "cancelled": "it was cancelled on the background server",
    "failed": "it ended on the background server",
    "refused": "it ended on the background server",
    "queued": "it was already continued elsewhere (Home's Running and next or another window)",
    "running": "it was already continued elsewhere (Home's Running and next or another window)",
}
_GONE: Final = "the background server no longer has it"
_UNREACHABLE: Final = "the background server could not be reached"
_STILL_PAUSED: Final = "It stays paused here; Cancel again later"
_NOT_WRITER: Final = (
    "the background server no longer holds the database writer (Home's Running and next still "
    "lists it)"
)


@dataclass(frozen=True, slots=True)
class _TrackScope:
    operation: str
    paths: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class _NoLongerPaused:
    """A Continue found the paused run gone or moved on: why, in plain words."""

    reason: str


@dataclass(frozen=True, slots=True)
class _CancelAnswer:
    """0.8.62 (round 4): what a Cancel (or Start over's Cancel) of a paused run found on the
    server. ``ended``: the paused segment ended (cancelled); ``forget``: the run is no longer this
    window's to continue; ``document``: it paused again under another segment (its new counts)."""

    ended: bool
    forget: bool
    reason: str = ""
    document: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class _NotStartedOver:
    """Start over did not start: the paused segment did not end (why, and what to keep)."""

    entry: ShelvedRun | None
    saved: JobCheckpoint
    answer: _CancelAnswer


@dataclass(frozen=True, slots=True)
class _PausedAgain:
    """Continue found the run paused again under another segment (another client continued
    it): its document, so the entry takes the new counts."""

    document: Mapping[str, Any]


class _ServerPausedJob(WindowJob[QObject]):
    """0.8.62 (round 4): a track-menu job whose paused run lives on the automation server. Its
    Cancel of a paused run discards nothing here until the server confirms it (the job shows
    Cancelling meanwhile); a running job's Cancel is the shared one."""

    def cancel(self) -> bool:
        if not self.can_cancel():
            return False
        if self.state == "stopped" or not self.active():
            self.state = "cancelling"
            if self.on_cancel is not None:
                self.on_cancel()
            return True
        return super().cancel()


@dataclass(eq=False)
class ShelvedRun:
    """0.8.62 (round 3): a paused track-menu job another job moved off the front: its own
    job (the activity strip's) and its checkpoint on disk."""

    key: str
    job: WindowJob[QObject]
    durable: DurableJob

    @property
    def saved(self) -> JobCheckpoint | None:
        return self.durable.saved


def shelf_key(run_id: str) -> str:
    """A shelved run's job key (letters and digits only, whatever the server's run id)."""

    return SHELF_PREFIX + hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:16]


def _same_tracks(saved: JobCheckpoint, operation: str, paths: tuple[Path, ...]) -> bool:
    return saved.details.get("operation") == operation and {
        str(path) for path in saved.paths()
    } == {str(path) for path in paths}


def _why_not_paused(document: dict[str, Any]) -> str | None:
    """None when the run can continue (paused, with Continue offered); else why not."""

    status = str(document.get("status") or "")
    controls = document.get("controls")
    if (
        status in {"paused", "interrupted"}
        and isinstance(controls, dict)
        and controls.get("resume")
    ):
        return None
    return _NOT_PAUSED.get(status, _GONE)


class TrackServerRuns(QObject):
    """One desktop client's progress and controls for its server-owned track run."""

    # 0.9.13: the run as the server last described it (read on the follower's thread).
    _described = Signal(object)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.progress.connect(self._progress)
        self._described.connect(self._follow)
        self.job: WindowJob[QObject] = _ServerPausedJob(
            JOB_KEY,
            unit="tracks",
            busy=lambda: self._runner.busy,
            on_cancel=self._cancel,
        )
        # 0.8.62 (round 2): the paused run on disk; Continue goes through ``_continue_saved``.
        self.durable = DurableJob(
            self.job, checkpoint_store(window), start_rest=self._continue_saved
        )
        # The run being followed (its scope, id and the segment last seen), told by the worker.
        self._live_lock = threading.Lock()
        self._live: tuple[_TrackScope, str, int | None] | None = None
        # A Continue of a kept checkpoint: kept again if the server can't be reached.
        self._continuing: JobCheckpoint | None = None
        # 0.8.62 (round 4): a Start over under way: the paused job it replaces (kept until the
        # server confirms that its segment ended), and whether it did.
        self._starting_over: tuple[ShelvedRun | None, JobCheckpoint] | None = None
        self._start_over_ended = False
        # 0.9.9: how the latest run ended, for the Research page: why it failed, or cancelled.
        self.failure = ""
        self.was_cancelled = False
        # 0.8.62 (round 3): the other paused jobs, newest first, and their Cancels.
        self.shelf: list[ShelvedRun] = []
        self._cancels = TaskRunner(self)
        self._cancels.succeeded.connect(self._cancel_answered)
        self._cancels.failed.connect(self._cancel_failed)
        # 0.8.62 (round 4): the paused job whose Cancel is on its way (kept until it answers).
        self._cancel_pending: tuple[ShelvedRun | None, JobCheckpoint] | None = None
        window.register_tool_job(self.job)

    # ---- restoring and asking ------------------------------------------------------------------

    def restore(self) -> JobCheckpoint | None:
        """Show a track-menu job an earlier session paused (nothing is asked of the server
        until Continue)."""

        saved = self.durable.restore()
        if saved is not None:
            operation = str(saved.details.get("operation") or "")
            self.job.label = _LABELS.get(operation, "Track job")
            self._controls_for(operation)
        # 0.8.62 (round 3): the shelved paused jobs too, newest first.
        for key in self.durable.store.jobs():
            if not key.startswith(SHELF_PREFIX) or any(item.key == key for item in self.shelf):
                continue
            entry = self._shelved(key)
            if entry.durable.restore() is None:
                continue
            self._name(entry)
            self.shelf.append(entry)
        self.shelf.sort(key=lambda item: item.saved.paused_at if item.saved else "", reverse=True)
        return saved

    # ---- the shelf (0.8.62, round 3) -----------------------------------------------------------

    def _shelved(self, key: str) -> ShelvedRun:
        job: WindowJob[QObject] = _ServerPausedJob(key, unit="tracks")
        held: list[ShelvedRun] = []
        durable = DurableJob(
            job, self.durable.store, start_rest=lambda saved: self._continue_shelved(held[0], saved)
        )
        entry = ShelvedRun(key, job, durable)
        held.append(entry)
        job.on_cancel = lambda: self._cancel_shelved(entry)
        self._window.register_tool_job(job)
        return entry

    def _name(self, entry: ShelvedRun) -> None:
        saved = entry.saved
        operation = "" if saved is None else str(saved.details.get("operation") or "")
        entry.job.label = _LABELS.get(operation, "Track job")
        pausable = operation in _PAUSABLE
        entry.job.controls = JobControls(pause=pausable, stop=True, continue_after_stop=pausable)

    def _shelve_front(self) -> None:
        """Another job takes the front: the paused one there goes to the shelf (on disk, still
        paused on the server)."""

        saved = self.paused
        run_id = None if saved is None else str(saved.details.get("run_id") or "")
        if saved is None or not run_id:
            return
        key = shelf_key(run_id)
        self.shelf = [item for item in self.shelf if item.key != key]
        entry = self._shelved(key)
        kept = replace(saved, job=key)
        entry.durable.store.save(kept)
        entry.durable.hold(kept)
        self._name(entry)
        self.shelf.insert(0, entry)
        self.durable.discard()
        self.job.state = "idle"
        self.job.progress.reset()

    def paused_runs(self) -> list[tuple[WindowJob[QObject], JobCheckpoint]]:
        """Every paused track-menu job this window knows, newest first (the front one first)."""

        found: list[tuple[WindowJob[QObject], JobCheckpoint]] = []
        if self.paused is not None:
            found.append((self.job, self.paused))
        found.extend(
            (entry.job, entry.saved)
            for entry in self.shelf
            if entry.saved is not None and entry.job.state == "stopped"
        )
        return found

    def offer_job(self, job: WindowJob[QObject]) -> bool:
        """The track menu's "Continue …" item of one paused job: Continue or Start over."""

        if job is self.job:
            return self.offer()
        entry = next((item for item in self.shelf if item.job is job), None)
        saved = None if entry is None else entry.saved
        if entry is None or saved is None:
            return False
        operation = str(saved.details.get("operation") or "")
        return self._ask_shelved(entry, saved, _TrackScope(operation, saved.paths()))

    def _ask_shelved(self, entry: ShelvedRun, saved: JobCheckpoint, fresh: _TrackScope) -> bool:
        choice = start_choice(
            self._window,
            entry.job.label or "The job",
            done=saved.done,
            total=saved.total,
            unit="tracks",
        )
        if choice == "continue":
            return entry.job.continue_()
        if choice == "start_over":
            if self._runner.busy:
                self._window.status_label.setText("Wait for the current background server task.")
                return False
            # 0.8.62 (round 4): the shelved job stays until the server confirms its segment
            # ended; only then does the fresh run start.
            self._shelve_front()
            entry.job.state = "cancelling"
            return self._start(fresh, start_over=(entry, saved))
        return False

    def _drop(self, entry: ShelvedRun) -> None:
        self.shelf = [item for item in self.shelf if item is not entry]
        entry.durable.discard()
        entry.job.state = "idle"
        entry.job.progress.reset()

    def _continue_shelved(self, entry: ShelvedRun, saved: JobCheckpoint) -> bool:
        """Continue a shelved job: it comes to the front (the paused one there goes to the
        shelf) and continues its run."""

        if self._runner.busy:
            self._window.status_label.setText("Wait for the current background server task.")
            return False
        self._shelve_front()
        front = replace(saved, job=JOB_KEY)
        self.durable.store.save(front)
        self._drop(entry)
        self.durable.hold(front)
        operation = str(front.details.get("operation") or "")
        self.job.label = _LABELS.get(operation, "Track job")
        self._controls_for(operation)
        return self.job.continue_()

    def _cancel_shelved(self, entry: ShelvedRun) -> None:
        """Cancel a shelved job: its paused segment is cancelled on the server; the job goes
        only once the server confirms it (round 4)."""

        saved = entry.saved
        if saved is None:
            self._drop(entry)
            return
        self._cancel_paused(entry, saved)

    @property
    def paused(self) -> JobCheckpoint | None:
        """The paused job Continue would go on with (None while one runs, or none)."""

        if self._runner.busy or self.job.state != "stopped":
            return None
        return self.durable.saved

    def offer(self) -> bool:
        """The track menu's "Continue …" item: ask Continue (the default) or Start over."""

        saved = self.paused
        if saved is None:
            return False
        operation = str(saved.details.get("operation") or "")
        return self._ask(saved, _TrackScope(operation, saved.paths()))

    def _ask(self, saved: JobCheckpoint, fresh: _TrackScope) -> bool:
        choice = start_choice(
            self._window,
            self.job.label or "The job",
            done=saved.done,
            total=saved.total,
            unit="tracks",
        )
        if choice == "continue":
            return self.job.continue_()
        if choice == "start_over":
            # 0.8.62 (round 4): the paused job stays until the server confirms its segment
            # ended; only then does the fresh run start.
            return self._start(fresh, start_over=(None, saved))
        return False

    # ---- starting ------------------------------------------------------------------------------

    def start(self, operation: str, paths: tuple[Path, ...]) -> None:
        if operation not in _LABELS or not paths:
            raise ValueError("Choose a supported operation and at least one track.")
        if self._runner.busy:
            self._window.status_label.setText("Wait for the current background server task.")
            return
        fresh = _TrackScope(operation, paths)
        saved = self.paused
        if saved is not None and _same_tracks(saved, operation, paths):
            # 0.8.62: the same job paused: Continue from N of M, or Start over.
            self._ask(saved, fresh)
            return
        for entry in self.shelf:
            if (
                entry.saved is not None
                and entry.job.state == "stopped"
                and _same_tracks(entry.saved, operation, paths)
            ):
                self._ask_shelved(entry, entry.saved, fresh)
                return
        # 0.8.62 (round 3): another job: the paused one stays paused on the server and in the
        # track menu (the shelf).
        self._shelve_front()
        self._start(fresh)

    def resume(self) -> bool:
        """Continue the paused job (the activity strip's Continue)."""

        return self.job.continue_()

    def _continue_saved(self, saved: JobCheckpoint) -> bool:
        operation = str(saved.details.get("operation") or "")
        run_id = str(saved.details.get("run_id") or "")
        if operation not in _LABELS or not run_id:
            self.durable.finished()
            return False
        self._continuing = saved
        return self._start(_TrackScope(operation, saved.paths()), resume_id=run_id, saved=saved)

    def _controls_for(self, operation: str) -> None:
        pausable = operation in _PAUSABLE
        self.job.controls = JobControls(
            pause=pausable,
            stop=True,
            continue_after_stop=pausable,
            pause_note=(
                ""
                if pausable
                else "This step can't hold part-way. Cancel ends it at the next track."
            ),
        )

    def _start(
        self,
        scope: _TrackScope,
        *,
        resume_id: str | None = None,
        saved: JobCheckpoint | None = None,
        start_over: tuple[ShelvedRun | None, JobCheckpoint] | None = None,
    ) -> bool:
        if self._runner.busy:
            return False
        self.failure, self.was_cancelled = "", False
        token = ScanCancellationToken()
        self.job.cancellation = token
        self._controls_for(scope.operation)
        label = _LABELS[scope.operation]
        self.job.label = label
        if saved is not None:
            # A continued run counts over the whole scope, from where it paused.
            self.job.begin(saved.total, done=saved.done)
        else:
            self.job.begin(len(scope.paths))
        self._window.status_label.setText(f"{SERVER_MODE_LABEL} · {label}")
        self._starting_over = start_over
        self._start_over_ended = False
        store = self.durable.store

        def control() -> str | None:
            # 0.8.61: only a Cancel discards the server run's progress; a Pause (which ends the
            # work at a safe point) or the window closing keeps it for Continue.
            if token.is_cancelled():
                return "cancel" if self.job.cancel_requested else "pause"
            return "pause" if token.is_pause_requested() else None

        def following(run_id: str) -> None:
            with self._live_lock:
                self._live = (scope, run_id, None)

        def seen(document: Mapping[str, Any]) -> None:
            # 0.8.62 (round 4): the segment the run is on (the one a close's Pause pauses).
            segment = document.get("segment")
            with self._live_lock:
                if self._live is not None and type(segment) is int:
                    self._live = (self._live[0], self._live[1], segment)
            self._described.emit(document.get("progress") or {})

        def work(
            progress: Progress,
        ) -> tuple[_TrackScope, dict[str, Any] | _NoLongerPaused | _NotStartedOver | _PausedAgain]:
            server = self._window.writer_lease_controller.connect_tool_server()
            if start_over is not None:
                # Start over: the paused segment must end first (its progress discarded); a
                # segment another client continued is never cancelled, and nothing starts then.
                entry, old = start_over
                answer = _cancel_segment(server, old)
                if not answer.ended:
                    return scope, _NotStartedOver(entry, old, answer)
                store.clear(JOB_KEY if entry is None else entry.key)
                with self._live_lock:
                    self._start_over_ended = True
            if server is None:
                if resume_id is not None:
                    return scope, _NoLongerPaused(_NOT_WRITER)
                raise DesktopServerUnavailable(
                    "The database writer changed. Choose the tracks again."
                )
            if resume_id is not None and saved is not None:
                checked = _check_paused(server, resume_id, _segment_of(saved))
                if isinstance(checked, str):
                    return scope, _NoLongerPaused(checked)
                if checked is not None:
                    return scope, _PausedAgain(checked)
            try:
                result = server.run_operation(
                    scope.operation,
                    {} if resume_id is not None else {"paths": [str(p) for p in scope.paths]},
                    progress=progress,
                    control=control,
                    resume_id=resume_id,
                    on_run=following,
                    follow_continued=False,
                    on_document=seen,
                )
            except RunContinuedElsewhere:
                return scope, _NoLongerPaused(_NOT_PAUSED["running"])
            return scope, result

        return self._runner.start(scope.operation, work)

    # ---- the run's end -----------------------------------------------------------------------

    @Slot(object)
    def _follow(self, progress: object) -> None:
        """0.9.13: the job's line says what the run does or waits for, in the server's words."""

        if isinstance(progress, dict) and self._runner.busy:
            self.job.follow_progress(progress)

    @Slot(str, int, int, str)
    def _progress(self, _operation: str, done: int, total: int, label: str) -> None:
        self.job.advance(done, total if total > 0 else None)
        say_progress(self._window.status_label, label)

    def _settle_start_over(self) -> None:
        """A Start over whose paused segment ended: the job it replaced goes."""

        starting, self._starting_over = self._starting_over, None
        with self._live_lock:
            ended, self._start_over_ended = self._start_over_ended, False
        if starting is None or not ended:
            return
        entry, _old = starting
        if entry is not None:
            self._drop(entry)

    @Slot(str, object)
    def _finished(self, operation: str, value: object) -> None:
        scope, result = cast(
            "tuple[_TrackScope, dict[str, Any] | _NoLongerPaused | _NotStartedOver | _PausedAgain]",
            value,
        )
        with self._live_lock:
            self._live = None
        continuing, self._continuing = self._continuing, None
        if operation not in _LABELS:
            return
        cancelled = self.job.cancel_requested
        self.job.release()
        if isinstance(result, _NotStartedOver):
            self._starting_over = None
            self._apply_answer(result.entry, result.saved, result.answer, start_over=True)
            return
        self._settle_start_over()
        if isinstance(result, _PausedAgain) and continuing is not None:
            refreshed = _refreshed(continuing, result.document)
            self.durable.store.save(refreshed)
            self.durable.hold(refreshed)
            self._window.status_label.setText(
                f"{_LABELS[operation]} was continued elsewhere and paused again at "
                f"{refreshed.done:,} of {refreshed.total:,} tracks done. Continue again to go on "
                "from there."
            )
            return
        if isinstance(result, (_NoLongerPaused, _PausedAgain)):
            self.durable.finished()
            self.job.state = "idle"
            self.job.progress.reset()
            reason = result.reason if isinstance(result, _NoLongerPaused) else _GONE
            self._window.status_label.setText(
                f"{_LABELS[operation]} can't continue from here: {reason}."
            )
            return
        pause_id = result.get("desktop_paused_run_id")
        if isinstance(pause_id, str):
            segment = result.get("desktop_paused_segment")
            self._keep(scope, pause_id, segment if type(segment) is int else None)
            # 0.8.62 (round 4): a Cancel the server answered with a pause did not cancel it.
            note = (
                "was not cancelled: the background server paused it instead. It stays paused; "
                "Cancel again to discard its progress."
                if cancelled
                else "paused. Continue when ready."
            )
        else:
            self.durable.finished()
            self.was_cancelled = bool(result.get("desktop_cancelled", result.get("cancelled")))
            note = "cancelled." if self.was_cancelled else "finished."
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue(changed_paths=scope.paths)
        self._window.activity_controller.mark_stale()
        self._window.status_label.setText(f"{SERVER_MODE_LABEL} · {_LABELS[operation]} {note}")

    @Slot(str, str)
    def _failed(self, _operation: str, message: str) -> None:
        self.failure = message
        with self._live_lock:
            self._live = None
        continuing, self._continuing = self._continuing, None
        starting = self._starting_over
        with self._live_lock:
            ended = self._start_over_ended
        self._settle_start_over()
        self.job.release()
        if continuing is not None:
            # The server could not be reached: the paused job stays paused here.
            self.durable.hold(continuing)
        elif starting is not None and not ended and starting[0] is None:
            # A Start over whose paused segment did not end: the paused job stays paused.
            self.durable.hold(starting[1])
        else:
            self.durable.finished()
            if starting is not None and not ended and starting[0] is not None:
                starting[0].durable.hold(starting[1])
        self._window.status_label.setText(message)

    def _keep(self, scope: _TrackScope, run_id: str, segment: int | None) -> None:
        """The run paused on the server: keep it on disk, with the segment that paused
        (Continue after a restart too; round 4: Cancel ends only that segment)."""

        progress = self.job.progress
        total = max(len(scope.paths), int(progress.total or 0))
        details: dict[str, Any] = {"operation": scope.operation, "run_id": run_id}
        if segment is not None:
            details["segment"] = segment
        checkpoint = JobCheckpoint(
            job=JOB_KEY,
            remaining=tuple(str(path) for path in scope.paths),
            done=min(max(0, progress.done), total),
            total=total,
            unit="tracks",
            label=_LABELS[scope.operation],
            active_seconds=progress.elapsed_seconds() if progress.started else 0.0,
            paused_at=checkpoint_now(),
            details=details,
        )
        self.durable.store.save(checkpoint)
        self.durable.hold(checkpoint)

    # ---- Cancel --------------------------------------------------------------------------------

    def _cancel(self) -> None:
        """Cancel: a running job's run is cancelled by its own poll (``control``); a paused one's
        segment is cancelled on the server, and the job goes once the server confirms it."""

        if self._runner.busy:
            if self.job.cancellation is not None:
                self.job.cancellation.request_cancel()
            return
        saved = self.durable.saved
        if saved is None or not saved.details.get("run_id"):
            self.durable.finished()
            self.job.state = "idle"
            return
        self._cancel_paused(None, saved)

    def _cancel_paused(self, entry: ShelvedRun | None, saved: JobCheckpoint) -> None:
        """0.8.62 (round 4): Cancel the paused segment ``saved`` names, off the GUI thread; the
        answer decides what is kept (``_apply_answer``)."""

        connect: Callable[[], DesktopServer | None] = (
            self._window.writer_lease_controller.connect_tool_server
        )

        def work(_progress: Progress) -> tuple[ShelvedRun | None, JobCheckpoint, _CancelAnswer]:
            try:
                server = connect()
            except DesktopServerUnavailable:
                server = None
            return entry, saved, _cancel_segment(server, saved)

        if not self._cancels.start("cancel", work):
            self._apply_answer(
                entry,
                saved,
                _CancelAnswer(False, False, "another Cancel is already on its way"),
            )
            return
        self._cancel_pending = (entry, saved)

    @Slot(str, object)
    def _cancel_answered(self, _phase: str, value: object) -> None:
        self._cancel_pending = None
        entry, saved, answer = cast("tuple[ShelvedRun | None, JobCheckpoint, _CancelAnswer]", value)
        self._apply_answer(entry, saved, answer)

    @Slot(str, str)
    def _cancel_failed(self, _phase: str, _message: str) -> None:
        """A Cancel whose request failed unexpectedly: the job stays paused here (never left
        Cancelling), and nothing is said to be cancelled."""

        pending, self._cancel_pending = self._cancel_pending, None
        if pending is None:
            return
        entry, saved = pending
        self._apply_answer(
            entry,
            saved,
            _CancelAnswer(False, False, "the background server's answer could not be read"),
        )

    def _apply_answer(
        self,
        entry: ShelvedRun | None,
        saved: JobCheckpoint,
        answer: _CancelAnswer,
        *,
        start_over: bool = False,
    ) -> None:
        """What a Cancel's answer leaves here: the job goes only when its segment ended or the
        run is no longer this window's; otherwise it stays paused (refreshed when it paused
        again under another segment), and the status line says what happened."""

        job, durable = (self.job, self.durable) if entry is None else (entry.job, entry.durable)
        label = job.label or _LABELS.get(str(saved.details.get("operation") or ""), "The job")
        verb = "Start over did not start" if start_over else f"{label} was not cancelled"
        if answer.ended or answer.forget:
            if entry is None:
                durable.finished()
                job.state = "idle"
                job.progress.reset()
            else:
                self._drop(entry)
            if answer.ended:
                said = f"{label} cancelled on the background server. Its progress was discarded."
                if answer.reason:
                    said = f"{label}: {answer.reason}. Its progress was discarded."
            else:
                said = f"{verb}: {answer.reason}. It is no longer listed here."
            self._window.status_label.setText(said)
            self._window.activity_controller.mark_stale()
            return
        if answer.document is not None:
            refreshed = _refreshed(saved, answer.document)
            durable.store.save(refreshed)
            durable.hold(refreshed)
            self._window.status_label.setText(
                f"{verb}: it was continued elsewhere and paused again at {refreshed.done:,} of "
                f"{refreshed.total:,} tracks done. Choose again to cancel or continue it."
            )
            return
        durable.hold(saved)
        self._window.status_label.setText(f"{verb}: {answer.reason}. {_STILL_PAUSED}.")

    # ---- closing -------------------------------------------------------------------------------

    def shutdown(self) -> None:
        """The window closes: a run closing paused ("Pause it") is kept on disk, so the track
        menu offers its Continue at the next start; nothing is delivered to the window later."""

        with self._live_lock:
            live = self._live
        report = self._window.__dict__.get("_close_policy_report")
        paused_ids = getattr(report, "server_paused", ())
        # Paused by the close policy, or by a Pause whose answer had not arrived yet.
        pausing = self.job.state == "stopping" and self.job.controls.keeps_on_pause
        if (
            live is not None
            and (live[1] in paused_ids or pausing)
            and not self.job.cancel_requested
        ):
            self._keep(*live)
        self._runner.discard()
        self._cancels.discard()


def _segment_of(saved: JobCheckpoint) -> int | None:
    segment = saved.details.get("segment")
    return segment if type(segment) is int else None


def _refreshed(saved: JobCheckpoint, document: Mapping[str, Any]) -> JobCheckpoint:
    """``saved`` with the counts and segment of the run as ``document`` shows it now (it paused
    again under another segment)."""

    progress = document.get("progress")
    progress = progress if isinstance(progress, Mapping) else {}
    done, total = progress.get("done"), progress.get("total")
    scope = max(len(saved.remaining), total if type(total) is int and total > 0 else saved.total)
    count = min(max(0, done if type(done) is int else saved.done), scope)
    details = dict(saved.details)
    segment = document.get("segment")
    if type(segment) is int:
        details["segment"] = segment
    return replace(saved, done=count, total=scope, details=details, paused_at=checkpoint_now())


def _check_paused(
    server: DesktopServer, run_id: str, segment: int | None
) -> str | Mapping[str, Any] | None:
    """Can the paused run ``run_id`` continue now? None: yes; a reason: no; its document: it
    paused again under another segment than ``segment`` (another client continued it)."""

    try:
        document = server.get(run_id, items_limit=0)
    except DesktopServerRefused:
        return _GONE
    why = _why_not_paused(document)
    if why is not None:
        return why
    now = document.get("segment")
    if segment is not None and type(now) is int and now != segment:
        return document
    return None


def _cancel_segment(server: DesktopServer | None, saved: JobCheckpoint) -> _CancelAnswer:
    """0.8.62 (round 4): Cancel exactly the paused segment ``saved`` names and say what the
    server did (never an error: the caller keeps the job unless it ended or is gone)."""

    run_id = str(saved.details.get("run_id") or "")
    if server is None:
        return _CancelAnswer(False, False, _NOT_WRITER)
    if not run_id:
        return _CancelAnswer(False, True, _GONE)
    segment = _segment_of(saved)
    try:
        if segment is None:
            # Kept before segments were recorded: the segment paused now, read first, so an
            # unqualified Cancel never reaches a running segment.
            document = server.get(run_id, items_limit=0)
            if document.get("status") != "paused" or type(document.get("segment")) is not int:
                return _answer_from(document, None)
            segment = int(document["segment"])
        answer = server.control(run_id, "cancel", paused_segment=segment)
    except DesktopServerRefused:
        return _reread(server, run_id, segment)
    except DesktopServerUnavailable:
        return _CancelAnswer(False, False, _UNREACHABLE)
    if answer.get("status") == "cancelled":
        return _CancelAnswer(True, True)
    return _reread(server, run_id, segment)


def _reread(server: DesktopServer, run_id: str, segment: int | None) -> _CancelAnswer:
    """The server did not confirm the Cancel: what the run is now."""

    try:
        document = server.get(run_id, items_limit=0)
    except DesktopServerRefused:
        return _CancelAnswer(False, True, f"{_GONE}, so nothing was cancelled")
    except DesktopServerUnavailable:
        return _CancelAnswer(False, False, _UNREACHABLE)
    return _answer_from(document, segment)


def _answer_from(document: Mapping[str, Any], segment: int | None) -> _CancelAnswer:
    status = str(document.get("status") or "")
    if status == "cancelled":
        return _CancelAnswer(True, True, "it was already cancelled on the background server")
    if status == "paused":
        now = document.get("segment")
        if segment is not None and type(now) is int and now != segment:
            return _CancelAnswer(False, False, "", document=document)
        return _CancelAnswer(False, False, "the background server did not cancel it")
    if status in {"queued", "running"}:
        return _CancelAnswer(False, True, f"{_NOT_PAUSED['running']}, so nothing was cancelled")
    return _CancelAnswer(False, True, f"{_NOT_PAUSED.get(status, _GONE)}, so nothing was cancelled")


__all__ = ["JOB_KEY", "TrackServerRuns"]
