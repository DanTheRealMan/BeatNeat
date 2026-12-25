"""Automated Library processing: the job that fingerprints, identifies and researches tracks.

``LibraryProcessingController`` starts automated processing after a scan or from the inventory
(the selection or the Library's unprocessed tracks), in batches queued behind a running one, with
the exact active-path guard that keeps a write from overlapping a track still being read. While
the ``LibraryProcessingWorker`` runs off the GUI thread it shows each stage's progress and an
estimated time left (recalibrated once a second by ``_library_processing_eta_timer``, which stops
when the window closes), refreshes changed rows in place, and keeps a restart checkpoint so an
interrupted run resumes from the last completed contiguous work. The job is on the job base
(``WindowJob`` key ``library_processing``, 0.8.22, 0.8.61): Pause ends after the current file
and keeps the restart checkpoint (on disk), so Continue processes what is left, after a restart
too; Cancel asks first, ends there and clears the checkpoint, so the next run starts over;
``closeEvent`` waits for it.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QThread, QTimer, Slot

from beatneat.application.album_rules_version import album_rules_version
from beatneat.application.content_classes import personal_recording_reasons
from beatneat.application.deep_research_service import deep_research_scoring_policy_version
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.home_overview import plural
from beatneat.application.library_processing import (
    LibraryProcessingProgress,
    LibraryProcessingResult,
    LibraryProcessingService,
)
from beatneat.application.provider_runtime import (
    acoustid_lookup_ready,
    album_choice_policy,
    create_artwork_discovery_service,
    deep_research_lanes,
)
from beatneat.db.library_processing_checkpoint_repository import (
    LibraryProcessingCheckpointRepository,
)
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import LibraryProcessingWorker, ScanCancellationToken
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.window_jobs import ITEM_LOOP, JobController, JobState, WindowJob
from beatneat.ui.window_text import batch_eta_label, deep_stage_eta_label, safe_status_error
from beatneat.ui.write_access_question import SameClick

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


class LibraryProcessingController(JobController):
    """Runs automated Library processing: batches, progress, ETA and the restart checkpoint."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the job on the job base, with the shared Pause, Continue and Cancel.
        self.job: WindowJob[LibraryProcessingWorker] = WindowJob(
            "library_processing",
            closing_status="Cancelling automated processing before exit...",
            label="Processing the library",
            unit="steps",
            controls=ITEM_LOOP,
            on_stop=self._stop_after_current_file,
            on_continue=self._continue_from_checkpoint,
            continue_ready=lambda: bool(self._window._resumable_library_processing_paths),
            on_state=self._job_state_changed,
            on_discard=self._discard_when_idle,
        )
        self._library_processing_paths: frozenset[Path] = frozenset()
        self._library_processing_checkpoint_last_saved = -1
        self._library_processing_operation_id: str | None = None
        self._library_processing_path_count = 0
        self._library_processing_scope_label = "Library files"
        self._library_processing_started_at = 0.0
        self._library_processing_historical_seconds_per_unit: float | None = None
        self._library_processing_deep_seconds_per_item = 60.0
        self._library_processing_completed_elapsed = 0.0
        self._library_processing_network_started_at: float | None = None
        self._library_processing_completed_units = 0
        self._library_processing_total_units = 0
        self._library_processing_current_stage = "Preparing"
        self._library_processing_current_message = ""
        self._library_processing_current_path: Path | None = None
        self._library_processing_stage_started_at = 0.0
        self._library_processing_stage_completed = 0
        self._library_processing_stage_total = 0
        self._library_processing_stage_completed_elapsed = 0.0
        self._library_processing_stage_active = False
        self._library_processing_eta_timer = QTimer(self._window)
        self._library_processing_eta_timer.setInterval(1_000)
        self._library_processing_eta_timer.timeout.connect(self.update_library_processing_elapsed)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def _stop_after_current_file(self) -> None:
        if self.job.cancellation is not None:
            self.job.cancellation.request_stop_after_current()
        self._window._identification_pause_requested = False
        self._window._library_processing_status_suspended = True
        self._library_processing_eta_timer.stop()
        self._window.library_workspace.set_identification_activity(
            "Cancelling after the current file; completed results will remain saved."
            if self.job.cancel_requested
            else "Pausing after the current file; completed results will remain saved and "
            "Continue processes the rest.",
            active=True,
        )
        self._window.library_page.pause_identification_button.setEnabled(False)
        self._window.library_page.cancel_identification_button.setEnabled(False)

    def _discard_when_idle(self) -> None:
        """0.8.61: Cancel clears the restart checkpoint once nothing runs (a running job's
        end clears it, ``_on_library_processing_finished``)."""

        if self.job.thread is None:
            self.discard_checkpoint()

    def discard_checkpoint(self) -> None:
        """Forget the paused processing (its restart checkpoint too): the next run starts over;
        the evidence already saved stays."""

        had = bool(self._window._resumable_library_processing_paths)
        self._clear_library_processing_checkpoint()
        if had:
            self._window.library_workspace.set_identification_activity(
                "Processing cancelled; completed evidence stays saved.", active=False
            )

    def _continue_from_checkpoint(self) -> bool:
        if not self._window._resumable_library_processing_paths:
            return False
        self._window.identification_controller.resume_identification()
        return self.job.active()

    def _job_state_changed(self, state: JobState) -> None:
        """Pause or Continue from the shared controls: the panel and the estimate follow."""

        if state == "paused":
            self._window._identification_pause_requested = True
            self._window._library_processing_status_suspended = True
            self._library_processing_eta_timer.stop()
            self._window.library_workspace.set_identification_activity(
                "Pause requested; the active file or provider request will finish first.",
                active=True,
                paused=True,
            )
        elif state == "running":
            self._window._identification_pause_requested = False
            self._window._library_processing_status_suspended = False
            self.update_library_processing_elapsed()
            self._library_processing_eta_timer.start()
            self._window.library_workspace.set_identification_activity(
                "Processing continuing from the next safe file boundary...",
                active=True,
            )

    @Slot()
    def shutdown(self) -> None:
        """The window is closing: the processing estimate's once-a-second timer stops."""

        self._library_processing_eta_timer.stop()

    def start_automatic_library_processing(self) -> None:
        """Process selected inventory paths, or rescan/process all when none are selected."""

        selected_paths = self._window.library_actions_controller.selected_inventory_paths()
        if selected_paths:
            if self.job.thread is not None:
                overlap = self.owned_background_batch_paths().intersection(
                    path.absolute() for path in selected_paths
                )
                if overlap:
                    self._window.status_label.setText(
                        f"This batch overlaps {plural(len(overlap), 'active or queued track')}"
                    )
                    self._window.status_label.setToolTip(
                        "Select disjoint tracks; each exact path may belong to only one background "
                        "batch at a time."
                    )
                    return
                if len(self._window._pending_library_processing_batches) >= 8:
                    self._window.status_label.setText("The Process to approval queue is full")
                    self._window.status_label.setToolTip(
                        "Wait for one of the eight snapshotted queued batches to start."
                    )
                    return
                self._window._pending_library_processing_batches.append(selected_paths)
                self._window.status_label.setText(
                    f"Queued process to approval ({len(selected_paths):,}) · position "
                    f"{len(self._window._pending_library_processing_batches):,}"
                )
                self._window.status_label.setToolTip(
                    "The exact selection is retained and will start automatically in the read/"
                    "research lane. A disjoint Full Auto batch can run in parallel."
                )
                self.update_background_queue_status()
                self._window.library_actions_controller.update_library_actions()
                return
            if self._window._has_active_job(
                ignore_library_processing=True,
                ignore_full_auto=True,
            ):
                self._window.status_label.setText("Wait for the conflicting active task to finish")
                return
            overlap = self._window.full_auto_controller._full_auto_paths.intersection(
                path.absolute() for path in selected_paths
            )
            if overlap:
                self._window.status_label.setText(
                    f"Process to approval overlaps Full Auto on {plural(len(overlap), 'track')}"
                )
                self._window.status_label.setToolTip(
                    "Choose a disjoint selection; the same file cannot be researched while a "
                    "verified write batch owns it."
                )
                return
        elif self._window._reject_start_while_busy():
            return
        if (
            not self._window._provider_settings_ready()
            or not self._window._deep_research_settings_ready()
        ):
            self._window.status_label.setText(
                "Automated processing needs configured online providers"
            )
            self._window.status_label.setToolTip(
                "Enable Online lookup, AcoustID, MusicBrainz, and the keyring credential "
                "reference in Provider Settings."
            )
            self._window._show_notice_box(
                "Automated processing unavailable",
                "Set up the online providers first (Settings > Identification and research, "
                "or Help > "
                "Set up "
                "BeatNeat), then run Scan & process all.",
                warning=True,
            )
            return
        if selected_paths:
            if self._window.track_menu_controller.run_selected_on_server(
                "library.process",
                selected_paths,
                action="process the selected tracks",
                retry=SameClick(
                    self.start_automatic_library_processing,
                    self._window.library_actions_controller.selected_inventory_paths,
                    "Process",
                ),
            ):
                return
            self._window.status_label.setText(
                f"Automated processing · {plural(len(selected_paths), 'selected track')} only"
            )
            self.start_automatic_processing_from_inventory(
                selected_paths,
                selected_scope=True,
            )
            return
        roots, selected_files = self._window._operation_scope_from_selection()
        if not roots and not selected_files:
            self._window._show_notice_box(
                "No scope selected",
                "Add at least one folder or audio file before running Scan & process all.",
                warning=False,
            )
            return
        self._window._automatic_processing_after_scan = True
        self._window.status_label.setText("Automated processing · rescanning the complete scope")
        self._window.scan_controller.start_scan()
        if self._window.scan_controller.job.thread is None:
            self._window._automatic_processing_after_scan = False

    def start_automatic_processing_from_inventory(
        self,
        paths: tuple[Path, ...] | None = None,
        *,
        selected_scope: bool = False,
        resume_completed_units: int = 0,
        resume_stage: str = "Preparing",
    ) -> None:
        paths = (
            self._window.library_actions_controller.all_inventory_paths()
            if paths is None
            else tuple(dict.fromkeys(paths))
        )
        if not paths:
            self._window._automatic_processing_after_scan = False
            self._window.status_label.setText(
                "Automated processing found no inventoried audio files"
            )
            self._window.library_actions_controller.update_library_actions()
            return
        settings = self._window._user_settings
        service = LibraryProcessingService(
            session_factory=self._window._session_factory,
            fingerprint=FingerprintService(
                self._window._session_factory,
                self._window._configured_fingerprint_adapter(settings),
            ),
            identification_factory=lambda: self._window._identification_service_factory(settings),
            deep_research_factory=lambda: self._window._deep_research_service_factory(settings),
            # Batch discovery owns its provider clients.  Review may load retained
            # results concurrently through the shared UI service without sharing a
            # mutable service instance across threads.
            artwork_factory=lambda: create_artwork_discovery_service(
                self._window._session_factory, settings
            ),
            deep_research_policy_version=deep_research_scoring_policy_version(
                settings.original_album_policy,
                settings.featured_artist_policy,
                settings.featured_artist_join_style,
                album_choice_policy(settings),
            ),
            # 0.7.96 part B, ruling ct: personal recordings stay out of research.
            personal_recordings=personal_recording_reasons(settings),
            # 0.7.96 part C (N3): processing_lanes_deep_research.
            deep_research_lanes=deep_research_lanes(settings),
            # 0.8.x (unreleased): AcoustID lookups it refused are asked again once it can answer.
            fingerprint_lookup_ready=acoustid_lookup_ready(self._window._session_factory, settings),
            # 0.8.x (unreleased; part Y): an older engine's failures are fingerprinted again.
            retry_outdated_fingerprints=(
                getattr(settings, "fingerprint_retry_outdated_failures", "automatic") == "automatic"
            ),
            # 0.8.37 part AC2 (limitation FA-9): research that fails the same way waits.
            repeat_failure_backoff=getattr(
                settings, "research_repeat_failure_backoff", "until_change"
            ),
            # 0.8.37 part AC2 (ID-2 b): tag-matching fingerprint matches are researched again
            # once when the album-choice rules change version.
            album_rules_version=(
                album_rules_version(settings)
                if getattr(settings, "research_tag_match_rerun", "on_rules_change")
                == "on_rules_change"
                else None
            ),
        )
        self.job.cancellation = ScanCancellationToken()
        self._library_processing_paths = frozenset(path.absolute() for path in paths)
        self._window._resumable_library_processing_paths = ()
        self._window._resumable_library_processing_selected_scope = False
        self._window._resumable_library_processing_completed_units = 0
        self._window._resumable_library_processing_stage = "Preparing"
        self._library_processing_checkpoint_last_saved = resume_completed_units
        with self._window._session_factory.begin() as checkpoint_session:
            LibraryProcessingCheckpointRepository(checkpoint_session).begin(
                tuple(path.absolute() for path in paths),
                selected_scope=selected_scope,
                stage=resume_stage,
                completed_units=resume_completed_units,
            )
        self.update_background_queue_status()
        self._library_processing_path_count = len(paths)
        self._library_processing_scope_label = (
            "selected Library files" if selected_scope else "Library files"
        )
        self._library_processing_started_at = time.monotonic()
        historical_per_file = self._window._historical_eta_seconds_per_item("library_process")
        self._library_processing_historical_seconds_per_unit = (
            None if historical_per_file is None else historical_per_file / 5
        )
        historical_deep = self._window._historical_eta_seconds_per_item("deep_research")
        self._library_processing_deep_seconds_per_item = max(
            60.0,
            historical_deep or 0.0,
            0.0 if historical_per_file is None else historical_per_file * 1.5,
        )
        self._library_processing_network_started_at = None
        self._library_processing_completed_units = resume_completed_units
        self._library_processing_total_units = len(paths) * 5
        self._library_processing_completed_elapsed = 0.0
        self._library_processing_current_stage = resume_stage
        self._library_processing_current_message = (
            "Audit → Fingerprint → Identify → Research → Deep Research when needed."
        )
        self._library_processing_current_message += " Artwork is retained for Review when needed."
        self._library_processing_current_path = None
        self._window._library_processing_active_paths.clear()
        self._library_processing_stage_started_at = self._library_processing_started_at
        self._library_processing_stage_completed = 0
        self._library_processing_stage_total = 0
        self._library_processing_stage_completed_elapsed = 0.0
        self._library_processing_stage_active = False
        self._window._library_processing_status_suspended = False
        self.job.begin(len(paths) * 5, done=resume_completed_units)
        self.job.thread = QThread(self._window)
        self.job.worker = LibraryProcessingWorker(
            service,
            paths,
            self.job.cancellation,
            resume_completed_units=resume_completed_units,
        )
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.progress.connect(self._on_library_processing_progress)
        self.job.worker.finished.connect(self._on_library_processing_finished)
        self.job.worker.failed.connect(self._on_library_processing_failed)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_library_processing_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._window._automatic_processing_after_scan = False
        self._window.progress_bar.setRange(0, len(paths) * 5)
        self._window.progress_bar.setValue(resume_completed_units)
        self._window.progress_bar.show()
        self._window._configure_cancel_action(fingerprinting=False, identifying=True)
        self._window.cancel_button.setText("Cancel Processing")
        self._window.cancel_button.setAccessibleName("Cancel automated Library processing")
        self._window.cancel_button.setEnabled(True)
        self.update_library_processing_elapsed()
        eta_detail = (
            "Estimated time remaining counts down from comparable completed operations in "
            "Activity, then recalibrates as this batch completes files. Slow "
            "networks and Deep Research can change it."
        )
        self._window.status_label.setToolTip(eta_detail)
        self._window.library_page.identification_activity_status.setToolTip(eta_detail)
        self._library_processing_eta_timer.start()
        self._library_processing_operation_id = self._window._record_workflow_activity(
            operation_kind="research",
            event_type="STARTED",
            source_path=(
                f"{self._library_processing_path_count} {self._library_processing_scope_label}"
            ),
            message=(
                "Automated processing started for the exact selected Inventory paths."
                if selected_scope
                else "Automated Library processing started."
            ),
        )
        self._window.library_actions_controller.update_library_actions()
        thread_lifetime.start_worker(self.job.thread, self.job.worker)

    @Slot(object)
    def _on_library_processing_progress(self, value: object) -> None:
        if not isinstance(value, LibraryProcessingProgress):
            return
        local_setup_units = self._library_processing_path_count * 2
        if (
            self._library_processing_network_started_at is None
            and self._library_processing_completed_units < local_setup_units <= value.completed
        ):
            self._library_processing_network_started_at = time.monotonic()
        if value.completed > self._library_processing_completed_units:
            eta_started_at = (
                self._library_processing_started_at
                if self._library_processing_historical_seconds_per_unit is not None
                else self._library_processing_network_started_at
                or self._library_processing_started_at
            )
            self._library_processing_completed_elapsed = max(0.0, time.monotonic() - eta_started_at)
        now = time.monotonic()
        if value.stage != self._library_processing_current_stage:
            self._library_processing_stage_started_at = now
            self._library_processing_stage_completed = 0
            self._library_processing_stage_total = value.stage_total or 0
            self._library_processing_stage_completed_elapsed = 0.0
            self._window._library_processing_active_paths.clear()
        if value.stage_completed is not None:
            if value.stage_completed > self._library_processing_stage_completed:
                self._library_processing_stage_completed_elapsed = max(
                    0.0, now - self._library_processing_stage_started_at
                )
            self._library_processing_stage_completed = value.stage_completed
        if value.stage_total is not None:
            self._library_processing_stage_total = value.stage_total
        self._window.progress_bar.setMaximum(value.total)
        self._window.progress_bar.setValue(value.completed)
        self.job.advance(value.completed, value.total)
        self._library_processing_completed_units = value.completed
        self._library_processing_total_units = value.total
        self._library_processing_current_stage = value.stage
        self._library_processing_current_message = value.message
        self._library_processing_current_path = value.path
        checkpoint_stride = max(1, (self._library_processing_path_count * 5) // 20)
        if (
            value.completed == value.total
            or value.completed - self._library_processing_checkpoint_last_saved >= checkpoint_stride
        ):
            with self._window._session_factory.begin() as checkpoint_session:
                LibraryProcessingCheckpointRepository(checkpoint_session).update(
                    stage=value.stage,
                    completed_units=value.completed,
                    total_units=value.total,
                )
            self._library_processing_checkpoint_last_saved = value.completed
        if value.path is not None:
            if value.active:
                self._window._library_processing_active_paths.add(value.path.absolute())
            else:
                self._window._library_processing_active_paths.discard(value.path.absolute())
            self._library_processing_stage_active = bool(
                self._window._library_processing_active_paths
            )
            stage = value.stage.casefold()
            if value.active:
                column, label = (
                    (3, "Auditing…")
                    if stage == "audit"
                    else (4, "Fingerprinting…")
                    if stage == "fingerprint"
                    else (6, "Deep Research…")
                    if stage == "deep research"
                    else (6, "Researching…")
                )
                self._window.inventory_model.set_live_stage(value.path, column=column, label=label)
            else:
                self._window._queue_live_list_refresh(
                    value.path,
                    review="research" in stage,
                    duplicates="fingerprint" in stage,
                    research="research" in stage,
                )
        self.update_library_processing_elapsed()

    @Slot()
    def update_library_processing_elapsed(self) -> None:
        """Refresh elapsed time and a calibrated ETA for automated Library processing."""

        if (
            self._library_processing_path_count < 1
            or self._window._library_processing_status_suspended
        ):
            return
        elapsed = max(0, round(time.monotonic() - self._library_processing_started_at))
        minutes, seconds = divmod(elapsed, 60)
        completed = self._library_processing_completed_units
        total = self._library_processing_total_units
        local_setup_units = self._library_processing_path_count * 2
        if (
            self._library_processing_current_stage.casefold() == "deep research"
            and self._library_processing_stage_total > 0
        ):
            eta = deep_stage_eta_label(
                started_at=self._library_processing_stage_started_at,
                completed=self._library_processing_stage_completed,
                total=self._library_processing_stage_total,
                historical_seconds_per_item=self._library_processing_deep_seconds_per_item,
                completed_elapsed_seconds=self._library_processing_stage_completed_elapsed,
                active=self._library_processing_stage_active,
            )
        elif (
            self._library_processing_historical_seconds_per_unit is None
            and (
                completed <= local_setup_units
                or self._library_processing_network_started_at is None
            )
            and completed < total
        ):
            eta = "ETA calculating"
        else:
            eta = batch_eta_label(
                started_at=(
                    self._library_processing_started_at
                    if self._library_processing_historical_seconds_per_unit is not None
                    else self._library_processing_network_started_at
                    or self._library_processing_started_at
                ),
                completed=(
                    completed
                    if self._library_processing_historical_seconds_per_unit is not None
                    else max(0, completed - local_setup_units)
                ),
                total=(
                    total
                    if self._library_processing_historical_seconds_per_unit is not None
                    else max(0, total - local_setup_units)
                ),
                historical_seconds_per_unit=(self._library_processing_historical_seconds_per_unit),
                completed_elapsed_seconds=self._library_processing_completed_elapsed,
            )
        filename = (
            ""
            if self._library_processing_current_path is None
            else f" · {self._library_processing_current_path.name}"
        )
        scope_kind = (
            "selected tracks"
            if self._library_processing_scope_label.startswith("selected")
            else "Library files"
        )
        scope = f"{self._library_processing_path_count:,} {scope_kind}"
        status = (
            f"{scope} · {self._library_processing_current_stage} · "
            f"{self._library_processing_current_message}{filename} · "
            f"{minutes}:{seconds:02d} elapsed · {eta}"
        )
        self._window.progress_bar.setFormat(f"%p% · {eta}")
        self._window.status_label.setText(status)
        self._window.library_workspace.set_identification_activity(status, active=True)

    @Slot(object)
    def _on_library_processing_finished(self, value: object) -> None:
        if not isinstance(value, LibraryProcessingResult):
            self._on_library_processing_failed("Automated processing returned an invalid result.")
            return
        self._library_processing_eta_timer.stop()
        self._window.progress_bar.setFormat("%p%")
        cancelled = value.cancelled and self.job.cancel_requested
        prefix = (
            "Automated processing cancelled"
            if cancelled
            else "Automated processing paused"
            if value.cancelled
            else "Processing complete"
        )
        if value.cancelled and not cancelled:
            # 0.8.61: Pause keeps the restart checkpoint for Continue.
            self._mark_library_processing_checkpoint_resumable()
        else:
            # Finished, or cancelled: the next run starts over.
            self._clear_library_processing_checkpoint()
        artwork_searches = "artwork search" if value.artwork_researched == 1 else "artwork searches"
        artwork_candidates = "candidate" if value.artwork_candidates == 1 else "candidates"
        message = (
            f"{prefix} · {value.audited:,} audited, {value.fingerprinted:,} fingerprinted, "
            f"{value.identified:,} identified, {value.deep_researched:,} deeply researched · "
            f"{value.artwork_researched:,} {artwork_searches} retained with "
            f"{value.artwork_candidates:,} {artwork_candidates}, "
            f"{value.review_candidates:,} ready for Review, {value.unresolved:,} unresolved, "
            f"{value.blocked_or_failed:,} blocked or failed"
        )
        if value.failed_tracks:
            # 0.7.29: tracks whose research raised; the batch went on without them.
            message += (
                f" ({value.failed_tracks:,} stopped on an unexpected error; each was released "
                "and is researched again next time)"
            )
        self._window.status_label.setText(message)
        self._window.status_label.setToolTip("")
        self._window.library_page.identification_activity_status.setToolTip("")
        resumable = self._window._resumable_library_processing_paths
        self._window.library_workspace.set_identification_activity(
            (
                f"{message} · Continue processes {len(resumable):,} "
                "checkpointed files and skips durable completed work."
                if resumable
                else message
            ),
            active=False,
            resumable=bool(self._window._resumable_library_processing_paths),
        )
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="CANCELLED" if value.cancelled else "COMPLETED",
            source_path=(
                f"{self._library_processing_path_count} {self._library_processing_scope_label}"
            ),
            message=message,
            operation_id=self._library_processing_operation_id,
        )
        self._library_processing_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.library_page.refresh_summary()
        self._window.job_surface_controller.refresh_job_drawer()
        if self._window.full_auto_controller.job.thread is None:
            self._window.progress_bar.hide()
        if not value.cancelled and value.review_candidates:
            self._window.navigation.setCurrentRow(Workspace.REVIEW)

    @Slot(str)
    def _on_library_processing_failed(self, message: str) -> None:
        self._library_processing_eta_timer.stop()
        self._window.progress_bar.setFormat("%p%")
        detail = safe_status_error(message)
        self._window.status_label.setText("Automated Library processing failed safely")
        self._window.status_label.setToolTip(detail)
        self._window.library_page.identification_activity_status.setToolTip(detail)
        self._mark_library_processing_checkpoint_resumable(failed=True)
        self._window.library_workspace.set_identification_activity(
            f"Processing failed; completed evidence remains saved. {detail} Continue goes on "
            "with the checkpointed scope and skips durable completed work.",
            active=False,
            resumable=bool(self._window._resumable_library_processing_paths),
        )
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="FAILED",
            source_path=(
                f"{self._library_processing_path_count} {self._library_processing_scope_label}"
            ),
            message=f"Automated processing failed: {detail}",
            operation_id=self._library_processing_operation_id,
        )
        self._library_processing_operation_id = None
        if self._window.full_auto_controller.job.thread is None:
            self._window.progress_bar.hide()
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.library_page.refresh_summary()

    def restore_library_processing_checkpoint(self) -> None:
        """Offer restart-safe continuation of an interrupted Process to approval scope."""

        with self._window._session_factory() as checkpoint_session:
            checkpoint = LibraryProcessingCheckpointRepository(checkpoint_session).load()
        if checkpoint is None:
            return
        self._window._resumable_library_processing_paths = checkpoint.paths
        self._window._resumable_library_processing_selected_scope = checkpoint.selected_scope
        self._window._resumable_library_processing_completed_units = checkpoint.completed_units
        self._window._resumable_library_processing_stage = checkpoint.stage
        self._window.library_workspace.set_identification_activity(
            f"Interrupted Process to approval checkpoint · {len(checkpoint.paths):,} files · "
            f"last saved at {checkpoint.stage} {checkpoint.completed_units:,} of "
            f"{checkpoint.total_units:,} units. Continue skips durable completed work.",
            active=False,
            resumable=True,
        )

    def _mark_library_processing_checkpoint_resumable(self, *, failed: bool = False) -> None:
        with self._window._session_factory.begin() as checkpoint_session:
            repository = LibraryProcessingCheckpointRepository(checkpoint_session)
            repository.update(
                stage=self._library_processing_current_stage,
                completed_units=self._library_processing_completed_units,
                total_units=self._library_processing_total_units,
            )
            repository.mark_resumable(failed=failed)
            checkpoint = repository.load()
        self._window._resumable_library_processing_paths = (
            () if checkpoint is None else checkpoint.paths
        )
        self._window._resumable_library_processing_selected_scope = bool(
            checkpoint is not None and checkpoint.selected_scope
        )
        self._window._resumable_library_processing_completed_units = (
            0 if checkpoint is None else checkpoint.completed_units
        )
        self._window._resumable_library_processing_stage = (
            "Preparing" if checkpoint is None else checkpoint.stage
        )

    def _clear_library_processing_checkpoint(self) -> None:
        with self._window._session_factory.begin() as checkpoint_session:
            LibraryProcessingCheckpointRepository(checkpoint_session).clear()
        self._window._resumable_library_processing_paths = ()
        self._window._resumable_library_processing_selected_scope = False
        self._window._resumable_library_processing_completed_units = 0
        self._window._resumable_library_processing_stage = "Preparing"

    @Slot()
    def _on_library_processing_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        self.job.release()
        self._library_processing_paths = frozenset()
        self._library_processing_path_count = 0
        self._library_processing_scope_label = "Library files"
        self._library_processing_started_at = 0.0
        self._library_processing_historical_seconds_per_unit = None
        self._library_processing_deep_seconds_per_item = 60.0
        self._library_processing_network_started_at = None
        self._library_processing_completed_units = 0
        self._library_processing_total_units = 0
        self._library_processing_completed_elapsed = 0.0
        self._library_processing_current_stage = "Preparing"
        self._library_processing_current_message = ""
        self._library_processing_current_path = None
        self._window._library_processing_active_paths.clear()
        self._library_processing_stage_started_at = 0.0
        self._library_processing_stage_completed = 0
        self._library_processing_stage_total = 0
        self._library_processing_stage_completed_elapsed = 0.0
        self._library_processing_stage_active = False
        self._window._library_processing_status_suspended = False
        self._library_processing_eta_timer.stop()
        self._window._identification_pause_requested = False
        self._window._close_after_scan = False
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(
            self._window.full_auto_controller.job.thread is not None
        )
        if self._window.full_auto_controller.job.thread is not None:
            self._window.cancel_button.setText("Cancel Full Auto Process")
            self._window.cancel_button.setAccessibleName("Cancel active Full Auto Process batch")
        if close_after_job:
            self._window.close()
        else:
            self._window.library_actions_controller.update_library_actions()
            QTimer.singleShot(0, self._start_next_queued_library_processing)

    @Slot()
    def _start_next_queued_library_processing(self) -> None:
        if self.job.thread is not None:
            return
        if not self._window._pending_library_processing_batches:
            self.update_background_queue_status()
            return
        paths = self._window._pending_library_processing_batches.pop(0)
        self._window.status_label.setText(f"Starting queued process to approval ({len(paths):,})")
        self.start_automatic_processing_from_inventory(paths, selected_scope=True)
        self.update_background_queue_status()

    def owned_background_batch_paths(self) -> frozenset[Path]:
        paths = set(self.owned_library_processing_paths())
        paths.update(self._window.full_auto_controller._full_auto_paths)
        return frozenset(paths)

    def owned_library_processing_paths(self) -> frozenset[Path]:
        paths = set(self._library_processing_paths)
        for batch in self._window._pending_library_processing_batches:
            paths.update(path.absolute() for path in batch)
        return frozenset(paths)

    def update_background_queue_status(self) -> None:
        active = int(bool(self._library_processing_paths)) + int(
            bool(self._window.full_auto_controller._full_auto_paths)
        )
        queued = len(self._window._pending_library_processing_batches)
        if active == 0 and queued == 0:
            self._window.library_page.background_queue_status.hide()
            self._window.library_page.background_queue_status.setText("No background tasks")
            return
        self._window.library_page.background_queue_status.setText(
            f"{active} Active · {queued} Queued"
        )
        self._window.library_page.background_queue_status.setToolTip(
            "Up to one read/research batch and one disjoint Full Auto write batch run in "
            "parallel. Queued read/research selections start automatically."
        )
        self._window.library_page.background_queue_status.show()
