"""Duplicates' builder and its fingerprint look-alikes view (Duplicates > More).

``LookAlikesController`` builds the Duplicates workspace: ``DuplicatesWorkspace`` with the 0.8.10
``DuplicatesController`` (the groups of copies, their comparison and Remove N copies…, which stay
on the window as ``window.duplicates_workspace`` and ``window.duplicates_controller``), and runs
the earlier fingerprint view of acoustic look-alikes (``LookAlikesView``):

* reading the fingerprint groups (``DuplicateAnalysisService``) while the view is open (0.8.33:
  off the GUI thread in the desktop application, in tests and embedders on it; a read asked
  for while one runs follows it and the running read's groups are dropped), and the selected
  group's members with why a copy is kept;
* **Check the bytes match** (``ExactDuplicateWorker``, off the GUI thread, cancellable);
* **Auto Deduplicate** of the selected or all groups after a structured confirmation, and the
  move of one copy to the Recycle Bin or managed recovery, with **Undo** of the last removal
  (``FilePreflightWorker`` jobs; removed files are never deleted);
* Play and Stop of a member through the window's player.

Its three jobs are on the job base (0.8.22, 0.8.61): ``exact_job`` (key ``exact_duplicate``:
one group's bytes, Cancel only), ``recycle_job`` (``duplicate_recycle``: one copy, it finishes in
one piece) and ``dedupe_job`` (``auto_deduplicate``: Pause between groups, each group's removals
complete or not started, Continue removes the groups a Pause left from the confirmed plan, and
Cancel forgets them; the removals made stay, with Restore). ``closeEvent`` waits for them and
``_release_background_threads`` releases them. 0.8.62: the confirmed groups a Pause left are
kept on disk (``ui/durable_job``), so Auto Deduplicate stays paused after a restart; Continue
shows them in the removal preview again and moves nothing until they are confirmed again.
``recycle_job`` stays one step: moving one 10 MB copy to verified managed recovery took 0.8 to
1.8 s (copy, SHA-256 check, removal) and can't be split.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from PySide6.QtCore import QPersistentModelIndex, Qt, QThread, Slot
from PySide6.QtGui import QStandardItem
from PySide6.QtWidgets import QMessageBox, QWidget

from beatneat.application.audio_quality import quality_settings
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleReceipt,
    DuplicateRecycleService,
    RemovalDestination,
    RemovalJournal,
    removal_destination,
)
from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    DuplicateCandidateGroup,
    DuplicateCandidateMember,
    fingerprint_keeper,
    unproven_keeper,
)
from beatneat.application.exact_duplicate_service import (
    ExactDuplicateAnalysis,
    ExactDuplicateAnalysisService,
)
from beatneat.application.job_checkpoints import JobCheckpoint
from beatneat.application.recovery_reservation import BatchReservation
from beatneat.config import UserSettings
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEventStore,
    DuplicateRecoveryEventType,
    DuplicateRecoveryKind,
)
from beatneat.domain.audio_quality import QualitySettings
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.action_availability import waits_for
from beatneat.ui.background_workers import (
    ExactDuplicateWorker,
    FilePreflightWorker,
    ScanCancellationToken,
)
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.home_workspace import plural
from beatneat.ui.job_choices import guard_start
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.removal_wording import duplicate_safety_text, uses_recycle_bin
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_wiring import job_seconds
from beatneat.ui.table_widgets import first_selected_row, selected_row_count
from beatneat.ui.tool_run import STEP_APPLY, STEP_AUDIT, STEP_REVIEW, STEP_UNDO
from beatneat.ui.tool_run_labels import back_to
from beatneat.ui.window_jobs import (
    NOTE_ONE_ITEM,
    JobController,
    JobControls,
    WindowJob,
)
from beatneat.ui.window_text import (
    format_bytes,
    format_confidence,
    format_duration,
    format_duration_mentions,
    safe_status_error,
)
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import confirm_write

if TYPE_CHECKING:
    from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
    from beatneat.ui.duplicates_workspace import DuplicatesWorkspace
    from beatneat.ui.main_window import MainWindow


_DUPLICATE_MEMBER_KEEP_COLUMN = 12


_DUPLICATE_MEMBER_VERIFICATION_COLUMN = 14


@dataclass(frozen=True, slots=True)
class AutoDeduplicateGroupPlan:
    fingerprint_digest: str
    keep_path: Path
    keep_score: int
    remove_paths: tuple[Path, ...]
    tied_choice: bool


def _plan_document(plan: AutoDeduplicateGroupPlan) -> dict[str, Any]:
    """0.8.62: one confirmed group as its paused checkpoint keeps it."""

    return {
        "digest": plan.fingerprint_digest,
        "keep": str(plan.keep_path),
        "score": plan.keep_score,
        "remove": [str(path) for path in plan.remove_paths],
        "tied": plan.tied_choice,
    }


def _plans_of(details: Mapping[str, Any]) -> tuple[AutoDeduplicateGroupPlan, ...]:
    """The confirmed groups a paused checkpoint kept, in order (none when one can't be read)."""

    plans: list[AutoDeduplicateGroupPlan] = []
    for item in details.get("plans") or ():
        try:
            remove = tuple(Path(str(path)) for path in item["remove"])
            plan = AutoDeduplicateGroupPlan(
                fingerprint_digest=str(item["digest"]),
                keep_path=Path(str(item["keep"])),
                keep_score=int(item["score"]),
                remove_paths=remove,
                tied_choice=bool(item.get("tied")),
            )
        except (KeyError, TypeError, ValueError):
            return ()
        if not plan.fingerprint_digest or not remove:
            return ()
        plans.append(plan)
    return tuple(plans)


@dataclass(frozen=True, slots=True)
class AutoDeduplicateResult:
    receipts: tuple[DuplicateRecycleReceipt, ...]
    failed_path: Path | None = None
    failure_message: str | None = None
    # 0.8.22: a Pause ended it between groups; these confirmed groups were not started.
    groups_left: tuple[AutoDeduplicateGroupPlan, ...] = ()
    last_managed_operation: str | None = None


@dataclass(frozen=True, slots=True)
class _LookAlikesRead:
    """0.8.33: one read of the fingerprint look-alikes (a page of groups and their count).

    ``status_mark`` is the controller's operation-status count when the read was asked for: an
    operation's message shown since is shown again over the groups' own status lines, as it
    was when the groups were read on the GUI thread before the message.
    """

    total: int
    groups: tuple[DuplicateCandidateGroup, ...]
    status_mark: int


@dataclass(frozen=True, slots=True)
class _RemovalPreview:
    title: str
    message: str
    recovery_options: tuple[str | None, bool, RemovalDestination]
    confirmed: Callable[[], None]
    declined: Callable[[], None]


def read_look_alikes(
    session_factory: Any,
    sort: tuple[int, bool],
    *,
    anchor: DuplicateCandidateMember | None = None,
    video_tracks: str = "leave_out",
    quality: QualitySettings | None = None,
) -> tuple[int, tuple[DuplicateCandidateGroup, ...]]:
    """The first page of fingerprint look-alike groups in ``sort``, with their total.

    ``video_tracks`` (0.8.61): *Files with a video track in Duplicates*; under ``leave_out`` a
    file with a video track is never a member of a group."""

    service = DuplicateAnalysisService(session_factory, video_tracks=video_tracks, quality=quality)
    column, descending = sort
    groups = service.list_groups(
        limit=100,
        member_limit=256,
        sort_column=column,
        descending=descending,
        anchor=anchor,
    )
    total = len(groups) if anchor is not None else service.count_groups()
    return total, groups


# The controller's aliases for the fingerprint tool's widgets, set when the tool is built.
DUPLICATES_PAGE_ALIASES = frozenset(
    {
        "verify_exact_duplicates_button",
        "auto_deduplicate_button",
        "auto_deduplicate_all_button",
        "duplicate_safety_label",
        "duplicate_status_label",
        "exact_duplicate_status",
        "duplicate_groups_model",
        "duplicate_groups_table",
        "exact_duplicate_model",
        "exact_duplicate_table",
        "duplicate_member_model",
        "duplicate_member_table",
        "duplicate_member_help",
        "duplicate_keep_explanation",
        "play_duplicate_member_button",
        "stop_duplicate_playback_button",
        "recycle_duplicate_member_button",
        "undo_duplicate_recovery_button",
    }
)


def _moved_copy(receipt: DuplicateRecycleReceipt, english: str) -> str:
    if not viewing_draft():
        return english
    detail = (
        msg.RECOVER_SINGLE()
        if receipt.remaining_group_members < 2
        else msg.RECOVER_REMAINING(n=receipt.remaining_group_members)
    )
    moved = (
        msg.RECOVER_MANAGED if receipt.destination == "managed_recovery" else msg.RECOVER_RECYCLED
    )
    return moved(name=receipt.path.name, detail=detail)


class LookAlikesController(JobController):
    """Builds Duplicates and runs its fingerprint look-alikes view."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._copies_restored_before_open = False
        # 0.8.22: the three jobs on the job base. 0.8.62: the byte check stays one step: it
        # reads one group's files once. Measured: the largest group of a large library (two
        # copies, 231 MB) in 0.19 s from a local disk (about 2 s over a 1 Gb network share),
        # a group of 141 copies in 0.78 s; a 300,000-track sandbox holds only pairs.
        self.exact_job: WindowJob[ExactDuplicateWorker] = WindowJob(
            "exact_duplicate",
            closing_status="Cancelling byte verification before exit...",
            label="Comparing duplicate files byte for byte",
            controls=JobControls(
                stop=True,
                pause_note=(
                    "Checking one group's bytes reads its files once and takes a few seconds "
                    "(the largest groups measured: under a second from a local disk, about 2 s "
                    "over a network), so it can't hold part-way; Cancel ends it and nothing is "
                    "changed."
                ),
                stop_note="End the byte check at the next chunk; nothing is changed.",
                continue_note="Check the bytes again from Duplicates to compare the group.",
            ),
        )
        self.recycle_job: WindowJob[FilePreflightWorker] = WindowJob(
            "duplicate_recycle",
            closing_status="Waiting for the Recycle Bin operation before exit...",
            label="Moving a duplicate copy",
            controls=JobControls(
                pause_note=NOTE_ONE_ITEM,
                stop_note=(
                    "Moving one copy is one recoverable step: it can't pause or be cancelled "
                    "part-way, and Undo puts it back."
                ),
                writes_files=True,
            ),
        )
        self.dedupe_job: WindowJob[FilePreflightWorker] = WindowJob(
            "auto_deduplicate",
            closing_status="Waiting for Auto Deduplicate before exit...",
            label="Removing duplicate copies",
            unit="groups",
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the current group; each group's removals are complete, and the "
                    "groups not started are kept, also when you close BeatNeat. Continue "
                    "shows them again and asks you to confirm them."
                ),
                stop_note=(
                    "End after the current group and forget the groups not started; the copies "
                    "already moved stay moved, and Restore brings them back. It asks first."
                ),
                continue_note=(
                    "Show the groups not started and confirm them, then remove them. Declining "
                    "keeps Auto Deduplicate paused."
                ),
                writes_files=True,
            ),
            on_discard=self._discard_auto_deduplicate,
        )
        # 0.8.62: the confirmed groups a Pause left are kept on disk (``ui/durable_job``), so
        # Continue works after a restart; it previews them and asks again.
        self.dedupe_durable = DurableJob(
            self.dedupe_job, checkpoint_store(window), start_rest=self._continue_saved_dedupe
        )
        self._dedupe_groups_left: tuple[AutoDeduplicateGroupPlan, ...] = ()
        self._dedupe_batch: str | None = None
        self._dedupe_destinations: dict[Path, RemovalDestination] = {}
        self._dedupe_recovery_options: tuple[str | None, bool, RemovalDestination] | None = None
        self.dedupe_durable.restore()
        self._exact_duplicate_request_digest: str | None = None
        self._duplicate_recycle_action: Literal["remove", "undo"] | None = None
        self._duplicate_recycle_operation_id: str | None = None
        self._duplicate_recycle_operation_path: Path | None = None
        self._last_duplicate_recovery_receipt: DuplicateRecycleReceipt | None = None
        self._last_duplicate_recovery_operation: str | None = None
        self._removal_preview: _RemovalPreview | None = None
        self._look_alikes_origin = Workspace.DUPLICATES
        self._look_alikes_anchor: DuplicateCandidateMember | None = None
        # 0.8.33: the desktop application reads the look-alikes off the GUI thread (a page of
        # groups took 65 s on it on production); a read asked for while one runs follows it,
        # and the running read's groups are then dropped.
        self._look_alikes_runner = TaskRunner(window)
        self._look_alikes_runner.succeeded.connect(self._on_look_alikes_read)
        self._look_alikes_runner.failed.connect(self._on_look_alikes_failed)
        self._look_alikes_wanted = False
        self._operation_status_count = 0

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.exact_job, self.recycle_job, self.dedupe_job)

    def _discard_auto_deduplicate(self) -> None:
        """0.8.61: Cancel forgets the confirmed groups a Pause left."""

        self._dedupe_groups_left = ()

    def _continue_saved_dedupe(self, saved: JobCheckpoint) -> bool:
        """Continue after a Pause (this session's, or one a restart restored): the confirmed
        groups that were not started are previewed again, and the removal goes on once you
        confirm them (0.8.62: Continue never renews the confirmation silently). False: nothing
        started yet; the job stays paused until the preview is confirmed."""

        if self._window._has_active_job(ignore_identification=True):
            return False
        plans = _plans_of(saved.details)
        if not plans:
            self.dedupe_durable.finished()
            self.dedupe_job.forget()
            return False
        destinations = {
            Path(path): cast(RemovalDestination, destination)
            for path, destination in dict(saved.details.get("destinations") or {}).items()
        }
        missing = [path for plan in plans for path in plan.remove_paths if path not in destinations]
        for path in missing:
            destinations[path] = self._removal_destination(path)
        batch = saved.details.get("batch")
        if isinstance(batch, str) and batch:
            self._dedupe_batch = batch
        wiring = getattr(self._window, "tools_wiring", None)
        if wiring is not None:
            wiring.open_look_alikes()

        def declined() -> None:
            self.set_duplicate_operation_status(
                f"Auto Deduplicate still paused · {plural(len(plans), 'group')} left; nothing "
                "was moved."
            )

        self._show_removal_preview(
            msg.LOOK_PLAN_CONFIRM(),
            self._dedupe_preview_message(
                plans,
                destinations,
                intro=msg.LOOK_PLAN_CONTINUE(groups=msg.LOOK_PLAN_GROUPS(n=len(plans))) + "\n\n",
            ),
            lambda: self._start_auto_deduplicate(plans, destinations, carried=True),
            declined,
        )
        self.set_duplicate_operation_status(
            f"Continue Auto Deduplicate · confirm the {plural(len(plans), 'group')} left."
        )
        return False

    if not TYPE_CHECKING:

        def __getattr__(self, name: str) -> Any:
            if name in DUPLICATES_PAGE_ALIASES:
                raise AttributeError(
                    f"{name} does not exist yet. Open the Fingerprint look-alikes tool first."
                )
            raise AttributeError(name)

    def build_duplicates_page(self) -> QWidget:
        # 0.8.64: the page's modules load when it is first opened, not at start-up.
        from beatneat.ui.duplicates_controller import DuplicatesController, DuplicatesHooks
        from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, DuplicatesWorkspace

        workspace = DuplicatesWorkspace(
            self._window._session_factory,
            DuplicatesCallbacks(
                verify_exact=self._start_exact_duplicate_analysis,
                auto_deduplicate=self._auto_deduplicate_selected_groups,
                auto_deduplicate_all=self._auto_deduplicate_all_groups,
                refresh=self._reload_duplicate_groups,
                sort_groups=self._sort_duplicate_groups,
                play_selected=self._play_selected_duplicate_member,
                recycle_selected=self._recycle_selected_duplicate_member,
                undo_recycle=self.undo_last_duplicate_recovery,
                stop_playback=self._window._stop_playback,
            ),
            # 0.8.35 (part QA): built in its place (see LazyPages.ensure).
            parent=self._window.workspace_stack,
        )
        workspace.documentation_requested.connect(
            self._window.navigation_controller.show_documentation
        )
        self._window.duplicates_workspace = workspace
        workspace.comparison.set_compact_threshold(
            self._window._user_settings.duplicate_copies_compact_threshold
        )
        workspace.look_alikes_requested.connect(self._show_look_alikes_tool)
        workspace.past_removals_requested.connect(self._show_past_removals_tab)
        # 0.8.61: the files left out because they hold a video track, in Library.
        workspace.video_tracks_requested.connect(
            lambda: self._window.library_page.show_video_tracks()
        )
        # 0.8.10: the groups of copies and their comparison (ui/duplicates_controller.py).
        self._window.duplicates_controller = DuplicatesController(
            workspace,
            DuplicatesHooks(
                service_factory=self._window._create_ui_automation_service,
                confirm=lambda spec: confirm_write(self._window, spec),
                announce=lambda title, detail="", undo=None: self._window.shell.announce(
                    title,
                    detail,
                    view=self._window.shell.view_workspace(Workspace.DUPLICATES),
                    undo=undo,
                ),
                after_write=self._after_duplicate_copies_write,
                open_settings=lambda: self._window._open_documented_setting(
                    "library", "duplicateCopiesLocationPriorityEdit"
                ),
                play=self._play_duplicate_copy,
                format_duration=lambda seconds: format_duration(
                    seconds, self._window._user_settings.duration_display
                ),
                write_refusal=self._duplicate_write_refusal,
                read_only_hint=self._window.writer_lease_controller.read_only_change_reason,
                open_tool=self._open_duplicate_tool,
                ensure_removal_location=self._window.backup_controls.ensure_removal_location,
                persistent_compare=self._window._cache_dir is not None,
                play_samples=self._play_duplicate_samples,
                collect_steps=lambda: self._window._user_settings.duplicate_copies_collect_steps,
                remember_exclusions=lambda: (
                    self._window._user_settings.duplicate_copies_remember_exclusions
                ),
                offer_album_override=lambda: (
                    self._window._user_settings.duplicate_copies_offer_album_override
                ),
                switch_copy=self._switch_duplicate_copy,
                pilot_groups=lambda: (
                    self._window._user_settings.duplicate_copies_pattern_pilot_groups
                ),
                # 0.8.59: Step through's K follows Review's K key setting.
                review_k_key=lambda: self._window._user_settings.review_k_key,
                read_plex_facts=self._read_duplicate_plex_facts,
            ),
            self._window,
        )
        # The rail counts the groups of copies Duplicates lists, nothing before its first read
        # (the fingerprint look-alikes and Home's read no longer set it).
        self._window.duplicates_controller.groups_counted.connect(
            lambda count: workspace.set_tab_count(0, count)
        )
        self._window.duplicates_controller.groups_counted.connect(
            self._window.tools_wiring.update_duplicate_group_count
        )
        if self._copies_restored_before_open:
            self._copies_restored_before_open = False
            self._window.duplicates_controller.refresh_after_copies_changed()
        if not self._window._defer_startup_work:
            self._build_look_alikes(workspace)
        return workspace

    def _read_duplicate_plex_facts(
        self,
        comparison_id: str,
        progress: Callable[[int, int, str], None],
        token: ScanCancellationToken,
        resume_id: str | None,
    ) -> Mapping[str, Any]:
        from beatneat.db.engine import database_path_of

        window = self._window
        if window._safe_mode:
            raise ValueError("Safe Mode does not connect to Plex.")
        if window.database_writer_state == "ready":
            return window._create_ui_automation_service().refresh_duplicate_plex_facts(
                comparison_id,
                progress=progress,
                is_cancelled=lambda: not token.wait_for_permission(),
            )

        # Reuse the verified local writer transport. A read-only window never starts a local
        # refresh on a connection it cannot prove is the database's writer.
        holder_provider = getattr(window.writer_lease_controller, "tool_server_holder", None)
        holder = holder_provider() if callable(holder_provider) else None
        database = database_path_of(window._session_factory)
        if holder is None or database is None:
            raise ValueError("A verified local background server is required for this read.")
        transport = import_module("beatneat.automation.desktop_server")
        server = transport.DesktopServer.connect(database, holder, window._user_settings)

        def control() -> str | None:
            # 0.8.61: a Pause keeps the run paused on the server (Continue resumes it); only a
            # Cancel cancels it and discards its saved position.
            job = getattr(getattr(window, "duplicates_controller", None), "plex_facts_job", None)
            if token.is_cancelled() or token.should_stop_after_current():
                return "cancel" if getattr(job, "cancel_requested", False) else "pause"
            return "pause" if token.is_pause_requested() else None

        result: dict[str, Any] = server.run_operation(
            "library.duplicates.plex_facts.refresh",
            {"comparison_id": comparison_id},
            progress=progress,
            control=control,
            resume_id=resume_id,
        )
        if result.get("cancelled"):
            paused_id = result.get("desktop_paused_run_id")
            return {"run_id": paused_id, "paused": bool(paused_id), "stopped": True}
        return result

    def _build_look_alikes(self, workspace: DuplicatesWorkspace) -> None:
        """The desktop builds the fingerprint tool when opened from either workspace."""

        if hasattr(workspace, "look_alikes"):
            return
        view = workspace.build_look_alikes()
        view.apply_requested.connect(self._apply_removal_preview)
        view.preview_cancelled.connect(self._clear_removal_preview)
        self.verify_exact_duplicates_button = view.verify_exact_duplicates_button
        self.auto_deduplicate_button = view.auto_deduplicate_button
        self.selected_removal_blocked = view.selected_removal_blocked
        self.auto_deduplicate_all_button = view.auto_deduplicate_all_button
        self.duplicate_safety_label = view.duplicate_safety_label
        self.duplicate_status_label = view.duplicate_status_label
        self.exact_duplicate_status = view.exact_duplicate_status
        self.duplicate_groups_model = view.duplicate_groups_model
        self.duplicate_groups_table = view.duplicate_groups_table
        self.exact_duplicate_model = view.exact_duplicate_model
        self.exact_duplicate_table = view.exact_duplicate_table
        self.duplicate_member_model = view.duplicate_member_model
        self.duplicate_member_table = view.duplicate_member_table
        self.duplicate_member_help = view.duplicate_member_help
        self.duplicate_keep_explanation = view.duplicate_keep_explanation
        self.play_duplicate_member_button = view.play_duplicate_member_button
        self.stop_duplicate_playback_button = view.stop_duplicate_playback_button
        self.recycle_duplicate_member_button = view.recycle_duplicate_member_button
        self.undo_duplicate_recovery_button = view.undo_duplicate_recovery_button
        view.install_table_behaviors()
        self.duplicate_groups_table.selectionModel().selectionChanged.connect(
            self._update_exact_duplicate_action
        )
        self.duplicate_groups_table.selectionModel().selectionChanged.connect(
            self._clear_removal_preview
        )
        self.duplicate_member_table.selectionModel().selectionChanged.connect(
            self.update_duplicate_member_actions
        )
        self.duplicate_member_table.selectionModel().selectionChanged.connect(
            self._clear_removal_preview
        )
        self.duplicate_member_table.selectionModel().selectionChanged.connect(
            self._update_duplicate_keep_explanation
        )
        self.duplicate_member_table.file_activated.connect(self._open_duplicate_member_audio_file)
        self._duplicate_groups: tuple[DuplicateCandidateGroup, ...] = ()
        self._duplicate_member_digest: str | None = None
        # 0.8.x (faster start-up): built when first opened, it follows what happened before:
        # playback running (its Stop) and Safe Mode or a running job (its actions).
        self.stop_duplicate_playback_button.setEnabled(
            self._window.library_page.stop_playback_button.isEnabled()
        )
        self.update_duplicate_member_actions()

    # 0.8.10: the hooks of the Duplicates controller ------------------------------
    def review_track_look_alikes(self, source: DuplicateCandidateMember) -> None:
        self._window.lazy_pages.ensure(Workspace.DUPLICATES)
        self._show_look_alikes_tool(True, source)

    @Slot(bool)
    def _show_look_alikes_tool(
        self, shown: bool, source: DuplicateCandidateMember | None = None
    ) -> None:
        window = self._window
        if shown:
            from_tools = window.workspace_stack.currentIndex() == Workspace.TOOLS
            window.navigation_controller.go_to_workspace(Workspace.TOOLS)
            if window.workspace_stack.currentIndex() != Workspace.TOOLS:
                return
            duplicates = window.duplicates_workspace
            self._build_look_alikes(duplicates)
            window.job_surface_controller.install_job_bars()
            page = duplicates.look_alikes_scroll
            scope_changed = source != self._look_alikes_anchor
            self._look_alikes_anchor = source
            if scope_changed:
                self._show_duplicate_groups(0, ())
            if source is not None:
                self._look_alikes_origin = Workspace.LIBRARY
            elif (
                scope_changed
                or not from_tools
                or window.tools_workspace.pages.currentWidget() is not page
            ):
                self._look_alikes_origin = Workspace.TOOLS if from_tools else Workspace.DUPLICATES
            back = duplicates.look_alikes.back_button
            back.setText(back_to(self._look_alikes_origin.name.title()))
            back.setToolTip(
                {
                    Workspace.LIBRARY: msg.LOOK_TO_LIBRARY(),
                    Workspace.TOOLS: msg.LOOK_TO_TOOLS(),
                    Workspace.DUPLICATES: msg.LOOK_BACK_HINT(),
                }[self._look_alikes_origin]
            )
            window.tools_workspace.show_look_alikes(page)
            self._reload_duplicate_groups()
            return
        self._clear_removal_preview()
        if self._look_alikes_anchor is not None:
            self._show_duplicate_groups(0, ())
            self._look_alikes_runner.discard()
            self._look_alikes_wanted = False
            self._look_alikes_anchor = None
        window.tools_workspace.show_list()
        window.navigation_controller.go_to_workspace(self._look_alikes_origin)

    def _show_past_removals_tab(self) -> None:
        window = self._window
        workspace = window.duplicates_workspace
        window.shell.show_past_removals_tab(workspace)

    def _after_duplicate_copies_write(self) -> None:
        self._window.inventory_model.reload()
        self.reload_look_alikes_if_shown()
        self._window.tools_wiring.refresh_duplicates_menu()
        self._window.job_surface_controller.refresh_job_drawer()

    def _play_duplicate_copy(self, path: Path) -> None:
        self._window._playback_surface = "duplicates"
        self._window._desktop_playback().play(path)

    def _play_duplicate_samples(self, paths: Sequence[Path]) -> None:
        self._window._playback_surface = "duplicates"
        self._window._desktop_playback().play_samples(paths)

    def _switch_duplicate_copy(self, path: Path, members: Sequence[Path]) -> None:
        self._window._playback_surface = "duplicates"
        self._window._desktop_playback().switch_copy(path, members)

    def _duplicate_write_refusal(
        self,
        action: str = "remove copies",
        *,
        ask: bool,
        retry: Callable[[], None] | None = None,
    ) -> str | None:
        """Why a duplicate write may not start now (None: it may). 0.9.7 (owner ruling): at a
        click (``ask``) a read-only refusal also asks whether to switch this window to writing
        (``retry``: what starts again once it writes); a check that only reads the reason
        passes ``ask=False``. A duplicate write runs only in this window (never on the
        automation server), so it asks while the server writes too."""

        if self._window._safe_mode:
            return "Safe Mode does not permit media-file changes."
        if blocking := self._window._blocking_job_key(ignore_identification=True):
            return waits_for(blocking)
        refused: list[str] = []
        self._window.writer_lease_controller.change_refused(
            refused.append, action=action, ask=ask, retry=retry
        )
        return next(iter(refused), None)

    def _open_duplicate_tool(self, key: str) -> None:
        if key in {"broken_albums", "repair_playlists"}:
            from beatneat.ui.duplicate_maintenance_dialog import DuplicateMaintenanceDialog

            DuplicateMaintenanceDialog(
                self._window,
                repair_playlists=key == "repair_playlists",
                write_refusal=self._duplicate_write_refusal,
            ).open()
        elif key == "past_removals":
            # 0.8.36 part DQ: the re-audit's swap proposals for review.
            self._window.shell.open_duplicate_swaps()

    def _sort_duplicate_groups(self, column: int, descending: bool) -> None:
        self._duplicate_sort = (column, descending)
        self.reload_look_alikes_if_shown()

    @Slot()
    def reload_look_alikes_if_shown(self) -> None:
        """0.8.10: the fingerprint look-alikes are read only while their view is open
        (Duplicates > More > Fingerprint look-alikes…; it reads them as it opens)."""

        window = self._window
        if window.workspace_stack.currentIndex() != Workspace.TOOLS:
            return
        workspace = getattr(window, "duplicates_workspace", None)
        page = getattr(workspace, "look_alikes_scroll", None)
        if page is not None and window.tools_workspace.pages.currentWidget() is page:
            self._reload_duplicate_groups()

    def _reload_duplicate_groups(self) -> None:
        self._clear_removal_preview()
        view = self._window.duplicates_workspace.look_alikes
        if self._last_duplicate_recovery_receipt is None:
            view.steps.set_current(STEP_AUDIT)
        if not self._window._defer_startup_work:
            self._show_duplicate_groups(*self._duplicate_group_reader()())
            return
        # 0.8.33: off the GUI thread in the desktop application.
        self._look_alikes_wanted = True
        self._start_look_alikes_read()

    def _duplicate_group_reader(
        self,
    ) -> Callable[[], tuple[int, tuple[DuplicateCandidateGroup, ...]]]:
        sort = getattr(self, "_duplicate_sort", (0, True))
        factory = self._window._session_factory
        anchor = self._look_alikes_anchor
        videos = str(
            getattr(self._window._user_settings, "duplicate_copies_video_tracks", "leave_out")
        )
        options: dict[str, Any] = {"video_tracks": videos}
        if isinstance(self._window._user_settings, UserSettings):
            options["quality"] = quality_settings(self._window._user_settings)
        if anchor is not None:
            options["anchor"] = anchor
        return partial(read_look_alikes, factory, sort, **options)

    def _start_look_alikes_read(self) -> None:
        runner = self._look_alikes_runner
        if runner.busy or not self._look_alikes_wanted:
            return  # the running read is followed by one with what was asked meanwhile
        self._look_alikes_wanted = False
        read = self._duplicate_group_reader()
        mark = self._operation_status_count
        if not getattr(self, "_duplicate_groups", ()):
            self.duplicate_status_label.setText(msg.LOOK_READING())
            self.duplicate_status_label.setToolTip("")

        def work(_progress: object) -> _LookAlikesRead:
            total, groups = read()
            return _LookAlikesRead(total, groups, mark)

        runner.start("look_alikes", work)

    @Slot(str, object)
    def _on_look_alikes_read(self, _phase: str, result: object) -> None:
        if isinstance(result, _LookAlikesRead) and not self._look_alikes_wanted:
            message = (
                (self.duplicate_status_label.text(), self.duplicate_status_label.toolTip())
                if result.status_mark != self._operation_status_count
                else None
            )
            self._show_duplicate_groups(result.total, result.groups)
            if message is not None:
                self.set_duplicate_operation_status(message[0], detail=message[1])
        self._start_look_alikes_read()

    @Slot(str, str)
    def _on_look_alikes_failed(self, _phase: str, message: str) -> None:
        self.duplicate_status_label.setText(msg.LOOK_RETRY())
        self.duplicate_status_label.setToolTip(safe_status_error(message))
        self._start_look_alikes_read()

    def _show_duplicate_groups(
        self, total: int, groups: tuple[DuplicateCandidateGroup, ...]
    ) -> None:
        self._clear_removal_preview()
        view = self._window.duplicates_workspace.look_alikes
        view.audit_button.setText(msg.LOOK_AGAIN())
        view.steps.set_current(
            STEP_UNDO if self._last_duplicate_recovery_receipt is not None else STEP_REVIEW
        )
        self.duplicate_groups_model.removeRows(0, self.duplicate_groups_model.rowCount())
        self.exact_duplicate_model.removeRows(0, self.exact_duplicate_model.rowCount())
        self.duplicate_member_model.removeRows(0, self.duplicate_member_model.rowCount())
        self._duplicate_member_digest = None
        self._duplicate_groups = groups
        self.verify_exact_duplicates_button.setEnabled(False)
        self.auto_deduplicate_button.setEnabled(False)
        self.auto_deduplicate_all_button.setEnabled(False)
        self.play_duplicate_member_button.setEnabled(False)
        self.recycle_duplicate_member_button.setEnabled(False)
        self.duplicate_member_table.setVisible(False)
        self.duplicate_keep_explanation.setVisible(False)
        self.duplicate_member_help.setText(msg.LOOK_BATCH())
        for group in groups:
            count_item = QStandardItem()
            count_item.setData(group.total_members, Qt.ItemDataRole.DisplayRole)
            count_item.setData(group.fingerprint_digest, Qt.ItemDataRole.UserRole)
            sample_paths = "\n".join(str(member.path) for member in group.members)
            member_state = msg.LOOK_UNCHECKED()
            row = (
                count_item,
                QStandardItem(sample_paths),
                QStandardItem(f"Chromaprint 2 · {group.fingerprint_digest[:12]}…"),
                QStandardItem(
                    format_duration(
                        group.duration_ms / 1000, self._window._user_settings.duration_display
                    )
                ),
                QStandardItem(member_state),
            )
            for item in row:
                item.setEditable(False)
            self.duplicate_groups_model.appendRow(list(row))
        self.duplicate_status_label.setText(
            msg.LOOK_GROUPS_FOUND(n=total, limit=msg.LOOK_LIMIT() if total > len(groups) else "")
            if viewing_draft()
            else f"{total} {'candidate group' if total == 1 else 'candidate groups'}"
            f"{' · showing first 100' if total > len(groups) else ''} · identical fingerprint "
            "evidence is not proof of byte identity."
        )
        self.exact_duplicate_status.setText(msg.LOOK_INSPECT())
        self._update_exact_duplicate_action()
        if groups and self._look_alikes_anchor is not None:
            self.duplicate_groups_table.selectRow(0)
        view.fit_evidence_tables()

    @Slot()
    def _update_exact_duplicate_action(self) -> None:
        # 0.8.62: counted from the selection's ranges (a model index per selected group, three
        # times per selection change, before).
        selected = selected_row_count(self.duplicate_groups_table.selectionModel())
        one_group = selected == 1
        busy = self._window._has_active_job(ignore_identification=True)
        self.verify_exact_duplicates_button.setEnabled(one_group and not busy)
        self.refresh_selected_group_removal_action()
        if self._selected_duplicate_group_digest() != self._duplicate_member_digest:
            self._show_selected_duplicate_members()

    def _selected_group_removal_blocked_reason(self) -> str:
        window = self._window
        if window._safe_mode:
            return msg.LOOK_SAFE()
        if not window._has_active_job(ignore_identification=True):
            return ""
        if window.duplicates_controller.write_running():
            return msg.LOOK_REMOVING()
        if window.job_thread("full_auto_end") is not None:
            return msg.LOOK_AUTO_WAIT()
        name = next(
            (
                job.label
                for job in window.shell.running_jobs()
                if job.key != "identification" and job.key in window._CONFLICTING_JOBS
            ),
            "the running job",
        )
        return f"Available when {name} finishes."

    def _all_groups_removal_blocked_reason(self) -> str:
        return msg.LOOK_FULL() if self._look_alikes_anchor is not None else ""

    @Slot()
    def refresh_selected_group_removal_action(self) -> None:
        if not hasattr(self, "selected_removal_blocked"):
            return
        reason = self._selected_group_removal_blocked_reason()
        selected = selected_row_count(self.duplicate_groups_table.selectionModel())
        self.auto_deduplicate_button.setEnabled(bool(selected) and not reason)
        all_reason = reason or self._all_groups_removal_blocked_reason()
        if not all_reason and not self._duplicate_groups:
            all_reason = msg.LOOK_FIRST()
        self.auto_deduplicate_all_button.setEnabled(not all_reason)
        self.auto_deduplicate_all_button.setToolTip(all_reason or msg.LOOK_ALL_PREVIEW())
        self.selected_removal_blocked.setText(reason)
        self.selected_removal_blocked.setVisible(bool(reason))

    def _selected_duplicate_group(self) -> DuplicateCandidateGroup | None:
        digest = self._selected_duplicate_group_digest()
        if digest is None:
            return None
        return next(
            (group for group in self._duplicate_groups if group.fingerprint_digest == digest),
            None,
        )

    def _selected_duplicate_groups(self) -> tuple[DuplicateCandidateGroup, ...]:
        digests = {
            value
            for index in self.duplicate_groups_table.selectionModel().selectedRows()
            if isinstance(
                value := self.duplicate_groups_model.item(index.row(), 0).data(
                    Qt.ItemDataRole.UserRole
                ),
                str,
            )
        }
        return tuple(
            group for group in self._duplicate_groups if group.fingerprint_digest in digests
        )

    @Slot()
    def _auto_deduplicate_selected_groups(self) -> None:
        """Confirm and execute a bounded, recoverable score-based duplicate plan."""

        if reason := self._selected_group_removal_blocked_reason():
            self.refresh_selected_group_removal_action()
            self.set_duplicate_operation_status(reason)
            self._window.status_label.setText(reason)
            return
        if not guard_start(self._window, self.dedupe_job):
            # 0.8.61: a paused removal asked first; Continue went on with it.
            return
        groups = self._selected_duplicate_groups()
        if not groups:
            self._record_blocked_duplicate_operation(
                source_path="No duplicate groups selected",
                message="Select one or more duplicate groups first.",
                title="Auto Deduplicate unavailable",
            )
            return
        self._preview_auto_deduplicate(groups, scope_label="selection", max_groups=25)

    @Slot()
    def _auto_deduplicate_all_groups(self) -> None:
        """Plan recoverable removal across every current fully loaded duplicate group."""

        if reason := (
            self._selected_group_removal_blocked_reason()
            or self._all_groups_removal_blocked_reason()
        ):
            self.refresh_selected_group_removal_action()
            self.set_duplicate_operation_status(reason)
            self._window.status_label.setText(reason)
            return
        if not guard_start(self._window, self.dedupe_job):
            return
        if not self._duplicate_groups:
            self._record_blocked_duplicate_operation(
                source_path="No duplicate groups available",
                message="Refresh duplicate analysis after fingerprinting at least two matches.",
                title="Auto-deduplicate all unavailable",
            )
            return
        self._preview_auto_deduplicate(
            self._duplicate_groups,
            scope_label="all current groups",
            max_groups=100,
        )

    def _preview_auto_deduplicate(
        self,
        groups: tuple[DuplicateCandidateGroup, ...],
        *,
        scope_label: str,
        max_groups: int,
    ) -> None:
        """Preview one score-based plan for the selected group snapshot."""

        if len(groups) > max_groups or any(group.members_truncated for group in groups):
            self._record_blocked_duplicate_operation(
                source_path=f"Auto Deduplicate {scope_label}",
                message=(
                    f"Auto Deduplicate accepts at most {max_groups} fully loaded groups in this "
                    "operation. Process an unusually large or truncated group manually."
                ),
                title="Auto Deduplicate scope is too large",
            )
            return

        plans: list[AutoDeduplicateGroupPlan] = []
        held = 0
        for group in groups:
            keeper, highest, tied = fingerprint_keeper(group, self._window._user_settings)
            others = [member for member in group.members if member.path != keeper.path]
            remove = [it.path for it in others if unproven_keeper(keeper, it) is None]
            held += len(others) - len(remove)
            if not remove:
                continue
            plans.append(
                AutoDeduplicateGroupPlan(
                    fingerprint_digest=group.fingerprint_digest,
                    keep_path=keeper.path,
                    keep_score=highest,
                    remove_paths=tuple(remove),
                    tied_choice=tied,
                )
            )
        if not plans and held:
            self._record_blocked_duplicate_operation(
                source_path=f"Auto Deduplicate {scope_label}",
                message=msg.LOOK_PLAN_HELD(n=held),
                title="Auto Deduplicate has nothing to remove",
            )
            return
        removal_count = sum(len(plan.remove_paths) for plan in plans)
        if removal_count > 256:
            self._record_blocked_duplicate_operation(
                source_path=f"Auto Deduplicate {scope_label}",
                message="Auto Deduplicate is limited to 256 recoverable removals per operation.",
                title="Auto Deduplicate scope is too large",
            )
            return
        paths = [path for plan in plans for path in plan.remove_paths]
        if not self._window.backup_controls.ensure_removal_location(paths):
            return
        destinations = {path: self._removal_destination(path) for path in paths}
        managed = [
            path for path, destination in destinations.items() if destination == "managed_recovery"
        ]

        def confirm() -> None:
            self._confirm_auto_deduplicate(plans, destinations, scope_label, held=held)

        if managed:
            # 0.7.74: without walking the folder on the GUI thread; execute() measures it.
            # 0.8.65: nor reading the disk's free space or the journals there.
            self._check_recovery_room(f"Auto Deduplicate {scope_label}", managed, confirm)
            return
        confirm()

    def _confirm_auto_deduplicate(
        self,
        plans: Sequence[AutoDeduplicateGroupPlan],
        destinations: dict[Path, RemovalDestination],
        scope_label: str,
        *,
        held: int = 0,
    ) -> None:
        """Auto Deduplicate's confirmation, once the recovery folder has room. ``held``: the
        copies that stay because nothing proves the kept one to be better (0.9.9)."""

        message = self._dedupe_preview_message(
            plans,
            destinations,
            intro=msg.LOOK_PLAN_HELD(n=held) + "\n\n" if held else "",
        )

        def declined() -> None:
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_remove",
                event_type="CANCELLED",
                source_path=f"Auto Deduplicate {scope_label}",
                message="Auto Deduplicate cancelled; all files remain unchanged.",
            )

        self._show_removal_preview(
            msg.LOOK_PLAN_CONFIRM(),
            message,
            lambda: self._start_auto_deduplicate(tuple(plans), destinations),
            declined,
        )

    @staticmethod
    def _dedupe_preview_message(
        plans: Sequence[AutoDeduplicateGroupPlan],
        destinations: Mapping[Path, RemovalDestination],
        *,
        intro: str = "",
    ) -> str:
        """The removal preview's words: each group's kept copy and the copies it moves."""

        removal_count = sum(len(plan.remove_paths) for plan in plans)
        details = []
        for number, plan in enumerate(plans, start=1):
            details.append(
                msg.LOOK_PLAN_KEPT(
                    number=number,
                    path=str(plan.keep_path),
                    score=str(plan.keep_score),
                    choice=msg.LOOK_PLAN_TIED() if plan.tied_choice else "",
                )
            )
            for path in plan.remove_paths:
                destination = (
                    msg.LOOK_PLAN_FOLDER()
                    if destinations[path] == "managed_recovery"
                    else msg.LOOK_PLAN_WINDOWS()
                )
                details.append(
                    "    " + msg.LOOK_PLAN_MOVED(path=str(path), destination=destination)
                )
        summary = msg.LOOK_PLAN_MOVE_SUMMARY(
            copies=msg.LOOK_PLAN_COPIES(n=removal_count),
            groups=msg.LOOK_PLAN_GROUPS(n=len(plans)),
        )
        return intro + "\n\n".join((summary, "\n".join(details), msg.LOOK_PLAN_INSTRUCTIONS()))

    def _recovery_options(self) -> tuple[str | None, bool, RemovalDestination]:
        settings = self._window._user_settings
        return (
            settings.backup_directory,
            settings.plex_playlist_carry,
            settings.local_removal_destination,
        )

    def _removal_destination(self, path: Path) -> RemovalDestination:
        return removal_destination(path, self._window._user_settings.local_removal_destination)

    def _show_removal_preview(
        self,
        title: str,
        message: str,
        confirmed: Callable[[], None],
        declined: Callable[[], None],
    ) -> None:
        self._removal_preview = _RemovalPreview(
            title, message, self._recovery_options(), confirmed, declined
        )
        self._window.duplicates_workspace.look_alikes.show_preview(message)

    @Slot()
    def _clear_removal_preview(self) -> None:
        if self._removal_preview is None:
            return
        self._removal_preview = None
        view = self._window.duplicates_workspace.look_alikes
        view.show_preview("")
        view.steps.set_current(
            STEP_UNDO if self._last_duplicate_recovery_receipt is not None else STEP_REVIEW
        )

    @Slot()
    def _apply_removal_preview(self) -> None:
        preview = self._removal_preview
        if preview is None or not self._removal_preview_current(preview, asked=True):
            return
        answer = QMessageBox.question(
            self._window,
            preview.title,
            preview.message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if self._removal_preview is not preview:
            return
        if answer != QMessageBox.StandardButton.Yes:
            self._clear_removal_preview()
            preview.declined()
        elif self._removal_preview_current(preview, asked=True):
            self._clear_removal_preview()
            preview.confirmed()

    def _removal_preview_current(self, preview: _RemovalPreview, *, asked: bool = False) -> bool:
        """Whether the previewed removal may start now. ``asked``: the user clicked it, so a
        refusal while another program writes also asks whether to switch this window to
        writing (0.9.7); the preview stays, and starts again once this window writes."""
        if self._look_alikes_runner.busy:
            self._clear_removal_preview()
            self.set_duplicate_operation_status("Wait for the current audit and preview again.")
            return False
        if self._recovery_options() != preview.recovery_options:
            self._clear_removal_preview()
            self.set_duplicate_operation_status(
                "Recovery options changed. Preview the removal again."
            )
            return False
        if reason := self._duplicate_write_refusal(
            ask=asked,
            retry=SameClick(
                self._apply_removal_preview, lambda: self._removal_preview, "Remove copies"
            )
            if asked
            else None,
        ):
            self.set_duplicate_operation_status(reason)
            return False
        return True

    def _start_auto_deduplicate(
        self,
        plans: tuple[AutoDeduplicateGroupPlan, ...],
        destinations: dict[Path, RemovalDestination],
        *,
        carried: bool = False,
    ) -> None:
        token = ScanCancellationToken()
        relay = self.dedupe_job.relay(self._window)
        prior_batch = self._dedupe_batch if carried else None
        batch = self._dedupe_batch = prior_batch or uuid4().hex
        self._dedupe_destinations = destinations
        self._dedupe_recovery_options = self._recovery_options()
        backup_value, _carry, preference = self._dedupe_recovery_options
        backup = Path(backup_value) if backup_value else None
        controls = self._window.backup_controls

        def execute() -> AutoDeduplicateResult:
            # 0.8.64: a Pause, a Cancel, a stop at a file or an error gives back the room of the
            # copies not moved; the copies left in recovery stay counted.
            with BatchReservation() as room:
                return remove(room)

        def remove(room: BatchReservation) -> AutoDeduplicateResult:
            receipts: list[DuplicateRecycleReceipt] = []
            last_managed_operation = None
            store = DuplicateRecoveryEventStore(self._window._session_factory)
            service = DuplicateRecycleService(
                self._window._session_factory, local_destination=preference
            )
            managed = [
                path
                for plan in plans
                for path in plan.remove_paths
                if destinations[path] == "managed_recovery"
            ]
            sizes: dict[Path, int] = {}
            if backup is not None and managed:
                sizes = {path: path.stat().st_size for path in managed}
                capacity = controls.assess_recovery_capacity(
                    backup,
                    planned_file_count=len(managed),
                    planned_bytes=sum(sizes.values()),
                    on_reserved=room.holder(
                        controls.configured_spelling(backup), len(managed), sum(sizes.values())
                    ),
                )
                if not capacity.allowed:
                    raise ValueError(capacity.message)
            with self._window._playlist_carry_scope(
                [path for plan in plans for path in plan.remove_paths],
                operation_kind="duplicates.auto_deduplicate",
                successors={path: plan.keep_path for plan in plans for path in plan.remove_paths},
            ) as playlist_carry:
                for index, plan in enumerate(plans):
                    # 0.8.22: a Pause or a Cancel ends here, between two groups (each
                    # group's removals are complete or not started).
                    if token.checkpoint():
                        return AutoDeduplicateResult(
                            receipts=tuple(receipts),
                            groups_left=plans[index:],
                            last_managed_operation=last_managed_operation,
                        )
                    for path in plan.remove_paths:
                        operation_id = uuid4().hex
                        journal = RemovalJournal(
                            store,
                            operation_id=operation_id,
                            kind="duplicate_remove",
                            source=path,
                            context={"batch_operation_id": batch},
                        )
                        try:
                            receipt = service.recycle(
                                fingerprint_digest=plan.fingerprint_digest,
                                path=path,
                                recovery_directory=backup,
                                expected_destination=destinations[path],
                                journal=journal,
                            )
                            journal.complete(receipt)
                            receipts.append(receipt)
                            if receipt.destination == "managed_recovery":
                                room.kept(1, receipt.size_bytes)
                                last_managed_operation = operation_id
                            playlist_carry.moved(path, None)
                        except Exception as exc:
                            with suppress(Exception):
                                journal.fail(str(exc) or type(exc).__name__)
                            if path in sizes and journal.copy_recorded:
                                # 0.8.64: the failed removal may have left its copy.
                                room.kept(1, sizes[path])
                            return AutoDeduplicateResult(
                                receipts=tuple(receipts),
                                failed_path=path,
                                failure_message=str(exc) or type(exc).__name__,
                                last_managed_operation=last_managed_operation,
                            )
                    relay.report(index + 1, len(plans))
            return AutoDeduplicateResult(
                receipts=tuple(receipts), last_managed_operation=last_managed_operation
            )

        self._dedupe_groups_left = ()
        self._window.duplicates_workspace.look_alikes.steps.set_current(STEP_APPLY)
        self.dedupe_job.cancellation = token
        self.dedupe_job.begin(len(plans), carried=carried)
        self.dedupe_job.thread = QThread(self._window)
        self.dedupe_job.worker = FilePreflightWorker(execute)
        self.dedupe_job.worker.moveToThread(self.dedupe_job.thread)
        self.dedupe_job.worker.finished.connect(self._on_auto_deduplicate_finished)
        self.dedupe_job.worker.failed.connect(self._on_auto_deduplicate_failed)
        self.dedupe_job.worker.finished.connect(self.dedupe_job.worker.deleteLater)
        self.dedupe_job.worker.failed.connect(self.dedupe_job.worker.deleteLater)
        self.set_duplicate_operation_status(
            "Auto Deduplicate is moving selected duplicates to recoverable storage…"
        )
        self._update_exact_duplicate_action()
        thread_lifetime.start_worker(self.dedupe_job.thread, self.dedupe_job.worker)

    def _finish_auto_deduplicate_thread(self) -> bool:
        thread = self.dedupe_job.thread
        if thread is not None and thread_lifetime.release_worker(thread, self.dedupe_job.worker):
            thread.deleteLater()
        self.dedupe_job.thread = None
        self.dedupe_job.worker = None
        self.dedupe_job.release()
        close_after = self._window._close_after_scan
        self._window._close_after_scan = False
        return close_after

    @Slot(object)
    def _on_auto_deduplicate_finished(self, result: object) -> None:
        elapsed = job_seconds(self.dedupe_job.thread)
        # 0.8.61: read before the job is released (a released Cancel forgets it was asked).
        cancelled = self.dedupe_job.cancel_requested
        close_after = self._finish_auto_deduplicate_thread()
        self._window.inventory_model.reload()
        self._reload_duplicate_groups()
        self._window.job_surface_controller.refresh_job_drawer()
        if hasattr(self._window, "activity_controller"):
            self._window.activity_controller.mark_stale()
        if not isinstance(result, AutoDeduplicateResult):
            self._on_auto_deduplicate_failed("Auto Deduplicate returned no usable result.")
            return
        managed = tuple(
            receipt for receipt in result.receipts if receipt.destination == "managed_recovery"
        )
        self._last_duplicate_recovery_receipt = managed[-1] if managed else None
        self._last_duplicate_recovery_operation = result.last_managed_operation
        if result.groups_left and cancelled:
            # 0.8.61: Cancel: the copies moved stay moved (Restore brings them back).
            self._dedupe_groups_left = ()
            self.dedupe_durable.finished()
            message = (
                f"Auto Deduplicate cancelled · {plural(len(result.receipts), 'file')} moved; "
                f"{plural(len(result.groups_left), 'group')} not started."
            )
            self.set_duplicate_operation_status(message)
        elif result.groups_left:
            # 0.8.22: paused between groups; Continue removes the groups left (0.8.62: kept
            # on disk, and confirmed again first).
            self._dedupe_groups_left = result.groups_left
            self.dedupe_durable.keep(
                [plan.fingerprint_digest for plan in result.groups_left],
                details={
                    "plans": [_plan_document(plan) for plan in result.groups_left],
                    "destinations": {
                        str(path): destination
                        for plan in result.groups_left
                        for path in plan.remove_paths
                        if (destination := self._dedupe_destinations.get(path)) is not None
                    },
                    "batch": self._dedupe_batch,
                },
            )
            message = (
                f"Auto Deduplicate paused · {plural(len(result.receipts), 'file')} moved; "
                f"{plural(len(result.groups_left), 'group')} left. Continue shows them again "
                "for you to confirm."
            )
            self.set_duplicate_operation_status(message)
        elif result.failure_message is not None:
            self.dedupe_durable.finished()
            message = (
                f"Auto Deduplicate moved {plural(len(result.receipts), 'file')}, then stopped at "
                f"{result.failed_path}: {safe_status_error(result.failure_message)}"
            )
            self.set_duplicate_operation_status(message)
            self._window._show_operation_warning("Auto Deduplicate stopped", message)
        else:
            self.dedupe_durable.finished()
            self.set_duplicate_operation_status(msg.RECOVER_COMPLETED(n=len(result.receipts)))
            # 0.8.4 (part B): a completion message instead of a dialog. Undo restores one file,
            # so it is offered only when one was moved.
            self._window.shell.announce(
                msg.RECOVER_COPIES(n=len(result.receipts)),
                msg.RECOVER_SAFE(),
                view=self._window.shell.view_workspace(Workspace.DUPLICATES),
                undo=(
                    self.undo_last_duplicate_recovery
                    if len(result.receipts) == 1 and len(managed) == 1
                    else None
                ),
                elapsed_seconds=elapsed,
            )
        self.update_duplicate_member_actions()
        if self._last_duplicate_recovery_receipt is not None:
            self._window.duplicates_workspace.look_alikes.steps.set_current(STEP_UNDO)
        if close_after:
            self._window.close()

    @Slot(str)
    def _on_auto_deduplicate_failed(self, message: str) -> None:
        close_after = self._finish_auto_deduplicate_thread()
        self.dedupe_durable.finished()
        safe_message = safe_status_error(message)
        self.set_duplicate_operation_status(f"Auto Deduplicate failed: {safe_message}")
        self._window._show_operation_warning("Auto Deduplicate failed", safe_message)
        if close_after:
            self._window.close()

    def _show_selected_duplicate_members(self) -> None:
        """Expand one selected candidate group into sortable per-file evidence."""

        self.duplicate_member_model.removeRows(0, self.duplicate_member_model.rowCount())
        group = self._selected_duplicate_group()
        self._duplicate_member_digest = None if group is None else group.fingerprint_digest
        if group is None:
            selected_group_count = selected_row_count(self.duplicate_groups_table.selectionModel())
            self.duplicate_member_table.setVisible(False)
            self.duplicate_keep_explanation.setVisible(False)
            self.duplicate_member_help.setText(
                msg.LOOK_SELECTED_GROUPS(count=selected_group_count)
                if selected_group_count > 1
                else msg.LOOK_ONE()
            )
            self.duplicate_keep_explanation.setText(msg.LOOK_SCORE())
            self.update_duplicate_member_actions()
            return
        self.duplicate_member_help.setText(msg.LOOK_SHOW_FILES(count=len(group.members)))
        self.duplicate_member_table.setVisible(True)
        self.duplicate_keep_explanation.setVisible(True)
        assessments = {
            assessment.inventory_record_id: assessment for assessment in group.keep_assessments
        }
        for member in group.members:
            assessment = assessments[member.inventory_record_id]
            file_item = QStandardItem(member.path.name)
            file_item.setData(str(member.path), Qt.ItemDataRole.UserRole)
            guidance = (
                msg.LOOK_RECOMMEND(score=str(assessment.score))
                if assessment.recommended
                else msg.LOOK_TIE(score=str(assessment.score))
                if assessment.tied_best
                else msg.LOOK_OTHER(score=str(assessment.score), rank=str(assessment.rank))
            )
            explanation = format_duration_mentions(
                " · ".join(assessment.reasons), self._window._user_settings.duration_display
            )
            guidance_item = QStandardItem(guidance)
            guidance_item.setData(explanation, Qt.ItemDataRole.UserRole)
            identification_details = " · ".join(
                value
                for value in (
                    member.identification_state.replace("_", " ").title(),
                    member.identification_provider,
                    (
                        None
                        if member.identification_candidate_status is None
                        else member.identification_candidate_status.title()
                    ),
                )
                if value
            )
            row = (
                file_item,
                QStandardItem(str(member.path.parent)),
                QStandardItem(member.identified_title or msg.LOOK_UNRESOLVED()),
                QStandardItem(member.identified_artist or msg.LOOK_UNRESOLVED()),
                QStandardItem(member.identified_album or msg.LOOK_UNRESOLVED()),
                QStandardItem(
                    format_confidence(member.identification_confidence_score)
                    if member.identification_confidence_score is not None
                    else msg.LOOK_UNRESOLVED()
                ),
                QStandardItem(identification_details or msg.LOOK_UNIDENTIFIED()),
                QStandardItem(format_bytes(member.size_bytes)),
                QStandardItem(
                    format_duration(
                        member.duration_seconds, self._window._user_settings.duration_display
                    )
                    if member.duration_seconds is not None
                    else msg.LOOK_UNKNOWN()
                ),
                QStandardItem(
                    f"{member.bitrate / 1000:.0f} kbps"
                    if member.bitrate is not None
                    else msg.LOOK_UNKNOWN()
                ),
                QStandardItem(
                    f"{display_number(member.sample_rate / 1000, decimals=1)} kHz"
                    if member.sample_rate is not None
                    else msg.LOOK_UNKNOWN()
                ),
                QStandardItem(
                    str(member.channels) if member.channels is not None else msg.LOOK_UNKNOWN()
                ),
                guidance_item,
                QStandardItem(explanation),
                QStandardItem(msg.LOOK_UNVERIFIED()),
            )
            for item in row:
                item.setEditable(False)
                item.setToolTip(str(member.path))
            self.duplicate_member_model.appendRow(list(row))
        self._window.duplicates_workspace.look_alikes.fit_evidence_tables()
        self.update_duplicate_member_actions()

    @Slot()
    def _update_duplicate_keep_explanation(self) -> None:
        selected = self.duplicate_member_table.selectionModel().selectedRows()
        if len(selected) != 1:
            self.duplicate_keep_explanation.setText(msg.LOOK_SCORE())
            return
        row = selected[0].row()
        path = self.duplicate_member_model.item(row, 1).text()
        guidance = self.duplicate_member_model.item(row, _DUPLICATE_MEMBER_KEEP_COLUMN).text()
        explanation = self.duplicate_member_model.item(row, _DUPLICATE_MEMBER_KEEP_COLUMN).data(
            Qt.ItemDataRole.UserRole
        )
        if not isinstance(explanation, str):
            explanation = msg.LOOK_NO_REASON()
        self.duplicate_keep_explanation.setText(
            f"{path}\n{guidance}. {explanation} {msg.LOOK_LISTEN()}"
        )

    def _selected_duplicate_member_path(self) -> Path | None:
        selected = self.duplicate_member_table.selectionModel().selectedRows()
        if len(selected) != 1:
            return None
        value = self.duplicate_member_model.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        return Path(value) if isinstance(value, str) and value else None

    def set_duplicate_operation_status(self, message: str, *, detail: str = "") -> None:
        """Show duplicate-operation feedback on the fingerprint tool when it exists."""

        if not hasattr(self, "duplicate_status_label"):
            return
        self._operation_status_count += 1
        self.exact_duplicate_status.setText(message)
        self.exact_duplicate_status.setToolTip(detail)
        self.duplicate_status_label.setText(message)
        self.duplicate_status_label.setToolTip(detail)

    def _record_duplicate_operation_event(
        self,
        *,
        operation_id: str,
        transaction_kind: DuplicateRecoveryKind,
        event_type: DuplicateRecoveryEventType,
        source_path: Path | str,
        message: str,
        file_may_have_changed: bool = False,
        details: dict[str, object] | None = None,
    ) -> bool:
        """Persist one visible duplicate-operation state without hiding audit failures."""

        try:
            DuplicateRecoveryEventStore(self._window._session_factory).append(
                operation_id=operation_id,
                transaction_kind=transaction_kind,
                event_type=event_type,
                source_path=source_path,
                message=message,
                details=details,
            )
        except Exception as exc:
            detail = safe_status_error(str(exc) or type(exc).__name__)
            summary = (
                "Duplicate operation finished, but its activity history could not be updated; "
                "refresh file state"
                if file_may_have_changed
                else "Duplicate operation history could not be recorded; file unchanged"
            )
            self.set_duplicate_operation_status(summary, detail=detail)
            self._window._show_operation_warning(
                "Duplicate operation history unavailable",
                (
                    "The file operation may have completed. Refresh before retrying.\n\n"
                    if file_may_have_changed
                    else "The operation did not start because its activity record could not be "
                    "saved.\n\n"
                )
                + detail,
            )
            return False
        self._window.job_surface_controller.refresh_job_drawer()
        return True

    def _record_blocked_duplicate_operation(
        self,
        *,
        source_path: Path | str,
        message: str,
        title: str,
        transaction_kind: DuplicateRecoveryKind = "duplicate_remove",
    ) -> None:
        self.set_duplicate_operation_status(message)
        recorded = self._record_duplicate_operation_event(
            operation_id=uuid4().hex,
            transaction_kind=transaction_kind,
            event_type="BLOCKED",
            source_path=source_path,
            message=message,
        )
        if recorded:
            QMessageBox.warning(self._window, title, message)

    @Slot(object)
    def _open_duplicate_member_audio_file(self, emitted_index: object) -> None:
        index = emitted_index if isinstance(emitted_index, QPersistentModelIndex) else None
        if index is None or not index.isValid() or index.column() != 0:
            return
        value = self.duplicate_member_model.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
        if not isinstance(value, str) or not value:
            return
        _opened, message = self._window._open_audio_file(Path(value))
        self.set_duplicate_operation_status(message)

    @Slot()
    def update_duplicate_member_actions(self) -> None:
        if not hasattr(self, "duplicate_member_table"):
            # The fingerprint tool applies the current state when it is first opened.
            return
        selected_path = self._selected_duplicate_member_path()
        selected = selected_path is not None
        enabled = (
            not self._window._safe_mode
            and selected
            and self._selected_duplicate_group() is not None
            and not self._window._has_active_job(ignore_identification=True)
        )
        self.play_duplicate_member_button.setEnabled(enabled)
        self.recycle_duplicate_member_button.setEnabled(enabled)
        # 0.8.58: the words follow Where removed local files go (the recovery folder by
        # default); a selected network copy always goes to the recovery folder.
        local = self._window._user_settings.local_removal_destination
        self.duplicate_safety_label.setText(duplicate_safety_text(local))
        managed_selected = (
            self._removal_destination(selected_path) == "managed_recovery"
            if selected_path is not None
            else not uses_recycle_bin(local)
        )
        if self._duplicate_recycle_action == "remove":
            self.recycle_duplicate_member_button.setText(msg.LOOK_MOVING())
        else:
            self.recycle_duplicate_member_button.setText(
                msg.LOOK_RECOVER() if managed_selected else msg.LOOK_BIN()
            )
        self.recycle_duplicate_member_button.setToolTip(
            msg.LOOK_RECOVER_HINT() if managed_selected else msg.LOOK_BIN_HELP()
        )
        self.undo_duplicate_recovery_button.setEnabled(
            not self._window._safe_mode
            and self._last_duplicate_recovery_receipt is not None
            and not self._window._has_active_job(ignore_identification=True)
        )

    @Slot()
    def _play_selected_duplicate_member(self) -> None:
        path = self._selected_duplicate_member_path()
        if path is None:
            self.exact_duplicate_status.setText(msg.LOOK_CHOOSE_PLAY())
            return
        self._window._playback_surface = "duplicates"
        self._window._desktop_playback().play(path)

    @Slot()
    def _recycle_selected_duplicate_member(self) -> None:
        if self._window._safe_mode:
            self._record_blocked_duplicate_operation(
                source_path=self._selected_duplicate_member_path() or "No file selected",
                message="Recoverable duplicate removal is disabled in Safe Mode.",
                title="Recoverable removal unavailable",
            )
            return
        path = self._selected_duplicate_member_path()
        group = self._selected_duplicate_group()
        if path is None or group is None:
            self._record_blocked_duplicate_operation(
                source_path=path or "No file selected",
                message="Select one file in the expanded duplicate group first.",
                title="Select one duplicate file",
            )
            return
        verification = msg.LOOK_UNVERIFIED()
        selected = self.duplicate_member_table.selectionModel().selectedRows()
        if selected:
            verification = self.duplicate_member_model.item(
                selected[0].row(), _DUPLICATE_MEMBER_VERIFICATION_COLUMN
            ).text()
            guidance = self.duplicate_member_model.item(
                selected[0].row(), _DUPLICATE_MEMBER_KEEP_COLUMN
            ).text()
        else:
            guidance = msg.LOOK_PLAN_NO_ADVICE()
        if not self._window.backup_controls.ensure_removal_location([path]):
            return
        expected_destination = self._removal_destination(path)
        managed_recovery = expected_destination == "managed_recovery"
        if managed_recovery:
            # 0.7.74: without walking the folder on the GUI thread; recycle() measures it.
            # 0.8.65: nor reading the disk's free space or the journals there.
            self._check_recovery_room(
                path, (path,), lambda: self._confirm_recycle(path, group, verification, guidance)
            )
            return
        self._confirm_recycle(path, group, verification, guidance)

    def _confirm_recycle(
        self, path: Path, group: DuplicateCandidateGroup, verification: str, guidance: str
    ) -> None:
        """The single removal's confirmation, once the recovery folder has room (with the
        byte evidence and keep guidance shown when it was asked for)."""

        expected_destination = self._removal_destination(path)
        managed_recovery = expected_destination == "managed_recovery"
        message = "\n\n".join(
            (
                msg.LOOK_PLAN_MANAGED() if managed_recovery else msg.LOOK_PLAN_RECYCLE(),
                str(path),
                msg.LOOK_PLAN_EVIDENCE(verification=verification),
                msg.LOOK_PLAN_ADVICE(guidance=guidance),
                msg.LOOK_PLAN_VERIFIED() if managed_recovery else msg.LOOK_PLAN_RESTORE(),
            )
        )

        def declined() -> None:
            message = "Recoverable removal cancelled · file unchanged"
            shown = msg.RECOVER_INTACT()
            self.set_duplicate_operation_status(shown)
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_remove",
                event_type="CANCELLED",
                source_path=path,
                message=message,
            )
            QMessageBox.information(self._window, msg.RECOVER_STOP(), shown)

        fingerprint_digest = group.fingerprint_digest
        controls = self._window.backup_controls

        def recycle(journal: RemovalJournal | None) -> DuplicateRecycleReceipt:
            size = path.stat().st_size
            # 0.8.64: its room goes back unless the removal left its copy in recovery.
            with BatchReservation() as room:
                try:
                    return recycle_held(journal, room, size)
                finally:
                    if journal is not None and journal.copy_recorded:
                        room.kept(1, size)

        def recycle_held(
            journal: RemovalJournal | None, room: BatchReservation, size: int
        ) -> DuplicateRecycleReceipt:
            if managed_recovery:
                backup_root = Path(cast(str, self._window._user_settings.backup_directory))
                capacity = controls.assess_recovery_capacity(
                    backup_root,
                    planned_file_count=1,
                    planned_bytes=size,
                    on_reserved=room.holder(controls.configured_spelling(backup_root), 1, size),
                )
                if not capacity.allowed:
                    raise ValueError(capacity.message)
            keeper = (
                self._window._automation_service_for_window()._duplicate_keeper(
                    fingerprint_digest, path
                )
                if self._window._user_settings.plex_playlist_carry
                else None
            )
            with self._window._playlist_carry_scope(
                [path],
                operation_kind="duplicates.recycle",
                successors=None if keeper is None else {path: keeper},
            ) as playlist_carry:
                receipt = DuplicateRecycleService(
                    self._window._session_factory,
                    local_destination=self._window._user_settings.local_removal_destination,
                ).recycle(
                    fingerprint_digest=fingerprint_digest,
                    path=path,
                    expected_destination=expected_destination,
                    journal=journal,
                    recovery_directory=(
                        Path(self._window._user_settings.backup_directory)
                        if self._window._user_settings.backup_directory
                        else None
                    ),
                )
                playlist_carry.moved(path, None)
            return receipt

        self._show_removal_preview(
            msg.LOOK_PLAN_ONE(),
            message,
            lambda: self._start_duplicate_recycle(recycle, path, action="remove"),
            declined,
        )

    def _check_recovery_room(
        self,
        source_path: Path | str,
        paths: Sequence[Path],
        go_on: Callable[[], None],
    ) -> None:
        """A removal's early check of the recovery folder (``early_recovery_capacity_later``):
        the files' sizes, the journals and the disk's free space are read off the window's
        thread (0.8.65), and the status line says so meanwhile. A refusal is recorded as before;
        ``go_on`` follows once there is room (and a low-disk warning was accepted)."""

        controls = self._window.backup_controls

        def checked(capacity: RecoveryCapacityAssessment | None, problem: str) -> None:
            if capacity is None:
                self._record_blocked_duplicate_operation(
                    source_path=source_path,
                    message=problem,
                    title="Recovery capacity could not be verified",
                )
                return
            if not capacity.allowed:
                self._record_blocked_duplicate_operation(
                    source_path=source_path,
                    message=capacity.message,
                    title="Recovery location limit reached",
                )
                return
            if controls.confirm_low_disk_warning(capacity):
                go_on()

        root = Path(cast(str, self._window._user_settings.backup_directory))
        if not controls.early_recovery_capacity_later(root, paths, checked):
            self.set_duplicate_operation_status(
                "Still checking the recovery folder for the last removal · try again in a moment"
            )
            return
        if controls.early_capacity_reading:
            self.set_duplicate_operation_status("Checking the recovery folder's free space…")

    def _start_duplicate_recycle(
        self,
        operation: Callable[[RemovalJournal | None], DuplicateRecycleReceipt],
        path: Path,
        *,
        action: Literal["remove", "undo"],
    ) -> None:
        if blocking := self._window._blocking_job_key(ignore_identification=True):
            self._record_blocked_duplicate_operation(
                source_path=path,
                message=waits_for(blocking),
                title="Duplicate operation waiting",
                transaction_kind=("duplicate_restore" if action == "undo" else "duplicate_remove"),
            )
            return
        operation_id = uuid4().hex
        transaction_kind: DuplicateRecoveryKind = (
            "duplicate_restore" if action == "undo" else "duplicate_remove"
        )
        if action == "undo" and not self._record_duplicate_operation_event(
            operation_id=operation_id,
            transaction_kind=transaction_kind,
            event_type="STARTED",
            source_path=path,
            message=f"Restoring {path.name} from the recovery folder.",
        ):
            return
        self._clear_removal_preview()
        self.recycle_job.begin(1)
        self._window.duplicates_workspace.look_alikes.steps.set_current(
            STEP_UNDO if action == "undo" else STEP_APPLY
        )
        self.recycle_job.thread = QThread(self._window)
        self._duplicate_recycle_action = action
        self._duplicate_recycle_operation_id = operation_id
        self._duplicate_recycle_operation_path = path

        def execute() -> DuplicateRecycleReceipt:
            if action == "undo":
                return operation(None)
            journal = RemovalJournal(
                DuplicateRecoveryEventStore(self._window._session_factory),
                operation_id=operation_id,
                kind="duplicate_remove",
                source=path,
                context={"batch_operation_id": operation_id},
            )
            try:
                receipt = operation(journal)
                journal.complete(receipt)
                return receipt
            except Exception as exc:
                journal.fail(str(exc) or type(exc).__name__)
                raise

        self.recycle_job.worker = FilePreflightWorker(execute)
        self.recycle_job.worker.moveToThread(self.recycle_job.thread)
        self.recycle_job.worker.finished.connect(self._on_duplicate_recycle_finished)
        self.recycle_job.worker.failed.connect(self._on_duplicate_recycle_failed)
        self.recycle_job.worker.finished.connect(self.recycle_job.worker.deleteLater)
        self.recycle_job.worker.failed.connect(self.recycle_job.worker.deleteLater)
        status = (
            f"Restoring {path.name} from the recovery folder..."
            if action == "undo"
            else f"Moving {path.name} to recoverable storage..."
        )
        self.set_duplicate_operation_status(
            status,
            detail=(
                "The file is being revalidated and copied to verified recovery before source "
                "removal. The interface remains available."
                if action == "remove"
                else "The verified recovery copy is being restored without overwriting."
            ),
        )
        self.update_duplicate_member_actions()
        thread_lifetime.start_worker(self.recycle_job.thread, self.recycle_job.worker)

    def _finish_duplicate_recycle_thread(
        self,
    ) -> tuple[bool, Literal["remove", "undo"] | None, str | None, Path | None]:
        thread = self.recycle_job.thread
        if thread is not None and thread_lifetime.release_worker(thread, self.recycle_job.worker):
            thread.deleteLater()
        self.recycle_job.thread = None
        self.recycle_job.worker = None
        self.recycle_job.release()
        action = self._duplicate_recycle_action
        operation_id = self._duplicate_recycle_operation_id
        operation_path = self._duplicate_recycle_operation_path
        self._duplicate_recycle_action = None
        self._duplicate_recycle_operation_id = None
        self._duplicate_recycle_operation_path = None
        close_after = self._window._close_after_scan
        self._window._close_after_scan = False
        self.update_duplicate_member_actions()
        if action == "remove":
            self._window.job_surface_controller.refresh_job_drawer()
        return close_after, action, operation_id, operation_path

    @Slot(object)
    def _on_duplicate_recycle_finished(self, result: object) -> None:
        elapsed = job_seconds(self.recycle_job.thread)
        close_after, action, operation_id, operation_path = self._finish_duplicate_recycle_thread()
        if not isinstance(result, DuplicateRecycleReceipt):
            message = (
                "Recycle unavailable - Windows returned no verified result; "
                "file state needs refresh"
            )
            self.set_duplicate_operation_status(msg.RECOVER_UNKNOWN())
            if operation_id is not None and operation_path is not None and action == "undo":
                self._record_duplicate_operation_event(
                    operation_id=operation_id,
                    transaction_kind=(
                        "duplicate_restore" if action == "undo" else "duplicate_remove"
                    ),
                    event_type="FAILED",
                    source_path=operation_path,
                    message=message,
                    file_may_have_changed=True,
                )
            self._window._show_operation_warning(msg.RECOVER_REMOVE_FAILED(), msg.RECOVER_UNKNOWN())
            if close_after:
                self._window.close()
            return
        self._window.inventory_model.reload()
        self._reload_duplicate_groups()
        restored_operation = self._last_duplicate_recovery_operation if action == "undo" else None
        if action == "undo":
            self._last_duplicate_recovery_receipt = None
            self._last_duplicate_recovery_operation = None
            message = (
                f"Restored {result.path.name} from the recovery folder - "
                "duplicate evidence is available again"
            )
            shown = str(msg.RECOVER_BACK(name=result.path.name))
            if result.notice:
                message = f"{message}. {result.notice}"
                shown = f"{shown} {result.notice}"
            self.set_duplicate_operation_status(shown)
        elif result.destination == "managed_recovery":
            self._last_duplicate_recovery_receipt = result
            self._last_duplicate_recovery_operation = operation_id
            group_message = (
                "duplicate group removed because only one current candidate remains"
                if result.remaining_group_members < 2
                else f"{result.remaining_group_members} candidate files remain"
            )
            message = (
                f"Moved {result.path.name} to the recovery folder - {group_message}; "
                "Undo managed removal is available"
            )
            self.set_duplicate_operation_status(_moved_copy(result, message))
        elif result.remaining_group_members < 2:
            self._last_duplicate_recovery_receipt = None
            self._last_duplicate_recovery_operation = None
            message = (
                f"Moved {result.path.name} to the Windows Recycle Bin - "
                "duplicate group removed because "
                "only one current candidate remains"
            )
            self.set_duplicate_operation_status(_moved_copy(result, message))
        else:
            self._last_duplicate_recovery_receipt = None
            self._last_duplicate_recovery_operation = None
            message = (
                f"Moved {result.path.name} to the Windows Recycle Bin - "
                f"{result.remaining_group_members} candidate files remain"
            )
            self.set_duplicate_operation_status(_moved_copy(result, message))
        if operation_id is not None and action == "undo":
            self._record_duplicate_operation_event(
                operation_id=operation_id,
                transaction_kind="duplicate_restore",
                event_type="COMPLETED",
                source_path=result.path,
                message=message,
                file_may_have_changed=True,
                details={"parent_operation_id": restored_operation},
            )
        if hasattr(self._window, "activity_controller"):
            self._window.activity_controller.mark_stale()
        self.update_duplicate_member_actions()
        self._window.duplicates_workspace.look_alikes.steps.set_current(
            STEP_UNDO if self._last_duplicate_recovery_receipt is not None else STEP_REVIEW
        )
        # 0.8.4 (part B): a completion message (with Undo for a managed removal) instead of a
        # dialog; failures keep their warnings.
        if action == "undo":
            self._window.shell.announce(
                msg.RECOVER_RESTORED(),
                result.notice or msg.RECOVER_RETURNED(name=result.path.name),
                view=self._window.shell.view_workspace(Workspace.DUPLICATES),
                elapsed_seconds=elapsed,
            )
        else:
            self._window.shell.announce(
                msg.RECOVER_REMOVED(),
                msg.RECOVER_FOLDER(name=result.path.name)
                if result.destination == "managed_recovery"
                else msg.RECOVER_BIN(name=result.path.name),
                view=self._window.shell.view_workspace(Workspace.DUPLICATES),
                undo=(
                    self.undo_last_duplicate_recovery
                    if result.destination == "managed_recovery"
                    else None
                ),
                elapsed_seconds=elapsed,
            )
        if close_after:
            self._window.close()

    @Slot(str)
    def _on_duplicate_recycle_failed(self, message: str) -> None:
        close_after, action, operation_id, operation_path = self._finish_duplicate_recycle_thread()
        safe_message = safe_status_error(message)
        title = msg.RECOVER_RESTORE_FAILED() if action == "undo" else msg.RECOVER_REMOVE_FAILED()
        if operation_id is not None and operation_path is not None and action == "undo":
            self._record_duplicate_operation_event(
                operation_id=operation_id,
                transaction_kind=("duplicate_restore" if action == "undo" else "duplicate_remove"),
                event_type="FAILED",
                source_path=operation_path,
                message=safe_message,
                file_may_have_changed=True,
            )
        self.set_duplicate_operation_status(f"{title} - {safe_message}", detail=safe_message)
        self._window._show_operation_warning(title, safe_message)
        if close_after:
            self._window.close()

    @Slot()
    def undo_last_duplicate_recovery(self) -> None:
        receipt = self._last_duplicate_recovery_receipt
        if receipt is None or receipt.destination != "managed_recovery":
            message = "No managed duplicate removal is available to Undo."
            shown = msg.RECOVER_NONE()
            self.set_duplicate_operation_status(shown)
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_restore",
                event_type="BLOCKED",
                source_path="No recovery receipt",
                message=message,
            )
            QMessageBox.warning(self._window, msg.RECOVER_UNAVAILABLE(), shown)
            return
        answer = QMessageBox.question(
            self._window,
            msg.RECOVER_TITLE(),
            f"{msg.RECOVER_QUESTION()}\n\n{receipt.path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            message = "Restore cancelled - recovery copy retained"
            shown = msg.RECOVER_RETAINED()
            self.set_duplicate_operation_status(shown)
            self._record_duplicate_operation_event(
                operation_id=uuid4().hex,
                transaction_kind="duplicate_restore",
                event_type="CANCELLED",
                source_path=receipt.path,
                message=message,
            )
            QMessageBox.information(self._window, msg.RECOVER_CANCEL(), shown)
            return

        def restore(_journal: RemovalJournal | None) -> DuplicateRecycleReceipt:
            return DuplicateRecycleService(self._window._session_factory).restore(receipt)

        self._start_duplicate_recycle(restore, receipt.path, action="undo")

    def copies_restored(self) -> None:
        """Activity can restore a whole batch without ever opening Duplicates."""

        controller = getattr(self._window, "duplicates_controller", None)
        if controller is None:
            self._copies_restored_before_open = True
        else:
            controller.refresh_after_copies_changed()

    def clear_restored_receipt(self, operation_id: str) -> None:
        """A restore from Activity can also settle the view's most recent receipt."""
        if operation_id == self._last_duplicate_recovery_operation:
            self._last_duplicate_recovery_receipt = None
            self._last_duplicate_recovery_operation = None
            self.update_duplicate_member_actions()

    def _selected_duplicate_group_digest(self) -> str | None:
        selection = self.duplicate_groups_table.selectionModel()
        row = first_selected_row(selection)
        if row is None or selected_row_count(selection) != 1:
            return None
        digest = self.duplicate_groups_model.item(row, 0).data(Qt.ItemDataRole.UserRole)
        return digest if isinstance(digest, str) else None

    @Slot()
    def _start_exact_duplicate_analysis(self) -> None:
        if blocking := self._window._blocking_job_key(ignore_identification=True):
            self.exact_duplicate_status.setText(waits_for(blocking))
            return
        selected_rows = self.duplicate_groups_table.selectionModel().selectedRows()
        if len(selected_rows) != 1:
            self.exact_duplicate_status.setText(msg.LOOK_CHOOSE_VERIFY())
            return
        digest = self._selected_duplicate_group_digest()
        if digest is None:
            self.exact_duplicate_status.setText(msg.LOOK_UNAVAILABLE())
            return
        self._clear_removal_preview()
        self._exact_duplicate_request_digest = digest
        self.exact_job.cancellation = ScanCancellationToken()
        self.exact_job.begin(None)
        self.exact_job.thread = QThread(self._window)
        self.exact_job.worker = ExactDuplicateWorker(
            # 0.8.62 (T0994): the files Duplicates leaves out are never hashed or grouped.
            ExactDuplicateAnalysisService.for_settings(
                self._window._session_factory, self._window._user_settings
            ),
            digest,
            self.exact_job.cancellation,
        )
        self.exact_job.worker.moveToThread(self.exact_job.thread)
        self.exact_job.worker.finished.connect(self._on_exact_duplicate_finished)
        self.exact_job.worker.failed.connect(self._on_exact_duplicate_failed)
        self.exact_job.worker.finished.connect(self.exact_job.thread.quit)
        self.exact_job.worker.failed.connect(self.exact_job.thread.quit)
        self.exact_job.worker.finished.connect(self.exact_job.worker.deleteLater)
        self.exact_job.worker.failed.connect(self.exact_job.worker.deleteLater)
        self.exact_job.thread.finished.connect(self._on_exact_duplicate_thread_finished)
        self.exact_job.thread.finished.connect(self.exact_job.thread.deleteLater)
        self.verify_exact_duplicates_button.setEnabled(False)
        self._window.cancel_button.setText(msg.LOOK_CANCEL())
        self._window.cancel_button.setAccessibleName(msg.LOOK_CANCEL_NAME())
        self._window.cancel_button.setToolTip(msg.LOOK_CANCEL_HINT())
        self._window.cancel_button.setEnabled(True)
        self.exact_duplicate_status.setText(msg.LOOK_VERIFYING())
        thread_lifetime.start_worker(self.exact_job.thread, self.exact_job.worker)

    @Slot(object)
    def _on_exact_duplicate_finished(self, result: object) -> None:
        if not isinstance(result, ExactDuplicateAnalysis):
            self._on_exact_duplicate_failed("Exact-byte worker returned an invalid result.")
            return
        if (
            self._exact_duplicate_request_digest != result.fingerprint_digest
            or self._selected_duplicate_group_digest() != result.fingerprint_digest
        ):
            self.exact_duplicate_model.removeRows(0, self.exact_duplicate_model.rowCount())
            self._window.duplicates_workspace.look_alikes.fit_evidence_tables()
            self.exact_duplicate_status.setText(msg.LOOK_CHANGED())
            self.exact_duplicate_status.setToolTip("")
            self._window.cancel_button.setEnabled(False)
            self._window._configure_cancel_action(fingerprinting=False)
            return
        self.exact_duplicate_model.removeRows(0, self.exact_duplicate_model.rowCount())
        exact_by_path = {
            path: group.sha256_digest for group in result.exact_groups for path in group.members
        }
        stale_paths = set(result.stale_paths)
        unavailable_paths = set(result.unavailable_paths)
        left_out_paths = set(result.left_out_video_paths)
        for member_row_index in range(self.duplicate_member_model.rowCount()):
            raw_path = self.duplicate_member_model.item(member_row_index, 0).data(
                Qt.ItemDataRole.UserRole
            )
            if not isinstance(raw_path, str):
                continue
            path = Path(raw_path)
            if path in exact_by_path:
                state = msg.LOOK_EXACT(digest=exact_by_path[path][:12])
            elif path in stale_paths:
                state = msg.LOOK_STALE()
            elif path in unavailable_paths:
                state = msg.LOOK_ABSENT()
            elif path in left_out_paths:
                state = msg.LOOK_EXCLUDED()
            else:
                state = msg.LOOK_DIFFERENT()
            self.duplicate_member_model.item(
                member_row_index, _DUPLICATE_MEMBER_VERIFICATION_COLUMN
            ).setText(state)
        for group in result.exact_groups:
            row = (
                QStandardItem(str(len(group.members))),
                QStandardItem(f"{group.sha256_digest[:16]}…"),
                QStandardItem(str(group.size_bytes)),
                QStandardItem("\n".join(str(path) for path in group.members)),
            )
            for item in row:
                item.setEditable(False)
            self.exact_duplicate_model.appendRow(list(row))
        self._window.duplicates_workspace.look_alikes.fit_evidence_tables()
        if result.cancelled:
            summary = msg.LOOK_PLAN_STOP(n=result.hashed_members)
        else:
            if result.exact_groups:
                summary = msg.LOOK_PLAN_MATCHES(
                    n=len(result.exact_groups),
                    done=result.hashed_members,
                    total=result.total_candidates,
                )
            else:
                summary = msg.LOOK_PLAN_NONE(
                    done=result.hashed_members, total=result.total_candidates
                )
            if result.stale_paths or result.unavailable_paths:
                summary += msg.LOOK_PLAN_EXCEPTIONS(
                    stale=str(len(result.stale_paths)),
                    unavailable=str(len(result.unavailable_paths)),
                )
        self.exact_duplicate_status.setText(summary)
        selected_rows = self.duplicate_groups_table.selectionModel().selectedRows()
        if len(selected_rows) == 1:
            self.duplicate_groups_model.item(selected_rows[0].row(), 4).setText(summary)
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot(str)
    def _on_exact_duplicate_failed(self, message: str) -> None:
        if self._exact_duplicate_request_digest != self._selected_duplicate_group_digest():
            self.exact_duplicate_model.removeRows(0, self.exact_duplicate_model.rowCount())
            self._window.duplicates_workspace.look_alikes.fit_evidence_tables()
            self.exact_duplicate_status.setText(msg.LOOK_CHANGED())
            self.exact_duplicate_status.setToolTip("")
            self._window.cancel_button.setEnabled(False)
            self._window._configure_cancel_action(fingerprinting=False)
            return
        self.exact_duplicate_status.setText(msg.LOOK_FAILED())
        self.exact_duplicate_status.setToolTip(safe_status_error(message))
        self._window.cancel_button.setEnabled(False)
        self._window._configure_cancel_action(fingerprinting=False)

    @Slot()
    def _on_exact_duplicate_thread_finished(self) -> None:
        close_after_job = self._window._close_after_scan
        self.exact_job.release()
        self._exact_duplicate_request_digest = None
        self._window._close_after_scan = False
        if close_after_job:
            self._window.close()
        else:
            self._window.library_actions_controller.update_library_actions()
            self._update_exact_duplicate_action()
