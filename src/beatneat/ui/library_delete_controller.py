"""Recoverable removal from Library, Review and the Albums view.

``LibraryDeleteController`` runs the recoverable removal of the selected tracks: a preview off
the GUI thread, the remove confirmation (kind "remove", the red-outline button), then the move to
the Recycle Bin or managed recovery through the automation service, carrying Plex ratings,
plays and playlist entries as the removal does everywhere. Library and Review then continue at
the next row. Files are never deleted permanently. The job is on the job base (``WindowJob``
key ``library_delete``, 0.8.22): the move pauses between files (each file's move is complete
and recorded, or not started; 0.8.61: Pause ends the move there and keeps the files left), and
Continue previews the files left again and asks for the confirmation again before it moves them.
Cancel (it asks first) ends it there too and forgets the files left; the files moved stay
recoverable. Where the queue continues afterwards (``_library_delete_continuation``, which the
Albums view also sets) stays on the window.

0.8.62: the files a Pause left are kept on disk (``ui/durable_job``, with the automation server's
paused run when the server moved them), so the removal stays paused when the window closes or
the computer restarts: it shows "N of M files done" in the activity strip, and Continue previews
and confirms the files left as above. A Continue whose new confirmation is declined stays paused.

0.8.36 (part RA): a removal into the recovery folder (every removal of files on a network
share) is undone from Home and Activity (``undo_library_removal``): the restore's preview, the
write confirmation, then the automation service's byte-verified restore (each recovery copy's
SHA-256 is the one recorded at the removal, and the restored file is verified), on the same
job. Before 0.8.36 only the automation service could restore it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from PySide6.QtCore import QThread, QTimer, Slot

from beatneat.application.home_overview import RecentChange, plural
from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.application.removal_playlists import (
    PlaylistRemovalChoice,
)
from beatneat.application.restored_file import shown_notices
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.action_availability import ask_at_click
from beatneat.ui.background_workers import FilePreflightWorker, ScanCancellationToken
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.playlist_file_confirmation import (
    choose_playlist_removal,
    playlist_removal_arguments,
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, safe_status_error
from beatneat.ui.worker_delivery import JobDelivery
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

type _Phase = Literal["preview", "execute", "restore_preview", "restore"]
_MOVE_LABEL: Final = "Moving files to recovery"
_RESTORE_LABEL: Final = "Restoring files from the recovery folder"


def recovery_removal_operations(changes: Iterable[RecentChange]) -> tuple[str, ...]:
    """The operation ids of Library and duplicate removals not marked undone."""

    return tuple(
        dict.fromkeys(
            operation
            for change in changes
            if change.category in {"library_removal", "duplicate_removal"}
            and not change.is_undo
            and not change.undone
            for operation in change.operation_ids
        )
    )


def read_restorable_removals(
    session_factory: Any, changes: Iterable[RecentChange]
) -> tuple[tuple[str, ...], dict[str, str]]:
    """Read which of the requested removals have a current managed recovery receipt."""

    asked = recovery_removal_operations(changes)
    if not asked:
        return (), {}
    store = DuplicateRecoveryEventStore(session_factory)
    return asked, store.restorable_library_removals(asked, include_duplicates=True)


class LibraryDeleteController(JobController):
    """Moves the selected tracks to the Recycle Bin or managed recovery."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the job on the job base (the preview, then the move between files).
        self.job: WindowJob[FilePreflightWorker] = WindowJob(
            "library_delete",
            closing_status="Waiting for the current removal before exit…",
            label=_MOVE_LABEL,
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the current file: each file moved so far is recorded, and the "
                    "files left are kept, also when you close BeatNeat. Continue checks them "
                    "again and asks you to confirm them before it moves them."
                ),
                stop_note=(
                    "End after the current file and forget the files left; it asks first. The "
                    "files moved so far stay recoverable."
                ),
                continue_note=(
                    "Check the files left again and confirm them, then move them. Declining keeps "
                    "the removal paused."
                ),
                writes_files=True,
            ),
            on_discard=self._forget_remaining,
        )
        # 0.8.62: a Pause keeps the files left on disk (``ui/durable_job``), so Continue works
        # after the window closes or the computer restarts; Continue previews them again.
        self.durable = DurableJob(
            self.job, checkpoint_store(window), start_rest=self._continue_saved
        )
        self._library_delete_left: tuple[Path, ...] = ()
        # The paused checkpoint a Continue's preview is checking (put back if it is declined).
        self._continuing: JobCheckpoint | None = None
        self._library_delete_carried = False
        self._library_delete_confirmed: dict[str, tuple[int, int, str]] = {}
        self._library_delete_recovery_root: str | None = None
        self._library_delete_phase: _Phase | None = None
        # 0.8.36: this session's removals into the recovery folder not restored yet (their
        # operation ids and files): Home's and Activity's Undo restores them.
        self._managed_removals: dict[str, Path] = {}
        # 0.8.37 (part LE): earlier sessions' removals into managed recovery not restored yet,
        # as Home's and Activity's reads found them in the journal (operation id -> file).
        self._restorable: dict[str, Path] = {}
        self._restore_operations: tuple[str, ...] = ()
        self._restoring_duplicates = False
        self._library_delete_paths: tuple[Path, ...] = ()
        self._library_delete_result: object | None = None
        self._library_delete_error: str | None = None
        self._using_server = False
        self._server: DesktopServer | None = None
        self._paused_run_id: str | None = None
        self._paused_removal: tuple[DesktopServer | None, str | None] | None = None
        self._restore_paused_removal()

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def _restore_paused_removal(self) -> None:
        """0.8.62: a removal an earlier session paused shows as paused at "N of M files done"
        (its files left, and the automation server's paused run when it ran there)."""

        saved = self.durable.restore()
        if saved is None:
            return
        self._library_delete_left = saved.paths()
        run_id = saved.details.get("server_run_id")
        if saved.details.get("server"):
            self._paused_removal = (None, run_id if isinstance(run_id, str) else None)

    def _continue_saved(self, saved: JobCheckpoint) -> bool:
        """Continue (from the shared controls, Home or a restart): the files the Pause left,
        previewed again first."""

        if not self._library_delete_left:
            self._library_delete_left = saved.paths()
        self._continuing = saved
        started = self._continue_remaining()
        if not started:
            self._continuing = None
        return started

    def _hold_continuing(self) -> bool:
        """A Continue's new confirmation was declined (or could not be asked): the removal stays
        paused with its files left (True), as before the Continue."""

        saved, self._continuing = self._continuing, None
        if saved is None:
            return False
        self._library_delete_left = saved.paths()
        self.durable.hold(saved)
        return True

    def _forget_remaining(self) -> None:
        """0.8.61: after a Cancel nothing is left to continue; a removal the automation server
        paused for this window is cancelled there too."""

        self._library_delete_left = ()
        paused, self._paused_removal = self._paused_removal, None
        if paused is None:
            return
        server, run_id = paused
        if not run_id:
            return
        try:
            # 0.8.62: after a restart the paused run is found on the server that writes now.
            server = server or self._window.writer_lease_controller.connect_tool_server()
            if server is None:
                raise DesktopServerUnavailable("The background server is not available.")
            server.control(run_id, "cancel")
        except (DesktopServerUnavailable, OSError, RuntimeError, ValueError):
            self._window.status_label.setText(
                "The paused removal on the background server could not be cancelled; Home lists it."
            )

    def _continue_remaining(self) -> bool:
        """Continue after a Pause: preview the files left again, then move them (they were
        confirmed with the batch; the new preview only checks they are unchanged)."""

        paths, self._library_delete_left = self._library_delete_left, ()
        if not paths or self.job.active():
            self._library_delete_left = paths
            return False
        paused = self._paused_removal
        self._using_server = paused is not None
        self._server, self._paused_run_id = paused if paused is not None else (None, None)
        menu = self._window.track_menu_controller
        blocker = menu.server_change_blocker if self._using_server else menu.change_blocker
        # 0.9.7: Continue is a click; a read-only refusal also asks to switch.
        if reason := ask_at_click(blocker("files")):
            self._library_delete_left = paths
            self._window.status_label.setText(reason)
            return False
        if not self._using_server and not self._window.backup_controls.ensure_removal_location(
            paths
        ):
            self._library_delete_left = paths
            return False
        self._library_delete_carried = True
        self._library_delete_paths = paths
        self._start_removal_preview(paths)
        return True

    def _start_removal_preview(
        self, paths: tuple[Path, ...], *, playlist_choice: PlaylistRemovalChoice | None = None
    ) -> None:
        options: dict[str, Any] = {}
        if playlist_choice is not None:
            options["playlist_removal_choice"] = playlist_choice
        if self._using_server:
            self._run_library_delete_worker(
                "preview",
                lambda: self._server_preview(
                    "library.delete.preview", {"paths": list(map(str, paths)), **options}
                ),
            )
            return
        service = self._window._automation_service_for_window()
        self._run_library_delete_worker(
            "preview", lambda: service.preview_library_delete(list(paths), **options)
        )

    def _server_preview(
        self, operation: str, arguments: dict[str, object]
    ) -> tuple[DesktopServer, dict[str, Any]]:
        server = self._server or self._window.writer_lease_controller.connect_tool_server()
        if server is None:
            raise DesktopServerUnavailable("The database writer changed. Open a fresh preview.")
        return server, server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)

    @Slot()
    def delete_selected_inventory(self) -> None:
        """Preview recoverable deletion for the exact Library selection."""

        self._window._library_delete_origin = "library"
        self._window._library_delete_continuation = (
            self._window.review_queue_controller.capture_inventory_continuation()
        )
        self.start_recoverable_library_delete(
            self._window.library_actions_controller.selected_inventory_paths()
        )

    @Slot()
    def delete_selected_review(self) -> None:
        """Preview recoverable deletion for the exact Review selection."""

        if self._window.review_queue_controller.review_refresh_holds():
            return
        self._window._library_delete_origin = "review"
        self._window._library_delete_continuation = (
            self._window.review_queue_controller.make_review_continuation()
        )
        self.start_recoverable_library_delete(
            self._window.library_actions_controller.selected_review_paths()
        )

    def start_recoverable_library_delete(self, paths: tuple[Path, ...]) -> None:
        if not paths:
            self._clear_library_delete_context()
            self._window._show_notice_box(
                "No files selected",
                "Select one or more Library or Review tracks first.",
                warning=True,
            )
            return
        if len(paths) > 256:
            self._clear_library_delete_context()
            self._window._show_notice_box(
                "Too many files selected",
                "Recoverable Delete accepts at most 256 exact files per confirmed batch.",
                warning=True,
            )
            return
        if self._window._safe_mode:
            self._clear_library_delete_context()
            self._window._show_notice_box(
                "Delete unavailable", "Safe Mode does not permit media-file changes.", warning=True
            )
            return
        if self._window._background_processing_conflicts(paths):
            self._clear_library_delete_context()
            self._window._show_notice_box(
                "Delete waiting",
                "One selected file is actively being processed. Select disjoint files or retry "
                "after that file completes.",
                warning=True,
            )
            return
        if self.job.thread is not None:
            self._clear_library_delete_context()
            self._window.status_label.setText("A recoverable Delete operation is already active")
            return
        if reason := self._window.track_menu_controller.server_change_blocker("files"):
            self._clear_library_delete_context()
            self._window.status_label.setText(reason)
            self._window.writer_lease_controller.ask_to_write(
                "remove songs", retry=lambda: self.start_recoverable_library_delete(paths)
            )
            return
        remote = self._window.database_writer_state != "ready"
        if not remote and not self._window.backup_controls.ensure_removal_location(paths):
            self._clear_library_delete_context()
            return
        self._library_delete_paths = tuple(path.absolute() for path in paths)
        self._library_delete_left = ()
        self._library_delete_carried = False
        self._library_delete_confirmed = {}
        self._using_server = remote
        self._server = None
        self._paused_run_id = None
        self._paused_removal = None
        self._start_removal_preview(self._library_delete_paths)
        self._window.status_label.setText(
            f"Preparing recoverable Delete preview for {plural(len(paths), 'file')}…"
            + (f" · {SERVER_MODE_LABEL}" if remote else "")
        )

    def _clear_library_delete_context(self) -> None:
        self._window._library_delete_origin = None
        self._window._library_delete_continuation = None

    def _run_library_delete_worker(
        self,
        phase: _Phase,
        action: Callable[[], object],
    ) -> None:
        self._library_delete_phase = phase
        self._library_delete_result = None
        self._library_delete_error = None
        if phase in {"execute", "restore"}:
            self.job.begin(len(self._library_delete_paths), carried=self._library_delete_carried)
        elif not self._library_delete_carried:
            self.job.begin(None)
        self.job.abandon_before_confirmation = (
            (lambda: True)
            if self._using_server and phase in {"preview", "restore_preview"}
            else None
        )
        self.job.preview_abandoned = False
        self.job.thread = QThread(self._window)
        self.job.worker = FilePreflightWorker(action)
        self.job.worker.moveToThread(self.job.thread)
        delivery = JobDelivery(self.job)
        delivery.succeeded.connect(self._capture_library_delete_result)
        delivery.failed.connect(self._capture_library_delete_error)
        delivery.released.connect(self._on_library_delete_thread_finished)
        thread_lifetime.start_worker(self.job.thread, self.job.worker)
        self._window.library_actions_controller.update_library_actions()
        self._window.review_selection_controller.update_file_write_actions()

    @Slot(object)
    def _capture_library_delete_result(self, result: object) -> None:
        self._library_delete_result = result

    @Slot(str)
    def _capture_library_delete_error(self, message: str) -> None:
        self._library_delete_error = message

    @Slot()
    def _on_library_delete_thread_finished(self) -> None:
        if self.job.preview_abandoned:
            return
        phase = self._library_delete_phase
        result = self._library_delete_result
        error = self._library_delete_error
        paths = self._library_delete_paths
        origin = self._window._library_delete_origin
        continuation = self._window._library_delete_continuation
        # 0.8.61: a Cancel discards the files left (the release forgets the job's progress).
        cancelled = self.job.cancel_requested
        self.job.release()
        if cancelled and phase == "preview":
            self._library_delete_phase = None
            self._library_delete_result = None
            self._library_delete_error = None
            self._clear_library_delete_context()
            self._window.status_label.setText("Recoverable Delete cancelled · nothing was moved")
            self._window.library_actions_controller.update_library_actions()
            self._window.review_selection_controller.update_file_write_actions()
            return
        if phase == "preview" and self.job.state == "finished":
            # The preview is the job's first step: the move follows (or the question ends it).
            self.job.state = "running"
        self._library_delete_phase = None
        self._library_delete_result = None
        self._library_delete_error = None
        if self._using_server and phase in {"preview", "restore_preview"}:
            if isinstance(result, tuple) and len(result) == 2:
                self._server, result = result
            elif error is None:
                error = "The background server did not return a usable preview."
        if phase in {"restore_preview", "restore"}:
            self._finish_restore(phase, result, error)
            return
        if error is not None:
            self._clear_library_delete_context()
            # 0.8.62: a Continue's preview that failed leaves the removal paused as it was; a
            # move that failed leaves nothing to continue (Activity has its result).
            held = phase == "preview" and self._hold_continuing()
            if phase == "execute":
                self.durable.finished()
            self._window.status_label.setText(
                "Check Activity for the server's removal result."
                if self._using_server and phase == "execute"
                else "Recoverable Delete paused · the files left could not be checked; "
                "Continue checks them again"
                if held
                # 0.9.9: a move that broke off may have moved files already.
                else msg.TOOL_DELETE_UNFINISHED()
                if phase == "execute"
                else "Recoverable Delete failed closed · files unchanged"
            )
            self._window._show_operation_warning("Delete failed", safe_status_error(error))
            self._window.library_actions_controller.update_library_actions()
            self._window.review_selection_controller.update_file_write_actions()
            return
        if not isinstance(result, dict):
            self._clear_library_delete_context()
            self._window._show_operation_warning("Delete failed", "The Delete result was invalid.")
            return
        if phase == "preview":
            if result.get("playlist_choice_required"):
                choice = choose_playlist_removal(
                    self._window, result.get("affected_playlist_paths", ())
                )
                if choice is None:
                    self.job.state = "idle"
                    self._clear_library_delete_context()
                    self._window.status_label.setText(
                        "Removal still paused · nothing moved"
                        if self._hold_continuing()
                        else "Removal cancelled"
                    )
                    return
                QTimer.singleShot(
                    0, lambda: self._start_removal_preview(paths, playlist_choice=choice)
                )
                return
            count = int(result.get("file_count", len(paths)))
            byte_count = int(result.get("total_bytes", 0))
            noun = f"{count:,} file{'' if count == 1 else 's'}"
            destinations = result.get("removal_destinations", {})
            recovery_root = result.get("recovery_root")
            confirmed_members = {
                item["path"]: (
                    item["size_bytes"],
                    item["modified_time_ns"],
                    destinations.get(item["path"], "managed_recovery"),
                )
                for item in result.get("members", ())
            }
            title = f"Remove {noun}"
            companions = [
                item
                for item in result.get("companions", [])
                if isinstance(item, dict) and isinstance(item.get("path"), str)
            ]
            companion_refusal = result.get("companion_refusal")
            companion_rows = tuple(
                ChangeRow(
                    Path(item["path"]).name,
                    "Companion file",
                    item["path"],
                    (
                        f"Stays in place. {companion_refusal}"
                        if companion_refusal
                        else (
                            "Verified managed recovery"
                            if item.get("destination") == "managed_recovery"
                            else "Recycle Bin with verified backup"
                        )
                    ),
                )
                for item in companions
            )
            playlist_rows = playlist_removal_rows(result)
            # 0.8.5: the one write confirmation, with the remove button.
            capacity = result.get("recovery_capacity")
            if isinstance(capacity, dict) and not capacity.get("allowed", True):
                self.job.state = "idle"
                self._clear_library_delete_context()
                self._hold_continuing()
                self._window._show_operation_warning(
                    "Recovery location limit reached", str(capacity.get("message", ""))
                )
                return
            # 0.8.62: a Continue asks for the confirmation again (it never renews one silently).
            confirmed = confirm_write(
                self._window,
                WriteConfirmationSpec(
                    title=title,
                    eyebrow="Recoverable removal",
                    kind="remove",
                    summary=(
                        f"{noun} ({format_bytes(byte_count)}) leave the Library for the "
                        "destinations listed below."
                        f" {msg.SCOPE_RESCAN()}"
                    ),
                    rows=tuple(
                        ChangeRow(
                            path.name,
                            "Location",
                            str(path.parent),
                            "Windows Recycle Bin"
                            if destinations.get(str(path)) == "windows_recycle_bin"
                            else "Recovery folder",
                        )
                        for path in paths
                    )
                    + companion_rows
                    + playlist_rows,
                    **playlist_removal_dialog_fields(result),
                    unchanged=("every other file", "tags", "settings"),
                    steps=(
                        "Check each file is exactly as it was in the preview.",
                        "Verify each managed recovery copy before removing its source.",
                        "Record each move so it can be restored.",
                    ),
                    reversibility=(
                        "Use History to undo the managed recovery batch. Use Windows to "
                        "restore any file sent to the Recycle Bin."
                    ),
                    confirm_label=title,
                ),
            )
            if not confirmed:
                self.job.state = "idle"
                self._clear_library_delete_context()
                # 0.8.62: a Continue whose new confirmation is declined stays paused.
                self._window.status_label.setText(
                    "Recoverable Delete still paused · the files left were not moved"
                    if self._hold_continuing()
                    else "Recoverable Delete cancelled · files unchanged"
                )
                self._window.library_actions_controller.update_library_actions()
                self._window.review_selection_controller.update_file_write_actions()
                return
            menu = self._window.track_menu_controller
            blocker = menu.server_change_blocker if self._using_server else menu.change_blocker
            if reason := blocker("files"):
                self._clear_library_delete_context()
                self._hold_continuing()
                self._window.status_label.setText(reason)
                return
            # A Continue's scope is the files the Pause left, not the selection.
            if (
                self._using_server
                and not self._library_delete_carried
                and origin in {"library", "review"}
            ):
                actions = self._window.library_actions_controller
                current = (
                    actions.selected_review_paths()
                    if origin == "review"
                    else (actions.selected_inventory_paths())
                )
                if paths != current:
                    self._clear_library_delete_context()
                    self._window.status_label.setText(
                        "The selection changed. Preview removal again."
                    )
                    return
            self._library_delete_confirmed = confirmed_members
            self._library_delete_recovery_root = recovery_root
            confirmation_id = result.get("confirmation_id")
            if not isinstance(confirmation_id, str):
                self._clear_library_delete_context()
                self._hold_continuing()
                self._window._show_operation_warning(
                    "Delete failed", "The Delete preview ID was missing."
                )
                return
            # Confirmed: the files left are this run's scope now (a Pause keeps them again).
            self._continuing = None
            token = ScanCancellationToken()
            relay = self.job.relay(self._window)
            server = self._server
            resume_id = self._paused_run_id

            def execute() -> object:
                options = playlist_removal_arguments(result)
                if server is not None:
                    arguments: dict[str, object] = {"confirmation_id": confirmation_id, **options}
                    if resume_id is None:
                        arguments["paths"] = list(map(str, paths))
                    elif "playlist_exception_confirmation_id" in result:
                        arguments["playlist_exception_confirmation_id"] = result[
                            "playlist_exception_confirmation_id"
                        ]
                    return server.run_operation(
                        "library.delete.execute",
                        arguments,
                        progress=lambda done, total, _note: relay.report(done, total),
                        control=lambda: _server_control(token),
                        resume_id=resume_id,
                    )
                if self._using_server:
                    raise DesktopServerUnavailable("Open a fresh server removal preview.")
                service = self._window._automation_service_for_window()
                return service.execute_library_delete(
                    list(paths),
                    confirmation_id=confirmation_id,
                    is_cancelled=token.checkpoint,
                    progress=relay.report,
                    **options,
                )

            def start_execute() -> None:
                self._run_library_delete_worker("execute", execute)
                self.job.cancellation = token

            QTimer.singleShot(0, start_execute)
            self._window.status_label.setText(
                f"Moving {plural(count, 'file')} to recoverable storage…"
            )
            return

        completed = int(result.get("completed_count", 0))
        failed = int(result.get("failed_count", 0))
        companion_failures = result.get("companion_failed", [])
        for entry in result.get("companion_completed", []):
            if (
                isinstance(entry, dict)
                and isinstance(entry.get("operation_id"), str)
                and isinstance(entry.get("path"), str)
            ):
                self._managed_removals[entry["operation_id"]] = Path(entry["path"])
        # 0.8.36: the removals into the recovery folder can be undone (Home, Activity).
        for entry in result.get("completed", ()) or ():
            if not isinstance(entry, dict):
                continue
            receipt = entry.get("receipt")
            operation = entry.get("operation_id")
            if (
                isinstance(operation, str)
                and isinstance(receipt, dict)
                and receipt.get("destination") == "managed_recovery"
                and isinstance(receipt.get("path"), str)
            ):
                self._managed_removals[operation] = Path(receipt["path"])
        # 0.8.22: paused between files; Continue moves the files left (0.8.61: a Cancel
        # forgets them).
        left = tuple(Path(str(item)) for item in result.get("remaining", ()) or ())
        paused = result.get("desktop_paused_run_id")
        self._paused_run_id = paused if isinstance(paused, str) else None
        self._paused_removal = (
            (self._server, self._paused_run_id) if left and self._server is not None else None
        )
        self._library_delete_left = left
        if cancelled:
            self._forget_remaining()
            self.durable.finished()
        elif left:
            # 0.8.62: the files left go to disk, so Continue works after a restart too (the
            # server's paused run with them, when the server moved them).
            self.durable.keep(
                [str(path) for path in left],
                details={
                    "server": self._paused_removal is not None,
                    "server_run_id": self._paused_run_id,
                },
            )
        else:
            self.durable.finished()
        self._library_delete_carried = False
        # 0.8.20: the removal's Plex folder rescan, when it was not verified, is a
        # "Plex wasn't updated" banner with Synchronize now (never silent).
        failed_paths = {
            str(item.get("path", "")).casefold()
            for item in result.get("failed", [])
            if isinstance(item, dict)
        }
        moved = tuple(path for path in paths if str(path).casefold() not in failed_paths)
        self._window.plex_sync_controller.report_removal_rescan(moved, result.get("plex_rescan"))
        self._window.inventory_model.reload()
        # 0.8.36: only the moved files' rows are read again (Review held for the whole queue).
        if origin == "review":
            self._window._pending_review_continuation = continuation
            self._window.review_queue_controller.reload_review_queue_and_continue(paths)
        else:
            self._window.review_queue_controller.reload_review_queue(changed_paths=paths)
            # 0.8.34: on the reloaded rows (read on a worker in the desktop application).
            self._window.inventory_model.when_reloaded(
                lambda: self._window.review_queue_controller.continue_inventory_after_delete(
                    continuation
                )
            )
        self._window.library_page.refresh_summary()
        self._window.job_surface_controller.refresh_job_drawer()
        if completed:
            # 0.8.36 (part RA, U-14): Home and Activity read their rows again, so the removal's
            # row and its Undo show (an Activity opened before kept its old rows: no Undo).
            self._window.shell.mark_home_stale()
            activity = getattr(self._window, "activity_controller", None)
            if activity is not None:
                activity.mark_stale()
        self._window.status_label.setText(
            f"Recoverable Delete cancelled · {completed:,} moved · {len(left):,} not moved · "
            "the files moved stay recoverable"
            if cancelled and left
            else f"Recoverable Delete paused · {completed:,} moved · {len(left):,} left · "
            "Continue moves them"
            if left
            else f"Recoverable Delete complete · {completed:,} moved · {failed:,} failed"
        )
        if failed or companion_failures:
            details = result.get("failed", [])
            companion_summary = (
                "\n\nCompanion files needing attention: "
                + safe_status_error(str(companion_failures))
                if companion_failures
                else ""
            )
            self._window._show_operation_warning(
                "Delete completed with issues",
                f"{plural(completed, 'file')} moved; {failed:,} remained unchanged.\n\n"
                f"{safe_status_error(str(details))}{companion_summary}",
            )
        self._clear_library_delete_context()
        self._window.library_actions_controller.update_library_actions()
        self._window.review_selection_controller.update_file_write_actions()
        self._window.report_media_server_refresh(result.get("media_server_refresh"))

    # -- Undo of a removal into the recovery folder (0.8.36, part RA) -----------------------

    def can_restore(self, operation_ids: tuple[str, ...]) -> bool:
        """Whether these removals are removals into the recovery folder that were not restored
        yet (Home's and Activity's Undo route): this session's, or (0.8.37, part LE) an earlier
        session's that Home's or Activity's read found in the journal. The restore's preview
        checks each recovery copy and original path before anything changes."""

        return bool(operation_ids) and all(
            operation in self._managed_removals or operation in self._restorable
            for operation in operation_ids
        )

    def remember_restorable(self, asked: Iterable[str], restorable: Mapping[str, str]) -> None:
        """A read's answer for the removals it ``asked`` about (0.8.37, part LE): those in
        ``restorable`` can be undone; the others asked no longer can (restored meanwhile)."""

        for operation in asked:
            path = restorable.get(operation)
            if path:
                self._restorable[operation] = Path(path)
            else:
                self._restorable.pop(operation, None)

    def undo_library_removal(
        self, operation_ids: tuple[str, ...], *, duplicate_copies: bool = False
    ) -> None:
        """Restore these removals from the recovery folder: the restore's preview off the GUI
        thread, the write confirmation, then the byte-verified restore (see the module)."""

        window = self._window
        if not self.can_restore(operation_ids):
            window.status_label.setText("That removal can no longer be undone from here")
            return
        if window._safe_mode:
            window._show_notice_box(
                "Restore unavailable", "Safe Mode does not permit media-file changes.", warning=True
            )
            return
        if self.job.active() or window._has_active_job(
            ignore_identification=True, ignore_cover_discovery=True
        ):
            window.status_label.setText("Restore waits for the running job to finish")
            return
        if reason := window.track_menu_controller.server_change_blocker("files"):
            window.status_label.setText(reason)
            window.writer_lease_controller.ask_to_write(
                "restore removed songs",
                retry=lambda: self.undo_library_removal(
                    operation_ids, duplicate_copies=duplicate_copies
                ),
            )
            return
        self._restore_operations = operation_ids
        self._restoring_duplicates = duplicate_copies
        self._library_delete_paths = tuple(
            self._managed_removals.get(operation) or self._restorable[operation]
            for operation in operation_ids
        )
        self._library_delete_carried = False
        self.job.label = _RESTORE_LABEL
        self._using_server = window.database_writer_state != "ready"
        self._server = None
        self._paused_run_id = None
        operations = list(operation_ids)
        if self._using_server:
            self._run_library_delete_worker(
                "restore_preview",
                lambda: self._server_preview(
                    "library.recovery.restore.preview", {"operation_ids": operations}
                ),
            )
        else:
            service = window._automation_service_for_window()
            self._run_library_delete_worker(
                "restore_preview",
                lambda: service.preview_recovery_restore(operation_ids=operations),
            )
        window.status_label.setText("Checking the recovery copies…")

    def _end_restore(self, status: str) -> None:
        self.job.label = _MOVE_LABEL
        self._restore_operations = ()
        self._restoring_duplicates = False
        self._window.status_label.setText(status)
        self._window.library_actions_controller.update_library_actions()
        self._window.review_selection_controller.update_file_write_actions()
        self._window.shell.refresh_home()

    def _finish_restore(self, phase: _Phase, result: object, error: str | None) -> None:
        window = self._window
        if phase == "restore_preview" and self.job.state == "finished":
            self.job.state = "running"  # the preview is the job's first step
        if error is not None or not isinstance(result, dict):
            self.job.state = "idle" if phase == "restore_preview" else self.job.state
            self._end_restore(
                "Check Activity for the server's restore result."
                if self._using_server and phase == "restore"
                else msg.TOOL_RESTORE_UNFINISHED()
                if phase == "restore"
                else "Restore failed closed · files unchanged"
            )
            window._show_operation_warning(
                "Restore failed",
                safe_status_error(error or "The restore returned no usable result."),
            )
            return
        if phase == "restore_preview":
            self._confirm_restore(result)
            return
        restored = [item for item in result.get("restored", ()) or () if isinstance(item, dict)]
        failed = [item for item in result.get("failed", ()) or () if isinstance(item, dict)]
        restored_paths = tuple(Path(str(item.get("path", ""))) for item in restored)
        for item in restored:
            operation = str(item.get("operation_id", ""))
            self._managed_removals.pop(operation, None)
            self._restorable.pop(operation, None)
            window.look_alikes_controller.clear_restored_receipt(operation)
        if restored and self._restoring_duplicates:
            window.look_alikes_controller.copies_restored()
        window.inventory_model.reload()
        window.review_queue_controller.reload_review_queue(changed_paths=restored_paths)
        window.library_page.refresh_summary()
        window.history_controller.reload_write_history()
        window.job_surface_controller.refresh_job_drawer()
        count = len(restored)
        noun = f"{count:,} file{'' if count == 1 else 's'}"
        self._end_restore(
            f"Restored {noun} from the recovery folder · each copy verified"
            + (f" · {len(failed):,} not restored" if failed else "")
        )
        if count:
            window.shell.announce(
                f"Restored {noun}.",
                "Each file came back from the recovery folder, byte for byte the copy that was "
                "removed.",
                view=window.shell.view_history("operations"),
            )
        window.report_media_server_refresh(result.get("media_server_refresh"))
        if failed:
            window._show_operation_warning(
                "Restore completed with issues",
                f"{plural(count, 'file')} restored; {len(failed):,} were not.\n\n"
                + safe_status_error("; ".join(str(item.get("message", "")) for item in failed[:5])),
            )
        # A recovery copy had to stay. Each text says why, and where it is.
        notices = [str(item["notice"]) for item in restored if item.get("notice")]
        if notices:
            window._show_operation_warning(
                "Recovery copies were kept", "\n\n".join(shown_notices(notices))
            )

    def _confirm_restore(self, preview: dict[str, Any]) -> None:
        window = self._window
        operations = self._restore_operations
        restorable = [
            item for item in preview.get("restorable", ()) or () if isinstance(item, dict)
        ]
        confirmation_id = preview.get("confirmation_id")
        for item in preview.get("already_restored", ()) or ():
            if isinstance(item, dict):
                self._managed_removals.pop(str(item.get("operation_id", "")), None)
        if not restorable or not isinstance(confirmation_id, str):
            self.job.state = "idle"
            reason = (
                "already restored"
                if preview.get("already_restored_count")
                else "in the Windows Recycle Bin: restore it from there"
                if preview.get("recycle_bin")
                else "not restorable: its recovery copy is missing or changed"
            )
            self._end_restore(f"Nothing restored · the removal is {reason}")
            return
        count = len(restorable)
        noun = f"{count:,} file{'' if count == 1 else 's'}"
        title = f"Restore {noun} from the recovery folder"
        byte_count = sum(int(item.get("size_bytes") or 0) for item in restorable)
        confirmed = confirm_write(
            window,
            WriteConfirmationSpec(
                title=title,
                eyebrow="Restores files",
                kind="write",
                summary=(
                    f"{noun} ({format_bytes(byte_count)}) come back to the folders they were "
                    "removed from. Each recovery copy is checked against the fingerprint "
                    "(SHA-256) recorded when it was removed, and each restored file is verified."
                ),
                rows=tuple(
                    ChangeRow(
                        Path(str(item.get("path", ""))).name,
                        "Location",
                        "Recovery folder",
                        str(Path(str(item.get("path", ""))).parent),
                    )
                    for item in restorable
                )
                + tuple(
                    ChangeRow(
                        Path(edit["original"]["identity"]["path"]).name,
                        f"Restore playlist line {entry['line']}",
                        "Removed entry",
                        entry["before"],
                        tooltip=edit["original"]["identity"]["path"],
                    )
                    for item in restorable
                    for edit in item.get("playlist_edits", ())
                    for entry in edit["entries"]
                ),
                unchanged=("every other file", "tags", "settings"),
                steps=(
                    "Check each recovery copy is exactly the copy that was removed.",
                    "Copy it back to its folder and verify it there.",
                    "Record each restore in Activity.",
                ),
                reversibility="Preview another removal from Library.",
                confirm_label=title,
            ),
        )
        if not confirmed:
            self.job.state = "idle"
            self._end_restore("Restore cancelled · files unchanged")
            return
        menu = window.track_menu_controller
        blocker = menu.server_change_blocker if self._using_server else menu.change_blocker
        if blocked := blocker("files"):
            self.job.state = "idle"
            self._end_restore(blocked)
            return
        token = ScanCancellationToken()
        relay = self.job.relay(window)
        self._library_delete_paths = tuple(Path(str(item.get("path", ""))) for item in restorable)
        server = self._server

        def execute() -> object:
            if server is not None:
                return server.run_operation(
                    "library.recovery.restore.execute",
                    {"confirmation_id": confirmation_id, "operation_ids": list(operations)},
                    progress=lambda done, total, _note: relay.report(done, total),
                    control=lambda: _server_control(token),
                )
            if self._using_server:
                raise DesktopServerUnavailable("Open a fresh server restore preview.")
            service = window._automation_service_for_window()
            return service.execute_recovery_restore(
                confirmation_id=confirmation_id,
                operation_ids=list(operations),
                is_cancelled=token.checkpoint,
                progress=lambda done, total, _path: relay.report(done, total),
            )

        def start_execute() -> None:
            self._run_library_delete_worker("restore", execute)
            self.job.cancellation = token

        QTimer.singleShot(0, start_execute)
        window.status_label.setText(f"Restoring {noun} from the recovery folder…")


def _server_control(token: ScanCancellationToken) -> str | None:
    # 0.8.61: ending the work keeps it (a Pause, or the window closing) and pauses the server's
    # run; only a Cancel (``discard_requested``) cancels it and discards what is left.
    if token.is_cancelled():
        return "cancel" if token.discard_requested else "pause"
    return "pause" if token.is_pause_requested() else None
