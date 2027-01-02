"""Scanning: the scope's folders and files, read-only scans, and the library coverage check.

``ScanController`` keeps the scope (the folders and files to scan, their recursion; the roots the
database remembers) and runs read-only scans on the job base (``WindowJob`` key ``scan``, a
``ScanWorker``): progress with an estimated time left from this scan, the
finished scan's summary, and the automated processing or fingerprinting a scan can start. It
also runs the library coverage check (key ``library_coverage``: which roots need a rescan after a
scan rule changed, and the audit with its banner's Scan these folders), read off the GUI thread.
0.8.62: the coverage check pauses and continues (Pause after the folder being listed keeps the
folders left and the counts so far on disk, also when the window closes; Continue lists only
the folders left; ``application/library_coverage`` and ``ui/durable_job``). Closing the window
asks a running scan to stop after the current file and waits for it. A scan reads files and
records the inventory; it never writes a media file. The window's public scope and scan methods
(``add_scope_root``, ``start_scan``, ...) delegate here.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QStandardItem
from PySide6.QtWidgets import QFileDialog
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.job_checkpoints import JobCheckpoint, make_checkpoint
from beatneat.application.library_coverage import (
    audit_library_coverage,
    rescan_status,
    walk_remaining,
)
from beatneat.application.scan_service import (
    ScanProgress,
    ScanResult,
    ScanService,
    _operation_scope_from_snapshot,
)
from beatneat.audio.formats import SUPPORTED_MEDIA_LABEL, file_dialog_filter
from beatneat.audio.media import inspect_media, is_supported_media_path
from beatneat.db.repositories import RootRepository, ScanJobRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_media_entries
from beatneat.ui import messages_pages as msg
from beatneat.ui import messages_progress as timing
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.background_workers import ScanCancellationToken, ScanWorker
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.home_workspace import plural
from beatneat.ui.job_choices import confirm_job_cancel, guard_start
from beatneat.ui.library_coverage_notice import rescan_roots, scan_roots_of
from beatneat.ui.library_coverage_settings import LibraryCoverageDisplay
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import measured_time_left, safe_status_error
from beatneat.ui.window_widgets import set_counted_progress

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.moved_folder_dialog import MovedFolderDialog

_SCOPE_PATH = Qt.ItemDataRole.UserRole + 1
_SCOPE_SORT = Qt.ItemDataRole.UserRole + 2
_MISSING: Final = "missing_folders"
# How long the window has for itself between two pages that read anew (``_places_changed``).
_NEXT_PAGE_MS: Final = 20


def _result_was_cancelled(result: object) -> bool:
    cancelled = getattr(result, "cancelled", False)
    return isinstance(cancelled, bool) and cancelled


def _files_seen(saved: JobCheckpoint) -> int:
    """The supported files a paused coverage check found before it paused."""

    value = saved.details.get("files_seen")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _result_files_seen(result: object) -> int:
    files_seen = getattr(result, "files_seen", 0)
    return files_seen if isinstance(files_seen, int) else 0


class ScanController(JobController):
    """Keeps the scan scope and runs scans and the library coverage check."""

    # 0.8.60: a new library coverage status was read (Home lists its needs).
    coverage_status_changed = Signal()

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22, 0.8.61: Pause ends the scan after its current batch and keeps it
        # resumable (the scan job's saved folders, on disk), Continue resumes it, and Cancel
        # ends it there and forgets the saved folders (the next scan starts over).
        self.job: WindowJob[ScanWorker] = WindowJob(
            "scan",
            closing_status=words.LIBRARY_SCAN_CLOSING(),
            before_close=self._pause_for_close,
            label="Scanning",
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the current batch of files is saved; the files read so far stay "
                    "in the Library and Continue scans the rest of the folders."
                ),
                stop_note=(
                    "End after the current batch of files is saved and forget where the scan "
                    "was; the files read so far stay in the Library and the next scan starts "
                    "over. It asks first."
                ),
            ),
            on_stop=self._stop_after_batch,
            on_continue=self._continue_scan,
            continue_ready=lambda: self._stopped_scan_job_id is not None,
            on_discard=self._discard_stopped_scan,
        )
        self._stopped_scan_job_id: str | None = None
        self._scan_phase = "reading"
        self._scan_files_seen = 0
        self._scan_total_is_exact = False
        self._scan_file = ""
        self._counter = TaskRunner(window, asked=False)
        self._counter.succeeded.connect(self._counted)
        self._counter.failed.connect(self._counted)
        self._count_stop: ScanCancellationToken | None = None
        self._scan_scope_label = "Library"
        self._scan_action_label = "Scanning"
        self._scan_eta_timer = QTimer(self._window)
        self._scan_eta_timer.setInterval(1_000)
        self._scan_eta_timer.timeout.connect(self._update_scan_eta)
        self._selected_scope_files: list[Path] = []
        # 0.7.88 (part A): the library coverage's status (roots needing a rescan) and audit,
        # off the GUI thread; each audit gets its own cancellation token (Cancel Check).
        self._library_coverage_runner = TaskRunner(self._window)
        self._library_coverage_runner.succeeded.connect(self._on_library_coverage_result)
        self._library_coverage_runner.failed.connect(self._on_library_coverage_failed)
        self._library_coverage_runner.progress.connect(self._on_library_coverage_progress)
        # 0.8.22: the coverage check (a walk of every folder, counted as it goes) can be
        # stopped; it runs on its TaskRunner, so the job follows the runner (``busy``).
        # 0.8.62: Pause keeps the walk's position on disk and Continue lists the folders left.
        self.coverage_job: WindowJob[QObject] = WindowJob(
            "library_coverage",
            cancellation=ScanCancellationToken(),
            label="Checking the library coverage",
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the folder being listed: the folders checked so far and their "
                    "counts are kept, also when you close BeatNeat, and Continue lists only "
                    "the folders left. The coverage check changes nothing."
                ),
                stop_note=(
                    "End the coverage check at the next folder and forget its progress, so the "
                    "next check walks every folder again. It asks first."
                ),
                continue_note="List the folders left and finish the coverage check.",
            ),
            busy=lambda: (
                self._library_coverage_runner.busy
                and self._library_coverage_runner.phase == "audit"
            ),
        )
        self.coverage_durable = DurableJob(
            self.coverage_job,
            checkpoint_store(window),
            start_rest=self._continue_coverage,
            # Counted as it goes: a paused check shows the files found so far, with no scope.
            shown=lambda saved: (None, _files_seen(saved)),
        )
        self._library_coverage_status: dict[str, Any] | None = None
        # 0.9.13: the library folders without their songs (``library.moved_folder.find``).
        self.missing_folders: list[dict[str, Any]] = []
        self._moved_folder: MovedFolderDialog | None = None
        self._to_read_anew: list[Callable[[], object]] = []
        self._read_anew_timer = QTimer(self)
        self._read_anew_timer.setInterval(_NEXT_PAGE_MS)
        self._read_anew_timer.timeout.connect(self._read_next_anew)
        self.library_coverage_display = LibraryCoverageDisplay()
        self.coverage_durable.restore()

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job, self.coverage_job)

    def _pause_for_close(self) -> None:
        if not self.job.cancel_requested:
            self._stop_after_batch()

    def _stop_after_batch(self) -> None:
        """Pause (or Cancel): the scan ends after its current batch (Pause keeps it resumable
        for Continue; Cancel forgets it, ``_discard_stopped_scan``)."""

        token = self.job.cancellation
        if token is not None:
            token.request_stop_after_current()
            token.request_cancel()

    def _discard_stopped_scan(self) -> None:
        """0.8.61: Cancel forgets the paused scan, so the next scan starts over."""

        self._stopped_scan_job_id = None

    def _continue_scan(self) -> bool:
        """Continue after a Pause: resume the scan where it paused."""

        job_id, self._stopped_scan_job_id = self._stopped_scan_job_id, None
        if job_id is None:
            return False
        self._window.job_surface_controller.resume_scan_job(job_id)
        return self.job.active()

    def shutdown(self) -> None:
        """The window is closing: the scan estimate's once-a-second timer stops."""

        self._scan_eta_timer.stop()
        self._stop_count()
        self._counter.close()
        self._read_anew_timer.stop()
        if self._moved_folder is not None:
            self._moved_folder.shutdown()

    def open_moved_folder(self, folder: str = "") -> None:
        """Music folder moved (0.9.13): compare both places and take the songs over."""

        from beatneat.ui.moved_folder_dialog import MovedFolderDialog

        window, dialog = self._window, self._moved_folder
        if dialog is None:
            lease = window.writer_lease_controller
            dialog = MovedFolderDialog(
                window._create_ui_automation_service,
                server_factory=lease.connect_tool_server,
                refused=lambda action, retry: lease.refuse_without_server(action, retry=retry),
                parent=window,
            )
            window.register_tool_job(dialog.job.job)
            dialog.places_changed.connect(self._places_changed)
            self._moved_folder = dialog
        with window._session_factory() as session:
            roots = [str(root.path) for root in RootRepository(session).list_roots()]
        dialog.open_for(roots, folder)

    @Slot()
    def _places_changed(self) -> None:
        """The songs of a folder are at another place now, or back: show the Library anew. One
        page after the other: each starts reads, and all in one turn the window stood still for
        half a second with 300,000 songs."""

        window = self._window
        self.missing_folders = []
        self._to_read_anew = [
            window.settings_form.refresh_from_database,
            self.load_roots,
            window.inventory_model.reload,
            window.review_queue_controller.reload_review_queue,
            window.library_actions_controller.update_scope_actions,
            window.library_page.refresh_summary,
            self.refresh_library_coverage,
        ]
        self._read_anew_timer.start()

    @Slot()
    def _read_next_anew(self) -> None:
        if self._to_read_anew:
            self._to_read_anew.pop(0)()
        if not self._to_read_anew:
            self._read_anew_timer.stop()

    def add_scope_root(self, path: Path, *, recursive: bool) -> None:
        """Persist a folder selection with its explicit recursion setting."""
        root = ScanRoot(path, recursive=recursive)
        with self._window._session_factory() as session:
            RootRepository(session).upsert_root(root, available=path.is_dir())
            session.commit()
        self.load_roots()

    def add_scope_files(self, paths: Sequence[Path]) -> None:
        """Add existing supported audio files to this session's precise scan scope."""
        for raw_path in paths:
            path = Path(raw_path)
            if not path.is_file() or not is_supported_media_path(path):
                raise ValueError(
                    f"Every selected scope file must be an existing {SUPPORTED_MEDIA_LABEL} file."
                )
            if path not in self._selected_scope_files:
                self._selected_scope_files.append(path)
        self.load_roots()

    @Slot()
    def choose_folder(self) -> None:
        """Add the chosen folder with the visible recursion setting."""
        selected = QFileDialog.getExistingDirectory(
            self._window,
            "Add folder",
            self._window._user_settings.default_library_location or "",
        )
        if selected:
            self.add_scope_root(
                Path(selected), recursive=self._window.library_page.recursive_checkbox.isChecked()
            )

    @Slot()
    def choose_files(self) -> None:
        """Add explicitly selected supported audio files to the current session scope."""
        selected, _filter = QFileDialog.getOpenFileNames(
            self._window,
            "Add audio files",
            self._window._user_settings.default_library_location or "",
            file_dialog_filter(),
        )
        if not selected:
            return
        try:
            self.add_scope_files(tuple(Path(path) for path in selected))
        except ValueError as exc:
            show_notice("warning", self._window, "Invalid selected files", str(exc))

    @Slot()
    def remove_selected_root(self) -> None:
        """Remove every explicitly selected folder or file from the scope."""

        selected_rows = sorted(
            {
                index.row()
                for index in self._window.library_page.scope_view.selectionModel().selectedRows()
            },
            reverse=True,
        )
        if not selected_rows:
            return
        with self._window._session_factory() as session:
            repository = RootRepository(session)
            for row in selected_rows:
                path_item = self._window.scope_model.item(row, 0)
                path = self.scope_path(path_item)
                if path_item.data(Qt.ItemDataRole.UserRole) == "file":
                    self._selected_scope_files = [
                        selected for selected in self._selected_scope_files if selected != path
                    ]
                else:
                    repository.delete_root(path)
            session.commit()
        for row in selected_rows:
            self._window.scope_model.removeRow(row)
        self._window.library_actions_controller.sync_scope_header_checkbox()
        self._window.library_actions_controller.update_scope_actions()
        self._window.library_page.refresh_summary()

    @Slot()
    def start_scan(self) -> None:
        """Start the read-only scan in a worker thread (0.8.61: a paused scan asks first:
        Continue from where it paused, or Start over)."""
        if self._window._reject_start_while_busy():
            return
        if self._window.writer_lease_controller.change_refused(
            self._window.status_label.setText, action=words.LIBRARY_SCAN_ACCESS(), ask=True
        ):
            return
        if not guard_start(self._window, self.job):
            return
        roots, selected_files = self._window._operation_scope_from_selection()
        if not roots and not selected_files:
            show_notice(
                "information",
                self._window,
                "No scope selected",
                "Add at least one folder or audio file before scanning.",
            )
            return
        self._window.status_label.setToolTip("")
        selection_count = len(self._window.library_page.scope_view.selectionModel().selectedRows())
        scope_word = (
            plural(selection_count, "selected scope item") if selection_count else "all scope items"
        )
        self.start_scan_scope(roots, selected_files, scope_label=scope_word)

    def start_scan_scope(
        self,
        roots: Sequence[ScanRoot],
        selected_files: tuple[Path, ...],
        *,
        scope_label: str,
    ) -> None:
        """Run one read-only scan of an exact scope in a worker thread (0.7.88: also the
        coverage notice's scan of the roots that need a rescan)."""

        scope_word = scope_label
        self.job.cancellation = ScanCancellationToken()
        self._window._set_scanning_state(True)
        scope = OperationScope(roots=tuple(roots), selected_files=selected_files)
        self.begin_scan_progress(
            scope=scope,
            scope_label=scope_word,
            selected_files=selected_files if not roots else (),
        )

        # 0.7.98 part B: the unsupported-audio list and the zero-length audit
        # follow the settings. 0.8.36 (part RC): so do the worker processes and the share's
        # read lanes (``ScanService.for_settings``): the desktop's scans read one file at a
        # time before.
        service = ScanService.for_settings(
            self._window._session_factory,
            self._window._user_settings,
            inspector=inspect_media,
            report_finishing=True,
            progress_every=min(100, self._window._user_settings.scan_batch_size),
        )
        self.job.thread = QThread(self._window)
        self.job.worker = ScanWorker(
            service,
            scope,
            self.job.cancellation,
        )
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.progress.connect(self._on_scan_progress)
        self.job.worker.finished.connect(self._on_scan_finished)
        self.job.worker.failed.connect(self._on_scan_failed)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_scan_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        thread_lifetime.start_worker(self.job.thread, self.job.worker)

    @Slot(object)
    def _on_scan_progress(self, progress: ScanProgress) -> None:
        if self.job.started_at <= 0:
            self.job.started_at = time.monotonic()
            self._scan_scope_label = "Library"
            self._scan_action_label = "Scanning"
        self._scan_files_seen = progress.files_seen
        phase = getattr(progress, "phase", "reading")
        if phase != "reading":
            if phase != self._scan_phase:
                self._stop_count()
                self._scan_phase = phase
                self.job.unit = "folders" if phase == "playlists" else "tracks"
                self.job.progress.start(progress.step_total)
            self.job.progress.advance(progress.step_done, progress.step_total)
            self.job.progress.report(
                msg.SCAN_PLAYLISTS() if phase == "playlists" else msg.SCAN_MISSING()
            )
            self._update_scan_eta()
            return
        path = getattr(progress, "current_path", None)
        if path is not None:
            self._scan_file = Path(path).name
        self.job.progress.report(" · ".join(filter(None, (msg.SCAN_READING(), self._scan_file))))
        # The service also sends "Scan finished" for the last batch on Pause.
        # Only the result can tell whether the job actually finished.
        if self.job.total and progress.files_seen > self.job.total:
            self.job.total = 0
            self.job.progress.set_total(None)
        self._update_scan_eta()

    @Slot(object)
    def _on_scan_finished(self, result: object) -> None:
        self._scan_eta_timer.stop()
        self._stop_count()
        self._window._set_scanning_state(False)
        self._window.status_label.setToolTip("")
        if _result_was_cancelled(result):
            self._window._automatic_fingerprint_cycle = False
            self._window._automatic_processing_after_scan = False
            job_id = getattr(result, "job_id", None)
            token = self.job.cancellation
            if self.job.cancel_requested:
                # 0.8.61: Cancel: the files read so far stay; the next scan starts over.
                self._stopped_scan_job_id = None
                self._window.status_label.setText(
                    f"Scan cancelled after {_result_files_seen(result):,} files · the files read "
                    "so far stay in the Library"
                )
            elif (
                isinstance(job_id, str) and token is not None and token.should_stop_after_current()
            ):
                # 0.8.22: paused after a batch; Continue resumes it.
                self._stopped_scan_job_id = job_id
                # A final batch report from a paused scan is not the whole scope.
                if (
                    self.job.progress.total is not None
                    and self.job.progress.done >= self.job.progress.total
                ):
                    self.job.progress.set_total(None)
                self._window.status_label.setText(
                    f"Scan paused after {_result_files_seen(result):,} files · Continue scans "
                    "the rest"
                )
            else:
                self._window.status_label.setText(
                    f"Scan cancelled after {_result_files_seen(result)} files"
                )
        else:
            self._window._automatic_fingerprint_cycle = bool(
                self._window._user_settings.automatic_fingerprinting
                and not self._window._automatic_processing_after_scan
            )
            empty = isinstance(result, ScanResult) and not result.files_seen
            away = isinstance(result, ScanResult) and bool(result.unavailable_roots)
            warning = (
                words.LIBRARY_SCAN_UNAVAILABLE()
                if away
                else words.LIBRARY_SCAN_EMPTY()
                if empty
                else ""
            )
            self._window.status_label.setText(warning or "Scan complete")
            self._window.tools_wiring.queue_checkup_refresh()
            if isinstance(result, ScanResult) and not empty and not away:
                self._window.queue_cover_read()
            if (
                self._window._user_settings.duplicate_copies_compare_after_scan
                and self._window._cache_dir is not None
            ):
                self._window.lazy_pages.ensure(Workspace.DUPLICATES)
                self._window.duplicates_controller.refresh_after_scan()
            from beatneat.ui import messages_full_auto as auto

            errors = getattr(result, "errors", 0)
            self._window.shell.announce(
                warning or f"Scanned {plural(_result_files_seen(result), 'file')}.",
                auto.READ_ERRORS(n=f"{errors:,}")
                if isinstance(errors, int) and errors
                else words.ACTIVITY_SCAN_DONE(n=_result_files_seen(result))
                if away or empty
                else "Library shows what changed.",
                view=self._window.shell.view_workspace(Workspace.LIBRARY),
                job=self.job.thread,
            )
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.library_actions_controller.update_scope_actions()
        self._window.library_page.refresh_summary()
        self._window.job_surface_controller.refresh_job_drawer()
        # 0.7.88 (part A): a whole scan of the roots clears the coverage notice.
        self.refresh_library_coverage()

    @Slot(str)
    def _on_scan_failed(self, message: str) -> None:
        """Restore UI controls after worker failure without blocking the user."""
        self._scan_eta_timer.stop()
        self._stop_count()
        self._window._set_scanning_state(False)
        self._window._automatic_processing_after_scan = False
        self.job.notify_failure(self._window)
        self._window.status_label.setText("Scan failed")
        self._window.status_label.setToolTip(safe_status_error(message))
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.library_actions_controller.update_scope_actions()
        self._window.library_page.refresh_summary()
        self._window.job_surface_controller.refresh_job_drawer()

    @Slot()
    def _on_scan_thread_finished(self) -> None:
        """Drop Qt thread references only after the thread has fully stopped."""
        close_after_scan = self._window._close_after_scan
        self.job.release()
        self._window._close_after_scan = False
        if close_after_scan:
            self._window.close()
        elif self._window._automatic_processing_after_scan:
            QTimer.singleShot(
                0,
                self._window.library_processing_controller.start_automatic_processing_from_inventory,
            )
        elif (
            self._window._automatic_fingerprint_cycle
            and self._window.fingerprint_controller.start_next_automatic_fingerprint_batch()
        ):
            return
        else:
            self._window._set_scanning_state(False)

    def begin_scan_progress(
        self,
        *,
        scope_label: str,
        selected_files: tuple[Path, ...],
        initial_files_seen: int = 0,
        scope: OperationScope | None = None,
        saved_scope: object = None,
    ) -> None:
        """Use the user's scope, never the size of a different or partly scanned library."""
        self._stop_count()
        self._scan_phase = "reading"
        self.job.unit = "files"
        self._scan_files_seen = max(0, initial_files_seen)
        self._scan_scope_label = scope_label
        self._scan_file = ""
        self._scan_total_is_exact = bool(selected_files) and not (scope and scope.roots)
        self._scan_action_label = "Rescanning" if initial_files_seen else "Scanning"
        total = len(selected_files) if self._scan_total_is_exact else None
        self.job.begin(total, done=self._scan_files_seen)
        self.job.progress.report(msg.SCAN_READING())
        if total is None and (scope is not None or saved_scope is not None):
            self._count_files(scope, saved_scope, self._scan_files_seen)
        self._window.progress_bar.show()
        self._update_scan_eta()
        self._scan_eta_timer.start()

    def _count_files(self, scope: OperationScope | None, saved_scope: object, prior: int) -> None:
        """Count names in a streaming background walk. Never use it to select files to scan."""
        stop = self._count_stop = ScanCancellationToken()
        hidden = self._window._user_settings.scan_hidden_folders

        def count(_progress: object) -> int:
            selected = scope if scope is not None else _operation_scope_from_snapshot(saved_scope)
            entries = discover_media_entries(
                selected, cancellation_token=stop, include_hidden_folders=hidden
            )
            # A resumed scan re-walks the scope, adding reads to the previous job count.
            return prior + sum(1 for _ in entries)

        def start() -> None:
            if self._count_stop is stop and not self._counter.start("count", count):
                self._count_stop = None

        # Don't walk short scans twice.
        QTimer.singleShot(750, self._window, start)

    def _stop_count(self) -> None:
        if self._count_stop is not None:
            self._count_stop.request_cancel()
            self._count_stop = None
            self._counter.discard()

    @Slot(str, object)
    def _counted(self, _phase: str, total: object) -> None:
        if self._count_stop is None:
            return
        self._count_stop = None
        if isinstance(total, int) and total > self._scan_files_seen:
            self.job.total = total
        self._update_scan_eta()

    @Slot()
    def _update_scan_eta(self) -> None:
        if self._scan_phase != "reading":
            step = self.job.progress
            bar = self._window.progress_bar
            set_counted_progress(bar, step.done, step.total, live=True)
            bar.setFormat("%p%")
            say_progress(self._window.status_label, self.job.line())
            return
        total = self.job.total
        self.job.advance(self._scan_files_seen, total or None)
        current = f" · {self.job.progress.current}"
        if not total:
            self._window.progress_bar.setRange(0, 0)
            files = words.LIBRARY_SCAN_SEEN(n=self._scan_files_seen)
            counting = f" · {words.LIBRARY_SCAN_COUNTING()}" if self._count_stop else ""
            say_progress(
                self._window.status_label,
                f"{self._scan_action_label} {self._scan_scope_label} · {files}{current}{counting}",
            )
            return
        eta = measured_time_left(self.job.progress)
        approximate = "" if self._scan_total_is_exact else "~"
        if self._scan_files_seen >= total:
            eta = msg.SCAN_READING()
            current = f" · {self._scan_file}" if self._scan_file else ""
        set_counted_progress(self._window.progress_bar, self._scan_files_seen, total, live=True)
        self._window.progress_bar.setFormat(f"%p% · {eta}")
        say_progress(
            self._window.status_label,
            f"{self._scan_action_label} {self._scan_scope_label} · {self._scan_files_seen:,} / "
            f"{approximate}{total:,} files · {eta}{current}",
        )
        self._window.status_label.setToolTip(timing.WORK_SCAN())

    def _historical_scan_seconds_per_item(self) -> float | None:
        """Return a robust per-file duration from recent successful scan jobs."""

        try:
            with self._window._session_factory() as session:
                jobs = ScanJobRepository(session).list_recent(limit=40)
        except Exception:
            return None
        samples = sorted(
            (job.finished_at - job.started_at).total_seconds() / job.files_completed
            for job in jobs
            if job.status == "completed"
            and job.started_at is not None
            and job.finished_at is not None
            and job.files_completed > 0
            and job.finished_at > job.started_at
        )
        if not samples:
            return None
        middle = len(samples) // 2
        return samples[middle] if len(samples) % 2 else (samples[middle - 1] + samples[middle]) / 2

    def load_roots(self) -> None:
        self._window.scope_model.removeRows(0, self._window.scope_model.rowCount())
        with self._window._session_factory() as session:
            roots = RootRepository(session).list_roots()
        self._window._review_root_paths = tuple(
            root.path.absolute() for root in roots if root.available
        )
        # Keep the original sort keys for both columns in every trial language.
        self._window.scope_model.setSortRole(_SCOPE_SORT)
        for root in roots:
            path_item = QStandardItem(str(root.path))
            label = words.LIBRARY_RECURSIVE if root.recursive else words.LIBRARY_CURRENT_ONLY
            recursion_item = QStandardItem(label())
            path_item.setData(str(root.path), _SCOPE_SORT)
            recursion_item.setData(label.text, _SCOPE_SORT)
            path_item.setData("root", Qt.ItemDataRole.UserRole)
            path_item.setData(str(root.path), _SCOPE_PATH)
            recursion_item.setData(root.recursive, Qt.ItemDataRole.UserRole)
            path_item.setEditable(False)
            recursion_item.setEditable(False)
            self._window.scope_model.appendRow([path_item, recursion_item])
        for path in self._selected_scope_files:
            path_item = QStandardItem(str(path))
            scope_item = QStandardItem(words.LIBRARY_SCOPE_FILE())
            path_item.setData(str(path), _SCOPE_SORT)
            scope_item.setData(words.LIBRARY_SCOPE_FILE.text, _SCOPE_SORT)
            path_item.setData("file", Qt.ItemDataRole.UserRole)
            path_item.setData(str(path), _SCOPE_PATH)
            path_item.setEditable(False)
            scope_item.setEditable(False)
            self._window.scope_model.appendRow([path_item, scope_item])
        self._window.library_page.scope_view.clearSelection()
        self._window.library_actions_controller.sync_scope_header_checkbox()
        self._window.library_actions_controller.update_scope_actions()
        if hasattr(self._window.library_page, "inventory_search_box"):
            self._window.library_page.apply_inventory_filters()
        self._window.library_page.refresh_summary()

    @staticmethod
    def scope_path(item: QStandardItem) -> Path:
        """Use the original selection even if the displayed path is shortened."""
        return Path(item.data(_SCOPE_PATH))

    def roots_from_model(self) -> list[ScanRoot]:
        roots: list[ScanRoot] = []
        for row in range(self._window.scope_model.rowCount()):
            path_item = self._window.scope_model.item(row, 0)
            recursion_item = self._window.scope_model.item(row, 1)
            if (
                path_item is not None
                and recursion_item is not None
                and path_item.data(Qt.ItemDataRole.UserRole) != "file"
            ):
                roots.append(
                    ScanRoot(
                        self.scope_path(path_item),
                        recursive=recursion_item.data(Qt.ItemDataRole.UserRole) is True,
                    )
                )
        return roots

    def refresh_library_coverage(self) -> None:
        """Read whether the roots need a rescan (in the background in the application;
        directly in tests and embedders, as the other startup reads)."""

        settings = self._window._user_settings
        session_factory = self._window._session_factory

        def work(_progress: object) -> dict[str, Any]:
            with session_factory() as session:
                return rescan_status(
                    session,
                    policy=settings.library_rescan_after_rule_change,
                    coverage_check_days=settings.library_coverage_check_days,
                )

        def with_missing(progress: object) -> dict[str, Any]:
            # The notice checks saved folders only. The dialog looks for new places.
            from beatneat.application.moved_folder_finder import missing_folders

            found = missing_folders(session_factory, settings, find_places=False)
            return {**work(progress), _MISSING: [folder.document() for folder in found]}

        if not self._window._defer_startup_work:
            try:
                status = work(None)
            except (SQLAlchemyError, OSError):
                return
            self.show_library_coverage_status(status)
            return
        if self._library_coverage_runner.busy:
            return
        self._library_coverage_runner.start("status", with_missing)

    @Slot(str, object)
    def _on_library_coverage_result(self, phase: str, result: object) -> None:
        if not isinstance(result, dict):
            return
        if phase == "status":
            self.show_library_coverage_status(result)
        elif phase == "audit":
            self._show_library_coverage_audit(result)

    @Slot(str, str)
    def _on_library_coverage_failed(self, phase: str, message: str) -> None:
        if phase != "audit":
            return
        self.coverage_job.release()
        self.coverage_durable.finished()
        text = "Coverage check failed: " + safe_status_error(message)
        self._set_library_coverage_display(text, checking=False)
        self._window.status_label.setText(text)

    @Slot(str, int, int, str)
    def _on_library_coverage_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase == "audit":
            self.coverage_job.advance(done, total or None)
        if phase == "audit" and text:
            self._set_library_coverage_display("Checking · " + text, checking=True)

    def _set_library_coverage_display(self, text: str, *, checking: bool) -> None:
        self.library_coverage_display = LibraryCoverageDisplay(text, checking)
        self._window.settings_controls.render_library_coverage(self.library_coverage_display)

    def show_library_coverage_status(self, status: dict[str, Any]) -> None:
        self.missing_folders = status.pop(_MISSING, [])
        self._library_coverage_status = status
        # 0.8.61: Home lists the needs (the Library page no longer shows a notice).
        self.coverage_status_changed.emit()
        if status.get("needed") and status.get("policy") == "automatic":
            self.start_automatic_rescan()

    @property
    def library_coverage_status(self) -> dict[str, Any] | None:
        """The last library coverage status read (None before the first read)."""

        return self._library_coverage_status

    @property
    def coverage_check_running(self) -> bool:
        runner = self._library_coverage_runner
        return runner.busy and runner.phase == "audit"

    def desktop_may_scan(self) -> bool:
        return (
            not self._window._safe_mode
            and self._window.database_writer_state == "ready"
            and not self._window._has_active_job()
        )

    def start_automatic_rescan(self) -> None:
        """``library_rescan_after_rule_change`` automatic: the scan starts when idle."""

        roots = rescan_roots(self._library_coverage_status)
        if roots and self.desktop_may_scan():
            self.start_scan_scope(
                roots, (), scope_label="the library roots a scan-rule change left (automatic)"
            )

    @Slot()
    def scan_roots_needing_rescan(self) -> None:
        """Scan exactly the library roots that need a rescan (Home's need, Scan library
        roots)."""

        roots = rescan_roots(self._library_coverage_status)
        if not roots or self._window._reject_start_while_busy():
            return
        self.start_scan_scope(roots, (), scope_label="the library roots that need a rescan")

    @Slot()
    def toggle_library_coverage_audit(self) -> None:
        """Check Coverage… runs library.coverage.audit off the GUI thread; again: Cancel, which
        asks first (0.8.62: a paused check asks Continue or Start over first)."""

        runner = self._library_coverage_runner
        if runner.busy and runner.phase == "audit":
            if confirm_job_cancel(self._window, self.coverage_job):
                self.coverage_job.cancel()
            return
        if not guard_start(self._window, self.coverage_job):
            return
        self._start_coverage_audit(None)

    def _continue_coverage(self, saved: JobCheckpoint) -> bool:
        """0.8.62: Continue the paused coverage check: only the folders left are listed."""

        walk = saved.details.get("walk")
        if not isinstance(walk, Mapping) or self.coverage_check_running:
            return False
        self._start_coverage_audit(walk, files_seen=_files_seen(saved))
        return True

    def _start_coverage_audit(self, walk: Mapping[str, Any] | None, *, files_seen: int = 0) -> None:
        runner = self._library_coverage_runner
        if runner.busy:
            runner.discard()
        token = ScanCancellationToken()
        job = self.coverage_job
        job.cancellation = token
        job.begin(None, done=files_seen)
        job.unit = "files"
        window_gone = self._window._background_task_cancellation
        session_factory = self._window._session_factory
        store = self.coverage_durable.store
        label = job.label

        def keep(position: dict[str, Any]) -> None:
            # On the walk's thread: its position on disk (periodically, and when the window
            # closed during it, which pauses it).
            remaining = walk_remaining(position)
            if not remaining:
                return
            store.save(
                make_checkpoint(
                    job.key,
                    remaining,
                    total=len(position.get("walked") or ()) + len(remaining),
                    unit="folders",
                    label=label,
                    active_seconds=float(position.get("seconds") or 0.0),
                    details={"walk": position, "files_seen": int(position.get("supported") or 0)},
                )
            )

        def work(progress: Callable[[int, int, str], None]) -> dict[str, Any]:
            result = audit_library_coverage(
                session_factory,
                None,
                # 0.8.62: Cancel ends the walk; a Pause, or the window closing, pauses it.
                is_cancelled=lambda: token.discard_requested,
                pause_requested=lambda: token.is_cancelled() or window_gone.is_cancelled(),
                progress=progress,
                resume=walk,
                checkpoint=keep,
            )
            position = result.get("walk")
            if window_gone.is_cancelled() and isinstance(position, dict):
                keep(position)
            return result

        self._set_library_coverage_display(
            "Checking the library roots…" if walk is None else "Continuing the coverage check…",
            checking=True,
        )
        self._window.status_label.setText(
            "Checking the library coverage in the background…"
            if walk is None
            else "Continuing the coverage check: only the folders left are listed…"
        )
        runner.start("audit", work)

    def _settle_coverage_job(self, result: Mapping[str, Any]) -> None:
        """0.8.62: a paused walk keeps its position for Continue; any other end forgets it."""

        job = self.coverage_job
        cancelled = job.cancel_requested
        position = result.get("walk")
        if result.get("status") == "paused" and isinstance(position, dict) and not cancelled:
            job.state = "stopping"
            job.release()
            remaining = walk_remaining(position)
            self.coverage_durable.keep(
                remaining,
                total=len(position.get("walked") or ()) + len(remaining),
                details={"walk": position, "files_seen": int(position.get("supported") or 0)},
            )
            if self.coverage_durable.saved is not None:
                self.coverage_durable.hold(self.coverage_durable.saved)
            return
        job.release()
        self.coverage_durable.finished()
        if cancelled:
            job.forget()

    def _show_library_coverage_audit(self, result: dict[str, Any]) -> None:
        self._settle_coverage_job(result)
        summary = str(result.get("summary") or "")
        self._set_library_coverage_display(summary, checking=False)
        self._window.status_label.setText("Coverage check · " + summary)
        if not result.get("complete"):
            return
        decision = self._window.ask_coverage_audit(self._window, result)
        if decision == "scan":
            self.scan_coverage_next_steps(list(result.get("next_steps") or []))

    def scan_coverage_next_steps(self, steps: Sequence[Mapping[str, Any]]) -> None:
        """Scan the folders a coverage check proposed (its banner's Scan these folders)."""

        roots = scan_roots_of(list(steps))
        if roots and not self._window._reject_start_while_busy():
            self.start_scan_scope(roots, (), scope_label="the folders the coverage check found")
