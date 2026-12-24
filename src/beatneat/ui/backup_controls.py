"""Settings > Safety's backups and recovery capacity.

``BackupControls`` runs the Safety tab's backup and recovery-space tools:

* **Backup retention.** The dry run of what retention would prune (``_read_backup_plans``, off the
  GUI thread), its review, and a confirmed prune; **Clear all backups…** with its preview and its
  clear, one long job (``clear_job``, key ``backup_clear``).
* **Clear all backups: Start, Pause, Continue and Cancel (0.8.62).** Its preview checks the
  backup folders of one page (up to 10,000 transactions; about 77 s on a 300,000-track sandbox,
  of which 72 s read the write journals) and its clear removes their files (30,000 files in 15 s
  on a local disk, longer on a network share). Pause holds before the next backup folder (the
  preview) or between two transactions' backups (the clear), and keeps on disk exactly what is
  left (``ui/durable_job``): the folders not checked yet with those checked, or the folders not
  cleared yet. After a restart the job shows paused in the activity strip, and Clear all
  backups asks Continue or Start over. Continue checks what is left again and, for the clear,
  asks you to confirm it again: a confirmation is never renewed silently. Cancel asks first and
  forgets the rest; backups already cleared stay cleared (in the Recycle Bin when that is the
  destination). Closing the window pauses the clear the same way.
* **The retention dry run: Start, Pause, Continue and Cancel (0.8.62).** Review eligible
  backups… is a long job too (``retention_job``, key ``backup_retention``): measured on the
  production snapshot, its journal read took 17-20 s (241,433 transactions) and one page of
  10,000 folders 3-4 s more from a local disk. Pause holds before the next backup folder and
  keeps the folders checked and those left on disk; after a restart Review eligible backups asks
  Continue or Start over; Continue reads the journal again (so the plan is current) and checks
  only the folders left, giving the plan an uninterrupted dry run gives. Cancel asks first and
  forgets it; the dry run changes nothing. The confirmed prune that follows is one step
  (``preview_job``) and asks as before.
* **Current backup usage.** A walk of the recovery folder off the GUI thread (cancelled when the
  window goes), remembered per folder and shown with its age.
* **Recovery capacity.** The recovery limit controls (follow the proposed limit or set one), the
  early capacity check before a write and the low-disk warning a write asks about.
* **Free recovery space…** (0.8.x unreleased, part H): the dialog that removes the backups of
  older changes, a page at a time, with a preview and a confirmation
  (``ui/free_recovery_space.py``).
* **Clear interrupted-stage copies…** (0.8.37, part LA): the dialog that clears the incomplete
  copies startup recovery set aside, with a preview and a confirmation
  (``ui/interrupted_stage_dialog.py``).

Nothing here writes a media file; pruning and clearing touch only BeatNeat's own backups.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from PySide6.QtCore import QObject, QThread, QTimer, Slot
from PySide6.QtWidgets import QFileDialog, QMessageBox
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.backup_retention import (
    BackupClearPlan,
    BackupClearResult,
    BackupRetentionEntry,
    BackupRetentionError,
    BackupRetentionPlan,
    BackupRetentionResult,
    BackupRetentionService,
    entry_document,
    entry_from_document,
    kept_for_interrupted_words,
)
from beatneat.application.duplicate_recycle import removal_destination
from beatneat.application.job_checkpoints import (
    JobCheckpoint,
    JobCheckpointStore,
    make_checkpoint,
)
from beatneat.application.recovery_capacity import (
    RECOVERY_USAGE_CACHE_SECONDS,
    RecoveryCapacityAssessment,
    RecoveryCapacityError,
    RecoveryUsageCancelled,
    RecoveryUsageMeasurement,
    assess_recovery_capacity_for,
    evaluate_recovery_capacity,
    measure_recovery_usage,
    recovery_disk_space,
    recovery_figures,
    recovery_figures_age,
    recovery_root_key,
    recovery_walk_counts,
    recovery_walk_in_flight,
    warm_recovery_usage,
)
from beatneat.application.recovery_usage import measurement_is_current, recovery_journal_mark
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.repositories import RootRepository
from beatneat.filesystem.path_identity import absolute_path_spelling
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import MaintenanceWorker, ScanCancellationToken
from beatneat.ui.durable_job import DurableJob, checkpoint_store
from beatneat.ui.home_health import age_words
from beatneat.ui.home_running import _unit
from beatneat.ui.job_choices import guard_start
from beatneat.ui.recovery_count import RecoveryCountStop, stopped_text
from beatneat.ui.removal_recovery import choose_recovery_location, recovery_limit_text
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, safe_status_error
from beatneat.ui.write_dialog import WriteConfirmationDialog, WriteDialogSpec

if TYPE_CHECKING:
    from beatneat.ui.free_recovery_space import FreeRecoverySpaceDialog
    from beatneat.ui.interrupted_stage_dialog import InterruptedStageDialog
    from beatneat.ui.main_window import MainWindow


@dataclass(frozen=True, slots=True)
class _EarlyCapacityRead:
    """What the check before a removal's confirmation reads (0.8.65, off the window's thread:
    ``early_recovery_capacity_later``): the planned files and bytes, the write journals' mark
    when ``measured`` (the background measurement then) is of the folder (``None``: not read, or
    unreadable), and the disk's size and free space."""

    planned_file_count: int
    planned_bytes: int
    journal_mark: tuple[int, ...] | None
    disk_total: int
    disk_free: int
    measured: RecoveryUsageMeasurement | None


@dataclass(frozen=True, slots=True)
class _UsageWalk:
    """A background measurement and the write journals' mark read after its walk ended
    (``None``: unreadable), so the GUI thread never reads the mark itself (0.8.61)."""

    measurement: RecoveryUsageMeasurement
    mark_after: tuple[int, ...] | None


@dataclass(frozen=True, slots=True)
class _UsageStopped:
    """Keep the reason for this walk across TaskRunner's text-only error boundary."""

    reason: str


@dataclass(frozen=True, slots=True)
class _BackupPlanReview:
    """A retention dry run or a Clear All preview, read off the GUI thread (0.7.80).

    ``error`` is the refusal of the preview (the plan is then ``None``).
    """

    kind: Literal["retention", "clear"]
    root: Path
    plan: BackupRetentionPlan | None = None
    clear_plan: BackupClearPlan | None = None
    error: str | None = None
    # 0.8.62: the paused Clear all backups this preview continues (None: a fresh one).
    continuing: JobCheckpoint | None = None
    # 0.8.62 (T0991): the retention dry run found nothing eligible and paused in its second
    # preview (what Clear All could retire, for the status line).
    status_paused: bool = False


_BACKUP_PREVIEW_ERRORS = (BackupRetentionError, OSError, RuntimeError, ValueError)
CLEAR_JOB_KEY = "backup_clear"
_CLEAR_LABEL = "Clearing all backups"
_PREVIEW_UNIT = "backup folders"
_CLEAR_UNIT = "files"
# 0.8.62: Clear all backups' Pause, Continue and Cancel (see the module).
CLEAR_CONTROLS = JobControls(
    pause=True,
    stop=True,
    continue_after_stop=True,
    pause_note=(
        "Pause before the next backup folder (the preview) or between two transactions' backups "
        "(the clear). What is cleared stays cleared and the rest is kept on disk; Continue "
        "checks it again and asks you to confirm it."
    ),
    stop_note=(
        "End before the next backup folder or between two transactions' backups (it asks "
        "first) and forget the rest: the backups already cleared stay cleared, in the Recycle "
        "Bin when that is where they go."
    ),
    continue_note=(
        "Check the backups left again and confirm them: Continue never clears without a new "
        "confirmation."
    ),
)


RETENTION_JOB_KEY = "backup_retention"
_RETENTION_LABEL = "Reviewing eligible backups"
# 0.8.62: the retention dry run's Pause, Continue and Cancel. Measured on the production
# snapshot (241,433 transactions): the journal read takes 17-20 s and one full page's folders
# (10,000) 3-4 s more from a local disk, longer on a network share.
RETENTION_CONTROLS = JobControls(
    pause=True,
    stop=True,
    continue_after_stop=True,
    pause_note=(
        "Pause before the next backup folder (after the transaction journal is read). The "
        "folders checked are kept on disk; Continue reads the journal again, so the review is "
        "current, and checks only the folders left. Nothing is removed by the review."
    ),
    stop_note=(
        "End before the next backup folder (it asks first) and forget the folders checked. The "
        "review changes nothing, so nothing needs undoing."
    ),
    continue_note=(
        "Read the journal again and check only the backup folders left; the prune still asks "
        "you to confirm its exact plan."
    ),
)


@dataclass(frozen=True, slots=True)
class _ClearPreview:
    """What a Clear all backups preview reads: the folders to keep to and those checked."""

    only: tuple[Path, ...] | None = None
    scanned: tuple[BackupRetentionEntry, ...] = ()


def _interrupted_note(plan: BackupClearPlan) -> str:
    """The end of a status line: the backups an interrupted change keeps (0.8.67)."""

    words = kept_for_interrupted_words(plan.kept_for_interrupted)
    return f" · {words}" if words else ""


def _keep_paused_preview(
    store: JobCheckpointStore,
    root: Path,
    plan: BackupClearPlan,
    continuing: JobCheckpoint | None,
    seconds: float,
) -> JobCheckpoint:
    """A paused preview's page on disk (0.8.62): the folders still to check and those
    checked (written by the preview's own thread, so closing the window keeps it too)."""

    details = {} if continuing is None else dict(continuing.details)
    checkpoint = make_checkpoint(
        CLEAR_JOB_KEY,
        plan.unchecked,
        total=len(plan.unchecked) + len(plan.entries),
        unit=_PREVIEW_UNIT,
        label=_CLEAR_LABEL,
        active_seconds=seconds,
        details={
            "stage": "preview",
            "root": str(root),
            "scanned": [entry_document(entry) for entry in plan.entries],
            "files_total": details.get("files_total"),
            "files_done": details.get("files_done"),
        },
    )
    store.save(checkpoint)
    return checkpoint


def _keep_paused_retention(
    store: JobCheckpointStore,
    root: Path,
    plan: BackupRetentionPlan,
    seconds: float,
) -> JobCheckpoint:
    """A paused retention dry run's page on disk (0.8.62): the folders still to check and those
    checked, with the retention it used (written by the dry run's own thread, so closing the
    window keeps it too)."""

    checkpoint = make_checkpoint(
        RETENTION_JOB_KEY,
        plan.unchecked,
        total=len(plan.unchecked) + len(plan.entries),
        unit=_PREVIEW_UNIT,
        label=_RETENTION_LABEL,
        active_seconds=seconds,
        details={
            "stage": "retention",
            "root": str(root),
            "retention_days": plan.retention_days,
            "scope": plan.scope,
            "scanned": [entry_document(entry) for entry in plan.entries],
        },
    )
    store.save(checkpoint)
    return checkpoint


def _keep_paused_status(
    store: JobCheckpointStore,
    root: Path,
    plan: BackupRetentionPlan,
    clear_plan: BackupClearPlan,
    seconds: float,
) -> JobCheckpoint:
    """0.8.62 (T0991): a retention dry run that found nothing eligible and paused in its second
    preview (what Clear All could retire, for the status line): the folders of that preview
    still to check and those checked. Continue reads the journal again; while nothing is
    eligible it goes on with this preview's folders left, so the status says what a dry run
    that never paused says."""

    checkpoint = make_checkpoint(
        RETENTION_JOB_KEY,
        clear_plan.unchecked,
        total=len(clear_plan.unchecked) + len(clear_plan.entries),
        unit=_PREVIEW_UNIT,
        label=_RETENTION_LABEL,
        active_seconds=seconds,
        details={
            "stage": "status",
            "root": str(root),
            "retention_days": plan.retention_days,
            "scope": plan.scope,
            "scanned": [],
            "status_scanned": [entry_document(entry) for entry in clear_plan.entries],
        },
    )
    store.save(checkpoint)
    return checkpoint


