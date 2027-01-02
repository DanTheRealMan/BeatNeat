"""Review's Apply of tags and paths: one proposal, a batch, the queue, and Undo.

``ReviewApplyController`` writes approved proposals through the verified write path:

* **The manifest.** ``_build_file_manifest`` turns the selected proposal (its effective values,
  locks and path policy) into the exact tag and path changes, with the settings snapshot the
  write is checked against.
* **Preflight and confirmation.** The preflight runs off the GUI thread
  (``ApplyCheckWorker``, 0.8.61); the one structured write confirmation shows problems first, the
  before -> after table and the steps, and names the action. A cover chosen with the proposal is
  embedded with the tags (``window.artwork_apply_controller.start_bundled_artwork_apply``).
* **Writing.** ``FileMutationWorker`` writes single and batch applies with the verified backup,
  journal and Undo; applies asked for while one runs are queued and written one after another
  (``start_next_queued_review_apply``), and the queue continues at the next proposal.
* **Undo** of the last single or batch apply, from its receipt.

0.8.20: the preflight and the write are jobs on the window's job base
(``preflight_job``, ``mutation_job``; the window's ``_file_preflight_thread`` and
``_file_mutation_thread`` delegate to them), and Review's progress line names each step while
they run (``ui/review_progress.py``). Everything slow runs off the GUI thread: the album cohort a
bundled cover needs is resolved in the preflight (it read the whole Review queue on the GUI thread
before every confirmation, even without a cover: about 7 s warm on production's data), the
recovery capacity check reuses a recent walk of the recovery folder
(``assess_recovery_capacity_for``) and the journal tables reload in the background. The preflight
can be cancelled (it reads and changes nothing; 0.8.61: Cancel, which asks first); a write never
is.

0.8.61: the checks run under ``ui/apply_check_guard.py``: each step shows how long it has run
and, for a walk through folders, how many folders it has looked at; a step without progress for
Cancel stalled Apply checks after (``apply_checks_stall_minutes``) cancels the checks, and a
Cancel the step does not answer within a few seconds leaves it behind (its late result is
ignored). The playlist search and the recovery folder's count end on Cancel and report their
folders.

The queued applies and the restart-safe Undo receipts (``_last_file_receipt``,
``_last_bulk_file_receipt``) stay on the window.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import uuid4

from PySide6.QtCore import Qt, QThread, QTimer, Slot

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.album_name_parts import (
    AlbumYear,
    album_namer,
    album_names_plan,
    album_year_documents,
)
from beatneat.application.apply_failure_text import (
    failure_title,
    file_failure_message,
    is_plain_failure,
    member_name,
)
from beatneat.application.apply_parts import TooManyPlaylistLines
from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkDiscoveryService
from beatneat.application.assistant_tools import ApplyPreview
from beatneat.application.backup_policy import (
    full_backups_are_on,
    release_after_write,
    requires_review_backup,
)
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMetadataMutationReceipt,
    BulkMetadataUndoReceipt,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
    StoppedBatch,
    bind_bulk_album_companions,
    bind_bulk_playlist_updates,
)
from beatneat.application.classical_credits import manual_credits, recheck_manual_credits
from beatneat.application.classical_work_tags import plan_classical_work_tags
from beatneat.application.companion_creation import CompanionCreationService
from beatneat.application.conductor import manual_conductor, recheck_manual_conductor
from beatneat.application.disc_titles import apply_disc_title_plan
from beatneat.application.external_edits import ExternalEdit, collect_external_edits
from beatneat.application.field_policies import manifest_refusal
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.filename_rename import FilenameRenameReceipt
from beatneat.application.folder_image_owners import apply_folder_image_notes
from beatneat.application.folder_rest import COMES_BACK, moved_along_line
from beatneat.application.folder_rest_plan import LastSong, bind_last_song
from beatneat.application.genre_policy import genre_policy_for, review_written_genre
from beatneat.application.job_progress import ScopeProgress
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.media_server_settings import (
    navidrome_apply_warning,
    navidrome_reads_first,
)
from beatneat.application.metadata_comparison import (
    keep_file_display_spelling,
    kept_value_as_approved,
    metadata_change_proposed,
)
from beatneat.application.metadata_mutation import (
    CollisionSafeMutationManifest,
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    build_collision_safe_mutation_manifest,
    capture_source_identity,
    tags_before_move,
)
from beatneat.application.move_warnings import warning_lines
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    keep_artist_list_version,
    keeps_id3v24,
    matroska_choices,
    mutation_path_change_kind,
    wav_info_choices,
)
from beatneat.application.navidrome_identity import may_change_song_identity
from beatneat.application.over_long_paths import write_target
from beatneat.application.path_readiness import filename_limits, settings_max_path
from beatneat.application.playlist_check import (
    age_words,
    checks_enabled,
    known_from_words,
    skip_note,
)
from beatneat.application.playlist_file_updates import (
    PlaylistProblem,
    bind_review_playlist_updates,
    library_search,
    playlist_notice_line,
    problems_needing_choice,
)
from beatneat.application.playlist_index import (
    PAUSED_MESSAGE,
    PlaylistSearch,
    PlaylistSearchPaused,
    playlist_index_for,
)
from beatneat.application.playlists_left import PLAYLISTS_LEFT
from beatneat.application.recovery_capacity import (
    RecoveryCapacityAssessment,
    RecoveryCapacityError,
    recovery_walk_counts,
)
from beatneat.application.release_identity import (
    plan_write_release_identity,
)
from beatneat.application.restored_file import shown_notices
from beatneat.application.review_recording import (
    checked_review_recording,
    recheck_confirmed_recordings,
)
from beatneat.application.review_release_positions import written_positions
from beatneat.application.review_tag_history import remember as remember_tags
from beatneat.application.saved_cover_writes import cover_written_with
from beatneat.application.saved_covers import (
    SavedCover,
    keep_cover_after_failed_apply,
    keep_stopped_cover_promises,
    save_confirmed_apply_cover,
    saved_cover_for,
    seal_confirmed_covers,
    stored_payload,
)
from beatneat.application.song_artists import plan_song_artists
from beatneat.application.sort_names import plan_sort_names
from beatneat.application.stopped_review_apply import (
    pending_plex_projection,
    projected_kept_receipts,
    release_temporary_kept_backups,
    repair_paths_to_put_back,
)
from beatneat.application.taken_names import TakenNames
from beatneat.application.write_readiness import (
    MEMBER_BUILD_ERRORS,
    WriteRefusedError,
    apply_write_refusal,
    manifest_path_refusal,
    member_build_reason,
    member_write_refusal,
    recording_refusal_summary,
)
from beatneat.audio.id3_reader import ID3Metadata
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.automation import convert_first_capacity
from beatneat.automation.apply_repairs import (
    DamagePlan,
    DoneRepair,
    RepairRefused,
    batch_refusal_words,
    put_back,
    read_put_back,
    repair_and_rebuild,
    require_same_playlist_problems,
    require_same_write,
    run_batch,
    stopped_words,
    undo_done,
    undo_for_error,
)
from beatneat.automation.move_after_tags import (
    MOVE_ANYWAY,
    WhenUnread,
    moves_note,
    moves_waiting,
    planned_songs,
    unread_move_preview,
)
from beatneat.automation.plex_playlist_operations import path_changed
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.navidrome_moves import removed_copies
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.album_frames import plan_album_frames
from beatneat.domain.folder_art import album_artist_key, album_title_key
from beatneat.domain.identification import (
    CandidateRecord,
    ReviewQueueItem,
)
from beatneat.domain.naming import (
    NamingMetadata,
)
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.review_dates import LEGACY_YEAR_REAPPROVAL
from beatneat.domain.review_release_fields import keep_approved_positions
from beatneat.filesystem.path_identity import absolute_path_spelling
from beatneat.messages import Message, display_number, inline_field
from beatneat.ui import messages_review as run_words
from beatneat.ui import plex_undo, thread_lifetime, write_questions
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import waits_for
from beatneat.ui.album_notes import year_document_note, year_note
from beatneat.ui.apply_check_guard import (
    ApplyCheckGuard,
    ApplyCheckWorker,
    limit_words,
    running_check_token,
    step_name,
)
from beatneat.ui.apply_undo_question import apply_undo_question
from beatneat.ui.background_workers import (
    FileMutationWorker,
    ScanCancellationToken,
)
from beatneat.ui.classical_credits import credit_details, credit_summary, has_credits
from beatneat.ui.conductor import conductor_details, conductor_summary
from beatneat.ui.desktop_writer import WriteRefused, refusing_lease, review_status_words
from beatneat.ui.disc_titles import changes_disc_title, disc_title_details, disc_title_summary
from beatneat.ui.external_edits import show_external_edits
from beatneat.ui.home_workspace import plural
from beatneat.ui.join_status import display_status, left_out, not_approved_lines
from beatneat.ui.messages_write_safety import NAMES_QUESTION
from beatneat.ui.navidrome_moves import NavidromeMoves
from beatneat.ui.navidrome_undo import UndoPreflight, confirm_apply_undo, waiting_for_navidrome
from beatneat.ui.playlist_file_confirmation import playlist_exception_dialog_fields
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.recovery_recheck import (
    ApplyReservation,
    RecoveryRecheckCancelled,
    RecoveryRecheckRefused,
    recheck_before_write,
)
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.review_apply_repairs import (
    STEP_REPAIRING,
    done_note,
    plan_for,
    plan_repairs,
    repair_job,
    repair_rows,
    repair_sentence,
    repair_steps,
)
from beatneat.ui.review_items import (
    KEEP_CURRENT_PATH_MODE,
    apply_backup_count,
    apply_change_rows,
    apply_steps,
    apply_summary,
    cover_size_provider,
    folder_rest_rows,
    managed_field_pairs,
    other_files_text,
    review_values_differ,
    sort_name_details,
    sort_name_summary,
    tag_version_warnings,
    track_label,
    undo_promise,
)
from beatneat.ui.review_progress import (
    STEP_CONFIRMING,
    STEP_COVER_ALBUM,
    STEP_PLAYLIST_SEARCH,
    STEP_PLAYLISTS,
    STEP_PREPARING,
    STEP_READING_TAGS,
    STEP_RECOVERY_CHECK,
    STEP_REHEARSAL,
    STEP_STARTING_WRITE,
    STEP_UPDATING_LIBRARY,
    StepRelay,
    backing_up_step,
    folders_detail,
    recovery_detail,
    search_detail,
)
from beatneat.ui.review_records import (
    BulkApplyPreflight,
    BundledArtworkApply,
    BundledArtworkIntent,
    FileApplyPreflight,
    QueuedReviewApply,
    QueuedReviewApplyResult,
    QueuedReviewApproval,
)
from beatneat.ui.review_run import PreparedRun, check_run_approvals
from beatneat.ui.review_run import finished as run_finished
from beatneat.ui.review_run import prepared as prepare_run
from beatneat.ui.server_history import HistoryNotices, review_history
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerAction
from beatneat.ui.song_artists import song_artist_details, song_artist_summary
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import (
    ChangeRow,
    WriteConfirmationSpec,
    change_count_title,
    confirm_write,
)

if TYPE_CHECKING:
    from beatneat.automation.approval_batch import ApprovalBatchTrack
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.server_review_apply import ServerApplyPreview, ServerReviewApply


def _former_paths(moves: Iterable[tuple[Path, Path]]) -> tuple[Path, ...]:
    """The former paths of files a write moved to another folder (0.8.37, part LA): Plex scans
    those folders after the write's automatic sync (a rename in place needs nothing more)."""

    return tuple(
        Path(source)
        for source, target in moves
        if Path(source).absolute().parent != Path(target).absolute().parent
    )


def failed_member_paths(plan: BulkMutationPlan, exc: BulkMetadataMutationError) -> tuple[Path, ...]:
    """The files a stopped batch names (0.8.62): every member a refusal before the write named,
    else the member that stopped it, and the files put back whose approvals were not kept."""

    indexes = list(exc.refused_member_indexes) or (
        [] if exc.failed_member_index is None else [exc.failed_member_index]
    )
    renew = set(exc.approvals_to_renew)
    paths = [
        plan.members[index].manifest.source.path
        for index in indexes
        if 0 <= index < len(plan.members)
    ]
    paths.extend(
        member.manifest.source.path
        for member in plan.members
        if renew and member_name(member.manifest) in renew
    )
    return tuple(dict.fromkeys(paths))


def plain_file_failure(
    session_factory: Any,
    exc: BaseException,
    manifest: MutationManifest,
    operation_id: str,
) -> str:
    """A stopped one-file Apply in plain words (0.8.62): the file by its path inside the
    library, why, and what to do; "needs recovery" when its journal says so."""

    try:
        events = FileTransactionEventStore(session_factory).load_transaction(operation_id)
    except Exception:
        events = ()
    return file_failure_message(
        exc,
        name=member_name(manifest),
        paths=(
            manifest.source.path,
            manifest.target_path,
            manifest.backup_path,
            manifest.staging_path,
        ),
        recovery_required=bool(events) and events[-1].event_type == "RECOVERY_REQUIRED",
    )


def _rehearsal_refusal(
    manifest: MutationManifest, *, rehearse: bool, content_mismatch_files: str = "rename"
) -> None:
    """Refuse a write rebuilt on repaired bytes that its rehearsal says the writer would refuse
    (0.8.61; the caller puts the repairs back). 0.8.62: with the saved choice for a file whose
    content does not match its extension (``content_mismatch_files``), as the service passes it."""

    if rehearse and (
        refusal := apply_write_refusal(
            manifest.source.path,
            manifest.managed_values,
            content_mismatch_files=content_mismatch_files,
        )
    ):
        # 0.8.63: the member by its path inside the library, and its path for Show in Review.
        raise RepairRefused(
            f"{member_name(manifest)}: the repaired file cannot be written: {refusal.message}",
            paths=(manifest.source.path,),
        )


def _plans_final_frames(steps: Iterable[Any]) -> bool:
    """Whether an Apply's repair steps include a final frame repair (0.8.64)."""

    return any(step.kind == "final_frames" for step in steps)


def _repaired_write(
    service: Any,
    plan: DamagePlan,
    confirmed: MutationManifest,
    rebuild: Callable[[], tuple[MutationManifest, tuple[PlaylistProblem, ...]]],
    *,
    rehearse: bool,
    content_mismatch_files: str = "rename",
    reservation: ApplyReservation | None = None,
    reassess: Callable[[Path, int, int, tuple[Path, ...]], None] | None = None,
    note: Callable[[str], None] | None = None,
) -> tuple[MutationManifest, tuple[DoneRepair, ...]]:
    """0.8.61 (part repair-on-apply): run one confirmed file's repairs and rebuild its write on
    the repaired bytes; a refusal puts the repairs back and stops the Apply with its reason.

    0.8.63 (T1006 finding 2): a conversion's rebuilt write is checked again with the real sizes
    (``reassess``), and the Apply's ``reservation`` counts the conversion."""

    converted = tuple(plan.path for step in plan.steps if step.kind == "mp2_conversion")[:1]
    # 0.8.64 (review fix): the rebuilt search's playlist problems, for the comparison.
    found: list[PlaylistProblem] = []

    def rebuilt() -> MutationManifest:
        fresh, problems = rebuild()
        found[:] = problems
        return fresh

    def check(fresh: MutationManifest) -> None:
        _rehearsal_refusal(fresh, rehearse=rehearse, content_mismatch_files=content_mismatch_files)
        if reassess is not None and converted:
            root = fresh.backup_path.parent.parent
            reassess(root, fresh.backup_count, fresh.backup_bytes, converted)

    try:
        return repair_and_rebuild(
            service,
            plan,
            confirmed,
            rebuilt,
            check=check,
            reservation=reservation,
            rebuilt_problems=lambda: found,
            note=note,
        )
    except RepairRefused as refused:
        # 0.8.64: "left as it is" only when it is (the message says what is at its name).
        name = confirmed.source.path.name
        if refused.restored and not refused.undo_problems:
            if refused.untouched_changed:
                # 0.8.64: BeatNeat changed nothing, but the file at the name is not the one
                # the preview confirmed (replaced, gone or unreadable): never "left as it is".
                raise MetadataMutationError(
                    f"BeatNeat didn't change {name}: {refused.message}"
                ) from None
            raise MetadataMutationError(f"{name} was left as it is: {refused.message}") from None
        if refused.restored:
            # 0.8.64: the bytes are back, only recording an Undo failed: the message says both
            # apart, so the headline never says the file is not back.
            raise RepairLeftChanged(f"No tags were written: {name}: {refused.message}") from None
        # 0.8.64 (T1010b): shown whole, never shortened under "Nothing was written".
        raise RepairLeftChanged(
            f"No tags were written: {name} is not back as it was: {refused.message}"
        ) from None


class RepairsStopped(MetadataMutationError):
    """0.8.61: a Cancel during a batch's repairs: no tags written; the files repaired before it
    stay repaired, each with its Undo, and a file whose repair was under way is put back."""


class RepairLeftChanged(MetadataMutationError):
    """0.8.64 (T1010b): a refused repair whose file is not back as it was (or whose Undo failed):
    its words say what is at the file's name and what to undo in Activity, and are shown as they
    are."""


class PreflightStopped(Exception):
    """The user stopped an Apply's checks (nothing was written; raised on the worker)."""


@dataclass(frozen=True, slots=True)
class _RecordingBlocked:
    """A pre-intent refusal belongs only to the workflow that asked for the check."""

    workflow: str | None
    request: threading.Event
    message: str
    external_edits: tuple[ExternalEdit, ...] = ()


class _RecordingRefused(RecoveryRecheckRefused):
    """Stop the check. Only its own Apply worker can deliver the blocked result."""

    def __init__(self, blocked: _RecordingBlocked) -> None:
        super().__init__(blocked.message)
        self.blocked = blocked


@dataclass(frozen=True, slots=True)
class _BulkUndoResult:
    receipt: BulkMetadataUndoReceipt
    cover_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ReviewUndo:
    operation_id: str
    move: FilenameRenameReceipt | None = None


@dataclass(frozen=True, slots=True)
class _ReviewUndoBlocked:
    """Let the window render the refusal in the viewer's language."""

    reason: Message


