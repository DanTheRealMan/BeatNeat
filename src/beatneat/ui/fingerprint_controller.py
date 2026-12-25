"""Fingerprinting from the desktop: the acoustic fingerprints of the selected tracks.

``FingerprintController`` runs the fingerprint job (a ``FingerprintWorker`` on its own thread,
``WindowJob`` key ``fingerprint``) for the selected tracks or the ones automated processing hands
it, in batches when fingerprinting runs automatically after a scan: per-file progress, an
estimated time left from this job and the history, the finished job's summary, and the next
automatic batch. Closing the window asks the job to stop after the current file and waits for it.
The shared controls (0.8.22, 0.8.61): Pause ends after the current file and keeps the files
left for Continue; Cancel ends there and forgets them, so the next Start begins fresh (the
fingerprints stored so far stay).
0.8.62: the files a Pause left are kept on disk (``ui/durable_job``), also when closing the
window ends the job at its safe point, so after a restart the job shows paused at "N of M files
done", Start asks "Continue from N of M" or "Start over", and Continue fingerprints exactly
those files. A paused automatic batch continues that batch, then the automatic cycle goes on.
Fingerprinting reads files and records fingerprints; it never writes a media file.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QThread, Slot

from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.application.unreadable_files import unreadable_summary
from beatneat.db.repositories import InventoryRepository
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import FingerprintWorker, ScanCancellationToken
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.home_workspace import plural
from beatneat.ui.job_choices import guard_start
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.window_jobs import ITEM_LOOP, JobController, WindowJob
from beatneat.ui.window_text import batch_eta_label, safe_status_error
from beatneat.ui.write_access_question import SameClick

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


class FingerprintController(JobController):
    """Runs fingerprint jobs for the selected tracks or automated batches."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.job: WindowJob[FingerprintWorker] = WindowJob(
            "fingerprint",
            closing_status="Cancelling fingerprint job before exit...",
            label="Fingerprinting",
            controls=ITEM_LOOP,
        )
        self._fingerprint_paths: tuple[Path, ...] = ()
        self._fingerprint_done = 0
        self._fingerprint_automatic = False
        self._fingerprint_workflow_operation_id: str | None = None
        # 0.8.62: the files a Pause left, on disk (Continue after a restart too).
        self.durable = DurableJob(
            self.job, checkpoint_store(window), start_rest=self._continue_remaining
        )

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    @property
    def _fingerprint_left(self) -> tuple[Path, ...]:
        """The files a Pause left for Continue (none after a Cancel or a finished job)."""

        saved = self.durable.saved
        return () if saved is None else saved.paths()

    def restore_paused(self) -> None:
        """0.8.62, once the window is built: fingerprinting an earlier session paused shows
        paused at its position, so Start asks Continue or Start over."""

        saved = self.durable.restore()
        if saved is not None:
            self._window.status_label.setText(
                f"Fingerprinting paused · {saved.done:,} of {saved.total:,} files done · "
                "Continue fingerprints the rest"
            )

    def _continue_remaining(self, saved: JobCheckpoint) -> bool:
        """Continue after a Pause: fingerprint exactly the files the paused job did not reach
        (a paused automatic batch, then the automatic cycle goes on)."""

        paths = saved.paths()
        if not paths or self._window._reject_start_while_busy():
            return False
        automatic = bool(saved.details.get("automatic"))
        self._window._automatic_fingerprint_cycle = automatic
        self.start_fingerprinting_paths(paths, automatic=automatic, carried=True)
        return True

    @Slot()
    def start_fingerprinting_selected(self) -> None:
        """Capture selected rows immutably and fingerprint them outside the GUI thread (0.8.61:
        a paused job asks first: Continue from where it paused, or Start over)."""
        if self._window._reject_start_while_busy():
            return
        if not guard_start(self._window, self.job):
            return
        # 0.8.34: every row of the filter while Select all holds them.
        paths = self._window.library_actions_controller.selected_inventory_paths()
        if not paths:
            self._window.status_label.setText("Select at least one inventory row to fingerprint")
            return
        if self._window.track_menu_controller.run_selected_on_server(
            "library.fingerprint",
            paths,
            action="fingerprint the selected tracks",
            retry=SameClick(
                self.start_fingerprinting_selected,
                self._window.library_actions_controller.selected_inventory_paths,
                "Fingerprint",
            ),
        ):
            return
        self._window._automatic_fingerprint_cycle = False
        self.start_fingerprinting_paths(paths, automatic=False)

    def start_fingerprinting_paths(
        self, paths: tuple[Path, ...], *, automatic: bool, carried: bool = False
    ) -> None:
        """Run one immutable local fingerprint batch outside the GUI thread (``carried``:
        Continue after a Pause, so progress goes on over the whole scope)."""

        self._fingerprint_paths = paths
        self._fingerprint_done = 0
        self._fingerprint_automatic = automatic
        self.job.begin(len(paths), carried=carried)
        self.job.started_at = time.monotonic()
        self.job.total = len(paths)
        self.job.historical_seconds_per_item = self._window._historical_eta_seconds_per_item(
            "fingerprint"
        )
        self._fingerprint_workflow_operation_id = self._window._record_workflow_activity(
            operation_kind="research",
            event_type="STARTED",
            source_path=f"{len(paths)} selected Library files",
            message=f"Fingerprinting started for {plural(len(paths), 'selected Library file')}.",
        )
        adapter = self._window._configured_fingerprint_adapter(self._window._user_settings)
        service = FingerprintService(self._window._session_factory, adapter)
        self.job.cancellation = ScanCancellationToken()
        self.job.thread = QThread(self._window)
        self.job.worker = FingerprintWorker(service, paths, self.job.cancellation)
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.file_started.connect(self._on_fingerprint_file_started)
        self.job.worker.progress.connect(self._on_fingerprint_progress)
        self.job.worker.finished.connect(self._on_fingerprint_finished)
        self.job.worker.failed.connect(self._on_fingerprint_failed)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_fingerprint_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._window.library_page.fingerprint_button.setEnabled(False)
        self._window.library_page.identify_button.setEnabled(False)
        self._window.library_page.scan_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=True)
        self._window.cancel_button.setEnabled(True)
        self._window.progress_bar.setRange(0, len(paths))
        self._window.progress_bar.setValue(0)
        self._window.progress_bar.show()
        scope_label = "automatic" if automatic else "selected"
        initial_eta = batch_eta_label(
            started_at=self.job.started_at,
            completed=0,
            total=len(paths),
            historical_seconds_per_unit=self.job.historical_seconds_per_item,
        )
        self._window.status_label.setText(
            f"Fingerprinting 0 of {len(paths)} {scope_label} files · {initial_eta}"
        )
        thread_lifetime.start_worker(self.job.thread, self.job.worker)

    @Slot(int, int, str)
    def _on_fingerprint_file_started(self, _index: int, _total: int, path_text: str) -> None:
        self._window.inventory_model.set_live_stage(
            Path(path_text), column=4, label="Fingerprinting…"
        )

    @Slot(int, int, str)
    def _on_fingerprint_progress(self, completed: int, total: int, path_text: str) -> None:
        self._window.progress_bar.setValue(completed)
        self._fingerprint_done = completed
        self.job.advance(completed, total)
        self._window._queue_live_list_refresh(Path(path_text), review=True, duplicates=True)
        eta = batch_eta_label(
            started_at=self.job.started_at,
            completed=completed,
            total=total,
            historical_seconds_per_unit=self.job.historical_seconds_per_item,
        )
        self._window.status_label.setText(
            f"Fingerprinting {completed} of {total} · {Path(path_text).name} · {eta}"
        )

    @Slot(int, int, int, bool)
    def _on_fingerprint_finished(
        self, ready: int, blocked: int, failed: int, cancelled: bool
    ) -> None:
        if cancelled and self.job.cancel_requested:
            # 0.8.61: Cancel: the fingerprints stored so far stay; nothing is left to continue.
            self._window._automatic_fingerprint_cycle = False
            self.durable.finished()
            self._window.status_label.setText(
                f"Fingerprinting cancelled · {ready} persisted, {blocked} blocked, {failed} failed"
            )
        elif cancelled:
            self._window._automatic_fingerprint_cycle = False
            # 0.8.22: the files a Pause left; Continue fingerprints them. 0.8.62: on disk, so a
            # Pause (or closing the window) survives a restart.
            self.durable.keep(
                self._fingerprint_paths[self._fingerprint_done :],
                details={"automatic": self._fingerprint_automatic},
            )
            left = len(self._fingerprint_left)
            self._window.status_label.setText(
                f"Fingerprinting paused · {ready} persisted, {blocked} blocked, {failed} failed"
                + (f" · {left:,} left · Continue fingerprints them" if left else "")
            )
        else:
            self.durable.finished()
            # 0.8.x (unreleased; part Y): why the failed files can't be read, in plain words.
            unreadable = ""
            if failed:
                try:
                    unreadable = unreadable_summary(
                        self._window._session_factory, self._fingerprint_paths
                    )
                except Exception:  # the counts stay; Library health says the same
                    unreadable = ""
            self._window.status_label.setText(
                f"Fingerprint complete · {ready} generated and persisted, "
                f"{blocked} blocked, {failed} failed" + (f" · {unreadable}" if unreadable else "")
            )
            self._window.shell.announce(
                f"Fingerprinted {plural(ready, 'file')}.",
                f"{blocked + failed:,} need attention: {blocked:,} blocked, {failed:,} failed."
                + (f" {unreadable} (Home > Library health > Show files)." if unreadable else "")
                if blocked or failed
                else "Every fingerprint was stored.",
                view=self._window.shell.view_workspace(Workspace.LIBRARY),
                job=self.job.thread,
            )
        self._window.status_label.setToolTip(
            "Completed fingerprints are stored in the inventory database. Rows may move or "
            "leave this view when a fingerprint-state sort or filter is active. Hover the "
            "Fingerprint cell for its persisted ID, duration, and completion time."
        )
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="CANCELLED" if cancelled else "COMPLETED",
            source_path=f"{self.job.total} selected Library files",
            message=self._window.status_label.text(),
            operation_id=self._fingerprint_workflow_operation_id,
        )
        self._fingerprint_workflow_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.progress_bar.hide()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)

    @Slot(str)
    def _on_fingerprint_failed(self, message: str) -> None:
        # Nothing is offered to continue after a failure (the fingerprints stored stay, and the
        # files still missing one are found again by the next run).
        self.durable.finished()
        self._window.status_label.setText("Fingerprint job failed")
        self._window.status_label.setToolTip(safe_status_error(message))
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="FAILED",
            source_path=f"{self.job.total} selected Library files",
            message=f"Fingerprinting failed: {safe_status_error(message)}",
            operation_id=self._fingerprint_workflow_operation_id,
        )
        self._fingerprint_workflow_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.progress_bar.hide()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)

    @Slot()
    def _on_fingerprint_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        self.job.release()
        self.job.historical_seconds_per_item = None
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
        elif (
            self._window._automatic_fingerprint_cycle
            and self.start_next_automatic_fingerprint_batch()
        ):
            return
        else:
            self._window.library_actions_controller.update_library_actions()

    def start_next_automatic_fingerprint_batch(self) -> bool:
        """Drain the next bounded pending batch after a successful scan or prior batch."""

        with self._window._session_factory() as session:
            paths = InventoryRepository(session).list_pending_fingerprint_paths(limit=500)
        if not paths:
            self._window._automatic_fingerprint_cycle = False
            self._window.status_label.setText("Automatic fingerprinting complete")
            self._window.library_actions_controller.update_library_actions()
            return False
        self.start_fingerprinting_paths(paths, automatic=True)
        return True
