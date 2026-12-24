"""Identification and Deep Research from the desktop, and the Research workspace's actions.

``IdentificationController`` runs the identification job for the selected tracks (or the ones a
caller passes): provider lookups, or Deep Research for the original album (``IdentificationWorker``
off the GUI thread), with per-file stages, progress and an elapsed/remaining estimate (its
once-a-second timer stops when the window closes), Pause after the current file, Continue from
the files not yet done, and Cancel. It opens Research for the selection or given paths,
refreshes the Research workspace's results and opens a result's proposal in Review.
Identification records proposals for Review; it never writes a media file. The job
(``WindowJob`` key ``identification``, 0.8.22, 0.8.61) has the shared Pause, Continue and Cancel:
Pause ends after the current file and keeps the files left for Continue; Cancel asks first, ends
there and forgets them, so the next research starts over (completed results stay saved). The
injected service factories stay on the window.

0.8.62: the files a Pause (or closing the window) left, and whether it was Deep Research, are
kept on disk (``ui/durable_job``) beside the window's own list of them
(``MainWindow._resumable_identification_paths``), so after a restart the research shows paused
at "N of M tracks done", Start asks "Continue from N of M" or "Start over", and Continue
researches exactly those tracks.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from PySide6.QtCore import QThread, QTimer, Slot

from beatneat.application.fingerprint_service import has_unavailable_fingerprint_anchor
from beatneat.application.marker_names import plain_summary
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.pipeline import FingerprintState
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.background_workers import IdentificationWorker, ScanCancellationToken
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.job_choices import (
    confirm_cancel,
    confirm_job_cancel,
    guard_start,
    paused_with_work,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.rule_names import display_evidence, plain_rule_text
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import ITEM_LOOP, JobController, JobState, WindowJob
from beatneat.ui.window_text import batch_eta_label, format_confidence, safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


class IdentificationController(JobController):
    """Runs identification and Deep Research jobs and the Research workspace's actions."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.22: the job on the job base, with the shared Pause, Continue and Cancel.
        self.job: WindowJob[IdentificationWorker] = WindowJob(
            "identification",
            closing_status="Cancelling identification before exit...",
            label="Researching",
            controls=ITEM_LOOP,
            on_stop=self._stop_after_current_file,
            on_continue=self._continue_remaining,
            continue_ready=lambda: bool(self._window._resumable_identification_paths),
            on_state=self._job_state_changed,
            on_discard=self._discard_remaining,
        )
        self._identification_paths: tuple[Path, ...] = ()
        self._identification_completed_paths: set[Path] = set()
        self._identification_workflow_operation_id: str | None = None
        self._identification_current_path: Path | None = None
        self._identification_current_index = 0
        self._identification_total = 0
        self._identification_current_stage = "Preparing provider lookup"
        self._identification_mode: Literal["identification", "deep_research"] = "identification"
        self._identification_started_at = 0.0
        self._identification_historical_seconds_per_item: float | None = None
        self._identification_completed_elapsed = 0.0
        self._identification_elapsed_timer = QTimer(self._window)
        self._identification_elapsed_timer.setInterval(1_000)
        self._identification_elapsed_timer.timeout.connect(self._update_identification_elapsed)
        self._results_runner = TaskRunner(self._window)
        self._results_runner.succeeded.connect(self._on_research_results)
        self._results_runner.failed.connect(self._on_research_results_failed)
        self._results_wanted = False
        self._scope_runner = TaskRunner(self._window)
        self._scope_runner.succeeded.connect(self._research_scope_ready)
        self._scope_runner.failed.connect(self._research_scope_failed)
        self._scope_runner.busy_changed.connect(self._refresh_research_scope_command)
        # 0.8.62: the tracks a Pause left, on disk. The window's own list stays what Continue
        # and the research panel read; the checkpoint mirrors it and brings it back after a
        # restart (``restore_paused``).
        self.durable = DurableJob(
            self.job, checkpoint_store(window), start_rest=lambda _saved: self._continue_remaining()
        )
        self.job.on_continue = self._continue_remaining
        self.job.continue_ready = lambda: bool(self._window._resumable_identification_paths)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def ask_before_starting(self) -> Literal["start", "continued", "not_now"]:
        """0.8.62 (round 2): every entry point that starts Identify or Deep Research (Review's
        recheck, the Assistant's offer, the Library and research pages) asks first when a
        research is paused: "Continue from N of M" (the paused one goes on), "Start over" (its
        progress is discarded; the caller starts fresh) or "Not now"."""

        if not paused_with_work(self.job):
            return "start"
        if guard_start(self._window, self.job):
            return "start"
        return "continued" if self.job.active() else "not_now"

    def restore_paused(self) -> None:
        """0.8.62, once the window is built: research an earlier session paused shows paused at
        its position, so Start asks Continue or Start over and the panel offers Continue."""

        saved = self.durable.restore()
        if saved is None:
            return
        self._window._resumable_identification_paths = saved.paths()
        self._identification_mode = (
            "deep_research" if saved.details.get("mode") == "deep_research" else "identification"
        )
        self.job.label = (
            "Deep research" if self._identification_mode == "deep_research" else "Researching"
        )
        self.job.unit = "tracks"
        if self._window._resumable_library_processing_paths:
            return  # the panel shows the paused processing first (Continue does it first)
        name = "Deep Research" if self._identification_mode == "deep_research" else "Research"
        self._window.library_workspace.set_identification_activity(
            f"{name} paused · {saved.done:,} of {saved.total:,} tracks done; completed results "
            "are saved. Continue researches the rest.",
            active=False,
            resumable=True,
        )

    def _keep_remaining(self) -> None:
        """Mirror the window's list of the tracks left on disk (empty: nothing to continue)."""

        self.durable.keep(
            self._window._resumable_identification_paths,
            details={"mode": self._identification_mode},
        )

    def _stop_after_current_file(self) -> None:
        """Pause (or Cancel): end after the current file; completed results stay saved."""

        if self.job.cancellation is not None:
            self.job.cancellation.request_stop_after_current()
        self._window._identification_pause_requested = False
        self._window.library_workspace.set_identification_activity(
            "Cancelling after the current file; completed results will remain saved."
            if self.job.cancel_requested
            else "Pausing after the current file; completed results will remain saved and "
            "Continue does the rest.",
            active=True,
        )
        self._window.library_page.pause_identification_button.setEnabled(False)
        self._window.library_page.cancel_identification_button.setEnabled(False)

    def _discard_remaining(self) -> None:
        """0.8.61: Cancel forgets the files a Pause left, so the next research starts over."""

        had = bool(self._window._resumable_identification_paths)
        self._window._resumable_identification_paths = ()
        self.durable.finished()
        if had and not self.job.active():
            self._window.library_workspace.set_identification_activity(
                "Research cancelled; completed results stay saved.", active=False
            )

    def _continue_remaining(self) -> bool:
        if (
            not self._window._resumable_identification_paths
            or self._window._reject_start_while_busy()
        ):
            return False
        self._resume_identification_paths()
        return self.job.active()

    def _job_state_changed(self, state: JobState) -> None:
        """Pause or Continue from the shared controls: the Library's research panel follows."""

        if state == "paused":
            self._window._identification_pause_requested = True
            self._window.library_workspace.set_identification_activity(
                "Pause requested; the active file or provider request will finish first.",
                active=True,
                paused=True,
            )
        elif state == "running":
            self._window._identification_pause_requested = False
            self._window.library_workspace.set_identification_activity(
                "Processing continuing from the next safe file boundary...",
                active=True,
            )
        self._window.research_workspace.refresh_job()

    @Slot()
    def shutdown(self) -> None:
        """The window is closing: the job's once-a-second elapsed timer stops."""

        self._identification_elapsed_timer.stop()
        self._results_runner.discard()
        self._scope_runner.discard()

    def _research_scope_blocker(self) -> str:
        return waits_for("reading the selected tracks") if self._scope_runner.busy else ""

    @Slot(bool)
    def _refresh_research_scope_command(self, _busy: bool) -> None:
        workspace = self._window.research_workspace
        workspace.refresh_job()
        set_action_blocker(
            workspace.research_button,
            self._research_scope_blocker(),
            enabled=workspace.research_button.isEnabled(),
        )

    def start_research_workspace(self) -> None:
        """Run the normal durable identification pipeline from the Research workspace (0.8.61:
        a paused research asks first: Continue from where it paused, or Start over)."""

        if (
            report_blocker(
                self._research_scope_blocker(), self._window.research_workspace.set_status
            )
            or self._window._reject_start_while_busy()
        ):
            return
        if not guard_start(self._window, self.job):
            return
        actions = self._window.library_actions_controller
        selected = actions.selected_inventory_paths()
        paths = self._window._research_paths or selected
        self._window._research_paths = paths
        if not paths:
            self._window.research_workspace.set_status(
                "No Library tracks are selected. Choose fingerprinted tracks in Library, keep "
                "them selected, then return here to research them."
            )
            self._window.navigation.setCurrentRow(Workspace.LIBRARY)
            return
        if paths == selected:
            self._research_scope_ready(
                "research_scope", (paths, actions.inventory_selection_fingerprinted())
            )
            return
        factory = self._window._session_factory

        def check(_report: object) -> tuple[tuple[Path, ...], bool]:
            with factory() as session:
                inventory = InventoryRepository(session)
                for path in paths:
                    record = inventory.get_by_path(path)
                    if record is None or record.fingerprint_state is not FingerprintState.READY:
                        return paths, False
            return paths, True

        self._scope_runner.start("research_scope", check)

    @Slot(str, object)
    def _research_scope_ready(self, _phase: str, result: tuple[tuple[Path, ...], bool]) -> None:
        paths, fingerprinted = result
        if paths != self._window._research_paths or self._window._reject_start_while_busy():
            return
        if not fingerprinted:
            self._research_scope_failed(
                "", "Fingerprint every selected file before identification."
            )
            return
        if not self._window._provider_settings_ready():
            self._research_scope_failed("", "Configure online providers before identification.")
            return
        self._window.research_workspace.set_status(
            f"Researching {len(paths)} selected track(s). Provider requests "
            "and results will be recorded in Activity."
        )
        self._window._resumable_identification_paths = ()
        self.start_identification_paths(paths, self._window._user_settings, from_research_page=True)

    @Slot(str, str)
    def _research_scope_failed(self, phase: str, message: str) -> None:
        text = "Could not check the selected tracks' fingerprints." if phase else message
        self._window.status_label.setText(text)
        self._window.research_workspace.set_status(text)

    @Slot()
    def start_deep_research_workspace(self) -> None:
        """Resolve selected unresolved tracks from text cues, duration, and chronology."""

        self._scope_runner.discard()
        if self._window._reject_start_while_busy():
            return
        # 0.8.62: a paused research asks first: Continue from where it paused, or Start over.
        if not guard_start(self._window, self.job):
            return
        if not self._window._research_paths:
            self._window._research_paths = (
                self._window.library_actions_controller.selected_inventory_paths()
            )
        if not self._window._research_paths:
            self._window.research_workspace.set_status(
                "No Library tracks are selected. Choose unresolved fingerprinted tracks first."
            )
            self._window.navigation.setCurrentRow(Workspace.LIBRARY)
            return
        records_by_path = {
            self._window.inventory_model.record_at(
                row
            ).path: self._window.inventory_model.record_at(row)
            for row in range(self._window.inventory_model.rowCount())
        }
        records = [
            records_by_path[path]
            for path in self._window._research_paths
            if path in records_by_path
        ]
        if len(records) != len(self._window._research_paths) or any(
            record.fingerprint_state is not FingerprintState.READY
            and not has_unavailable_fingerprint_anchor(record)
            for record in records
        ):
            self._window.research_workspace.set_status(
                "Deep Research requires a current fingerprint for every selected track so "
                "duration evidence can be checked."
            )
            return
        if not self._window._deep_research_settings_ready():
            self._window.research_workspace.set_status(
                "Enable Online lookup and MusicBrainz in Provider Settings before Deep Research."
            )
            return
        count = len(self._window._research_paths)
        self._window.research_workspace.set_status(
            f"Deep Research is resolving {count} track(s) from filenames, "
            "current tags, known versions, duration, and release chronology."
        )
        self._window._resumable_identification_paths = ()
        self.start_identification_paths(
            self._window._research_paths,
            self._window._user_settings,
            mode="deep_research",
            from_research_page=True,
        )

    @Slot()
    def open_research_selected(self) -> None:
        selected = self._window.library_actions_controller.selected_inventory_paths()
        if not selected:
            return
        self.open_research_for_paths(selected)

    def open_research_for_paths(self, paths: tuple[Path, ...]) -> None:
        """The research flow for exact tracks (the Library selection, an album's tracks)."""

        if not paths:
            return
        self._window._research_paths = tuple(paths)
        self._window.research_workspace.set_pending_tracks(self._window._research_paths)
        count = len(self._window._research_paths)
        self._window.research_workspace.set_status(
            f"Preparing detailed research for {count} selected track(s)."
        )
        self._window.tools_wiring.show_research_page(self._research_origin())
        QTimer.singleShot(0, self.start_research_workspace)

    @Slot()
    def open_deep_research_selected(self) -> None:
        selected = self._window.library_actions_controller.selected_inventory_paths()
        if not selected:
            return
        self.open_deep_research_for_paths(selected)

    def open_deep_research_for_paths(self, paths: tuple[Path, ...]) -> None:
        """Deep Research for exact tracks (at most 256)."""

        if not paths:
            return
        self._window._research_paths = tuple(paths[:256])
        self._window.research_workspace.set_pending_tracks(self._window._research_paths)
        self._window.research_workspace.set_status(
            f"Preparing Deep Research for {len(self._window._research_paths)} selected track(s)."
        )
        self._window.tools_wiring.show_research_page(self._research_origin())
        QTimer.singleShot(0, self.start_deep_research_workspace)

    def _research_origin(self) -> Workspace:
        if self._window.workspace_stack.currentIndex() == Workspace.REVIEW:
            return Workspace.REVIEW
        return Workspace.LIBRARY

    def _waiting_research_paths(self) -> frozenset[Path]:
        """0.9.8: the tracks research has not reached yet (running or paused): they read
        Pending, not Unresolved, until it does."""

        waiting = set(self._window._resumable_identification_paths)
        if self.job.active():
            waiting.update(set(self._identification_paths) - self._identification_completed_paths)
        return frozenset(waiting)

    def refresh_research_results(self) -> None:
        paths = self._window._research_paths
        factory = self._window._session_factory
        waiting = self._waiting_research_paths()
        pending = (
            words.RESEARCH_PENDING(),
            words.TOOLS_RESEARCH_WAITING(),
            words.TOOLS_RESEARCH_WAITING_DETAIL(),
        )
        if not self._window._defer_startup_work:
            self._window.research_workspace.set_results(
                self._read_results(factory, paths, waiting, pending)
            )
            return
        if not paths:
            return
        if self._results_runner.busy:
            self._results_wanted = True
            return
        self._results_runner.start(
            "research_results",
            lambda _report: (paths, self._read_results(factory, paths, waiting, pending)),
        )

    @Slot(str, object)
    def _on_research_results(
        self, _phase: str, result: tuple[tuple[Path, ...], tuple[tuple[str, ...], ...]]
    ) -> None:
        if self._results_wanted:
            self._results_wanted = False
            self.refresh_research_results()
        elif result[0] == self._window._research_paths:
            self._window.research_workspace.set_results(result[1])

    @Slot(str, str)
    def _on_research_results_failed(self, _phase: str, _message: str) -> None:
        if self._results_wanted:
            self._results_wanted = False
            self.refresh_research_results()
        else:
            self._window.research_workspace.set_status(
                "Could not read saved research results. Reopen Research to refresh them."
            )

    @staticmethod
    def _read_results(
        factory: SessionFactory,
        paths: tuple[Path, ...],
        waiting: frozenset[Path] = frozenset(),
        pending: tuple[str, str, str] = ("Research pending", "Pending", ""),
    ) -> tuple[tuple[str, ...], ...]:
        rows: list[tuple[str, ...]] = []
        with factory() as session:
            repository = IdentificationReviewRepository(session)
            for path in paths:
                try:
                    candidates = repository.list_current_candidates(path, limit=256)
                except ValueError as exc:
                    rows.append(
                        (
                            str(path),
                            "Unresolved",
                            "—",
                            "—",
                            "—",
                            "—",
                            "No cover art identified",
                            "No current proposal",
                            "Not checked",
                            safe_status_error(str(exc)),
                        )
                    )
                    continue
                if not candidates and path in waiting:
                    status, waits, detail = pending
                    rows.append(
                        (str(path), status, "—", "—", "—", "—", waits, detail, waits, detail)
                    )
                    continue
                if not candidates:
                    rows.append(
                        (
                            str(path),
                            "Unresolved",
                            "—",
                            "—",
                            "—",
                            "—",
                            "No cover art identified",
                            "No accepted provider proposal",
                            "No reliable match",
                            "Research completed without enough sourced evidence for a proposal.",
                        )
                    )
                    continue
                candidate = candidates[0]
                dossier = repository.get_dossier(candidate.id)
                evidence = () if dossier is None else dossier.evidence
                # Rules are named by their setting label, never their internal code.
                evidence_summary = "; ".join(
                    plain_rule_text(item.summary) for item in evidence[:3]
                ) or (plain_summary(candidate.query_summary) or "")
                duration_evidence = next(
                    (item for item in evidence if item.kind == "duration_integrity"), None
                )
                duration_summary = (
                    "Not available"
                    if duration_evidence is None
                    else "Consistent"
                    if duration_evidence.supports
                    else "Check mismatch"
                )
                evidence_detail = "\n".join(
                    (
                        f"Proposal rank {candidate.rank} from {candidate.provider}",
                        f"Recording: {candidate.artist} — {candidate.title}",
                        f"Original album: {candidate.album or 'Unknown'}",
                        "Release date: "
                        f"{candidate.original_release_date or candidate.release_date or 'Unknown'}",
                        f"Cover-art release: {candidate.provider_release_id or 'Not identified'}",
                        "",
                        *(
                            f"• {item.source}: {plain_rule_text(item.summary)}"
                            for item in map(display_evidence, evidence)
                        ),
                    )
                )
                artwork = (
                    "Release-linked · open proposal to load ranked artwork"
                    if candidate.provider_release_id
                    else "No edition-specific cover art identified"
                )
                rows.append(
                    (
                        str(path),
                        candidate.title,
                        candidate.artist,
                        candidate.album or "Unknown album",
                        candidate.original_release_date or candidate.release_date or "Unknown",
                        format_confidence(candidate.confidence_score),
                        artwork,
                        evidence_summary,
                        duration_summary,
                        evidence_detail,
                    )
                )
        return tuple(rows)

    @Slot(str)
    def open_research_proposal(self, path_text: str) -> None:
        self._window.navigation.setCurrentRow(Workspace.REVIEW)
        if (
            self._window.review_queue_controller.select_review_path(Path(path_text))
            and self._window.review_page.lookup_cover_art_button.isEnabled()
        ):
            QTimer.singleShot(
                0, self._window.artwork_lookup_controller.lookup_selected_cover_art_metadata
            )

    @Slot()
    def start_identification_selected(self) -> None:
        """Capture selected ready fingerprints and identify them outside the GUI thread (0.8.62:
        a paused research asks first: Continue from where it paused, or Start over)."""
        if self._window._reject_start_while_busy():
            return
        if not guard_start(self._window, self.job):
            return
        # 0.8.34: every row of the filter while Select all holds them (counted, not walked).
        actions = self._window.library_actions_controller
        paths = actions.selected_inventory_paths()
        if not paths:
            self._window.status_label.setText("Select at least one inventory row to identify")
            return
        if not actions.inventory_selection_fingerprinted():
            self._window.status_label.setText(
                "Fingerprint every selected file before identification"
            )
            return
        if not self._window._provider_settings_ready():
            self._window.status_label.setText("Configure online providers before identification")
            self._window.status_label.setToolTip(
                "Enable online lookup, AcoustID, MusicBrainz, and a keyring credential reference."
            )
            return
        self._window._resumable_identification_paths = ()
        self.start_identification_paths(paths, self._window._user_settings)

    def start_identification_paths(
        self,
        paths: tuple[Path, ...],
        settings_snapshot: UserSettings,
        *,
        mode: Literal["identification", "deep_research"] = "identification",
        carried: bool = False,
        from_research_page: bool = False,
    ) -> None:
        """Start one bounded identification activity over an immutable path snapshot
        (``carried``: Continue after a Pause, so progress goes on over the whole scope)."""

        if not paths:
            return
        operation = "library.deep_research" if mode == "deep_research" else "library.identify"

        def again() -> None:
            self.start_identification_paths(
                paths, settings_snapshot, mode=mode, from_research_page=from_research_page
            )

        if self._window.track_menu_controller.run_selected_on_server(
            operation, paths, action="research the selected tracks", retry=again
        ):
            if from_research_page and self._window.writer_lease_controller.tool_server_connected():
                # 0.9.8: the page said it researched here and never that the server took it.
                self._window.research_workspace.set_status(words.TOOLS_RESEARCH_ON_SERVER())
            return
        if not carried:
            self.job.bar = (
                self._window.research_workspace.job_controls if from_research_page else None
            )
        self._identification_mode = mode
        activity_name = "Deep Research" if mode == "deep_research" else "Identification"
        self._identification_paths = paths
        self._identification_completed_paths = set()
        self._identification_workflow_operation_id = uuid4().hex
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="STARTED",
            source_path=self._identification_activity_scope(),
            message=f"{activity_name} started for {len(paths)} selected Library file(s).",
            operation_id=self._identification_workflow_operation_id,
        )
        self._window._identification_pause_requested = False
        self._identification_current_path = None
        self._identification_current_index = 0
        self._identification_total = len(paths)
        self._identification_started_at = time.monotonic()
        self._identification_completed_elapsed = 0.0
        self._identification_historical_seconds_per_item = (
            self._window._historical_eta_seconds_per_item(
                "deep_research" if mode == "deep_research" else "identify"
            )
        )
        self.job.cancellation = ScanCancellationToken()
        self.job.label = "Deep research" if mode == "deep_research" else "Researching"
        self.job.unit = "tracks"
        self.job.begin(len(paths), carried=carried)
        self.job.thread = QThread(self._window)
        self.job.worker = IdentificationWorker(
            lambda: (
                self._window._deep_research_service_factory(settings_snapshot)
                if mode == "deep_research"
                else self._window._identification_service_factory(settings_snapshot)
            ),
            paths,
            self.job.cancellation,
            maximum_parallel_tracks=3,
        )
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.file_started.connect(self._on_identification_file_started)
        self.job.worker.stage.connect(self._on_identification_stage)
        self.job.worker.progress.connect(self._on_identification_progress)
        self.job.worker.finished.connect(self._on_identification_finished)
        self.job.worker.failed.connect(self._on_identification_failed)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.failed.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.worker.failed.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_identification_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._window.library_page.fingerprint_button.setEnabled(False)
        self._window.library_page.identify_button.setEnabled(False)
        self._window.library_page.scan_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False, identifying=True)
        self._window.cancel_button.setEnabled(True)
        self._window.progress_bar.setRange(0, len(paths))
        self._window.progress_bar.setValue(0)
        self._window.progress_bar.show()
        initial_eta = batch_eta_label(
            started_at=self._identification_started_at,
            completed=0,
            total=len(paths),
            historical_seconds_per_unit=self._identification_historical_seconds_per_item,
        )
        self._window.status_label.setText(
            f"{activity_name} 0 of {len(paths)} selected files · {initial_eta}"
        )
        self._window.library_workspace.set_identification_activity(
            f"Preparing {len(paths)} selected file(s) for provider research...",
            active=True,
        )
        self._identification_elapsed_timer.start()
        thread_lifetime.start_worker(self.job.thread, self.job.worker)
        self._window.research_workspace.refresh_job()

    @Slot(int, int, str)
    def _on_identification_file_started(self, index: int, total: int, path_text: str) -> None:
        self._identification_current_index = index
        self._identification_total = total
        self._identification_current_path = Path(path_text)
        self._window._identification_active_paths.add(self._identification_current_path.absolute())
        self._identification_current_stage = "Preparing provider lookup"
        self._window.inventory_model.set_live_stage(
            self._identification_current_path, column=6, label="Identifying…"
        )
        self._update_identification_elapsed()

    @Slot(int, int, str, str)
    def _on_identification_stage(self, index: int, total: int, path_text: str, stage: str) -> None:
        self._identification_current_index = index
        self._identification_total = total
        self._identification_current_path = Path(path_text)
        self._identification_current_stage = " ".join(stage.split())[:180]
        label = "Deep Research…" if self._identification_mode == "deep_research" else "Researching…"
        self._window.inventory_model.set_live_stage(
            self._identification_current_path, column=6, label=label
        )
        if self._window._review_research_purpose is not None:
            self._window.review_page.review_action_status.setText(
                f"Album recheck {index} of {total} · {self._identification_current_stage}"
            )
        self._update_identification_elapsed()

    @Slot(int, int, str)
    def _on_identification_progress(self, completed: int, total: int, path_text: str) -> None:
        self._window.progress_bar.setValue(completed)
        self.job.advance(completed, total)
        path = Path(path_text)
        self._window._identification_active_paths.discard(path.absolute())
        self._identification_completed_paths.add(path)
        self._identification_completed_elapsed = max(
            0.0, time.monotonic() - self._identification_started_at
        )
        self._window._queue_live_list_refresh(path, review=True, research=True)
        eta = batch_eta_label(
            started_at=self._identification_started_at,
            completed=completed,
            total=total,
            historical_seconds_per_unit=self._identification_historical_seconds_per_item,
            completed_elapsed_seconds=self._identification_completed_elapsed,
        )
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identifying"
        )
        self._window.status_label.setText(
            f"{activity_name} {completed} of {total} · {Path(path_text).name} · {eta}"
        )
        if self._window._review_research_purpose is not None:
            self._window.review_page.review_action_status.setText(
                f"Album recheck {completed} of {total} complete · {eta}"
            )

    @Slot(int, int, int, int, int, str)
    def _on_identification_finished(
        self,
        review_candidates: int,
        current_matches: int,
        unresolved: int,
        blocked: int,
        failed: int,
        termination: str,
    ) -> None:
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identification"
        )
        cancelled = self.job.cancel_requested
        prefix = {
            "cancelled": f"{activity_name} cancelled" if cancelled else f"{activity_name} paused",
            "stopped": f"{activity_name} cancelled" if cancelled else f"{activity_name} paused",
        }.get(termination, f"{activity_name} complete")
        message = (
            f"{prefix}: {review_candidates} review candidate(s), "
            f"{current_matches} already current, {unresolved} unresolved, "
            f"{blocked} blocked, {failed} failed"
        )
        review_research_completed = self._window._review_research_purpose is not None
        self._window._review_research_purpose = None
        self._window.status_label.setText(message)
        self._window.status_label.setToolTip("")
        self._window.research_workspace.set_status(message)
        self._identification_elapsed_timer.stop()
        # 0.8.61: a Cancel leaves nothing to continue; a Pause keeps the files left.
        self._window._resumable_identification_paths = (
            ()
            if cancelled
            else tuple(
                path
                for path in self._identification_paths
                if path not in self._identification_completed_paths
            )
        )
        # 0.8.62: on disk too, so a Pause (or closing the window) survives a restart.
        self._keep_remaining()
        event_type: Literal["COMPLETED", "CANCELLED"] = (
            "COMPLETED" if termination == "completed" else "CANCELLED"
        )
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type=event_type,
            source_path=self._identification_activity_scope(),
            message=message,
            operation_id=self._identification_workflow_operation_id,
        )
        self._identification_workflow_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self.refresh_research_results()
        if review_research_completed:
            self._window.review_page.review_action_status.setText(
                f"{message} · Review the refreshed proposal before approval."
            )
            self._window.review_page.review_action_status.setToolTip("")
        self._window.progress_bar.hide()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)
        remaining = len(self._window._resumable_identification_paths)
        self._window.library_workspace.set_identification_activity(
            (
                f"{remaining} file(s) remain; completed results are saved."
                if self._window._resumable_identification_paths
                else message
            ),
            active=False,
            resumable=bool(self._window._resumable_identification_paths),
        )

    @Slot(str)
    def _on_identification_failed(self, message: str) -> None:
        detail = safe_status_error(message)
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identification"
        )
        review_research_failed = self._window._review_research_purpose is not None
        self._window._review_research_purpose = None
        self._window.status_label.setText(f"{activity_name} job failed")
        self._window.status_label.setToolTip(detail)
        self._window.research_workspace.set_status(f"Research failed: {detail}")
        self._identification_elapsed_timer.stop()
        self._window._resumable_identification_paths = tuple(
            path
            for path in self._identification_paths
            if path not in self._identification_completed_paths
        )
        self._keep_remaining()
        self._window._record_workflow_activity(
            operation_kind="research",
            event_type="FAILED",
            source_path=self._identification_activity_scope(),
            message=f"{activity_name} failed after preserving completed results: {detail}",
            operation_id=self._identification_workflow_operation_id,
        )
        self._identification_workflow_operation_id = None
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self.refresh_research_results()
        if review_research_failed:
            self._window.review_page.review_action_status.setText(
                "Album recheck failed · current tags remain unchanged; use the error details "
                "below, then retry."
            )
            self._window.review_page.review_action_status.setToolTip(detail)
        self._window.progress_bar.hide()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)
        self._window.library_workspace.set_identification_activity(
            f"{activity_name} failed; "
            f"{len(self._window._resumable_identification_paths)} file(s) may resume.",
            active=False,
            resumable=bool(self._window._resumable_identification_paths),
        )

    def _identification_activity_scope(self) -> str:
        if len(self._identification_paths) == 1:
            return str(self._identification_paths[0])
        return f"{len(self._identification_paths)} selected Library files"

    def _panel_job(self) -> WindowJob[Any] | None:
        """The job the Library's research panel controls: library processing, else this one."""

        processing = self._window.library_processing_controller.job
        if processing.active() or processing.cancellation is not None:
            return processing
        return self.job if self.job.active() or self.job.cancellation is not None else None

    def _cancel_target(self) -> WindowJob[Any] | None:
        """The job the panel's Cancel ends: a running one, else one paused with its work."""

        job = self._panel_job()
        if job is not None:
            return job
        processing = self._window.library_processing_controller.job
        for candidate in (processing, self.job):
            if candidate.can_cancel():
                return candidate
        if self._window._resumable_library_processing_paths:
            return processing
        return self.job if self._window._resumable_identification_paths else None

    @Slot()
    def toggle_identification_pause(self) -> None:
        """The panel's Pause, or Continue while paused (the shared job controls)."""

        job = self._panel_job()
        if job is None:
            return
        if job.state in {"paused", "pausing"}:
            job.continue_()
        else:
            job.pause()

    @Slot()
    def stop_identification_after_current(self) -> None:
        """0.8.61: Stop is Pause: end after the current file; what is done stays saved and
        Continue does the rest."""

        job = self._panel_job()
        if job is not None and not job.pause():
            job.stop()

    @Slot()
    def cancel_identification(self) -> None:
        """The panel's Cancel (0.8.61): ask first, then end after the current file and forget
        the files left (a paused research at once); completed results stay saved."""

        job = self._cancel_target()
        if job is None:
            return
        if job.can_cancel():
            if confirm_job_cancel(self._window, job):
                job.cancel()
            return
        # Paused before this window's job knew of it (a checkpoint restored at start-up).
        processing = self._window.library_processing_controller
        name = "Processing the library" if job is processing.job else "Research"
        if confirm_cancel(self._window, name, paused=True):
            if job is processing.job:
                processing.discard_checkpoint()
            else:
                self._discard_remaining()

    @Slot()
    def resume_identification(self) -> None:
        if self._window._reject_start_while_busy():
            return
        if self._window._resumable_library_processing_paths:
            paths = self._window._resumable_library_processing_paths
            selected_scope = self._window._resumable_library_processing_selected_scope
            completed_units = self._window._resumable_library_processing_completed_units
            stage = self._window._resumable_library_processing_stage
            self._window._resumable_library_processing_paths = ()
            self._window._resumable_library_processing_selected_scope = False
            self._window._resumable_library_processing_completed_units = 0
            self._window._resumable_library_processing_stage = "Preparing"
            self._window.library_processing_controller.start_automatic_processing_from_inventory(
                paths,
                selected_scope=selected_scope,
                resume_completed_units=completed_units,
                resume_stage=stage,
            )
            return
        self._resume_identification_paths()

    def _resume_identification_paths(self) -> None:
        if not self._window._resumable_identification_paths:
            return
        settings_ready = (
            self._window._deep_research_settings_ready()
            if self._identification_mode == "deep_research"
            else self._window._provider_settings_ready()
        )
        if not settings_ready:
            self._window.status_label.setText("Configure online providers before resuming research")
            return
        paths = self._window._resumable_identification_paths
        self._window._resumable_identification_paths = ()
        if self._identification_mode == "deep_research":
            self.start_identification_paths(
                paths, self._window._user_settings, mode="deep_research", carried=True
            )
        else:
            self.start_identification_paths(paths, self._window._user_settings, carried=True)

    @Slot()
    def _update_identification_elapsed(self) -> None:
        if self._window.research_workspace.isVisible():
            self._window.research_workspace.refresh_job()
        if self.job.thread is None or self._identification_current_path is None:
            return
        elapsed = max(0, round(time.monotonic() - self._identification_started_at))
        minutes, seconds = divmod(elapsed, 60)
        eta = batch_eta_label(
            started_at=self._identification_started_at,
            completed=len(self._identification_completed_paths),
            total=self._identification_total,
            historical_seconds_per_unit=self._identification_historical_seconds_per_item,
            completed_elapsed_seconds=self._identification_completed_elapsed,
        )
        activity_name = (
            "Deep Research" if self._identification_mode == "deep_research" else "Identifying"
        )
        status = (
            f"{activity_name} {self._identification_current_index} of "
            f"{self._identification_total}: "
            f"{self._identification_current_path.name} - {self._identification_current_stage} "
            f"({minutes}:{seconds:02d} elapsed · {eta})"
        )
        self._window.status_label.setText(status)
        self._window.library_workspace.set_identification_activity(
            status,
            active=True,
            paused=self._window._identification_pause_requested,
        )

    @Slot()
    def _on_identification_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        assistant_paths, self._window.assistant_hooks._assistant_research_paths = (
            self._window.assistant_hooks._assistant_research_paths,
            (),
        )
        self.job.release()
        self._window.research_workspace.refresh_job()
        self._window._identification_pause_requested = False
        self._identification_current_path = None
        self._window._identification_active_paths.clear()
        self._identification_historical_seconds_per_item = None
        self._identification_completed_elapsed = 0.0
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
        else:
            self._window.library_actions_controller.update_library_actions()
            self._window.review_selection_controller.update_review_decision_actions()
            if assistant_paths:
                self._window.assistant.research_finished(assistant_paths)