class ReviewApplyController(JobController):
    """Writes approved Review proposals (single, batch and queued) and undoes them."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.62: the files a stopped Apply names (its banner's Show in Review), set on the
        # write's worker before it reports the failure.
        self._failed_apply_paths: tuple[Path, ...] = ()
        self._stopped_bulk_apply: StoppedBatch | None = None
        # 0.8.20: the preflight and the write on the job base (ui/window_jobs.py).
        # 0.8.22: the shared controls. The checks before a write change nothing and can
        # be cancelled. Long Review runs also stop between songs.
        self._server_apply: ServerReviewApply | None = None
        self._pending_run: str | None = None
        self._ended = False  # the window closed
        self.preflight_job: WindowJob[ApplyCheckWorker] = WindowJob(
            "file_preflight",
            closing_status="Waiting for file safety checks before exit...",
            label=run_words.RUN_CHECK(),
            controls=JobControls(
                stop=True,
                pause_note=(
                    "The checks before a write take seconds and change nothing; they must be "
                    "current when the write starts, so they can't be kept for later. Cancel "
                    "ends them and nothing is written; Apply runs them again."
                ),
                stop_note=(
                    "Cancel before anything is written (it asks first): the checks before a write "
                    "change nothing."
                ),
                continue_note="Apply again to check the files once more.",
            ),
            on_stop=self.stop_preflight,
        )
        self.mutation_job: WindowJob[FileMutationWorker] = WindowJob(
            "file_mutation",
            closing_status="Waiting for the tag or folder change to finish before exit...",
            label="Writing tags",
            controls=JobControls(
                pause_note=run_words.RUN_BUSY(),
                stop_note=run_words.RUN_BUSY(),
                writes_files=True,
            ),
        )
        # 0.8.61 (part repair-on-apply): a batch's repair phase, with Pause, Stop and Continue
        # between files (the write after it stays one recorded change).
        self.repair_job: WindowJob[Any] = repair_job(self)
        self._repairs_running: bool = False
        self.repair_job.busy = lambda: self._repairs_running
        self._last_apply_repairs: tuple[DoneRepair, ...] = ()
        # Why a backup had to stay after the last Apply, and where it is.
        self._kept_backups: list[str] = []
        # 0.8.64: the Apply that runs now planned a final frame repair (done, or put back).
        self._apply_frame_repairs_planned = False
        self._last_apply_left_out: tuple[tuple[Path, str], ...] = ()
        # A job's steps, from its worker to Review's progress line (queued on the GUI thread).
        self.steps = StepRelay(self)
        self.steps.step.connect(self._on_job_step)
        self.steps.progress.connect(self._on_job_count)
        self.steps.detail.connect(self._on_job_detail)
        self.steps.cancellable.connect(self._on_job_cancellable)
        self.steps.skip_offer.connect(self._on_skip_offer)
        # 0.8.64: Skip of the whole check the running checks wait on, and the History note.
        self.history_notices = HistoryNotices()
        self._immediate_history = ""
        self._skip_whole_check = threading.Event()
        self._playlist_note = ""
        # 0.8.61: the checks' guard (ui/apply_check_guard.py). Every check has a generation;
        # a result of another generation (a check left behind) is ignored.
        self._preflight_generation = 0
        self._preflight_stall: str | None = None
        self._preflight_detail_at = 0.0
        self._check_guard = ApplyCheckGuard(
            render=self._render_check_step,
            limit_seconds=lambda: self._window._user_settings.apply_checks_stall_minutes * 60.0,
            running=lambda: self.preflight_job.thread is not None,
            on_stall=self._stop_stalled_preflight,
            on_leave_behind=self._leave_preflight_behind,
            parent=self,
        )
        # The scope the workflow activity's STARTED event named: every later event of the same
        # operation names it too (a rename's COMPLETED named the new path and was refused).
        self._file_workflow_scope: Path | str = "Selected Review files"
        # The tracks the running preflight or write works on (their row's decisions wait).
        self._job_paths: frozenset[Path] = frozenset()
        self._file_preflight_action: Literal["apply", "bulk_apply"] | None = None
        self._file_mutation_action: (
            Literal["apply", "undo", "bulk_apply", "bulk_undo", "queued_apply"] | None
        ) = None
        self._queued_review_applies: list[QueuedReviewApply] = []
        self._queued_review_actions: deque[_QueuedReviewAction] = deque()
        self._presenting_apply_preflight = False
        self._closing_review_actions = False
        self._last_change = TaskRunner(self)
        self._undo_after_apply: str | None = None
        self._last_change.succeeded.connect(self._show_last_change)
        self._last_change.failed.connect(self._last_change_error)
        self._queued_preview_runner = TaskRunner(self)
        self._queued_preview_runner.succeeded.connect(self._on_queued_preview)
        self._queued_preview_runner.failed.connect(self._on_queued_preview_failed)
        self._queued_preview_entry: _QueuedReviewAction | None = None
        self._queued_server_preview: ServerReviewApply | None = None
        self._queued_preview_context = threading.local()
        self.queued_review_action_status = ""
        self._review_action_timer = QTimer(self)
        self._review_action_timer.setSingleShot(True)
        self._review_action_timer.setInterval(250)
        self._review_action_timer.timeout.connect(self._start_queued_review_action)
        self._file_mutation_started_at = 0.0
        self._file_mutation_keeps_review_selection = False
        self._confirmed_bulk_covers: tuple[SavedCover, ...] | None = None
        self._mutation_backup_retained = True
        self._file_mutation_total = 0
        self._file_workflow_operation_id: str | None = None
        self._pending_skipped_apply_destinations: tuple[Path, ...] = ()
        self._pending_apply_path_holds: tuple[tuple[Path, str], ...] = ()
        # 0.8.67: the running Apply's moves once Navidrome has read its tags.
        self.navidrome_moves = NavidromeMoves(window)
        self._pending_moves: dict[Path, Path] = {}
        self._pending_unread: WhenUnread = "leave"
        self._unread_choice: WhenUnread = "leave"
        # 0.8.61 (part playlist-index): the checks the window runs now, and an Apply whose
        # playlist search was paused (Continue runs its checks again).
        self._running_preflight: _PreflightRequest | None = None
        self._paused_preflight: _PreflightRequest | None = None
        # 0.8.63 (T1005 finding 8): the running checks' recovery reservation (handed to the write
        # or given back when the checks end), and the write's re-check Cancel and outcome.
        self._preflight_reservation: ApplyReservation | None = None
        self._recheck_cancel: threading.Event | None = None
        self._undo_preflight: UndoPreflight | None = None
        self._recheck_cancelled = False

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.preflight_job, self.mutation_job, self.repair_job)

    # -- the progress line (0.8.20) ---------------------------------------------------------------

    def busy(self) -> bool:
        """An Apply's checks or its write run (Review's decisions and editing wait)."""

        return (
            self.preflight_job.thread is not None
            or self.mutation_job.thread is not None
            or self._window._pending_bundled_artwork_source is not None
            or (self._server_apply is not None and self._server_apply.busy())
        )

    def busy_paths(self) -> frozenset[Path]:
        """The tracks the running preflight or write works on."""

        return self._job_paths if self.busy() else frozenset()

    def _progress_start(self, title: str, step: str, *, cancellable: bool = False) -> None:
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None:
            line.start(title, step, cancellable=cancellable)
        self._window.review_selection_controller.update_review_editing()

    def _progress_finish(self) -> None:
        line = getattr(self._window.review_page, "review_progress", None)
        if (
            line is not None
            and not self.busy()
            and not self._window.review_approvals_controller.busy()
        ):
            line.finish()
        # The row's decisions come back (they were held while the job worked on it).
        self._window.review_selection_controller.update_review_decision_actions()

    @Slot(str)
    def _on_job_step(self, text: str) -> None:
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.preflight_job.thread is not None:
            # 0.8.61: Pause beside Cancel while the playlist search runs.
            line.show_search_controls(text == STEP_PLAYLIST_SEARCH)
        if self.preflight_job.thread is not None and self._check_guard.active:
            # 0.8.61: the guard draws the step with its time and progress.
            self._check_guard.step(text)
            return
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.busy():
            line.set_step(text)

    @Slot(str)
    def _on_job_detail(self, text: str) -> None:
        if self.preflight_job.thread is not None:
            self._check_guard.detail(text)
            return
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.mutation_job.thread is not None:
            # 0.8.63 (T1005): the write's re-check waiting for a count says so.
            line.set_step(text)

    @Slot(str)
    def _on_skip_offer(self, text: str) -> None:
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.preflight_job.thread is not None:
            line.offer_skip(text)

    @Slot()
    def skip_whole_check(self) -> None:
        """0.8.64: Skip (Review's progress line): the whole check the Apply waits on ends and
        keeps what it checked; the Apply checks only the moving songs' own folders and uses the
        playlists known from the last check. History notes it."""

        if self.preflight_job.thread is not None:
            self._skip_whole_check.set()

    @Slot(bool)
    def _on_job_cancellable(self, cancellable: bool) -> None:
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.busy():
            line.set_cancellable(cancellable)

    def _render_check_step(self, text: str) -> None:
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.busy():
            line.set_step(text)

    @Slot(int, int)
    def _on_job_count(self, done: int, total: int) -> None:
        for job in (self.preflight_job, self.mutation_job, self.repair_job):
            if job.active():
                job.advance(done, total)
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and self.busy():
            line.set_progress(done, total)

    @Slot()
    def stop_preflight(self) -> None:
        """End an Apply's checks (Review's progress line's Cancel, asked first): nothing has
        been written."""

        if self.mutation_job.cancellation is not None:
            self.mutation_job.stop()
            return
        if self._undo_preflight is not None:
            if self._undo_preflight.cancel():
                self._window.review_page.review_progress.stopping()
            return
        recheck = self._recheck_cancel
        if (
            recheck is not None
            and self.preflight_job.thread is None
            and self.mutation_job.thread is not None
        ):
            # 0.8.63 (T1005): Cancel while the write's re-check waits for a count.
            recheck.set()
            line = getattr(self._window.review_page, "review_progress", None)
            if line is not None:
                line.stopping()
            return
        if self.preflight_job.thread is None or self.preflight_job.cancellation is None:
            return
        self.preflight_job.cancellation.request_cancel()
        self.preflight_job.state = "stopping"
        # 0.8.61: a step that does not answer the Cancel is left behind (the guard's tick).
        self._check_guard.stop_requested()
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None:
            line.stopping()

    @Slot()
    def pause_preflight(self) -> None:
        """0.8.61: Pause the playlist search of an Apply's checks (Review's progress line): it
        stops at its next answer and keeps the folders it checked; Continue goes on."""

        if self.mutation_job.cancellation is not None:
            if self.mutation_job.pause():
                self._window.review_page.review_progress.run_controls(paused=True)
            return
        token = self.preflight_job.cancellation
        if self.preflight_job.thread is None or token is None:
            return
        token.request_pause()
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None:
            line.pausing()

    @Slot()
    def cancel_preflight(self) -> None:
        """0.8.61: Cancel an Apply paused in (or running) its playlist search; Review's progress
        line has asked first (the shared question, ``ui/job_choices``): nothing is written, the
        approval stays, and that search's folders are not kept."""

        if self._paused_preflight is not None and self.preflight_job.thread is None:
            label = "Bulk Apply" if self._paused_preflight.action == "bulk_apply" else "Apply"
            self._paused_preflight = None
            line = getattr(self._window.review_page, "review_progress", None)
            if line is not None:
                line.finish(keep_paused=False)
            self._window.review_page.review_action_status.setText(
                f"{label} cancelled · source unchanged; the approval stays"
            )
            return
        self.stop_preflight()

    @Slot()
    def continue_preflight(self) -> None:
        """0.8.61: Continue an Apply whose playlist search was paused: its checks run again,
        and the search goes on from the folders it had checked."""

        if self.mutation_job.cancellation is not None:
            if self.mutation_job.continue_():
                self._window.review_page.review_progress.run_controls()
            return
        request = self._paused_preflight
        if request is None or self.preflight_job.thread is not None:
            return
        self._paused_preflight = None
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None:
            line.finish(keep_paused=False)
        self._file_workflow_operation_id = uuid4().hex
        self._file_workflow_scope = request.scope
        self._window._record_workflow_activity(
            operation_kind="bulk_apply" if request.action == "bulk_apply" else "metadata_apply",
            event_type="STARTED",
            source_path=request.scope,
            message="Continuing an Apply whose playlist search was paused.",
            operation_id=self._file_workflow_operation_id,
            refresh_views=False,
        )
        self._start_file_preflight(
            request.action_callable,
            action=request.action,
            status=request.status,
            protected_paths=request.protected_paths,
            reservation=request.reservation,
        )

    def playlist_search(self) -> PlaylistSearch:
        """0.8.61 (part playlist-index): the playlist search of the check running on this
        thread: the saved settings' index, Pause from this check's token, and its progress
        ("X of Y folders checked · N % · time left") on Review's line."""

        token = running_check_token() or self.preflight_job.cancellation
        search = library_search(self._window._session_factory, self._window._user_settings)
        if getattr(self._queued_preview_context, "token", None) is not None:
            return search
        progress = ScopeProgress()

        def paused() -> bool:
            asked = getattr(token, "is_pause_requested", None)
            return callable(asked) and bool(asked())

        def report(done: int, total: int | None) -> None:
            if token is not None and token.is_cancelled():
                return
            progress.advance(done, total)
            now = time.monotonic()
            finished = total is not None and done >= total
            if not finished and now - self._preflight_detail_at < 0.25:
                return
            self._preflight_detail_at = now
            self.steps.emit_detail(search_detail(done, total, progress.eta_seconds()))

        def whole_check(previous_ns: int | None) -> None:
            # 0.8.64: Skip falls back on the last whole check (none: nothing to offer).
            if previous_ns is not None:
                self.steps.emit_skip_offer(known_from_words(previous_ns))

        def skip() -> bool:
            if not self._skip_whole_check.is_set():
                return False
            self.add_playlist_note(skip_note(search.index.whole_check_ns()))
            return True

        return search.with_controls(
            paused=paused, progress=report, skip=skip, on_whole_check=whole_check
        )

    def _unasked_lines(self, preflight: FileApplyPreflight | BulkApplyPreflight) -> tuple[str, ...]:
        return (
            *warning_lines(review_history(self._window._user_settings, preflight)),
            *preflight.folder_image_notes[:3],
            *not_approved_lines(preflight.not_approved),
        )

    def _notice_unasked_playlists(
        self,
        problems: Sequence[PlaylistProblem],
        notes: Sequence[PlaylistProblem] = (),
        history: tuple[str, ...] = (),
    ) -> None:
        """0.8.64: with Apply changes immediately on and nothing else to ask, the library folders
        the playlist search could not look in, and the playlist review's plain notes (a Kodi
        device whose playlist files weren't checked), are said on Review's progress line and in
        the Apply's History line instead of a confirmation."""

        self._immediate_history = "".join(f" {sentence}" for sentence in history)
        line = " ".join((*history, playlist_notice_line(problems, notes))).strip()
        if line:
            self.add_playlist_note(line)
            self.steps.emit_detail(line)
            self._window.review_page.review_action_status.setToolTip(line)

    def add_playlist_note(self, note: str) -> None:
        """0.8.64: words for the Apply's History line about its playlists (a Skip, library
        folders the search could not look in that changed after the confirmation or that the
        confirmation did not show)."""

        if note and note not in self._playlist_note:
            self._playlist_note = f"{self._playlist_note} {note}".strip()

    def playlist_check_step(self) -> str:
        """0.8.64: Preview's words for when the playlists were last checked ("" while
        playlists do not follow changes or the index is off)."""

        settings = self._window._user_settings
        if not checks_enabled(settings):
            return ""
        index = playlist_index_for(self._window._session_factory)
        facts = index.last_apply_search
        whole = facts.whole_check_ns if facts is not None else index.whole_check_ns()
        return f"{age_words(whole)}."

    def _preflight_paused(self) -> bool:
        token = self.preflight_job.cancellation
        return token is not None and token.is_pause_requested() and not token.is_cancelled()

    def _finish_paused_preflight(self, action: Literal["apply", "bulk_apply"] | None) -> None:
        """0.8.61: the Apply's playlist search paused: nothing was written, the approval stays,
        the folders it checked are kept, and the line offers Continue and Cancel."""

        self._window.review_queue_controller.clear_review_continuation()
        self._drop_preflight_reservation()  # 0.8.63: Continue runs the checks (and reserves) again
        label = "Bulk Apply" if action == "bulk_apply" else "Apply"
        request = self._running_preflight
        self._paused_preflight = request
        status = self._window.review_page.review_action_status
        status.setText(f"{label} paused · source unchanged; Continue goes on with the search")
        status.setToolTip(
            "The search for playlists that name the file was paused. The folders it checked "
            "are kept, so Continue goes on from there; nothing was written and the approval "
            "stays. Cancel ends the Apply."
        )
        self._record_apply_activity(
            bulk=action == "bulk_apply",
            event_type="CANCELLED",
            message=(
                f"{label} paused during the playlist search; nothing was written. Continue "
                "goes on from the folders it checked."
            ),
        )
        line = getattr(self._window.review_page, "review_progress", None)
        if line is not None and request is not None:
            line.paused(
                "Paused · the playlist search kept the folders it checked; Continue goes on"
            )
        elif line is not None:
            self._progress_finish()

    def _stop_stalled_preflight(self, step: str, limit_seconds: float) -> None:
        """0.8.61: a step of the checks made no progress for Cancel stalled Apply checks after:
        stop the checks as Stop does, and say which step stalled."""

        self._preflight_stall = (
            f"{step_name(step) or 'A check before the write'} made no progress for "
            f"{limit_words(limit_seconds)}"
        )
        self.stop_preflight()

    def _leave_preflight_behind(self) -> None:
        """0.8.61: the running check did not answer Stop within a few seconds (a read stuck in
        the system, a loop in a damaged file's parser): stop waiting for it. It only reads; its
        thread ends on its own, and its result, of an older generation, is ignored."""

        job = self.preflight_job
        if job.thread is None:
            return
        self._preflight_generation += 1
        thread_lifetime.leave_behind(job.thread, job.worker)
        action = self._file_preflight_action
        job.thread = None
        job.worker = None
        job.cancellation = None
        self._file_preflight_action = None
        self._check_guard.end()
        self._window.review_selection_controller.update_file_write_actions()
        self._window.review_queue_controller.clear_review_continuation()
        if self._window._close_after_scan:
            self._window._close_after_scan = False
            self._progress_finish()
            self._window.close()
            return
        self._finish_stopped_preflight(action, left_behind=True)

    def _preflight_step(self, text: str) -> None:
        """A preflight step (on the worker): say it, or end here when Cancel was confirmed."""

        if self._preflight_stopped():
            raise PreflightStopped("Cancelled before anything was written.")
        if getattr(self._queued_preview_context, "token", None) is None:
            self.steps.emit_step(text)

    def _folder_progress(self, recovery_root: Path | None = None) -> Callable[[int], None]:
        """0.8.61: a walk's progress reporter for the check running on this thread. The walk
        may call it from its own threads (the recovery walk's child process is read on one), so
        it is bound to this check's token here: a check left behind never reports into the
        next check's line. At most four reports a second reach the line.

        0.8.62: ``recovery_root``: the recovery check's, which names the files counted so far
        ("Checking the recovery folder… 12,345 files so far · 2,000 folders") from the walk it
        waits for (``recovery_walk_counts``, no I/O)."""

        if getattr(self._queued_preview_context, "token", None) is not None:
            return lambda _folders: None
        token = running_check_token() or self.preflight_job.cancellation

        def report(folders: int) -> None:
            now = time.monotonic()
            if (token is not None and token.is_cancelled()) or (
                now - self._preflight_detail_at < 0.25
            ):
                return
            self._preflight_detail_at = now
            if recovery_root is None:
                self.steps.emit_detail(folders_detail(folders))
                return
            counts = recovery_walk_counts(recovery_root)
            files = None if counts is None else counts[1]
            self.steps.emit_detail(recovery_detail(folders, files))

        return report

    def _recovery_recheck(
        self,
        recovery_root: Path,
        *,
        planned_file_count: int,
        planned_bytes: int,
        confirmed: RecoveryCapacityAssessment,
        reservation: ApplyReservation | None,
        paths: tuple[Path, ...],
        manifests: tuple[MutationManifest, ...],
        accepted_moves: tuple[Path, ...] = (),
        parts: Mapping[str, tuple[int, int]] | None = None,
    ) -> Callable[[], None]:
        """0.8.63: the confirmed write's last recovery check, for its worker to call before it
        changes anything (``ui/recovery_recheck.py``). A refusal stops the write with the
        reason; its files stay approved in Review.

        T1005: the check holds the Apply's reservation (finding 8), and while it waits for a
        count the Apply's progress line offers Cancel (``stop_preflight``), which ends the wait
        with nothing written; the verified write after it can't be cancelled, as before."""

        controls = self._window.backup_controls
        progress = self._folder_progress(recovery_root)
        cancel = threading.Event()
        self._recheck_cancel = cancel
        self._recheck_cancelled = False
        workflow = self._file_workflow_operation_id

        factory = self._window._create_ui_automation_service
        settings = self._window._user_settings
        session_factory = self._window._session_factory
        navidrome = settings.media_server_navidrome

        def recheck() -> None:
            self.steps.emit_step(STEP_RECOVERY_CHECK)
            self.steps.emit_cancellable(True)
            try:
                try:
                    with collect_external_edits() as edits:
                        recheck_confirmed_recordings(session_factory, settings, manifests)
                except (MetadataMutationError, OSError, ValueError) as exc:
                    if (
                        isinstance(exc, WriteRefusedError)
                        and exc.refusal.reason == "source_changed"
                    ) or (isinstance(exc, MetadataMutationError) and exc.kind == "source_changed"):
                        raise _RecordingRefused(
                            _RecordingBlocked(
                                workflow, cancel, f"Nothing was written. {exc}", tuple(edits)
                            )
                        ) from exc
                    raise RecoveryRecheckRefused(f"Nothing was written. {exc}") from exc
                if navidrome.enabled or accepted_moves:
                    service = factory()
                    try:
                        waiting = service.unread_navidrome_tag_changes(manifests)
                        if accepted_moves and waiting != accepted_moves:
                            raise ValueError(
                                "The moves waiting for Navidrome changed. Preview Apply again."
                            )
                        service.require_moves_read_by_navidrome(
                            waiting,
                            write_now=bool(accepted_moves),
                            progress=lambda _done, _total, words: self.steps.emit_step(words),
                            is_cancelled=cancel.is_set,
                        )
                    except ValueError as exc:
                        if cancel.is_set():
                            raise RecoveryRecheckCancelled(str(exc)) from exc
                        raise RecoveryRecheckRefused(f"Nothing was written. {exc}") from exc
                    finally:
                        service.close()
                recheck_before_write(
                    controls,
                    recovery_root,
                    planned_file_count=planned_file_count,
                    planned_bytes=planned_bytes,
                    confirmed=confirmed,
                    reservation=reservation,
                    progress=progress,
                    cancelled=cancel.is_set,
                    parts=parts,
                )
            except RecoveryRecheckCancelled:
                self._recheck_cancelled = True
                raise
            except _RecordingRefused:
                raise
            except (RecoveryRecheckRefused, RecoveryCapacityError) as refused:
                self._failed_apply_paths = paths
                message = str(refused)
                if not message.startswith("Nothing was written"):
                    message = (
                        "Nothing was written: the recovery folder could not be checked again. "
                        + message
                    )
                raise RecoveryRecheckRefused(message) from refused
            finally:
                self.steps.emit_cancellable(False)

        return recheck

    def _recheck_conductors(
        self, members: Iterable[tuple[MutationManifest, str]], *, after_repair: bool = False
    ) -> None:
        """Check every retained preview on the worker, including after a repair.

        The rebuilt plan uses the window's settings, which may differ from what was
        saved while repairs were running. Refuse inside the repair's rollback boundary.
        """
        with self._window._session_factory() as session:
            settings = UserSettingsRepository(session).read()
            enabled = settings.fill_missing_conductor
            credited = settings.fill_missing_orchestra or settings.fill_missing_soloists
            for manifest, candidate_id in members:
                if (
                    enabled
                    or credited
                    or has_credits(manifest)
                    or (manifest.managed_values.conductor is not None)
                ):
                    try:
                        recheck_manual_conductor(session, manifest, candidate_id, enabled=enabled)
                        recheck_manual_credits(session, manifest, candidate_id, settings=settings)
                    except ValueError as exc:
                        if after_repair:
                            raise RepairRefused(
                                f"{member_name(manifest)}: {exc}", paths=(manifest.source.path,)
                            ) from exc
                        self._failed_apply_paths = (manifest.source.path,)
                        raise MetadataMutationError(
                            f"Nothing was written. {member_name(manifest)}: {exc}"
                        ) from exc

    def _converted_reassessment(
        self, reservation: ApplyReservation | None
    ) -> Callable[[Path, int, int, tuple[Path, ...]], None] | None:
        """0.8.63 (T1006 finding 2): the check of a rebuilt write after its conversion, with the
        real sizes (``convert_first_capacity.reassess_after_conversion``): ``(root, tag backup
        files, tag backup bytes, converted files)``; RepairRefused when it would pass a recovery
        limit (the caller puts the conversions back). None without a reservation."""

        if reservation is None:
            return None
        controls = self._window.backup_controls

        def reassess(
            root: Path, backup_count: int, backup_bytes: int, converted: tuple[Path, ...]
        ) -> None:
            refusing = convert_first_capacity.reassess_after_conversion(
                reservation,
                controls.configured_spelling(root),
                lambda **options: controls.assess_recovery_capacity(root, **options),
                backup_count=backup_count,
                backup_bytes=backup_bytes,
                converted=converted,
            )
            if refusing is not None:
                raise RepairRefused(convert_first_capacity.refusal_words(refusing))

        return reassess

    def _preflight_folders(self, folders: int) -> None:
        """0.8.61: a walk's progress, reported on the check's own thread."""

        self._folder_progress()(folders)

    def _preflight_stopped(self) -> bool:
        # 0.8.61: the token of the check running on this thread first (a check left behind
        # still sees its own Stop, never the next check's).
        token = (
            getattr(self._queued_preview_context, "token", None)
            or running_check_token()
            or self.preflight_job.cancellation
        )
        return token is not None and token.is_cancelled()

    def _record_apply_activity(
        self,
        *,
        bulk: bool,
        event_type: Literal["COMPLETED", "FAILED", "CANCELLED", "BLOCKED"],
        message: str,
        refresh_views: bool = True,
    ) -> None:
        """A terminal workflow event of the running Apply, under its STARTED scope."""

        if event_type == "COMPLETED" and self._playlist_note:
            # 0.8.64: Skip is recorded in the Apply's History line.
            message = f"{message.rstrip()} {self._playlist_note}"
        self._playlist_note = ""
        self._window._record_workflow_activity(
            operation_kind="bulk_apply" if bulk else "metadata_apply",
            event_type=event_type,
            source_path=self._file_workflow_scope,
            message=message,
            operation_id=self._file_workflow_operation_id,
            refresh_views=refresh_views,
        )
        self._file_workflow_operation_id = None

    def _end_run_activity(
        self, event_type: Literal["COMPLETED", "CANCELLED", "BLOCKED"], text: str
    ) -> None:
        """End what Activity shows of an Apply that began whole and went on in parts."""

        if self._file_workflow_operation_id is not None:
            self._record_apply_activity(bulk=True, event_type=event_type, message=text)

    def _refused(
        self,
        done: str,
        verb: str,
        *,
        ask: bool = False,
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """0.8.x (unreleased, part X5): refuse an Apply before it starts while this window may
        not write, and say why, in Review's status line, the window's and the banner. 0.9.7: at
        a click (``ask`` or ``retry``) it also asks whether to switch to writing."""

        status = self._window.review_page.review_action_status

        def show(text: str) -> None:
            status.setText(review_status_words(text))
            status.setToolTip(text)

        if not self._window.writer_lease_controller.refuse_review_change(
            done, verb, show, ask=ask, retry=retry
        ):
            return False
        self._window.review_queue_controller.clear_review_continuation()
        return True

    def _show_refused_write(self, done: str, verb: str = "apply", *, writing: bool = False) -> None:
        """An Apply the writer lease refused on its job (the lease lost after it started): say
        so as visibly as a refusal before it starts. The check before the files (``writing``
        False) wrote nothing; a refused write job may have written a file before its record was
        refused, so it says "stopped" and leaves that file to the next startup recovery."""

        status = self._window.review_page.review_action_status
        lease = self._window.writer_lease_controller
        text = lease.review_refusal_text(done, verb)
        if writing:
            text += " A file already written is checked by the next startup recovery."

        def show(shown: str) -> None:
            status.setText(review_status_words(shown))
            status.setToolTip(shown)

        self._window.review_queue_controller.clear_review_continuation()
        lease.show_review_refusal(text, show)

    def _start_file_preflight(
        self,
        action_callable: Callable[[], object],
        *,
        action: Literal["apply", "bulk_apply"],
        status: str,
        protected_paths: tuple[Path, ...] = (),
        reservation: ApplyReservation | None = None,
        checked_count: int = 0,
    ) -> None:
        page = self._window.review_page
        # 0.8.63 (T1005 finding 8): the checks own the Apply's reservation until they hand it to
        # the write; any other ending gives it back.
        self._drop_preflight_reservation()
        if reservation is not None:
            reservation.reopen()  # Continue runs the checks (and reserves) again
        self._preflight_reservation = reservation
        if self._window._has_active_job(
            ignore_identification=True,
            ignore_library_processing=bool(protected_paths),
            ignore_automatic_plex=True,
            ignore_cover_discovery=True,
        ) or self._window._background_processing_conflicts(protected_paths):
            self._drop_preflight_reservation()
            self._window.review_queue_controller.clear_review_continuation()
            message = "Apply safety checks could not start because another task became active."
            page.review_action_status.setText(message)
            if self._file_workflow_operation_id is not None:
                self._record_apply_activity(
                    bulk=action == "bulk_apply", event_type="BLOCKED", message=message
                )
            return
        self._file_preflight_action = action
        self._skip_whole_check.clear()
        self._playlist_note = ""
        self._immediate_history = ""
        self._job_paths = frozenset(path.absolute() for path in protected_paths)
        # 0.8.61: what Continue runs again if the playlist search is paused.
        self._paused_preflight = None
        self._running_preflight = _PreflightRequest(
            action_callable,
            action,
            status,
            protected_paths,
            self._file_workflow_scope,
            reservation,
        )
        job = self.preflight_job
        job.begin(None)
        job.thread = QThread(self._window)
        # The checks read and change nothing: Cancel (Review's progress line) is always safe.
        job.cancellation = ScanCancellationToken()
        # 0.8.x (unreleased, part X5): a refusal of the writer lease comes back as a result.
        # 0.8.61: every result names its check (a check left behind is ignored).
        self._preflight_generation += 1
        self._preflight_stall = None
        job.worker = ApplyCheckWorker(
            self._preflight_generation, job.cancellation, refusing_lease(action_callable)
        )
        job.started_at = time.monotonic()
        job.total = max(1, checked_count, len(protected_paths))
        job.worker.moveToThread(job.thread)
        job.worker.finished.connect(self._on_check_finished)
        job.worker.failed.connect(self._on_check_failed)
        job.worker.finished.connect(job.worker.deleteLater)
        job.worker.failed.connect(job.worker.deleteLater)
        self._progress_start(
            run_words.RUN_CHECK(),
            status,
            cancellable=True,
        )
        self._check_guard.begin(STEP_PREPARING)
        self._window.review_selection_controller.update_file_write_actions()
        thread_lifetime.start_worker(job.thread, job.worker)

    @Slot(int, object)
    def _on_check_finished(self, generation: int, result: object) -> None:
        if generation == self._preflight_generation:
            self._on_file_preflight_finished(result)

    @Slot(int, str)
    def _on_check_failed(self, generation: int, message: str) -> None:
        if generation == self._preflight_generation:
            self._on_file_preflight_failed(message)

    def _finish_file_preflight_thread(self) -> Literal["apply", "bulk_apply"] | None:
        self._check_guard.end()
        job = self.preflight_job
        thread = job.thread
        if thread is not None and thread_lifetime.release_worker(thread, job.worker):
            thread.deleteLater()
        action = self._file_preflight_action
        job.thread = None
        job.worker = None
        job.cancellation = None
        self._file_preflight_action = None
        self._window.review_selection_controller.update_file_write_actions()
        return action

    def _finish_stopped_preflight(
        self, action: Literal["apply", "bulk_apply"] | None, *, left_behind: bool = False
    ) -> None:
        """The user cancelled the checks: nothing was written; the decision stays approved.

        0.8.61: a cancel by the time bound says which step stalled, in the status line, the
        activity record and a warning; ``left_behind``: the step did not answer the Cancel and
        was left to finish on its own (it only reads)."""

        self._window.review_queue_controller.clear_review_continuation()
        self._drop_preflight_reservation()  # 0.8.63 (T1005 finding 8)
        label = "Bulk Apply" if action == "bulk_apply" else "Apply"
        stall = self._preflight_stall
        self._preflight_stall = None
        status = self._window.review_page.review_action_status
        if stall is not None:
            message = (
                f"{label} cancelled: {stall}. Nothing was changed and the approval stays. "
                "Apply again to retry; if it stalls again, check that the file and the "
                "library's storage are reachable, or run the integrity check on the file."
            )
            status.setText(f"{label} cancelled · a check stalled; source unchanged")
            status.setToolTip(message)
            self._record_apply_activity(
                bulk=action == "bulk_apply", event_type="BLOCKED", message=message
            )
            self._progress_finish()
            if self._window.isVisible():
                self._window._show_operation_warning(f"{label} cancelled before writing", message)
            return
        status.setText(f"{label} cancelled before writing · source unchanged; the approval stays")
        status.setToolTip(
            "The check that was running did not answer the Cancel; it finishes on its own and "
            "its result is ignored."
            if left_behind
            else ""
        )
        self._record_apply_activity(
            bulk=action == "bulk_apply",
            event_type="CANCELLED",
            message=f"{label} was cancelled during its checks; nothing was written.",
        )
        self._progress_finish()

    def _drop_preflight_reservation(self) -> None:
        """0.8.63 (T1005 finding 8): the checks ended without a write: their reservation goes
        back (a check still running gives its own back as soon as it makes it)."""

        reservation, self._preflight_reservation = self._preflight_reservation, None
        if reservation is not None and not reservation.handed_to_write:
            reservation.give_back()

    @Slot(object)
    def _on_file_preflight_finished(self, result: object) -> None:
        self._presenting_apply_preflight = True
        try:
            self._present_preflight_result(result)
        finally:
            self._presenting_apply_preflight = False
            # 0.8.63 (T1005 finding 8): a confirmation declined, a refusal, a warning answered
            # No, a result of no use: no write took the reservation, so it goes back.
            self._drop_preflight_reservation()

    def _present_preflight_result(self, result: object) -> None:
        page = self._window.review_page
        stopped = self._preflight_stopped()
        paused = self._preflight_paused()
        action = self._finish_file_preflight_thread()
        if self._window._close_after_scan:
            self._window._close_after_scan = False
            self._progress_finish()
            self._window.close()
            return
        if stopped:
            self._finish_stopped_preflight(action)
            return
        if isinstance(result, PreparedRun):
            self._progress_finish()
            if self._window._background_processing_conflicts(result.paths):
                self._window.review_queue_controller.clear_review_continuation()
                page.review_action_status.setText(
                    waits_for("the background read of the selected file")
                )
                return
            if result.confirmed_while_queued:
                self._write_run(result)
                return
            again: list[frozenset[str]] = []
            confirmed = confirm_write(self._window, result.prompt, on_preview_again=again.append)
            if again or (confirmed and result.insufficient_space):
                self._preview_run(
                    tuple(
                        (Path(row["path"]), row["candidate_id"])
                        for row in result.arguments["selections"]
                    ),
                    result.omitted,
                    result.keep,
                    use_history=True,
                    expected_approvals=result.arguments["_prepared"][0]["approvals"],
                )
            elif confirmed:
                self._write_run(result)
            else:
                self._window.review_queue_controller.clear_review_continuation()
                self._end_run_activity("CANCELLED", "Apply was cancelled; sources unchanged.")
            return
        if paused and isinstance(result, PlaylistSearchPaused):
            self._finish_paused_preflight(action)
            return
        bulk = action == "bulk_apply"
        if isinstance(result, WriteRefused):
            # 0.8.x (unreleased, part X5): the approval's renewal was refused by the lease.
            self._show_refused_write("Not applied")
            self._record_apply_activity(bulk=bulk, event_type="BLOCKED", message=result.message)
            self._progress_finish()
            return
        if isinstance(result, (FileApplyPreflight, BulkApplyPreflight)) and not (
            result.recovery_capacity.allowed
        ):
            self._window.review_queue_controller.clear_review_continuation()
            message = result.recovery_capacity.message
            page.review_action_status.setText("Apply blocked by recovery capacity limit")
            page.review_action_status.setToolTip(message)
            self._record_apply_activity(bulk=bulk, event_type="BLOCKED", message=message)
            self._window._show_operation_warning("Recovery location limit reached", message)
        elif (
            action == "apply"
            and isinstance(result, FileApplyPreflight)
            and result.write_refusal is not None
        ):
            # 0.7.56: the rehearsal predicts the writer would refuse this write.
            self._window.review_queue_controller.clear_review_continuation()
            message = result.write_refusal.message
            damaged = result.write_refusal.reason == "damaged_source"
            # 0.8.64: an older audit's finding today's audit could not check again: unknown.
            unknown = result.write_refusal.reason == "integrity_outdated"
            page.review_action_status.setText(
                words.QUEUE_SKIP_DAMAGE()
                if damaged
                else words.QUEUE_SKIP_OLD()
                if unknown
                else words.QUEUE_REFUSED()
            )
            shown = (
                words.QUEUE_OLD_REASON()
                if unknown and message == words.QUEUE_OLD_REASON.text
                else display_status(message)
            )
            page.review_action_status.setToolTip(shown)
            self._record_apply_activity(bulk=False, event_type="BLOCKED", message=message)
            self._window._show_operation_warning(
                words.QUEUE_DAMAGED_KEPT()
                if damaged
                else words.COVERS_WRITE_RECHECK()
                if unknown
                else words.QUEUE_REFUSED_TITLE(),
                shown,
            )
        elif action == "apply" and isinstance(result, FileApplyPreflight):
            self._present_file_apply_confirmation(result)
        elif action == "bulk_apply" and isinstance(result, BulkApplyPreflight):
            self._present_bulk_apply_confirmation(result)
        else:
            self._window.review_queue_controller.clear_review_continuation()
            message = "Apply safety check returned no usable result; source unchanged."
            page.review_action_status.setText(message)
            if self._file_workflow_operation_id is not None:
                self._record_apply_activity(bulk=bulk, event_type="FAILED", message=message)
        # A write that started keeps the line; anything else ends it here.
        self._progress_finish()

    @Slot(str)
    def _on_file_preflight_failed(self, message: str) -> None:
        stopped = self._preflight_stopped()
        paused = self._preflight_paused()
        action = self._finish_file_preflight_thread()
        self._drop_preflight_reservation()  # 0.8.63 (T1005 finding 8)
        self._window.review_queue_controller.clear_review_continuation()
        if self._window._close_after_scan:
            self._window._close_after_scan = False
            self._progress_finish()
            self._window.close()
            return
        if stopped:
            self._finish_stopped_preflight(action)
            return
        if paused and message == PAUSED_MESSAGE:
            # 0.8.61: Pause during the playlist search (it raised PlaylistSearchPaused).
            self._finish_paused_preflight(action)
            return
        label = "Bulk Apply" if action == "bulk_apply" else "Apply"
        self._window.review_page.review_action_status.setText(
            f"{label} unavailable · source unchanged"
        )
        safe_message = safe_status_error(message)
        if safe_message.startswith(_QUEUED_REVIEW_CHANGED):
            self._mark_queued_apply_refusal(tuple(self._job_paths), safe_message)
        shown = display_status(safe_message)
        self._window.review_page.review_action_status.setToolTip(shown)
        self._record_apply_activity(
            bulk=action == "bulk_apply", event_type="FAILED", message=safe_message
        )
        self._progress_finish()
        if self._window.isVisible():
            self._window._show_operation_warning(
                f"{label} unavailable",
                f"No MP3 was changed.\n\n{shown}",
            )

    def _selected_file_manifest(self) -> tuple[MutationManifest, ReviewDecisionTarget]:
        page = self._window.review_page
        spans = self._window.review_selection_controller.selection_spans()
        if spans.count != 1 or spans.first is None:
            raise MetadataMutationError("Select exactly one current Review proposal.")
        row = spans.first
        if not 0 <= row < len(self._window._review_items):
            raise MetadataMutationError("The selected Review row is stale.")
        item = self._window.review_queue_controller.review_item_at_row(row)
        candidate = next(
            (
                value
                for value in self._window.review_selection.candidates
                if value.id == self._window.review_selection.candidate_id
            ),
            None,
        )
        if candidate is None:
            raise MetadataMutationError("The selected Review candidate is stale.")
        manifest, target, _skipped, _hold = self._build_file_manifest(
            path=Path(item.path),
            candidate_id=candidate.id,
            lock_filename=page.lock_filename_field_checkbox.isChecked(),
            lock_title=page.lock_title_field_checkbox.isChecked(),
            lock_artist=page.lock_artist_field_checkbox.isChecked(),
            lock_album=page.lock_album_field_checkbox.isChecked(),
        )
        return manifest, target

    def _build_file_manifest(
        self,
        *,
        path: Path,
        candidate_id: str,
        lock_title: bool,
        lock_artist: bool,
        lock_album: bool,
        lock_filename: bool = False,
        defer_album_copies: bool = False,
    ) -> tuple[MutationManifest, ReviewDecisionTarget, Path | None, str | None]:
        """The exact manifest, its target, a name already taken and why the path stays."""

        built, target = self._build_safe_manifest(
            path=path,
            candidate_id=candidate_id,
            lock_title=lock_title,
            lock_artist=lock_artist,
            lock_album=lock_album,
            lock_filename=lock_filename,
            defer_album_copies=defer_album_copies,
        )
        return (
            built.manifest,
            target,
            built.skipped_occupied_destination,
            built.path_change_hold,
        )

    def _build_safe_manifest(
        self,
        *,
        names_policy: TakenNames | None = None,
        path: Path,
        candidate_id: str,
        lock_title: bool,
        lock_artist: bool,
        lock_album: bool,
        lock_filename: bool = False,
        defer_album_copies: bool = False,
    ) -> tuple[CollisionSafeMutationManifest, ReviewDecisionTarget]:
        """Build one exact manifest using only captured values safe for a worker thread."""

        # Database lookups and durable Review authority use the exact absolute
        # pathname the user reviewed.  Path.resolve() may rewrite a valid SMB or
        # Windows alias and make that same file appear absent from inventory.
        source = path.absolute()
        backup_value = self._window._user_settings.backup_directory
        if not backup_value:
            raise MetadataMutationError("Choose a backup directory in Safety settings first.")
        backup_root = absolute_path_spelling(backup_value)

        with self._window._session_factory() as session:
            roots = RootRepository(session).list_roots()
            inventory = InventoryRepository(session).get_by_path(source)
            approved_decision = IdentificationReviewRepository(session).get_approved_decision(
                source, candidate_id
            )
            # 0.7.96 part B: the fields the decision clears.
            cleared = (
                ()
                if approved_decision is None
                else IdentificationReviewRepository(session).decision_clears(approved_decision.id)
            )
            # 0.7.90 (part B): the numbers a reviewer supplied (review.approve_values).
            release_context = IdentificationReviewRepository(session).get_candidate_release_context(
                candidate_id
            )
            classical_tags = (
                plan_classical_work_tags(session, approved_decision, source)
                if self._window._user_settings.classical_work_tags
                else None
            )
            conductor = (
                manual_conductor(
                    session,
                    inventory,
                    approved_decision,
                    enabled=self._window._user_settings.fill_missing_conductor,
                )
                if inventory is not None and approved_decision is not None
                else None
            )
            credits = (
                manual_credits(session, inventory, approved_decision, self._window._user_settings)
                if inventory is not None and approved_decision is not None
                else {}
            )
        if approved_decision is None:
            raise MetadataMutationError(
                "Approve this exact Review proposal before applying file changes."
            )
        kept_text = approved_decision.keep_current_text_fields or frozenset()
        lock_title = lock_title or "title" in kept_text
        lock_artist = lock_artist or "artist" in kept_text
        lock_album = lock_album or "album" in kept_text
        library_root = containing_mutation_root(source, roots, self._window._user_settings)
        if library_root is None or inventory is None:
            raise MetadataMutationError(
                "The source must belong to an available saved library root (scan root or "
                "configured Plex library root) and current inventory."
            )
        identity = capture_source_identity(source)
        inventory = checked_review_recording(
            self._window._session_factory,
            self._window._user_settings,
            identity,
            inventory,
            approved_decision,
            preview_gate=lambda: not self._window._safe_mode,
        )
        if approved_decision.needs_date_reapproval(inventory.date, cleared):
            raise MetadataMutationError(LEGACY_YEAR_REAPPROVAL)
        from beatneat.application.review_album_artist import ReviewAlbumArtistRules

        album_artist_rules = ReviewAlbumArtistRules(
            self._window._session_factory,
            lambda: self._window._user_settings,
            artist_cache=self._window._library_spelling_cache(),
            album_cache=self._window._library_album_cache(),
        )
        # 0.9.10: an approval that holds another spelling than your own pick is made again.
        artist_reapproval = (
            None
            if lock_artist
            else album_artist_rules.artist_reapproval(approved_decision, inventory.artist)
        )
        if artist_reapproval is not None:
            raise MetadataMutationError(artist_reapproval)
        # A lock keeps the current value as the approval spelled it: an approval that writes
        # the file records kept look-alike punctuation repaired (0.7.20, the service's rule).
        effective_title = (
            kept_value_as_approved(inventory.title, approved_decision.proposed_title)
            if lock_title
            else approved_decision.proposed_title
        )
        effective_artist = (
            kept_value_as_approved(inventory.artist, approved_decision.proposed_artist)
            if lock_artist
            else approved_decision.proposed_artist
        )
        effective_album = (
            kept_value_as_approved(inventory.album, approved_decision.proposed_album)
            if lock_album
            else approved_decision.proposed_album
        )
        spelling = self._window._user_settings.write_display_only_spelling
        effective_title = (
            keep_file_display_spelling(inventory.title, effective_title, spelling)
            or effective_title
        )
        effective_artist = (
            keep_file_display_spelling(inventory.artist, effective_artist, spelling)
            or effective_artist
        )
        effective_album = keep_file_display_spelling(
            inventory.album, effective_album or inventory.album, spelling
        )
        kept = approved_decision.kept_release_values
        effective_album_artist, album_locked, _convergence = album_artist_rules.plan_album_artist(
            inventory=inventory,
            decision_album=approved_decision.proposed_album,
            album=effective_album,
            researched=release_context,
            artist=effective_artist,
            lock_artist=lock_artist,
            lock_album=lock_album,
            candidate_id=candidate_id,
            kept_release=kept,
            report_convergence=False,
        )
        effective_album_artist = keep_file_display_spelling(
            inventory.album_artist, effective_album_artist, spelling
        )
        written_date = approved_decision.proposed_date or inventory.date
        # 0.8.62: the automation service's rule (ruling dm: a junk genre is never
        # carried; the field policy keeps the file's own). "approval or file" wrote a
        # file's "BadMusic" for an approval without a genre, which the write's durable
        # Review authority refused (a production Bulk Apply stopped at that file).
        written_genre = (
            None
            if "genre" in cleared
            else review_written_genre(
                genre_policy_for(self._window._session_factory, self._window._user_settings),
                approved_decision.proposed_genre,
                inventory.genre,
                field_policy=self._window._user_settings.field_policy_genre,
            )
        )
        positions, _verified = written_positions(
            self._window._user_settings.album_change_track_numbers,
            album_changed=not album_locked
            and metadata_change_proposed(inventory.album, effective_album),
            researched=release_context,
            current=(
                inventory.track_number,
                inventory.track_total,
                inventory.disc_number,
                inventory.disc_total,
            ),
            keep_unverified=True,
        )
        track_number, track_total, disc_number, disc_total = keep_approved_positions(
            positions, kept
        )
        # Never kept under a hidden name (0.7.27), and (0.8.x, unreleased) a kept path too long
        # to write is renamed to fit or refused by over_long_paths, as the automation service
        # renders it (application/over_long_paths.write_target).
        write_to = write_target(
            source=source,
            library_root=library_root,
            mode=(
                "keep_current"
                if self._window._user_settings.path_update_mode == KEEP_CURRENT_PATH_MODE
                else "standardized"
            ),
            template=self._window._user_settings.naming_template,
            metadata=NamingMetadata(
                album_artist=effective_album_artist,
                album=effective_album,
                title=effective_title,
                disc_number=disc_number,
                disc_total=disc_total,
                track_number=track_number,
                track_total=track_total,
                artist=effective_artist,
            ),
            include_disc_when_single=self._window._user_settings.include_disc_when_single,
            keep_filename=lock_filename or approved_decision.keep_current_filename,
            limits=filename_limits(self._window._user_settings, library_root),
            # 0.8.37 (part LA): as the automation service renders it.
            visible_folders=self._window._user_settings.hidden_folders == "make_visible",
            over_long=self._window._user_settings.over_long_paths,
            # 0.9.2: the year and the other values all songs of the album share.
            album_names=album_namer(
                self._window._session_factory,
                source=source,
                template=self._window._user_settings.naming_template,
                library_root=library_root,
                limits=filename_limits(self._window._user_settings, library_root),
                date=None if "date" in cleared else written_date,
                genre=written_genre,
            ),
        )
        target_relative = write_to.relative
        # 0.7.50: the service's rule for the file's MusicBrainz release identity (an approval
        # that recorded another album than the researched one kept the current album).
        release_identity = plan_write_release_identity(
            self._window._session_factory,
            source=source,
            candidate_id=candidate_id,
            current_album=inventory.album,
            current_album_artist=inventory.album_artist,
            current_artist=inventory.artist,
            written_album=effective_album,
            written_album_artist=effective_album_artist,
            written_artist=effective_artist,
            album_kept=album_locked,
        )
        # 0.7.95 (ruling cl): as the automation service writes it.
        album_frames = plan_album_frames(
            self._window._user_settings.album_write_original_frames,
            album_written=not album_locked,
            date=(None if "date" in cleared else written_date),
            album_artist=effective_album_artist,
            suffix=path.suffix,
            date_cleared="date" in cleared,
            without_date=self._window._user_settings.album_frames_without_date,
        )
        song_artists = None
        settings = self._window._user_settings
        if settings.fill_missing_song_artists:
            with self._window._session_factory() as session:
                song_artists = plan_song_artists(
                    session,
                    candidate_id,
                    source,
                    artist=effective_artist,
                    album=effective_album,
                    musicbrainz=release_identity.tags,
                    album_kept=album_locked,
                    artist_kept=lock_artist or settings.field_policy_artist == "never_change",
                    id3v24=settings.song_artists_id3v24,
                )
        sort_names = None
        if settings.fill_missing_sort_names:
            with self._window._session_factory() as session:
                sort_names = plan_sort_names(
                    session,
                    candidate_id,
                    source,
                    artist=effective_artist,
                    album_artist=effective_album_artist,
                    album=effective_album,
                    musicbrainz=release_identity.tags,
                    context=release_identity.context,
                    album_kept=album_locked,
                    album_frames=album_frames,
                )
        collision_safe = build_collision_safe_mutation_manifest(
            taken_names=names_policy or TakenNames(self._window._session_factory, settings),
            decision_id=approved_decision.id,
            source=identity,
            managed_values=ManagedID3Values(
                title=effective_title,
                artist=effective_artist,
                album_artist=effective_album_artist,
                album=effective_album,
                track_number=None if "track" in cleared else track_number,
                track_total=None if "track" in cleared else track_total,
                disc_number=None if "disc" in cleared else disc_number,
                disc_total=None if "disc" in cleared else disc_total,
                date=(None if "date" in cleared else written_date),
                genre=written_genre,
                composer=approved_decision.proposed_composer,
                producer=approved_decision.proposed_producer,
                publisher=approved_decision.proposed_publisher,
                musicbrainz=release_identity.tags,
                disc_title=apply_disc_title_plan(
                    self._window._session_factory,
                    self._window._user_settings,
                    approved_decision,
                    source,
                    disc=None if "disc" in cleared else disc_number,
                    track=None if "track" in cleared else track_number,
                    album=effective_album,
                    album_locked=album_locked,
                ),
                classical_tags=classical_tags,
                conductor=conductor,
                orchestra=credits.get("orchestra"),
                soloists=credits.get("soloists"),
                sort_names=sort_names,
                song_artists=song_artists,
                album_frames=album_frames,
                cleared=cleared,
                # 0.8.61: as the automation service writes it (wav_riff_info_tags).
                keep_artist_list_version=keep_artist_list_version(source, settings),
                **wav_info_choices(source, self._window._user_settings),
                **matroska_choices(source, self._window._user_settings),
            ),
            library_root=library_root,
            target_relative_path=target_relative,
            backup_root=backup_root,
            carry_companions=True,
            intake_folders=self._window._user_settings.intake_folders,
            copy_shared_album_images=(
                self._window._user_settings.copy_shared_album_images and not defer_album_copies
            ),
            allow_folder_companions=bool(
                album_artist_key(inventory.album_artist, inventory.artist)
                and album_title_key(inventory.album)
            ),
        )
        # 0.8.67: as the automation service: a song Navidrome knows gets its tags first.
        planned = tags_before_move(
            collision_safe, self._window._user_settings.media_server_navidrome
        )
        if planned.manifest.requires_source_removal or planned.moves_after_navidrome is not None:
            planned = replace(planned, album_year=write_to.album_year)
        return planned, ReviewDecisionTarget(path=source, candidate_id=candidate_id)

    def library_names(self, paths: tuple[Path, ...]) -> dict[Path, str]:
        """Each file by its path inside its library root (0.8.62), else its folder and name."""

        roots: tuple[Any, ...] = ()
        if paths:
            try:
                with self._window._session_factory() as session:
                    roots = tuple(RootRepository(session).list_roots())
            except Exception:
                roots = ()
        named: dict[Path, str] = {}
        for path in paths:
            root = None
            try:
                root = containing_mutation_root(path, roots, self._window._user_settings)
            except Exception:
                root = None
            if root is not None and path.absolute().is_relative_to(root):
                named[path] = str(path.absolute().relative_to(root))
            else:
                named[path] = (
                    str(Path(path.parent.name) / path.name) if path.parent.name else path.name
                )
        return named

    def server_apply_blocker(self) -> str | None:
        window = self._window
        page = window.review_page
        selected = page.review_table.selectionModel().selectedRows()
        if not selected:
            return run_words.RUN_SELECT()
        if self.busy() or window.review_approvals_controller.busy():
            return "Wait for the current Review job to finish."
        if window.review_queue_controller._review_rows_predate_write:
            return "Wait for Review to show the current proposals."
        if window.review_selection_controller.selection_pending:
            return "Wait for Review to finish reading the current proposal."
        if page.review_inline_values.target is not None:
            return "Approve your edited values before applying."
        if any(
            window.review_queue_controller.review_item_at_row(row.row()).review_state
            != ReviewState.APPROVED.value
            for row in selected
        ):
            return "Approve each selected proposal before applying."
        if len(selected) == 1:
            item = window.review_queue_controller.review_item_at_row(selected[0].row())
            selected_id = window.review_selection.candidate_id
            candidate = next(
                (value for value in window.review_selection.candidates if value.id == selected_id),
                None,
            )
            if candidate is None:
                return "Choose the current approved proposal for this file."
            if window.review_fields_controller.effective_metadata_differs_from_latest_approval(
                item, candidate
            ):
                return "Approve the changed fields before applying on the server."
        return None

    def _apply_on_server(self) -> None:
        window = self._window
        if reason := self.server_apply_blocker():
            window.review_page.review_action_status.setText(reason)
            return
        targets = window.review_approvals_controller.selected_review_targets()
        paths = tuple(target.path for target in targets)
        if window._background_processing_conflicts(paths):
            window.review_page.review_action_status.setText(
                "Wait for the active read of the selected file to finish."
            )
            return
        if window.writer_lease_controller.server_click(
            "apply",
            SameClick(
                self.apply_review_selection,
                window.review_approvals_controller.selected_review_targets,
                "Apply",
            ),
        ):
            return
        self._job_paths = frozenset(paths)
        self._server_changes().start(
            tuple((target.path, target.candidate_id) for target in targets),
            use_visible_cover=True,
        )

    def _apply_approved_paths_on_server(
        self,
        paths: tuple[Path, ...],
        selections: tuple[tuple[Path, str], ...],
        scope: Literal["selected", "approved"],
    ) -> None:
        window = self._window
        if window._safe_mode or self.busy() or window.review_approvals_controller.busy():
            window.review_page.review_action_status.setText(
                "Apply is waiting for the available writer and current Review job."
            )
            return
        if tuple(path for path, _candidate_id in selections) != paths:
            window.review_page.review_action_status.setText(
                "An approved proposal changed. Open a fresh Apply preview."
            )
            return
        if window._background_processing_conflicts(paths):
            window.review_page.review_action_status.setText(
                "Wait for the active read of the selected file to finish."
            )
            return

        def still_reviewed() -> bool:
            return (
                scope == "approved"
                or tuple(
                    (target.path, target.candidate_id)
                    for target in window.review_approvals_controller.selected_review_targets()
                )
                == selections
            )

        self._job_paths = frozenset(paths)
        self._server_changes().start(
            selections, use_visible_cover=True, still_apply_scope=still_reviewed
        )

    def start_combined_server_approval(
        self, choices: tuple[ApprovalBatchTrack, ...], still_reviewed: Callable[[], bool]
    ) -> None:
        self._job_paths = frozenset(choice.path for choice in choices)
        self._server_changes().start(
            tuple((choice.path, choice.candidate_id) for choice in choices),
            approvals=choices,
            still_reviewed=still_reviewed,
        )

    def _server_changes(self) -> ServerReviewApply:
        if self._server_apply is None:
            from beatneat.ui.server_review_apply import ServerReviewApply

            self._server_apply = ServerReviewApply(self._window)
        return self._server_apply

    def shutdown(self) -> None:
        self._ended = True
        self._review_action_timer.stop()
        if self._queued_preview_entry is not None:
            self._queued_preview_entry.preview_token.request_cancel()
        self._last_change.close()
        self._queued_preview_runner.close()
        if self._queued_server_preview is not None:
            self._queued_server_preview.shutdown()
        self._queued_review_actions.clear()
        if self._server_apply is not None:
            self._server_apply.shutdown()
        self._drop_preflight_reservation()  # 0.8.63 (T1005 finding 8)

    @Slot()
    def apply_review_selection(self, *, not_approved: tuple[tuple[Path, str], ...] = ()) -> None:
        """Route the primary operator action to the selected transaction scope.

        ``not_approved`` (0.9.10): the tracks an Approve & Apply left out, for the question."""

        if self._window.review_queue_controller.review_refresh_holds():
            self._window.review_queue_controller.clear_review_continuation()
            return
        if self._window.writer_lease_controller.tool_server_connected():
            self._apply_on_server()
            return
        selected_count = self._window.review_selection_controller.selected_count()
        if selected_count > 1:
            self.bulk_apply_selected_file_changes(not_approved=not_approved)
            return
        self.apply_selected_file_changes(not_approved=not_approved)

    def _end_discovery_for_apply(
        self, *, bulk: bool, not_approved: tuple[tuple[Path, str], ...]
    ) -> bool:
        """Yield once for Close or a change of selection. Never wait for a provider."""
        window = self._window
        cancellation = window._cover_art_cancellation
        if (
            window._cover_art_thread is None
            or window._cover_art_operation != "discovery"
            or cancellation is None
        ):
            return False
        if window._queued_file_apply_after_artwork_discovery is not None:
            return True
        if window._cover_art_cancel_reason == "apply":
            return False
        items = window._review_items
        click = window.review_selection_controller.selection_click()
        generation = window.review_selection.artwork_generation
        page = window.navigation.currentRow()
        deadline = time.monotonic() + 10

        def resume() -> None:
            if window._queued_file_apply_after_artwork_discovery is not resume:
                return
            many = window._queued_bulk_apply_after_artwork_discovery
            window._queued_file_apply_after_artwork_discovery = None
            window._queued_bulk_apply_after_artwork_discovery = False
            if (
                self._closing_review_actions
                or window._close_committed
                or window._safe_mode
                or window.database_writer_state != "ready"
                or window.navigation.currentRow() != page
                or window._review_items is not items
                or window.review_queue_controller._review_rows_predate_write
                or window.review_selection.artwork_generation != generation
                or click is None
                or window.review_selection_controller.selection_click() != click
                or time.monotonic() > deadline
            ):
                return
            apply = (
                self.bulk_apply_selected_file_changes if many else self.apply_selected_file_changes
            )
            apply(not_approved=not_approved)

        window._queued_file_apply_after_artwork_discovery = resume
        window._queued_bulk_apply_after_artwork_discovery = bulk
        window._cover_art_cancel_reason = "apply"
        cancellation.request_cancel()
        QTimer.singleShot(0, self, resume)
        window.review_page.review_action_status.setText(run_words.ENDING_SEARCH())
        return True

    @Slot()
    def apply_selected_file_changes(
        self, *, not_approved: tuple[tuple[Path, str], ...] = ()
    ) -> None:
        # An artwork search can post this callback just before Close is accepted.
        if self._closing_review_actions:
            return
        page = self._window.review_page
        if self._window._safe_mode:
            page.review_action_status.setText(words.SAFE_MODE())
            return
        if self._window.writer_lease_controller.tool_server_holder() is not None:
            self._apply_on_server()
            return
        if self._refused(
            "Not applied",
            "apply",
            retry=SameClick(
                self.apply_selected_file_changes,
                self._window.review_approvals_controller.selected_review_targets,
                "Apply",
            ),
        ):
            return
        if self._window._pending_bundled_artwork_source is not None:
            targets = self._window.review_approvals_controller.selected_review_targets()
            if len(targets) != 1 or not self.queue_review_action(targets, "apply"):
                page.review_action_status.setText("A confirmed cover is waiting to be written")
            return
        blocker = self._window._review_blocking_job()
        if not blocker and self._end_discovery_for_apply(bulk=False, not_approved=not_approved):
            return
        selected = page.review_table.selectionModel().selectedRows()
        selected_paths = tuple(
            Path(self._window.review_queue_controller.review_item_at_row(index.row()).path)
            for index in selected
            if 0 <= index.row() < len(self._window._review_items)
        )
        if blocker:
            if (
                self._window._cover_art_thread is not None
                and self._window._cover_art_operation == "bundle"
            ):
                self._window._queued_file_apply_after_artwork_generation = (
                    self._window.review_selection.artwork_generation
                )
                page.review_action_status.setText(
                    "Finishing selected artwork · Apply will open automatically"
                )
                return
            if (
                (
                    self._window._file_mutation_thread is not None
                    or self._window._artwork_mutation_thread is not None
                )
                and write_questions.immediate_apply(self._window._user_settings)
                and not self._window._user_settings.fill_missing_disc_titles
                and not self._window._user_settings.classical_work_tags
                and not self._window._user_settings.fill_missing_conductor
                and not self._window._user_settings.fill_missing_orchestra
                and not self._window._user_settings.fill_missing_soloists
                and not self._window._user_settings.fill_missing_sort_names
                and not self._window._user_settings.fill_missing_song_artists
                and len(selected) == 1
            ):
                row = selected[0].row()
                item = self._window.review_queue_controller.review_item_at_row(row)
                queued_candidate_id = page.review_candidate_combo.currentData()
                if item.review_state == ReviewState.APPROVED.value and isinstance(
                    queued_candidate_id, str
                ):
                    target = ReviewDecisionTarget(
                        path=Path(item.path), candidate_id=queued_candidate_id
                    )
                    if all(queued.target != target for queued in self._queued_review_applies):
                        self._queued_review_applies.append(QueuedReviewApply(target=target))
                    page.review_action_status.setText(
                        "Apply queued · "
                        f"{plural(len(self._queued_review_applies), 'file')} waiting; "
                        "continue reviewing"
                    )
                    return
            targets = self._window.review_approvals_controller.selected_review_targets()
            if len(targets) == 1 and self.queue_review_action(targets, "apply"):
                return
            page.review_action_status.setText(self._window._retry_after_job(blocker))
            return
        if self._window._background_processing_conflicts(selected_paths):
            targets = self._window.review_approvals_controller.selected_review_targets()
            if len(targets) == 1 and self.queue_review_action(targets, "apply"):
                return
            page.review_action_status.setText(
                "Apply paused · this track is still being processed; select another row or "
                "retry after the active file completes"
            )
            return
        if len(selected) != 1:
            page.review_action_status.setText("Select exactly one approved row for Apply")
            return
        row = selected[0].row()
        if not 0 <= row < len(self._window._review_items):
            page.review_action_status.setText("Apply unavailable · selected row is stale")
            return
        item = self._window.review_queue_controller.review_item_at_row(row)
        candidate_id = self._window.review_selection.candidate_id
        if item.review_state != ReviewState.APPROVED.value or candidate_id is None:
            page.review_action_status.setText(words.UNAPPROVED())
            return
        if item.needs_date_reapproval:
            page.review_action_status.setText(LEGACY_YEAR_REAPPROVAL)
            return
        self._window.review_queue_controller.capture_review_continuation()
        candidate = next(
            (
                value
                for value in self._window.review_selection.candidates
                if value.id == candidate_id
            ),
            None,
        )
        if candidate is None:
            page.review_action_status.setText("Apply unavailable; selected candidate is stale")
            return
        start = self._capture_approved_file_apply(item, candidate, not_approved=not_approved)
        if start is not None:
            start()

    def _capture_approved_file_apply(
        self,
        item: ReviewQueueItem,
        candidate: CandidateRecord,
        *,
        preview_entry: _QueuedReviewAction | None = None,
        not_approved: tuple[tuple[Path, str], ...] = (),
    ) -> Callable[[], None] | None:
        """Freeze the shown choices before a deferred Apply can outlive the selection."""
        page = self._window.review_page
        path = Path(item.path)
        candidate_id = candidate.id
        title, artist, album, _album_artist, date = (
            self._window.review_fields_controller.effective_review_values(item, candidate)
        )
        lock_title = page.lock_title_field_checkbox.isChecked()
        lock_artist = page.lock_artist_field_checkbox.isChecked()
        lock_album = page.lock_album_field_checkbox.isChecked()
        lock_filename = page.lock_filename_field_checkbox.isChecked()
        genre, composer, producer, publisher = (
            self._window.review_fields_controller.effective_supplemental_values(item, candidate)
        )
        if not title or not artist:
            page.review_action_status.setText(
                "Apply unavailable; effective title and artist cannot be empty"
            )
            return None
        # Always freeze every effective managed value, even when no Keep Current
        # box is selected. This upgrades legacy approvals whose empty Album,
        # Date, or Genre meant "preserve current" before the exact Apply manifest
        # is built, without weakening immutable snapshot validation.
        decision_values = ReviewDecisionValues(
            title=title,
            artist=artist,
            album=album,
            date=date,
            genre=genre,
            composer=composer,
            producer=producer,
            publisher=publisher,
            keep_current_filename=page.lock_filename_field_checkbox.isChecked(),
        )
        decision_id = None
        if preview_entry is not None:
            with self._window._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_approved_decision(
                    path, candidate_id
                )
            if decision is None:
                page.review_action_status.setText(_QUEUED_REVIEW_CHANGED)
                return None
            decision_id = decision.id
        artwork = self._bundled_artwork_intent(candidate_id)
        authority_renewed = False

        def renew_authority() -> str | None:
            """The approval as fresh execution-time authority (on the preflight's worker, 0.8.20:
            the spelling convergence reads the Library's spellings)."""

            nonlocal decision_id, authority_renewed
            if authority_renewed:
                with self._window._session_factory() as session:
                    current = IdentificationReviewRepository(session).get_approved_decision(
                        path, candidate_id
                    )
                if current is None or current.id != decision_id:
                    raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
                return None

            converged_artist, converged_album = (
                self._window.review_fields_controller.converged_approval_values(
                    item,
                    candidate,
                    decision_values.artist,
                    decision_values.album,
                    lock_artist=lock_artist,
                    lock_album=lock_album,
                )
            )
            values_by_candidate = {
                candidate_id: replace(
                    decision_values,
                    artist=converged_artist or decision_values.artist,
                    album=converged_album,
                )
            }
            # Treat every explicit desktop Apply as fresh execution-time authority. An older
            # ambiguous transaction remains durable for History/recovery, but no longer traps
            # a new user-authorized Apply behind its decision ID. 0.8.5: an approval no Apply
            # has used yet, with these exact values, is that authority (one "Approved", not two).
            try:
                with self._window._session_factory.begin() as session:
                    repository = IdentificationReviewRepository(session)
                    if decision_id is not None:
                        current = repository.get_approved_decision(path, candidate_id)
                        if current is None or current.id != decision_id:
                            raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
                    # Compare the manifest with the approval from before renewal. A changed
                    # value or a previously bound snapshot always gets a different id.
                    previous = None
                    if (
                        self._window._user_settings.write_confirmation_policy
                        in ("approved", "significant")
                        and preview_entry is None
                    ):
                        previous = repository.get_approved_decision(path, candidate_id)
                    repository.renew_approved_candidates(
                        (ReviewDecisionTarget(path=path, candidate_id=candidate_id),),
                        values_by_candidate=values_by_candidate,
                        reuse_unused=True,
                    )
                    if preview_entry is not None:
                        current = repository.get_approved_decision(path, candidate_id)
                        if current is None:
                            raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
                        decision_id = current.id
                authority_renewed = preview_entry is not None
                return previous.id if previous and previous.origin == "manual" else None
            except ValueError as exc:
                raise MetadataMutationError(
                    "The approved proposal changed during preparation: "
                    + safe_status_error(str(exc))
                ) from exc

        def start() -> None:
            self._prepare_review_file_apply(
                path,
                candidate,
                locks=(lock_title, lock_artist, lock_album, lock_filename),
                artwork=artwork,
                renew_authority=renew_authority,
                preview_entry=preview_entry,
                keep_review_selection=preview_entry is not None,
                not_approved=not_approved,
            )

        return start

    def _prepare_review_file_apply(
        self,
        path: Path,
        candidate: CandidateRecord | str,
        *,
        locks: tuple[bool, bool, bool, bool],
        artwork: tuple[BundledArtworkIntent | None, bool],
        renew_authority: Callable[[], str | None] | None = None,
        queued: QueuedReviewApproval | None = None,
        load_artwork: Callable[[], BundledArtworkIntent] | None = None,
        preview_entry: _QueuedReviewAction | None = None,
        keep_review_selection: bool = False,
        not_approved: tuple[tuple[Path, str], ...] = (),
    ) -> None:
        candidate_id = candidate if isinstance(candidate, str) else candidate.id
        lock_title, lock_artist, lock_album, lock_filename = locks
        if preview_entry is None:
            self._begin_apply_workflow((path,))
        # 0.8.20: the cover chosen with the proposal, as it is at the click; its album cohort is
        # resolved below, off the GUI thread, and only when a cover will be written.
        artwork_intent, cover_not_embedded = artwork
        # 0.8.64: the playlist review's plain notes, shown with the confirmation.
        notes: list[PlaylistProblem] = []

        moves_after: Path | None = None
        album_year: AlbumYear | None = None
        last_song: LastSong | None = None
        numbered_choice = ""

        def build() -> tuple[
            MutationManifest,
            ReviewDecisionTarget,
            Path | None,
            str | None,
            tuple[PlaylistProblem, ...],
        ]:
            nonlocal moves_after, album_year, last_song, numbered_choice
            built, target = self._build_safe_manifest(
                path=path,
                candidate_id=candidate_id,
                lock_filename=lock_filename,
                lock_title=lock_title,
                lock_artist=lock_artist,
                lock_album=lock_album,
            )
            numbered_choice = (
                settings.tranche_filename_collisions if built.numbered_for is not None else ""
            )
            last_song = bind_last_song(built.manifest, session_factory, settings)
            manifest, moves_after = last_song.manifest, built.moves_after_navidrome
            album_year = built.album_year
            playlist_problems: tuple[PlaylistProblem, ...] = ()
            notes.clear()
            if manifest.requires_source_removal and settings.playlist_files_follow_changes:
                # 0.8.61: every folder of every library root (minutes on a network share), with
                # its folder count, stopped by Stop.
                self._preflight_step(STEP_PLAYLIST_SEARCH)
                with session_factory() as session:
                    playlist_roots = RootRepository(session).list_roots()
                manifest, playlist_problems = bind_review_playlist_updates(
                    manifest,
                    playlist_roots,
                    enabled=True,
                    cancelled=self._preflight_stopped,
                    search=self.playlist_search(),
                    notes=notes,
                )
            return (
                manifest,
                target,
                built.skipped_occupied_destination,
                built.path_change_hold,
                playlist_problems,
            )

        # 0.8.63 (T1005 finding 8): this Apply's recovery reservation, one owner.
        apply_reservation = ApplyReservation()

        def prepare() -> FileApplyPreflight:
            nonlocal artwork_intent
            previous = renew_authority() if renew_authority is not None else None
            if queued is not None:
                self._require_queued_approvals((queued,))
            manifest, target, skipped_destination, path_change_hold, playlist_problems = build()
            if queued is not None and not queued.matches(manifest):
                raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            if load_artwork is not None and artwork_intent is None:
                self._preflight_step("Loading the cover chosen when you approved")
                artwork_intent = load_artwork()
            intent = artwork_intent
            # 0.8.61 (part repair-on-apply): a damaged file is repaired first or skipped, as
            # When an approved file is damaged says (one database read for an undamaged file).
            repairs = plan_for(
                plan_repairs(session_factory, service_factory, (manifest.source.path,)),
                manifest.source.path,
            )
            self._preflight_step(STEP_READING_TAGS)
            current = inspect_media(manifest.source.path).metadata
            self._preflight_step(STEP_RECOVERY_CHECK)
            controls = self._window.backup_controls
            # 0.8.63 (T1006 finding 2): a file converted first needs the room of its projected
            # peak: the tag backup at the converted size, the original, the put-back copy.
            converting = convert_first_capacity.need((repairs,))
            if intent is not None:
                converting = replace(converting, cover_sizes=(manifest.source.size_bytes,))
            planned_files, planned_bytes = converting.planned(
                manifest.backup_count, manifest.backup_bytes
            )
            capacity = controls.assess_recovery_capacity(
                manifest.backup_path.parent.parent,
                planned_file_count=planned_files,
                planned_bytes=planned_bytes,
                cancelled=self._preflight_stopped,
                progress=self._folder_progress(manifest.backup_path.parent.parent),
                on_reserved=apply_reservation.splitter(
                    controls.configured_spelling(manifest.backup_path.parent.parent),
                    converting.parts(manifest.backup_count, manifest.backup_bytes),
                ),
            )
            cohort: AlbumArtworkCohort | None = None
            if intent is not None:
                if isinstance(candidate, str):
                    raise MetadataMutationError("Review the cover of this song again.")
                self._preflight_step(STEP_COVER_ALBUM)
                cohort = self._window.artwork_apply_controller.resolve_artwork_cohort(
                    manifest.source.path,
                    candidate=candidate,
                    album=manifest.managed_values.album,
                    artist=manifest.managed_values.album_artist or manifest.managed_values.artist,
                )
            artwork_siblings = []
            if preview_entry is not None and cohort is not None and cohort.shareable:
                for sibling in cohort.paths[1:]:
                    self._preflight_step("Checking the other files in the cover's album")
                    artwork_siblings.append(capture_source_identity(sibling))
            self._preflight_step(STEP_PREPARING)
            # 0.7.60: every path the write would create, always; 0.8.37 (part RP): the field
            # write policies, always; then (0.8.61: its own step) the rehearsal. 0.8.61: a damaged
            # file's skip comes first, and a file repaired first is rehearsed on its repaired bytes.
            write_refusal = (
                (repairs.refusal() if repairs is not None and repairs.skipped else None)
                or manifest_path_refusal(manifest, max_path=max_path)
                or manifest_refusal(session_factory, settings, manifest)
            )
            if write_refusal is None and rehearse and repairs is None:
                self._preflight_step(STEP_REHEARSAL)
                write_refusal = apply_write_refusal(
                    manifest.source.path,
                    manifest.managed_values,
                    content_mismatch_files=settings.content_mismatch_files,
                )

            def rebuild() -> tuple[MutationManifest, tuple[PlaylistProblem, ...]]:
                # 0.8.63: the write on the repaired bytes, with the playlist problems this
                # confirmation acknowledged found again (a new one changes no manifest).
                fresh, rebuilt_target, _skipped, _hold, problems = build()
                self._recheck_conductors(((fresh, rebuilt_target.candidate_id),), after_repair=True)
                # 0.8.64: only the problems that ask are compared; a library folder that changed
                # is noted in the Apply's History line (and a confirmed playlist in a folder out
                # of reach now is left out, see ``repair_and_rebuild``).
                self.add_playlist_note(require_same_playlist_problems(playlist_problems, problems))
                return fresh, tuple(problems)

            return FileApplyPreflight(
                manifest=manifest,
                unread_moves=self._unread_moves((manifest,)),
                unchanged_approval=previous == manifest.decision_id,
                reduced_group=isinstance(candidate, str) and queued is None,
                not_approved=not_approved,
                target=target,
                current=current,
                recovery_capacity=capacity,
                skipped_occupied_destination=skipped_destination,
                numbered_choice=numbered_choice,
                path_change_hold=path_change_hold,
                artwork_intent=intent,
                artwork_cohort=cohort,
                cover_not_embedded=cover_not_embedded,
                artwork_siblings=tuple(artwork_siblings),
                playlist_problems=playlist_problems,
                playlist_notes=tuple(notes),
                write_refusal=write_refusal,
                moving_along=() if last_song is None else last_song.moving_along,
                staying_files=() if last_song is None else last_song.staying_files,
                folder_image_notes=apply_folder_image_notes(manifest),
                repairs=repairs,
                rebuild=rebuild,
                recovery_reservation=apply_reservation,
                convert_first=converting,
                keep_review_selection=keep_review_selection or queued is not None,
                moves_after=moves_after,
                album_year=album_year,
                removed_copies=self._removed_copies(
                    (BulkMutationMember(manifest, target.candidate_id, moves_after),)
                ),
            )

        service_factory: Callable[[], Any] = self._window._create_ui_automation_service
        rehearse: bool = self._window._user_settings.rehearse_tag_writes
        max_path: int | None = settings_max_path(self._window._user_settings)
        settings: Any = self._window._user_settings
        session_factory: Any = self._window._session_factory
        if preview_entry is not None:
            self._stage_queued_preview(preview_entry, prepare, apply_reservation)
        else:
            self._start_file_preflight(
                prepare,
                action="apply",
                protected_paths=(path,),
                status="Preparing exact Apply preview…",
                reservation=apply_reservation,
            )

    def selected_cover_in_apply(self) -> bool:
        """Whether an Apply of the selected proposal would embed its chosen cover (0.8.60: the
        Proposal card's summary names the cover then)."""

        candidate_id = self._window.review_selection.candidate_id
        return (
            candidate_id is not None and self._bundled_artwork_intent(candidate_id)[0] is not None
        )

    def _bundled_artwork_intent(
        self, candidate_id: str
    ) -> tuple[BundledArtworkIntent | None, bool]:
        """The cover the Apply of ``candidate_id`` embeds with its tags, as chosen at the click,
        and whether a chosen cover is left out because embedding is off (GUI thread)."""

        selection = self._window.review_selection
        settings = self._window._user_settings
        chosen = bool(
            selection.candidate_id == candidate_id
            and selection.artwork_candidate is not None
            and not self._window.review_page.keep_current_artwork_checkbox.isChecked()
        )
        payload = selection.artwork_payload
        provenance = selection.artwork_provenance
        if (
            chosen
            and payload is not None
            and provenance is not None
            and settings.backup_directory
            # 0.7.71 (part D): Settings > Artwork > Embedding governs this embed too.
            and settings.embed_artwork
        ):
            return (
                BundledArtworkIntent(
                    candidate_id=candidate_id,
                    payload=payload,
                    provenance=provenance,
                    backup_directory=Path(settings.backup_directory),
                    keep_artist_list_version=keeps_id3v24(settings),
                ),
                False,
            )
        # 0.8.65: no cover shown for the proposal: the one its approval saved, if any.
        saved = self._window.artwork_apply_controller.saved_cover_intent(
            candidate_id, chosen=chosen
        )
        if saved is not None:
            return saved, False
        return None, bool(chosen and not settings.embed_artwork)

    @staticmethod
    def _apply_artwork_bundle(preflight: FileApplyPreflight) -> BundledArtworkApply | None:
        intent = preflight.artwork_intent
        return (
            BundledArtworkApply(
                candidate_id=intent.candidate_id,
                payload=intent.payload,
                provenance=intent.provenance,
                backup_directory=intent.backup_directory,
                keep_artist_list_version=intent.keep_artist_list_version,
                source_path=preflight.manifest.source.path,
                cohort=preflight.artwork_cohort,
                confirmed_sources=preflight.confirmed_artwork_sources,
                confirmed_siblings=tuple(
                    sibling
                    for sibling in preflight.artwork_siblings
                    if sibling.path in (preflight.confirmed_artwork_sources or ())
                ),
            )
            if intent is not None
            and preflight.artwork_cohort is not None
            and intent.candidate_id == preflight.target.candidate_id
            else None
        )

    def _retain_apply_backup(self, preflight: FileApplyPreflight | BulkApplyPreflight) -> bool:
        """Take the choice once, before the question, including a queued Apply."""
        retained = preflight.confirmed_backup_retained
        if retained is None:
            retained = self._window._user_settings.backup_strategy == "full_file"
        if isinstance(preflight, FileApplyPreflight):
            return (
                retained
                or self._apply_artwork_bundle(preflight) is not None
                or requires_review_backup(preflight.manifest)
            )
        # Approved covers and explicit removals keep their own originals independently.
        plan = preflight.plan
        return retained or bool(plan.companions or plan.playlist_edits or plan.moves_files_along)

    def _confirm_file_apply(
        self, preflight: FileApplyPreflight, *, retain_backup: bool, queued: bool = False
    ) -> bool:
        manifest = preflight.manifest
        source, place = manifest.source.path, preflight.moves_after
        path_change_kind = (
            mutation_path_change_kind(manifest)
            if place is None
            else "rename"
            if place.parent == source.parent
            else "move"
        )
        self._unread_choice = "leave"
        artwork_bundle = self._apply_artwork_bundle(preflight)
        # 0.8.5: one confirmation, tags and paths in one table (the filename or folder change
        # no longer asks a second time). 0.8.61: a repair the file needs first is its own row
        # before the tag changes, and the same confirmation covers both.
        repairs = preflight.repairs
        cover_detail = None
        track = ""
        if artwork_bundle is not None:
            payload = artwork_bundle.payload
            cover_detail = cover_size_provider(
                payload.width,
                payload.height,
                len(payload.data),
                artwork_bundle.provenance.provider_name,
            )
            track = track_label(
                manifest.managed_values.title,
                manifest.managed_values.artist,
                manifest.source.path,
            )
        rows = (
            *repair_rows((repairs,)),
            *apply_change_rows(
                track,
                preflight.current,
                manifest,
                cover_detail=cover_detail,
                place=preflight.moves_after,
            ),
            *folder_rest_rows(folder.document() for folder in preflight.moving_along),
        )
        history = review_history(self._window._user_settings, preflight)
        problems = tuple(
            text
            for text in (
                *tag_version_warnings((manifest,)),
                NAMES_QUESTION() if preflight.numbered_choice == "ask" else "",
                *warning_lines(history),
                *self._move_note(preflight),
                navidrome_apply_warning(
                    self._window._user_settings.media_server_navidrome, (manifest,)
                ),
                moves_note({} if place is None else {source: place}, preflight.removed_copies),
                year_note(preflight.album_year) if preflight.album_year is not None else "",
                (
                    "The file name stays: "
                    f"{preflight.skipped_occupied_destination} already exists and is never "
                    "replaced."
                )
                if preflight.skipped_occupied_destination is not None
                else "",
                f"{manifest.source.path.name} {preflight.path_change_hold}."
                if preflight.path_change_hold is not None
                else "",
                *not_approved_lines(preflight.not_approved),
                *(folder.message for folder in preflight.staying_files),
                *preflight.folder_image_notes,
                (
                    "The cover is not embedded: cover embedding is off in Settings > Covers "
                    "and art."
                    if preflight.cover_not_embedded
                    else ""
                ),
                (
                    preflight.recovery_capacity.message
                    if preflight.recovery_capacity.low_disk_warning
                    else ""
                ),
            )
            if text
        )
        unchanged = (
            *(
                inline_field(label)
                for label, before, after in managed_field_pairs(preflight.current, manifest)
                if not review_values_differ(before, after)
            ),
            *(() if artwork_bundle is not None else (words.EMBEDDED(),)),
            *((words.PATH(),) if path_change_kind == "none" else ()),
            *(() if repairs is not None else (words.AUDIO(),)),
        )
        title = change_count_title(1)
        # 0.8.64: library folders the playlist search could not look in, and the playlist
        # review's plain notes (Kodi's), never open the confirmation on their own; their notice
        # goes to the progress line and History.
        asks = bool(
            artwork_bundle is not None
            or requires_review_backup(manifest)
            or problems_needing_choice(preflight.playlist_problems)
            or changes_disc_title(manifest)
            or manifest.managed_values.classical_tags is not None
            or manifest.managed_values.changes_sorts
            or manifest.managed_values.song_artists is not None
            or manifest.managed_values.conductor is not None
            or has_credits(manifest)
            or repairs is not None
            or bool(preflight.unread_moves)
            or preflight.reduced_group
            or self.history_notices.needs_confirmation(history)
            or preflight.recovery_capacity.low_disk_warning
            or preflight.numbered_choice
            or write_questions.ask_about_apply(
                self._window._user_settings,
                unchanged=preflight.unchanged_approval,
                bulk=False,
                retained=retain_backup,
                changed_scope=bool(
                    path_change_kind != "none"
                    or manifest.companions
                    or manifest.playlist_edits
                    or preflight.moving_along
                    or preflight.not_approved
                ),
                warnings=bool(problems or preflight.playlist_problems),
            )
        )
        if not asks and not queued:
            self._notice_unasked_playlists(
                preflight.playlist_problems,
                preflight.playlist_notes,
                self._unasked_lines(preflight),
            )
        accepted = not asks or confirm_write(
            self._window,
            WriteConfirmationSpec(
                title=title,
                summary=apply_summary(
                    (manifest,),
                    renames=int(path_change_kind == "rename"),
                    moves=int(path_change_kind == "move"),
                    retain_backup=retain_backup,
                    show_backup_size=(
                        manifest.managed_values.disc_title is not None
                        or manifest.managed_values.sort_names is not None
                        or manifest.managed_values.song_artists is not None
                        or manifest.managed_values.conductor is not None
                        or has_credits(manifest)
                    ),
                    cover_paths=(manifest.source.path,) if cover_detail is not None else (),
                )
                + disc_title_summary((manifest,))
                + sort_name_summary((manifest,))
                + song_artist_summary((manifest,))
                + conductor_summary((manifest,))
                + credit_summary((manifest,))
                + repair_sentence((repairs,)),
                scope=str(manifest.source.path),
                rows=rows,
                other_files=other_files_text(
                    (folder.document() for folder in preflight.moving_along),
                    (folder.document() for folder in preflight.staying_files),
                ),
                **playlist_exception_dialog_fields(
                    (problem.display_document() for problem in preflight.playlist_problems),
                    problems,
                    (note.document() for note in preflight.playlist_notes),
                ),
                unchanged=unchanged,
                steps=(
                    *repair_steps((repairs,)),
                    *song_artist_details((manifest,)),
                    *conductor_details((manifest,)),
                    *credit_details((manifest,)),
                    *apply_steps(
                        manifest.backup_path.parent.parent,
                        retain_backup=retain_backup,
                        batch=False,
                    ),
                    # 0.8.64: when the playlists were last checked.
                    *(
                        (self.playlist_check_step(),)
                        if path_change_kind != "none" and self.playlist_check_step()
                        else ()
                    ),
                ),
                reversibility=(words.REVERSIBLE() if retain_backup else words.APPLY_HISTORY_UNDO()),
                confirm_label=title,
                optional_choice="" if place is None else MOVE_ANYWAY,
            ),
            on_choice=self._choose_unread,
        )
        if accepted and asks:
            self.history_notices.confirmed(history)
        return accepted

    def _along(self, *operations: str) -> str:
        """0.9.2: what became of the other files of the albums these writes or Undos moved."""

        line = moved_along_line(self._window._session_factory, *operations)
        return f" {line}" if line else ""

    def _choose_unread(self, move: bool) -> None:
        self._unread_choice = "move" if move else "leave"

    def _unread_moves(self, manifests: tuple[MutationManifest, ...]) -> tuple[Path, ...]:
        """One journal check per preview, without starting a scan."""
        if not self._window._user_settings.media_server_navidrome.enabled:
            return ()
        service = self._window._create_ui_automation_service()
        try:
            return tuple(service.unread_navidrome_tag_changes(manifests))
        finally:
            service.close()

    @staticmethod
    def _move_note(preflight: FileApplyPreflight | BulkApplyPreflight) -> tuple[str, ...]:
        if not preflight.unread_moves:
            return ()
        count = 1 if isinstance(preflight, FileApplyPreflight) else len(preflight.plan.members)
        facts = unread_move_preview(preflight.unread_moves, count, preflight.navidrome_write_now)
        return (str(facts["navidrome_wait_note"]), *facts["navidrome_unread_moves"])

    def _choose_moves[P: FileApplyPreflight | BulkApplyPreflight](
        self, preview: P, *, queued: bool = False
    ) -> P | None:
        """Scope changes have to go back through preview. The choice cannot approve a write."""
        if not preview.unread_moves or preview.confirmed_backup_retained is not None:
            return preview
        from beatneat.ui.navidrome_tag_choice import ask_unread_moves

        total = 1 if isinstance(preview, FileApplyPreflight) else len(preview.plan.members)
        choice = ask_unread_moves(
            self._window, tuple(map(str, preview.unread_moves)), total, can_exclude=not queued
        )
        if choice == "wait":
            return preview
        if choice == "write":
            return replace(preview, navidrome_write_now=True)
        if choice == "exclude" and isinstance(preview, BulkApplyPreflight) and not queued:
            remaining = tuple(
                (m.manifest.source.path, m.review_candidate_id)
                for m in preview.plan.members
                if m.manifest.source.path not in preview.unread_moves
            )
            if remaining:
                # Let the discarded preview release its folder reservation first.
                QTimer.singleShot(
                    0, lambda: self._preview_remaining(remaining, preview.not_approved)
                )
        return None

    def _preview_remaining(
        self,
        remaining: tuple[tuple[Path, str], ...],
        not_approved: tuple[tuple[Path, str], ...] = (),
    ) -> None:
        if self._window._safe_mode or self._window._has_active_job():
            self._window.review_page.review_action_status.setText(
                "Preview Apply again when BeatNeat is ready."
            )
            return
        if len(remaining) > 1:
            self.start_bulk_apply(
                tuple(path for path, _ in remaining),
                scope="selected",
                visible_approvals=remaining,
                reduced_group=True,
                not_approved=not_approved,
            )
            return
        path, candidate_id = remaining[0]
        if self._window.writer_lease_controller.tool_server_holder() is not None:
            self._apply_approved_paths_on_server((path,), remaining, "selected")
            return
        # The rest of an Approve & Apply the user clicked: a read-only refusal asks.
        if self._refused(
            "Not applied", "apply", ask=True
        ) or self._window._background_processing_conflicts((path,)):
            return
        self._prepare_review_file_apply(
            path,
            candidate_id,
            locks=(False,) * 4,
            artwork=(None, False),
            keep_review_selection=True,
            not_approved=not_approved,
        )

    def _removed_copies(self, members: Iterable[BulkMutationMember]) -> int:
        songs = planned_songs(members)
        connection = self._window._user_settings.media_server_navidrome
        return len(
            removed_copies(
                self._window._session_factory,
                songs,
                lambda path: navidrome_reads_first(connection, path),
            )
            if songs
            else ()
        )

    def _keep_moves(
        self, moves: dict[Path, Path], preflight: FileApplyPreflight | BulkApplyPreflight
    ) -> None:
        self._pending_moves = moves
        self._pending_unread = (
            self._unread_choice
            if preflight.confirmed_backup_retained is None
            else preflight.navidrome_unread
        )

    def _queue_moves(self, operation_id: str) -> None:
        """The Apply is written: its files move once Navidrome has read their tags."""

        moves, self._pending_moves = self._pending_moves, {}
        self.navidrome_moves.queue(moves, operation_id, self._pending_unread)

    def _present_file_apply_confirmation(self, preflight: FileApplyPreflight) -> None:
        page = self._window.review_page
        if preflight.confirmed_backup_retained is None:
            self._on_job_step(STEP_CONFIRMING)
            line = getattr(page, "review_progress", None)
            if line is not None:
                line.set_cancellable(False)
        chosen = self._choose_moves(preflight)
        if chosen is None:
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText("Apply cancelled. Nothing changed.")
            return
        preflight = chosen
        retain_backup = self._retain_apply_backup(preflight)
        if preflight.confirmed_backup_retained is not None:
            self._notice_unasked_playlists(
                (),
                history=self._unasked_lines(preflight),
            )
        if preflight.confirmed_backup_retained is None and not self._confirm_file_apply(
            preflight, retain_backup=retain_backup
        ):
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText("Apply cancelled · source unchanged")
            self._record_apply_activity(
                bulk=False,
                event_type="CANCELLED",
                message="Tag and path changes cancelled at the confirmation; nothing changed.",
            )
            return

        manifest = preflight.manifest
        target = preflight.target
        repairs = preflight.repairs
        cover_bundle = self._apply_artwork_bundle(preflight)
        if cover_bundle is not None:
            cover_bundle = replace(cover_bundle, backup_retained=retain_backup)
        self._window._pending_bundled_artwork = cover_bundle
        self._window._pending_bundled_artwork_source = None
        self._pending_skipped_apply_destinations = (
            (preflight.skipped_occupied_destination,)
            if preflight.skipped_occupied_destination is not None
            else ()
        )
        self._pending_apply_path_holds = (
            ((manifest.source.path, preflight.path_change_hold),)
            if preflight.path_change_hold is not None
            else ()
        )
        self._keep_moves(
            {}
            if preflight.moves_after is None
            else {preflight.manifest.target_path: preflight.moves_after},
            preflight,
        )

        authorization = MutationAuthorization(
            manifest_id=manifest.manifest_id,
            apply_authorized=True,
            source_removal_authorized=manifest.requires_source_removal,
            review_candidate_id=target.candidate_id,
        )
        try:
            with self._window._session_factory.begin() as session:
                ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
        except ValueError as exc:
            self._pending_skipped_apply_destinations = ()
            self._pending_apply_path_holds = ()
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText("Apply unavailable · Review snapshot conflict")
            detail = safe_status_error(str(exc))
            page.review_action_status.setToolTip(detail)
            self._record_apply_activity(
                bulk=False,
                event_type="FAILED",
                message=detail,
            )
            self._window._show_operation_warning(
                "Apply authorization failed",
                f"No MP3 was changed.\n\n{detail}",
            )
            return

        steps = self.steps
        moving = path_changed(manifest.source.path, manifest.target_path)
        rebuild = preflight.rebuild
        service_factory = self._window._create_ui_automation_service
        session_factory = self._window._session_factory
        rehearse = self._window._user_settings.rehearse_tag_writes
        content_mismatch = self._window._user_settings.content_mismatch_files
        self._last_apply_repairs = ()
        self._kept_backups = []
        self._apply_frame_repairs_planned = repairs is not None and _plans_final_frames(
            repairs.steps
        )
        reservation = preflight.recovery_reservation
        converting = preflight.convert_first or convert_first_capacity.NO_NEED
        planned_files, planned_bytes = converting.planned(
            manifest.backup_count, manifest.backup_bytes
        )
        recheck = self._recovery_recheck(
            manifest.backup_path.parent.parent,
            planned_file_count=planned_files,
            planned_bytes=planned_bytes,
            confirmed=preflight.recovery_capacity,
            reservation=reservation,
            paths=(manifest.source.path,),
            accepted_moves=preflight.unread_moves if preflight.navidrome_write_now else (),
            manifests=(manifest,),
            parts=converting.parts(manifest.backup_count, manifest.backup_bytes),
        )
        reassess = self._converted_reassessment(reservation)

        def apply() -> MetadataMutationReceipt | _RecordingBlocked:
            # 0.8.63: the recovery folder once more, before anything changes.
            try:
                recheck()
            except _RecordingRefused as refusal:
                return refusal.blocked
            try:
                self._recheck_conductors(((manifest, target.candidate_id),))
                receipt = write()
            except BaseException:
                if reservation is not None:
                    reservation.after_write_failed()  # T1005 finding 8
                raise
            if reservation is not None:
                # T1005 finding 8, T1006 finding 2: what stays in the folder stays counted.
                reservation.after_write_succeeded(retained=retain_backup)
            return receipt

        def write() -> MetadataMutationReceipt:
            written, written_authorization = manifest, authorization
            done: tuple[DoneRepair, ...] = ()
            service: Any = None
            write_operation_id = uuid4().hex
            try:
                if cover_bundle is not None:
                    with session_factory.begin() as session:
                        save_confirmed_apply_cover(
                            session,
                            self._window.artwork_apply_controller.saved_cover_store(),
                            path=manifest.source.path,
                            candidate_id=cover_bundle.candidate_id,
                            payload=cover_bundle.payload,
                            provenance=cover_bundle.provenance,
                            operation_id=write_operation_id,
                            backup_retained=retain_backup,
                        )
                if repairs is not None and repairs.steps and rebuild is not None:
                    # 0.8.61: the confirmed repairs first, then the write rebuilt on the repaired
                    # bytes (it must be the confirmed one), rehearsed again.
                    steps.emit_step(STEP_REPAIRING)
                    service = service_factory()
                    written, done = _repaired_write(
                        service,
                        repairs,
                        manifest,
                        rebuild,
                        rehearse=rehearse,
                        content_mismatch_files=content_mismatch,
                        reservation=reservation,
                        reassess=reassess,
                        note=self.add_playlist_note,
                    )
                    written_authorization = replace(authorization, manifest_id=written.manifest_id)
                    with session_factory.begin() as session:
                        ReviewExecutionSnapshotRepository(session).bind(
                            written, written_authorization
                        )
                executor = MetadataMutationExecutor(
                    event_store=FileTransactionEventStore(session_factory)
                )
                if moving:
                    steps.emit_step(STEP_PLAYLISTS)
                with self._window._playlist_carry_scope(
                    [written.source.path],
                    operation_kind="review.apply",
                    moving=moving,
                ) as playlist_carry:
                    if reservation is not None:
                        reservation.writing = True  # backups from here on
                    receipt = executor.apply(
                        manifest=written,
                        authorization=written_authorization,
                        operation_id=write_operation_id,
                        # 0.8.20: Review's progress line names each step of the verified write.
                        on_step=steps.emit_write_step,
                    )
                    playlist_carry.moved(receipt.source_path, receipt.target_path)
            except BaseException as exc:
                # The tags were not written: the repairs made for them are put back. 0.8.64: one
                # that could not go back is said, never "Nothing was written" (T1010b: from what
                # the file is afterwards, read from it).
                outcome = (
                    put_back(service, done, reservation=reservation)
                    if done and service is not None
                    else None
                )
                left = outcome is not None and not outcome.restored
                if cover_bundle is not None:
                    try:
                        events = FileTransactionEventStore(session_factory).load_transaction(
                            write_operation_id
                        )
                        if not events or events[-1].event_type in {
                            "ABORTED",
                            "ROLLED_BACK",
                            "RECOVERED_NOT_PROMOTED",
                        }:
                            with session_factory.begin() as session:
                                keep_cover_after_failed_apply(
                                    session,
                                    path=manifest.source.path,
                                    operation_id=write_operation_id,
                                )
                    except Exception:  # nosec B110 - preserve the original write failure
                        pass
                if isinstance(exc, RepairLeftChanged):
                    self._failed_apply_paths = (written.source.path,)
                    raise
                if isinstance(exc, MetadataMutationError) and not isinstance(exc, RepairsStopped):
                    # 0.8.62: which file, why and what to do, in plain words (Activity, the
                    # banner and Review's status line show it).
                    self._failed_apply_paths = (written.source.path,)
                    message = plain_file_failure(session_factory, exc, written, write_operation_id)
                    raise MetadataMutationError(
                        stopped_words(message, outcome, written=True)
                        if left and outcome is not None
                        else message,
                        kind=exc.kind,
                        reason=exc.reason,
                    ) from exc
                if left and outcome is not None and isinstance(exc, Exception):
                    raise MetadataMutationError(
                        stopped_words(str(exc) or type(exc).__name__, outcome, written=True)
                    ) from exc
                raise
            finally:
                if service is not None:
                    close = getattr(service, "close", None)
                    if callable(close):
                        close()
            self._last_apply_repairs = done
            steps.emit_step(STEP_UPDATING_LIBRARY)
            FileProjectionService(session_factory=session_factory).project(receipt.operation_id)
            if (
                not retain_backup
                and not full_backups_are_on(session_factory)
                and remember_tags(session_factory, receipt)
                and (notice := release_after_write(receipt, written.backup_path.parent.parent))
            ):
                self._kept_backups.append(notice)
            return receipt

        self._start_file_mutation(
            apply,
            action="apply",
            status="Applying reviewed changes…",
            retain_backup=retain_backup,
            protected_paths=(manifest.source.path,),
            reservation=reservation,
            keep_review_selection=preflight.keep_review_selection,
        )

    @Slot()
    def bulk_apply_selected_file_changes(
        self, *, not_approved: tuple[tuple[Path, str], ...] = ()
    ) -> None:
        if self._closing_review_actions:
            return
        page = self._window.review_page
        if self._window.review_queue_controller.review_refresh_holds():
            self._window.review_queue_controller.clear_review_continuation()
            return
        if self._window._safe_mode:
            page.review_action_status.setText(words.SAFE_MODE())
            return
        if blocker := self._window._review_blocking_job():
            page.review_action_status.setText(self._window._retry_after_job(blocker))
            return
        if self._end_discovery_for_apply(bulk=True, not_approved=not_approved):
            return
        spans = self._window.review_selection_controller.selection_spans()
        if spans.count > 256 and not self._window.writer_lease_controller.tool_server_connected():
            sources = page.review_model.rows
            self.preview_positions((sources[i] for i in spans.rows()), spans.count, not_approved)
            return
        selected = sorted(
            page.review_table.selectionModel().selectedRows(),
            key=lambda index: index.row(),
        )
        if len(selected) < 2:
            page.review_action_status.setText(run_words.RUN_SELECT())
            return
        items = tuple(
            self._window.review_queue_controller.review_item_at_row(index.row())
            for index in selected
        )
        if any(item.review_state != ReviewState.APPROVED.value for item in items):
            page.review_action_status.setText(
                "Every selected row must be approved before Bulk Apply"
            )
            return
        self._window.review_queue_controller.capture_review_continuation()
        self.start_bulk_apply(
            tuple(Path(item.path) for item in items),
            scope="selected",
            visible_approvals=tuple((Path(item.path), item.top_candidate_id) for item in items),
            visible_inventory=tuple(item.inventory_record_id for item in items),
            not_approved=not_approved,
        )

    def offer_run(self) -> None:
        from beatneat.db.review_runs import ReviewRunStore

        if self._ended:
            return
        bar = self._window.review_workspace.apply_bar
        self._pending_run = ReviewRunStore(self._window._session_factory).pending()
        bar.continue_button.setVisible(self._pending_run is not None)
        if self._pending_run:
            bar.show()

    def resume_run(self) -> None:
        if self._pending_run:
            self._write_run(None, self._pending_run)

    def preview_positions(
        self, positions: Iterable[int], count: int, skipped: tuple[tuple[Path, str], ...] = ()
    ) -> None:
        """Unpack the captured queue on the worker, without creating a Qt index per song."""
        if self._refused("Not applied", "apply", ask=True):
            return
        items = self._window._review_items
        frozen = tuple(positions)
        page = self._window.review_page
        keep = (
            self._window.review_selection.review_path
            if page.keep_current_artwork_checkbox.isChecked()
            else None
        )
        self._window.review_queue_controller.capture_review_continuation()

        def collect() -> tuple[tuple[Path, str, int], ...]:
            picked = []
            for index in frozen:
                if self._preflight_stopped():
                    raise PreflightStopped("Cancelled before anything was written.")
                item = items[index]
                if item.review_state != ReviewState.APPROVED.value:
                    raise ValueError(run_words.RUN_SELECT())
                picked.append((Path(item.path), item.top_candidate_id, item.inventory_record_id))
            if len(picked) != count:
                raise ValueError(run_words.RUN_SELECT())
            return tuple(picked)

        self._preview_run((), skipped, keep, collect, count)

    def _preview_run(
        self,
        approvals: tuple[tuple[Path, str], ...],
        skipped: tuple[tuple[Path, str], ...],
        keep: Path | None,
        collect: Callable[[], tuple[tuple[Path, str, int], ...]] | None = None,
        checked_count: int = 0,
        use_history: bool = False,
        visible_inventory: tuple[int, ...] = (),
        expected_approvals: str | None = None,
    ) -> None:
        def check() -> PreparedRun:
            picked, records = approvals, visible_inventory
            if collect:
                rows = collect()
                picked = tuple((path, cid) for path, cid, _ in rows)
                records = tuple(record for _, _, record in rows)
            return self._check_run(
                picked,
                skipped,
                keep,
                use_history=use_history,
                visible_inventory=records,
                expected_approvals=expected_approvals,
            )

        self._start_file_preflight(
            check,
            action="bulk_apply",
            status=run_words.RUN_CHECK(),
            protected_paths=tuple(p for p, _ in approvals),
            checked_count=checked_count,
        )

    def _check_run(
        self,
        picked: Iterable[tuple[Path, str]],
        skipped: tuple[tuple[Path, str], ...],
        keep: Path | None,
        *,
        use_history: bool = False,
        visible_inventory: tuple[int, ...] = (),
        expected_approvals: str | None = None,
        queued: tuple[QueuedReviewApproval, ...] = (),
    ) -> PreparedRun:
        """Preview an Apply in parts, on the check's worker."""

        from beatneat.automation.review_runs import ReviewRuns

        selection = tuple(picked)
        paths = tuple(path for path, _ in selection)
        changed = "An approval changed. Review the songs again before Apply."
        if visible_inventory:
            with self._window._session_factory() as session:
                records = InventoryRepository(session).get_by_paths(paths)
                if len(records) != len(visible_inventory) or any(
                    record is None or record.id != identity or str(record.path) != str(path)
                    for record, identity, path in zip(
                        records, visible_inventory, paths, strict=True
                    )
                ):
                    raise MetadataMutationError(changed)
        if queued:
            self._require_queued_approvals(queued)
        rows = [{"path": str(path), "candidate_id": cid} for path, cid in selection]
        service = self._window._create_ui_automation_service()
        last = 0.0

        def report(done: int, total: int, name: str) -> None:
            nonlocal last
            if time.monotonic() - last >= 0.08 or done == total:
                self._preflight_step(Path(name).name)
                if getattr(self._queued_preview_context, "token", None) is None:
                    self.steps.progress.emit(done, total)
                last = time.monotonic()

        try:
            pages: list[dict[str, Any]] = []
            plan = ReviewRuns(service).preview(
                rows,
                progress=report,
                is_cancelled=self._preflight_stopped,
                _pages=pages,
                use_history=use_history,
            )
            if plan.get("cancelled"):
                raise PreflightStopped("Cancelled before anything was written.")
            if expected_approvals is not None and plan["choice"]["approvals"] != expected_approvals:
                raise MetadataMutationError(changed)
            if queued:
                check_run_approvals(
                    plan,
                    paths,
                    {
                        a.target.path: (
                            a.decision_id,
                            SourceIdentity(
                                a.target.path, a.size_bytes, a.modified_time_ns, a.sha256_hex or ""
                            ),
                        )
                        for a in queued
                    },
                )
            result = prepare_run(rows, plan, skipped, keep)
            result.arguments["_prepared"] = (plan["choice"], pages)
            return result
        finally:
            service.close()

    def _write_run(self, plan: PreparedRun | None, run: str = "") -> None:
        if self._window._safe_mode or self._refused("Not applied", "apply", ask=True):
            return
        factory = self._window._create_ui_automation_service
        token = ScanCancellationToken()

        def write(report: Callable[[int, int, str], None]) -> object:
            from beatneat.automation.review_runs import ReviewRuns

            service = factory()
            try:
                if plan is None:
                    return ReviewRuns(service).resume(run, report, token.checkpoint)
                return service.execute_bulk_review_apply(
                    **plan.arguments, progress=report, is_cancelled=token.checkpoint
                )
            finally:
                service.close()

        self._start_file_mutation(
            lambda: None,
            action="bulk_apply",
            status=self.mutation_job.label,
            progress_action=write,
            total_units=len(plan.paths) if plan else 1,
            protected_paths=plan.paths if plan else (),
            run_token=token,
        )

    def start_bulk_apply(
        self,
        paths: tuple[Path, ...],
        *,
        reduced_group: bool = False,
        scope: Literal["selected", "approved"],
        queued_approvals: tuple[QueuedReviewApproval, ...] = (),
        preview_entry: _QueuedReviewAction | None = None,
        visible_approvals: tuple[tuple[Path, str], ...] = (),
        visible_inventory: tuple[int, ...] = (),
        not_approved: tuple[tuple[Path, str], ...] = (),
    ) -> None:
        """Renew the approvals of ``paths`` and prepare one all-or-restored batch (0.8.5: the
        apply bar's approved batch and a multi-row selection share it).

        A track whose approval is no longer current, or whose file changed so that its exact
        change cannot be built, is left out and named first in the confirmation; the rest are
        written together.
        """

        page = self._window.review_page
        if self._window.writer_lease_controller.tool_server_holder() is not None:
            self._apply_approved_paths_on_server(paths, visible_approvals, scope)
            return

        def again() -> None:
            self.start_bulk_apply(
                paths,
                reduced_group=reduced_group,
                scope=scope,
                visible_approvals=visible_approvals,
                visible_inventory=visible_inventory,
                not_approved=not_approved,
            )

        # 0.9.7: asked at a click; a queued Apply only says why.
        direct = preview_entry is None and not queued_approvals
        if self._refused("Not applied", "apply", retry=again if direct else None):
            return
        if preview_entry is None and self._window._background_processing_conflicts(paths):
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText(
                "Bulk Apply paused · one selected track is still being processed; deselect it "
                "or retry after its active read completes"
                if scope == "selected"
                else "Apply paused · an approved track is still being processed; retry after its "
                "active read completes"
            )
            return
        requested = paths
        settings = self._window._user_settings
        kept_cover_path = (
            self._window.review_selection.review_path
            if page.keep_current_artwork_checkbox.isChecked() and preview_entry is None
            else None
        )
        approved_cover_store = (
            self._window.artwork_apply_controller.saved_cover_store()
            if settings.embed_artwork and settings.backup_directory
            else None
        )
        if len(requested) > 256 and preview_entry is not None and queued_approvals:
            picked = tuple((t.path, t.candidate_id) for t in preview_entry.targets)
            use_history = preview_entry.use_history
            self._stage_queued_preview(
                preview_entry,
                lambda: self._check_run(
                    picked, not_approved, None, use_history=use_history, queued=queued_approvals
                ),
                None,
            )
            return
        if len(requested) > 256 and preview_entry is None and not queued_approvals:
            if not visible_approvals:
                items = self._window.review_queue_controller.review_items_at(requested)
                visible_approvals = tuple(
                    (path, items[path].top_candidate_id) for path in requested if path in items
                )
            if tuple(p for p, _ in visible_approvals) != requested:
                page.review_action_status.setText(run_words.RUN_SELECT())
                return
            self._preview_run(
                visible_approvals,
                not_approved,
                kept_cover_path,
                visible_inventory=visible_inventory,
            )
            return
        if preview_entry is None:
            self._begin_apply_workflow(requested, scope=scope)

        # Never let another decision at the same path replace a proposal in this batch.
        # Retain the same identities through rehearsal and any post-repair rebuild.
        changed = "An approval changed. Review the songs again before Apply."
        visible = dict(visible_approvals)
        records = dict(zip(requested, visible_inventory, strict=True)) if visible_inventory else {}
        chosen: dict[Path, str] = {}
        previous_ids: dict[Path, str] = {}
        renewed: dict[str, str] = {}

        def renew_authority() -> tuple[tuple[Path, ...], list[tuple[Path, str]]]:
            """Renew the current approvals (on the preflight's worker, 0.8.20): the paths kept and
            the ones left out, with the reason."""

            from beatneat.application.review_album_artist import ReviewAlbumArtistRules

            left_out: list[tuple[Path, str]] = []
            if queued_approvals:
                self._require_queued_approvals(queued_approvals)
                return requested, left_out
            try:
                with self._window._session_factory.begin() as session:
                    repository = IdentificationReviewRepository(session)
                    inventory_repository = InventoryRepository(session)
                    artist_rules = ReviewAlbumArtistRules(
                        self._window._session_factory,
                        lambda: self._window._user_settings,
                        artist_cache=self._window._library_spelling_cache(),
                        album_cache=self._window._library_album_cache(),
                    )
                    targets: list[ReviewDecisionTarget] = []
                    for path in requested:
                        candidates = repository.list_current_candidates(path, limit=256)
                        selected_candidate = next(
                            (
                                candidate
                                for candidate in candidates
                                if candidate.status == "selected"
                            ),
                            None,
                        )
                        if selected_candidate is None:
                            left_out.append((path, "its approval is no longer current"))
                            continue
                        if visible and selected_candidate.id != visible.get(path):
                            raise MetadataMutationError(changed)
                        approval = repository.get_approved_decision(path, selected_candidate.id)
                        inventory = inventory_repository.get_by_path(path)
                        if approval is None or inventory is None:
                            left_out.append((path, "its approval is no longer current"))
                            continue
                        if records and (
                            inventory.id != records[path]
                            or str(inventory.path) != str(path)
                            or selected_candidate.inventory_record_id != records[path]
                        ):
                            raise MetadataMutationError(changed)
                        if approval.needs_date_reapproval(
                            inventory.date
                        ) and approval.needs_date_reapproval(
                            inventory.date, repository.decision_clears(approval.id)
                        ):
                            left_out.append((path, LEGACY_YEAR_REAPPROVAL))
                            continue
                        artist_reapproval = artist_rules.artist_reapproval(
                            approval, inventory.artist
                        )
                        if artist_reapproval is not None:
                            left_out.append((path, artist_reapproval))
                            continue
                        if approval.origin == "manual":
                            previous_ids[path] = approval.id
                        targets.append(
                            ReviewDecisionTarget(path=path, candidate_id=selected_candidate.id)
                        )
                    if len(targets) < 2:
                        raise ValueError(
                            "Bulk Apply needs at least two current approvals; "
                            f"{len(left_out)} left out. " + (left_out[0][1] if left_out else "")
                        )
                    # 0.8.5: an approval no Apply has used yet is itself the fresh authority.
                    repository.renew_approved_candidates(tuple(targets), reuse_unused=True)
                    # The same candidate can be approved again with different Keep choices.
                    # Bind the decision actually renewed in this transaction to its manifest.
                    approvals = repository.get_approved_decisions(targets)
                    if len(approvals) != len(targets):
                        raise MetadataMutationError(changed)
                    renewed.update((key, value.id) for key, value in approvals.items())
            except ValueError as exc:
                raise MetadataMutationError(
                    "An approved proposal changed during preparation: "
                    + safe_status_error(str(exc))
                ) from exc
            chosen.update((target.path, target.candidate_id) for target in targets)
            return tuple(target.path for target in targets), left_out

        # 0.8.64: the playlist review's plain notes, shown with the confirmation.
        bulk_notes: list[PlaylistProblem] = []
        image_notes: list[str] = []
        numbered: set[Path] = set()

        @album_names_plan()
        def assemble(
            paths: tuple[Path, ...],
            excluded: list[tuple[Path, str]],
            *,
            rehearse_except: frozenset[str] | None = None,
        ) -> tuple[
            list[BulkMutationMember],
            list[ID3Metadata],
            list[Path],
            list[tuple[Path, str]],
            tuple[PlaylistProblem, ...],
        ]:
            bulk_notes.clear()
            image_notes.clear()
            numbered.clear()
            names_policy = TakenNames(self._window._session_factory, self._window._user_settings)
            members: list[BulkMutationMember] = []
            recordings: list[dict[str, Any]] = []
            currents: list[ID3Metadata] = []
            skipped_destinations: list[Path] = []
            path_holds: list[tuple[Path, str]] = []
            for index, path in enumerate(paths):
                self._preflight_step(f"Checking {path.name}…")
                if getattr(self._queued_preview_context, "token", None) is None:
                    self.steps.progress.emit(index, len(paths))
                with self._window._session_factory() as session:
                    candidates = IdentificationReviewRepository(session).list_current_candidates(
                        path, limit=256
                    )
                selected_candidate = next(
                    (candidate for candidate in candidates if candidate.status == "selected"),
                    None,
                )
                if selected_candidate is None:
                    excluded.append((path, "its approval is no longer current"))
                    continue
                if (chosen and selected_candidate.id != chosen[path]) or (
                    records and selected_candidate.inventory_record_id != records[path]
                ):
                    raise MetadataMutationError(changed)
                try:
                    built, target = self._build_safe_manifest(
                        names_policy=names_policy,
                        path=path,
                        candidate_id=selected_candidate.id,
                        lock_filename=False,
                        lock_title=False,
                        lock_artist=False,
                        lock_album=False,
                        defer_album_copies=True,
                    )
                    manifest = built.manifest
                    skipped_destination = built.skipped_occupied_destination
                    path_change_hold = built.path_change_hold
                    current = inspect_media(manifest.source.path).metadata
                except MEMBER_BUILD_ERRORS as exc:
                    # 0.8.63: the automation server's words for the same left-out file (each
                    # full path as its name).
                    if (
                        isinstance(exc, WriteRefusedError)
                        and exc.refusal.reason == "source_changed"
                    ):
                        recordings.append(exc.document())
                        excluded.append((path, exc.refusal.message))
                    else:
                        excluded.append((path, member_build_reason(exc, path.absolute())))
                    continue
                if renewed and manifest.decision_id != renewed.get(target.candidate_id):
                    raise MetadataMutationError(changed)
                # 0.8.62: the single Apply's write rehearsal for every member that needs no
                # repair first (a repaired member is rehearsed after its repair,
                # ``_rehearsal_refusal``), with the saved choice for a file whose content does
                # not match its extension. A writer refusal it can predict (for example MPEG
                # Layer II audio under an .mp3 name) leaves the file out here, in the writer's
                # words, instead of stopping the batch part-way.
                # 0.8.63: the one verdict and order of both routes (every path the write
                # creates, the field write policies, then the rehearsal).
                refusal = member_write_refusal(
                    manifest,
                    settings=self._window._user_settings,
                    session_factory=self._window._session_factory,
                    rehearse=(
                        rehearse_except is not None
                        and normalize_path(manifest.source.path) not in rehearse_except
                    ),
                    rehearsal=apply_write_refusal,
                )
                if refusal is not None:
                    excluded.append((path, refusal.message))
                    continue
                members.append(
                    BulkMutationMember(
                        manifest=manifest,
                        review_candidate_id=target.candidate_id,
                        moves_after_navidrome=built.moves_after_navidrome,
                        album_year=built.album_year,
                    )
                )
                currents.append(current)
                names_policy.reserve(manifest.source.path, manifest.target_path, built.numbered_for)
                if built.numbered_for is not None:
                    numbered.add(manifest.source.path)
                if skipped_destination is not None:
                    skipped_destinations.append(skipped_destination)
                if path_change_hold is not None:
                    path_holds.append((path, path_change_hold))
            # 0.8.62: a file whose exact change no longer matches its approval is left out here
            # and named with the reason (production: an approval without a genre, a file's
            # "BadMusic" in the change), instead of stopping the write part-way.
            mismatched = FileTransactionEventStore(
                self._window._session_factory
            ).review_authority_problems(
                [
                    (
                        member.manifest,
                        member.review_candidate_id,
                        member.manifest.requires_source_removal,
                    )
                    for member in members
                ],
                require_snapshot=False,
            )
            for index in sorted(mismatched, reverse=True):
                source = members.pop(index).manifest.source.path
                currents.pop(index)
                path_holds = [(held, reason) for held, reason in path_holds if held != source]
                excluded.append(
                    (source, f"its change no longer matches its approval ({mismatched[index]})")
                )
            # 0.8.62: every file is checked: the count says so before the album and playlist
            # steps (on 2026-11-29 "31 of 32" stayed through a 3-minute playlist search and the
            # recovery check after it, as if the last file were stuck).
            self.steps.progress.emit(len(paths), len(paths))
            if len(members) < 2:
                reason = recording_refusal_summary(recordings) or " ".join(
                    f"{path.name}: {reason}." for path, reason in excluded
                )
                raise MetadataMutationError(
                    "Bulk Apply needs at least two approved files that are still exactly as "
                    "approved. " + reason
                )
            # Departures can now precede arrivals. Keep each Now column with its song.
            current_by_path = {
                member.manifest.source.path: tags
                for member, tags in zip(members, currents, strict=True)
            }
            members, folder_holds = bind_bulk_album_companions(
                members,
                self._window._session_factory,
                copy_shared_album_images=self._window._user_settings.copy_shared_album_images,
                intake_folders=self._window._user_settings.intake_folders,
                path_holds=path_holds,
                image_notes=image_notes,
            )
            currents = [current_by_path[member.manifest.source.path] for member in members]
            if self._window._user_settings.playlist_files_follow_changes and any(
                member.manifest.requires_source_removal for member in members
            ):
                self._preflight_step(STEP_PLAYLIST_SEARCH)
            members, playlist_problems = bind_bulk_playlist_updates(
                members,
                self._window._session_factory,
                enabled=self._window._user_settings.playlist_files_follow_changes,
                cancelled=self._preflight_stopped,
                search=self.playlist_search(),
                notes=bulk_notes,
            )
            path_holds = list(folder_holds.items())
            return members, currents, skipped_destinations, path_holds, playlist_problems

        def rebuild(
            paths: tuple[Path, ...], *, confirmed_problems: tuple[PlaylistProblem, ...]
        ) -> tuple[BulkMutationPlan, tuple[PlaylistProblem, ...]]:
            """The batch of the files still in it, built again on the repaired bytes (on the
            write's worker, 0.8.61). 0.8.63: its playlist problems must be
            ``confirmed_problems``, the ones the confirmation acknowledged."""

            left: list[tuple[Path, str]] = []
            members, _currents, _skipped, _holds, problems = assemble(paths, left)
            if left:
                # 0.8.63: each by its path inside the library, and their paths for Show in Review.
                named = self.library_names(tuple(path for path, _reason in left))
                raise RepairRefused(
                    " ".join(f"{named[path]}: {reason.rstrip('.')}." for path, reason in left)
                    + " Preview again.",
                    paths=tuple(path for path, _reason in left),
                )
            # 0.8.63: a playlist problem changes no manifest, so it is compared here, before any
            # tag or path write (0.8.64: only those that ask; a library folder that changed is
            # noted in the Apply's History line).
            self.add_playlist_note(require_same_playlist_problems(confirmed_problems, problems))
            self._recheck_conductors(
                ((member.manifest, member.review_candidate_id) for member in members),
                after_repair=True,
            )
            return BulkMutationPlan.build(members), tuple(problems)

        # 0.8.63 (T1005 finding 8): this Apply's recovery reservation, one owner.
        apply_reservation = ApplyReservation()

        def prepare() -> BulkApplyPreflight | PreparedRun:
            paths, excluded = renew_authority()
            # 0.8.61 (part repair-on-apply): a damaged file is repaired first or left out with
            # its reason, as When an approved file is damaged says (one database read for the
            # batch; only damaged files are read).
            plans = plan_repairs(
                self._window._session_factory, self._window._create_ui_automation_service, paths
            )
            skipped = {
                key: plan for key, plan in plans.items() if plan.skipped and plan.skip_reason
            }
            excluded.extend(
                (path, str(skipped[normalize_path(path)].skip_reason))
                for path in paths
                if normalize_path(path) in skipped
            )
            paths = tuple(path for path in paths if normalize_path(path) not in skipped)
            # 0.8.62: every member that needs no repair first is rehearsed (see assemble).
            repaired = frozenset(key for key, plan in plans.items() if plan.steps)
            known = (*not_approved, *excluded)
            try:
                members, currents, skipped_destinations, path_holds, playlist_problems = assemble(
                    paths,
                    excluded,
                    rehearse_except=(
                        repaired if self._window._user_settings.rehearse_tag_writes else None
                    ),
                )
            except TooManyPlaylistLines:
                if preview_entry is not None or not chosen:
                    raise
                # 0.9.10: in parts, each with room for the playlist lines of its songs.
                return self._check_run(
                    [(path, chosen[path]) for path in paths], known, kept_cover_path
                )
            if queued_approvals:
                by_path = {member.manifest.source.path: member.manifest for member in members}
                if any(
                    approval.target.path not in by_path
                    or not approval.matches(by_path[approval.target.path])
                    for approval in queued_approvals
                ):
                    raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            if getattr(self._queued_preview_context, "token", None) is None:
                self.steps.progress.emit(len(paths), len(paths))
            self._preflight_step(STEP_RECOVERY_CHECK)
            recovery_root = members[0].manifest.backup_path.parent.parent
            controls = self._window.backup_controls
            kept = {normalize_path(member.manifest.source.path) for member in members}
            # 0.8.63 (T1006 finding 2): the projected peak of the members converted first.
            converting = convert_first_capacity.need(
                plan for key, plan in plans.items() if plan.steps and key in kept
            )
            backup_count = sum(member.manifest.backup_count for member in members)
            backup_bytes = sum(member.manifest.backup_bytes for member in members)
            saved_covers: list[SavedCover] = []
            if approved_cover_store is not None:
                usable_covers: dict[str, bool] = {}
                with self._window._session_factory() as session:
                    for member in members:
                        path = member.manifest.source.path
                        if path == kept_cover_path:
                            continue
                        cover = saved_cover_for(
                            session, path, candidate_id=member.review_candidate_id
                        )
                        if cover is None:
                            continue
                        if cover.sha256 not in usable_covers:
                            usable_covers[cover.sha256] = (
                                stored_payload(approved_cover_store, cover) is not None
                            )
                        if usable_covers[cover.sha256]:
                            saved_covers.append(cover)
            if saved_covers:
                covered = {cover.path for cover in saved_covers}
                converting = replace(
                    converting,
                    cover_sizes=tuple(
                        m.manifest.source.size_bytes
                        for m in members
                        if m.manifest.source.path in covered
                    ),
                )
            planned_files, planned_bytes = converting.planned(backup_count, backup_bytes)
            capacity = controls.assess_recovery_capacity(
                recovery_root,
                planned_file_count=planned_files,
                planned_bytes=planned_bytes,
                cancelled=self._preflight_stopped,
                progress=self._folder_progress(recovery_root),
                on_reserved=apply_reservation.splitter(
                    controls.configured_spelling(recovery_root),
                    converting.parts(backup_count, backup_bytes),
                ),
            )
            return BulkApplyPreflight(
                plan=BulkMutationPlan.build(members),
                unchanged_approval=(
                    direct
                    and scope == "selected"
                    and len(members) == len(requested)
                    and dict(visible_approvals) == chosen
                    and all(
                        previous_ids.get(member.manifest.source.path) == member.manifest.decision_id
                        for member in members
                    )
                ),
                unread_moves=self._unread_moves(tuple(m.manifest for m in members)),
                reduced_group=reduced_group,
                not_approved=not_approved,
                recovery_capacity=capacity,
                skipped_occupied_destinations=tuple(skipped_destinations),
                numbered_choice=(
                    self._window._user_settings.tranche_filename_collisions
                    if any(m.manifest.source.path in numbered for m in members)
                    else ""
                ),
                path_change_holds=tuple(path_holds),
                playlist_problems=playlist_problems,
                playlist_notes=tuple(bulk_notes),
                folder_image_notes=tuple(image_notes),
                currents=tuple(currents),
                saved_covers=tuple(saved_covers),
                left_out=tuple(excluded),
                repairs=tuple(plan for key, plan in plans.items() if plan.steps and key in kept),
                rebuild=partial(rebuild, confirmed_problems=playlist_problems),
                recovery_reservation=apply_reservation,
                convert_first=converting,
                keep_review_selection=bool(queued_approvals),
                removed_copies=self._removed_copies(members),
            )

        if preview_entry is not None:
            # A queued Apply never goes on in parts.
            whole = cast(Callable[[], BulkApplyPreflight], prepare)
            self._stage_queued_preview(preview_entry, whole, apply_reservation)
        else:
            self._start_file_preflight(
                prepare,
                action="bulk_apply",
                protected_paths=requested,
                status=f"Preparing exact Bulk Apply preview for {len(requested)} files…",
                reservation=apply_reservation,
            )

    def _begin_apply_workflow(
        self, paths: tuple[Path, ...], *, scope: Literal["selected", "approved"] = "selected"
    ) -> None:
        bulk = len(paths) > 1
        self._file_workflow_operation_id = uuid4().hex
        self._file_workflow_scope = f"{len(paths)} {scope} Review files" if bulk else paths[0]
        self._window._record_workflow_activity(
            operation_kind="bulk_apply" if bulk else "metadata_apply",
            event_type="STARTED",
            source_path=self._file_workflow_scope,
            message=(
                f"Preparing one exact Bulk Apply for {len(paths)} approved files."
                if bulk
                else "Preparing and applying one exact approved Review transaction."
            ),
            operation_id=self._file_workflow_operation_id,
            refresh_views=bulk,
        )

    def _confirm_bulk_apply(
        self, preflight: BulkApplyPreflight, *, retain_backup: bool, queued: bool = False
    ) -> bool:
        plan = preflight.plan
        removals = tuple(
            member for member in plan.members if member.manifest.requires_source_removal
        )
        renames = tuple(
            member for member in removals if mutation_path_change_kind(member.manifest) == "rename"
        )
        moves = tuple(
            member for member in removals if mutation_path_change_kind(member.manifest) == "move"
        )
        waiting = moves_waiting(plan.members)
        renamed = sum(path.parent == place.parent for path, place in waiting.items())
        self._unread_choice = "leave"
        cover_details = {
            saved.path: cover_size_provider(
                saved.picture.get("width"),
                saved.picture.get("height"),
                saved.byte_count,
                saved.image().provider_name,
            )
            for saved in preflight.saved_covers
        }
        locations = self.library_names(
            tuple(member.manifest.source.path for member in plan.members)
        )
        changes_by_member = tuple(
            apply_change_rows(
                track_label(
                    current.title,
                    "; ".join(current.artists) or None,
                    member.manifest.source.path,
                )
                + "\n"
                + locations[member.manifest.source.path],
                current,
                member.manifest,
                cover_detail=cover_details.get(member.manifest.source.path),
                place=member.moves_after_navidrome,
            )
            for member, current in zip(plan.members, preflight.currents, strict=False)
        )
        rows = tuple(row for member_rows in changes_by_member for row in member_rows)
        along = folder_rest_rows(
            folder.document() for member in plan.members for folder in member.moving_along
        )
        # 0.8.61: each repair a member needs first is its own row, before the tag changes.
        repair_plans = preflight.repairs
        rows = (*repair_rows(repair_plans, named=True), *rows, *along)
        if len(preflight.currents) != len(plan.members):
            # A preflight without the current tags (older callers): name each file.
            rows = tuple(
                ChangeRow(
                    member.manifest.source.path.name,
                    "Tags",
                    None,
                    "title, artist, album"
                    + (" and the path" if member.manifest.requires_source_removal else ""),
                    kind="tags",
                    file=str(member.manifest.source.path),
                )
                for member in plan.members
            )
            rows = (
                *repair_rows(repair_plans, named=True),
                *rows,
                *(
                    ChangeRow(
                        path.name, "Cover", "Current cover", detail, kind="covers", file=str(path)
                    )
                    for path, detail in cover_details.items()
                ),
                *along,
            )
        # 0.8.62: a left-out file by its path inside the library, so two copies with one title
        # are told apart (production: two "Close My Eyes Forever" in different folders).
        named = self.library_names(tuple(path for path, _reason in preflight.left_out))
        navidrome_warning = navidrome_apply_warning(
            self._window._user_settings.media_server_navidrome,
            (member.manifest for member in removals),
        )
        manifests = tuple(member.manifest for member in plan.members)
        history = review_history(self._window._user_settings, preflight)
        manifests = tuple(member.manifest for member in plan.members)
        problems = (
            *tag_version_warnings(manifests),
            *warning_lines(history),
            *self._move_note(preflight),
            *((navidrome_warning,) if navidrome_warning else ()),
            *((note,) if (note := moves_note(waiting, preflight.removed_copies)) else ()),
            # 0.9.2: each new folder whose year not all songs of its album carry.
            *(
                year_document_note(year)
                for year in album_year_documents(member.album_year for member in plan.members)
            ),
            *(
                # 0.8.62: a reason that is a sentence keeps its own full stop (it read
                # "...then scan it again.. It stays in Review.").
                left_out(named[path], reason, stays_in_review=True)
                for path, reason in preflight.left_out
            ),
            *not_approved_lines(preflight.not_approved),
            *((NAMES_QUESTION(),) if preflight.numbered_choice == "ask" else ()),
            *(
                f"A file name stays: {path} already exists and is never replaced."
                for path in preflight.skipped_occupied_destinations
            ),
            *(f"{path.name} {reason.rstrip('.')}." for path, reason in preflight.path_change_holds),
            *preflight.folder_image_notes,
            *(folder.message for member in plan.members for folder in member.staying_files),
            *(
                (preflight.recovery_capacity.message,)
                if preflight.recovery_capacity.low_disk_warning
                else ()
            ),
        )
        count = len(plan.members)
        kept = apply_backup_count(manifests, retain_backup)
        title = words.WRITE_FILES(n=count)
        # 0.8.5: one confirmation for the whole batch, tags and paths in one table (the
        # filename and folder changes no longer ask a second time).
        # 0.8.64: library folders the playlist search could not look in, and the playlist
        # review's plain notes (Kodi's), never open the confirmation on their own; their notice
        # goes to the progress line and History.
        asks = bool(
            cover_details
            or plan.companions
            or plan.moves_files_along
            or plan.playlist_edits
            or any(member.manifest.managed_values.cleared for member in plan.members)
            or problems_needing_choice(preflight.playlist_problems)
            or any(
                changes_disc_title(member.manifest)
                or member.manifest.managed_values.classical_tags is not None
                or member.manifest.managed_values.song_artists is not None
                or member.manifest.managed_values.conductor is not None
                or has_credits(member.manifest)
                for member in plan.members
            )
            or any(member.manifest.managed_values.changes_sorts for member in plan.members)
            or bool(repair_plans)
            or bool(preflight.unread_moves)
            or preflight.reduced_group
            or self.history_notices.needs_confirmation(history)
            or preflight.recovery_capacity.low_disk_warning
            or preflight.numbered_choice
            or write_questions.ask_about_apply(
                self._window._user_settings,
                unchanged=preflight.unchanged_approval,
                bulk=True,
                retained=retain_backup,
                changed_scope=bool(
                    removals or waiting or preflight.not_approved or preflight.left_out
                ),
                warnings=bool(problems or preflight.playlist_problems),
            )
        )
        if not asks and not queued:
            self._notice_unasked_playlists(
                preflight.playlist_problems,
                preflight.playlist_notes,
                self._unasked_lines(preflight),
            )
        accepted = not asks or confirm_write(
            self._window,
            WriteConfirmationSpec(
                title=title,
                summary=apply_summary(
                    manifests,
                    renames=len(renames) + renamed,
                    moves=len(moves) + len(waiting) - renamed,
                    retain_backup=retain_backup,
                    show_backup_size=any(
                        m.managed_values.disc_title is not None
                        or m.managed_values.sort_names is not None
                        or m.managed_values.song_artists is not None
                        or m.managed_values.conductor is not None
                        or has_credits(m)
                        for m in manifests
                    ),
                    cover_paths=cover_details,
                )
                + disc_title_summary(manifests)
                + sort_name_summary(manifests)
                + song_artist_summary(manifests)
                + conductor_summary(manifests)
                + credit_summary(manifests)
                + repair_sentence(repair_plans),
                rows=rows,
                other_files=other_files_text(
                    (
                        folder.document()
                        for member in plan.members
                        for folder in member.moving_along
                    ),
                    (
                        folder.document()
                        for member in plan.members
                        for folder in member.staying_files
                    ),
                ),
                **playlist_exception_dialog_fields(
                    (problem.display_document() for problem in preflight.playlist_problems),
                    problems,
                    (note.document() for note in preflight.playlist_notes),
                ),
                unchanged=(
                    *(() if cover_details else ("the embedded covers",)),
                    *(() if repair_plans else ("the audio",)),
                    "every file outside this batch",
                    "settings",
                ),
                steps=(
                    *disc_title_details(manifests),
                    *repair_steps(repair_plans),
                    *sort_name_details(manifests),
                    *song_artist_details(manifests),
                    *conductor_details(manifests),
                    *credit_details(manifests),
                    *apply_steps(
                        plan.members[0].manifest.backup_path.parent.parent,
                        retain_backup=kept == count,
                        batch=True,
                        mixed=0 < kept < count or bool(cover_details and not retain_backup),
                    ),
                    # 0.8.64: when the playlists were last checked.
                    *(
                        (self.playlist_check_step(),)
                        if (renames or moves) and self.playlist_check_step()
                        else ()
                    ),
                ),
                reversibility=(
                    words.APPLY_BATCH_RESTORE()
                    if kept == count
                    else undo_promise(kept + len(cover_details), count)
                ),
                confirm_label=title,
                optional_choice=MOVE_ANYWAY if waiting else "",
            ),
            on_choice=self._choose_unread,
        )
        if accepted and asks:
            self.history_notices.confirmed(history)
        return accepted

    def _present_bulk_apply_confirmation(self, preflight: BulkApplyPreflight) -> None:
        page = self._window.review_page
        chosen = self._choose_moves(preflight)
        if chosen is None:
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText("Apply cancelled. Nothing changed.")
            return
        preflight = chosen
        retain_backup = self._retain_apply_backup(preflight)
        if preflight.confirmed_backup_retained is not None:
            self._notice_unasked_playlists(
                (),
                history=self._unasked_lines(preflight),
            )
        if preflight.confirmed_backup_retained is None and not self._confirm_bulk_apply(
            preflight, retain_backup=retain_backup
        ):
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText("Bulk Apply cancelled · sources unchanged")
            self._record_apply_activity(
                bulk=True,
                event_type="CANCELLED",
                message="Bulk Apply was cancelled at confirmation; sources unchanged.",
            )
            return

        plan = preflight.plan
        removals = tuple(
            member for member in plan.members if member.manifest.requires_source_removal
        )
        repair_plans = preflight.repairs
        self._pending_skipped_apply_destinations = preflight.skipped_occupied_destinations
        self._pending_apply_path_holds = preflight.path_change_holds
        self._keep_moves(moves_waiting(plan.members), preflight)
        manifest_ids = tuple(member.manifest.manifest_id for member in plan.members)
        removal_ids = tuple(member.manifest.manifest_id for member in removals)
        authorization = BulkMutationAuthorization(
            plan_id=plan.plan_id,
            apply_authorized=True,
            manifest_ids=manifest_ids,
            source_removal_manifest_ids=removal_ids,
        )
        try:
            with self._window._session_factory.begin() as session:
                repository = ReviewExecutionSnapshotRepository(session)
                for member in plan.members:
                    repository.bind(
                        member.manifest,
                        MutationAuthorization(
                            manifest_id=member.manifest.manifest_id,
                            apply_authorized=True,
                            source_removal_authorized=(member.manifest.manifest_id in removal_ids),
                            review_candidate_id=member.review_candidate_id,
                        ),
                    )
        except ValueError as exc:
            self._pending_skipped_apply_destinations = ()
            self._pending_apply_path_holds = ()
            self._window.review_queue_controller.clear_review_continuation()
            page.review_action_status.setText("Bulk Apply unavailable · Review snapshot conflict")
            detail = safe_status_error(str(exc))
            page.review_action_status.setToolTip(detail)
            self._record_apply_activity(
                bulk=True,
                event_type="FAILED",
                message=detail,
            )
            return

        rebuild = preflight.rebuild
        service_factory = self._window._create_ui_automation_service
        rehearse = self._window._user_settings.rehearse_tag_writes
        content_mismatch = self._window._user_settings.content_mismatch_files
        token = ScanCancellationToken() if repair_plans else None
        self._last_apply_repairs = ()
        self._kept_backups = []
        self._apply_frame_repairs_planned = _plans_final_frames(
            step for item in repair_plans for step in item.steps
        )
        self._last_apply_left_out = ()
        # 0.8.64: each file the repairs left out that is not back as it was, in its own words,
        # for a write that stops after the repairs.
        left_notes: list[str] = []

        def repaired_batch(service: Any) -> tuple[BulkMutationPlan, tuple[DoneRepair, ...]]:
            """0.8.61: the confirmed repairs, one file at a time (Pause holds at the next
            file boundary; Continue goes on; Cancel ends there), then the batch rebuilt on the
            repaired bytes."""

            if token is None:  # narrowed: a batch with repairs has its token
                raise MetadataMutationError("Preview the batch again.")
            self._repairs_running = True
            try:
                batch = run_batch(
                    service,
                    repair_plans,
                    expected={
                        normalize_path(member.manifest.source.path): member.manifest.source
                        for member in plan.members
                    },
                    is_cancelled=token.is_cancelled,
                    wait_while_paused=lambda: not token.checkpoint(),
                    progress=lambda done, total, name: self.steps.progress.emit(done, total),
                    reservation=preflight.recovery_reservation,
                )
            finally:
                self._repairs_running = False
            done = batch.all_done()
            if batch.stopped:
                # 0.8.61: Cancel writes no tags; the finished repairs stay, each with its Undo
                # (a file whose repair was under way was put back).
                self._last_apply_repairs = done
                raise RepairsStopped(
                    "Cancelled before any tags were written." + batch.ended_words()
                )
            left_out = tuple(
                (member.manifest.source.path, batch.skipped[key])
                for member in plan.members
                if (key := normalize_path(member.manifest.source.path)) in batch.skipped
            )
            kept = tuple(
                member.manifest.source.path
                for member in plan.members
                if normalize_path(member.manifest.source.path) not in batch.skipped
            )
            try:
                if len(kept) < 2:
                    raise RepairRefused(
                        "Bulk Apply needs at least two files: "
                        + " ".join(f"{path.name}: {reason}" for path, reason in left_out)
                    )
                if rebuild is None:  # narrowed: the preflight of a batch with repairs sets it
                    raise RepairRefused("Preview the batch again.")
                fresh, rebuilt_problems = rebuild(kept)
                # 0.8.64 (review fix): a confirmed playlist whose folder can no longer be
                # searched is left out with a note; the rest must be the confirmed write.
                from beatneat.automation.apply_repairs import (
                    unreached_playlists_words as playlists_out_of_reach,
                )

                out_of_reach = require_same_write(
                    [
                        member.manifest
                        for member in plan.members
                        if normalize_path(member.manifest.source.path) not in batch.skipped
                    ],
                    [member.manifest for member in fresh.members],
                    batch.done,
                    unreachable=rebuilt_problems,
                )
                self.add_playlist_note(playlists_out_of_reach(out_of_reach))
                for member in fresh.members:
                    if normalize_path(member.manifest.source.path) in batch.done:
                        _rehearsal_refusal(
                            member.manifest,
                            rehearse=rehearse,
                            content_mismatch_files=content_mismatch,
                        )
                # 0.8.63 (T1006 finding 2): the rebuilt batch, checked again with the real sizes
                # (0.8.64: also when no planned conversion stayed, so the room held for one put
                # back is given back).
                bulk_reassess = self._converted_reassessment(preflight.recovery_reservation)
                converted = convert_first_capacity.converted_paths(done)
                planned = preflight.convert_first is not None and bool(
                    preflight.convert_first.converted_files
                )
                if bulk_reassess is not None and (converted or planned):
                    bulk_reassess(
                        fresh.members[0].manifest.backup_path.parent.parent,
                        fresh.backup_count,
                        fresh.backup_bytes,
                        converted,
                    )
            except RepairRefused as refused:
                outcome = read_put_back(
                    done, undo_done(service, done, reservation=preflight.recovery_reservation)
                )
                # 0.8.63: the files the refusal names, for the banner's Show in Review (read on
                # the GUI thread once the worker ends), and the outcome of the tags and of the
                # repairs said apart (0.8.64, T1010b: read from the files, the left-out ones'
                # put-backs too).
                self._failed_apply_paths = refused.paths
                raise MetadataMutationError(
                    batch_refusal_words(
                        refused.message, outcome, unrestored=batch.unrestored_notes()
                    )
                ) from None
            except BaseException as error:
                # 0.8.64: a repair that could not go back is said, never left silently, and so is
                # each file left out earlier that is not back as it was.
                undo_for_error(
                    service,
                    done,
                    error,
                    written=False,
                    reservation=preflight.recovery_reservation,
                    unrestored=batch.unrestored_notes(),
                )
                raise
            self._last_apply_left_out = left_out
            left_notes[:] = batch.unrestored_notes()
            return fresh, done

        reservation = preflight.recovery_reservation
        converting = preflight.convert_first or convert_first_capacity.NO_NEED
        cover_paths = {cover.path for cover in preflight.saved_covers}
        planned_files, planned_bytes = converting.planned(plan.backup_count, plan.backup_bytes)
        recheck = self._recovery_recheck(
            plan.members[0].manifest.backup_path.parent.parent,
            planned_file_count=planned_files,
            planned_bytes=planned_bytes,
            confirmed=preflight.recovery_capacity,
            reservation=reservation,
            paths=tuple(member.manifest.source.path for member in plan.members),
            accepted_moves=preflight.unread_moves if preflight.navidrome_write_now else (),
            manifests=tuple(member.manifest for member in plan.members),
            parts=converting.parts(plan.backup_count, plan.backup_bytes),
        )

        def apply(
            progress: Callable[[int, int, str], None] | None = None,
        ) -> BulkMetadataMutationReceipt | _RecordingBlocked:
            # 0.8.63: the recovery folder once more, before anything changes.
            try:
                recheck()
            except _RecordingRefused as refusal:
                return refusal.blocked
            try:
                self._recheck_conductors(
                    (member.manifest, member.review_candidate_id) for member in plan.members
                )
                receipt = write(progress)
            except BaseException:
                if reservation is not None:
                    reservation.after_write_failed()  # T1005 finding 8
                raise
            if reservation is not None:
                # T1005 finding 8, T1006 finding 2: what stays in the folder stays counted.
                reservation.after_write_succeeded(
                    retained=retain_backup,
                    manifests=tuple(member.manifest for member in receipt.member_receipts),
                    cover_paths=cover_paths,
                )
            return receipt

        def seal_written_covers(receipts: tuple[MetadataMutationReceipt, ...]) -> None:
            seal_confirmed_covers(
                self._window._session_factory,
                tuple(member.target_path for member in receipts),
                tuple(saved.decision_id for saved in preflight.saved_covers),
                plan.plan_id,
                True,
            )

        def write(
            progress: Callable[[int, int, str], None] | None = None,
        ) -> BulkMetadataMutationReceipt:
            written, written_authorization = plan, authorization
            done: tuple[DoneRepair, ...] = ()
            service: Any = None
            try:
                if repair_plans:
                    self.steps.emit_step(STEP_REPAIRING)
                    service = service_factory()
                    written, done = repaired_batch(service)
                    written_removals = tuple(
                        member.manifest.manifest_id
                        for member in written.members
                        if member.manifest.requires_source_removal
                    )
                    written_authorization = BulkMutationAuthorization(
                        plan_id=written.plan_id,
                        apply_authorized=True,
                        manifest_ids=tuple(
                            member.manifest.manifest_id for member in written.members
                        ),
                        source_removal_manifest_ids=written_removals,
                    )
                    with self._window._session_factory.begin() as session:
                        repository = ReviewExecutionSnapshotRepository(session)
                        for member in written.members:
                            repository.bind(
                                member.manifest,
                                MutationAuthorization(
                                    manifest_id=member.manifest.manifest_id,
                                    apply_authorized=True,
                                    source_removal_authorized=(
                                        member.manifest.manifest_id in written_removals
                                    ),
                                    review_candidate_id=member.review_candidate_id,
                                ),
                            )
                moving = [
                    member.manifest.source.path
                    for member in written.members
                    if path_changed(member.manifest.source.path, member.manifest.target_path)
                ]
                with self._window._playlist_carry_scope(
                    moving, operation_kind="review.bulk_apply", moving=bool(moving)
                ) as playlist_carry:
                    if reservation is not None:
                        reservation.writing = True  # backups from here on
                    try:
                        receipt = BulkMetadataMutationExecutor(
                            event_store=BulkFileTransactionEventStore(
                                self._window._session_factory
                            ),
                            file_event_store=FileTransactionEventStore(
                                self._window._session_factory
                            ),
                            project=FileProjectionService(
                                session_factory=self._window._session_factory
                            ).project,
                            progress=progress,
                        ).apply(
                            plan=written,
                            authorization=written_authorization,
                            when_stopped="keep_written",
                        )
                    except BulkMetadataMutationError as stopped_error:
                        if stopped_error.stopped is not None:
                            for old, new in stopped_error.stopped.kept_moves:
                                playlist_carry.moved(old, new)
                        raise
                    for member_receipt in receipt.member_receipts:
                        playlist_carry.moved(member_receipt.source_path, member_receipt.target_path)
            except BaseException as exc:
                if isinstance(exc, BulkMetadataMutationError):
                    # 0.8.62: the files the failure names, for the banner's Show in Review (so
                    # the exact copy is withdrawn), read on the GUI thread once the worker ends.
                    self._failed_apply_paths = failed_member_paths(written, exc)
                    if (stopped := exc.stopped) is not None:
                        self._stopped_bulk_apply = stopped
                        keep_stopped_cover_promises(
                            self._window._session_factory,
                            stopped.kept,
                            tuple(saved.decision_id for saved in preflight.saved_covers),
                            True,
                        )
                        if not retain_backup and not full_backups_are_on(
                            self._window._session_factory
                        ):
                            self._kept_backups += release_temporary_kept_backups(
                                self._window._session_factory,
                                stopped,
                                written.members[0].manifest.backup_path.parent.parent,
                                cover_paths,
                            )
                        safe_paths = repair_paths_to_put_back(written, stopped)
                        done = tuple(
                            repair for repair in done if normalize_path(repair.path) in safe_paths
                        )
                if (done or left_notes) and service is not None:
                    # Put back repairs of files left unchanged. Kept writes and unresolved
                    # recovery retain their own receipts.
                    undo_for_error(
                        service,
                        done,
                        exc,
                        written=True,
                        reservation=reservation,
                        unrestored=left_notes,
                    )
                raise
            finally:
                if service is not None:
                    close = getattr(service, "close", None)
                    if callable(close):
                        close()
            self._last_apply_repairs = done
            seal_written_covers(receipt.member_receipts)
            if not retain_backup and not full_backups_are_on(self._window._session_factory):
                backup_root = written.members[0].manifest.backup_path.parent.parent
                for member_receipt in receipt.member_receipts:
                    if requires_review_backup(member_receipt.manifest, cover_paths):
                        continue
                    if not remember_tags(self._window._session_factory, member_receipt):
                        continue
                    if notice := release_after_write(member_receipt, backup_root):
                        self._kept_backups.append(notice)
            return receipt

        if token is not None:
            # 0.8.61: the repair phase's own job (Pause, Continue and Cancel between files).
            self.repair_job.cancellation = token
            self.repair_job.state = "idle"
            self.repair_job.begin(sum(1 for item in repair_plans if item.steps))

        self._start_file_mutation(
            apply,
            action="bulk_apply",
            status=f"Applying reviewed changes to {len(plan.members)} files…",
            retain_backup=retain_backup,
            progress_action=apply,
            total_units=len(plan.members),
            protected_paths=tuple(member.manifest.source.path for member in plan.members),
            reservation=reservation,
            keep_review_selection=preflight.keep_review_selection,
            confirmed_bulk_covers=tuple(
                replace(cover, backup_retained=True) for cover in preflight.saved_covers
            ),
        )

    @Slot()
    def undo_last_bulk_file_changes(self) -> None:
        self._undo_bulk_receipt(self._window._last_bulk_file_receipt)

    def _undo_bulk_receipt(self, receipt: BulkMetadataMutationReceipt | None) -> None:
        page = self._window.review_page
        if self._window._safe_mode:
            page.review_action_status.setText("Bulk Undo is disabled in Safe Mode")
            return
        if receipt is None:
            page.review_action_status.setText("No committed Bulk Apply is available to undo")
            return
        if self._window._has_active_job(ignore_identification=True, ignore_cover_discovery=True):
            page.review_action_status.setText(
                "Bulk Undo refused · another task is active. Retry when it finishes."
            )
            return
        menu = self._window.track_menu_controller
        if reason := menu.server_change_blocker("files"):
            page.review_action_status.setText(reason)
            self._window.writer_lease_controller.ask_to_write(
                "undo the Apply", retry=lambda: self._undo_bulk_receipt(receipt)
            )
            return
        lease = self._window.writer_lease_controller
        if lease.server_click("undo the Apply", lambda: self._undo_bulk_receipt(receipt)):
            return
        holder = lease.tool_server_holder()
        if holder is not None and (reason := lease.review_request_blocker()):
            page.review_action_status.setText(reason)
            return
        companions = CompanionCreationService(self._window._session_factory)
        created_lyrics = tuple(
            path
            for member in receipt.member_receipts
            if member.manifest.managed_values.lyrics is not None
            for path in companions.undo_paths(member.operation_id)
        )
        write_now = confirm_apply_undo(
            self._window,
            apply_undo_question(
                [
                    (member.target_path, member.source_path)
                    for member in reversed(receipt.member_receipts)
                ],
                factory=self._window._session_factory,
                operations=[member.operation_id for member in reversed(receipt.member_receipts)],
                pictures=[move.target_path for move in receipt.plan.companions if move.copy],
                playlists=[edit.path for edit in receipt.plan.playlist_edits],
                lyrics=created_lyrics,
                covers=True,
                notes=((COMES_BACK,) if receipt.plan.moves_files_along else ())
                + plex_undo.question(self._window),
            ),
            tuple(
                member.target_path
                for member in receipt.member_receipts
                if may_change_song_identity(member.manifest.managed_values)
            ),
            ask=confirm_write,
        )
        if write_now is None:
            return
        blocker = menu.server_change_blocker if holder is not None else menu.change_blocker
        if reason := blocker("files"):
            page.review_action_status.setText(reason)
            return
        if holder is not None:
            self._server_changes().undo(
                "review.bulk_undo",
                receipt.operation_id,
                tuple(member.target_path for member in receipt.member_receipts),
                holder,
                navidrome_write_now=write_now,
            )
            return

        preflight = UndoPreflight(self.steps)

        def undo(
            progress: Callable[[int, int, str], None] | None = None,
        ) -> _BulkUndoResult | dict[str, str]:
            executor = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(self._window._session_factory),
                file_event_store=FileTransactionEventStore(self._window._session_factory),
                project=FileProjectionService(
                    session_factory=self._window._session_factory
                ).project,
                progress=progress,
            )
            # A rename or cover may still supersede these files. Check its batch first,
            # then check every file again in the executor once those writes are undone.
            committed = executor.require_confirmed_batch(receipt, verify_current_files=False)
            with (
                closing(self._window._create_ui_automation_service()) as service,
                service.prepare_bulk_undo(
                    committed.operation_id,
                    committed.member_receipts,
                    navidrome_write_now=write_now,
                    progress=preflight.progress,
                    is_cancelled=preflight.is_cancelled,
                    begin_write=preflight.begin_write,
                ) as (covers, _),
            ):
                if covers is None:
                    return {"status": "cancelled"}
                moved = [
                    member
                    for member in committed.member_receipts
                    if path_changed(member.source_path, member.target_path)
                ]
                with self._window._playlist_carry_scope(
                    [member.target_path for member in moved],
                    operation_kind="review.bulk_undo",
                    moving=bool(moved),
                ) as playlist_carry:
                    undone = executor.undo(committed)
                    for member in moved:
                        playlist_carry.moved(member.target_path, member.source_path)
                return _BulkUndoResult(undone, tuple(row["operation_id"] for row in covers))

        self._start_file_mutation(
            undo,
            action="bulk_undo",
            undo_preflight=preflight,
            status=f"Restoring {len(receipt.member_receipts)} files from verified backups…",
            progress_action=undo,
            total_units=len(receipt.member_receipts),
        )

    @Slot()
    def undo_last_file_changes(self) -> None:
        self.preview_last_change()

    def preview_last_change(self, run: str | None = None, *, apply_id: str | None = None) -> None:
        from beatneat.application.activity_feed import find_entry
        from beatneat.application.rename_after_apply import linked_undo_moves, require_delayed_undo
        from beatneat.db.full_auto_runs import latest

        if blocking := self._window._blocking_job_key(
            ignore_identification=True, ignore_cover_discovery=True
        ):
            if blocking == "file_mutation" and apply_id and self._file_mutation_action == "apply":
                receipt = self._window._last_file_receipt
                if receipt is not None and receipt.operation_id == apply_id:
                    self._undo_after_apply = apply_id
            job = waits_for(blocking).removeprefix("Available when ")
            self._window.review_page.review_action_status.setText(f"Undo waits until {job}")
            return
        factory = self._window._session_factory
        receipt = self._window._last_file_receipt
        if apply_id and (receipt is None or receipt.operation_id != apply_id):
            self._last_change_error("latest", run_words.UNDO_UNAVAILABLE())
            return

        def read(_progress: Any) -> object:
            operation, auto = ("", run) if run else latest(factory)
            if auto:
                if apply_id:
                    return _ReviewUndoBlocked(run_words.UNDO_NEWER)
                return find_entry(factory, f"workflow:{auto}")
            if not receipt or not operation:
                return operation
            if operation == receipt.operation_id:
                return _ReviewUndo(operation)
            # A delayed move can be newer than an unrelated edit. Look past that exact
            # rename only, then check the same files and backups that Undo will check.
            try:
                moves = linked_undo_moves(factory, receipt.operation_id, [receipt])
                if len(moves) != 1 or moves[0].operation_id != operation:
                    return operation
                if latest(factory, without_move=operation) != (receipt.operation_id, None):
                    return operation
                require_delayed_undo(factory, [receipt], moves)
            except (RuntimeError, OSError, ValueError):
                return _ReviewUndoBlocked(run_words.UNDO_MOVE_UNVERIFIED)
            if len(moves[0].plan.members) != 1:
                return _ReviewUndoBlocked(run_words.UNDO_MOVE_UNVERIFIED)
            return _ReviewUndo(receipt.operation_id, moves[0])

        if not self._last_change.busy:
            self._last_change.start("run" if run else "latest", read)

    def _last_change_error(self, _phase: str, message: str) -> None:
        self._window.status_label.setText(message)
        self._window.review_page.review_action_status.setText(message)

    def _show_last_change(self, phase: str, result: object) -> None:
        from beatneat.application.activity_feed import ActivityEntry
        from beatneat.ui import messages_full_auto as auto

        if self._window._safe_mode:
            return
        if isinstance(result, _ReviewUndoBlocked):
            self._last_change_error(phase, result.reason())
            return
        if isinstance(result, ActivityEntry) and result.undo_operation_id:
            self._window.activity_controller.undo(result)
            return
        receipt = self._window._last_file_receipt
        if (
            isinstance(result, _ReviewUndo)
            and receipt
            and result.operation_id == receipt.operation_id
        ):
            self._undo_file_receipt(receipt, move=result.move)
            return
        if phase == "run":
            self._last_change_error(phase, auto.NEWER() if result else auto.GONE())
        else:
            self._last_change_error(
                phase, run_words.UNDO_NEWER() if result else run_words.UNDO_UNAVAILABLE()
            )

    def _undo_file_receipt(
        self, receipt: MetadataMutationReceipt | None, *, move: FilenameRenameReceipt | None = None
    ) -> None:
        if self._window._safe_mode:
            self._window.review_page.review_action_status.setText(
                "Media Undo is disabled in Safe Mode"
            )
            return
        status = self._window.review_page.review_action_status
        if receipt is None:
            status.setText("There is no file change to undo.")
            return
        if blocking := self._window._blocking_job_key(
            ignore_identification=True, ignore_cover_discovery=True
        ):
            job = waits_for(blocking).removeprefix("Available when ")
            status.setText(f"Undo waits until {job}")
            return
        menu = self._window.track_menu_controller
        if reason := menu.server_change_blocker("files"):
            self._window.review_page.review_action_status.setText(reason)
            self._window.writer_lease_controller.ask_to_write(
                "undo the Apply",
                retry=partial(self.preview_last_change, apply_id=receipt.operation_id),
            )
            return
        lease = self._window.writer_lease_controller
        if lease.server_click(
            "undo the Apply", partial(self.preview_last_change, apply_id=receipt.operation_id)
        ):
            return
        holder = lease.tool_server_holder()
        if holder is not None and (reason := lease.review_request_blocker()):
            status.setText(reason)
            return
        companions = (
            CompanionCreationService(self._window._session_factory).undo_paths(receipt.operation_id)
            if receipt.manifest.managed_values.lyrics is not None
            else ()
        )
        current = move.plan.members[0].target_path if move else receipt.target_path
        factory = self._window._session_factory
        with factory() as session:
            wrote_cover = cover_written_with(session, receipt.operation_id, current)
        playlists = list(receipt.manifest.playlist_edits)
        if move:
            playlists.extend(move.plan.playlist_edits)
        write_now = confirm_apply_undo(
            self._window,
            apply_undo_question(
                [(current, receipt.source_path)],
                tag_edit=receipt.manifest.managed_values.tag_patch is not None,
                factory=self._window._session_factory,
                operations=[receipt.operation_id],
                pictures=[move.target_path for move in receipt.manifest.companions if move.copy],
                playlists=[edit.path for edit in playlists],
                lyrics=companions,
                covers=wrote_cover is not None,
                notes=((COMES_BACK,) if receipt.manifest.takes_files_along else ())
                + plex_undo.question(self._window),
            ),
            (receipt.target_path,)
            if may_change_song_identity(receipt.manifest.managed_values)
            else (),
            ask=confirm_write,
        )
        if write_now is None:
            return
        blocker = menu.server_change_blocker if holder is not None else menu.change_blocker
        if reason := blocker("files"):
            self._window.review_page.review_action_status.setText(reason)
            return
        if holder is not None:
            self._server_changes().undo(
                "review.undo",
                receipt.operation_id,
                (receipt.target_path,),
                holder,
                navidrome_write_now=write_now,
            )
            return

        preflight = UndoPreflight(self.steps)
        blocked: _ReviewUndoBlocked | None = None

        def begin_write(message: str) -> bool:
            nonlocal blocked
            # Another change may have landed during confirmation or the Navidrome scan.
            if move:
                from beatneat.db.full_auto_runs import latest

                if latest(factory) != (move.operation_id, None):
                    blocked = _ReviewUndoBlocked(run_words.UNDO_NEWER)
                    return False
            return preflight.begin_write(message)

        def undo() -> object:
            # 0.8.65: the Undo Activity and the server run. It puts the cover this Apply wrote
            # back first; undoing the tags alone was refused, the file having changed since.
            service = self._window._create_ui_automation_service()
            try:
                result = service.undo_review_apply(
                    receipt.operation_id,
                    navidrome_write_now=write_now,
                    progress=preflight.progress,
                    is_cancelled=preflight.is_cancelled,
                    begin_write=begin_write,
                )
                return blocked if blocked and result.get("status") == "cancelled" else result
            finally:
                service.close()

        self._start_file_mutation(
            undo, action="undo", status="Undoing tag/path change…", undo_preflight=preflight
        )

    def _start_file_mutation(
        self,
        action_callable: Callable[[], object],
        *,
        action: Literal["apply", "undo", "bulk_apply", "bulk_undo", "queued_apply"],
        status: str,
        progress_action: (Callable[[Callable[[int, int, str], None]], object] | None) = None,
        total_units: int = 1,
        protected_paths: tuple[Path, ...] = (),
        reservation: ApplyReservation | None = None,
        keep_review_selection: bool = False,
        confirmed_bulk_covers: tuple[SavedCover, ...] | None = None,
        retain_backup: bool = True,
        undo_preflight: UndoPreflight | None = None,
        run_token: ScanCancellationToken | None = None,
    ) -> None:
        if self._window._pending_bundled_artwork_source is not None:
            self._window.review_page.review_action_status.setText(
                "A confirmed cover is waiting to be written"
            )
            if reservation is not None:
                reservation.give_back()
            return
        blocking = self._window._blocking_job_key(
            ignore_identification=True,
            ignore_library_processing=bool(protected_paths),
            ignore_automatic_plex=action in {"apply", "bulk_apply", "queued_apply"},
            # The confirmed scope is already frozen. A newly selected row can search for covers
            # beside that transaction without changing the cover in its preview.
            ignore_cover_discovery=True,
        )
        if blocking or (
            protected_paths and self._window._background_processing_conflicts(protected_paths)
        ):
            self._window.review_page.review_action_status.setText(
                waits_for(blocking or "the background read of the selected file")
            )
            if reservation is not None:
                reservation.give_back()  # 0.8.63 (T1005 finding 8): the write never started
            return
        self._file_mutation_action = action
        self._undo_preflight = undo_preflight
        self._file_mutation_keeps_review_selection = keep_review_selection
        self._confirmed_bulk_covers = confirmed_bulk_covers
        self._mutation_backup_retained = retain_backup
        self._stopped_bulk_apply = None
        if action in {"apply", "bulk_apply", "queued_apply"}:
            # 0.8.37 (part LA): Plex's new-item watermark, read beside the write, for the
            # automatic sync after it (renamed files are found in one listing).
            self._window.plex_sync_controller.history_capture_fence.start_capture()
            self._window.plex_sync_controller.note_write_starting()
        if protected_paths:
            self._job_paths = (
                frozenset(protected_paths)
                if run_token is not None
                else frozenset(path.absolute() for path in protected_paths)
            )
        self._file_mutation_started_at = time.monotonic()
        self._file_mutation_total = max(1, total_units)
        job = self.mutation_job
        job.started_at = self._file_mutation_started_at
        job.total = self._file_mutation_total
        # A long run checks its token only at safe boundaries.
        job.cancellation = run_token
        if run_token is not None:
            self._ordinary_controls = job.controls
            job.controls = JobControls(pause=True, stop=True, writes_files=True)
        job.begin(None)
        job.thread = QThread(self._window)
        worker_action = (
            progress_action
            if progress_action is not None
            else lambda _report_progress: action_callable()
        )
        job.worker = FileMutationWorker(refusing_lease(worker_action), accepts_progress=True)
        job.worker.moveToThread(job.thread)
        job.worker.progress.connect(self._on_file_mutation_progress)
        job.worker.external_edits.connect(self._show_external_edits)
        job.worker.finished.connect(self._on_file_mutation_finished)
        job.worker.failed.connect(self._on_file_mutation_failed)
        job.worker.finished.connect(job.thread.quit)
        job.worker.failed.connect(job.thread.quit)
        job.worker.finished.connect(job.worker.deleteLater)
        job.worker.failed.connect(job.worker.deleteLater)
        if reservation is not None:
            # A worker can stop at admission, recording or move checks before it
            # enters write(). Only return this worker's unused preflight space.
            # Once writing starts its own success/failure handling owns all copies.
            def return_unused_space() -> None:
                if not (reservation.ended or reservation.writing or reservation.converting):
                    reservation.give_back()

            job.thread.finished.connect(return_unused_space, Qt.ConnectionType.DirectConnection)
        job.thread.finished.connect(self._on_file_mutation_thread_finished)
        job.thread.finished.connect(job.thread.deleteLater)
        line = getattr(self._window.review_page, "review_progress", None)
        title = {
            "undo": "Undoing 1 change",
            "bulk_undo": f"Undoing {plural(self._file_mutation_total, 'change')}",
            "bulk_apply": f"Applying {plural(self._file_mutation_total, 'change')}",
        }.get(action, status.rstrip("…."))
        first_step = (
            backing_up_step(self._file_mutation_total)
            if action in {"apply", "bulk_apply", "queued_apply"}
            else STEP_STARTING_WRITE
        )
        if line is not None and line.busy:
            line.set_cancellable(False)
            line.set_step(first_step)
        else:
            self._progress_start(title, first_step)
        self._window.review_selection_controller.update_file_write_actions()
        self._window.review_selection_controller.update_review_editing()
        if run_token is not None and line is not None:
            line.run_controls()
        thread_lifetime.start_worker(job.thread, job.worker)
        if reservation is not None:
            # If setup raises, the preflight's finally still gives its space back.
            reservation.handed_to_write = True

    @Slot(int, int, str)
    def _on_file_mutation_progress(self, completed: int, total: int, path_text: str) -> None:
        self._on_job_count(completed, total)
        if self.mutation_job.cancellation is not None:
            self._on_job_step(Path(path_text).name)
            return
        self._on_job_step(f"Backing up and writing {Path(path_text).name}…")
        # The terminal handler performs one exact Review reload together with its next-row
        # continuation. A delayed progress refresh could otherwise re-sort the State column
        # between those steps and briefly expose row zero. History remains live during Apply.
        self._window._queue_live_list_refresh(Path(path_text), history=True)

    def _forget_undone_covers(self, operations: Iterable[str]) -> None:
        cover = self._window._last_artwork_receipt
        if cover is not None and cover.operation_id in operations:
            self._window._last_artwork_receipt = None
            self._window.artwork_lookup_controller.update_artwork_write_actions()

    @Slot(object)
    def _show_external_edits(self, edits: list[ExternalEdit]) -> None:
        if self.sender() is self.mutation_job.worker and not self.mutation_job.preview_abandoned:
            show_external_edits(self._window, edits)

    @Slot(object)
    def _on_file_mutation_finished(self, result: object) -> None:
        page = self._window.review_page
        if isinstance(result, dict) and result.get("chunk_run_id") and "written" in result:
            self._window.tools_wiring.after_tool_write("review_apply")
            message = run_finished(result)
            page.review_action_status.setText(message)
            self._window.status_label.setText(message)
            self._end_run_activity(
                "CANCELLED"
                if result["cancelled"]
                else "BLOCKED"
                if result.get("covers_owed")
                else "COMPLETED",
                message,
            )
            return
        if isinstance(result, _RecordingBlocked):
            if (
                result.workflow != self._file_workflow_operation_id
                or result.request is not self._recheck_cancel
                or self._file_mutation_action not in {"apply", "bulk_apply", "queued_apply"}
            ):
                return
            self._recheck_cancel = None
            self._window.review_queue_controller.clear_review_continuation()
            self._pending_skipped_apply_destinations = ()
            self._pending_apply_path_holds = ()
            self._window._pending_bundled_artwork = None
            self._window._pending_bundled_artwork_source = None
            self._failed_apply_paths = ()
            if result.external_edits:
                show_external_edits(self._window, result.external_edits)
            detail = safe_status_error(result.message, limit=1200)
            shown = display_status(detail)
            page.review_action_status.setText(shown)
            page.review_action_status.setToolTip(shown)
            self._window.status_label.setText(shown)
            if result.workflow is not None:
                self._record_apply_activity(
                    bulk=self._file_mutation_action == "bulk_apply",
                    event_type="BLOCKED",
                    message=detail,
                )
            self._window.job_surface_controller.refresh_job_drawer()
            return
        if isinstance(result, _BulkUndoResult):
            self._forget_undone_covers(result.cover_ids)
            result = result.receipt
        if (
            self._file_mutation_action in {"undo", "bulk_undo"}
            and isinstance(result, dict)
            and result.get("status") == "cancelled"
        ):
            page.review_action_status.setText("Undo cancelled. No files changed.")
            return
        if isinstance(result, (WriteRefused, _ReviewUndoBlocked)):
            # A failed Undo check and a refused writer lease both stop the pending work.
            self._pending_skipped_apply_destinations = ()
            self._pending_apply_path_holds = ()
            self._window._pending_bundled_artwork = None
            self._window._pending_bundled_artwork_source = None
            if isinstance(result, _ReviewUndoBlocked):
                self._window.review_queue_controller.clear_review_continuation()
                self._last_change_error("latest", result.reason())
                return
            bulk = self._file_mutation_action in {"bulk_apply", "bulk_undo"}
            undo = self._file_mutation_action in {"undo", "bulk_undo"}
            label = "Undo" if undo else "Bulk Apply" if bulk else "Apply"
            self._show_refused_write(f"{label} stopped", "undo" if undo else "apply", writing=True)
            if self._file_workflow_operation_id is not None:
                self._record_apply_activity(bulk=bulk, event_type="BLOCKED", message=result.message)
            self._window.job_surface_controller.refresh_job_drawer()
            return
        skipped_destinations = self._pending_skipped_apply_destinations
        path_holds = self._pending_apply_path_holds
        if self._file_mutation_action == "apply" and self._kept_backups:
            self._mutation_backup_retained = True  # after all: the song had changed again
        if self._file_mutation_action == "apply" and isinstance(result, MetadataMutationReceipt):
            self._window.queue_media_server_refresh((result.operation_id,))
            self._queue_moves(result.operation_id)
            elapsed = max(0.0, time.monotonic() - self._file_mutation_started_at)
            self._window._last_file_receipt = result
            self._window.plex_sync_controller.queue_automatic_plex_sync(
                (result.target_path,),
                apply_ids={result.target_path: result.operation_id},
                scan_required=result.source_path != result.target_path,
                pending_discovery=(
                    (result.target_path,) if result.source_path != result.target_path else ()
                ),
                # 0.8.37 (part LA): the folder a moved file left is scanned too.
                former_paths=_former_paths(((result.source_path, result.target_path),)),
            )
            if self._file_workflow_operation_id is not None:
                # 0.8.20: under the scope STARTED named (the source); a rename's new path is in
                # the message. Naming the target refused the event ("Workflow transition scope
                # does not match its operation") and it never reached Activity.
                moved_to = (
                    f"; written to {result.target_path}"
                    if path_changed(result.source_path, result.target_path)
                    else ""
                )
                backup = (
                    f"backup: {result.backup_path}. Undo is available."
                    if self._mutation_backup_retained
                    else "the old tags are kept. Undo is available."
                )
                self._record_apply_activity(
                    bulk=False,
                    event_type="COMPLETED",
                    message=(
                        f"Tag and path changes written and verified in {elapsed:.2f} seconds; "
                        f"{backup}{moved_to}"
                    ),
                    refresh_views=False,
                )
            # Publish the primary metadata result immediately. Exact-album artwork propagation
            # may continue in its own worker, but it must not hold the Review queue or next-track
            # continuation hostage for every sibling transaction. 0.8.36: only its row is read
            # again (the whole queue read held Review: 92 s and more at 200,000 rows).
            self._publish_apply_rows((result.source_path, result.target_path))
            page.review_action_status.setText(
                (
                    words.APPLY_RETAINED_STATUS(
                        elapsed=display_number(elapsed, decimals=1), path=str(result.backup_path)
                    )
                    if self._mutation_backup_retained
                    else words.APPLY_HISTORY_STATUS(elapsed=display_number(elapsed, decimals=1))
                )
                + done_note(self._last_apply_repairs)
            )
            page.review_action_status.setToolTip(
                "Approved changes were applied at the current path. Rename skipped because "
                f"this destination already exists and was left unchanged: {skipped_destinations[0]}"
                if skipped_destinations
                else "The approved metadata transaction completed and its backup was verified."
            )
            if path_holds:
                page.review_action_status.setText(
                    f"Tags applied. {path_holds[0][0].name} {path_holds[0][1]}."
                )
            self._window._pending_bundled_artwork_source = (
                result.target_path if self._window._pending_bundled_artwork is not None else None
            )
            if self._window._pending_bundled_artwork_source is not None:
                self._window.artwork_apply_controller.note_confirmed_cover(
                    result.target_path, result.operation_id
                )
            # 0.8.4 (part B): the completion message, with Undo while a backup is kept.
            self._window.shell.announce(
                "Wrote 1 track.",
                f"{result.target_path.name} · "
                + (
                    "rename skipped: the destination already exists"
                    if skipped_destinations
                    else "verified backup kept"
                    if self._mutation_backup_retained
                    else "old tags kept for Undo"
                )
                + self._along(result.operation_id)
                + self._immediate_history,
                view=self._window.shell.view_history("file"),
                undo=partial(self.preview_last_change, apply_id=result.operation_id),
                job=self.mutation_job.thread,
            )
        elif self._file_mutation_action == "undo":
            document = result if isinstance(result, dict) else {}
            self._window.report_media_server_refresh(document.get("media_server_refresh"))
            parent = document.get("parent_receipt") or {}
            if isinstance(parent.get("operation_id"), str):
                self.navidrome_moves.forget_undone(parent["operation_id"])
            latest = self._window._last_file_receipt
            if latest is not None and latest.operation_id == parent.get("operation_id"):
                self._window._last_file_receipt = None
            covers = {row["operation_id"] for row in document.get("saved_covers_undone") or ()}
            self._forget_undone_covers(covers)
            note = "".join(
                f" {document[key]}"
                for key in ("saved_covers_note", "navidrome_note")
                if document.get(key)
            )
            plex_note, compare = plex_undo.after_restore(
                self._window, plex_undo.restored_pairs(document)
            )
            note += plex_note
            if playlists := playlists_left_words([document]):
                note += f" {playlists}"
            page.review_action_status.setText(
                f"Tag/path change undone from verified backup{'.' if note else ''}{note}"
            )
            self._window.inventory_model.reload()
            changed_paths = tuple(
                Path(path)
                for path in (parent.get("source_path"), parent.get("target_path"))
                if isinstance(path, str)
            )
            if changed_paths:
                self._window.review_queue_controller.reload_review_queue(
                    changed_paths=changed_paths
                )
            self._window.shell.announce(
                "Restored 1 track.",
                (
                    "Its tags, path and cover came back from the verified backups."
                    if covers
                    else "Its tags and path came back from the verified backup."
                )
                + self._along(str(parent.get("operation_id") or ""))
                + note,
                view=compare or self._window.shell.view_history("file"),
                view_label=plex_undo.compare_label() if compare else "View",
                job=self.mutation_job.thread,
            )
        elif self._file_mutation_action == "bulk_apply" and isinstance(
            result, BulkMetadataMutationReceipt
        ):
            self._window.queue_media_server_refresh((result.operation_id,))
            self._queue_moves(result.operation_id)
            backup_note = " " + words.APPLY_BATCH_UNDO()
            self._window._last_bulk_file_receipt = result
            self._window.plex_sync_controller.queue_automatic_plex_sync(
                tuple(receipt.target_path for receipt in result.member_receipts),
                apply_ids={r.target_path: r.operation_id for r in result.member_receipts},
                scan_required=any(
                    receipt.source_path != receipt.target_path for receipt in result.member_receipts
                ),
                former_paths=_former_paths(
                    (receipt.source_path, receipt.target_path) for receipt in result.member_receipts
                ),
                pending_discovery=tuple(
                    receipt.target_path
                    for receipt in result.member_receipts
                    if receipt.source_path != receipt.target_path
                ),
            )
            if self._file_workflow_operation_id is not None:
                self._record_apply_activity(
                    bulk=True,
                    event_type="COMPLETED",
                    message=(
                        f"Bulk Apply completed and verified for "
                        f"{len(result.member_receipts)} files.{backup_note}"
                    ),
                    refresh_views=False,
                )
            self._publish_apply_rows(
                tuple(
                    path
                    for receipt in result.member_receipts
                    for path in (receipt.source_path, receipt.target_path)
                )
            )
            page.review_action_status.setText(
                words.APPLY_BATCH_STATUS(count=len(result.member_receipts)) + backup_note
            )
            page.review_action_status.setToolTip(
                "Approved changes were applied. Rename skipped for "
                f"{plural(len(skipped_destinations), 'occupied destination')}; "
                "existing files were left unchanged."
                if skipped_destinations
                else "Every approved metadata transaction completed and its backup was verified."
            )
            if path_holds:
                highlights = "\n".join(f"{path.name} {reason}." for path, reason in path_holds)
                page.review_action_status.setToolTip(highlights)
                page.review_action_status.setText(
                    f"Tags applied. {plural(len(path_holds), 'path change')} held for companions."
                )
            # The cover job reports completion or a partial result after the last file.
            # An earlier success toast can hide Review's decisions while it still writes.
            if not self._confirmed_bulk_covers:
                self._window.shell.announce(
                    f"Wrote {plural(len(result.member_receipts), 'track')}.",
                    (
                        f"{plural(len(skipped_destinations), 'rename')} skipped: the destination "
                        "already exists."
                        if skipped_destinations
                        else "One reviewed batch; every backup verified."
                    )
                    + self._along(*(item.operation_id for item in result.member_receipts))
                    + backup_note
                    + self._immediate_history,
                    view=self._window.shell.view_history("bulk"),
                    undo=(
                        partial(self._undo_bulk_receipt, result)
                        if self._window._last_bulk_file_receipt is not None
                        else None
                    ),
                    job=self.mutation_job.thread,
                )
        elif self._file_mutation_action == "bulk_undo" and isinstance(
            result, BulkMetadataUndoReceipt
        ):
            self._window.queue_media_server_refresh((result.operation_id,))
            self.navidrome_moves.forget_undone(result.parent_receipt.operation_id)
            latest_bulk = self._window._last_bulk_file_receipt
            if (
                latest_bulk is not None
                and latest_bulk.operation_id == result.parent_receipt.operation_id
            ):
                self._window._last_bulk_file_receipt = None
            playlists = playlists_left_words(
                [{PLAYLISTS_LEFT: [each.document() for each in result.playlists_left]}]
            )
            page.review_action_status.setText(
                f"Bulk Apply undone · {len(result.member_receipts)} backups restored"
                + (f". {playlists}" if playlists else "")
            )
            self._window.inventory_model.reload()
            self._window.review_queue_controller.reload_review_queue(
                changed_paths=tuple(
                    path
                    for receipt in result.member_receipts
                    for path in (
                        receipt.parent_receipt.source_path,
                        receipt.parent_receipt.target_path,
                    )
                )
            )
            plex_note, compare = plex_undo.after_restore(
                self._window,
                (
                    (item.parent_receipt.source_path, item.parent_receipt.target_path)
                    for item in result.member_receipts
                ),
            )
            self._window.shell.announce(
                f"Restored {plural(len(result.member_receipts), 'track')}.",
                "The batch came back from its verified backups."
                + self._along(
                    *(item.operation_id for item in result.parent_receipt.member_receipts)
                )
                + (f" {playlists}" if playlists else "")
                + plex_note,
                view=compare or self._window.shell.view_history("bulk"),
                view_label=plex_undo.compare_label() if compare else "View",
                job=self.mutation_job.thread,
            )
        elif self._file_mutation_action == "queued_apply" and isinstance(
            result, QueuedReviewApplyResult
        ):
            target_value = result.result.get("current_path", result.result.get("target_path"))
            source_value = result.result.get("source_path")
            if isinstance(target_value, str):
                target = Path(target_value)
                moved = (
                    isinstance(source_value, str)
                    and Path(source_value).absolute() != target.absolute()
                )
                operation = result.result.get("operation_id")
                self._window.plex_sync_controller.queue_automatic_plex_sync(
                    (target,),
                    apply_ids={target: operation} if isinstance(operation, str) else None,
                    scan_required=moved,
                    pending_discovery=(target,) if moved else (),
                    former_paths=(
                        _former_paths(((Path(source_value), Path(target_value)),))
                        if isinstance(source_value, str)
                        else ()
                    ),
                )
            self._window.inventory_model.reload()
            self._window.review_queue_controller.reload_review_queue(
                defer_selection_render=True,
                changed_paths=(
                    *(
                        Path(value)
                        for value in (source_value, target_value)
                        if isinstance(value, str)
                    ),
                    result.path,
                ),
            )
            retained = bool(result.result.get("backup_retained", True))
            page.review_action_status.setText(
                f"Queued Apply completed · {result.path.name} · "
                + ("backup retained" if retained else "old tags kept for Undo")
            )
            self._window.shell.announce(
                "Wrote 1 track.",
                f"{result.path.name} · "
                + ("verified backup kept" if retained else "old tags kept for Undo")
                + self._along(str(result.result.get("operation_id") or "")),
                view=self._window.shell.view_history("file"),
                job=self.mutation_job.thread,
            )
            self._window.report_media_server_refresh(result.result.get("media_server_refresh"))
        status = page.review_action_status
        line = self.navidrome_moves.with_waiting_count(status.text())
        if line != status.text():
            status.setText(line)
        self._pending_skipped_apply_destinations = ()
        self._pending_apply_path_holds = ()
        # 0.8.20: the journal tables and the recent jobs table read in the background in the
        # desktop application (they read on the GUI thread after every write).
        self._window.history_controller.reload_write_history()
        self._window.job_surface_controller.refresh_job_drawer()

    def _publish_apply_rows(self, paths: tuple[Path, ...], *, stopped: bool = False) -> None:
        queue = self._window.review_queue_controller
        follow = not stopped and self._confirmed_bulk_covers is None
        if not stopped and self._confirmed_bulk_covers is not None:
            self._window.artwork_apply_controller.note_confirmed_bulk_covers(
                paths, self._confirmed_bulk_covers
            )
        if self._file_mutation_keeps_review_selection:
            self._window.inventory_model.reload()
            queue.reload_review_queue(changed_paths=paths, follow_saved_covers=follow)
        else:
            queue.publish_completed_review_apply(paths, follow_saved_covers=follow)

    def _publish_stopped_bulk_apply(self, stopped: StoppedBatch) -> None:
        window = self._window
        window._last_bulk_file_receipt = None
        if not stopped.kept:
            return
        window.queue_media_server_refresh(tuple(receipt.operation_id for receipt in stopped.kept))
        moved = stopped.kept_moves
        window.plex_sync_controller.queue_automatic_plex_sync(
            tuple(receipt.target_path for receipt in stopped.kept),
            apply_ids={r.target_path: r.operation_id for r in stopped.kept},
            scan_required=bool(moved),
            former_paths=_former_paths(moved),
            pending_discovery=tuple(target for _source, target in moved),
            projections=pending_plex_projection(stopped),
        )
        changed = tuple(
            path
            for receipt in projected_kept_receipts(stopped)
            for path in (receipt.source_path, receipt.target_path)
        )
        if changed:
            self._publish_apply_rows(changed, stopped=True)
        window.history_controller.reload_write_history()

    @Slot(str)
    def _on_file_mutation_failed(self, message: str) -> None:
        self._window.review_queue_controller.clear_review_continuation()
        stopped, self._stopped_bulk_apply = self._stopped_bulk_apply, None
        if stopped is not None:
            self._publish_stopped_bulk_apply(stopped)
        if self._recheck_cancelled:
            # 0.8.63 (T1005): Cancel while the write's re-check waited for a count.
            self._recheck_cancelled = False
            self._finish_cancelled_recheck(message)
            return
        self._pending_skipped_apply_destinations = ()
        self._pending_apply_path_holds = ()
        self._window._pending_bundled_artwork = None
        self._window._pending_bundled_artwork_source = None
        # 0.8.62: a stopped Apply says which file, why and what to do (the message is the
        # batch's or the file's own plain sentence, application/apply_failure_text); Activity,
        # Recent jobs, this status line and the banner all show the same words.
        detail = safe_status_error(message, limit=1200)
        if self._file_mutation_action in {"undo", "bulk_undo"} and waiting_for_navidrome(detail):
            if "Undo the rest" in detail:
                self._window.tools_wiring.after_tool_write("review_apply")
            status = self._window.review_page.review_action_status
            status.setText(detail)
            status.setToolTip(detail)
            self._window._show_operation_warning("Undo waiting for Navidrome", detail)
            self._window.job_surface_controller.refresh_job_drawer()
            return
        if stopped is None:
            self.mutation_job.notify_failure(self._window)
        title = failure_title(self._file_mutation_action)
        self._window.review_page.review_action_status.setText(
            f"{title} · the reason is in Activity" if title else words.WRITE_STOPPED()
        )
        shown = display_status(detail)
        self._window.review_page.review_action_status.setToolTip(shown)
        if self._file_workflow_operation_id is not None:
            self._record_apply_activity(
                bulk=self._file_mutation_action == "bulk_apply",
                event_type="FAILED",
                message=detail,
            )
        paths, self._failed_apply_paths = self._failed_apply_paths, ()
        if title and is_plain_failure(detail):
            # 0.8.62: Show in Review selects exactly the files the failure names, so the copy
            # it means is the one withdrawn (two files can share a title).
            actions = (
                (
                    BannerAction(
                        "Show in Review",
                        lambda: self._window.library_page.show_paths_in_review(paths),
                        name="applyFailureShowInReview",
                        tooltip=(
                            "Open Review with "
                            + ("this file" if len(paths) == 1 else f"these {len(paths)} files")
                            + " selected: approve again, or withdraw the approval."
                        ),
                    ),
                )
                if paths
                else ()
            )
            # T0998: a failure whatever the title's words ("stopped" says nothing "failed"), and
            # the action published with it, so Home's row carries Show in Review at once.
            self._window._show_operation_failure(title, shown, actions=actions)
        else:
            self._window._show_operation_failure(
                title or words.WRITE_STOPPED(), f"{shown}\n\n{words.WRITE_STOPPED_CHECK()}"
            )
        self._window.job_surface_controller.refresh_job_drawer()

    def _finish_cancelled_recheck(self, message: str) -> None:
        """0.8.63 (T1005): the write was cancelled while its re-check waited for a count:
        nothing was written and the approval stays (no failure banner)."""

        self._pending_skipped_apply_destinations = ()
        self._pending_apply_path_holds = ()
        self._window._pending_bundled_artwork = None
        self._window._pending_bundled_artwork_source = None
        self._failed_apply_paths = ()
        bulk = self._file_mutation_action == "bulk_apply"
        label = "Bulk Apply" if bulk else "Apply"
        status = self._window.review_page.review_action_status
        status.setText(f"{label} cancelled before writing · source unchanged; the approval stays")
        status.setToolTip(safe_status_error(message))
        if self._file_workflow_operation_id is not None:
            self._record_apply_activity(
                bulk=bulk,
                event_type="CANCELLED",
                message=f"{label} was cancelled while the recovery folder was counted; "
                "nothing was written.",
            )
        self._window.job_surface_controller.refresh_job_drawer()

    @Slot()
    def _on_file_mutation_thread_finished(self) -> None:
        undo, self._undo_after_apply = self._undo_after_apply, None
        self._undo_preflight = None
        close_after_transaction = self._window._close_after_scan
        continue_artwork = bool(
            self._file_mutation_action == "apply"
            and self._window._pending_bundled_artwork is not None
            and self._window._pending_bundled_artwork_source is not None
        )
        job = self.mutation_job
        thread_lifetime.release_worker(job.thread, job.worker)
        job.thread = None
        job.worker = None
        if job.cancellation is not None:
            job.cancellation = None
            job.controls = self._ordinary_controls
            self._window.review_page.review_progress.finish(keep_paused=False)
            self.offer_run()
        if self._file_mutation_action in {"apply", "bulk_apply", "queued_apply"}:
            self._window.plex_sync_controller.history_capture_fence.finish_capture()
        self._file_mutation_action = None
        self._file_mutation_keeps_review_selection = False
        self._confirmed_bulk_covers = None
        self._window._close_after_scan = False
        self._progress_finish()
        if close_after_transaction:
            self._window.close()
            return
        kept, self._kept_backups = self._kept_backups, []
        if kept:
            self._window._show_operation_warning(
                "Backups were kept", "\n\n".join(shown_notices(kept))
            )
        planned, self._apply_frame_repairs_planned = self._apply_frame_repairs_planned, False
        if planned or any(repair.kind == "final_frames" for repair in self._last_apply_repairs):
            # 0.8.64: an Apply that repaired a final frame first, or put that repair back when
            # its write failed: a cleanup that waits shows in Needs you.
            check_repair_cleanups(self._window)
        self._window.review_selection_controller.update_file_write_actions()
        if undo and not self._window._safe_mode:
            self.preview_last_change(apply_id=undo)
        if continue_artwork:
            QTimer.singleShot(0, self._window.artwork_apply_controller.start_bundled_artwork_apply)
        elif self._queued_review_applies:
            QTimer.singleShot(0, self.start_next_queued_review_apply)
        else:
            QTimer.singleShot(
                0, self._window.plex_sync_controller.start_pending_automatic_plex_sync
            )

    def start_assistant_apply(self, preview: ApplyPreview) -> bool:
        # The model supplies neither execution arguments nor an approval. Start only from
        # the window's immutable preview and insist on the write dialog for each request.
        page = self._window.review_page
        if self._window._safe_mode:
            page.review_action_status.setText(words.SAFE_MODE())
            return False
        window = self._window
        if self._refused("Not applied", "apply", ask=True):
            return False
        if window._has_active_job(ignore_automatic_plex=True):
            ignore_plex = window.plex_sync_controller.automatic_followup_running
            job = next(
                (
                    item.label
                    for item in window.shell.running_jobs()
                    if item.key in window._CONFLICTING_JOBS
                    and not (item.key == "plex_sync" and ignore_plex)
                ),
                "the active job",
            )
            page.review_action_status.setText(waits_for(job))
            return False
        title = "Apply approved tags"
        if not confirm_write(
            self._window,
            WriteConfirmationSpec(
                title=title,
                summary="Write the approved Review values for one track.",
                scope=str(preview.path),
                rows=tuple(ChangeRow("", label, None, value) for label, value in preview.changes),
                problems=(preview.media_server_warning,) if preview.media_server_warning else (),
                unchanged=("file name", "folder", "audio", "embedded cover"),
                steps=apply_steps(
                    preview.backup_path.parent.parent, retain_backup=True, batch=False
                ),
                reversibility="Undo restores the verified full-file backup.",
                confirm_label=title,
            ),
        ):
            return False
        if self._window._safe_mode or self._refused("Not applied", "apply", ask=True):
            return False
        service = self._window._automation_service_for_window()

        def apply() -> QueuedReviewApplyResult:
            result = service.execute_review_apply(
                preview.path,
                preview.candidate_id,
                confirmation_id=preview.confirmation_id,
                lock_filename=True,
                path_update_mode="keep_current",
                synchronize_plex=False,
                retain_backup=True,
            )
            return QueuedReviewApplyResult(preview.path, result)

        self._start_file_mutation(
            apply,
            action="queued_apply",
            status=f"Applying approved tags for {preview.path.name}",
            protected_paths=(preview.path,),
        )
        return self.mutation_job.active()

    def has_queued_review_actions(self) -> bool:
        return bool(self._queued_review_actions)

    def _review_action_busy(self, paths: tuple[Path, ...], action: _ReviewAction) -> bool:
        window = self._window
        return (
            self.busy()
            or self._presenting_apply_preflight
            or self._paused_preflight is not None
            or self.repair_job.active()
            or window._queued_approve_and_apply_after_artwork_discovery is not None
            or window._queued_file_apply_after_artwork_discovery is not None
            or window._queued_bulk_apply_after_artwork_discovery
            or window.job_thread("review_approval") is not None
            or window._has_active_job(
                ignore_identification=True,
                ignore_library_processing=True,
                ignore_cover_discovery=(
                    action == "approve_and_apply" and window._cover_art_cancellation is not None
                ),
                ignore_automatic_plex=True,
            )
            or window._background_processing_conflicts(paths)
        )

    def _review_action_choices(
        self, targets: tuple[ReviewDecisionTarget, ...], action: _ReviewAction
    ) -> tuple[object, ...] | None:
        """Remember the proposals and the shown choices without issuing write authority."""
        window = self._window
        rows = window.review_queue_controller.review_items_at(
            tuple(target.path for target in targets)
        )
        allowed = {ReviewState.APPROVED.value}
        if action == "approve_and_apply":
            allowed.add(ReviewState.REQUIRED.value)
        selected = []
        for target in targets:
            item = rows.get(target.path)
            if item is None or item.decision_state not in allowed:
                return None
            selected.append(item)
        if len(selected) != 1:
            return tuple(selected)
        selection = window.review_selection
        candidate = next(
            (
                candidate
                for candidate in selection.candidates
                if candidate.id == targets[0].candidate_id
            ),
            None,
        )
        if candidate is None:
            return None
        fields = window.review_fields_controller
        values = fields.effective_review_values(selected[0], candidate)
        return (
            selected[0],
            candidate,
            values,
            fields.effective_supplemental_values(selected[0], candidate),
            fields.effective_positions(selected[0], candidate, values[2]),
            window.review_approvals_controller._server_approval_options(candidate),
            selection.artwork_candidate,
            selection.artwork_payload,
            selection.artwork_provenance,
        )

    def queue_review_action(
        self, targets: tuple[ReviewDecisionTarget, ...], action: _ReviewAction
    ) -> bool:
        """Defer the action beside a busy job, keeping the normal approval and Apply paths."""
        if action == "apply" and len(targets) != 1:
            return False
        paths = tuple(target.path for target in targets)
        if not (
            self._review_action_busy(paths, action)
            or self._queued_review_actions
            or (action == "approve_and_apply" and self._approval_cover_search_active())
        ):
            return False
        if any(
            entry.targets == targets and entry.action == action
            for entry in self._queued_review_actions
        ):
            self._show_review_action_queue()
            return True
        choices = self._review_action_choices(targets, action)
        if choices is None:
            return False
        if (
            action == "approve_and_apply"
            and not self._window.writer_lease_controller.tool_server_connected()
            and (
                self._window.review_fields_controller.nothing_is_proposed(
                    cast(ReviewQueueItem, choices[0]), cast(CandidateRecord, choices[1])
                )
                if len(targets) == 1
                else self._window.review_approvals_controller._all_as_is(targets)
            )
        ):
            # The ordinary as-is decision has no write to queue.
            return False
        queued = _QueuedReviewAction(targets, action, choices)
        if action == "apply":
            item, candidate = cast(ReviewQueueItem, choices[0]), cast(CandidateRecord, choices[1])
            queued.preview_approved_apply = self._capture_approved_file_apply(
                item, candidate, preview_entry=queued
            )
            if queued.preview_approved_apply is None:
                return True  # The capture already gave the reason.
        self._queued_review_actions.append(queued)
        if action == "apply":
            self._pump_queued_previews()
        if (
            action == "approve_and_apply"
            and self._window.writer_lease_controller.tool_server_connected()
        ):
            approvals = self._window.review_approvals_controller
            if reason := approvals.combined_approval_server_blocker(len(targets), for_queue=True):
                self._remove_queued_apply(queued, reason)
                return True
            try:
                queued.server_choices = approvals._combined_approval_choices(targets)
            except ValueError as error:
                self._remove_queued_apply(queued, str(error))
                return True
            queued.server_approved = not any(
                choice.needs_approval for choice in queued.server_choices
            )
            self._pump_queued_previews()
        elif action == "approve_and_apply":
            if len(targets) == 1:
                page = self._window.review_page
                queued.candidate = cast(CandidateRecord, choices[1])
                queued.locks = (
                    page.lock_title_field_checkbox.isChecked(),
                    page.lock_artist_field_checkbox.isChecked(),
                    page.lock_album_field_checkbox.isChecked(),
                    page.lock_filename_field_checkbox.isChecked(),
                )
                queued.artwork = self._bundled_artwork_intent(targets[0].candidate_id)
                if queued.artwork == (None, False):
                    queued.load_artwork = self._queued_artwork_loader(targets[0].candidate_id)
            if not self._window.review_approvals_controller.approve_selected_candidates(
                refresh_models=False,
                queued_failed=lambda: self._discard_queued_apply(queued),
                queued_recorded=lambda saved, not_approved, as_is: self._queued_approval_saved(
                    queued, saved, not_approved, as_is
                ),
            ):
                self._queued_review_actions.remove(queued)
                return True
        if self._queued_review_actions:
            self._show_review_action_queue()
            self._review_action_timer.start()
        return True

    def _queued_artwork_loader(
        self, candidate_id: str
    ) -> Callable[[], BundledArtworkIntent] | None:
        window = self._window
        settings = window._user_settings
        candidate = window.review_selection.artwork_candidate
        discovery = window._artwork_discovery
        if (
            candidate is None
            or window.review_selection.candidate_id != candidate_id
            or window.review_page.keep_current_artwork_checkbox.isChecked()
            or not settings.embed_artwork
            or not settings.backup_directory
        ):
            return None
        backup = Path(settings.backup_directory)
        factory = window.artwork_lookup_controller._artwork_service_for(settings)

        def load() -> BundledArtworkIntent:
            if discovery is None or candidate not in discovery.candidates:
                raise MetadataMutationError(
                    "The queued cover is unavailable. Choose the cover again."
                )
            service = factory()
            if isinstance(service, ArtworkDiscoveryService):
                result = service.fetch_full_resolution(
                    discovery, candidate, is_cancelled=self._preflight_stopped
                )
            else:
                result = service.fetch_full_resolution(discovery, candidate)
            if result.final_url is None:
                raise MetadataMutationError(
                    "The queued cover could not be verified. Choose it again."
                )
            image = candidate.image
            return BundledArtworkIntent(
                candidate_id,
                result,
                ArtworkProvenance(
                    provider_key=image.provider_key,
                    provider_name=image.provider_name,
                    candidate_id=str(image.image_id),
                    context_id=discovery.identity,
                    release_id=discovery.release.release_id
                    if discovery.release
                    else discovery.identity,
                    selection_reason="manual",
                    expected_url=image.image_url,
                    final_url=result.final_url,
                    payload_sha256=hashlib.sha256(result.data).hexdigest(),
                    provider_url=image.provider_url,
                ),
                backup,
                keep_artist_list_version=keeps_id3v24(settings),
            )

        return load

    def _approval_cover_search_active(self) -> bool:
        window = self._window
        return (
            window._cover_art_thread is not None
            and window._cover_art_operation == "discovery"
            and window._cover_art_cancellation is not None
        )

    def _queued_approval_saved(
        self,
        entry: _QueuedReviewAction,
        saved: tuple[QueuedReviewApproval, ...],
        not_approved: tuple[tuple[Path, str], ...],
        as_is: tuple[Path, ...],
    ) -> None:
        entry.approvals = saved
        if as_is:
            unchanged = set(as_is)
            entry.targets = tuple(item for item in entry.targets if item.path not in unchanged)
        if not_approved:
            # 0.9.10: the approved tracks go on; the others stay in Review.
            skipped = {path for path, _why in not_approved}
            entry.not_approved = not_approved
            entry.targets = tuple(item for item in entry.targets if item.path not in skipped)
            if not entry.targets:
                self._remove_queued_apply(entry, " ".join(not_approved_lines(not_approved)))
                return
        if self._queued_review_actions:
            self.queued_review_action_status = ""
            self._show_review_action_queue()
        self._pump_queued_previews()

    def _pump_queued_previews(self) -> None:
        if self._closing_review_actions or self._queued_preview_entry is not None:
            return
        server_entry = next(
            (
                pending
                for pending in self._queued_review_actions
                if pending.server_choices and pending.server_confirmation is None
            ),
            None,
        )
        if server_entry is not None:
            self._stage_server_queue_preview(server_entry)
            return
        entry = next(
            (
                pending
                for pending in self._queued_review_actions
                if (pending.approvals or pending.preview_approved_apply is not None)
                and pending.prepare is None
            ),
            None,
        )
        if entry is None:
            return
        if entry.preview_approved_apply is not None:
            entry.preview_approved_apply()
            return
        paths = tuple(target.path for target in entry.targets)
        if len(entry.approvals) != len(paths):
            self._remove_queued_apply(
                entry, "Queued Apply stopped because some approvals could not be saved."
            )
            return
        artwork = entry.artwork
        enabled = self._window._user_settings.embed_artwork
        if len(paths) == 1:
            has_cover = artwork[0] is not None or entry.load_artwork is not None
            self._prepare_review_file_apply(
                paths[0],
                entry.candidate or entry.targets[0].candidate_id,
                locks=entry.locks,
                artwork=artwork if enabled else (None, has_cover or artwork[1]),
                queued=entry.approvals[0],
                load_artwork=entry.load_artwork if enabled else None,
                preview_entry=entry,
                not_approved=entry.not_approved,
            )
        else:
            self.start_bulk_apply(
                paths,
                scope="selected",
                queued_approvals=entry.approvals,
                preview_entry=entry,
                not_approved=entry.not_approved,
            )

    def _stage_server_queue_preview(self, entry: _QueuedReviewAction) -> None:
        if self._queued_server_preview is None:
            from beatneat.ui.server_review_apply import ServerReviewApply

            self._queued_server_preview = ServerReviewApply(self._window)
        self._queued_preview_entry = entry
        choices = entry.server_choices

        def saved() -> None:
            entry.server_approved = True
            if self._window._close_after_scan:
                QTimer.singleShot(0, self._window.close)

        def finish(preview: ServerApplyPreview) -> None:
            if self._closing_review_actions:
                return
            entry.server_confirmation = preview
            self._queued_preview_entry = None
            self._review_action_timer.start(0)
            self._pump_queued_previews()

        def refused(message: str) -> None:
            self._queued_preview_entry = None
            if not self._closing_review_actions:
                self._remove_queued_apply(entry, message)
                if self._window._close_after_scan:
                    QTimer.singleShot(0, self._window.close)
                else:
                    self._pump_queued_previews()

        self._queued_server_preview.start(
            tuple((target.path, target.candidate_id) for target in entry.targets),
            approvals=choices if any(choice.needs_approval for choice in choices) else None,
            still_reviewed=lambda: not self._closing_review_actions,
            when_confirmed=finish,
            when_recorded=saved,
            when_refused=refused,
        )

    def _stage_queued_preview(
        self,
        entry: _QueuedReviewAction,
        prepare: Callable[[], FileApplyPreflight | BulkApplyPreflight | PreparedRun],
        reservation: ApplyReservation | None,
    ) -> None:
        entry.prepare = prepare
        entry.reservation = reservation
        self._queued_preview_entry = entry

        def read(
            _progress: Callable[[int, int, str], None],
        ) -> FileApplyPreflight | BulkApplyPreflight | PreparedRun:
            self._queued_preview_context.token = entry.preview_token
            try:
                return prepare()
            finally:
                if reservation is not None:
                    reservation.give_back()
                self._queued_preview_context.token = None

        self._queued_preview_runner.start("preview", read)

    def _queued_preview_can_continue(self, entry: _QueuedReviewAction) -> bool:
        return not self._closing_review_actions and entry in self._queued_review_actions

    def _on_queued_preview(self, _phase: str, result: object) -> None:
        entry = self._queued_preview_entry
        if entry is None or not self._queued_preview_can_continue(entry):
            return
        try:
            if isinstance(result, PreparedRun):
                again: list[frozenset[str]] = []
                accepted = confirm_write(self._window, result.prompt, on_preview_again=again.append)
                if not self._queued_preview_can_continue(entry):
                    return
                if again or (accepted and result.insufficient_space):
                    entry.use_history = True
                    entry.prepare = None  # The pump below prepares a fresh question.
                elif accepted:
                    entry.confirmed = result
                    self._review_action_timer.start(0)
                else:
                    self._remove_queued_apply(
                        entry, "Queued Apply cancelled. The approval stays in Approved."
                    )
                return
            if not isinstance(result, (FileApplyPreflight, BulkApplyPreflight)):
                self._remove_queued_apply(entry, "The queued Apply preview was unavailable.")
                return
            if not result.recovery_capacity.allowed:
                self._remove_queued_apply(entry, result.recovery_capacity.message)
                return
            if isinstance(result, FileApplyPreflight) and result.write_refusal is not None:
                self._remove_queued_apply(entry, result.write_refusal.message)
                return
            result = self._choose_moves(result, queued=True)
            if result is None or not self._queued_preview_can_continue(entry):
                self._remove_queued_apply(
                    entry, "Queued Apply cancelled. The approval stays in Approved."
                )
                return
            retain_backup = self._retain_apply_backup(result)
            confirmed = (
                self._confirm_file_apply(result, retain_backup=retain_backup, queued=True)
                if isinstance(result, FileApplyPreflight)
                else self._confirm_bulk_apply(result, retain_backup=retain_backup, queued=True)
            )
            if not self._queued_preview_can_continue(entry):
                return
            if confirmed:
                if (
                    isinstance(result, FileApplyPreflight)
                    and (bundle := self._apply_artwork_bundle(result)) is not None
                ):
                    # The cover row above names just this song, even when the
                    # album has other candidates for a separate cover write.
                    result = replace(result, confirmed_artwork_sources=(bundle.source_path,))
                    settings = self._window._user_settings
                    entry.cover_settings = (settings.embed_artwork, settings.artwork_max_dimension)
                if not self._queued_preview_can_continue(entry):
                    return
                entry.confirmed = replace(
                    result,
                    confirmed_backup_retained=retain_backup,
                    navidrome_unread=self._unread_choice,
                )
                self._review_action_timer.start(0)
            else:
                self._remove_queued_apply(
                    entry, "Queued Apply cancelled. The approval stays in Approved."
                )
        finally:
            self._queued_preview_entry = None
            self._pump_queued_previews()

    def _on_queued_preview_failed(self, _phase: str, message: str) -> None:
        entry, self._queued_preview_entry = self._queued_preview_entry, None
        if entry is not None and not self._closing_review_actions:
            self._remove_queued_apply(entry, safe_status_error(message))
            self._pump_queued_previews()

    def _remove_queued_apply(self, entry: _QueuedReviewAction, message: str) -> None:
        self._discard_queued_apply(entry)
        self._mark_queued_apply_refusal(tuple(target.path for target in entry.targets), message)

    def _discard_queued_apply(self, entry: _QueuedReviewAction) -> None:
        if entry in self._queued_review_actions:
            self._queued_review_actions.remove(entry)
        else:
            return
        self.queued_review_action_status = ""
        self._window.shell.follow_window()
        if self._queued_review_actions:
            self._review_action_timer.start()

    def owns_queued_artwork_handoff(self, targets: tuple[ReviewDecisionTarget, ...]) -> bool:
        return bool(
            self._queued_review_actions
            and self._queued_review_actions[0].action == "approve_and_apply"
            and self._queued_review_actions[0].targets == targets
        )

    def resume_queued_artwork_handoff(self) -> None:
        self._review_action_timer.start(0)

    def queued_approved_count(self) -> int:
        return sum(
            bool(entry.approvals or entry.server_approved) for entry in self._queued_review_actions
        )

    def recording_queued_server_approval(self) -> bool:
        return (
            self._queued_server_preview is not None
            and self._queued_server_preview.recording_approval()
        )

    def stop_queued_applies_for_close(self) -> int:
        self._closing_review_actions = True
        self._review_action_timer.stop()
        if self._queued_preview_entry is not None:
            self._queued_preview_entry.preview_token.request_cancel()
        return self.queued_approved_count()

    def _require_queued_approvals(self, approvals: tuple[QueuedReviewApproval, ...]) -> None:
        with self._window._session_factory() as session:
            decisions = IdentificationReviewRepository(session)
            inventory = InventoryRepository(session)
            for approval in approvals:
                target = approval.target
                decision = decisions.get_approved_decision(target.path, target.candidate_id)
                row = inventory.get_by_path(target.path)
                if (
                    decision is None
                    or decision.id != approval.decision_id
                    or row is None
                    or approval.sha256_hex is None
                    or (row.size_bytes, row.modified_time_ns)
                    != (approval.size_bytes, approval.modified_time_ns)
                ):
                    raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)

    def _mark_queued_apply_refusal(self, paths: tuple[Path, ...], text: str) -> None:
        status = self._window.review_page.review_action_status
        shown = display_status(text)
        status.setText(shown)
        status.setToolTip(shown)
        self._window.review_queue_controller.replace_loaded_rows(
            paths, lambda row: replace(row, reason=f"{text} {row.reason}")
        )

    def _start_recorded_queued_apply(self, queued: _QueuedReviewAction) -> None:
        paths = tuple(target.path for target in queued.targets)
        if queued.server_confirmation is not None:
            self._server_changes().start_confirmed(
                queued.server_confirmation,
                tuple((target.path, target.candidate_id) for target in queued.targets),
                lambda message: self._mark_queued_apply_refusal(paths, message),
            )
            return
        if queued.action == "approve_and_apply" and len(queued.approvals) != len(paths):
            self._mark_queued_apply_refusal(
                paths, "Queued Apply did not start because its approval could not be recorded."
            )
            return
        approvals = self._window.review_approvals_controller
        if queued.candidate is not None and approvals.selected_review_targets() == queued.targets:
            options = approvals._server_approval_options(queued.candidate)
            if options != queued.choices[5]:
                self._mark_queued_apply_refusal(paths, _QUEUED_REVIEW_CHANGED)
                return
        # A queued Apply starts later, not at a click: it only says why (0.9.7).
        if self._refused("Not applied", "apply", ask=False):
            return
        prepare, confirmed = queued.prepare, queued.confirmed
        if prepare is None or confirmed is None:
            return
        settings = self._window._user_settings
        if queued.cover_settings is not None and queued.cover_settings != (
            settings.embed_artwork,
            settings.artwork_max_dimension,
        ):
            self._mark_queued_apply_refusal(paths, _QUEUED_REVIEW_CHANGED)
            return

        def revalidate() -> FileApplyPreflight | BulkApplyPreflight | PreparedRun:
            fresh = prepare()
            if isinstance(confirmed, PreparedRun):
                # Do not begin even part one if a later part changed while waiting.
                if (
                    not isinstance(fresh, PreparedRun)
                    or fresh.insufficient_space
                    or fresh.arguments != confirmed.arguments
                    or fresh.prompt != confirmed.prompt
                ):
                    raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
                return replace(fresh, confirmed_while_queued=True)
            if isinstance(fresh, PreparedRun):
                raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            if confirmed.navidrome_write_now and confirmed.unread_moves != fresh.unread_moves:
                raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            if not fresh.recovery_capacity.allowed:
                raise MetadataMutationError(fresh.recovery_capacity.message)
            if (
                fresh.recovery_capacity.low_disk_warning
                and not confirmed.recovery_capacity.low_disk_warning
            ):
                raise MetadataMutationError(
                    "The recovery disk now has less free space. Preview Apply again."
                )
            if isinstance(fresh, FileApplyPreflight):
                if (
                    not isinstance(confirmed, FileApplyPreflight)
                    or fresh.manifest.manifest_id != confirmed.manifest.manifest_id
                    or fresh.artwork_intent != confirmed.artwork_intent
                    or fresh.artwork_cohort != confirmed.artwork_cohort
                    or tuple(
                        source
                        for source in fresh.artwork_siblings
                        if source.path in (confirmed.confirmed_artwork_sources or ())
                    )
                    != tuple(
                        source
                        for source in confirmed.artwork_siblings
                        if source.path in (confirmed.confirmed_artwork_sources or ())
                    )
                    or fresh.write_refusal is not None
                    or fresh.moves_after != confirmed.moves_after
                ):
                    raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            elif (
                not isinstance(confirmed, BulkApplyPreflight)
                or fresh.plan.plan_id != confirmed.plan.plan_id
                or fresh.left_out != confirmed.left_out
                or fresh.saved_covers != confirmed.saved_covers
                or moves_waiting(fresh.plan.members) != moves_waiting(confirmed.plan.members)
            ):
                raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            if (
                fresh.repairs != confirmed.repairs
                or fresh.playlist_problems != confirmed.playlist_problems
            ):
                raise MetadataMutationError(_QUEUED_REVIEW_CHANGED)
            if isinstance(fresh, FileApplyPreflight) and isinstance(confirmed, FileApplyPreflight):
                return replace(
                    fresh,
                    confirmed_backup_retained=confirmed.confirmed_backup_retained,
                    navidrome_write_now=confirmed.navidrome_write_now,
                    confirmed_artwork_sources=confirmed.confirmed_artwork_sources,
                    navidrome_unread=confirmed.navidrome_unread,
                )
            return replace(
                fresh,
                confirmed_backup_retained=confirmed.confirmed_backup_retained,
                navidrome_write_now=confirmed.navidrome_write_now,
                navidrome_unread=confirmed.navidrome_unread,
            )

        self._window.review_queue_controller.clear_review_continuation()
        self._begin_apply_workflow(paths)
        self._start_file_preflight(
            revalidate,
            action="apply" if len(paths) == 1 else "bulk_apply",
            status="Checking the confirmed queued Apply…",
            protected_paths=paths,
            reservation=queued.reservation,
        )

    def _show_review_action_queue(self) -> None:
        window = self._window
        queued = self._queued_review_actions[0]
        paths = tuple(target.path for target in queued.targets)
        if (
            not queued.approvals
            and queued.action == "approve_and_apply"
            and window.review_approvals_controller.busy()
        ):
            when = "the approval is recorded"
        elif window._background_processing_conflicts(paths):
            when = (
                "the selected track has finished processing"
                if len(paths) == 1
                else ("the selected tracks have finished processing")
            )
        elif self._presenting_apply_preflight or self._paused_preflight is not None:
            when = "the previous Apply's checks finish"
        elif queued is self._queued_preview_entry and not self._review_action_busy(
            paths, queued.action
        ):
            when = "you confirm the exact preview"
        elif window._pending_bundled_artwork_source is not None:
            when = "the previous Apply's cover is written"
        elif (
            window._queued_approve_and_apply_after_artwork_discovery is not None
            or window._queued_file_apply_after_artwork_discovery is not None
            or window._queued_bulk_apply_after_artwork_discovery
        ):
            when = "the artwork search stops"
        else:
            blocker = next(
                (
                    job.label
                    for job in window.shell.running_jobs()
                    if job.key
                    in {
                        *window._CONFLICTING_JOBS,
                        "review_approval",
                        "server_review_apply",
                    }
                    and job.key not in {"identification", "library_processing"}
                    and not (
                        job.key == "plex_sync"
                        and window.plex_sync_controller.automatic_followup_running
                    )
                    and not (
                        job.key == "cover_art"
                        and queued.action == "approve_and_apply"
                        and window._cover_art_operation == "discovery"
                        and window._cover_art_cancellation is not None
                    )
                ),
                "the active task",
            )
            when = f"{blocker} finishes"
        status = f"Apply queued · starts when {when} ({len(self._queued_review_actions)} waiting)"
        if status != self.queued_review_action_status:
            self.queued_review_action_status = status
            window.review_page.review_action_status.setText(status)
            window.shell.follow_window()

    def _start_queued_review_action(self) -> None:
        if self._closing_review_actions or not self._queued_review_actions:
            return
        window = self._window
        queued = self._queued_review_actions[0]
        paths = tuple(target.path for target in queued.targets)
        if self._review_action_busy(paths, queued.action):
            self._show_review_action_queue()
            self._review_action_timer.start()
            return
        queue = window.review_queue_controller
        if queue.review_refresh_holds():
            self._review_action_timer.start()
            return
        if queued.action == "approve_and_apply":
            if (queued.approvals and queued.confirmed is None) or (
                queued.server_choices and queued.server_confirmation is None
            ):
                self._pump_queued_previews()
                self._show_review_action_queue()
                self._review_action_timer.start()
                return
            if self._approval_cover_search_active() and (
                window.artwork_lookup_controller.discovery_belongs_to(queued.targets)
            ):
                window._queued_approve_and_apply_after_artwork_discovery = queued.targets
                window._cover_art_cancel_reason = "apply"
                cancellation = window._cover_art_cancellation
                if cancellation is not None:
                    cancellation.request_cancel()
                self._show_review_action_queue()
                self._review_action_timer.start()
                return
            self._take_queued_review_action()
            self._start_recorded_queued_apply(queued)
            return
        if queued.confirmed is None:
            self._pump_queued_previews()
            self._show_review_action_queue()
            self._review_action_timer.start()
            return
        approvals = window.review_approvals_controller
        current_targets = approvals.selected_review_targets()
        selected_paths = {target.path for target in current_targets}
        if (
            selected_paths.intersection(paths)
            and window.review_selection_controller.selection_pending
        ):
            self._review_action_timer.start()
            return
        self._take_queued_review_action()
        if (
            (row := queue.review_items_at(paths).get(paths[0])) is None
            or row != queued.choices[0]
            or (
                selected_paths.intersection(paths)
                and (
                    current_targets != queued.targets
                    or self._review_action_choices(queued.targets, queued.action) != queued.choices
                )
            )
        ):
            self._mark_queued_apply_refusal(paths, _QUEUED_REVIEW_CHANGED)
            return
        if window._safe_mode:
            self._mark_queued_apply_refusal(paths, words.SAFE_MODE())
        else:
            self._start_recorded_queued_apply(queued)

    def _take_queued_review_action(self) -> None:
        self._queued_review_actions.popleft()
        self.queued_review_action_status = ""
        if self._queued_review_actions:
            self._review_action_timer.start()
        self._window.shell.follow_window()

    def start_next_queued_review_apply(self) -> None:
        """Run the next disjoint approved file without changing the user's visible selection."""

        if (
            self._closing_review_actions  # 0.9.10: the window closed; the file stays approved
            or not self._queued_review_applies
            or self._window._pending_bundled_artwork_source is not None
            or self._window._has_active_job(ignore_identification=True, ignore_automatic_plex=True)
        ):
            return
        queued = self._queued_review_applies.pop(0)
        target = queued.target
        service = self._window._automation_service_for_window()

        def apply() -> QueuedReviewApplyResult:
            preview = service.preview_review_apply(
                target.path, target.candidate_id, include_classical_tags=False
            )
            planned = preview.get("repairs")
            if isinstance(planned, dict) and planned.get("steps"):
                # 0.8.61: a repair is never confirmed by a queued Apply; it waits for its own.
                raise MetadataMutationError(
                    f"{target.path.name} needs a repair before its tags are written: select it "
                    "and choose Apply to confirm the repair."
                )
            confirmation_id = cast(str, preview["confirmation_id"])
            result = service.execute_review_apply(
                target.path,
                target.candidate_id,
                confirmation_id=confirmation_id,
                source_removal_confirmation_id=(
                    confirmation_id if bool(preview["requires_source_removal"]) else None
                ),
                synchronize_plex=False,
                include_classical_tags=False,
            )
            return QueuedReviewApplyResult(
                path=target.path,
                result=result,
            )

        self._start_file_mutation(
            apply,
            action="queued_apply",
            status=(
                f"Applying queued file · {target.path.name} · "
                f"{len(self._queued_review_applies)} remaining"
            ),
            protected_paths=(target.path,),
        )


