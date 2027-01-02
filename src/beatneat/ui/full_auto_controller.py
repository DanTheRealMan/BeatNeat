"""Full Auto Process from the desktop: hands-off identification, research and verified writes.

``FullAutoController`` runs Full Auto on the job base (``WindowJob`` key ``full_auto``, a
``FullAutoWorker``): it checks the setup (providers, Plex, the write settings) and offers to open
it, confirms the run when Settings asks for that, shows each track's events and progress in the
Full Auto panel, pauses, continues, and stops after the current track, and reports the run. It
undoes one item's write (key ``full_auto_undo``, the item's Undo through the verified journal).
Closing the window asks the run to stop after the current track and waits for it. Every write
uses a verified backup and journal. The live list refreshes stay on the window.

0.8.62: a batch this window runs (it holds the writer) keeps the tracks a Pause left on disk
(``ui/durable_job``), also when closing the window pauses it, so after a restart the Full Auto
panel and the activity strip show it paused at "N of M tracks done" and Start asks "Continue from
N of M" or "Start over". Continue never renews a confirmation silently: when Settings asks for
one (``confirm_full_auto_processing``) it asks again for exactly the tracks left, and declining
keeps the batch paused. A batch on the automation server keeps its paused run there; Home lists
it and its Continue needs a new confirmation of what is left.

0.8.62 (round 3): the Full Auto panel takes a run paused on the automation server back after a
restart too. When the server's run pauses (a Pause, or closing the window), its run id, segment
and tracks left go to disk (job ``full_auto_server``); at the next start the panel and the
activity strip show it paused at "N of M tracks done". Continue asks to confirm the tracks left
again (when Settings asks for confirmations), reads the run on the server and continues exactly
that run (a fresh preview and confirmation id); Start asks to end the paused run first (Start
over); Cancel asks and ends it on the server. A run that is no longer paused, or a server that no
longer holds the writer, is forgotten and the panel says why in plain words.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import QMessageBox

from beatneat.application.job_checkpoints import JobCheckpoint, make_checkpoint
from beatneat.application.move_warnings import selection_preview, warning_lines
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.automation.full_auto_recovery import pause_text, unwritten
from beatneat.automation.full_auto_selection import PAGE, Space
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import messages_pages as pages
from beatneat.ui import messages_review as review
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime, write_questions
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.album_notes import full_auto_album_notes
from beatneat.ui.background_workers import (
    FilePreflightWorker,
    FullAutoWorker,
    ScanCancellationToken,
)
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.home_workspace import plural
from beatneat.ui.job_choices import confirm_cancel, confirm_job_cancel, guard_start
from beatneat.ui.messages_write_safety import NAMES_QUESTION
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.review_items import folder_rest_rows, other_files_text
from beatneat.ui.server_full_auto import ServerFullAuto
from beatneat.ui.window_jobs import NOTE_ONE_ITEM, JobController, JobControls, WindowJob
from beatneat.ui.window_text import folder_art_attention_notice, safe_status_error
from beatneat.ui.worker_delivery import JobDelivery
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.ui.main_window import MainWindow

# 0.8.62 (round 3): a run paused on the automation server, kept on disk for the next start.
SERVER_JOB_KEY = "full_auto_server"


def space_summary(space: Space) -> str:
    from beatneat.ui.review_run import _size

    lines = [
        auto.ROOM(
            temporary=_size(space.temporary_bytes),
            count=f"{space.kept_files:,}",
            size=_size(space.kept_bytes),
        )
    ]
    if space.history:
        lines.extend((review.RUN_HISTORY_UNDO(), auto.EXTRA(covers=f"{space.covers:,}")))
    if space.second:
        lines.append(space.second.notice)
    if space.conversions:
        names = ", ".join(Path(path).name for path in space.examples)
        if space.conversions > len(space.examples):
            names += "…"
        lines.append(auto.CONVERSIONS(count=f"{space.conversions:,}", names=names))
    if room := space.room:
        lines.append(
            review.RUN_LIMIT(count=f"{room['file_limit']:,}", size=_size(room["byte_limit"]))
        )
    return " ".join(lines)


class _FullAutoDelivery(JobDelivery):
    """Progress and confirmation belong to the same worker as the final result."""

    progress = Signal(int, int, str)
    activity = Signal(object)
    preview = Signal(object)

    @Slot(int, int, str)
    def report(self, done: int, total: int, path: str) -> None:
        if self.current():
            self.progress.emit(done, total, path)

    @Slot(object)
    def event_received(self, event: object) -> None:
        if self.current():
            self.activity.emit(event)

    @Slot(object)
    def ask(self, preview: object) -> None:
        if self.current():
            self.preview.emit(preview)


class FullAutoController(JobController):
    """Runs Full Auto Process and the Undo of one of its items."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22, 0.8.61: Pause ends after the current track (each track's write is
        # complete or not started) and keeps the tracks left for Continue (0.8.62: on disk; a
        # server run keeps them on the server); Cancel asks first, ends there and forgets them
        # (on the server the paused run is ended). Completed changes stay in place.
        self.job: WindowJob[FullAutoWorker] = WindowJob(
            "full_auto",
            closing_status="Cancelling Full Auto Process before exit...",
            label="Full Auto",
            unit="tracks",
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the current track. Each write is verified. While paused, "
                    "you can use Undo selected for changes with saved backups. Continue "
                    "processes the rest."
                ),
                stop_note=(
                    "End after the current track and forget the remaining tracks, which stay "
                    "unchanged. BeatNeat asks first."
                ),
                writes_files=True,
            ),
            on_stop=self.stop_full_auto_processing_after_current,
            on_continue=self._continue_remaining,
            continue_ready=lambda: bool(self._full_auto_left),
            on_state=self._job_state_changed,
            on_cancel=self._cancel_full_auto,
            on_discard=self._discard_remaining,
            # Closing pauses the batch (a server run stays paused for Continue).
            before_close=self._pause_on_close,
        )
        self.last_run: str | None = None
        self.saved_paths: tuple[str, ...] = ()
        self.panel_run: str | None = None
        self._full_auto_batch: tuple[Path, ...] = ()
        self._continuing_local = False
        self._preview_cleanup = False
        self._part_offset = 0
        self._full_auto_done: set[Path] = set()
        self._full_auto_left: tuple[Path, ...] = ()
        self._full_auto_paths: frozenset[Path] | tuple[Path, ...] = frozenset()
        self._full_auto_current_path: Path | None = None
        self._full_auto_server: ServerFullAuto | None = None
        self._full_auto_resuming = False
        self.end_job: WindowJob[FilePreflightWorker] = WindowJob(
            "full_auto_end",
            closing_status="Waiting for the paused Full Auto run to end before exit…",
            label="Ending paused Full Auto",
            cancels_on_close=False,
        )
        self._start_after_end: tuple[Path, ...] = ()
        self.undo_job: WindowJob[FilePreflightWorker] = WindowJob(
            "full_auto_undo",
            label="Undoing a Full Auto change",
            unit="tracks",
            controls=JobControls(
                pause_note=NOTE_ONE_ITEM,
                stop_note=(
                    "Undoing one track's change is one verified write: it can't pause or be "
                    "cancelled part-way."
                ),
                writes_files=True,
            ),
        )
        self._full_auto_undo_path: str | None = None
        # 0.8.62: the tracks a Pause of this window's own batch left, on disk (Continue after a
        # restart too; Cancel and Start over remove them, ``DurableJob.on_discard``). The batch's
        # own Continue and readiness stay: a run paused on the server keeps its tracks left there.
        self.durable = DurableJob(
            self.job, checkpoint_store(window), start_rest=lambda _saved: self._continue_remaining()
        )
        self.job.on_continue = self._continue_remaining
        self.job.continue_ready = lambda: bool(self._full_auto_left)

    def show_previous(self) -> None:
        if not self.saved_paths or not self.last_run or self.panel_run or self.job.thread:
            return
        self.panel_run = self.last_run
        panel = self._window.library_page.full_auto_decision_panel
        panel.begin(tuple(Path(path) for path in self.saved_paths))
        panel.set_finished(
            dict(
                count=len(self.saved_paths),
                applied_count=len(self.saved_paths),
                operation_id=self.panel_run,
                items=[
                    dict(path=path, applied=True, outcome="applied") for path in self.saved_paths
                ],
            )
        )
        panel.summary_label.setText(auto.AUTO_UNDO_INFO())
        panel.state_badge.setText(auto.WRITTEN())
        self.saved_paths = ()

    def review_group(self, paths: tuple[Path, ...]) -> None:
        self._window.shell.open_workspace(Workspace.REVIEW)
        queue = self._window.review_queue_controller
        queue.clear_review_filters()
        queue.set_review_state_filter("decide")
        queue.select_review_paths(paths)

    def undo_run(self) -> None:
        if self.panel_run:
            self._window.review_apply_controller.preview_last_change(self.panel_run)

    def forget_run(self, run: str | None) -> None:
        if run == self.last_run:
            self.last_run = None
        if run == self.panel_run:
            self.panel_run = None
            self._window.library_page.full_auto_decision_panel.run_restored()

    def restore_paused(self) -> None:
        """0.8.62, once the window is built: a batch an earlier session paused shows paused at
        its position (the Full Auto panel lists the tracks left), so Start asks Continue or
        Start over and Continue asks to confirm the tracks left."""

        saved = self.durable.restore()
        if saved is None:
            self._restore_paused_server_run()
            return
        left = saved.paths()
        self._full_auto_left = left
        self._full_auto_batch = left
        self._full_auto_done = set()
        self._window.library_page.full_auto_decision_panel.show_paused_after_restart(
            left, done=saved.done, total=saved.total
        )
        self._window.status_label.setText(
            f"Full Auto paused · {saved.done:,} of {saved.total:,} tracks done · Continue asks "
            "you to confirm the tracks left"
        )

    def _restore_paused_server_run(self) -> None:
        """0.8.62 (round 3): a run an earlier session left paused on the automation server shows
        paused in the Full Auto panel and the activity strip (nothing is asked of the server
        until Continue or Cancel)."""

        saved = self.durable.store.load(SERVER_JOB_KEY)
        run_id = None if saved is None else saved.details.get("run_id")
        if saved is None or not isinstance(run_id, str) or not run_id:
            return
        segment = saved.details.get("segment")
        left = saved.paths()
        self._full_auto_server = ServerFullAuto.paused(
            self._connect_paused_writer,
            run_id,
            segment=segment if isinstance(segment, int) else None,
            remaining=left,
        )
        self._full_auto_left = left
        self._full_auto_batch = left
        self._full_auto_done = set()
        progress = self.job.progress
        progress.start(saved.total, done=saved.done, carried_seconds=saved.active_seconds)
        progress.pause()
        self.job.total = saved.total
        self.job.state = "stopped"
        self._window.library_page.full_auto_decision_panel.show_paused_after_restart(
            left, done=saved.done, total=saved.total, on_server=True
        )
        self._window.status_label.setText(
            f"Full Auto paused on the background server · {saved.done:,} of {saved.total:,} "
            "tracks done · Continue asks you to confirm the tracks left"
        )

    def _connect_paused_writer(self) -> DesktopServer:
        """The automation server that holds the writer now (a restored paused run's)."""

        writer = self._window.writer_lease_controller.connect_tool_server()
        if writer is None:
            raise DesktopServerUnavailable(
                "The background server no longer holds the database writer."
            )
        return writer

    def _keep_server_run(self, server: ServerFullAuto) -> None:
        """0.8.62 (round 3): the server's run paused: keep it on disk for the next start."""

        if not server.paused_run or not server.remaining_paths:
            return
        progress = self.job.progress
        checkpoint: JobCheckpoint = make_checkpoint(
            SERVER_JOB_KEY,
            server.remaining_paths,
            total=progress.total,
            unit="tracks",
            label="Full Auto",
            active_seconds=progress.elapsed_seconds() if progress.started else 0.0,
            details={"run_id": server.paused_run, "segment": server.paused_segment},
        )
        self.durable.store.save(checkpoint)

    def _forget_server_run(self) -> None:
        self.durable.store.clear(SERVER_JOB_KEY)

    def _forget_gone_server_run(self, server: ServerFullAuto, reason: str) -> None:
        """0.8.62 (round 3): the paused run can't continue from here: forget it, say why."""

        self._forget_server_run()
        if self._full_auto_server is server:
            self._full_auto_server = None
        self._full_auto_left = ()
        self._full_auto_resuming = False
        self.job.state = "idle"
        self.job.progress.reset()
        message = f"Full Auto can't continue from here: {reason}."
        self._window.library_page.full_auto_decision_panel.show_blocked(message)
        self._window.status_label.setText(message)

    def _discard_remaining(self) -> None:
        """0.8.61: Cancel forgets the confirmed tracks a Pause left (0.8.62: on disk too)."""

        self._full_auto_left = ()

    def _pause_on_close(self) -> None:
        """Closing the window pauses the batch after the current track (a server run stays
        paused for Continue)."""

        token = self.job.cancellation
        if token is not None:
            token.request_stop_after_current()

    def _cancel_full_auto(self) -> None:
        """0.8.61: Cancel (asked first): a running batch ends after the current track and its
        tracks not started are forgotten; a run paused on the automation server is ended."""

        token = self.job.cancellation
        panel = self._window.library_page.full_auto_decision_panel
        if token is not None and self.job.thread is not None:
            token.request_cancel()
            token.request_resume()
            panel.set_cancelling()
            self._window.status_label.setText(
                "Full Auto Process · cancelling after the active track"
            )
            return
        server = self._full_auto_server
        if server is not None and server.paused_run:
            self._end_paused_full_auto(server)

    @Slot()
    def cancel_full_auto_processing(self) -> None:
        """The panel's Cancel: ask first, then end the batch (see ``_cancel_full_auto``)."""

        if self.job.can_cancel():
            if confirm_job_cancel(self._window, self.job):
                self.job.cancel()
            return
        server = self._full_auto_server
        if server is not None and server.paused_run and self.job.thread is None:
            if confirm_cancel(
                self._window,
                "Full Auto",
                done=self.job.progress.done if self.job.progress.started else 0,
                total=self.job.progress.total,
                unit="tracks",
                writes_files=True,
                paused=True,
            ):
                self._full_auto_left = ()
                self._end_paused_full_auto(server)
            return
        self._window.status_label.setText("No Full Auto Process batch is active")

    def _continue_remaining(self) -> bool:
        """Continue after a Pause: process the tracks the paused batch did not start.

        0.8.62: a batch of this window's own never renews its confirmation silently: when
        Settings asks for one, Continue asks again for exactly the tracks left, and declining
        keeps the batch paused (its tracks left stay, on disk too). A run paused on the
        automation server gets its new confirmation from the server's preview of what is left."""

        paths = self._full_auto_left
        if not paths or self.job.active() or self.undo_job.active() or self.end_job.active():
            return False
        # 0.8.62 (round 3): a run paused on the automation server asks again too; its Continue
        # then gets the server's fresh preview and confirmation id for exactly what is left.
        # A locally enabled run asks once after the worker has checked room.
        if (
            (self._full_auto_server or not self._window._user_settings.full_auto_processing_enabled)
            and len(paths) <= PAGE
            and not self._confirm_tracks_left(paths)
        ):
            self._window.status_label.setText(
                f"Full Auto stays paused · {len(paths):,} tracks left · files unchanged"
            )
            return False
        self._full_auto_left = ()
        self._start_full_auto(paths, carried=True)
        if not self.job.active():
            self._full_auto_left = paths
            return False
        return True

    def _confirmation(
        self, paths: tuple[Path, ...], *, done: int | None = None, total: int | None = None
    ) -> WriteConfirmationSpec:
        """The one structured write confirmation (0.8.10) for ``paths``; with ``done`` of
        ``total``, the question of a Continue (the tracks the paused batch left)."""

        count = plural(len(paths), "track", "tracks")
        title = (
            auto.TITLE(songs=auto.SONGS(n=len(paths)))
            if done is None
            else f"Continue Full Auto: process and apply {count}"
        )
        summary = (
            f"Full Auto identifies {plural(len(paths), 'selected track')}, chooses the artwork, "
            "approves the best proposals and writes them. Each file is checked, backed up and "
            "verified first. Activity lists every write."
        )
        if done is not None:
            summary = (
                f"The paused batch did {done:,} of {total or done + len(paths):,} tracks. "
                f"Continue processes the {len(paths):,} tracks left, listed below. " + summary
            )
        if len(paths) > PAGE:
            summary += " " + auto.SAMPLE(count=str(PAGE))
        settings = self._window._user_settings
        optional_tags = (
            settings.fill_missing_disc_titles
            or settings.fill_missing_sort_names
            or settings.fill_missing_song_artists
        )
        if settings.fill_missing_disc_titles:
            summary += " " + words.FULL_AUTO_DISC_TITLES()
        if settings.fill_missing_sort_names:
            summary += " " + words.FULL_AUTO_SORT_NAMES()
        if settings.fill_missing_song_artists:
            summary += " " + words.FULL_AUTO_SONG_ARTISTS()
            if settings.song_artists_id3v24:
                summary += f" {words.FULL_AUTO_TAG_VERSION()} {words.TAG_VERSION_NOTE()}"
        if optional_tags and settings.backup_strategy == "full_file":
            summary += " " + words.APPLY_RETAINED_SERVER()
        return WriteConfirmationSpec(
            title=title,
            summary=summary,
            rows=tuple(
                ChangeRow(path.name, "Tags, cover, location", "as now", "as identified")
                for path in paths[:PAGE]
            ),
            steps=(
                "Identify and research each track.",
                "Choose the strongest artwork and approve the best proposal.",
                "Back up each file, write the approved changes and verify them.",
                "Record each write in Activity.",
            ),
            problems=(
                *(warning_lines(selection_preview(settings, paths)) if len(paths) <= PAGE else ()),
                "The changes are decided while it runs; a failing file stops alone and the rest "
                "go on.",
            ),
            reversibility=auto.AUTO_UNDO_INFO(),
            confirm_label=auto.GO() if done is None else title,
        )

    def _confirm_tracks_left(self, paths: tuple[Path, ...]) -> bool:
        """0.8.62: Continue's new confirmation of exactly the tracks left (when Settings asks
        for confirmations before Full Auto writes)."""

        if not write_questions.ask_about_resume(self._window._user_settings):
            return True
        progress = self.job.progress
        return confirm_write(
            self._window,
            self._confirmation(
                paths,
                done=progress.done if progress.started else 0,
                total=progress.total,
            ),
        )

    def _job_state_changed(self, state: str) -> None:
        """Pause or Continue from the shared controls: the Full Auto panel follows."""

        panel = self._window.library_page.full_auto_decision_panel
        if state in {"paused", "stopping"}:
            panel.set_pausing()
            self._window.status_label.setText("Full Auto Process · pausing after the active track")
        elif state == "running":
            panel.set_running()
            self._window.status_label.setText("Full Auto Process · continuing remaining tracks")

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job, self.undo_job, self.end_job)

    @Slot()
    def start_full_auto_processing(self) -> None:
        """Start one settings-gated, exact-selection automatic write workflow (0.8.61: a
        paused batch asks first: Continue from where it paused, or Start over)."""

        server = self._full_auto_server
        # A run paused on the automation server asks its own question below (end it first).
        if (server is None or not server.paused_run) and not guard_start(self._window, self.job):
            return
        paths = self._window.library_actions_controller.selected_inventory_paths()
        if not paths:
            self._window.status_label.setText(
                "Select one or more Inventory tracks for Full Auto Process"
            )
            return
        self._start_full_auto(paths)

    def _start_full_auto(self, paths: tuple[Path, ...], *, carried: bool = False) -> None:
        """Start a batch over ``paths`` (``carried``: Continue after a Pause, so the tracks
        were confirmed already and progress goes on over the whole batch)."""

        if self.job.thread is not None or self.end_job.thread is not None:
            message = "A Full Auto Process batch is already active."
            self._window.status_label.setText(message)
            self._window.library_page.full_auto_decision_panel.show()
            return
        old_run = self._full_auto_server
        if not carried and old_run is not None and old_run.paused_run:
            if self.undo_job.thread is not None:
                self._window.status_label.setText("Wait for the selected Full Auto undo to finish")
                return
            answer = show_notice(
                "question",
                self._window,
                "End the paused Full Auto run?",
                "End the paused run before starting Full Auto for the current selection? "
                "Completed writes stay in Activity. Check there for available Undo actions.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._end_paused_full_auto(old_run, start_after=paths)
            return
        server = old_run if carried else None
        if not carried and self._window.writer_lease_controller.server_click(
            "run Full Auto", lambda: self._start_full_auto(paths)
        ):
            return
        if not carried and self._window.writer_lease_controller.tool_server_connected():
            holder = self._window.writer_lease_controller.tool_server_holder()
            if holder is not None:
                server = ServerFullAuto(lambda: self._connect_full_auto_writer(holder))
        resuming = carried and server is not None and server.paused_run is not None
        if not resuming:
            self.panel_run = None
            self.saved_paths = ()
            self._window.library_page.full_auto_decision_panel.begin(paths)
        if self._window._has_active_job(ignore_library_processing=True, ignore_full_auto=True):
            message = "Wait for the conflicting active task to finish."
            self._window.status_label.setText(message)
            self._window.library_page.full_auto_decision_panel.show_blocked(message)
            return
        overlap = self._window.library_processing_controller._library_processing_paths.intersection(
            path.absolute() for path in paths
        )
        if overlap:
            self._window.status_label.setText(
                f"Full Auto Process overlaps Process to approval on {plural(len(overlap), 'track')}"
            )
            self._window.status_label.setToolTip(words.WRITE_BUSY())
            self._window.library_page.full_auto_decision_panel.show_blocked(
                self._window.status_label.text()
            )
            return
        setup_blocker = self.full_auto_setup_blocker()
        if setup_blocker is not None:
            self._window.status_label.setText(setup_blocker)
            self._window.library_page.full_auto_decision_panel.show_blocked(
                setup_blocker, setup_available=True
            )
            return
        if server is None:
            lease = self._window.writer_lease_controller
            if lease.refuse_review_change(
                "Full Auto unavailable",
                "run Full Auto",
                self._window.status_label.setText,
                retry=lambda: self._start_full_auto(paths, carried=carried),
            ):
                self._window.library_page.full_auto_decision_panel.show_blocked(
                    self._window.status_label.text()
                )
                return
        if server is not None and not carried and not self._server_scope_selected(paths):
            self._window.library_page.full_auto_decision_panel.show_blocked(
                "The selection changed. Open Full Auto for the current tracks."
            )
            return
        try:
            service = server or self._window._create_ui_automation_service()
        except RuntimeError as exc:
            self._on_full_auto_failed(str(exc))
            return
        self._full_auto_server = server
        self._full_auto_resuming = resuming
        self._continuing_local = carried and server is None
        self._preview_cleanup = False
        self._part_offset = 0
        self.job.cancellation = ScanCancellationToken()
        if not resuming:
            self._full_auto_batch = tuple(paths)
            self._full_auto_done = set()
        self._full_auto_left = ()
        self.job.begin(len(self._full_auto_batch), carried=carried and not resuming)
        # Inventory paths are already absolute. Share the frozen selection.
        self._full_auto_paths = (
            paths if len(paths) > PAGE else frozenset(path.absolute() for path in paths)
        )
        self._full_auto_current_path = None
        self.job.thread = QThread(self._window)
        self.job.worker = FullAutoWorker(
            service,
            paths,
            self.job.cancellation,
        )
        self.job.worker.confirm_selection = not carried or (
            server is None and write_questions.ask_about_resume(self._window._user_settings)
        )
        if server is None and self._window._user_settings.full_auto_recovery_response != "current":
            self.job.worker.capacity_store = self.durable.store
            self.job.worker.capacity_total = self.job.progress.total
            # An earlier space check may have paused before the first question.
            self.job.worker.confirm_selection = True
        if server is not None:
            self.job.abandon_before_confirmation = self.job.worker.abandon_server_preview
        self.job.worker.moveToThread(self.job.thread)
        delivery = _FullAutoDelivery(self.job)
        self.job.worker.progress.connect(delivery.report)
        self.job.worker.activity_event.connect(delivery.event_received)
        self.job.worker.external_edits.connect(self._show_external_edits)
        self.job.worker.companion_preview.connect(delivery.ask)
        delivery.progress.connect(self._on_full_auto_progress)
        delivery.activity.connect(self._on_full_auto_event)
        delivery.preview.connect(self._on_companion_preview)
        delivery.succeeded.connect(self._on_full_auto_finished)
        delivery.failed.connect(self._on_full_auto_failed)
        delivery.released.connect(self._on_full_auto_thread_finished)
        self._window.status_label.setText(
            f"Full Auto Process · preparing {plural(len(paths), 'track')}"
        )
        self._window.status_label.setToolTip(
            "Processing and verified writes run in the background. Review and Activity update "
            "when the batch completes."
        )
        self._window.progress_bar.setRange(0, len(paths))
        self._window.progress_bar.setValue(0)
        self._window.progress_bar.show()
        self._window.library_actions_controller.update_library_actions()
        self._window.cancel_button.setText(
            "Cancel Active Tasks"
            if self._window._library_processing_thread is not None
            else "Cancel Full Auto Process"
        )
        self._window.cancel_button.setAccessibleName("Cancel active background processing")
        self._window.cancel_button.setToolTip(
            "End background batches at their next safe per-track boundary. Completed writes "
            "remain recorded and undoable."
        )
        self._window.cancel_button.setEnabled(True)
        self._window.library_processing_controller.update_background_queue_status()
        thread_lifetime.start_worker(self.job.thread, self.job.worker)

    def _connect_full_auto_writer(self, holder: LeaseHolder) -> DesktopServer:
        writer = self._window.writer_lease_controller.connect_tool_server(expected_holder=holder)
        if writer is None:
            raise DesktopServerUnavailable("The database writer changed. Preview Full Auto again.")
        return writer

    def _server_scope_selected(self, paths: tuple[Path, ...]) -> bool:
        return (
            not self._window._safe_mode
            and self._window.library_actions_controller.selected_inventory_paths() == paths
        )

    def full_auto_setup_blocker(self) -> str | None:
        from beatneat.ui.full_auto_setup import missing

        needs = missing(self._window._user_settings)
        if needs:
            return auto.REQUIRED(needs=", ".join(needs.values()))
        if self._window._safe_mode:
            return "Exit Safe Mode before allowing automatic file changes."
        return None

    @Slot()
    def open_full_auto_setup(self) -> None:
        from beatneat.ui.full_auto_setup import missing

        field = next(iter(missing(self._window._user_settings)), "full_auto_processing_enabled")
        self._window.navigation_controller.setup_open_settings(field)

    @Slot(object)
    def _show_external_edits(self, edits: list[Any]) -> None:
        from beatneat.ui.external_edits import show_external_edits

        if self.sender() is self.job.worker and not self.job.preview_abandoned:
            show_external_edits(self._window, edits)

    @Slot(object)
    def _on_full_auto_event(self, event: object) -> None:
        if isinstance(event, dict) and event.get("event") == "part_started":
            self._part_offset = event["offset"]
            self._full_auto_done.clear()
        if isinstance(event, dict) and event.get("event") == "batch_started":
            self.panel_run = event.get("operation_id")
        self._window.library_page.full_auto_decision_panel.apply_event(event)

    @Slot()
    def pause_full_auto_processing(self) -> None:
        token = self.job.cancellation
        if token is None or self.job.thread is None:
            self._window.status_label.setText("No Full Auto Process batch is active")
            return
        if not self.job.pause():
            self._window.status_label.setText("Full Auto Process is already pausing")

    @Slot()
    def continue_full_auto_processing(self) -> None:
        if self.job.thread is None and self._full_auto_left:
            self._continue_remaining()
            return
        token = self.job.cancellation
        if token is None or self.job.thread is None:
            self._window.status_label.setText("No paused Full Auto Process batch is available")
            return
        if self.undo_job.thread is not None:
            self._window.status_label.setText("Wait for the selected Full Auto undo to finish")
            return
        if not self.job.continue_():
            token.request_resume()
            self._job_state_changed("running")

    @Slot()
    def stop_full_auto_processing_after_current(self) -> None:
        token = self.job.cancellation
        if token is None or self.job.thread is None:
            server = self._full_auto_server
            if server is not None and server.paused_run:
                self._end_paused_full_auto(server)
            else:
                self._window.status_label.setText("No Full Auto Process batch is active")
            return
        token.request_stop_after_current()
        # 0.8.61: the end of a Pause (the tracks left are kept for Continue).
        self._window.library_page.full_auto_decision_panel.set_pausing()
        self._window.status_label.setText("Full Auto Process · pausing after the active track")

    def _end_paused_full_auto(
        self, server: ServerFullAuto, *, start_after: tuple[Path, ...] = ()
    ) -> None:
        if (
            self.end_job.thread is not None
            or self.job.thread is not None
            or self._full_auto_server is not server
            or not server.paused_run
        ):
            return
        if self.undo_job.thread is not None:
            self._window.status_label.setText("Wait for the selected Full Auto undo to finish")
            return
        self._start_after_end = start_after
        job = self.end_job
        job.thread = QThread(self._window)
        job.worker = FilePreflightWorker(server.end_paused)
        job.worker.moveToThread(job.thread)
        delivery = JobDelivery(job)
        delivery.succeeded.connect(self._on_paused_end_result)
        delivery.failed.connect(self._on_paused_end_failed)
        delivery.released.connect(self._on_paused_end_thread_finished)
        self._window.library_page.full_auto_decision_panel.set_ending()
        self._window.status_label.setText("Ending the paused Full Auto run…")
        thread_lifetime.start_worker(job.thread, job.worker)

    @Slot(object)
    def _on_paused_end_result(self, result: object) -> None:
        self._forget_server_run()
        self._full_auto_left = ()
        self._full_auto_resuming = False
        self.job.state = "finished"
        self._on_full_auto_finished(result)

    @Slot(str)
    def _on_paused_end_failed(self, message: str) -> None:
        self._start_after_end = ()
        server = self._full_auto_server
        if server is not None and server.gone_reason is not None:
            # 0.8.62 (round 3): a restored run the server no longer has (or no writer).
            self._forget_gone_server_run(server, server.gone_reason)
            return
        self._window.library_page.full_auto_decision_panel.set_paused(waiting_on_server=True)
        self._window.status_label.setText("Could not end the paused Full Auto run")
        self._window.status_label.setToolTip(safe_status_error(message))

    @Slot()
    def _on_paused_end_thread_finished(self) -> None:
        self.end_job.release()
        self._window.job_surface_controller.refresh_job_drawer()
        self._window.library_actions_controller.update_library_actions()
        paths, self._start_after_end = self._start_after_end, ()
        if self._window._close_after_scan:
            self._window._close_after_scan = False
            self._window.close()
        elif paths:
            if self._server_scope_selected(paths):
                self._start_full_auto(paths)
            else:
                self._window.status_label.setText(
                    "The selection changed. Open Full Auto for the current tracks."
                )

    @Slot(str)
    def undo_full_auto_item(self, path: str) -> None:
        if self.end_job.thread is not None:
            return
        server = self._full_auto_server
        token = self.job.cancellation
        server_paused = (
            server is not None and server.paused_run is not None and not self.job.active()
        )
        # 0.8.61: a Pause ends the batch and keeps its tracks left; nothing runs meanwhile.
        server_paused = server_paused or (self.job.thread is None and bool(self._full_auto_left))
        if not server_paused and (self.job.thread is None or token is None):
            self._window.status_label.setText("Undo is available while a Full Auto batch is paused")
            return
        if not server_paused and (token is None or not token.is_pause_requested()):
            self._window.status_label.setText(
                "Pause Full Auto Process before undoing a completed item"
            )
            return
        if self.undo_job.thread is not None:
            self._window.status_label.setText("A Full Auto item undo is already active")
            return
        event = self._window.library_page.full_auto_decision_panel.selected_event()
        if event is None or str(event.get("path", "")) != path:
            self._window.status_label.setText("Select a completed Full Auto decision to undo")
            return
        metadata_operation_id = event.get("metadata_operation_id")
        filename_operation_id = event.get("filename_operation_id")
        artwork_operation_ids = event.get("artwork_operation_ids", [])
        metadata_id = metadata_operation_id if isinstance(metadata_operation_id, str) else None
        filename_id = filename_operation_id if isinstance(filename_operation_id, str) else None
        artwork_ids = (
            [str(value) for value in artwork_operation_ids if isinstance(value, str)]
            if isinstance(artwork_operation_ids, list)
            else []
        )
        if metadata_id is None and filename_id is None and not artwork_ids:
            self._window.status_label.setText(
                "The selected item has no committed automatic write to undo"
            )
            return

        def action() -> object:
            if server is not None:
                writer = server.writer
                arguments = {
                    "metadata_operation_id": metadata_id,
                    "filename_operation_id": filename_id,
                    "artwork_operation_ids": artwork_ids,
                }
                preview = writer.call("library.full_auto.item_undo.preview", arguments)
                return writer.call(
                    "library.full_auto.item_undo.execute",
                    {**arguments, "confirmation_id": preview["confirmation_id"]},
                )
            service = self._window._create_ui_automation_service()
            preview = service.preview_full_auto_item_undo(
                metadata_operation_id=metadata_id,
                filename_operation_id=filename_id,
                artwork_operation_ids=artwork_ids,
            )
            return service.execute_full_auto_item_undo(
                metadata_operation_id=metadata_id,
                filename_operation_id=filename_id,
                artwork_operation_ids=artwork_ids,
                confirmation_id=cast(str, preview["confirmation_id"]),
            )

        self._full_auto_undo_path = path
        self.undo_job.thread = QThread(self._window)
        self.undo_job.worker = FilePreflightWorker(action)
        self.undo_job.worker.moveToThread(self.undo_job.thread)
        delivery = JobDelivery(self.undo_job)
        delivery.succeeded.connect(self._on_full_auto_undo_finished)
        delivery.failed.connect(self._on_full_auto_undo_failed)
        self._window.library_page.full_auto_decision_panel.mark_undoing(path)
        self._window.status_label.setText(f"Undoing Full Auto changes · {Path(path).name}")
        thread_lifetime.start_worker(self.undo_job.thread, self.undo_job.worker)

    @Slot(object)
    def _on_full_auto_undo_finished(self, result: object) -> None:
        path = self._full_auto_undo_path
        if path is not None:
            self._window.library_page.full_auto_decision_panel.mark_undone(path)
            self._window.status_label.setText(
                f"Full Auto change undone · {Path(path).name} · batch remains paused"
            )
            self._window._queue_live_list_refresh(Path(path), review=True, history=True)
        self._finish_full_auto_undo()
        self._window.history_controller.reload_all_history()
        if isinstance(result, dict):
            self._window.report_media_server_refresh(result.get("media_server_refresh"))

    @Slot(str)
    def _on_full_auto_undo_failed(self, message: str) -> None:
        detail = safe_status_error(message)
        self._window.status_label.setText("Full Auto item undo failed safely")
        self._window.status_label.setToolTip(detail)
        self._window.library_page.full_auto_decision_panel.set_paused(
            waiting_on_server=self._full_auto_server is not None
        )
        self._finish_full_auto_undo()
        self._window._show_operation_warning("Undo unavailable", detail)

    def _finish_full_auto_undo(self) -> None:
        self.undo_job.release()
        self._full_auto_undo_path = None

    @Slot(str)
    def undo_full_auto_album(self, group_id: str) -> None:
        if self._window._safe_mode:
            self._window.status_label.setText(words.SAFE_MODE())
            return
        if blocker := self._window._blocking_job_key(ignore_cover_discovery=True):
            self._window.status_label.setText(self._window._retry_after_job(blocker))
            return
        if self._window.writer_lease_controller.refuse_without_server(
            "undo this change", retry=lambda: self.undo_full_auto_album(group_id)
        ):
            return

        server = self._full_auto_server

        def prepare() -> object:
            if server is not None:
                return server.writer.call(
                    "library.full_auto.album_undo.preview",
                    {"group_id": group_id},
                    timeout=LONG_PREVIEW_TIMEOUT_SECONDS,
                )
            service = self._window._create_ui_automation_service()
            return service.preview_full_auto_album_undo(group_id)

        self._window.status_label.setText("Verifying album move and backups…")
        self._start_album_undo_worker(prepare, self._on_album_undo_previewed)

    def _start_album_undo_worker(
        self, action: Callable[[], object], completed: Callable[[object], None]
    ) -> None:
        job = self.undo_job
        job.thread = QThread(self._window)
        job.worker = FilePreflightWorker(action)
        job.worker.moveToThread(job.thread)
        delivery = JobDelivery(job)
        delivery.succeeded.connect(completed)
        delivery.failed.connect(self._on_album_undo_failed)
        thread_lifetime.start_worker(job.thread, job.worker)

    @Slot(object)
    def _on_album_undo_previewed(self, result: object) -> None:
        if not isinstance(result, dict):
            self._on_album_undo_failed("The preview returned no verified album move.")
            return
        # Keep the job occupied while the modal dialog is open.
        moves = result["moves"]
        rows = tuple(
            ChangeRow(Path(move["source"]).name, label, move["source"], move["target"])
            for entry in moves
            for label, move in [("Track location", entry)]
            + [("Companion location", item) for item in entry["companions"]]
        )
        confirmed = confirm_write(
            self._window,
            WriteConfirmationSpec(
                title=f"Undo album move for {plural(len(moves), 'track', 'tracks')}",
                summary="Restore the exact listed tracks and companions in reverse move order.",
                rows=rows,
                steps=(
                    "Verify every current file, backup and original path.",
                    "Restore each track through its existing verified Undo journal.",
                ),
                problems=("If a file changes during Undo, the operation stops at that track.",),
            ),
        )
        self._finish_full_auto_undo()
        if not confirmed:
            self._window.status_label.setText("Album Undo cancelled")
            return

        server = self._full_auto_server

        def execute() -> object:
            if server is not None:
                return server.writer.run_operation(
                    "library.full_auto.album_undo.execute",
                    {"group_id": result["group_id"], "confirmation_id": result["confirmation_id"]},
                    progress=lambda _done, _total, _label: None,
                )
            service = self._window._create_ui_automation_service()
            return service.execute_full_auto_album_undo(
                result["group_id"], result["confirmation_id"]
            )

        self._window.status_label.setText("Restoring the verified album move…")
        self._start_album_undo_worker(execute, self._on_album_undo_finished)

    @Slot(object)
    def _on_album_undo_finished(self, result: object) -> None:
        self._finish_full_auto_undo()
        if not isinstance(result, dict):
            return
        panel = self._window.library_page.full_auto_decision_panel
        panel.album_undo_finished(result["group_id"])
        for path in result["restored_paths"]:
            self._window._queue_live_list_refresh(Path(path), review=True, history=True)
        self._window.history_controller.reload_all_history()
        if result["undone"]:
            count = len(result["restored_paths"])
            self._window.status_label.setText(f"Restored {plural(count, 'album track')}")
        else:
            self._window._show_operation_warning("Album Undo stopped", result["message"])
        self._window.report_media_server_refresh(result.get("media_server_refresh"))

    @Slot(str)
    def _on_album_undo_failed(self, message: str) -> None:
        self._finish_full_auto_undo()
        self._window._show_operation_warning("Album Undo unavailable", safe_status_error(message))

    @Slot(int, int, str)
    def _on_full_auto_progress(self, completed: int, total: int, path: str) -> None:
        if self._full_auto_server is None:
            self._full_auto_current_path = Path(path).absolute()
            self._full_auto_done.add(Path(path).absolute())
        self.job.advance(completed, total)
        if self._full_auto_server is not None:
            self._window.library_page.full_auto_decision_panel.apply_event(
                {
                    "event": "server_progress",
                    "completed": completed,
                    "total": total,
                    "eta_seconds": self.job.progress.eta_seconds(),
                }
            )
        self._window.progress_bar.setRange(0, total)
        self._window.progress_bar.setValue(completed)
        detail = path if self._full_auto_server is not None else Path(path).name
        say_progress(
            self._window.status_label,
            f"Full Auto Process · {completed:,} of {total:,} complete · {detail}",
        )

    @Slot(object)
    def _on_companion_preview(self, preview: object) -> None:
        worker = self.job.worker
        if worker is None:
            return
        selected = self._full_auto_server is None or self._full_auto_resuming
        if not selected and not self._server_scope_selected(self._full_auto_batch):
            worker.answer_companion_preview(False)
            return
        albums = preview["albums"] if isinstance(preview, dict) else []
        companions = preview["companions"] if isinstance(preview, dict) else preview
        playlist_holds = preview.get("playlist_holds", []) if isinstance(preview, dict) else []
        cue_holds = preview.get("cue_sheet_holds", []) if isinstance(preview, dict) else []
        folder_rests = preview.get("folder_rests", []) if isinstance(preview, dict) else []
        artist_note = preview.get("song_artists_note") if isinstance(preview, dict) else None
        version_note = preview.get("tag_version_note") if isinstance(preview, dict) else None
        artist_notice = (
            " " + words.FULL_AUTO_SONG_ARTISTS()
            if artist_note == words.FULL_AUTO_SONG_ARTISTS.text
            else f" {artist_note}"
            if artist_note
            else ""
        )
        if version_note:
            known = f"{words.FULL_AUTO_TAG_VERSION.text} {words.TAG_VERSION_NOTE.text}"
            artist_notice += (
                f" {words.FULL_AUTO_TAG_VERSION()} {words.TAG_VERSION_NOTE()}"
                if version_note == known
                else f" {version_note}"
            )
        companion_groups = cast(list[dict[str, Any]], companions)
        numbered = any(group.get("occupied") for group in companion_groups)
        rows = tuple(
            ChangeRow(Path(track).name, action, source, target)
            for track, action, source, target in dict.fromkeys(
                (
                    group["path"],
                    "Copy album image" if move.get("copy") else "Companion file",
                    move["source"]["path"],
                    move["target_path"],
                )
                for group in companion_groups
                for move in group["companions"]
            )
        ) + tuple(
            ChangeRow(
                Path(move["source"]["path"]).name,
                "Album track location",
                move["source"]["path"],
                move["target_path"],
            )
            for album in albums
            for move in album
        )
        album_paths = {
            (move["source"]["path"], move["target_path"]) for album in albums for move in album
        }
        rows += tuple(
            ChangeRow(Path(source).name, "Track location", source, target)
            for source, target in dict.fromkeys(
                (group["path"], group["target_path"])
                for group in companion_groups
                if group.get("companions")
                or group.get("retains_album_companions")
                or group.get("occupied")
            )
            if (source, target) not in album_paths
        )
        rows += folder_rest_rows(folder_rests)
        spec = WriteConfirmationSpec(
            title=(
                "Review Full Auto paths"
                if playlist_holds or cue_holds or numbered
                else "Review Full Auto album moves"
                if albums
                else "Review Full Auto companion moves"
            ),
            summary=(
                "Songs listed for cue sheets keep their paths. Tags can still change in place."
                if cue_holds
                else auto.LIST()
                if playlist_holds
                else NAMES_QUESTION()
                if numbered
                else "Review the exact whole-album and companion paths before the move."
                if albums
                else "Review the companion moves and copies Full Auto can make in this run."
            )
            + artist_notice,
            rows=rows,
            other_files=other_files_text(
                folder_rests,
                preview.get("staying_files", ()) if isinstance(preview, dict) else (),
            ),
            problems=(warning_lines(preview) if isinstance(preview, dict) else ())
            + full_auto_album_notes(preview)
            + tuple(note for group in companion_groups for note in group.get("lyrics_notes", ()))
            + tuple(
                f"{Path(group['path']).name}: {group['path_change_hold']}"
                for group in companion_groups
                if group.get("path_change_hold")
            ),
            extra_details="\n".join(
                f"{hold['path']} - {hold['reason']}" for hold in (*playlist_holds, *cue_holds)
            ),
            extra_details_name="Paths held for Review"
            if cue_holds
            else "Tracks that need playlist Review",
            steps=(
                "Recheck the source files, companion contents and destination paths.",
                "Back up and verify each confirmed companion the run moves or copies.",
            ),
            reversibility=(
                "A completed album group has one verified Undo for these moves."
                if albums
                else "Undo restores moves and sends verified album image copies to recovery."
            ),
            confirm_label="Continue Full Auto",
        )
        if isinstance(preview, dict) and (paths := preview.get("selected_tracks")):
            base = self._confirmation(paths)
            spec = replace(
                spec,
                title=base.title,
                summary=base.summary
                + ((" " + spec.summary) if rows or playlist_holds or cue_holds else ""),
                rows=base.rows + spec.rows,
                steps=base.steps + spec.steps,
                problems=tuple(dict.fromkeys(base.problems + spec.problems)),
                reversibility=base.reversibility + ((" " + spec.reversibility) if rows else ""),
                confirm_label=base.confirm_label,
            )
        if isinstance(preview, dict) and (holds := preview.get("media_server_review_holds")):
            servers = ", ".join(
                preview.get("servers")
                or dict.fromkeys(name for hold in holds for name in hold["servers"])
            )
            held = preview.get("held_count", len(holds))
            total = len(preview.get("selected_tracks", ()))
            note = auto.HISTORY(servers=servers, held=str(held), total=str(total))
            if total == held:
                note += " " + auto.NONE()
            spec = replace(
                spec,
                summary=note + " " + spec.summary,
                problems=(auto.HISTORY_LABEL(), *spec.problems),
                optional_choice=auto.CHOICE() if preview.get("offer_history_choice") else "",
            )
        space = preview.get("space") if isinstance(preview, dict) else None
        alternate = preview.get("alternate_space") if isinstance(preview, dict) else None
        if not space and isinstance(preview, dict) and preview.get("recovery_notice"):
            spec = replace(spec, summary=spec.summary + " " + preview["recovery_notice"])
        if space:
            details = space_summary(space)
            if alternate and alternate != space:
                details += " " + auto.ALTERNATE() + " " + space_summary(alternate)
            spec = replace(
                spec,
                summary=spec.summary + " " + details,
                confirm_label=auto.RAISE()
                if space.room or (alternate and alternate.room)
                else spec.confirm_label,
            )
        if spec.optional_choice:
            confirmed = confirm_write(
                self._window, spec, on_choice=lambda yes: setattr(worker, "change_anyway", yes)
            )
        else:
            confirmed = confirm_write(self._window, spec)
        if self.job.worker is worker:
            if space:
                chosen = alternate if alternate and worker.change_anyway else space
                worker.raise_limits = bool(confirmed and chosen.room)
            worker.answer_companion_preview(
                confirmed and (selected or self._server_scope_selected(self._full_auto_batch))
            )

    @Slot(object)
    def _on_full_auto_finished(self, result: object) -> None:
        if self.job.preview_abandoned:
            return
        if not isinstance(result, dict):
            self._on_full_auto_failed("Full Auto Process returned no usable result.")
            return
        applied = int(result.get("applied_count", 0))
        failed = int(result.get("failed_count", 0))
        count = int(result.get("count", 0))
        cancelled = bool(result.get("cancelled", False))
        panel = self._window.library_page.full_auto_decision_panel
        if self._continuing_local and result.get("companion_confirmation_cancelled"):
            self._full_auto_left = self._full_auto_batch
            self.job.state = "stopped"
            panel.set_paused()
            self._window.status_label.setText(auto.RESUME())
            return
        panel.set_finished(result)
        run = result.get("operation_id") if not panel.run_undo_button.isHidden() else None
        if run:
            self.panel_run = self.last_run = str(run)
            self._window.review_selection_controller.update_file_write_actions()
            if cancelled:
                self._window.shell.announce(
                    auto.UNDO_RUN(),
                    auto.AUTO_UNDO_INFO(),
                    view=lambda: self._window.review_apply_controller.preview_last_change(str(run)),
                    view_label=auto.AUTO_UNDO(),
                    job=self.job.thread,
                )
        if result.get("companion_confirmation_cancelled"):
            if self._full_auto_server is not None and self._full_auto_resuming:
                self._full_auto_left = self._full_auto_server.remaining_paths
                self._keep_server_run(self._full_auto_server)
                self.job.state = "stopped"
                self._window.library_page.full_auto_decision_panel.set_paused(
                    waiting_on_server=True
                )
            else:
                self._full_auto_left = ()
                self.durable.finished()
            self._window.status_label.setText("Full Auto cancelled before writing")
            self._window.status_label.setToolTip("The file path changes were cancelled.")
            return
        self._window.report_media_server_refresh(result.get("media_server_refresh"))
        if self._full_auto_server is not None and (
            remaining := result.get("desktop_remaining_paths")
        ):
            self._full_auto_left = tuple(remaining)
            # 0.8.62 (round 3): on disk, so the panel takes it back after a restart.
            self._keep_server_run(self._full_auto_server)
            self.job.state = "stopped"
            self._window.library_page.full_auto_decision_panel.set_paused(waiting_on_server=True)
            self._window.status_label.setText(
                f"Full Auto paused on the background server · {len(remaining):,} left"
            )
            return
        if cancelled and self._full_auto_server is not None:
            self._forget_server_run()
            self._full_auto_left = ()
            self._window.status_label.setText(
                "Full Auto cancelled · open Activity for the saved result"
            )
            return
        if cancelled and self.job.cancel_requested:
            # 0.8.61: Cancel: the tracks not started stay unchanged; nothing is left.
            self._full_auto_left = ()
            self.durable.finished()
            self._window.status_label.setText(
                f"Full Auto Process cancelled · {applied:,} applied · the tracks not started "
                "are unchanged"
            )
            self._window.status_label.setToolTip(
                "Completed writes stay recorded. Check Activity for available Undo actions."
            )
            return
        if cancelled:
            # 0.8.22: the confirmed tracks a Pause left; Continue processes them.
            block = result.get("recovery_capacity_block")
            response = self._window._user_settings.full_auto_recovery_response
            if isinstance(saved := result.get("capacity_checkpoint"), JobCheckpoint):
                self._full_auto_left = result["capacity_left"]
                self.durable.saved = saved
                self.durable._note_write(result["capacity_saved"])
            else:
                if block and response != "current":
                    for row in result.get("capacity_items") or result.get("items") or ():
                        if unwritten(row):
                            self._full_auto_done.discard(Path(row["path"]).absolute())
                self._full_auto_left = tuple(
                    path
                    for index, path in enumerate(self._full_auto_batch)
                    if index >= self._part_offset and path.absolute() not in self._full_auto_done
                )
                self.durable.keep(self._full_auto_left, total=self.job.progress.total)
            left = len(self._full_auto_left)
            if left:
                self._window.library_page.full_auto_decision_panel.set_paused()
                if block and response != "current":
                    # The last progress event included the refused song. Release must
                    # leave Continue available even if that was the final song.
                    total = self.job.progress.total or len(self._full_auto_batch)
                    self.job.progress.start(
                        total,
                        done=max(0, total - left),
                        carried_seconds=self.job.progress.elapsed_seconds(),
                    )
                    self.job.state = "paused"
                    message = result.get("recovery_message") or pause_text(block)
                    panel.summary_label.setText(message + " " + panel.summary_label.text())
                    self._window.status_label.setText(message)
                    self._window.status_label.setToolTip(message)
                    self._preview_cleanup = response == "cleanup" and result.get(
                        "cleanup_preview", True
                    )
                    return
            self._window.status_label.setText(
                f"Full Auto Process paused · {applied:,} applied"
                + (f" · {left:,} left · Continue processes them" if left else "")
            )
            self._window.status_label.setToolTip(
                "Completed writes stay recorded. Unstarted tracks are unchanged. "
                "Check Activity for available Undo actions."
            )
            return
        if self._full_auto_server is None:
            # 0.8.62: the batch is done: nothing is left for a restart.
            self.durable.finished()
        else:
            self._forget_server_run()
        failed = panel.failures
        headline = pages.FULL_AUTO_NO_APPLY() if panel.no_changes_applied else auto.RUN_NAME()
        detail = panel.totals
        if panel.no_changes_applied and (
            result.get("manual_release_review_count") or result.get("unresolved_count")
        ):
            detail += " · " + pages.FULL_AUTO_CHECK_RESULTS()
        operation = str(result["operation_id"]) if result.get("operation_id") else None
        self._window.status_label.setText(f"{headline} · {detail}")
        # 0.7.43: written tracks in mixed-album folders whose folder art Plex shows everywhere.
        folder_art_notice = folder_art_attention_notice(result.get("folder_art_attention"))
        if folder_art_notice:
            self._window.status_label.setText(
                f"{self._window.status_label.text()} · {folder_art_notice}"
            )
        self._window.status_label.setToolTip(detail)
        self._window.shell.announce(
            headline,
            detail,
            view=(
                partial(self._window.shell.open_change, "", operation)
                if operation
                else self._window.shell.view_workspace(Workspace.LIBRARY)
            ),
            view_label=auto.RUN_ACTIVITY() if operation else auto.VIEW(),
            undo=partial(self._window.review_apply_controller.preview_last_change, str(run))
            if run
            else None,
            job=self.job.thread,
            operation_id=operation,
            on_results_page=panel.isVisible(),
            attention=panel.needs_attention,
            failed=bool(failed),
        )
        if failed:
            self._window._show_operation_warning(
                "Full Auto Process completed with attention items",
                f"{applied:,} of {plural(count, 'track')} were applied; {failed:,} could not be "
                "completed safely. Review the remaining proposals before retrying.",
            )

    @Slot(str)
    def _on_full_auto_failed(self, message: str) -> None:
        if self.job.preview_abandoned:
            return
        detail = safe_status_error(message)
        panel = self._window.library_page.full_auto_decision_panel
        server = self._full_auto_server
        if server is not None and server.gone_reason is not None:
            # 0.8.62 (round 3): the paused run moved on, or the server is not the writer now.
            self._forget_gone_server_run(server, server.gone_reason)
            return
        self.job.notify_failure(self._window)
        if server is not None and self._full_auto_resuming and server.paused_run:
            self._full_auto_left = server.remaining_paths
            self.job.state = "paused"
            panel.set_paused(waiting_on_server=True)
        else:
            panel.set_failed(detail)
            if self.panel_run:
                self.last_run = self.panel_run
                panel.run_undo_button.show()
            if server is None and self.job.thread is not None:
                # 0.8.62: a batch that failed while it ran leaves nothing to continue (one
                # that could not start keeps a paused batch's tracks left).
                self.durable.finished()
        self._window.status_label.setText(words.FULL_AUTO_STOPPED())
        self._window.status_label.setToolTip(detail)
        self._window.shell.announce(
            words.FULL_AUTO_STOPPED(),
            detail,
            failed=True,
            job=self.job.thread,
            operation_id=self.panel_run,
        )
        self._window._show_operation_warning(
            words.FULL_AUTO_STOPPED(), f"{detail}\n\n{words.WRITE_STOPPED_CHECK()}"
        )

    @Slot()
    def _on_full_auto_thread_finished(self) -> None:
        if self.job.preview_abandoned:
            return
        close_after = self._window._close_after_scan
        self.job.release()
        self._full_auto_paths = frozenset()
        self._full_auto_current_path = None
        self._window.library_processing_controller.update_background_queue_status()
        self._window._close_after_scan = False
        if self._window._library_processing_thread is None:
            self._window.progress_bar.hide()
        if self._full_auto_server is not None:
            self._window.tools_wiring.after_tool_write("full_auto")
        else:
            self._window.inventory_model.reload()
            self._window.review_queue_controller.reload_review_queue()
        self._window.library_page.refresh_summary()
        self._window.history_controller.reload_all_history()
        self._window.job_surface_controller.refresh_job_drawer()
        self._window.library_actions_controller.update_library_actions()
        self._window.cancel_button.setEnabled(self._window._library_processing_thread is not None)
        if self._window._library_processing_thread is not None:
            self._window.cancel_button.setText("Cancel Processing")
            self._window.cancel_button.setAccessibleName("Cancel active Process to approval batch")
        if close_after:
            self._window.close()
            return
        # 0.8.64: Full Auto trims a final frame before it writes; a cleanup that waits shows in
        # Needs you.
        check_repair_cleanups(self._window)
        if self._preview_cleanup:
            self._preview_cleanup = False
            saved = self._window._user_settings
            if saved.full_auto_recovery_response == "cleanup" and saved.backup_directory:
                self._window.backup_controls.free_recovery_space(for_paused_run=True)
