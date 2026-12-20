"""A tool dialog's long write as a job of the window, with a Pause kept on disk (0.8.62).

Every long job has Start, Pause, Continue and Cancel; Pause holds at the next
safe point and keeps the progress on disk, also when the window closes, and Continue works after a
restart. The Unreadable files list's removal and Past removals to review's swaps run in dialogs
that come and go, so their job belongs to the window (``ShellWiring`` makes it when the window is
built): it shows in the activity strip and on Home while its dialog is closed, a paused one an
earlier session left shows paused at "N of M done", and Continue opens the dialog, which previews
what is left again and asks for the confirmation again (a write job never renews it silently).

``DialogWriteJob`` is that job: a ``WindowJob`` (key, label, unit, the shared controls with
``writes_files``), its ``DurableJob`` checkpoint, the stop flag its dialog's write checks between
items (Pause and Cancel both set it; ``WindowJob.cancel_requested`` tells them apart), and the
bar of shared controls each dialog shows for it.

* the dialog calls ``begin(scope)`` when the write starts, ``advance`` with its progress, and
  ``ended(remaining)`` when it returns (``remaining`` empty: it finished); a Pause keeps
  ``remaining`` on disk and a Cancel or a finished write removes the checkpoint;
* ``closing()`` when the window closes mid-write: the write is paused at its next item and the
  scope not reported done is kept at once; ``keep_from_worker(remaining)`` lets the write's own
  thread replace it with the exact items left when it returns after the window has gone.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QWidget

from beatneat.application.job_checkpoints import JobCheckpoint, make_checkpoint
from beatneat.ui import review_messages as msg
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.window_jobs import JobControls, WindowJob

if TYPE_CHECKING:
    from beatneat.ui.job_controls import JobControlBar


class DialogWriteJob:
    """One dialog's long write on the window's job base (see the module)."""

    def __init__(
        self,
        window: Any,
        key: str,
        *,
        label: str,
        unit: str,
        controls: JobControls,
        continue_saved: Callable[[JobCheckpoint], bool],
    ) -> None:
        self._window = window
        self.stop = threading.Event()
        self._busy = False
        self._scope: tuple[str, ...] = ()
        self._details: dict[str, Any] = {}
        self.job: WindowJob[Any] = WindowJob(
            key,
            label=label,
            unit=unit,
            controls=controls,
            busy=lambda: self._busy,
            on_stop=self.stop.set,
        )
        self.durable = DurableJob(self.job, checkpoint_store(window), start_rest=continue_saved)
        register = getattr(window, "register_tool_job", None)
        if callable(register):
            register(self.job)
        self.durable.restore()

    @property
    def running(self) -> bool:
        return self._busy

    @property
    def saved(self) -> JobCheckpoint | None:
        return self.durable.saved

    @property
    def scope(self) -> tuple[str, ...]:
        """The running write's items, in order (empty when none runs)."""

        return self._scope

    def bar(self, parent: QWidget, prefix: str) -> JobControlBar:
        """The shared Pause, Continue and Cancel for this job in ``parent`` (a dialog), which
        the activity strip's timer refreshes."""

        from beatneat.ui.job_controls import JobControlBar

        bar = JobControlBar(prefix, lambda: [self.job], parent=parent)
        self.job.bar = bar
        # The dialog goes; the job stays the window's (Home's Continue then opens a new one).
        bar.destroyed.connect(lambda *_args: self._forget_bar(bar))
        register = getattr(self._window, "register_tool_job", None)
        if callable(register):
            register(self.job, bar)
        return bar

    def _forget_bar(self, bar: QWidget) -> None:
        if self.job.bar is bar:
            self.job.bar = None

    # ---- one write ---------------------------------------------------------------------------

    def begin(
        self,
        scope: Sequence[str],
        *,
        carried: bool = False,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """The write of ``scope`` (its items in order) starts (``carried``: it continues a
        paused one, so the line goes on over the whole scope; ``details``: what its checkpoint
        keeps beside the items, such as how it was confirmed)."""

        self.stop.clear()
        self._scope = tuple(scope)
        self._details = dict(details or {})
        self._busy = True
        self.job.begin(len(self._scope), carried=carried and self.job.state == "stopped")

    def advance(self, done: int, total: int | None = None) -> None:
        if self._busy:
            self.job.advance(done, total if total else None)

    def ended(self, remaining: Sequence[str]) -> None:
        """The write returned: ``remaining`` (in order) is what it did not reach. A Pause keeps
        it; a Cancel (or nothing left) removes the checkpoint."""

        cancelled = self.job.cancel_requested
        total = self.job.progress.total
        details = self._details
        self._busy = False
        self._scope = ()
        self.job.release()
        if cancelled or not remaining:
            self.durable.finished()
            if not cancelled:
                self.job.state = "finished"
            return
        self.durable.keep(list(remaining), total=total, details=details)

    def failed(self) -> None:
        """The write failed: nothing is left to continue (its result says what happened)."""

        self._busy = False
        self._scope = ()
        self.job.release()
        self.durable.finished()

    # ---- the window closes ---------------------------------------------------------------------

    def closing(self) -> None:
        """The window closes during the write: it pauses at its next item, and what it has not
        reported done is kept now (the write's thread keeps the exact rest when it returns)."""

        if not self._busy:
            return
        self.stop.set()
        if self.job.cancel_requested:
            self.durable.finished()
            return
        done = min(len(self._scope), max(0, self.job.progress.done - self.job._offset))
        left = self._scope[done:]
        if left:
            self.durable.keep(list(left), total=self.job.progress.total, details=self._details)

    def keep_from_worker(self, remaining: Sequence[str], *, cancelled: bool) -> None:
        """On the write's own thread after the window closed: the exact items left replace the
        checkpoint ``closing`` kept (a Cancel or a finished write removes it). Only the store's
        file is written here."""

        store = self.durable.store
        if cancelled or not remaining:
            store.clear(self.job.key)
            return
        progress = self.job.progress
        store.save(
            make_checkpoint(
                self.job.key,
                list(remaining),
                total=progress.total,
                unit=self.job.unit,
                label=self.job.label,
                active_seconds=progress.elapsed_seconds() if progress.started else 0.0,
                details=self._details,
            )
        )


# ---- the two dialogs' jobs (kept here, so building the window imports no dialog) ----------------

UNREADABLE_REMOVAL_KEY = "unreadable_removal"
UNREADABLE_REMOVAL_CONTROLS = JobControls(
    pause=True,
    stop=True,
    continue_after_stop=True,
    writes_files=True,
    pause_note=(
        "Pause after the current file: the files removed so far stay removed, and the files "
        "left are kept, also when you close BeatNeat. Continue checks them again and asks you "
        "to confirm them."
    ),
    stop_note=(
        "End after the current file and forget the files left; it asks first. The files removed "
        "so far stay removed, and Restore brings them back."
    ),
    continue_note=(
        "Open the Unreadable files list, check the files left again and confirm them. Declining "
        "keeps the removal paused."
    ),
)
DUPLICATE_SWAPS_KEY = "duplicate_swaps"
DUPLICATE_SWAPS_CONTROLS = JobControls(
    pause=True,
    stop=True,
    continue_after_stop=True,
    writes_files=True,
    pause_note=(
        "Pause after the current swap: each swap started is finished, and the swaps not started "
        "are kept, also when you close BeatNeat. Continue checks them again and asks you to "
        "confirm them."
    ),
    stop_note=(
        "End after the current swap and forget the swaps not started; it asks first. The swaps "
        "carried out stay carried out, and Activity shows how to bring their copies back."
    ),
    continue_note=(
        "Open Past removals to review, check the swaps left again and confirm them. Declining "
        "keeps the swaps paused."
    ),
)


# 0.8.65: Activity's "Undo all it wrote…" of a stopped Bulk Apply (``ui/activity_wiring``).
STOPPED_BATCH_UNDO_KEY = "stopped_batch_undo"
STOPPED_BATCH_UNDO_CONTROLS = JobControls(
    pause=True,
    stop=True,
    continue_after_stop=True,
    writes_files=True,
    pause_note=(
        "Pause after the current file: the files put back so far stay put back, and the files "
        "left are kept, also when you close BeatNeat. Continue checks them again and asks you "
        "to confirm them."
    ),
    stop_note=(
        "End after the current file and forget the files left; it asks first. The files put "
        "back so far stay put back, and the files left keep their changes, each "
        "with its own Undo."
    ),
    continue_note=(
        "Check the files the stopped Bulk Apply wrote again and confirm them. Declining keeps "
        "the Undo paused."
    ),
)


def stopped_batch_undo_job(
    window: Any, continue_saved: Callable[[JobCheckpoint], bool]
) -> DialogWriteJob:
    """Putting back everything a stopped Bulk Apply wrote (``ui/activity_wiring``)."""

    return DialogWriteJob(
        window,
        STOPPED_BATCH_UNDO_KEY,
        label="Undoing Review changes",
        unit="files",
        controls=STOPPED_BATCH_UNDO_CONTROLS,
        continue_saved=continue_saved,
    )


def unreadable_removal_job(
    window: Any, continue_saved: Callable[[JobCheckpoint], bool]
) -> DialogWriteJob:
    """The Unreadable files list's removal (``ui/unreadable_files_dialog``)."""

    return DialogWriteJob(
        window,
        UNREADABLE_REMOVAL_KEY,
        label="Removing unreadable files",
        unit="files",
        controls=UNREADABLE_REMOVAL_CONTROLS,
        continue_saved=continue_saved,
    )


def duplicate_swaps_job(
    window: Any, continue_saved: Callable[[JobCheckpoint], bool]
) -> DialogWriteJob:
    """Past removals to review's swaps (``ui/duplicate_swaps_dialog``)."""

    return DialogWriteJob(
        window,
        DUPLICATE_SWAPS_KEY,
        label="Carrying out swaps",
        unit="swaps",
        controls=replace(
            DUPLICATE_SWAPS_CONTROLS,
            pause_note=msg.DUP_HISTORY_PAUSE(),
            stop_note=msg.DUP_HISTORY_STOP(),
            continue_note=msg.DUP_HISTORY_CONTINUE(),
        ),
        continue_saved=continue_saved,
    )


__all__ = [
    "DUPLICATE_SWAPS_KEY",
    "STOPPED_BATCH_UNDO_KEY",
    "UNREADABLE_REMOVAL_KEY",
    "DialogWriteJob",
    "duplicate_swaps_job",
    "stopped_batch_undo_job",
    "unreadable_removal_job",
]