_QUEUED_REVIEW_CHANGED = (
    "Review changed while Apply was queued. Check the current proposal before applying."
)

type _ReviewAction = Literal["apply", "approve_and_apply"]


@dataclass(slots=True)
class _QueuedReviewAction:
    targets: tuple[ReviewDecisionTarget, ...]
    action: _ReviewAction
    choices: tuple[object, ...]
    approvals: tuple[QueuedReviewApproval, ...] = ()
    candidate: CandidateRecord | None = None
    locks: tuple[bool, bool, bool, bool] = (False, False, False, False)
    artwork: tuple[BundledArtworkIntent | None, bool] = (None, False)
    load_artwork: Callable[[], BundledArtworkIntent] | None = None
    prepare: Callable[[], FileApplyPreflight | BulkApplyPreflight | PreparedRun] | None = None
    confirmed: FileApplyPreflight | BulkApplyPreflight | PreparedRun | None = None
    use_history: bool = False
    reservation: ApplyReservation | None = None
    preview_token: ScanCancellationToken = field(default_factory=ScanCancellationToken)
    cover_settings: tuple[bool, int] | None = None
    server_choices: tuple[ApprovalBatchTrack, ...] = ()
    server_confirmation: ServerApplyPreview | None = None
    server_approved: bool = False
    preview_approved_apply: Callable[[], None] | None = None
    not_approved: tuple[tuple[Path, str], ...] = ()


@dataclass(frozen=True, slots=True)
class _PreflightRequest:
    """0.8.61: the checks of one Apply, as Continue runs them again after a Pause."""

    action_callable: Callable[[], object]
    action: Literal["apply", "bulk_apply"]
    status: str
    protected_paths: tuple[Path, ...]
    scope: Path | str
    # 0.8.63 (T1005 finding 8): the Apply's reservation, opened again by Continue.
    reservation: ApplyReservation | None = None
