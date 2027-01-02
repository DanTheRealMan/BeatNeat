"""Library's audio tools: integrity audit, final-frame repair and lossless repairs.

``AudioToolsController`` runs these jobs for selected tracks:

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

from collections.abc import Callable
from dataclasses import dataclass
from itertools import batched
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
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import waits_for
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.audio_progress import number_text
from beatneat.ui.background_workers import (
    AudioIntegrityWorker,
    FileMutationWorker,
    MaintenanceWorker,
    ScanCancellationToken,
)
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.job_choices import guard_start
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.window_jobs import ITEM_LOOP, JobController, JobControls, WindowJob
from beatneat.ui.write_access_question import SameClick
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


def _preview_error(error: str) -> str:
    """Only this controller's own writer warning has a known translation."""

    return words.AUDIO_AUDIT_WRITER() if error == words.AUDIO_AUDIT_WRITER.text else error


class AudioToolsController(JobController):
    """Runs the integrity audit, the final-frame repair and the lossless repairs."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22, 0.8.61: the integrity audit pauses between files and continues with the
        # files a Pause left; Cancel forgets them. 0.8.62: they are kept on disk, so Continue
        # works after a restart. The final-frame repair is one confirmed batch.
        self.integrity_job: WindowJob[AudioIntegrityWorker] = WindowJob(
            "audio_integrity",
            closing_status=words.ACTIVITY_CLOSING_INTEGRITY.text,
            label=words.ACTIVITY_JOB_AUDIO_INTEGRITY.text,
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
            label=words.AUDIO_AUDIT_FRAMES.text,
            controls=JobControls(
                pause_note=words.AUDIO_AUDIT_FRAME_PAUSE(),
                stop_note=words.AUDIO_AUDIT_FRAME_STOP(),
                writes_files=True,
            ),
        )
        self._frame_preview: _RepairPreview | None = None
        self._frame_phase = ""

        # 0.8.x (part D): one confirmed batch of lossless repairs (preview, then execute).
        self.lossless_repair_job: WindowJob[MaintenanceWorker] = WindowJob(
            "lossless_repair",
            label=words.AUDIO_AUDIT_REPAIRING.text,
            controls=JobControls(
                pause_note=words.AUDIO_AUDIT_PAUSE(),
                stop_note=words.AUDIO_AUDIT_STOP(),
                writes_files=True,
            ),
        )
        self._frame_checks = self.frame_repair_job.controls
        self._lossless_checks = self.lossless_repair_job.controls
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
                words.AUDIO_AUDIT_PAUSED(done=saved.done, n=saved.total)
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
            self._window.library_page.audio_integrity_status.setText(words.AUDIO_AUDIT_GONE())
            return False
        self._start_integrity_audit(records, carried=True)
        return True

    def _records_for(self, paths: tuple[Path, ...]) -> tuple[InventoryRecord, ...]:
        """The Library's records of ``paths`` now, in that order."""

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
        records = actions.selected_inventory_records() if count else ()
        if not records or len(records) != count:
            self._window.library_page.audio_integrity_status.setText(words.AUDIO_AUDIT_SELECT())
            return
        paths = tuple(Path(record.path) for record in records)
        if self._window.track_menu_controller.run_selected_on_server(
            "library.integrity_audit",
            paths,
            action="check the audio",
            retry=SameClick(
                self.audit_selected_audio,
                self._window.library_actions_controller.selected_inventory_paths,
                "Check audio",
            ),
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
        self._window.cancel_button.setText(words.AUDIO_AUDIT_CANCEL())
        self._window.cancel_button.setAccessibleName(words.AUDIO_AUDIT_CANCEL_SPOKEN())
        self._window.cancel_button.setToolTip(words.AUDIO_AUDIT_CANCEL_TIP())
        self._window.cancel_button.setEnabled(True)
        self._window.progress_bar.setRange(0, len(records))
        self._window.progress_bar.setValue(0)
        self._window.progress_bar.show()
        self._window.library_page.audio_integrity_status.setText(
            words.AUDIO_AUDIT_AUDITING(count=number_text(len(records)))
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
            window._show_audio_integrity_status(words.AUDIO_AUDIT_DISABLED())
            return
        lease = window.writer_lease_controller
        again = SameClick(
            self.repair_selected_truncated_frames,
            self._window.library_actions_controller.selected_inventory_paths,
            "Repair final frames",
        )
        if lease.server_click("repair final frames", again):
            return
        holder = lease.tool_server_holder()
        if holder is None and lease.change_refused(
            window._show_audio_integrity_status, action="repair final frames", retry=again
        ):
            return
        actions = window.library_actions_controller
        count = actions.inventory_selection_count()
        paths = actions.selected_inventory_paths()
        if not paths or len(paths) != count:
            self._window.library_page.audio_integrity_status.setText(words.AUDIO_AUDIT_RANGE())
            self._window.library_page.audio_integrity_status.show()
            return
        self._frame_phase = "preview"
        job = self.frame_repair_job
        token = ScanCancellationToken()
        job.cancellation = token
        job.controls = JobControls(pause=True, stop=True)
        report = job.relay(window).report
        self._start_frame_worker(
            FileMutationWorker(lambda: self._preview_frames(paths, holder, token, report)),
            len(paths),
        )
        window._show_audio_integrity_status(words.AUDIO_AUDIT_CHECKING(n=len(paths)))

    def _preview_frames(
        self,
        paths: tuple[Path, ...],
        holder: LeaseHolder | None,
        token: ScanCancellationToken | None = None,
        report: Callable[[int, int], None] | None = None,
    ) -> _RepairPreview | None:
        window = self._window
        local = window._create_ui_automation_service()
        service: ToolService = local
        if holder is not None:
            server = window.writer_lease_controller.connect_tool_server(expected_holder=holder)
            if server is None:
                raise DesktopServerUnavailable(words.AUDIO_AUDIT_WRITER.text)
            service = ToolServerService(local, server)
        items: list[dict[str, Any]] = []
        parts: list[tuple[list[Path], str]] = []
        strategy = None
        for group in batched(paths, 256):
            if token is not None and token.checkpoint():
                return None
            preview = service.preview_truncated_frame_repair(list(group))
            rows = preview["items"]
            ready = [item for item in rows if item.get("repairable")]
            if (
                tuple(Path(item["path"]) for item in rows) != group
                or len(ready) != preview["repairable_count"]
                or (strategy is not None and strategy != preview["backup_strategy"])
                or not preview.get("preview_id")
            ):
                raise ValueError(words.AUDIO_AUDIT_MISMATCH())
            strategy = preview["backup_strategy"]
            if ready and holder is None:
                parts.append(([Path(item["path"]) for item in ready], preview["preview_id"]))
            elif ready:
                # A synchronous server request cannot be paused once sent. Bind each file
                # before asking the question, then hold between requests on this worker.
                for item in ready:
                    key = item.get("preview_id")
                    if not isinstance(key, str) or not key:
                        raise ValueError(words.AUDIO_AUDIT_REFRESH())
                    parts.append(([Path(item["path"])], key))
            items.extend(rows)
            if report is not None:
                report(len(items), len(paths))
        if token is not None and token.checkpoint():
            return None
        return _RepairPreview(
            service,
            holder,
            paths,
            {
                "items": items,
                "parts": parts,
                "backup_strategy": strategy,
                "repairable_count": sum(len(part) for part, _ in parts),
            },
        )

    def _confirm_frame_repair(self, prepared: _RepairPreview) -> None:
        preview = prepared.data
        count = int(preview["repairable_count"])
        items = preview["items"]
        if not items or tuple(Path(item["path"]) for item in items) != prepared.requested:
            self._window._show_audio_integrity_status(words.AUDIO_AUDIT_MISMATCH())
            return
        problems: list[str] = []
        unchecked = 0
        intact = words.AUDIO_FRAMES_INTACT()
        unreadable = words.AUDIO_REPAIR_UNREADABLE()
        for item in items:
            if item.get("repairable"):
                continue
            if item.get("removed_bytes") == 0:
                reason = intact
            else:
                unchecked += 1
                reason = unreadable
            problems.append(f"{item['path']} · {reason}")
        if count == 0 and not any(item.get("repairable") for item in items):
            label = self._window.library_page.audio_integrity_status
            label.setText(
                words.AUDIO_FRAMES_UNCHECKED(n=unchecked) if unchecked else words.AUDIO_AUDIT_NONE()
            )
            label.setToolTip("\n".join(problems))
            label.show()
            return
        undo_text = words.AUDIO_AUDIT_BACKUP()
        # 0.8.10: the one structured write confirmation.
        title = words.AUDIO_AUDIT_REPAIR(n=count)
        repairable_items = [item for item in preview["items"] if item.get("repairable")]
        repairable = [Path(item["path"]) for item in repairable_items]
        if len(repairable) != count or not set(repairable).issubset(prepared.requested):
            self._window._show_audio_integrity_status(words.AUDIO_AUDIT_MISMATCH())
            return
        if not confirm_write(
            self._window,
            WriteConfirmationSpec(
                title=title,
                summary=(words.AUDIO_AUDIT_SUMMARY(n=count, undo=undo_text)),
                problems=tuple(problems),
                rows=tuple(
                    ChangeRow(
                        PureWindowsPath(str(item["path"])).name,
                        words.AUDIO_REPAIR_AUDIO(),
                        words.AUDIO_AUDIT_PARTIAL(),
                        words.AUDIO_AUDIT_TRIMMED(),
                        tooltip=str(item["path"]),
                    )
                    for item in repairable_items
                ),
                steps=(
                    words.AUDIO_REPAIR_COMPARE(),
                    words.AUDIO_AUDIT_VERIFY(),
                    words.AUDIO_AUDIT_DECODE(),
                    words.AUDIO_AUDIT_JOURNAL(),
                ),
                unchanged=(
                    words.AUDIO_AUDIT_COMPLETE(),
                    words.AUDIO_TRIM_TAGS(),
                    words.AUDIO_TRIM_NAMES(),
                ),
                reversibility=undo_text,
                confirm_label=title,
            ),
        ):
            if not self._window_closed():
                self._window._show_audio_integrity_status(words.AUDIO_AUDIT_CANCELLED())
            return
        if self._window_closed():
            return
        window = self._window
        lease = window.writer_lease_controller
        if window.library_actions_controller.selected_inventory_paths() != prepared.requested:
            window._show_audio_integrity_status(words.AUDIO_AUDIT_SELECTION_CHANGED())
            return
        if prepared.holder is not None:
            if lease.tool_server_holder() != prepared.holder:
                window._show_audio_integrity_status(words.AUDIO_AUDIT_WRITER_CHANGED())
                return
        elif lease.change_refused(
            window._show_audio_integrity_status, action="repair final frames", ask=True
        ):
            return
        parts = preview.get("parts") or ()
        if [path for part, _ in parts for path in part] != repairable:
            window._show_audio_integrity_status(words.AUDIO_AUDIT_MISMATCH())
            return
        self._frame_phase = "execute"
        token = ScanCancellationToken()
        relay = self.frame_repair_job.relay(window)
        self.frame_repair_job.cancellation = token
        self.frame_repair_job.controls = JobControls(pause=True, stop=True, writes_files=True)

        def execute() -> dict[str, Any]:
            results: list[dict[str, Any]] = []
            stopped = False
            for part, key in parts:
                if token.checkpoint():
                    stopped = True
                    break
                if prepared.holder is not None:
                    result = prepared.service.execute_truncated_frame_repair(part, key)
                else:
                    result = prepared.service.execute_truncated_frame_repair(
                        part,
                        key,
                        is_cancelled=token.checkpoint,
                        progress=lambda done, _total, _name: relay.report(
                            len(results) + done, count
                        ),
                    )
                rows = result["items"]
                if result.get("cancelled"):
                    results.extend(rows)
                    stopped = True
                    break
                if [Path(row["path"]) for row in rows] != part:
                    raise ValueError(words.AUDIO_AUDIT_MISMATCH())
                results.extend(rows)
                relay.report(len(results), count)
            return {
                "items": results,
                "cancelled": stopped,
                "repaired_count": sum(i.get("outcome") == "repaired" for i in results),
                "failed_count": sum(i.get("outcome") == "failed" for i in results),
            }

        self._start_frame_worker(FileMutationWorker(execute), count)
        window._show_audio_integrity_status(words.AUDIO_AUDIT_REPAIRING_COUNT(n=count))

    def _start_frame_worker(self, worker: FileMutationWorker, total: int) -> None:
        self.frame_repair_job.begin(total)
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

    def _lossless_status(self, text: str, tooltip: str = "", *, running: bool = False) -> None:
        status = self._window.library_page.audio_integrity_status
        status.setText(text)
        status.setToolTip(tooltip)
        status.show()
        if running:
            say_progress(self._window.status_label, text)
        else:
            self._window.status_label.setText(text)

    def _start_lossless_repair(self, kind: str) -> None:
        window = self._window
        if self._lossless_phase:
            self._lossless_status(waits_for("lossless_repair"))
            return
        if window._reject_start_while_busy():
            return
        if window._safe_mode:
            self._lossless_status(words.AUDIO_AUDIT_SAFE())
            return
        lease = window.writer_lease_controller
        again = SameClick(
            lambda: self._start_lossless_repair(kind),
            self._window.library_actions_controller.selected_inventory_paths,
            "Repair audio",
        )
        if lease.server_click("repair audio", again):
            return
        holder = lease.tool_server_holder()
        if holder is None and lease.change_refused(
            self._lossless_status, action="repair audio", retry=again
        ):
            return
        actions = window.library_actions_controller
        count = actions.inventory_selection_count()
        paths = actions.selected_inventory_paths()
        if not paths or len(paths) != count:
            self._lossless_status(words.AUDIO_AUDIT_RANGE())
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
        self._lossless_status(words.AUDIO_AUDIT_CHECKING(n=len(paths)))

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
                raise DesktopServerUnavailable(words.AUDIO_AUDIT_WRITER.text)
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
        action = lossless_repair_flow.display_action(self._lossless_kind)
        self._lossless_status(
            words.AUDIO_AUDIT_PROGRESS(
                action=action.running,
                done=number_text(completed),
                total=number_text(total),
                name=name,
            ),
            running=True,
        )

    @Slot(object)
    def _on_lossless_finished(self, value: object) -> None:
        if self._lossless_phase == "preview" or self._window_closed():
            return
        result = value if isinstance(value, dict) else {}
        self._window.inventory_model.reload()
        if result.get("cancelled"):
            self._window.activity_controller.mark_stale()
            self._lossless_status(words.AUDIO_AUDIT_STOPPED())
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
            self._lossless_status(words.AUDIO_AUDIT_CHECK_FAILED(), _preview_error(error))
        else:
            self.lossless_repair_job.notify_failure(self._window)
            self._window.inventory_model.reload()
            self._window.activity_controller.mark_stale()
            self._lossless_status(words.AUDIO_AUDIT_UNKNOWN(), error)

    @Slot()
    def _on_lossless_thread_finished(self) -> None:
        self.lossless_repair_job.release()
        self.lossless_repair_job.controls = self._lossless_checks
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
        action = lossless_repair_flow.display_action(kind)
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
            self._lossless_status(words.AUDIO_AUDIT_MISMATCH())
            return
        ready = [item for item in items if item.get("status") == "ready"]
        if not ready:
            note = action.nothing
            if any(item.get("status") == "needs_choice" for item in items):
                header = kind == "duration_header"
                note = (words.AUDIO_AUDIT_MISSING if header else words.REPAIR_FILES_CHOOSE_THERE)()
            self._lossless_status(note, "\n".join(lossless_repair_flow.left_out(items)))
            return
        confirmation_id = preview.get("confirmation_id")
        if not isinstance(confirmation_id, str) or not confirmation_id:
            self._lossless_status(words.AUDIO_AUDIT_REFRESH())
            return
        if not self._lossless_context_current(prepared):
            return
        approved = confirm_write(self._window, lossless_repair_flow.confirmation(kind, preview))
        if self._window_closed():
            return
        if not approved:
            self._lossless_status(words.AUDIO_AUDIT_DECLINED())
            return
        if not self._lossless_context_current(prepared):
            return
        paths = [Path(item["path"]) for item in ready]

        token = ScanCancellationToken()
        self.lossless_repair_job.cancellation = token
        self.lossless_repair_job.controls = JobControls(pause=True, stop=True, writes_files=True)

        def work(progress: Progress) -> dict[str, Any]:
            execute = getattr(service, _EXECUTES[kind])
            result: dict[str, Any] = execute(
                paths,
                confirmation_id=confirmation_id,
                progress=progress,
                is_cancelled=token.checkpoint,
                **lossless_repair_flow.manual_options(kind, service),
            )
            return result

        self._lossless_phase = "execute"
        self._run_lossless_worker(MaintenanceWorker(work, accepts_progress=True), len(paths))
        self._lossless_status(words.AUDIO_AUDIT_APPLYING(action=action.running, n=len(paths)))

    def _lossless_context_current(self, prepared: _RepairPreview) -> bool:
        window = self._window
        lease = window.writer_lease_controller
        if prepared.holder is not None and lease.tool_server_holder() != prepared.holder:
            self._lossless_status(words.AUDIO_AUDIT_WRITER_CHANGED())
            return False
        actions = window.library_actions_controller
        if (
            actions.inventory_selection_count() != len(prepared.requested)
            or actions.selected_inventory_paths() != prepared.requested
        ):
            self._lossless_status(words.AUDIO_AUDIT_SELECTION_CHANGED())
            return False
        return prepared.holder is not None or not lease.change_refused(
            self._lossless_status, action="repair audio", ask=True
        )

    @Slot(object)
    def _on_frame_repair_finished(self, value: object) -> None:
        if self._frame_phase == "preview":
            if isinstance(value, _RepairPreview):
                self._frame_preview = value
            elif not self._window_closed():
                self._window._show_audio_integrity_status(words.AUDIO_AUDIT_STOPPED())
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
            (words.AUDIO_AUDIT_STOPPED() + " " if result.get("cancelled") else "")
            + words.AUDIO_AUDIT_FRAME_DONE(count=number_text(repaired))
            + (words.AUDIO_AUDIT_FRAME_FAILED(count=number_text(failed)) if failed else "")
            + (words.AUDIO_AUDIT_FRAME_WAITING(count=number_text(waiting)) if waiting else "")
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
            self._window._show_audio_integrity_status(
                words.AUDIO_AUDIT_FRAME_PREVIEW(error=_preview_error(error))
            )
            return
        self.frame_repair_job.notify_failure(self._window)
        self._window.library_page.audio_integrity_status.setText(words.AUDIO_AUDIT_NOT_FINISHED())
        self._window.library_page.audio_integrity_status.setToolTip(error)
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())

    @Slot()
    def _on_frame_repair_thread_finished(self) -> None:
        self.frame_repair_job.release()
        self.frame_repair_job.controls = self._frame_checks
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
        self._window.inventory_model.set_live_stage(
            Path(path_text), column=3, label=words.AUDIO_AUDIT_ACTIVE()
        )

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
            words.AUDIO_AUDIT_STAGE(
                done=number_text(completed), total=number_text(total), name=path.name
            )
        )
        say_progress(
            self._window.status_label, self._window.library_page.audio_integrity_status.text()
        )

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
            words.AUDIO_AUDIT_ENDED()
            if cancelled
            else words.AUDIO_AUDIT_STOPPED_PAUSED()
            if value.cancelled
            else words.AUDIO_AUDIT_DONE()
        )
        stale = (
            words.AUDIO_AUDIT_STALE(count=number_text(value.stale_results))
            if value.stale_results
            else ""
        )
        self._window.library_page.audio_integrity_status.setText(
            words.AUDIO_AUDIT_RESULT(
                state=prefix,
                passed=number_text(value.passed),
                attention=number_text(value.attention),
                failed=number_text(value.failed),
                stale=stale,
            )
        )
        self._window.status_label.setText(self._window.library_page.audio_integrity_status.text())
        self._window.library_page.audio_integrity_status.setToolTip(words.AUDIO_AUDIT_ADVISORY())
        self._window.inventory_model.reload()
        self._window.progress_bar.hide()
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot(str)
    def _on_audio_integrity_failed(self, error_kind: str) -> None:
        self._integrity_left = ()
        self.integrity_durable.finished()
        self.integrity_job.notify_failure(self._window)
        self._window.library_page.audio_integrity_status.setText(words.AUDIO_AUDIT_FAILURE())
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