def _read_backup_plans(
    session_factory: SessionFactory,
    kind: Literal["retention", "clear"],
    root: Path,
    retention_days: int,
    *,
    token: ScanCancellationToken | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    preview: _ClearPreview | None = None,
    keep: Callable[[BackupClearPlan], JobCheckpoint | None] | None = None,
    continuing: JobCheckpoint | None = None,
    keep_retention: Callable[[BackupRetentionPlan], JobCheckpoint | None] | None = None,
    status: _ClearPreview | None = None,
    keep_status: (
        Callable[[BackupRetentionPlan, BackupClearPlan], JobCheckpoint | None] | None
    ) = None,
) -> _BackupPlanReview:
    """Settings > Safety's dry runs (the journals, then a walk of each planned directory).

    0.8.62: Clear all backups' preview and the retention dry run pause before the next folder
    (``token``), report the folders checked (``progress``), go on from a paused job's folders
    (``preview``) and keep a paused page on disk (``keep``, ``keep_retention``). T0991: a
    retention dry run that finds nothing eligible runs a second preview for its status line
    (what Clear All could retire); it pauses and reports the same way (``status`` continues a
    paused one, ``keep_status`` keeps it)."""

    service = BackupRetentionService(session_factory)
    if kind == "clear":
        chosen = preview or _ClearPreview()

        def checked(done: int, total: int) -> None:
            if progress is not None:
                progress(done, total, "Backup folders checked.")

        try:
            clear_plan = service.preview_clear(
                backup_root=root,
                should_stop=None if token is None else token.is_cancelled,
                progress=checked,
                only=chosen.only,
                scanned=chosen.scanned,
            )
        except _BACKUP_PREVIEW_ERRORS as exc:
            return _BackupPlanReview(
                kind, root, error=str(exc) or type(exc).__name__, continuing=continuing
            )
        if (
            clear_plan.paused
            and keep is not None
            and (token is None or not token.discard_requested)
        ):
            keep(clear_plan)
        return _BackupPlanReview(kind, root, clear_plan=clear_plan, continuing=continuing)

    def folders_checked(done: int, total: int) -> None:
        if progress is not None:
            progress(done, total, "Backup folders checked.")

    try:
        plan = service.preview(
            backup_root=root,
            retention_days=retention_days,
            should_stop=None if token is None else token.is_cancelled,
            progress=folders_checked,
            scanned=() if preview is None else preview.scanned,
        )
    except _BACKUP_PREVIEW_ERRORS as exc:
        return _BackupPlanReview(
            kind, root, error=str(exc) or type(exc).__name__, continuing=continuing
        )
    if plan.paused:
        if keep_retention is not None and (token is None or not token.discard_requested):
            keep_retention(plan)
        return _BackupPlanReview(kind, root, plan=plan, continuing=continuing)
    if plan.entries or (token is not None and token.is_cancelled()):
        return _BackupPlanReview(kind, root, plan=plan, continuing=continuing)
    chosen_status = status or _ClearPreview()
    try:
        # Nothing expired: the status names what Clear All could retire instead. T0991: this
        # second preview is part of the job too (its Pause, Cancel and progress).
        clear_plan = service.preview_clear(
            backup_root=root,
            should_stop=None if token is None else token.is_cancelled,
            progress=folders_checked,
            only=chosen_status.only,
            scanned=chosen_status.scanned,
        )
    except _BACKUP_PREVIEW_ERRORS:
        return _BackupPlanReview(kind, root, plan=plan, continuing=continuing)
    if clear_plan.paused:
        if keep_status is not None and (token is None or not token.discard_requested):
            keep_status(plan, clear_plan)
        return _BackupPlanReview(
            kind, root, plan=plan, clear_plan=clear_plan, continuing=continuing, status_paused=True
        )
    return _BackupPlanReview(kind, root, plan=plan, clear_plan=clear_plan)


