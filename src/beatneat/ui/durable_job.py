"""A desktop job whose Pause keeps its exact remaining scope on disk (0.8.62).

Pause holds at the next safe point, keeps the progress **on disk**, lets go of
the database writer and the workers, and survives closing the window or restarting the computer;
Start then offers "Continue from N of M" or "Start over"; Cancel discards the progress. The jobs
that run in the window's own process kept what a Pause left in memory until 0.8.62.

``DurableJob`` adds that to one ``WindowJob`` (``ui/window_jobs.py``) with the checkpoints of
``application/job_checkpoints.py``:

* the job's owner calls ``keep(remaining)`` when its work ended at a safe point without a Cancel
  (a Pause, or closing the window, which always pauses a job that runs in this process): the
  exact items left, in order, go to disk with the position and the measured active time;
* ``finished()`` when the work ended otherwise (it completed, or a Cancel ended it): the
  checkpoint goes;
* ``restore()`` once the window is built: a checkpoint an earlier session left shows the job
  paused at "N of M done", so the activity strip offers Continue and the job's Start asks
  Continue or Start over (``ui/job_choices.guard_start``);
* Continue (``WindowJob.on_continue``) hands the checkpoint to ``start_rest``, which starts the
  remaining items as a continued run (``WindowJob.begin(..., carried=True)``), so the line goes on
  over the whole scope and the estimate keeps the measured rate;
* Cancel and Start over (``WindowJob.on_discard``) remove it.

A job whose own Pause holds its worker between items (``ScanCancellationToken.request_pause``)
keeps the worker in memory while it holds; closing the window ends such a hold at the safe point
and the remaining scope is kept here like a Pause's.

0.8.62 (T0991): a checkpoint that can't be continued is set aside with a plain notice instead of
being offered (``JobCheckpointStore.load``), and restoring one never stops the window from
opening. A failed write is said in the window's status line and the job's Continue tooltip (the
job can be continued only until the window closes). A Continue first marks its checkpoint in use
(``JobCheckpointStore.mark_in_use``), so a place that was continued but never saved again is not
offered after a restart; when even that can't be written, the Continue is refused in plain words.
The window shows each notice once (``checkpoint_store``: its status line and a message).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.application.job_checkpoint_details import job_name
from beatneat.application.job_checkpoints import (
    WRITE_FAILED,
    JobCheckpoint,
    JobCheckpointStore,
    make_checkpoint,
)
from beatneat.db.engine import database_path_of

if TYPE_CHECKING:
    from beatneat.db.engine import SessionFactory
    from beatneat.ui.window_jobs import WindowJob

_STORE_ATTRIBUTE = "_job_checkpoint_store"
# The notices the window showed (newest last; tests read them).
NOTICES_ATTRIBUTE = "_checkpoint_notices"


class _NoticeRelay(QObject):
    """Carries a checkpoint notice from any thread (a job's own thread may write its checkpoint)
    to the window's GUI thread, where it is shown once."""

    noticed = Signal(str)

    def __init__(self, window: QObject) -> None:
        super().__init__(window)
        self._window = window
        self.noticed.connect(self._show)

    def tell(self, text: str) -> None:
        self.noticed.emit(text)

    @Slot(str)
    def _show(self, text: str) -> None:
        window = self._window
        shown = window.__dict__.setdefault(NOTICES_ATTRIBUTE, [])
        if isinstance(shown, list):
            shown.append(text)
        label = getattr(window, "status_label", None)
        if label is not None:
            label.setText(text)
            label.setToolTip(text)
        shell = getattr(window, "shell", None)
        announce = getattr(shell, "announce", None)
        if callable(announce):
            # After the window's start-up (a checkpoint set aside while it is being built).
            QTimer.singleShot(0, window, lambda: _announce(announce, text))


def _announce(announce: Callable[[str], object], text: str) -> None:
    try:
        announce(text)
    except (RuntimeError, AttributeError, TypeError):  # the window went meanwhile
        return


def checkpoint_store(window: object) -> JobCheckpointStore:
    """The window's one checkpoint store, beside its database (made once); its notices show in
    the window (``_NoticeRelay``)."""

    found = getattr(window, "__dict__", {}).get(_STORE_ATTRIBUTE)
    if isinstance(found, JobCheckpointStore):
        return found
    factory: SessionFactory | None = getattr(window, "_session_factory", None)
    database = None if factory is None else database_path_of(factory)
    store = JobCheckpointStore.beside(database)
    if isinstance(window, QObject):
        store.notify = _NoticeRelay(window).tell
    with_dict = getattr(window, "__dict__", None)
    if isinstance(with_dict, dict):
        with_dict[_STORE_ATTRIBUTE] = store
    return store


def store_for_factory(factory: SessionFactory | None) -> JobCheckpointStore:
    """A checkpoint store for a session factory's database (a tool window's own service)."""

    return JobCheckpointStore.beside(None if factory is None else database_path_of(factory))


class DurableJob:
    """One job's checkpoint on disk and its Continue (see the module)."""

    def __init__(
        self,
        job: WindowJob[Any],
        store: JobCheckpointStore,
        *,
        start_rest: Callable[[JobCheckpoint], bool],
        shown: Callable[[JobCheckpoint], tuple[int | None, int]] | None = None,
    ) -> None:
        self.job = job
        self.store = store
        self._start_rest = start_rest
        # What a held job's line shows, (scope, done); default the checkpoint's (total, done).
        # A job whose scope is counted as it goes (the coverage check) shows its count so far
        # with no scope.
        self._shown = shown
        self.saved: JobCheckpoint | None = None
        # 0.8.62 (T0991): the last keep could not be written (the job's Continue tooltip says so).
        self.write_failed = False
        self._continue_note = job.controls.continue_note
        job.on_continue = self.continue_
        job.continue_ready = self.ready
        earlier = job.on_discard

        def discard() -> None:
            self.discard()
            if earlier is not None:
                earlier()

        job.on_discard = discard

    def ready(self) -> bool:
        """A Pause left items for Continue (in this session or an earlier one)."""

        return self.saved is not None and bool(self.saved.remaining)

    def keep(
        self,
        remaining: Sequence[str | os.PathLike[str]],
        *,
        total: int | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> JobCheckpoint | None:
        """The work ended at a safe point without a Cancel: keep the items left on disk.
        ``total`` is the whole scope (default: the job's counted scope); nothing left means the
        job is done (``finished``)."""

        if not remaining:
            self.finished()
            return None
        progress = self.job.progress
        scope = total if total is not None else progress.total
        checkpoint = make_checkpoint(
            self.job.key,
            remaining,
            total=scope if scope is not None else progress.done + len(remaining),
            unit=self.job.unit,
            label=self.job.label,
            active_seconds=progress.elapsed_seconds() if progress.started else 0.0,
            details=details,
        )
        written = self.store.save(checkpoint)
        self.saved = checkpoint
        self._note_write(written or not self.store.durable)
        return checkpoint

    def _note_write(self, written: bool) -> None:
        """A failed write is in the job's Continue tooltip until a later one succeeds."""

        self.write_failed = not written
        note = (
            self._continue_note
            if written
            else WRITE_FAILED.format(name=job_name(self.job.key, self.job.label))
        )
        if self.job.controls.continue_note != note:
            self.job.controls = replace(self.job.controls, continue_note=note)

    def finished(self) -> None:
        """The work ended (completed, or cancelled): nothing is left to continue."""

        self.saved = None
        self.store.clear(self.job.key)
        if self.write_failed:
            self._note_write(True)

    def discard(self) -> None:
        """Cancel or Start over: the checkpoint goes."""

        self.finished()

    def restore(self) -> JobCheckpoint | None:
        """Show a checkpoint an earlier session left: the job is paused at its position, so the
        activity strip offers Continue and Start asks Continue or Start over."""

        if self.job.active() or self.saved is not None:
            return self.saved
        saved = self.store.load(self.job.key)
        if saved is None:
            return None
        try:
            self.hold(saved)
        except Exception:  # restoring a checkpoint never stops the window from opening
            self.saved = None
            self.job.progress.reset()
            self.job.state = "idle"
            self.store.set_aside(self.job.key, "unreadable", saved.label)
            return None
        return saved

    def hold(self, saved: JobCheckpoint) -> None:
        """Show ``saved`` as the paused job: a restored one, or one whose Continue asked for a
        new confirmation that was declined (it stays paused at its position; nothing is lost)."""

        self.saved = saved
        # A Continue that did not go ahead after all: the checkpoint is where the job is again.
        self.store.release_in_use(self.job.key)
        total, done = (saved.total, saved.done) if self._shown is None else self._shown(saved)
        self.job.progress.start(total, done=done, carried_seconds=saved.active_seconds)
        self.job.progress.pause()
        self.job.total = 0 if total is None else total
        self.job.state = "stopped"

    def continue_(self) -> bool:
        """Continue: start the items the paused run left (``start_rest``); the checkpoint stays
        on disk until the rest finishes or pauses again."""

        saved = self.saved
        if saved is None or not saved.remaining:
            return False
        # 0.8.62 (T0991): the checkpoint is marked in use first, so after a restart a place that
        # was continued but never saved again is set aside, not offered (repeating work). When
        # that can't be written the Continue is refused (the store says why) and stays paused.
        if not self.store.mark_in_use(saved):
            return False
        # 0.8.62 (round 2): cleared first, so a ``start_rest`` that ends at once and holds the
        # job paused again (a declined new confirmation, ``hold``) keeps what it held.
        self.saved = None
        if not self._start_rest(saved):
            if self.saved is None:
                self.saved = saved
            self.store.release_in_use(self.job.key)
            return False
        return True

    def still_paused(self, saved: JobCheckpoint) -> None:
        """A Continue that did not go ahead after all (its new confirmation was declined, or its
        preview failed): the job stays paused at ``saved``, whose checkpoint is still on disk."""

        self.saved = saved
        self.store.release_in_use(self.job.key)
        progress = self.job.progress
        if not progress.started:
            progress.start(saved.total, done=saved.done, carried_seconds=saved.active_seconds)
        progress.pause()
        self.job.state = "stopped"


__all__ = ["DurableJob", "checkpoint_store", "store_for_factory"]
