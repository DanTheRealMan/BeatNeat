"""Library's audio tools: integrity audit, final-frame repair and lossless repairs.

``AudioToolsController`` runs two jobs on the job base for up to 256 selected tracks:

* **Integrity audit** (``WindowJob`` key ``audio_integrity``, an ``AudioIntegrityWorker``): reads
  each file's audio for damage, per-file progress, and records the verdicts Library and Review
  show. Closing the window asks it to stop after the current file and waits for it. 0.8.62: the
  files a Pause (or closing the window) left are kept on disk (``ui/durable_job``), so after a
  restart the audit shows paused at "N of M files done" and Continue audits exactly those files
  (read again from the Library; a file removed meanwhile is skipped).
* **Repair final frames** (key ``frame_repair``): previews off the interface thread, then uses
  the same writer for the structured confirmation, journaled repair and its receipt.

* **Lossless repairs** (key ``lossless_repair``, 0.8.x part D): Repair duration header, Repair
  FLAC and Take audio from a backup copy. The preview runs on a ``MaintenanceWorker`` (it decodes
  audio), the structured write confirmation follows on the GUI thread, then the execute runs on
  the same job with per-file progress; Undo is in Activity (``ui/lossless_repair_flow.py``).

The audit only reads. 0.8.62: the old lossless conversion window (no menu opened it since
0.8.44) is gone; WAV and SHN files convert through Format conversion's preset.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QThread, Slot

from beatneat.application.audio_integrity import (
    AudioIntegrityAuditService,
    AudioIntegrityBatchResult,
)
from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.automation.desktop_server import DesktopServerUnavailable
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.writer_lease import LeaseHolder
from beatneat.ui import lossless_repair_flow, thread_lifetime
from beatneat.ui.action_availability import waits_for
from beatneat.ui.background_workers import (
    AudioIntegrityWorker,
    FileMutationWorker,
    MaintenanceWorker,
    ScanCancellationToken,
)
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.home_workspace import plural
from beatneat.ui.job_choices import guard_start
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.window_jobs import ITEM_LOOP, JobController, JobControls, WindowJob
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


# 0.8.x (part D): each lossless repair's preview and execute on the automation service.
_PREVIEWS = {
    "duration_header": "preview_duration_header_repair",
    "flac_rebuild": "preview_flac_rebuild",
    "backup_replacement": "preview_backup_replacement",
}
_EXECUTES = {
    "duration_header": "execute_duration_header_repair",
    "flac_rebuild": "execute_flac_rebuild",
    "backup_replacement": "execute_backup_replacement",
}


@dataclass(frozen=True, slots=True)
class _RepairPreview:
    service: ToolService
    holder: LeaseHolder | None
    requested: tuple[Path, ...]
    data: dict[str, Any]


class AudioToolsController(JobController):
    """Runs the integrity audit, the final-frame repair and the lossless repairs."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22, 0.8.61: the integrity audit pauses between files and continues with the
        # files a Pause left; Cancel forgets them. 0.8.62: they are kept on disk, so Continue
        # works after a restart. The final-frame repair is one confirmed batch.
        self.integrity_job: WindowJob[AudioIntegrityWorker] = WindowJob(
            "audio_integrity",
            closing_status="Cancelling integrity audit before exit...",
            label="Checking audio",
            controls=ITEM_LOOP,
            on_discard=self._discard_integrity,
        )
        self._integrity_records: tuple[InventoryRecord, ...] = ()
        self._integrity_done = 0
        # This session's records of the files a Pause left (read again after a restart).
        self._integrity_left: tuple[InventoryRecord, ...] = ()
        self.integrity_durable = DurableJob(
            self.integrity_job, checkpoint_store(window), start_rest=self._continue_integrity
        )
        self.frame_repair_job: WindowJob[FileMutationWorker] = WindowJob(
            "frame_repair",
            label="Repairing final frames",
            controls=JobControls(
                pause_note=(
                    "The final-frame repair of the selected files is one confirmed batch that "
                    "finishes in seconds: it can't hold part-way."
                ),
                stop_note=(
                    "The repair is one confirmed batch of verified writes: it can't pause or be "
                    "cancelled part-way, and Undo reverses it."
                ),
                writes_files=True,
            ),
        )
        self._frame_preview: _RepairPreview | None = None
        self._frame_phase = ""

        # 0.8.x (part D): one confirmed batch of lossless repairs (preview, then execute).
        self.lossless_repair_job: WindowJob[MaintenanceWorker] = WindowJob(
            "lossless_repair",
            label="Repairing audio",
            controls=JobControls(
                pause_note=(
                    "A lossless repair is one confirmed batch of verified writes: it can't hold "
                    "part-way."
                ),
                stop_note=(
                    "Each file's repair is one verified write (staged copy, decoding check, "
                    "recovery, journal): it can't pause or be cancelled part-way, and Undo in "
                    "Activity reverses it."
                ),
                writes_files=True,
            ),
        )
        self._lossless_kind = ""
        self._lossless_service: ToolService | None = None
        self._preview_lock = Lock()
        self._lossless_preview: _RepairPreview | None = None
        self._lossless_phase = ""

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.integrity_job, self.frame_repair_job, self.lossless_repair_job)

    def shutdown(self) -> None:
        # The window marks itself closed before calling shutdown. Its controller may
        # be deleted before a queued completion arrives, so release a waiting preview here.
        with self._preview_lock:
            preview, self._lossless_preview = self._lossless_preview, None
        if preview is not None:
            preview.service.close()

    def _window_closed(self) -> bool:
        return bool(self._window.__dict__.get("_components_shut_down"))

    def _discard_integrity(self) -> None:
        """0.8.61: Cancel forgets the files a Pause left."""

        self._integrity_left = ()

    def restore_paused(self) -> None:
        """0.8.62, once the window is built: an integrity audit an earlier session paused shows
        paused at its position, so Start asks Continue or Start over."""

        saved = self.integrity_durable.restore()
        if saved is not None:
            self._window.library_page.audio_integrity_status.setText(
                f"Integrity audit paused · {saved.done:,} of {saved.total:,} files done · "
                "Continue audits the rest"
            )

    def _continue_integrity(self, saved: JobCheckpoint) -> bool:
        """Continue after a Pause: audit exactly the files the paused audit did not reach.
        This session's records when the Pause was in it, else the Library's records of those
        paths now (a file no longer in the Library is skipped)."""

        if self._window._reject_start_while_busy():
            return False
        records = self._integrity_left
        if tuple(Path(record.path) for record in records) != saved.paths():
            records = self._records_for(saved.paths())
        if not records:
            self.integrity_durable.finished()
            self._integrity_left = ()
            self._window.library_page.audio_integrity_status.setText(
                "The paused integrity audit's files are no longer in the Library"
            )
            return False
        self._start_integrity_audit(records, carried=True)
        return True

    def _records_for(self, paths: tuple[Path, ...]) -> tuple[InventoryRecord, ...]:
        """The Library's records of ``paths`` now, in that order (at most 256 rows)."""

        with self._window._session_factory() as session:
            inventory = InventoryRepository(session)
            found = (inventory.get_by_path(path) for path in paths)
            return tuple(record for record in found if record is not None)

    @Slot()
    def audit_selected_audio(self) -> None:
        """Audit exact selected inventory snapshots without changing media (0.8.61: a paused
        audit asks first: Continue from where it paused, or Start over)."""

        if self._window._reject_start_while_busy():
            return
        if not guard_start(self._window, self.integrity_job):
            return
        # 0.8.34: counted first (every row of the filter with Select all), then the rows read.
        actions = self._window.library_actions_controller
        count = actions.inventory_selection_count()
        records = actions.selected_inventory_records() if count <= 256 else ()
        if not count or (count <= 256 and not records):
            self._window.library_page.audio_integrity_status.setText(
                "Select at least one inventory file to audit."
            )
            return
        if count > 256:
            self._window.library_page.audio_integrity_status.setText(
                "Select no more than 256 files for one bounded integrity audit."
            )
            return
        paths = tuple(Path(record.path) for record in records)
        if self._window.track_menu_controller.run_selected_on_server(
            "library.integrity_audit", paths
        ):
            return
        self._start_integrity_audit(records)

    def _start_integrity_audit(
        self, records: tuple[InventoryRecord, ...], *, carried: bool = False
    ) -> None:
        self._integrity_records = records
        self._integrity_done = 0
        self._integrity_left = ()
        self.integrity_job.begin(len(records), carried=carried)
        self.integrity_job.cancellation = ScanCancellationToken()
        self.integrity_job.thread = QThread(self._window)
        self.integrity_job.worker = AudioIntegrityWorker(
            AudioIntegrityAuditService(self._window._session_factory),
            records,
            self.integrity_job.cancellation,
        )
        self.integrity_job.worker.moveToThread(self.integrity_job.thread)
        self.integrity_job.worker.file_started.connect(self._on_audio_integrity_file_started)
        self.integrity_job.worker.progress.connect(self._on_audio_integrity_progress)
        self.integrity_job.worker.finished.connect(self._on_audio_integrity_finished)
        self.integrity_job.worker.failed.connect(self._on_audio_integrity_failed)
        self.integrity_job.worker.finished.connect(self.integrity_job.thread.quit)
        self.integrity_job.worker.failed.connect(self.integrity_job.thread.quit)
        self.integrity_job.worker.finished.connect(self.integrity_job.worker.deleteLater)
        self.integrity_job.worker.failed.connect(self.integrity_job.worker.deleteLater)
        self.integrity_job.thread.finished.connect(self._on_audio_integrity_thread_finished)
        self.integrity_job.thread.finished.connect(self.integrity_job.thread.deleteLater)
        self._window.library_page.audio_integrity_button.setEnabled(False)
        self._window.library_page.fingerprint_button.setEnabled(False)
        self._window.library_page.identify_button.setEnabled(False)
        self._window.library_page.scan_button.setEnabled(False)
        self._window.cancel_button.setText("Cancel Integrity Audit")
        self._window.cancel_button.setAccessibleName("Cancel active audio integrity audit")
        self._window.cancel_button.setToolTip("End after the current selected file.")
        self._window.cancel_button.setEnabled(True)
        self._window.progress_bar.setRange(0, len(records))
        self._window.progress_bar.setValue(0)
        self._window.progress_bar.show()
        self._window.library_page.audio_integrity_status.setText(
            f"Auditing {len(records)} selected file(s) · bounded reads, no media changes"
        )
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())
        thread_lifetime.start_worker(self.integrity_job.thread, self.integrity_job.worker)

    @Slot()
    def repair_selected_truncated_frames(self) -> None:
        """Trim truncated final frames of the selected files after an explicit confirmation."""

        window = self._window
        if self._frame_phase:
            window._show_audio_integrity_status(waits_for("frame_repair"))
            return
        if window._reject_start_while_busy():
            return
        if window._safe_mode:
            window._show_audio_integrity_status("Frame repair is unavailable in Safe Mode.")
            return
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is None and lease.change_refused(window._show_audio_integrity_status):
            return
        actions = window.library_actions_controller
        count = actions.inventory_selection_count()
        records = actions.selected_inventory_records() if count <= 256 else ()
        paths = tuple(Path(record.path) for record in records if record is not None)
        if not paths or count > 256:
            self._window.library_page.audio_integrity_status.setText(
                "Select between 1 and 256 files to repair."
            )
            self._window.library_page.audio_integrity_status.show()
            return
        self._frame_phase = "preview"
        self._start_frame_worker(FileMutationWorker(lambda: self._preview_frames(paths, holder)))
        window._show_audio_integrity_status(f"Checking {plural(len(paths), 'file', 'files')}…")

    def _preview_frames(
        self, paths: tuple[Path, ...], holder: LeaseHolder | None
    ) -> _RepairPreview:
        window = self._window
        local = window._create_ui_automation_service()
        service: ToolService = local
        if holder is not None:
            server = window.writer_lease_controller.connect_tool_server(expected_holder=holder)
            if server is None:
                raise DesktopServerUnavailable("The database writer changed. Open a fresh preview.")
            service = ToolServerService(local, server)
        preview = service.preview_truncated_frame_repair(list(paths))
        return _RepairPreview(service, holder, paths, preview)

    def _confirm_frame_repair(self, prepared: _RepairPreview) -> None:
        preview = prepared.data
        count = int(preview["repairable_count"])
        if count == 0:
            self._window.library_page.audio_integrity_status.setText(
                "None of the selected files ends in a truncated MP3 frame."
            )
            self._window.library_page.audio_integrity_status.show()
            return
        undo_text = (
            "A full-file backup is kept, so each repair can be undone."
            if preview["backup_strategy"] == "full_file"
            else "The repair keeps the trimmed bytes for Undo."
        )
        # 0.8.10: the one structured write confirmation.
        title = f"Repair {plural(count, 'file', 'files')}"
        repairable_items = [item for item in preview["items"] if item.get("repairable")]
        repairable = [Path(item["path"]) for item in repairable_items]
        if len(repairable) != count or not set(repairable).issubset(prepared.requested):
            self._window._show_audio_integrity_status(
                "The repair preview did not match these files."
            )
            return
        if not confirm_write(
            self._window,
            WriteConfirmationSpec(
                title=title,
                summary=(
                    f"The incomplete final MP3 frame of {plural(count, 'file', 'files')} is "
                    "trimmed: at most about 26 ms that cannot be decoded. Every complete frame "
                    f"and the tags stay byte for byte. {undo_text}"
                ),
                rows=tuple(
                    ChangeRow(
                        PureWindowsPath(str(item["path"])).name,
                        "Audio",
                        "ends in a truncated frame",
                        "the truncated frame removed",
                        tooltip=str(item["path"]),
                    )
                    for item in repairable_items
                ),
                steps=(
                    "Check each file is exactly as it was in the preview.",
                    "Back up each file and verify the copy (unless backups are history only).",
                    "Write the file without its incomplete last frame and verify it decodes.",
                    "Record the repair so it can be undone.",
                ),
                unchanged=("every complete frame", "tags", "file names"),
                reversibility=undo_text,
                confirm_label=title,
            ),
        ):
            if not self._window_closed():
                self._window._show_audio_integrity_status("Frame repair cancelled.")
            return
        if self._window_closed():
            return
        window = self._window
        lease = window.writer_lease_controller
        if prepared.holder is not None:
            if lease.tool_server_holder() != prepared.holder:
                window._show_audio_integrity_status("The database writer changed. Preview again.")
                return
            if window.library_actions_controller.selected_inventory_paths() != prepared.requested:
                window._show_audio_integrity_status("The selected files changed. Preview again.")
                return
        elif lease.change_refused(window._show_audio_integrity_status):
            return
        self._frame_phase = "execute"
        preview_id = str(preview["preview_id"])
        self._start_frame_worker(
            FileMutationWorker(
                lambda: prepared.service.execute_truncated_frame_repair(repairable, preview_id)
            )
        )
        window._show_audio_integrity_status(f"Repairing {plural(count, 'file', 'files')}…")

    def _start_frame_worker(self, worker: FileMutationWorker) -> None:
        self.frame_repair_job.begin(None)
        self.frame_repair_job.thread = QThread(self._window)
        self.frame_repair_job.worker = worker
        self.frame_repair_job.worker.moveToThread(self.frame_repair_job.thread)
        self.frame_repair_job.worker.finished.connect(self._on_frame_repair_finished)
        self.frame_repair_job.worker.failed.connect(self._on_frame_repair_failed)
        self.frame_repair_job.worker.finished.connect(self.frame_repair_job.thread.quit)
        self.frame_repair_job.worker.failed.connect(self.frame_repair_job.thread.quit)
        self.frame_repair_job.worker.finished.connect(self.frame_repair_job.worker.deleteLater)
        self.frame_repair_job.worker.failed.connect(self.frame_repair_job.worker.deleteLater)
        self.frame_repair_job.thread.finished.connect(self._on_frame_repair_thread_finished)
        self.frame_repair_job.thread.finished.connect(self.frame_repair_job.thread.deleteLater)
        self._window.library_page.repair_frames_button.setEnabled(False)
        thread_lifetime.start_worker(self.frame_repair_job.thread, self.frame_repair_job.worker)

    # -- 0.8.x (part D): the lossless repairs --------------------------------------------------

    @Slot()
    def repair_selected_duration_headers(self) -> None:
        """Library > Repair duration header…: preview, confirm, rewrite (Undo in Activity)."""

        self._start_lossless_repair("duration_header")

    @Slot()
    def repair_selected_flacs(self) -> None:
        """Library > Repair FLAC…: preview, confirm, repair (never automatic)."""

        self._start_lossless_repair("flac_rebuild")

    @Slot()
    def replace_selected_from_backup(self) -> None:
        """Library > Take audio from a backup copy…: preview, confirm, replace the audio."""

        self._start_lossless_repair("backup_replacement")

    def _lossless_status(self, text: str, tooltip: str = "") -> None:
        status = self._window.library_page.audio_integrity_status
        status.setText(text)
        status.setToolTip(tooltip)
        status.show()
        self._window.status_label.setText(text)

    def _start_lossless_repair(self, kind: str) -> None:
        window = self._window
        if self._lossless_phase:
            self._lossless_status(waits_for("lossless_repair"))
            return
        if window._reject_start_while_busy():
            return
        if window._safe_mode:
            self._lossless_status("Audio repair is unavailable in Safe Mode.")
            return
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is None and lease.change_refused(self._lossless_status):
            return
        actions = window.library_actions_controller
        count = actions.inventory_selection_count()
        paths = actions.selected_inventory_paths() if 1 <= count <= 256 else ()
        if not paths or len(paths) != count:
            self._lossless_status("Select between 1 and 256 files to repair.")
            return
        self._lossless_kind = kind
        self._lossless_phase = "preview"
        self._run_lossless_worker(
            MaintenanceWorker(
                lambda _progress: self._preview_lossless(kind, paths, holder),
                accepts_progress=True,
            ),
            None,
        )
        self._lossless_status(f"Checking {plural(len(paths), 'file', 'files')}…")

    def _preview_lossless(
        self, kind: str, paths: tuple[Path, ...], holder: LeaseHolder | None
    ) -> None:
        if self._window_closed():
            return
        window = self._window
        server = None
        if holder is not None:
            server = window.writer_lease_controller.connect_tool_server(expected_holder=holder)
            if server is None:
                raise DesktopServerUnavailable("The database writer changed. Open a fresh preview.")
        local = window._create_ui_automation_service()
        service: ToolService = local if server is None else ToolServerService(local, server)
        try:
            preview = getattr(service, _PREVIEWS[kind])(
                list(paths), **lossless_repair_flow.manual_options(kind, service)
            )
        except Exception:
            local.close()
            raise
        # Hand off ownership only while the window can still accept the result.
        # No decoding, service calls or Qt operations take place under the lock.
        with self._preview_lock:
            if not self._window_closed():
                self._lossless_preview = _RepairPreview(service, holder, paths, preview)
                return
        local.close()

    def _run_lossless_worker(self, worker: MaintenanceWorker, total: int | None) -> None:
        job = self.lossless_repair_job
        job.begin(total)
        job.thread = QThread(self._window)
        job.worker = worker
        worker.moveToThread(job.thread)
        worker.progress.connect(self._on_lossless_progress)
        worker.finished.connect(self._on_lossless_finished)
        worker.failed.connect(self._on_lossless_failed)
        worker.finished.connect(job.thread.quit)
        worker.failed.connect(job.thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        job.thread.finished.connect(self._on_lossless_thread_finished)
        job.thread.finished.connect(job.thread.deleteLater)
        self._window.library_actions_controller.update_library_actions()
        thread_lifetime.start_worker(job.thread, worker)

    @Slot(int, int, str)
    def _on_lossless_progress(self, completed: int, total: int, name: str) -> None:
        if self._window_closed():
            return
        self.lossless_repair_job.advance(completed, total)
        action = lossless_repair_flow.ACTIONS[self._lossless_kind]
        self._lossless_status(f"{action.running} · {completed} of {total} · {name}")

    @Slot(object)
    def _on_lossless_finished(self, value: object) -> None:
        if self._lossless_phase == "preview" or self._window_closed():
            return
        result = value if isinstance(value, dict) else {}
        self._window.inventory_model.reload()
        if result.get("cancelled"):
            self._window.activity_controller.mark_stale()
            self._lossless_status("Repair stopped · check Activity for completed files")
            return
        self._lossless_status(lossless_repair_flow.outcome_text(self._lossless_kind, result))
        title, detail = lossless_repair_flow.completion(self._lossless_kind, result)
        if title:
            self._window.shell.announce(title, detail, job=self.lossless_repair_job.thread)

    @Slot(str)
    def _on_lossless_failed(self, error: str) -> None:
        if self._window_closed():
            return
        if self._lossless_phase == "preview":
            self._lossless_status("The file check did not finish", error)
        else:
            self._window.inventory_model.reload()
            self._window.activity_controller.mark_stale()
            self._lossless_status("Repair result unavailable · check Activity", error)

    @Slot()
    def _on_lossless_thread_finished(self) -> None:
        self.lossless_repair_job.release()
        preview, self._lossless_preview = self._lossless_preview, None
        if self._lossless_phase == "preview" and preview is not None:
            self._lossless_phase = "confirm"
            self._lossless_service = preview.service
            try:
                if not self._window_closed():
                    self._confirm_lossless(preview)
            finally:
                if self.lossless_repair_job.thread is None:
                    self._close_lossless_service()
        else:
            self._close_lossless_service()
        if not self._window_closed():
            self._window.library_actions_controller.update_library_actions()

    def _close_lossless_service(self) -> None:
        self._lossless_phase = ""
        service, self._lossless_service = self._lossless_service, None
        close = getattr(service, "close", None)
        if callable(close):
            close()

    def _confirm_lossless(self, prepared: _RepairPreview) -> None:
        preview = prepared.data
        kind = self._lossless_kind
        action = lossless_repair_flow.ACTIONS[kind]
        service = prepared.service
        items = preview.get("items")
        if (
            preview.get("kind", kind) != kind
            or not isinstance(items, list)
            or len(items) != len(prepared.requested)
            or not all(
                isinstance(item, dict) and isinstance(item.get("path"), str) for item in items
            )
            or {Path(item["path"]) for item in items} != set(prepared.requested)
        ):
            self._lossless_status("The repair preview did not match these files.")
            return
        ready = [item for item in items if item.get("status") == "ready"]
        if not ready:
            note = action.nothing
            if kind == "duration_header" and any(
                item.get("status") == "needs_choice" for item in items
            ):
                note = (
                    "May be missing audio. Choose files in Tools > Audio files > "
                    "Repair MP3 duration headers."
                )
            self._lossless_status(note, "\n".join(lossless_repair_flow.left_out(items)))
            return
        confirmation_id = preview.get("confirmation_id")
        if not isinstance(confirmation_id, str) or not confirmation_id:
            self._lossless_status("The repair preview must be refreshed before confirming.")
            return
        if not self._lossless_context_current(prepared):
            return
        approved = confirm_write(self._window, lossless_repair_flow.confirmation(kind, preview))
        if self._window_closed():
            return
        if not approved:
            self._lossless_status("Repair cancelled · nothing changed")
            return
        if not self._lossless_context_current(prepared):
            return
        paths = [Path(item["path"]) for item in ready]

        def work(progress: Progress) -> dict[str, Any]:
            execute = getattr(service, _EXECUTES[kind])
            result: dict[str, Any] = execute(
                paths,
                confirmation_id=confirmation_id,
                progress=progress,
                **lossless_repair_flow.manual_options(kind, service),
            )
            return result

        self._lossless_phase = "execute"
        self._run_lossless_worker(MaintenanceWorker(work, accepts_progress=True), len(paths))
        self._lossless_status(f"{action.running} · {plural(len(paths), 'file', 'files')}…")

    def _lossless_context_current(self, prepared: _RepairPreview) -> bool:
        window = self._window
        lease = window.writer_lease_controller
        if prepared.holder is not None and lease.tool_server_holder() != prepared.holder:
            self._lossless_status("The database writer changed. Preview again.")
            return False
        actions = window.library_actions_controller
        if (
            actions.inventory_selection_count() != len(prepared.requested)
            or actions.selected_inventory_paths() != prepared.requested
        ):
            self._lossless_status("The selected files changed. Preview again.")
            return False
        return prepared.holder is not None or not lease.change_refused(self._lossless_status)

    @Slot(object)
    def _on_frame_repair_finished(self, value: object) -> None:
        if self._frame_phase == "preview":
            if isinstance(value, _RepairPreview):
                self._frame_preview = value
            return
        if self._window_closed():
            return
        result = value if isinstance(value, dict) else {}
        repaired = int(result.get("repaired_count", 0))
        failed = int(result.get("failed_count", 0))
        # 0.8.64: a repair whose cleanup waits is not plain success: say so, and show it in
        # Needs you with its choices.
        waiting = sum(
            1
            for item in result.get("items", ())
            if isinstance(item, dict) and item.get("projection_pending")
        )
        self._window.library_page.audio_integrity_status.setText(
            f"Frame repair complete · {repaired} repaired"
            + (f", {failed} failed (unchanged)" if failed else "")
            + (
                f" · cleanup waiting for {waiting}: both copies of the original are kept"
                if waiting
                else ""
            )
        )
        # Read again either way: a repair that finished its cleanup may end an older notice.
        check_repair_cleanups(self._window)
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())
        self._window.inventory_model.reload()

    @Slot(str)
    def _on_frame_repair_failed(self, error: str) -> None:
        if self._window_closed():
            return
        if self._frame_phase == "preview":
            self._window._show_audio_integrity_status(f"Frame repair preview failed · {error}")
            return
        self._window.library_page.audio_integrity_status.setText(
            "Frame repair did not finish · check Activity for completed repairs"
        )
        self._window.library_page.audio_integrity_status.setToolTip(error)
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())

    @Slot()
    def _on_frame_repair_thread_finished(self) -> None:
        self.frame_repair_job.release()
        preview, self._frame_preview = self._frame_preview, None
        if self._window_closed():
            # 0.9.1: a closed window asks nothing, so its late preview changes nothing.
            self._frame_phase = ""
            return
        if preview is not None:
            self._confirm_frame_repair(preview)
            if self.frame_repair_job.thread is not None:
                return
        self._frame_phase = ""
        self._window.library_actions_controller.update_library_actions()

    @Slot(int, int, str)
    def _on_audio_integrity_file_started(self, _index: int, _total: int, path_text: str) -> None:
        self._window.inventory_model.set_live_stage(Path(path_text), column=3, label="Auditing…")

    @Slot(int, int, str)
    def _on_audio_integrity_progress(self, completed: int, total: int, path_text: str) -> None:
        """Expose each persisted integrity result without resetting the inventory table."""

        path = Path(path_text)
        self._integrity_done = completed
        self.integrity_job.advance(completed, total)
        self._window.progress_bar.setMaximum(total)
        self._window.progress_bar.setValue(completed)
        self._window._queue_live_list_refresh(path)
        self._window.library_page.audio_integrity_status.setText(
            f"Auditing {completed} of {total} · {path.name}"
        )
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())

    @Slot(object)
    def _on_audio_integrity_finished(self, value: object) -> None:
        if not isinstance(value, AudioIntegrityBatchResult):
            self._on_audio_integrity_failed("InvalidResult")
            return
        cancelled = value.cancelled and self.integrity_job.cancel_requested
        if value.cancelled and not cancelled:
            # 0.8.22: the files a Pause left; Continue audits them. 0.8.62: on disk too, so a
            # Pause (or closing the window) survives a restart.
            self._integrity_left = self._integrity_records[self._integrity_done :]
            self.integrity_durable.keep([record.path for record in self._integrity_left])
        else:
            # Completed, or cancelled: nothing is left to continue.
            self._integrity_left = ()
            self.integrity_durable.finished()
        prefix = (
            "Integrity audit cancelled"
            if cancelled
            else "Integrity audit paused"
            if value.cancelled
            else "Integrity audit complete"
        )
        stale = f" · {value.stale_results} stale result(s) discarded" if value.stale_results else ""
        self._window.library_page.audio_integrity_status.setText(
            f"{prefix} · {value.passed} pass, {value.attention} attention, "
            f"{value.failed} fail{stale}"
        )
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())
        self._window.library_page.audio_integrity_status.setToolTip(
            "Integrity findings are advisory, source-bound, and never authorize deletion. "
            "Hover an Integrity cell for its persisted summary."
        )
        self._window.inventory_model.reload()
        self._window.progress_bar.hide()
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot(str)
    def _on_audio_integrity_failed(self, error_kind: str) -> None:
        self._integrity_left = ()
        self.integrity_durable.finished()
        self._window.library_page.audio_integrity_status.setText(
            "Integrity audit failed safely · media and prior audit evidence are unchanged"
        )
        self._window.library_page.audio_integrity_status.setToolTip(error_kind)
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())
        self._window.status_label.setToolTip(error_kind)
        self._window.progress_bar.hide()
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot()
    def _on_audio_integrity_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        self.integrity_job.release()
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
        else:
            self._window.library_actions_controller.update_library_actions()
