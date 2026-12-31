"""An Apply's second step in this window: move the files once Navidrome has read their new tags.

The Apply wrote the tags where the files are (``metadata_mutation.tags_before_move``). The moves
wait for the window's other jobs, such as the saved covers of the same Apply. Nothing is stored:
when the window closes first, the files stay and Rename only… offers them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QThread, QTimer, Slot

from beatneat.application.home_overview import plural
from beatneat.automation.move_after_tags import RENAME_LATER, WhenUnread, move_after_tags
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import FileMutationWorker, ScanCancellationToken
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

_TRY_AGAIN_MS = 250


@dataclass(frozen=True, slots=True)
class _Moves:
    places: Mapping[Path, Path]
    operation_id: str
    unread: WhenUnread


class NavidromeMoves(JobController):
    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._waiting: list[_Moves] = []
        self._current: _Moves | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_TRY_AGAIN_MS)
        self._timer.timeout.connect(self._start_next)
        self.job: WindowJob[FileMutationWorker] = WindowJob(
            "navidrome_moves",
            closing_status="Waiting for the files to move before exit...",
            label="Moving files after Navidrome's scan",
            controls=JobControls(
                stop=True,
                writes_files=True,
                pause_note="It waits for one scan and then moves the files. Cancel ends it.",
                stop_note=(
                    "End after the current rename. The other files stay where they are. "
                    f"{RENAME_LATER} Undo puts the moved ones back."
                ),
            ),
        )

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def shutdown(self) -> None:
        self._waiting.clear()
        self._timer.stop()

    def queue(self, places: Mapping[Path, Path], operation_id: str, unread: WhenUnread) -> None:
        """Move these files after the window's running jobs."""

        if places:
            self._waiting.append(_Moves(dict(places), operation_id, unread))
            self._timer.start()

    def forget_undone(self, operation_id: str) -> None:
        """Only a verified Undo withdraws the exact Apply's waiting or running move."""
        self._waiting = [item for item in self._waiting if item.operation_id != operation_id]
        if not self._waiting:
            self._timer.stop()
        if self._current is not None and self._current.operation_id == operation_id:
            self._current = None
            if self.job.cancellation is not None:
                self.job.cancellation.request_cancel()

    def with_waiting_count(self, message: str) -> str:
        """Keep the count visible before any long backup path or other result details."""
        files = {path for item in self._waiting for path in item.places}
        if self._current is not None:
            files.update(self._current.places)
        if not files:
            return message
        return f"{plural(len(files), 'file')} waiting for Navidrome. {message}"

    @Slot()
    def _start_next(self) -> None:
        if not self._waiting or self.job.thread is not None:
            return
        window = self._window
        if window._blocking_job_key(
            ignore_identification=True, ignore_cover_discovery=True, ignore_automatic_plex=True
        ) or window.track_menu_controller.change_blocker("files"):
            self._timer.start()
            return
        moves = self._current = self._waiting.pop(0)
        token = ScanCancellationToken()
        self.job.begin(len(moves.places))
        self.job.cancellation = token
        relay = self.job.relay(self)
        service_factory = window._create_ui_automation_service

        def work() -> dict[str, Any]:
            service = service_factory()
            try:
                return move_after_tags(
                    service,
                    moves.places,
                    unread=moves.unread,
                    applied=dict.fromkeys(moves.places, moves.operation_id),
                    synchronize_plex=False,
                    is_cancelled=token.is_cancelled,
                    progress=lambda done, total, _words: relay.report(done, total),
                )
            finally:
                service.close()

        thread = self.job.thread = QThread(window)
        worker = self.job.worker = FileMutationWorker(work)
        worker.moveToThread(thread)
        worker.finished.connect(self._moved)
        worker.failed.connect(self._failed)
        for ended in (worker.finished, worker.failed):
            ended.connect(thread.quit)
            ended.connect(worker.deleteLater)
        thread.finished.connect(self._thread_finished)
        thread.finished.connect(thread.deleteLater)
        window.plex_sync_controller.note_write_starting()
        window.review_page.review_action_status.setText(
            self.with_waiting_count("Files move after it reads the new tags.")
        )
        thread_lifetime.start_worker(thread, worker)

    @Slot(object)
    def _moved(self, result: object) -> None:
        if self._current is None or not isinstance(result, dict):
            return
        applied = self._current.operation_id
        self._current = None
        window = self._window
        moved = [(Path(row["source"]), Path(row["target"])) for row in result["moves"]]
        status = window.review_page.review_action_status
        status.setText(self.with_waiting_count(str(result["message"])))
        status.setToolTip("\n".join(result["reasons"]))
        if moved:
            places = tuple(target for _source, target in moved)
            window.plex_sync_controller.queue_automatic_plex_sync(
                places,
                scan_required=True,
                pending_discovery=places,
                former_paths=tuple(s for s, target in moved if s.parent != target.parent),
            )
            window.inventory_model.reload()
            window.review_queue_controller.reload_review_queue(
                changed_paths=tuple(path for pair in moved for path in pair)
            )
        operations = {row["operation_id"] for row in result["moves"]}
        undo = None
        if len(operations) == 1:
            receipt = window._last_file_receipt
            if receipt is not None and receipt.operation_id == applied:
                undo = partial(window.review_apply_controller.preview_last_change, apply_id=applied)
            else:
                undo = partial(
                    window.filename_rename_controller._undo_filename_change, operations.pop()
                )
        window.shell.announce(
            f"Moved {plural(len(moved), 'file')}."
            if moved
            else f"{plural(result['left_count'], 'file')} stayed in place.",
            str(result["message"]),
            view=window.shell.view_history("filename"),
            undo=undo,
            job=self.job.thread,
        )
        window.history_controller.reload_all_history()

    @Slot(str)
    def _failed(self, message: str) -> None:
        if self._current is None:
            return
        self._current = None
        self._window.review_page.review_action_status.setText(
            self.with_waiting_count("The new tags are written. The files stayed where they are.")
        )
        self._window._show_operation_warning(
            "The files weren't moved",
            f"The new tags are written. {RENAME_LATER}\n\n{message}",
        )

    @Slot()
    def _thread_finished(self) -> None:
        close_after = self._window._close_after_scan
        self._current = None
        self.job.release()
        self._window.job_surface_controller.refresh_job_drawer()
        self._window.library_actions_controller.update_library_actions()
        if self._waiting:
            self._timer.start()
        if close_after:
            self._window._close_after_scan = False
            self._window.close()


__all__ = ["NavidromeMoves"]