class BackupControls(JobController):
    """Runs Settings > Safety's backup retention, usage and recovery capacity tools."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.33: the folder a Review visit last asked to warm, and when (time.monotonic).
        self._recovery_warmed_at: tuple[Path, float] | None = None
        # 0.8.63: when this window's counts of the recovery folder stop (the window closing, a
        # deploy beginning: ui/recovery_count.py).
        database = database_path_of(window._session_factory)
        self.count_stop = RecoveryCountStop(
            lambda: self._window._background_task_cancellation.is_cancelled(),
            None if database is None else database.parent,
        )
        self._count_shown_root: Path | None = None
        self._count_status_timer = QTimer(self)
        self._count_status_timer.setInterval(1_000)
        self._count_status_timer.timeout.connect(self._show_count_so_far)
        self._backup_usage_runner = TaskRunner(self._window)
        self._backup_usage_runner.succeeded.connect(self._on_backup_usage_measured)
        self._backup_usage_runner.failed.connect(self._on_backup_usage_failed)
        self._backup_usage_runner.busy_changed.connect(self._on_backup_usage_runner_busy)
        self._backup_usage_measurement: RecoveryUsageMeasurement | None = None
        self._backup_usage_measured_at: datetime | None = None
        self._backup_usage_requested: Path | None = None
        self._backup_usage_running_key: str | None = None
        # 0.8.61: a measurement of the same folder was asked for while it was walked.
        self._backup_usage_recheck = False
        # 0.8.61: the journals' mark read in the background after the last walk ended, and a
        # runner that reads it for a Settings visit (never on the GUI thread).
        self._backup_usage_mark_after: tuple[int, ...] | None = None
        self._backup_mark_runner = TaskRunner(self._window)
        self._backup_mark_runner.succeeded.connect(self._on_backup_mark_read)
        self._backup_mark_runner.failed.connect(lambda _phase, _message: self._mark_read_ended())
        self._backup_mark_wanted: Path | None = None
        self._backup_mark_strict = False
        # 0.8.65: the check before a removal's confirmation reads the files' sizes, the
        # journals and the disk's free space off the GUI thread (``early_recovery_capacity_later``).
        self._early_capacity_runner = TaskRunner(self._window)
        self._early_capacity_runner.succeeded.connect(self._on_early_capacity_read)
        self._early_capacity_runner.failed.connect(self._on_early_capacity_failed)
        self._early_capacity_wanted: (
            tuple[Path, Callable[[RecoveryCapacityAssessment | None, str], None]] | None
        ) = None
        # 0.7.80: Settings > Safety's dry runs (and a confirmed prune) off the GUI thread.
        self._backup_plan_runner = TaskRunner(self._window)
        self._backup_plan_runner.succeeded.connect(self._on_backup_plan_ready)
        self._backup_plan_runner.failed.connect(self._on_backup_plan_failed)
        self._backup_plan_runner.busy_changed.connect(self._update_backup_plan_actions)
        # 0.8.23: the dry run of Clear all backups (a walk of the recovery folder) on
        # the job base (the activity strip and a bar under Settings' backup status).
        self.preview_job: WindowJob[QObject] = WindowJob(
            "backup_preview",
            label="Pruning the reviewed backups",
            # 0.8.62: the confirmed prune only; the retention dry run is ``retention_job`` and
            # Clear all backups is ``clear_job``.
            busy=lambda: (
                self._backup_plan_runner.busy and self._backup_plan_runner.phase == "prune"
            ),
            controls=JobControls(
                pause_note=(
                    "The prune removes the exact files of the plan you confirmed, checked once "
                    "more first; it can't hold part-way."
                ),
                stop_note=(
                    "The prune removes the exact files of the plan you confirmed; it can't be "
                    "cancelled part-way. Review eligible backups again to see what is left."
                ),
            ),
        )
        register = getattr(self._window, "register_tool_job", None)
        if callable(register):
            register(self.preview_job)
        # 0.8.62: Clear all backups, its preview and its clear, with Pause kept on disk.
        self.clear_job: WindowJob[QObject] = WindowJob(
            CLEAR_JOB_KEY,
            closing_status="Pausing Clear all backups before exit...",
            disables_cancel_button=False,
            label=_CLEAR_LABEL,
            unit=_PREVIEW_UNIT,
            controls=CLEAR_CONTROLS,
            busy=lambda: (
                self._backup_plan_runner.busy and self._backup_plan_runner.phase == "clear"
            ),
            on_stop=self._stop_clear,
        )
        self.clear_durable = DurableJob(
            self.clear_job,
            checkpoint_store(self._window),
            start_rest=self._continue_clear,
            shown=self._clear_shown,
        )
        self._clear_token: ScanCancellationToken | None = None
        self._clear_preview_started = 0.0
        self._clear_preview_seconds = 0.0
        self._clear_root: Path | None = None
        self._clear_destination: Literal["recycle_bin", "permanent"] = "permanent"
        self._clear_entries = 0
        # 0.8.62: the retention dry run ("Review eligible backups…") with Pause kept on disk.
        self.retention_job: WindowJob[QObject] = WindowJob(
            RETENTION_JOB_KEY,
            closing_status="Pausing the backup review before exit...",
            disables_cancel_button=False,
            label=_RETENTION_LABEL,
            unit=_PREVIEW_UNIT,
            controls=RETENTION_CONTROLS,
            busy=lambda: (
                self._backup_plan_runner.busy and self._backup_plan_runner.phase == "retention"
            ),
            on_stop=self._stop_retention,
        )
        self.retention_durable = DurableJob(
            self.retention_job,
            checkpoint_store(self._window),
            start_rest=self._continue_retention,
        )
        self._retention_token: ScanCancellationToken | None = None
        self._backup_plan_runner.progress.connect(self._on_clear_preview_progress)
        # 0.8.x (unreleased; part H): the open Free recovery space… dialog, if any.
        self.free_space_dialog: FreeRecoverySpaceDialog | None = None
        # 0.8.37 (part LA): the open Clear interrupted-stage copies… dialog, if any.
        self.interrupted_stage_dialog: InterruptedStageDialog | None = None
        self.restore_paused_clear()
        self.restore_paused_retention()

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.clear_job, self.retention_job)

    # ---- the retention dry run: Pause, Continue and Cancel (0.8.62) ---------------------------

    def restore_paused_retention(self) -> JobCheckpoint | None:
        """Once the window is built: a retention dry run an earlier session paused shows paused
        at its position (activity strip, Settings' backup status)."""

        saved = self.retention_durable.restore()
        if saved is not None:
            QTimer.singleShot(0, self, self._show_paused_retention)
        return saved

    def _show_paused_retention(self) -> None:
        saved = self.retention_durable.saved
        if saved is not None and self.retention_job.state == "stopped":
            self._retention_status(self._paused_retention_words(saved))

    def _retention_status(self, text: str) -> None:
        controls = getattr(self._window, "settings_controls", None)
        status = getattr(controls, "backup_retention_status", None)
        if status is not None:
            status.setText(text)

    @staticmethod
    def _paused_retention_words(saved: JobCheckpoint) -> str:
        return msg.RECOVERY_BACKUP_PAUSED(done=saved.done, total=saved.total)

    def _stop_retention(self) -> None:
        """Pause or Cancel: the dry run ends before its next backup folder."""

        token = self._retention_token
        if token is not None:
            token.request_cancel()

    def _begin_retention(self) -> ScanCancellationToken:
        token = ScanCancellationToken()
        self._retention_token = token
        self.retention_job.cancellation = token
        self.retention_job.unit = _PREVIEW_UNIT
        self.retention_job.label = _RETENTION_LABEL
        # Counting while the journal is read; then "N of M backup folders done".
        self.retention_job.begin(None)
        return token

    def _retention_keeper(
        self, root: Path, continuing: JobCheckpoint | None
    ) -> Callable[[BackupRetentionPlan], JobCheckpoint | None]:
        """What a paused dry run's own thread calls: keep its page on disk."""

        store = self.retention_durable.store
        started = time.monotonic()
        earlier = 0.0 if continuing is None else continuing.active_seconds

        def keep(plan: BackupRetentionPlan) -> JobCheckpoint | None:
            return _keep_paused_retention(store, root, plan, earlier + time.monotonic() - started)

        return keep

    def _status_keeper(
        self, root: Path, continuing: JobCheckpoint | None
    ) -> Callable[[BackupRetentionPlan, BackupClearPlan], JobCheckpoint | None]:
        """T0991: what a dry run paused in its second preview calls (its own thread)."""

        store = self.retention_durable.store
        started = time.monotonic()
        earlier = 0.0 if continuing is None else continuing.active_seconds

        def keep(plan: BackupRetentionPlan, clear_plan: BackupClearPlan) -> JobCheckpoint | None:
            return _keep_paused_status(
                store, root, plan, clear_plan, earlier + time.monotonic() - started
            )

        return keep

    def _continue_retention(self, saved: JobCheckpoint) -> bool:
        """Continue a paused dry run: read the journal again and check only the folders left
        (the folders checked come from the checkpoint)."""

        root_value = self._window.settings_controls.backup_directory_setting.text().strip()
        root = Path(str(saved.details.get("root") or ""))
        days = self._window.settings_controls.backup_retention_setting.value()
        if not root_value or recovery_root_key(Path(root_value)) != recovery_root_key(root):
            self._retention_status(
                "Review eligible backups stays paused · the backup folder changed since it "
                "paused; Start over reviews the new folder"
            )
            return False
        if days != saved.details.get("retention_days"):
            self._retention_status(
                "Review eligible backups stays paused · Retention (days) changed since it "
                "paused; Start over reviews with the new setting"
            )
            return False
        if self._backup_plan_runner.busy or self.clear_job.thread is not None:
            self._retention_status("A backup review is still running · wait for it to finish")
            return False
        scanned = tuple(
            entry
            for entry in (entry_from_document(item) for item in saved.details.get("scanned") or ())
            if entry is not None
        )
        status: _ClearPreview | None = None
        if saved.details.get("stage") == "status":
            # T0991: paused in the second preview. The journal is read again (the review is
            # current); while nothing is eligible, the second preview goes on with its folders
            # left, those it checked taken from the checkpoint.
            checked = tuple(
                entry
                for entry in (
                    entry_from_document(item) for item in saved.details.get("status_scanned") or ()
                )
                if entry is not None
            )
            status = _ClearPreview(
                only=(*saved.paths(), *(entry.path for entry in checked)), scanned=checked
            )
        self._start_backup_plan_review(
            "retention",
            root,
            preview=_ClearPreview(scanned=scanned),
            continuing=saved,
            status=status,
        )
        return True

    def _settle_retention(self) -> bool:
        """The dry run ended (its plan arrived): True when a Cancel ended it."""

        job = self.retention_job
        cancelled = job.cancel_requested
        job.cancellation = None
        self._retention_token = None
        job.release()
        return cancelled

    # ---- Clear all backups: Pause, Continue and Cancel (0.8.62) -------------------------------

    def _clear_shown(self, saved: JobCheckpoint) -> tuple[int | None, int]:
        """What a paused clear's line counts: the files of its whole scope (a paused preview:
        the folders of its page)."""

        details = saved.details
        total, done = details.get("files_total"), details.get("files_done")
        if details.get("stage") == "clear" and isinstance(total, int) and isinstance(done, int):
            return total, done
        return saved.total, saved.done

    def restore_paused_clear(self) -> JobCheckpoint | None:
        """Once the window is built: a Clear all backups an earlier session paused shows paused
        at its position (activity strip, Settings' backup status)."""

        saved = self.clear_durable.restore()
        if saved is not None:
            self._hold_paused(saved)
            # Settings' status line is built after this controller: say it once it exists.
            QTimer.singleShot(0, self, self._show_paused_status)
        return saved

    def _show_paused_status(self) -> None:
        saved = self.clear_durable.saved
        if saved is not None and self.clear_job.state == "stopped":
            self._hold_paused(saved)

    def _hold_paused(self, saved: JobCheckpoint) -> None:
        self.clear_job.unit = saved.unit
        self.clear_durable.hold(saved)
        controls = getattr(self._window, "settings_controls", None)
        status = getattr(controls, "backup_retention_status", None)
        if status is not None:
            status.setText(self._paused_words(saved))

    def _paused_words(self, saved: JobCheckpoint) -> str:
        total, done = self._clear_shown(saved)
        unit = _unit(saved.unit)
        scope = (
            msg.RECOVERY_BACKUP_SCOPE(done=done, total=total, unit=unit)
            if total
            else msg.RECOVERY_BACKUP_SCOPE_ONLY(done=done, unit=unit)
        )
        if saved.details.get("stage") == "clear":
            return msg.RECOVERY_BACKUP_CLEAR(scope=scope, left=saved.left)
        return msg.RECOVERY_BACKUP_PREVIEW(scope=scope)

    def _stop_clear(self) -> None:
        """Pause or Cancel: the preview ends before its next folder, the clear between two
        transactions' backups (``WindowJob.on_stop``)."""

        token = self._clear_token
        if token is not None:
            token.request_cancel()

    def _continue_clear(self, saved: JobCheckpoint) -> bool:
        """Continue a paused Clear all backups: check what is left again (a paused clear then
        asks for a new confirmation of exactly those backups)."""

        root_value = self._window.settings_controls.backup_directory_setting.text().strip()
        root = Path(str(saved.details.get("root") or ""))
        if not root_value or recovery_root_key(Path(root_value)) != recovery_root_key(root):
            self._window.settings_controls.backup_retention_status.setText(
                "Clear all backups stays paused · the backup folder changed since it paused; "
                "Start over clears the new folder"
            )
            return False
        if self._backup_plan_runner.busy or self.clear_job.thread is not None:
            self._window.settings_controls.backup_retention_status.setText(
                "A backup review is still running · wait for it to finish"
            )
            return False
        if saved.details.get("stage") == "clear":
            preview = _ClearPreview(only=saved.paths())
        else:
            scanned = tuple(
                entry
                for entry in (
                    entry_from_document(item) for item in saved.details.get("scanned") or ()
                )
                if entry is not None
            )
            preview = _ClearPreview(
                only=(*saved.paths(), *(entry.path for entry in scanned)), scanned=scanned
            )
        self._start_backup_plan_review("clear", root, preview=preview, continuing=saved)
        return True

    def _begin_clear_preview(self, continuing: JobCheckpoint | None) -> ScanCancellationToken:
        token = ScanCancellationToken()
        self._clear_token = token
        self.clear_job.cancellation = token
        self.clear_job.unit = _PREVIEW_UNIT
        self.clear_job.label = _CLEAR_LABEL
        # A continued preview counts its page again: the folders already checked are taken
        # from the checkpoint at once, then the rest are checked.
        del continuing
        self.clear_job.begin(None)
        self._clear_preview_started = time.monotonic()
        return token

    @Slot(str, int, int, str)
    def _on_clear_preview_progress(self, phase: str, done: int, total: int, _label: str) -> None:
        if phase == "prune":
            self.preview_job.advance(done, total if total > 0 else None)
        if phase == "clear" and self.clear_job.state in {"running", "stopping", "cancelling"}:
            self.clear_job.advance(done, total if total > 0 else None)
        if phase == "retention" and self.retention_job.state in {
            "running",
            "stopping",
            "cancelling",
        }:
            self.retention_job.advance(done, total if total > 0 else None)

    def _end_clear_preview(self) -> None:
        """The preview ended (its plan arrived): the job holds its worker no more."""

        self.clear_job.cancellation = None
        self._clear_token = None
        self._clear_preview_seconds = (
            self.clear_job.progress.elapsed_seconds() if self.clear_job.progress.started else 0.0
        )

    def shutdown(self) -> None:
        """The window is closing: a Clear all backups preview pauses before its next folder;
        its own thread keeps the page on disk (a clear is paused by the close loop). 0.8.63: a
        count of the recovery folder stops at its next folder (a walk in a child process is
        ended), and none starts any more."""

        self.count_stop.stop()
        self._count_status_timer.stop()
        # 0.8.65: a removal's early check that is still reading is not answered any more.
        self._early_capacity_runner.discard()
        self._early_capacity_wanted = None
        if self._backup_plan_runner.busy and self._backup_plan_runner.phase == "clear":
            self._stop_clear()
        # 0.8.62: a retention dry run pauses there too; its own thread keeps its page on disk.
        if self._backup_plan_runner.busy and self._backup_plan_runner.phase == "retention":
            self._stop_retention()
        self._backup_plan_runner.discard()

    @Slot()
    def clear_interrupted_stage(self) -> None:
        """Open Clear interrupted-stage copies… (0.8.37, part LA)."""

        status = self._window.settings_controls.backup_retention_status
        if self._window._safe_mode:
            status.setText("Clearing interrupted-stage copies is off in Safe Mode")
            return
        if self._cleanup_blocked():
            return
        if not self._window.settings_controls.backup_directory_setting.text().strip():
            status.setText("Choose a backup directory before clearing interrupted-stage copies.")
            return
        from beatneat.ui.interrupted_stage_dialog import InterruptedStageDialog

        previous = self.interrupted_stage_dialog
        if previous is not None and (previous.busy or previous.has_pending_run):
            previous.show()
            previous.raise_()
            return
        dialog = InterruptedStageDialog(self._window)
        self.interrupted_stage_dialog = dialog
        dialog.open()

    @Slot()
    def free_recovery_space(self) -> None:
        """Open Free recovery space… for the backup folder shown in Settings (0.8.x, part H)."""

        status = self._window.settings_controls.backup_retention_status
        if self._window._safe_mode:
            status.setText("Freeing recovery space is off in Safe Mode")
            return
        if self._cleanup_blocked():
            return
        root_value = self._window.settings_controls.backup_directory_setting.text().strip()
        if not root_value:
            status.setText("Choose a backup directory before freeing recovery space.")
            return
        from beatneat.ui.free_recovery_space import FreeRecoverySpaceDialog

        previous = self.free_space_dialog
        if previous is not None and previous.busy:
            previous.show()
            previous.raise_()
            return
        dialog = FreeRecoverySpaceDialog(
            self._window,
            Path(root_value),
            self._window.settings_controls.backup_retention_setting.value(),
        )
        self.free_space_dialog = dialog
        dialog.open()

    @Slot()
    def _review_backup_retention(self) -> None:
        if self._window._safe_mode:
            self._window.settings_controls.backup_retention_status.setText(
                "Backup pruning is disabled in Safe Mode"
            )
            return
        if self._cleanup_blocked():
            return
        root_value = self._window.settings_controls.backup_directory_setting.text().strip()
        if not root_value:
            self._window.settings_controls.backup_retention_status.setText(
                "Choose a backup directory before reviewing retention."
            )
            return
        # 0.8.62: a paused dry run asks first: Continue from N of M, or Start over.
        if not guard_start(self._window, self.retention_job):
            return
        self._start_backup_plan_review("retention", Path(root_value))

    def _start_backup_plan_review(
        self,
        kind: Literal["retention", "clear"],
        root: Path,
        *,
        preview: _ClearPreview | None = None,
        continuing: JobCheckpoint | None = None,
        status: _ClearPreview | None = None,
    ) -> None:
        """Run a Safety dry run: off the GUI thread in the desktop application (0.7.80).

        Production's retention dry run took ~17 s and the Clear All preview ~46 s on the GUI
        thread (every transaction's latest event, then a walk of each planned directory on the
        share). The confirmation still opens on the GUI thread with the exact plan, and a
        result for a backup folder that changed meanwhile is not used.

        0.8.62: Clear all backups' preview is its job's first stage (Pause, Cancel, progress);
        ``preview`` and ``continuing`` continue a paused one; ``status`` continues a retention
        dry run that paused in its second preview (T0991).
        """

        retention_days = self._window.settings_controls.backup_retention_setting.value()
        session_factory = self._window._session_factory
        if self._cleanup_blocked():
            return
        token: ScanCancellationToken | None
        keep_status = None
        if kind == "clear":
            token = self._begin_clear_preview(continuing)
            keep = self._preview_keeper(root, continuing)
            keep_retention = None
        else:
            # 0.8.62: the retention dry run is a job too (Pause kept on disk, Cancel).
            token = self._begin_retention()
            keep = None
            keep_retention = self._retention_keeper(root, continuing)
            keep_status = self._status_keeper(root, continuing)
        activity = self._window.maintenance_controller.activity(
            "Review eligible backups" if kind == "retention" else "Preview clearing backups",
            str(root),
        )
        self._backup_plan_runner.start(
            kind,
            lambda progress: activity.run(
                lambda: _read_backup_plans(
                    session_factory,
                    kind,
                    root,
                    retention_days,
                    token=token,
                    progress=progress,
                    preview=preview,
                    keep=keep,
                    continuing=continuing,
                    keep_retention=keep_retention,
                    status=status,
                    keep_status=keep_status,
                ),
                lambda _result: (
                    ("CANCELLED", "Backup preview paused or cancelled")
                    if token is not None and token.is_cancelled()
                    else ("COMPLETED", "Backup preview checked")
                ),
            ),
        )
        self._window.settings_controls.backup_retention_status.setToolTip("")
        self._window.settings_controls.backup_retention_status.setText(
            "Reviewing eligible backups in the background…"
            if kind == "retention"
            else "Preparing the Clear All preview in the background…"
        )

    @Slot(str, object)
    def _on_backup_plan_ready(self, phase: str, result: object) -> None:
        if phase == "prune":
            if isinstance(result, BackupRetentionResult):
                self._show_backup_prune_result(result)
            return
        if not isinstance(result, _BackupPlanReview):
            return
        shown = self._window.settings_controls.backup_directory_setting.text().strip()
        if not shown or recovery_root_key(Path(shown)) != recovery_root_key(result.root):
            # T0991: the result is for a folder no longer chosen: the job still ends here, and
            # what it kept for that folder (a Pause meanwhile) goes, so nothing is left
            # running or offered for a folder that is no longer the backup directory.
            self._settle_for_other_root(result)
            self._window.settings_controls.backup_retention_status.setToolTip("")
            self._window.settings_controls.backup_retention_status.setText(
                "The backup directory changed during the review · nothing was changed; review again"
            )
            return
        self._present_backup_plans(result)

    def _settle_for_other_root(self, review: _BackupPlanReview) -> None:
        """T0991: a dry run whose backup folder changed while it ran ends without its result:
        its job is released and forgotten, and its checkpoint for the old folder goes (the
        review changes nothing, and a paused clear's Continue would refuse that folder)."""

        if review.kind == "retention":
            self._settle_retention()
            self.retention_durable.finished()
            self.retention_job.forget()
            return
        self._end_clear_preview()
        self._settle_preview()
        self.clear_durable.finished()
        self.clear_job.forget()

    @Slot(str, str)
    def _on_backup_plan_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        self._window.settings_controls.backup_retention_status.setToolTip(detail)
        if phase == "retention" and not self._settle_retention():
            # 0.8.62: a paused dry run whose Continue failed stays paused (nothing was lost).
            saved = self.retention_durable.store.load(RETENTION_JOB_KEY)
            if saved is not None:
                self.retention_durable.hold(saved)
            else:
                self.retention_job.forget()
        if phase == "prune":
            self._window.settings_controls.backup_retention_status.setText(
                "Backup cleanup stopped because the dry run was no longer safe."
            )
            self._window._show_operation_failure("Backup cleanup could not finish", detail)
            self._window.activity_controller.mark_stale()
            return
        self._window.settings_controls.backup_retention_status.setText(
            f"Backup cleanup dry run could not be completed · {detail}"
            if phase == "retention"
            else f"Backup clear preview could not be completed · {detail}"
        )

    @Slot()
    def _update_backup_plan_actions(self) -> None:
        controls = self._window.settings_controls
        if not hasattr(controls, "backup_cleanup_blocked"):
            return
        reason = (
            "Backup and recovery cleanup are off in Safe Mode."
            if self._window._safe_mode
            else self._cleanup_busy_reason()
        )
        enabled = not reason
        controls.backup_cleanup_blocked.setText(reason)
        controls.backup_cleanup_blocked.setVisible(bool(reason))
        controls.review_backup_retention_button.setEnabled(enabled)
        if hasattr(controls, "clear_all_backups_button"):
            controls.clear_all_backups_button.setEnabled(
                enabled and bool(controls.backup_directory_setting.text().strip())
            )
        if hasattr(controls, "free_recovery_space_button"):
            controls.free_recovery_space_button.setEnabled(enabled)
        if hasattr(controls, "clear_interrupted_stage_button"):
            controls.clear_interrupted_stage_button.setEnabled(enabled)

    def _cleanup_busy_reason(self) -> str:
        if self.clear_job.thread is not None:
            return "Available when clearing backups finishes."
        if self._backup_plan_runner.busy:
            action = (
                "pruning reviewed backups"
                if self._backup_plan_runner.phase == "prune"
                else "reviewing backups"
            )
            return f"Available when {action} finishes."
        return self._window.maintenance_controller.busy_reason()

    def _cleanup_blocked(self) -> bool:
        reason = self._cleanup_busy_reason()
        if not reason:
            return False
        self._retention_status(reason)
        self._window.status_label.setText(reason)
        return True

    def _present_backup_plans(self, review: _BackupPlanReview) -> None:
        if review.kind == "clear":
            self._present_clear_all_preview(review)
        else:
            self._present_retention_review(review)

    def _preview_keeper(
        self, root: Path, continuing: JobCheckpoint | None
    ) -> Callable[[BackupClearPlan], JobCheckpoint | None]:
        """What a paused preview's own thread calls: keep its page on disk."""

        store = self.clear_durable.store
        started = time.monotonic()
        earlier = 0.0 if continuing is None else continuing.active_seconds

        def keep(plan: BackupClearPlan) -> JobCheckpoint | None:
            return _keep_paused_preview(
                store, root, plan, continuing, earlier + time.monotonic() - started
            )

        return keep

    def _settle_preview(self) -> None:
        """The preview stage ended: a Cancel discards it; otherwise nothing runs now."""

        job = self.clear_job
        job.release()
        if job.state == "finished":
            job.forget()

    def _present_retention_review(self, review: _BackupPlanReview) -> None:
        root_value = str(review.root)
        plan = review.plan
        continuing = review.continuing
        # 0.8.62: the dry run's job ends here (a Cancel forgets its checkpoint, a Pause kept
        # it on its own thread, a finished one needs none).
        cancelled = self._settle_retention()
        if review.error is not None or plan is None:
            detail = safe_status_error(review.error or "No dry run was produced.")
            if continuing is not None and not cancelled:
                # A paused dry run whose check failed stays paused (nothing was lost).
                self.retention_durable.hold(continuing)
            elif not cancelled:
                self.retention_durable.finished()
                self.retention_job.forget()
            self._window.settings_controls.backup_retention_status.setText(
                f"Backup cleanup dry run could not be completed · {detail}"
            )
            self._window.settings_controls.backup_retention_status.setToolTip(detail)
            self._window._show_operation_warning("Backup Cleanup Preview Unavailable", detail)
            return
        if cancelled:
            self.retention_durable.finished()
            self._retention_status("Review eligible backups cancelled · nothing was changed")
            return
        if plan.paused or review.status_paused:
            saved = self.retention_durable.store.load(RETENTION_JOB_KEY)
            if saved is not None:
                self.retention_durable.hold(saved)
                self._retention_status(self._paused_retention_words(saved))
            return
        # The dry run is complete: nothing is left to continue (the prune asks as before).
        self.retention_durable.finished()
        self.retention_job.state = "finished"
        self.retention_job.forget()
        self._window.settings_controls.backup_retention_status.setToolTip("")
        if not plan.entries:
            clear_plan = review.clear_plan
            if clear_plan is None:
                self._window.settings_controls.backup_retention_status.setText(
                    msg.RECOVERY_BACKUP_PROTECTED()
                )
                return
            # 0.7.74: the protected totals from the last background measurement, if any.
            usage = self._known_backup_usage(Path(root_value))
            protected_totals = (
                ""
                if usage is None
                else msg.RECOVERY_BACKUP_TOTALS(
                    files=max(0, usage.file_count - clear_plan.file_count),
                    size=format_bytes(max(0, usage.total_bytes - clear_plan.total_bytes)),
                    as_of=self._backup_usage_as_of(),
                )
            )
            self._window.settings_controls.backup_retention_status.setText(
                msg.RECOVERY_BACKUP_ALL(
                    count=clear_plan.operation_count,
                    files=clear_plan.file_count,
                    size=format_bytes(clear_plan.total_bytes),
                    protected=clear_plan.protected_operation_count,
                    totals=protected_totals,
                    note=_interrupted_note(clear_plan),
                )
            )
            return
        summary = (
            f"{plan.operation_count} transaction directories · {plan.file_count} files · "
            f"{format_bytes(plan.total_bytes)}"
        )
        spec = WriteDialogSpec(
            title="Prune old transaction backups?",
            operation="Permanently remove only the exact backup files in this dry run.",
            scope=summary,
            changes=(
                f"Delete {summary} older than {plan.retention_days} days.",
                "Remove each transaction directory only after all exact planned files are gone.",
                # 0.8.x (unreleased; part H): a dry run is a page of the oldest backups.
                *(
                    (
                        f"{plan.remaining:,} more eligible transaction directories remain; "
                        "review again after this cleanup to continue.",
                    )
                    if plan.remaining
                    else ()
                ),
            ),
            unchanged=(
                "MP3 library files and folders",
                "Transaction history, Review decisions, settings, and provider cache",
                f"{plan.protected_operation_count} recent, recovery-required, or "
                "Undo-eligible transactions",
            ),
            sequence=(
                "Revalidate every planned file identity and reject links or reparse points",
                "Refuse without deleting anything if the dry run has changed",
                "Remove only the exact revalidated files",
                "Remove now-empty owned transaction directories and report the result",
            ),
            reversibility=(
                "Backup pruning cannot be undone. Protected recovery and Undo evidence is excluded."
            ),
            confirm_label="Prune Reviewed Backups",
        )
        if not WriteConfirmationDialog.confirm(self._window, spec):
            self._window.settings_controls.backup_retention_status.setText(
                f"Dry run reviewed · no files removed · {summary}"
            )
            return
        # 0.7.80: pruning removes files and records nothing (see _change_refused).
        if self._window.writer_lease_controller.change_refused(
            self._window.settings_controls.backup_retention_status.setText,
            action="prune backups",
            ask=True,
        ):
            return
        if self._cleanup_blocked():
            return
        self.preview_job.begin(plan.file_count)
        activity = self._window.maintenance_controller.activity(
            "Prune reviewed backups", str(plan.backup_root)
        )
        self._backup_plan_runner.start(
            "prune",
            lambda progress: activity.run(
                lambda: BackupRetentionService.execute(plan, progress_callback=progress),
                lambda result: ("COMPLETED", f"Removed {result.file_count:,} reviewed files"),
            ),
        )
        self._window.settings_controls.backup_retention_status.setText(
            f"Pruning the reviewed backups in the background · {summary}"
        )

    def _show_backup_prune_result(self, result: BackupRetentionResult) -> None:
        self._window.settings_controls.backup_retention_status.setToolTip("")
        self._window.settings_controls.backup_retention_status.setText(
            f"Pruned {result.operation_count} transaction directories · "
            f"{result.file_count} files · {format_bytes(result.total_bytes)} reclaimed"
        )
        self._window.shell.announce(
            "Backup cleanup finished",
            self._window.settings_controls.backup_retention_status.text(),
            elapsed_seconds=self.preview_job.progress.elapsed_seconds(),
        )

    @Slot()
    def _choose_backup_directory(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self._window,
            "Choose backup directory",
            self._window.settings_controls.backup_directory_setting.text().strip(),
        )
        if selected:
            self._window.settings_controls.backup_directory_setting.setText(selected)
            self.refresh_backup_usage()

    def ensure_removal_location(self, paths: Sequence[Path]) -> bool:
        """Offer recovery setup if the exact selection needs it, before previewing a write."""

        window = self._window
        settings = window._user_settings
        if settings.backup_directory or all(
            removal_destination(path, settings.local_removal_destination) == "windows_recycle_bin"
            for path in paths
        ):
            return True
        if window._safe_mode:
            # T1019b: Safe Mode saves no settings, so the choice is not asked for at all.
            window._show_operation_warning(
                "Recovery choice was not saved",
                "Safe Mode saves no settings, so where removed files go cannot be chosen now. "
                "Start BeatNeat normally to choose it.",
            )
            return False
        with window._session_factory() as session:
            roots = [root.path for root in RootRepository(session).list_roots()]
        choice = choose_recovery_location(
            window,
            paths,
            roots,
            capacity_rule=recovery_limit_text(settings),
        )
        if choice is None:
            return False
        changes = (
            {"local_removal_destination": "windows_recycle_bin"}
            if choice.folder is None
            else {"backup_directory": str(choice.folder)}
        )
        updated = UserSettings.model_validate({**settings.model_dump(), **changes})
        if not window.settings_form.persist_and_activate_settings(
            updated, previous_cache_ttl=settings.cache_ttl_days, status="Recovery choice saved"
        ):
            window._show_operation_warning(
                "Recovery choice was not saved", "Check that this window can save Settings."
            )
            return False
        controls = window.settings_controls
        controls.backup_directory_setting.setText(updated.backup_directory or "")
        destination = controls.local_removal_destination_setting
        destination.setCurrentIndex(destination.findData(updated.local_removal_destination))
        window.settings_change_tracker.schedule()
        return True

    @Slot()
    def refresh_backup_usage(self) -> None:
        """Settings > Safety > Current backup usage, measured off the GUI thread (0.7.74).

        The recovery folder is walked by a background task (production: over 30,000 files on a
        NAS, 48-60 s, at every start and on every visit). A limit change only judges the last
        measurement again (no I/O); the folder is walked again when it changed, when a write
        may have changed it (``application.recovery_usage``), or when the measurement is old.
        """

        root_value = self._window.settings_controls.backup_directory_setting.text().strip()
        if hasattr(self._window.settings_controls, "clear_all_backups_button"):
            self._window.settings_controls.clear_all_backups_button.setEnabled(
                bool(root_value) and not self._window._safe_mode
            )
        if not root_value:
            self._backup_usage_requested = None
            self._backup_usage_runner.discard()
            self._window.settings_controls.backup_usage_status.setText(
                "Choose a backup directory to measure usage"
            )
            self._window.settings_controls.backup_usage_status.setToolTip("")
            if hasattr(self._window.settings_controls, "recovery_limit_settings"):
                self._window.settings_controls.recovery_limit_settings.show_unavailable(
                    "choose a backup directory."
                )
            return
        root = Path(root_value)
        measurement = self._backup_usage_measurement
        if measurement is not None and measurement.is_for(root):
            self._show_backup_usage(measurement)
            # 0.8.61: whether to walk again is decided once the journals' mark is read off
            # the GUI thread (``_backup_usage_needs_walk``).
            self._read_backup_mark(root)
            return
        if hasattr(self._window.settings_controls, "recovery_limit_settings"):
            # 0.7.88 (part A): another folder: no proposal until it is measured.
            self._window.settings_controls.recovery_limit_settings.show_measurement(None)
        self._measure_backup_usage(root)

    @Slot()
    def start_recovery_count(self) -> None:
        """0.8.63: the desktop's start-up count of the recovery folder (``ui/recovery_count.py``),
        a few seconds after the window is built: Settings' backup usage measurement, whose walk
        also leaves the figures every Apply's check answers from. Nothing in Safe Mode, without a
        backup directory, once the window is closing, or while a measurement of the folder runs
        or has its figures."""

        if self._window._safe_mode or self.count_stop.stopped:
            return
        if self._backup_usage_requested is None:
            self.refresh_backup_usage()
        else:
            self._resume_backup_usage()

    def _measure_backup_usage(self, root: Path) -> None:
        key = recovery_root_key(root)
        self._backup_usage_requested = root
        if not self._window._window_constructed:
            self._window.settings_controls.backup_usage_status.setText(
                "Measuring backup usage in the background…"
            )
            if not self._window._defer_startup_work:
                self._window._when_constructed(self._resume_backup_usage)
            # 0.8.63: the desktop starts it a few seconds after start-up (start_recovery_count).
            return
        if self.count_stop.stopped:
            return
        if self._backup_usage_runner.busy:
            if self._backup_usage_running_key != key:
                # The folder changed while another was measured: that result is not wanted;
                # this one starts when its thread has ended (_on_backup_usage_runner_busy).
                self._backup_usage_runner.discard()
            else:
                # 0.8.61: the walk running may have read its closing mark before the write this
                # request follows: its result is checked against the journals once more.
                self._backup_usage_recheck = True
            return
        self._backup_usage_recheck = False
        measurement = self._backup_usage_measurement
        if measurement is None or not measurement.is_for(root):
            self._window.settings_controls.backup_usage_status.setText(
                "Measuring backup usage in the background…"
            )
            self._window.settings_controls.backup_usage_status.setToolTip(
                "The recovery folder is walked off the user interface; a large network folder "
                "can take a minute. Every write still checks it before it changes anything."
            )
            # 0.8.63: the files counted so far, every second, so a long count never looks stuck.
            self._count_shown_root = root
            self._count_status_timer.start()
        session_factory = self._window._session_factory
        # 0.8.63: the window closing or a deploy beginning ends the walk at its next folder.
        cancelled = self.count_stop
        self.count_stop.reason = None

        def work(_progress: object) -> _UsageWalk | _UsageStopped:
            try:
                measurement = measure_recovery_usage(
                    root,
                    journal_mark=lambda: recovery_journal_mark(session_factory),
                    cancelled=cancelled,
                )
            except RecoveryUsageCancelled:
                if cancelled.reason is None:
                    raise
                return _UsageStopped(cancelled.reason)
            try:
                after: tuple[int, ...] | None = recovery_journal_mark(session_factory)
            except SQLAlchemyError:
                after = None
            return _UsageWalk(measurement, after)

        self._backup_usage_running_key = key
        self._backup_usage_runner.start("backup_usage", work)

    @Slot()
    def _show_count_so_far(self) -> None:
        """0.8.63: Settings' backup usage line while its count runs: the files and folders
        counted so far (no I/O: the walk's own counts)."""

        root = self._count_shown_root
        if (
            root is None
            or not self._backup_usage_runner.busy
            or self._backup_usage_measurement is not None
        ):
            self._count_status_timer.stop()
            return
        counted = recovery_walk_counts(root)
        if counted is None or counted[1] is None:
            return
        folders, files = counted
        self._window.settings_controls.backup_usage_status.setText(
            msg.RECOVERY_COUNT_ACTIVE(
                files=msg.ACTIVITY_JOBS_SCOPE(n=files),
                folders=msg.LIBRARY_FOLDERS_COUNT(n=folders),
            )
        )

    @Slot(bool)
    def _on_backup_usage_runner_busy(self, busy: bool) -> None:
        if busy:
            return
        self._count_status_timer.stop()
        self._backup_usage_running_key = None
        # The runner reports idle before it delivers the result: decide after it has.
        QTimer.singleShot(0, self._window, self._resume_backup_usage)

    @Slot()
    def _resume_backup_usage(self) -> None:
        """Start the measurement asked for while another ran or before the window was built.

        0.8.62: a measurement of the folder asked for that has just ended is never walked again
        at once. Before, one that was not "current" (a write was journaled while it walked, or
        its walk began more than ten minutes ago: production's walk takes 9-20 minutes) started
        the next walk the moment it ended, so Settings walked the NAS folder back to back for the
        whole session (on 2026-11-29 beside an Apply's own walk of it). Its figures stay shown
        with their time; a Settings visit, a warm-up or a write's check walks again by the refresh
        period (Recovery figures refresh), and every write still checks before it changes
        anything."""

        if self._backup_usage_runner.busy:
            return
        requested = self._backup_usage_requested
        measurement = self._backup_usage_measurement
        if requested is not None and (measurement is None or not measurement.is_for(requested)):
            if self._window._background_task_cancellation.is_cancelled() or self.count_stop():
                return
            current = self._window.settings_controls.backup_directory_setting.text().strip()
            if current and recovery_root_key(Path(current)) == recovery_root_key(requested):
                self._measure_backup_usage(requested)
        elif requested is not None and self._backup_usage_recheck:
            self._backup_usage_recheck = False
            if not self._window._background_task_cancellation.is_cancelled():
                self._read_backup_mark(requested, strict=True)

    def _current_after_walk(self, measurement: RecoveryUsageMeasurement) -> bool:
        """Whether no write changed the folder during ``measurement``'s walk, from the mark
        its worker read when the walk ended (no I/O here)."""

        mark = self._backup_usage_mark_after
        return mark is not None and measurement_is_current(
            measurement, root_key=measurement.root_key, journal_mark=mark
        )

    def _read_backup_mark(self, root: Path, *, strict: bool = False) -> None:
        """Read the journals' mark off the GUI thread, then walk ``root`` again if the shown
        measurement needs it (0.8.61): a Settings visit by ``_backup_usage_needs_walk``, a
        ``strict`` caller whenever it is no longer current."""

        if self._backup_mark_wanted is None:
            self._backup_mark_strict = strict
        else:
            self._backup_mark_strict |= strict
        self._backup_mark_wanted = root
        if self._backup_mark_runner.busy:
            # The read running may have read the journals before this request, which often
            # follows a write (a refresh after Free recovery space, or a removal): deciding from
            # it would keep the old figures. Its result is dropped and the journals are read
            # again once it ends (seen on Linux CI: "2 files" stayed after a third was added).
            self._backup_mark_runner.replace_when_idle(self._start_backup_mark_read)
            return
        self._start_backup_mark_read()

    def _start_backup_mark_read(self) -> None:
        session_factory = self._window._session_factory
        self._backup_mark_runner.start(
            "backup_usage_mark", lambda _progress: recovery_journal_mark(session_factory)
        )

    @Slot(str, object)
    def _on_backup_mark_read(self, _phase: str, mark: object) -> None:
        root = self._backup_mark_wanted
        strict = self._backup_mark_strict
        self._backup_mark_wanted = None
        measurement = self._backup_usage_measurement
        requested = self._backup_usage_requested
        if (
            root is None
            or not isinstance(mark, tuple)
            or measurement is None
            or requested is None
            or not measurement.is_for(root)
            or not measurement.is_for(requested)
        ):
            self._mark_read_ended(root)
            return
        if strict:
            current = measurement_is_current(
                measurement, root_key=measurement.root_key, journal_mark=mark
            )
            if not current:
                self._measure_backup_usage(root)
        elif self._backup_usage_needs_walk(measurement, mark):
            self._measure_backup_usage(root)

    def _mark_read_ended(self, root: Path | None = None) -> None:
        """A mark read that failed or no longer applies: measure the folder wanted when it has
        no measurement (as before 0.8.61, when an unreadable mark walked again)."""

        wanted = root or self._backup_mark_wanted
        self._backup_mark_wanted = None
        requested = self._backup_usage_requested
        if wanted is None or requested is None:
            return
        if recovery_root_key(wanted) != recovery_root_key(requested):
            return
        measurement = self._backup_usage_measurement
        if measurement is None or not measurement.is_for(requested):
            self._measure_backup_usage(requested)

    @Slot(str, object)
    def _on_backup_usage_measured(self, _phase: str, result: object) -> None:
        if isinstance(result, _UsageStopped):
            self._backup_usage_requested = None
            # Keep earlier figures. The next Settings visit, Review visit or Apply counts again.
            if self._backup_usage_measurement is None:
                status = self._window.settings_controls.backup_usage_status
                status.setText(stopped_text(result.reason))
                status.setToolTip(
                    "The recovery folder's count stopped before it finished. It counts again "
                    "when you open these settings, Review or an Apply."
                )
            return
        mark_after: tuple[int, ...] | None = None
        if isinstance(result, _UsageWalk):
            mark_after = result.mark_after
            result = result.measurement
        if not isinstance(result, RecoveryUsageMeasurement):
            return
        requested = self._backup_usage_requested
        if requested is None or not result.is_for(requested):
            return
        self._backup_usage_measurement = result
        self._backup_usage_mark_after = mark_after
        self._backup_usage_measured_at = datetime.now()
        shown = self._window.settings_controls.backup_directory_setting.text().strip()
        if shown and result.is_for(Path(shown)):
            self._show_backup_usage(result)
        # 0.8.37 (part LE): Home's Library health shows the new figures with their age.
        shell = getattr(self._window, "shell", None)
        if shell is not None:
            shell.show_recovery_line()

    @Slot(str, str)
    def _on_backup_usage_failed(self, _phase: str, message: str) -> None:
        self._backup_usage_requested = None
        self._backup_usage_measurement = None
        self._window.settings_controls.backup_usage_status.setText("Backup usage is unavailable")
        self._window.settings_controls.backup_usage_status.setToolTip(safe_status_error(message))
        if hasattr(self._window.settings_controls, "recovery_limit_settings"):
            # 0.7.88 (part A): a network or unreadable volume: no proposal, with the reason.
            self._window.settings_controls.recovery_limit_settings.show_unavailable(
                "the recovery folder or its volume could not be measured ("
                + safe_status_error(message)
                + ")."
            )

    def _backup_usage_needs_walk(
        self, measurement: RecoveryUsageMeasurement, mark: tuple[int, ...]
    ) -> bool:
        """0.8.34 (part SB): whether a Settings visit (or a limit change) walks the folder of
        ``measurement`` again. The figures shown are kept while no write can have changed the
        folder since their walk began (the journals of ``_backup_usage_is_current``) and their
        walk ended less than the recovery figures' refresh period ago (Recovery figures refresh,
        ``recovery_usage_refresh_minutes``). Before, figures more than ten minutes past their
        walk's start were walked again at every visit: a walk of 115,000 network folders (about
        20 minutes on production) was never that young when it ended, so every visit started it
        over. An early refusal before a removal still needs a current measurement (unchanged).

        0.8.61: ``mark`` is the journals' mark, read off the GUI thread (``_read_backup_mark``)."""

        if -1 in mark:
            return True
        if measurement_is_current(measurement, root_key=measurement.root_key, journal_mark=mark):
            return False
        if (
            measurement.journal_mark is None
            or -1 in measurement.journal_mark
            or measurement.journal_mark != mark
        ):
            return True
        period = self._window._user_settings.recovery_usage_refresh_minutes * 60.0
        return not 0 <= time.monotonic() - measurement.finished_monotonic < period

    def _backup_usage_is_current(self, measurement: RecoveryUsageMeasurement) -> bool:
        """Whether no write can have changed the folder since ``measurement`` began."""

        try:
            mark = recovery_journal_mark(self._window._session_factory)
        except SQLAlchemyError:
            return False
        return measurement_is_current(measurement, root_key=measurement.root_key, journal_mark=mark)

    def _known_backup_usage(self, root: Path) -> RecoveryUsageMeasurement | None:
        """The last measurement of ``root`` for an informational total (refreshed if stale)."""

        measurement = self._backup_usage_measurement
        if measurement is None or not measurement.is_for(root):
            self._measure_backup_usage(root)
            return None
        if not self._current_after_walk(measurement):
            self._measure_backup_usage(root)
        elif not self._backup_usage_runner.busy:
            # 0.8.61: current when its walk ended; a write since is found off the GUI thread.
            self._read_backup_mark(root, strict=True)
        return measurement

    def home_recovery_line(self, now: float | None = None) -> str | None:
        """Home's Library health line for the recovery folder (0.8.37, part LE): the last
        measurement's files, size and (when the background walk measured it) its disk's free
        share, with its age; "not measured yet" before any; None without a backup directory.
        No I/O: the Settings walk's figures, else the last walk any write's check made."""

        root_value = str(self._window._user_settings.backup_directory or "").strip()
        if not root_value:
            return None
        root = Path(root_value)
        moment = time.monotonic() if now is None else now
        measurement = self._backup_usage_measurement
        free = ""
        if measurement is not None and measurement.is_for(root):
            files, size = measurement.file_count, measurement.total_bytes
            age = max(0.0, moment - measurement.finished_monotonic)
            if measurement.disk_total_bytes > 0:
                share = measurement.disk_free_bytes / measurement.disk_total_bytes * 100
                free = f" · {share:.0f}% of its disk free"
        else:
            figures = recovery_figures(root, moment)
            if figures is None:
                walking = recovery_walk_in_flight(root) or self._backup_usage_runner.busy
                if not walking:
                    return "Recovery folder: not measured yet"
                # 0.8.63: the count so far, so a long count never looks stuck.
                counted = recovery_walk_counts(root)
                files_so_far = None if counted is None else counted[1]
                if files_so_far is None:
                    return "Recovery folder: being counted in the background"
                return (
                    f"Recovery folder: being counted · {files_so_far:,} "
                    f"file{'' if files_so_far == 1 else 's'} so far"
                )
            files, size, age = figures
        return (
            f"Recovery folder: {files:,} file{'' if files == 1 else 's'} · "
            f"{format_bytes(size)}{free} · measured {age_words(age)}"
        )

    def _backup_usage_as_of(self) -> str:
        measured_at = self._backup_usage_measured_at
        if measured_at is None:
            return ""
        return msg.RECOVERY_BACKUP_MEASURED(time=measured_at.strftime("%H:%M"))

    def _show_backup_usage(self, measurement: RecoveryUsageMeasurement) -> None:
        if hasattr(self._window.settings_controls, "recovery_limit_settings"):
            # 0.7.88 (part A): the proposal, from this measurement (no I/O).
            self._window.settings_controls.recovery_limit_settings.show_measurement(measurement)
        group = getattr(self._window.settings_controls, "recovery_limit_settings", None)
        share = group.share_percent() if group is not None else 50
        sizing = group.sizing_value() if group is not None else "manual"
        try:
            assessment = evaluate_recovery_capacity(
                measurement,
                mode=self._window.settings_controls.recovery_limit_mode_setting.currentData(),
                maximum_file_count=self._window.settings_controls.recovery_max_file_count_setting.value(),
                maximum_bytes=self._recovery_max_bytes_value(),
                planned_file_count=0,
                planned_bytes=0,
                minimum_free_percent=self._window.settings_controls.recovery_min_free_percent_setting.value(),
                proposal_share_percent=share,
                limit_sizing=sizing,
            )
        except ValueError as exc:
            self._window.settings_controls.backup_usage_status.setText(
                "Backup usage is unavailable"
            )
            self._window.settings_controls.backup_usage_status.setToolTip(
                safe_status_error(str(exc))
            )
            return
        warning = (
            f" · WARNING below {assessment.minimum_free_percent}% threshold"
            if assessment.low_disk_warning
            else ""
        )
        self._window.settings_controls.backup_usage_status.setText(
            f"{assessment.current_file_count:,} files · "
            f"{format_bytes(assessment.current_bytes)} · "
            f"{assessment.disk_free_percent:.1f}% disk space free{warning}"
        )
        self._window.settings_controls.backup_usage_status.setToolTip(
            f"{assessment.message} Measured in the background{self._backup_usage_as_of()}; "
            "every write measures the folder itself before it changes anything."
        )

    def _early_recovery_capacity(
        self, root: Path, *, planned_file_count: int, planned_bytes: int
    ) -> RecoveryCapacityAssessment:
        """The check before a removal's confirmation, without walking the folder (0.7.74).

        The disk's free space is measured now (one call), so the low-disk confirmation is
        asked exactly as before. The folder's file-count and storage limits are judged here
        only from a provably current background measurement; without one they are left to
        the removal's own check, which measures the folder in its worker before it changes
        anything (as every write always has) and refuses at the ceiling.

        0.8.65: read here in one go; the desktop reads it off the window's thread
        (``early_recovery_capacity_later``).
        """

        return self._early_assessment(
            root, self._read_early_capacity(root, planned_file_count, planned_bytes)
        )

    def _read_early_capacity(
        self, root: Path, planned_file_count: int, planned_bytes: int
    ) -> _EarlyCapacityRead:
        """What the early check reads (any thread): the journals' mark, when the background
        measurement is of ``root``, and the disk's free space."""

        measured = self._backup_usage_measurement
        mark: tuple[int, ...] | None = None
        if measured is not None and measured.is_for(root):
            try:
                mark = recovery_journal_mark(self._window._session_factory)
            except SQLAlchemyError:
                mark = None
        disk_total, disk_free = recovery_disk_space(root)
        return _EarlyCapacityRead(
            planned_file_count, planned_bytes, mark, disk_total, disk_free, measured
        )

    def early_recovery_capacity_later(
        self,
        root: Path,
        paths: Sequence[Path],
        then: Callable[[RecoveryCapacityAssessment | None, str], None],
    ) -> bool:
        """The check before a removal's confirmation (``_early_recovery_capacity``), with the
        files' sizes, the journals' mark and the disk's free space read off the window's thread
        (0.8.65: a slow or sleeping backup disk, or a busy database, held the window before the
        confirmation). ``then(assessment, "")`` follows on the window's thread, or
        ``then(None, reason)`` when they could not be read. Tests and embedders read them at
        once. False when an earlier check still reads (nothing started)."""

        files = tuple(paths)

        def read(_progress: object) -> _EarlyCapacityRead:
            planned = sum(path.stat().st_size for path in files)
            return self._read_early_capacity(root, len(files), planned)

        if not self._window._defer_startup_work:
            try:
                result = read(None)
            except (OSError, ValueError, RuntimeError) as exc:
                then(None, safe_status_error(str(exc)))
                return True
            self._judge_early_capacity(root, result, then)
            return True
        if self._early_capacity_runner.busy:
            return False
        self._early_capacity_wanted = (root, then)
        return self._early_capacity_runner.start("early_recovery_capacity", read)

    @property
    def early_capacity_reading(self) -> bool:
        """A removal's early check is reading off the window's thread (0.8.65)."""

        return self._early_capacity_runner.busy

    @Slot(str, object)
    def _on_early_capacity_read(self, _phase: str, result: object) -> None:
        wanted, self._early_capacity_wanted = self._early_capacity_wanted, None
        if wanted is None or not isinstance(result, _EarlyCapacityRead):
            return
        root, then = wanted
        self._judge_early_capacity(root, result, then)

    def _judge_early_capacity(
        self,
        root: Path,
        read: _EarlyCapacityRead,
        then: Callable[[RecoveryCapacityAssessment | None, str], None],
    ) -> None:
        """Judge what the early check read and answer ``then``. An error from the judgement is
        the same refusal as an error from the read, as in 0.8.64 ("Recovery capacity could not
        be verified"). Before, it escaped this slot: nothing was recorded, and the status line
        kept saying the check was running."""

        try:
            assessment = self._early_assessment(root, read)
        except (OSError, ValueError, RuntimeError) as exc:
            then(None, safe_status_error(str(exc)))
            return
        then(assessment, "")

    @Slot(str, str)
    def _on_early_capacity_failed(self, _phase: str, message: str) -> None:
        wanted, self._early_capacity_wanted = self._early_capacity_wanted, None
        if wanted is not None:
            wanted[1](None, safe_status_error(message))

    def _early_assessment(self, root: Path, read: _EarlyCapacityRead) -> RecoveryCapacityAssessment:
        """The early check judged from what it read (the window's thread; no I/O): the limits
        only from the background measurement it read the journals for, while that one is still
        the latest and provably current."""

        measurement = read.measured
        current = (
            measurement is not None
            and measurement is self._backup_usage_measurement
            and measurement.is_for(root)
            and read.journal_mark is not None
            and measurement_is_current(
                measurement, root_key=measurement.root_key, journal_mark=read.journal_mark
            )
        )
        if not current:
            self._measure_backup_usage(root)
        basis = RecoveryUsageMeasurement(
            root_key=recovery_root_key(root),
            file_count=measurement.file_count if current and measurement else 0,
            total_bytes=measurement.total_bytes if current and measurement else 0,
            disk_total_bytes=read.disk_total,
            disk_free_bytes=read.disk_free,
            started_monotonic=time.monotonic(),
            finished_monotonic=time.monotonic(),
        )
        assessment = evaluate_recovery_capacity(
            basis,
            mode=self._window._user_settings.recovery_limit_mode if current else "disabled",
            maximum_file_count=self._window._user_settings.recovery_max_file_count,
            maximum_bytes=self._window._user_settings.recovery_max_bytes,
            planned_file_count=read.planned_file_count,
            planned_bytes=read.planned_bytes,
            minimum_free_percent=self._window._user_settings.recovery_min_free_percent,
            proposal_share_percent=self._window._user_settings.recovery_limit_proposal_share_percent,
            limit_sizing=self._window._user_settings.recovery_limit_sizing,
        )
        if current:
            return assessment
        warning = (
            f"Warning: the recovery disk would have {assessment.projected_disk_free_percent:.1f}% "
            f"free space, below the configured {assessment.minimum_free_percent}% threshold. "
            if assessment.low_disk_warning
            else ""
        )
        return replace(
            assessment,
            message=warning
            + "The recovery folder's limits are checked before anything is changed.",
        )

    @Slot()
    def _clear_all_backups(self) -> None:
        if self._window._safe_mode:
            self._retention_status("Clearing backups is off in Safe Mode.")
            return
        if self._cleanup_blocked():
            return
        root_value = self._window.settings_controls.backup_directory_setting.text().strip()
        if not root_value:
            self._window.settings_controls.backup_retention_status.setText(
                "Choose a backup directory first."
            )
            return
        # 0.8.62: a paused Clear all backups asks Continue from N of M or Start over first.
        if not guard_start(self._window, self.clear_job):
            return
        self._start_backup_plan_review("clear", Path(root_value))

    def _present_clear_all_preview(self, review: _BackupPlanReview) -> None:
        root_value = str(review.root)
        plan = review.clear_plan
        continuing = review.continuing
        continued_clear = continuing is not None and continuing.details.get("stage") == "clear"
        self._end_clear_preview()
        cancelled = self.clear_job.cancel_requested
        self._settle_preview()
        if review.error is not None or plan is None:
            detail = safe_status_error(review.error or "No preview was produced.")
            if continuing is not None and not cancelled:
                # A paused clear whose check failed stays paused (nothing more was cleared).
                self._hold_paused(continuing)
            self._window.settings_controls.backup_retention_status.setText(
                f"Backup clear preview could not be completed · {detail}"
            )
            self._window.settings_controls.backup_retention_status.setToolTip(detail)
            self._window._show_operation_warning("Backup Clear Preview Unavailable", detail)
            return
        if cancelled:
            self.clear_durable.finished()
            self._window.settings_controls.backup_retention_status.setText(
                "Clear all backups cancelled · no files changed"
            )
            return
        if plan.paused:
            saved = self.clear_durable.store.load(CLEAR_JOB_KEY)
            if saved is not None:
                self._hold_paused(saved)
            return
        if continued_clear and continuing is not None:
            # Back to the paused clear's line (its files) while you confirm the rest.
            self._hold_paused(continuing)
        if not plan.entries:
            self.clear_durable.finished()
            self.clear_job.forget()
            self._window.settings_controls.backup_retention_status.setText(
                "No terminal transaction backups can be cleared · "
                f"{plan.protected_operation_count} active, recovery-required, or unknown"
                f"{_interrupted_note(plan)}"
            )
            return
        destination = self._window.settings_controls.backup_clear_destination_setting.currentData()
        summary = (
            f"{plan.operation_count} transaction directories · {plan.file_count} files · "
            f"{format_bytes(plan.total_bytes)}"
        )
        # 0.7.74: the totals come from the last background measurement of this folder (the
        # walk is not repeated on the GUI thread); the clear itself uses only the exact plan.
        usage = self._known_backup_usage(Path(root_value))
        if usage is None:
            storage_scope = (
                f"Clearable now: {summary}. Total backup storage: still being measured "
                "(Settings > Backups and recovery > Backups and Undo > Current backup usage)."
            )
            protected_scope = (
                f"{plan.protected_operation_count:,} active, recovery-required, or unknown "
                "directories"
            )
        else:
            protected_files = max(0, usage.file_count - plan.file_count)
            protected_bytes = max(0, usage.total_bytes - plan.total_bytes)
            storage_scope = (
                f"Clearable now: {summary}. Total backup storage: "
                f"{usage.file_count:,} files · {format_bytes(usage.total_bytes)}"
                f"{self._backup_usage_as_of()}."
            )
            protected_scope = (
                f"{plan.protected_operation_count:,} active, recovery-required, or unknown "
                f"directories ({protected_files:,} files · {format_bytes(protected_bytes)})"
            )
        permanent = destination == "permanent"
        # 0.8.62: Continue of a paused clear asks for this new confirmation of what is left.
        continued_words = ""
        if continued_clear and continuing is not None:
            total, done = self._clear_shown(continuing)
            continued_words = (
                f" This continues the paused Clear all backups: {done:,} of {total or 0:,} "
                "files were cleared before it paused; these are the backups left, checked again."
            )
        spec = WriteDialogSpec(
            title=(
                "Permanently Delete All Reviewed Backups?"
                if permanent
                else "Clear All Reviewed Backups?"
            ),
            operation=(
                "Permanently delete the exact reviewed transaction backups."
                if permanent
                else "Move the exact reviewed transaction backups to the Windows Recycle Bin."
            )
            + continued_words,
            scope=storage_scope,
            changes=(
                f"Clear {summary}.",
                "Remove Undo availability for the affected completed transactions.",
            ),
            unchanged=(
                "MP3 library files, settings, provider cache, and the Activity journal",
                protected_scope,
                *(
                    (f"{words}. Home shows the change with Try again now.",)
                    if (words := kept_for_interrupted_words(plan.kept_for_interrupted))
                    else ()
                ),
            ),
            sequence=(
                "Revalidate every exact planned file and reject links or reparse points",
                "Refuse if any backup changed after this preview",
                (
                    "Delete permanently"
                    if permanent
                    else "Move one staged collection to the Recycle Bin"
                ),
                "Refresh the displayed backup totals",
            ),
            reversibility=(
                "This is non-recoverable. The deleted backup files cannot be restored."
                if permanent
                else "The backup collection can be restored manually from the Windows Recycle Bin."
            ),
            confirm_label=(
                "Delete Backups Permanently" if permanent else "Move Backups to Recycle Bin"
            ),
        )
        if not WriteConfirmationDialog.confirm(self._window, spec):
            if continued_clear:
                # Declined: the clear stays paused, nothing more is cleared.
                self._window.settings_controls.backup_retention_status.setText(
                    "Clear all backups stays paused · nothing more was cleared"
                )
                return
            self.clear_durable.finished()
            self._window.settings_controls.backup_retention_status.setText(
                "Backup clear cancelled · no files changed"
            )
            return
        # 0.7.80: Clear All moves files even when its activity record is refused.
        if self._window.writer_lease_controller.change_refused(
            self._window.settings_controls.backup_retention_status.setText,
            action="clear all backups",
            ask=True,
        ):
            return
        if self._cleanup_blocked():
            return
        service = BackupRetentionService(self._window._session_factory)
        self._window._backup_clear_workflow_operation_id = uuid4().hex
        self._window._backup_clear_source = Path(root_value)
        self._window._record_workflow_activity(
            operation_kind="backup_clear",
            event_type="STARTED",
            source_path=self._window._backup_clear_source,
            message=(
                f"Clearing {plan.file_count:,} reviewed backup files from "
                f"{plan.operation_count:,} terminal transactions to {destination}."
            ),
            operation_id=self._window._backup_clear_workflow_operation_id,
        )
        self._window.settings_controls.backup_clear_progress.setValue(0)
        self._window.settings_controls.backup_clear_progress.setVisible(True)
        self._window.settings_controls.clear_all_backups_button.setEnabled(False)
        self._start_clear(service, plan, destination, carried=continued_clear)

    def _start_clear(
        self,
        service: BackupRetentionService,
        plan: BackupClearPlan,
        destination: Literal["recycle_bin", "permanent"],
        *,
        carried: bool,
    ) -> None:
        """Clear the confirmed plan on the job's own thread (0.8.62; before, the maintenance
        job's): Pause and Cancel end it between two transactions' backups, and closing the
        window waits for that point."""

        token = ScanCancellationToken()
        self._clear_token = token
        job = self.clear_job
        job.cancellation = token
        job.unit = _CLEAR_UNIT
        job.label = _CLEAR_LABEL
        job.begin(plan.file_count, carried=carried and job.state == "stopped")
        self._clear_root = plan.backup_root
        self._clear_destination = destination
        self._clear_entries = len(plan.entries)

        def clear_backups(report_progress: Callable[[int, int, str], None]) -> BackupClearResult:
            return service.execute_clear(
                plan,
                destination=destination,
                progress_callback=report_progress,
                # 0.8.22: the clear ends between two transactions' backups (0.8.62: Pause too).
                is_cancelled=token.is_cancelled,
            )

        thread = QThread(self._window)
        worker = MaintenanceWorker(clear_backups, accepts_progress=True)
        job.thread = thread
        job.worker = worker
        worker.moveToThread(thread)
        worker.progress.connect(self._on_clear_progress)
        worker.finished.connect(self._on_clear_finished)
        worker.failed.connect(self._on_clear_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(self._on_clear_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._window.settings_controls.backup_retention_status.setText(
            f"Clearing {plan.file_count:,} reviewed backup files…"
        )
        thread_lifetime.start_worker(thread, worker)

    @Slot(int, int, str)
    def _on_clear_progress(self, completed: int, total: int, path_text: str) -> None:
        job = self.clear_job
        job.advance(completed, total)
        whole, done = job.progress.total or max(1, total), job.progress.done
        self._window.settings_controls.backup_clear_progress.setValue(
            min(100, round(100 * done / max(1, whole)))
        )
        self._window.settings_controls.backup_retention_status.setText(
            f"Clearing reviewed backups · {done:,} of {whole:,} files · {Path(path_text).name}"
        )

    @Slot(object)
    def _on_clear_finished(self, result: object) -> None:
        if not isinstance(result, BackupClearResult):
            self._on_clear_failed("The backup clear returned no result.")
            return
        job = self.clear_job
        action = (
            "Moved to Recycle Bin" if result.destination == "recycle_bin" else "Deleted permanently"
        )
        message = (
            f"{action}: {result.file_count:,} files in {result.operation_count:,} "
            f"transactions; {format_bytes(result.total_bytes)} cleared."
        )
        if result.operations_left and not job.cancel_requested:
            # 0.8.62: a Pause (or closing the window) keeps the backups left on disk.
            self.clear_durable.keep(
                result.left_paths,
                total=self._clear_entries,
                details={
                    "stage": "clear",
                    "root": str(self._clear_root),
                    "destination": self._clear_destination,
                    "files_total": job.progress.total,
                    "files_done": job.progress.done,
                },
            )
            message = (
                f"Paused · {message} {result.files_left:,} files in "
                f"{result.operations_left:,} transactions are left; Continue checks them again "
                "and asks you to confirm them."
            )
        elif result.operations_left:
            self.clear_durable.finished()
            message = (
                f"Cancelled · {message} {result.files_left:,} files in "
                f"{result.operations_left:,} transactions are left; Clear all backups "
                "previews them again."
            )
        else:
            self.clear_durable.finished()
            self._window.settings_controls.backup_clear_progress.setValue(100)
        self._window.settings_controls.backup_retention_status.setText(message)
        self._record_clear("COMPLETED", message)
        if not result.operations_left and not job.cancel_requested:
            self._window.shell.announce(
                "Backup clearing finished",
                message,
                elapsed_seconds=job.progress.elapsed_seconds(),
            )
        self.refresh_backup_usage()

    @Slot(str)
    def _on_clear_failed(self, error_kind: str) -> None:
        detail = safe_status_error(error_kind)
        self.clear_durable.finished()
        message = "Backup clear ended safely; review a fresh preview."
        self._window.settings_controls.backup_retention_status.setText(message)
        self._window.settings_controls.backup_retention_status.setToolTip(detail)
        self._record_clear("FAILED", detail)
        self._window._show_operation_warning(
            "Backup Clear Did Not Finish", f"{message}\n\n{detail}"
        )

    def _record_clear(self, event_type: Literal["COMPLETED", "FAILED"], message: str) -> None:
        if (
            self._window._backup_clear_workflow_operation_id is not None
            and self._window._backup_clear_source is not None
        ):
            self._window._record_workflow_activity(
                operation_kind="backup_clear",
                event_type=event_type,
                source_path=self._window._backup_clear_source,
                message=message,
                operation_id=self._window._backup_clear_workflow_operation_id,
            )
        self._window._backup_clear_workflow_operation_id = None
        self._window._backup_clear_source = None

    @Slot()
    def _on_clear_thread_finished(self) -> None:
        close_after = self._window._close_after_scan
        self.clear_job.release()
        self._clear_token = None
        if self.clear_job.state == "stopped" and self.clear_durable.saved is not None:
            self.clear_job.unit = self.clear_durable.saved.unit
        self._update_backup_plan_actions()
        if close_after:
            self._window._close_after_scan = False
            self._window.close()

    @Slot()
    def _update_recovery_limit_controls(self) -> None:
        mode = self._window.settings_controls.recovery_limit_mode_setting.currentData()
        # 0.7.88 (part A): following the proposal, the saved space limit is not enforced.
        following = (
            hasattr(self._window.settings_controls, "recovery_limit_settings")
            and self._window.settings_controls.recovery_limit_settings.following()
        )
        self._window.settings_controls.recovery_max_file_count_setting.setEnabled(
            mode in {"file_count", "both"}
        )
        self._window.settings_controls.recovery_max_gib_setting.setEnabled(
            mode in {"disk_space", "both"} and not following
        )
        descriptions = {
            "disabled": (
                "Disabled · recovery usage is measured only when needed by other safety checks"
            ),
            "file_count": (
                "Enabled · a file action is blocked before the recovery file count is exceeded"
            ),
            "disk_space": "Enabled · a file action is blocked before recovery storage is exceeded",
            "both": "Enabled · file-count and storage limits are both enforced",
        }
        description = descriptions.get(mode, "Choose a capacity policy")
        if following and mode != "disabled":
            description += " · the limits follow the proposal"
        self._window.settings_controls.recovery_limit_status.setText(description)
        if hasattr(self._window.settings_controls, "backup_usage_status"):
            self.refresh_backup_usage()

    def _recovery_max_bytes_value(self) -> int:
        """0.7.88 (part A): Maximum recovery space in bytes; a saved value that is not a whole
        GiB is kept exactly while the control still shows its rounded value."""

        saved = self._window._user_settings.recovery_max_bytes
        shown = self._window.settings_controls.recovery_max_gib_setting.value()
        if shown == max(1, round(saved / 1024**3)):
            return saved
        return shown * 1024**3

    def assess_recovery_capacity(
        self,
        root: Path,
        *,
        planned_file_count: int,
        planned_bytes: int,
        cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int], None] | None = None,
        on_reserved: Callable[[int], None] | None = None,
        fresh_seconds: float | None = None,
    ) -> RecoveryCapacityAssessment:
        """One write's capacity check, as the automation service makes it (0.8.20).

        0.8.63: ``on_reserved`` and ``fresh_seconds`` as in ``assess_recovery_capacity``: the
        re-check just before a confirmed write (``ui/recovery_recheck.py``).

        It reuses a recent walk of the recovery folder under ``recovery_usage_check`` (the
        background usage walk of Settings > Safety leaves its figures too). Before, every desktop
        Apply walked the whole folder first: minutes over SMB on production, before each write.
        0.8.61: the walk stops on ``cancelled`` and reports its folders to ``progress``. An
        Apply uses the recovery folder's spelling in Settings. Another write may name the same
        directory by an alias. The check can then use the figures ``warm_recovery_figures``
        refreshed under the configured path.

        0.8.62: it never walks the folder itself (``answer_from_figures``): the last walk's figures
        and what was allowed since answer while they stay the headroom below the limits, a
        background walk refreshes them, and only a check without figures or near a limit waits
        for that walk, which its Cancel leaves running for the next Apply. With the limits off,
        only the disk's free space is read.
        """

        return assess_recovery_capacity_for(
            self._window._user_settings,
            self._configured_spelling(root),
            planned_file_count=planned_file_count,
            planned_bytes=planned_bytes,
            cancelled=cancelled,
            progress=progress,
            answer_from_figures=True,
            # 0.8.63: a walk this check starts keeps the journals' mark, so Settings' backup
            # usage stands on it instead of walking the folder again.
            journal_mark=self.journal_mark,
            on_reserved=on_reserved,
            fresh_seconds=fresh_seconds,
        )

    def configured_spelling(self, root: Path) -> Path:
        """0.8.63: ``root`` as Settings spells the recovery folder (``_configured_spelling``)."""

        return self._configured_spelling(root)

    def journal_mark(self) -> tuple[int, ...]:
        """0.8.63: the recovery journals' mark now (on a worker: a database read)."""

        return recovery_journal_mark(self._window._session_factory)

    def _configured_spelling(self, root: Path) -> Path:
        """``root`` as Settings spells the recovery folder when it is that folder, else ``root``."""

        value = self._window._user_settings.backup_directory
        if not value:
            return root
        configured = absolute_path_spelling(value)
        if recovery_root_key(configured) == recovery_root_key(root):
            return configured
        try:
            same = configured.samefile(root)
        except (OSError, RuntimeError, ValueError):
            same = False
        return configured if same else root

    def warm_recovery_figures(self, *, once_per_period: bool = False) -> None:
        """Refresh the recovery folder's figures in the background when they are older than the
        capacity checks reuse them (0.8.20; the automation service does the same when
        a tranche starts), so the next Apply's check answers from them instead of walking the
        folder first. Nothing runs on the GUI thread: even the folder's existence is checked on
        the walk's own thread.

        0.8.33 (part RA): ``once_per_period`` (a Review visit) asks at most once per refresh
        period for the same folder: a visit started a thread every time, and with the walk of
        115,000 network folders still running its Python work starved the GUI thread."""

        settings = self._window._user_settings
        if not settings.backup_directory or settings.recovery_usage_check == "walk_every_check":
            return
        root = absolute_path_spelling(settings.backup_directory)
        refresh_seconds = (
            settings.recovery_usage_refresh_minutes * 60.0
            if settings.recovery_usage_check == "background_refresh"
            else RECOVERY_USAGE_CACHE_SECONDS
        )
        if once_per_period:
            now = time.monotonic()
            last = self._recovery_warmed_at
            if last is not None and last[0] == root and 0 <= now - last[1] < refresh_seconds:
                return
            self._recovery_warmed_at = (root, now)
        if self._warm_through_usage_measurement(root, refresh_seconds):
            return

        if self.count_stop.stopped:
            return

        def warm() -> None:
            # A walk that cannot start (the share is away) leaves the figures as they were;
            # the next write's own check decides, as before. 0.8.63: the walk stops with the
            # window or a deploy, and keeps the journals' mark for Settings.
            with contextlib.suppress(OSError, RecoveryCapacityError):
                warm_recovery_usage(
                    root,
                    refresh_seconds=refresh_seconds,
                    cancelled=self.count_stop,
                    journal_mark=self.journal_mark,
                )

        threading.Thread(target=warm, name="mp3-cleaner-recovery-warm", daemon=True).start()

    def _warm_through_usage_measurement(self, root: Path, refresh_seconds: float) -> bool:
        """0.8.34 (part SB): one walk of the recovery folder serves both Settings' backup usage
        and the capacity checks. While Settings' measurement walks this folder, a warm-up starts
        nothing (the measurement leaves its figures for the checks); when Settings shows this
        folder and its figures need a walk, the measurement walks it (in the background, as a
        warm-up would) instead of a second walk beside it. True when handled here."""

        key = recovery_root_key(root)
        if self._backup_usage_runner.busy:
            return self._backup_usage_running_key == key
        field = getattr(self._window.settings_controls, "backup_directory_setting", None)
        shown = field.text().strip() if field is not None else ""
        if not shown or recovery_root_key(Path(shown).expanduser()) != key:
            return False
        age = recovery_figures_age(root)
        if (age is not None and 0 <= age < refresh_seconds) or recovery_walk_in_flight(root):
            return True
        self._measure_backup_usage(Path(shown))
        return True

    def confirm_low_disk_warning(self, assessment: RecoveryCapacityAssessment) -> bool:
        if not assessment.low_disk_warning:
            return True
        answer = QMessageBox.question(
            self._window,
            "Low Backup Disk Space",
            assessment.message + "\n\nContinue with this operation?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes
