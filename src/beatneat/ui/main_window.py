"""The desktop shell: ``MainWindow`` builds the workspaces and runs the window's jobs.

Cohesive groups of its slots live in controllers (``ui/window_controller.py``), and its workers,
table model, widgets and helpers in their own modules; docs/developer/main-window-map.md says
where each part is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal, cast
from uuid import uuid4

import shiboken6
from PySide6.QtCore import (
    QAbstractItemModel,
    QEvent,
    QObject,
    QPersistentModelIndex,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QKeySequence,
    QShortcut,
    QStandardItemModel,
)
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat import APP_NAME
from beatneat.application.album_spelling import (
    LibraryAlbumSpellingCache,
)
from beatneat.application.artwork_mutation import (
    ArtworkMutationError,
    ArtworkMutationReceipt,
    undoable_artwork_receipt,
)
from beatneat.application.artwork_service import (
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.assistant_setup import build_provider, saved_connect
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
    BulkMetadataMutationReceipt,
)
from beatneat.application.cache_maintenance import CacheMaintenanceService
from beatneat.application.crash_reporting import CrashReportStore, SessionRecoveryNotice
from beatneat.application.credit_spelling import (
    LibrarySpellingCache,
)
from beatneat.application.database_maintenance import (
    DatabaseMaintenanceService,
)
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.fingerprint_service import (
    FingerprintAdapter,
    configure_decode_fallback,
)
from beatneat.application.library_analytics import (  # 0.8.6
    SharedReads,
    compute_tab,
    filter_options,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
)
from beatneat.application.parallel_work import shutdown_worker_pool
from beatneat.application.provider_runtime import (
    create_artwork_discovery_service,
    create_deep_research_service,
    create_identification_service,
)
from beatneat.application.recovery_attention import (
    RecoveryAttentionReport,
    RecoveryAttentionService,
)
from beatneat.application.sound_samples import remove_old_samples_later
from beatneat.application.sqlite_updates import (
    STATE_FILE_NAME as SQLITE_UPDATE_STATE_FILE_NAME,
)
from beatneat.application.sqlite_updates import (
    SqliteUpdates,
    SqliteUpdateStateStore,
)
from beatneat.application.update_schedule import (
    BUSY_RETRY as UPDATE_BUSY_RETRY,
)
from beatneat.application.update_schedule import (
    UpdateCheckStateStore,
)
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.playback import audio_file_problem
from beatneat.automation.playback_operations import PlaybackOperations
from beatneat.automation.plex_playlist_operations import (
    Scope as PlaylistCarryScope,
)
from beatneat.automation.plex_playlist_operations import (
    inactive_scope,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEventStore,
)
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEventStore,
)
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.file_transaction_repository import (
    FileTransactionEventStore,
)
from beatneat.db.repositories import (
    RootRepository,
)
from beatneat.db.review_repository import (
    ReviewDecisionTarget,
)
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    UserSettingsRepository,
    plex_configuration_digest,
    plex_configuration_signature,
)
from beatneat.db.ui_state_repository import (
    SettingsColumnsState,
    SettingsColumnsStateRepository,
    SettingsPinsRepository,
    valid_settings_columns_share,
)
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEventStore,
    WorkflowTimingProfile,
)
from beatneat.db.writer_lease import LeaseHolder
from beatneat.domain.identification import (
    ReviewQueueItem,
)
from beatneat.domain.library import (
    InventoryFilter,
)
from beatneat.domain.scope import ScanRoot
from beatneat.environment_names import take_desktop_reminder
from beatneat.logging import diagnostic_event
from beatneat.providers.acoustid_keys import application_key_configured
from beatneat.ui import desktop_end, messages_review, thread_lifetime
from beatneat.ui import review_messages as words
from beatneat.ui.accuracy_controller import AccuracyController
from beatneat.ui.action_availability import waits_for
from beatneat.ui.action_icons import decorate_action_buttons
from beatneat.ui.activity_jobs import closing_notice, job_name
from beatneat.ui.activity_strip import StripStatusLabel
from beatneat.ui.activity_wiring import ActivityController  # 0.8.9: Activity
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace
from beatneat.ui.albums_controller import AlbumsController
from beatneat.ui.albums_view import AlbumsView
from beatneat.ui.analytics_workspace import AnalyticsWorkspace  # 0.8.6
from beatneat.ui.appearance import (
    WindowsThemeFollower,
    apply_window_appearance,
    window_restyler,
)
from beatneat.ui.approval_cover_saves import ApprovalCoverSaves
from beatneat.ui.artwork_apply_controller import ArtworkApplyController
from beatneat.ui.artwork_lookup_controller import ArtworkLookupController
from beatneat.ui.assistant_controller import (  # the Assistant side panel
    AssistantController,
    DatabaseConsentStore,
)
from beatneat.ui.assistant_hooks import AssistantHooks
from beatneat.ui.assistant_panel import AssistantPanel
from beatneat.ui.audio_tools_controller import AudioToolsController
from beatneat.ui.background_workers import (
    ArtworkMutationWorker,
    ArtworkServiceFactory,
    CoverArtGatewayFactory,
    ExactDuplicateWorker,
    FileMutationWorker,
    FilePreflightWorker,
    FingerprintAdapterFactory,
    IdentificationServiceFactory,
    IdentificationWorker,
    LibraryProcessingWorker,
    MaintenanceWorker,
    ScanCancellationToken,
)
from beatneat.ui.backup_controls import BackupControls
from beatneat.ui.close_policy import CloseReport, LocalRunManagers, apply_close_policy
from beatneat.ui.close_progress import wait_for_pause
from beatneat.ui.cover_facts_at_write import CoverFactsAtWrite  # 0.8.15
from beatneat.ui.cover_facts_dialog import CoverFactsPage, CoverFactsRead, result_text  # 0.8.14
from beatneat.ui.credential_writes import CredentialReferences
from beatneat.ui.design_system import TopBar
from beatneat.ui.desktop_writer import DesktopWriter, DesktopWriterState
from beatneat.ui.documentation_workspace import (
    DocumentationWorkspace,
    navigation_icon,
)
from beatneat.ui.filename_rename_controller import FilenameRenameController
from beatneat.ui.fingerprint_controller import FingerprintController
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.gui_thread_priority import collect_for_window
from beatneat.ui.guidance import GuidanceController  # 0.8.4 part D
from beatneat.ui.help_topics import FIND_TOOL_KEYS
from beatneat.ui.history_controller import HistoryController
from beatneat.ui.home_workspace import HomeWorkspace  # 0.8.4 part B
from beatneat.ui.identification_controller import IdentificationController
from beatneat.ui.install_offers import InstallOffers
from beatneat.ui.integrity_recheck import IntegrityRecheck  # 0.8.63
from beatneat.ui.inventory_table_model import (
    InventoryTableModel,
)
from beatneat.ui.job_surface_controller import JobSurfaceController
from beatneat.ui.lazy_pages import LAZY_PAGE_ATTRIBUTES, LazyPages
from beatneat.ui.library_actions_controller import LibraryActionsController
from beatneat.ui.library_delete_controller import LibraryDeleteController
from beatneat.ui.library_page import LibraryPage
from beatneat.ui.library_processing_controller import LibraryProcessingController
from beatneat.ui.library_workspace import LibraryWorkspace
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.look_alikes_controller import LookAlikesController
from beatneat.ui.main_menu import MainMenu
from beatneat.ui.maintenance_controller import MaintenanceController
from beatneat.ui.motion import apply_reduced_motion
from beatneat.ui.named_profiles_controller import NamedProfilesController
from beatneat.ui.navigation_controller import NavigationController
from beatneat.ui.navigation_map import Workspace, workspace_shortcuts  # 0.8.4 part B
from beatneat.ui.needs_you import NeedsYouHub  # 0.8.62: Needs you in the title rows
from beatneat.ui.notices import show_notice
from beatneat.ui.pending_geometry import pending_geometry
from beatneat.ui.playback_controller import DesktopPlaybackController
from beatneat.ui.playlist_check_controller import PlaylistCheckController
from beatneat.ui.plex_sync_controller import PlexSyncController
from beatneat.ui.recovery_check_dialog import RecoveryCheckDialog
from beatneat.ui.recovery_count import START_DELAY_MS as RECOVERY_COUNT_START_DELAY_MS
from beatneat.ui.repair_cleanup_controller import RepairCleanupController
from beatneat.ui.research_page import ResearchPage
from beatneat.ui.responsiveness_monitor import ResponsivenessMonitor
from beatneat.ui.review_apply_controller import ReviewApplyController
from beatneat.ui.review_approvals_controller import ReviewApprovalsController
from beatneat.ui.review_fields_controller import ReviewFieldsController
from beatneat.ui.review_items import (
    ReviewStateFilter,
)
from beatneat.ui.review_keys import ReviewKeyboard
from beatneat.ui.review_page import ReviewPage
from beatneat.ui.review_queue_controller import ReviewQueueController
from beatneat.ui.review_records import (
    BundledArtworkApply,
    ReviewQueueContinuation,
)
from beatneat.ui.review_selection_controller import ReviewSelectionController
from beatneat.ui.review_selection_state import ReviewSelectionState
from beatneat.ui.review_workspace import (
    ReviewWorkspace,
)
from beatneat.ui.reviewer_decisions_controller import ReviewerDecisionsController
from beatneat.ui.scan_controller import ScanController
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_controls import SettingsControls
from beatneat.ui.settings_credentials import SAFE_MODE_KEY_REASON, lock_key_controls
from beatneat.ui.settings_form import SettingsForm
from beatneat.ui.settings_tracking import (
    SettingsChangeTracker,
)
from beatneat.ui.settings_workspace import (
    SettingsCallbacks,
    SettingsTabFactories,
    SettingsWorkspace,
)
from beatneat.ui.shell_wiring import ShellWiring  # 0.8.4 part B
from beatneat.ui.sqlite_updates import DesktopSqliteMonitor  # 0.7.95
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    layout_save_feedback,
    retry_list_preferences,
)
from beatneat.ui.table_widgets import RowSelectionCheckBox as RowSelectionCheckBox
from beatneat.ui.tools_wiring import ToolsWiring
from beatneat.ui.tools_workspace import ToolsWorkspace  # 0.8.9: Tools
from beatneat.ui.track_menu_controller import TrackMenuController
from beatneat.ui.update_checks import (
    STARTUP_DELAY_MS,
    DesktopUpdateScheduler,
    UpdateCheckCancellation,
)
from beatneat.ui.window_banners import WindowBanners  # 0.8.15: the shell's banners
from beatneat.ui.window_build import window_part
from beatneat.ui.window_controller import WindowController, registered_controllers
from beatneat.ui.window_jobs import ControllerJobAttribute, JobController, WindowJob
from beatneat.ui.window_text import (
    safe_status_error,
)
from beatneat.ui.window_widgets import (
    AccessibleProgressBar,
    WorkspaceStack,
)
from beatneat.ui.writer_lease_controller import WriterLeaseController
from beatneat.ui.writer_takeover import (
    DrainAccess,
    TakeoverCancellation,
    TakeoverRoute,
)

# 0.7.88 (part A): how often the application reads the library coverage status again.
_LIBRARY_COVERAGE_REFRESH_MS = 300_000


@dataclass(frozen=True, slots=True)
class _RestartSafeUndo:
    """The previous session's undoable cover, tag/path and bulk receipts (0.7.74)."""

    artwork_receipt: ArtworkMutationReceipt | None
    artwork_error: str | None
    file_receipt: MetadataMutationReceipt | None
    file_error: str | None
    bulk_receipt: BulkMetadataMutationReceipt | None
    bulk_error: str | None
    auto_run: str | None = None
    auto_paths: tuple[str, ...] = ()


def _load_restart_safe_undo(session_factory: SessionFactory) -> _RestartSafeUndo:
    """Off the GUI thread: the same three restores the window ran at its start (0.7.74)."""

    artwork_receipt: ArtworkMutationReceipt | None = None
    artwork_error: str | None = None
    artwork_store = ArtworkTransactionEventStore(session_factory)
    event = artwork_store.latest_undoable_apply()
    if event is not None:
        try:
            artwork_receipt = undoable_artwork_receipt(artwork_store, event)
        except ArtworkMutationError as exc:
            artwork_error = safe_status_error(str(exc))
    file_receipt: MetadataMutationReceipt | None = None
    file_error: str | None = None
    try:
        file_receipt = MetadataMutationExecutor(
            event_store=FileTransactionEventStore(session_factory)
        ).latest_undoable_receipt(include_linked_moves=True)
    except MetadataMutationError as exc:
        file_error = safe_status_error(str(exc))
    bulk_receipt: BulkMetadataMutationReceipt | None = None
    bulk_error: str | None = None
    try:
        bulk_receipt = BulkMetadataMutationExecutor(
            event_store=BulkFileTransactionEventStore(session_factory),
            file_event_store=FileTransactionEventStore(session_factory),
            project=FileProjectionService(session_factory=session_factory).project,
        ).latest_undoable_receipt(include_linked_moves=True)
    except (BulkMetadataMutationError, MetadataMutationError, ValueError) as exc:
        bulk_error = safe_status_error(str(exc))
    from beatneat.db.full_auto_runs import latest, writes

    run = latest(session_factory)[1]
    paths = (
        tuple(
            dict.fromkeys(
                path
                for item in writes(session_factory, run)
                if not item.back
                for path in item.paths
            )
        )
        if run
        else ()
    )
    return _RestartSafeUndo(
        artwork_receipt,
        artwork_error,
        file_receipt,
        file_error,
        bulk_receipt,
        bulk_error,
        run,
        paths,
    )


if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.changed_files_page import ChangedFilesPage
    from beatneat.ui.duplicates_controller import DuplicatesController
    from beatneat.ui.duplicates_workspace import DuplicatesWorkspace
    from beatneat.ui.integrity_check_page import IntegrityCheckPage
    from beatneat.ui.shell_banners import BannerAction


class MainWindow(QMainWindow):
    """Safety-gated desktop shell for inventory, review, and verified artwork writes."""

    history_page_size: ClassVar[int] = 100
    # 0.8.11: the save bar's tracker and the open leave question.
    settings_change_tracker: SettingsChangeTracker
    _settings_leave_prompt: QMessageBox | None = None
    # 0.7.44: how long a deletion waits for running background threads before detaching them.
    _DESTRUCTION_THREAD_WAIT_MS: ClassVar[int] = thread_lifetime.DEFAULT_WAIT_MS
    # 0.7.72: the first scheduled decision waits after the window opened; a due check that
    # meets a job or a maintenance action is tried again after this long.
    _UPDATE_CHECK_STARTUP_DELAY_MS: ClassVar[int] = STARTUP_DELAY_MS
    # 0.8.35 (part QA): how long after the window is built the pending move and resize events of
    # its hidden pages are delivered, a turn at a time (ui/pending_geometry.py).
    _PENDING_GEOMETRY_DELAY_MS: ClassVar[int] = 4_000
    # 0.8.37 (part UX): how long after the window is built its lazy pages start being built
    # ahead while it is idle (LazyPages.prebuild_after_start_up), after the start-up's reads.
    _LAZY_PREBUILD_DELAY_MS: ClassVar[int] = 20_000
    # 0.9.10: how long after the window is built the lazy pages' modules start being loaded, one
    # in each turn (LazyPages.load_ahead): a first open a second or two later has them.
    _LAZY_MODULES_DELAY_MS: ClassVar[int] = 300
    # 0.8.62: how long after the window is built a new failure in Needs you starts showing a
    # short message (ui/needs_you_messages.py): the start-up's own reads, update checks and
    # notices come first, and what they find waits in the list without one.
    _FAILURE_MESSAGES_DELAY_MS: ClassVar[int] = 30_000
    _UPDATE_CHECK_BUSY_RETRY_MS: ClassVar[int] = int(UPDATE_BUSY_RETRY.total_seconds() * 1000)
    # Library, the Albums view and the Cancel button every job shares, built by
    # LibraryPage.build_page (ui/library_page.py).
    library_workspace: LibraryWorkspace
    albums_view: AlbumsView
    albums_controller: AlbumsController
    cancel_button: QPushButton
    # The open folder posters window (kept so it is not collected while it shows).
    # Tools, built by ToolsWiring.build_tools_page (ui/tools_wiring.py).
    tools_workspace: ToolsWorkspace
    # Review, built by ReviewPage.build_page (ui/review_page.py).
    review_workspace: ReviewWorkspace
    # The verified release page an update check found (Settings > Appearance & diagnostics).
    _verified_update_url: str | None
    # Duplicates and its controller, built by LookAlikesController.build_duplicates_page.
    duplicates_workspace: DuplicatesWorkspace
    duplicates_controller: DuplicatesController
    # 0.7.80: the desktop's writer lease changed state (emitted from any thread), and a change
    # the lease's write guard refused reached an exception hook (no handler of its own).
    _database_writer_changed = Signal()
    _database_write_refused = Signal(str)

    # --- jobs (0.8.22: every job is on the job base) ---
    # The window's old names for the jobs its controllers own (ui/window_jobs.py); the window's
    # checks, other controllers and tests read them. Each names the controller job's field.
    _identification_thread = ControllerJobAttribute[QThread | None](
        "identification_controller", "job", "thread"
    )
    _identification_worker = ControllerJobAttribute[IdentificationWorker | None](
        "identification_controller", "job", "worker"
    )
    _identification_cancellation = ControllerJobAttribute[ScanCancellationToken | None](
        "identification_controller", "job", "cancellation"
    )
    _library_processing_thread = ControllerJobAttribute[QThread | None](
        "library_processing_controller", "job", "thread"
    )
    _library_processing_worker = ControllerJobAttribute[LibraryProcessingWorker | None](
        "library_processing_controller", "job", "worker"
    )
    _library_processing_cancellation = ControllerJobAttribute[ScanCancellationToken | None](
        "library_processing_controller", "job", "cancellation"
    )
    _exact_duplicate_thread = ControllerJobAttribute[QThread | None](
        "look_alikes_controller", "exact_job", "thread"
    )
    _exact_duplicate_worker = ControllerJobAttribute[ExactDuplicateWorker | None](
        "look_alikes_controller", "exact_job", "worker"
    )
    _exact_duplicate_cancellation = ControllerJobAttribute[ScanCancellationToken | None](
        "look_alikes_controller", "exact_job", "cancellation"
    )
    _auto_deduplicate_thread = ControllerJobAttribute[QThread | None](
        "look_alikes_controller", "dedupe_job", "thread"
    )
    _auto_deduplicate_worker = ControllerJobAttribute[FilePreflightWorker | None](
        "look_alikes_controller", "dedupe_job", "worker"
    )
    _library_delete_thread = ControllerJobAttribute[QThread | None](
        "library_delete_controller", "job", "thread"
    )
    _library_delete_worker = ControllerJobAttribute[FilePreflightWorker | None](
        "library_delete_controller", "job", "worker"
    )
    _cover_art_thread = ControllerJobAttribute[QThread | None](
        "artwork_lookup_controller", "job", "thread"
    )
    _cover_art_worker = ControllerJobAttribute[QObject | None](
        "artwork_lookup_controller", "job", "worker"
    )
    _cover_art_cancellation = ControllerJobAttribute[ScanCancellationToken | None](
        "artwork_lookup_controller", "job", "cancellation"
    )
    _artwork_preflight_thread = ControllerJobAttribute[QThread | None](
        "artwork_apply_controller", "preflight_job", "thread"
    )
    _artwork_preflight_worker = ControllerJobAttribute[FilePreflightWorker | None](
        "artwork_apply_controller", "preflight_job", "worker"
    )
    _artwork_mutation_thread = ControllerJobAttribute[QThread | None](
        "artwork_apply_controller", "mutation_job", "thread"
    )
    _artwork_mutation_worker = ControllerJobAttribute[ArtworkMutationWorker | None](
        "artwork_apply_controller", "mutation_job", "worker"
    )
    _file_preflight_thread = ControllerJobAttribute[QThread | None](
        "review_apply_controller", "preflight_job", "thread"
    )
    _file_preflight_worker = ControllerJobAttribute[FilePreflightWorker | None](
        "review_apply_controller", "preflight_job", "worker"
    )
    _file_mutation_thread = ControllerJobAttribute[QThread | None](
        "review_apply_controller", "mutation_job", "thread"
    )
    _file_mutation_worker = ControllerJobAttribute[FileMutationWorker | None](
        "review_apply_controller", "mutation_job", "worker"
    )
    _filename_preflight_thread = ControllerJobAttribute[QThread | None](
        "filename_rename_controller", "preflight_job", "thread"
    )
    _filename_preflight_worker = ControllerJobAttribute[FilePreflightWorker | None](
        "filename_rename_controller", "preflight_job", "worker"
    )
    _filename_mutation_thread = ControllerJobAttribute[QThread | None](
        "filename_rename_controller", "mutation_job", "thread"
    )
    _filename_mutation_worker = ControllerJobAttribute[FileMutationWorker | None](
        "filename_rename_controller", "mutation_job", "worker"
    )
    _maintenance_thread = ControllerJobAttribute[QThread | None](
        "maintenance_controller", "job", "thread"
    )
    _maintenance_worker = ControllerJobAttribute[MaintenanceWorker | None](
        "maintenance_controller", "job", "worker"
    )
    _plex_sync_thread = ControllerJobAttribute[QThread | None](
        "plex_sync_controller", "sync_job", "thread"
    )
    _plex_sync_worker = ControllerJobAttribute[MaintenanceWorker | None](
        "plex_sync_controller", "sync_job", "worker"
    )
    _plex_sync_cancellation = ControllerJobAttribute[ScanCancellationToken | None](
        "plex_sync_controller", "sync_job", "cancellation"
    )
    # The jobs a scan, a fingerprint or a research run conflicts with (``_has_active_job``),
    # in the order the window always checked them.
    _CONFLICTING_JOBS: ClassVar[tuple[str, ...]] = (
        "scan",
        "fingerprint",
        "identification",
        "audio_integrity",
        "frame_repair",
        "lossless_repair",
        "library_processing",
        "full_auto",
        "full_auto_end",
        "exact_duplicate",
        "library_delete",
        "auto_deduplicate",
        "cover_art",
        "artwork_preflight",
        "artwork_mutation",
        "file_preflight",
        "file_mutation",
        "filename_preflight",
        "filename_mutation",
        "maintenance",
        "plex_sync",
    )

    # --- cover facts (0.8.14) ---
    # The Read cover facts page (ui/cover_facts_dialog.py): Tools > Tags and names > Read cover
    # facts and the Albums view open it with open_cover_facts_dialog(); cover_facts_changed is
    # emitted whenever a read stored facts (when it finishes, and when it is paused or stopped
    # after storing some), so the Albums view refreshes its "covers read for N of M" line.
    cover_facts_changed = Signal()
    _cover_facts_page: CoverFactsPage | None = None

    def queue_cover_read(self) -> None:
        """Only a completed desktop scan requests a background read, never opening a tool."""
        if (
            self._defer_startup_work
            and self._cache_dir is not None
            and not self._safe_mode
            and self.database_writer_state == "ready"
        ):
            self.cover_facts_read().idle.after_scan()

    def _background_cover_result(self, run: object) -> None:
        if self._cover_facts_page is not None or not isinstance(run, dict):
            return  # The open form already reports this read, including selected-song results.
        result = run.get("result") or {}
        if result.get("stored") or (run.get("progress") or {}).get("done"):
            self.cover_facts_changed.emit()
        if run.get("status") in {"completed", "cancelled"}:
            self._on_cover_facts_read(result)

    _cover_facts_read: CoverFactsRead | None = None

    def cover_facts_read(self) -> CoverFactsRead:
        """0.8.62: the window's cover facts read, an operation run (here while the window holds
        the writer, else on the automation server) that outlives the Read cover facts page; the
        activity strip and Home show it with its Pause, Continue and Cancel."""

        read = self._cover_facts_read
        if read is None:
            read = CoverFactsRead(
                self._create_ui_automation_service,
                writes_running=self._cover_facts_writes_running,
                server_factory=self.writer_lease_controller.connect_tool_server,
                parent=self,
            )
            read.run_job.finished.connect(self._background_cover_result)
            read.idle.can_start = lambda: (
                not self._safe_mode
                and self.database_writer_state == "ready"
                and not self._has_active_job()
                and not self._cover_facts_writes_running()
                and not (self._cover_facts_page and self._cover_facts_page.songs.paths)
            )
            self.register_tool_job(read.run_job.job)
            self._cover_facts_read = read
        return read

    def follow_paused_cover_facts_read(self) -> None:
        """0.8.62: a cover facts read an earlier session left paused is found after the start
        (one small read off the GUI thread), so the activity strip offers its Continue."""

        if not getattr(self, "_components_shut_down", False):
            self.cover_facts_read().follow_paused(self._session_factory)

    def open_cover_facts_dialog(
        self, *, named: tuple[Path, ...] = (), remaining: bool = False
    ) -> None:
        """Show the existing cover read and its progress on the Tools page."""

        page = self._cover_facts_page
        if page is None:
            lease = self.writer_lease_controller
            page = CoverFactsPage(
                self._create_ui_automation_service,
                writes_running=self._cover_facts_writes_running,
                read=self.cover_facts_read(),
                # 0.9.7: opens read-only; reading asks to switch when nothing can store facts.
                start_blocked=lambda retry: lease.refuse_without_server(
                    "read cover facts", retry=retry
                ),
                on_server=lambda: lease.tool_server_holder() is not None,
            )
            page.facts_changed.connect(self.cover_facts_changed)
            page.finished_reading.connect(self._on_cover_facts_read)
            page.albums_requested.connect(self.open_albums)
            page.settings_requested.connect(self._open_cover_facts_settings)
            self._cover_facts_page = page
        page.open_selection(
            () if remaining else named or self.library_actions_controller.selected_inventory_paths()
        )
        self.tools_wiring.show_tool_form(page)
        if remaining and not page.running and not page.paused:
            page.start()

    def _open_cover_facts_settings(self) -> None:
        """0.9.9: Settings, on whether a scan records cover facts (the others stand below it)."""

        from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD

        setting = SETTINGS_BY_FIELD["cover_facts_at_scan"]
        self._open_documented_setting(setting.tab, setting.control)

    def _cover_facts_writes_running(self) -> bool:
        """A media write of this window runs: the read waits between files (GUI thread)."""

        writers = (
            "full_auto",
            "artwork_mutation",
            "file_mutation",
            "filename_mutation",
            "library_delete",
            "auto_deduplicate",
        )
        if any(self.job_thread(key) is not None for key in writers):
            return True
        albums = getattr(self, "albums_controller", None)
        if albums is not None and albums.writing:  # 0.8.17: Use the album's main cover
            return True
        tools = getattr(self, "tools_workspace", None)
        return bool(tools is not None and tools.writing)

    @Slot(object)
    def _on_cover_facts_read(self, result: object) -> None:
        document = result if isinstance(result, dict) else {}
        stored = int(document.get("stored") or 0)
        if hasattr(self, "tools_workspace"):
            self.tools_workspace.refresh_states()
        if not stored or not hasattr(self, "shell"):
            return
        self.shell.announce(
            words.TOOLS_CATALOG_COVER_FACTS_NAME(),
            result_text(document),
            view=self.open_cover_facts_dialog,
            view_label="Details",
        )

    def _shutdown_cover_facts(self) -> None:
        """The window is closing: a running read pauses (0.8.62: kept for Continue after the
        next start; what it read is stored)."""

        if self._cover_facts_page is not None:
            self._cover_facts_page.shutdown()
        if self._cover_facts_read is not None:
            self._cover_facts_read.shutdown()
        if self._cover_facts_at_write is not None:
            self._cover_facts_at_write.shutdown()

    # 0.8.15: stale cover facts are read again after the window's writes
    # (ui/cover_facts_at_write.py; setting cover_facts_at_write). Made on the first data change.
    _cover_facts_at_write: CoverFactsAtWrite | None = None

    def _cover_facts_after_write(self) -> None:
        """The window's data changed: read the stale cover facts once no write runs."""

        if getattr(self, "_components_shut_down", False):
            return  # a closed or deleted window starts no read
        wiring = self._cover_facts_at_write
        if wiring is None:
            wiring = CoverFactsAtWrite(
                factory=lambda: self._session_factory,
                settings=lambda: self._user_settings,
                writes_running=self._cover_facts_writes_running,
                may_write=lambda: not self._safe_mode and self.database_writer_state == "ready",
                parent=self,
            )
            wiring.stored.connect(self.cover_facts_changed)
            self._cover_facts_at_write = wiring
        wiring.data_changed()

    # --- end cover facts (0.8.14) ---

    # --- integrity check (0.8.63; one tool with Check files again since 0.9.10) ---
    # Tools > Audio files > Integrity check (ui/integrity_check_page.py) and Home's "N files
    # were checked by an older version" (Check again) open it; the check is an operation run
    # the window follows (ui/integrity_recheck.py).
    _integrity_recheck: IntegrityRecheck | None = None
    _integrity_check_page: IntegrityCheckPage | None = None

    _changed_files_page: ChangedFilesPage | None = None

    def open_changed_files(self, *, named: tuple[Path, ...] = ()) -> None:
        from beatneat.ui.changed_files_page import ChangedFilesPage

        page = self._changed_files_page
        if page is None:
            page = ChangedFilesPage(
                self._create_ui_automation_service,
                server_factory=self.writer_lease_controller.connect_tool_server,
                busy=lambda: (
                    self.job_thread("scan") is not None or self._cover_facts_writes_running()
                ),
            )
            page.add_folder.clicked.connect(self._add_folder_from_tool)

            def compare() -> None:
                if selected := page.selected_paths():
                    self.tools_wiring.open_for_files("backup_compare", selected)
                else:
                    self.tools_wiring.open_tool("backup_compare")

            page.backups_requested.connect(compare)
            self.register_tool_job(page.job.job)
            self.register_tool_job(page.undo_job.job)
            self._changed_files_page = page
        page.open_selection(named)
        self.tools_wiring.show_tool_form(page)

    def _add_folder_from_tool(self) -> None:
        """In the Library, which shows the new folder and its Scan. The tool can say nothing new
        before that scan."""

        self.shell.open_workspace(Workspace.LIBRARY)
        self.scan_controller.choose_folder()

    def integrity_recheck(self) -> IntegrityRecheck:
        """The window's check of outdated integrity verdicts (here while the window holds the
        writer, else on the automation server); the activity strip and Home show it with its
        Pause, Continue and Cancel."""

        recheck = self._integrity_recheck
        if recheck is None:
            recheck = IntegrityRecheck(
                self._create_ui_automation_service,
                writes_running=self._cover_facts_writes_running,
                server_factory=self.writer_lease_controller.connect_tool_server,
                parent=self,
            )
            self.register_tool_job(recheck.run_job.job)
            recheck.run_job.finished.connect(self._on_integrity_rechecked)
            self._integrity_recheck = recheck
        return recheck

    def follow_paused_integrity_recheck(self) -> None:
        """A check an earlier session left paused is found after the start (one small read off
        the GUI thread), so the activity strip offers its Continue."""

        if not getattr(self, "_components_shut_down", False):
            self.integrity_recheck().follow_paused(self._session_factory)

    def open_integrity_check(
        self, scope: str = "", *, start: bool = False, named: tuple[Path, ...] = ()
    ) -> None:
        """Show Integrity check on the Tools page with the card ``scope`` chosen (without one
        the page chooses: Library's selection first); ``start`` begins the check too."""

        from beatneat.ui.integrity_check_page import IntegrityCheckPage
        from beatneat.ui.tools_open_audio import open_flagged_repairs

        page = self._integrity_check_page
        if page is None:
            page = IntegrityCheckPage(
                self.integrity_recheck(),
                self._session_factory,
                menus=lambda: getattr(self, "track_menu_controller", None),
            )
            page.repair_requested.connect(
                lambda songs: open_flagged_repairs(self.tools_wiring, songs)
            )
            self._integrity_check_page = page
        paths, count = (named, len(named)) if named else self.tools_wiring._selected_audio_scope()
        page.set_scope(scope, paths, count)
        self.tools_wiring.show_tool_form(page)
        if start and not page.running:
            page.press_check()

    def open_integrity_recheck(self, *, start: bool = False) -> None:
        """Integrity check on the files an older version of it checked; ``start`` (Home's Check
        again) starts it too (a paused check has its own Continue)."""

        self.open_integrity_check("outdated", start=start)

    @Slot(object)
    def _on_integrity_rechecked(self, run: object) -> None:
        """A check ended or paused: Library's badges and Home's count follow."""

        if getattr(self, "_components_shut_down", False):
            return
        model = getattr(self, "inventory_model", None)
        if model is not None:
            model.reload()
        if hasattr(self, "tools_workspace"):
            self.tools_workspace.refresh_states()
        shell = getattr(self, "shell", None)
        if shell is not None:
            shell.refresh_home()

    def _shutdown_integrity_recheck(self) -> None:
        if self._integrity_check_page is not None:
            self._integrity_check_page.shutdown()
        if self._integrity_recheck is not None:
            self._integrity_recheck.shutdown()

    # --- end integrity check ---

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        fingerprint_adapter_factory: FingerprintAdapterFactory | None = None,
        identification_service_factory: IdentificationServiceFactory | None = None,
        deep_research_service_factory: IdentificationServiceFactory | None = None,
        cover_art_gateway_factory: CoverArtGatewayFactory | None = None,
        artwork_service_factory: ArtworkServiceFactory | None = None,
        user_settings: UserSettings | None = None,
        settings_base: UserSettings | None = None,
        diagnostics_log_path: Path | None = None,
        cache_dir: Path | None = None,
        show_disk_alerts: bool = False,
        update_state_path: Path | None = None,
        update_checker_factory: Callable[[str], Any] | None = None,
        defer_startup_work: bool = False,
        sqlite_folder: Path | None = None,
    ) -> None:
        super().__init__()
        # 0.8.64: the desktop's start shows each part of the build on the start-up window and
        # lets it paint and answer between two parts (ui/window_build.py).
        window_part(self, "the window's controls")
        # 0.7.95: where sqlite-library.json and staged SQLite packages live (the
        # database's folder; ui/app.py passes it). None: no SQLite checks from this window.
        self._sqlite_folder = sqlite_folder
        # 0.7.44: a deferred delete first releases running background threads (an event filter,
        # so the deletion itself runs in C++ without the GIL).
        self._destruction_guard = thread_lifetime.DestructionGuard(
            self, self._release_background_threads
        )
        self._session_factory = session_factory
        self._automatic_fingerprint_cycle = False
        self._resumable_identification_paths: tuple[Path, ...] = ()
        self._identification_pause_requested = False
        self._identification_active_paths: set[Path] = set()
        self._resumable_library_processing_paths: tuple[Path, ...] = ()
        self._resumable_library_processing_selected_scope = False
        self._resumable_library_processing_completed_units = 0
        self._resumable_library_processing_stage = "Preparing"
        self._pending_library_processing_batches: list[tuple[Path, ...]] = []
        self._automatic_processing_after_scan = False
        self._library_processing_active_paths: set[Path] = set()
        self._library_processing_status_suspended = False
        self._live_list_refresh_paths: set[Path] = set()
        self._live_list_refresh_surfaces: set[str] = set()
        self._live_list_refresh_timer = QTimer(self)
        self._live_list_refresh_timer.setSingleShot(True)
        self._live_list_refresh_timer.setInterval(100)
        self._live_list_refresh_timer.timeout.connect(self._flush_live_list_refreshes)
        self._library_delete_origin: Literal["library", "review"] | None = None
        self._library_delete_continuation: ReviewQueueContinuation | None = None
        self._cover_art_operation: Literal["discovery", "full", "embed", "bundle"] | None = None
        self._cover_art_cancel_reason: (
            Literal["manual", "timeout", "selection", "apply", "closing"] | None
        ) = None
        self._artwork_discovery: ArtworkDiscovery | None = None
        self._last_artwork_receipt = None
        # 0.8.22: every job's thread, worker and cancellation live on its controller's
        # job (the job base); the window's old names delegate to them (``_JOB`` attributes).
        self._last_file_receipt = None
        self._last_bulk_file_receipt = None
        self._pending_review_continuation: ReviewQueueContinuation | None = None
        self._safe_mode = False
        self._key_controls_locked = False
        self._assistant_library_paths: tuple[str, ...] = ()
        self._close_after_scan = False
        self._close_committed = False
        self._inventory_select_all_pending = False
        self._research_paths: tuple[Path, ...] = ()
        self._review_research_purpose: str | None = None
        self._review_state_filter: ReviewStateFilter = "all"  # the saved choice, below
        self._diagnostics_log_path = diagnostics_log_path
        self._cache_dir = cache_dir
        self.install_offers = InstallOffers(
            self,
            update_state_path.parent if defer_startup_work and update_state_path else None,
        )
        self._crash_report_store = (
            None if diagnostics_log_path is None else CrashReportStore(diagnostics_log_path.parent)
        )
        database_path = database_path_of(session_factory)
        self._data_dir = database_path.parent if database_path is not None else None
        self._database_maintenance = (
            None
            if database_path is None
            else DatabaseMaintenanceService(database_path, database_path.parent)
        )
        self._cache_maintenance = (
            None if cache_dir is None else CacheMaintenanceService(session_factory, cache_dir)
        )
        self._operation_message_boxes: set[QMessageBox] = set()
        # 0.7.80: "Take over writing…" drains the automation API server holding the lease
        # (ui/writer_takeover.py); tests replace the access with a fake transport. Its waits come
        # from the settings once they are loaded (below).
        self.writer_takeover_access = DrainAccess()
        self._writer_takeover_cancellation: TakeoverCancellation | None = None
        self._fingerprint_adapter_factory = (
            _chromaprint_adapter
            if fingerprint_adapter_factory is None
            else fingerprint_adapter_factory
        )
        self._identification_service_factory = (
            (lambda settings: create_identification_service(self._session_factory, settings))
            if identification_service_factory is None
            else identification_service_factory
        )
        self._deep_research_service_factory = (
            (lambda settings: create_deep_research_service(self._session_factory, settings))
            if deep_research_service_factory is None
            else deep_research_service_factory
        )
        if artwork_service_factory is not None:
            self._artwork_service_factory = artwork_service_factory
        elif cover_art_gateway_factory is not None:
            self._artwork_service_factory = lambda settings: ArtworkDiscoveryService(
                cover_art_gateway_factory(settings), None
            )
        else:
            self._artwork_service_factory = lambda settings: create_artwork_discovery_service(
                self._session_factory, settings
            )
        # 0.8.64: ``_settings_base`` is the settings document as this window last read or saved
        # it. Each save applies only what the window changed since then, onto the document
        # committed now (ui/settings_form.py), so a setting saved elsewhere meanwhile (the
        # automation server, the browser, an agent) is kept. ``None``: the window was given
        # settings it did not read from the database, and its next save writes all of them.
        self._settings_base: UserSettings | None
        if user_settings is None:
            with self._session_factory() as session:
                self._user_settings = UserSettingsRepository(session).load()
            self._settings_base = self._user_settings
        else:
            self._user_settings = user_settings
            self._settings_base = settings_base
        # 0.8.58 (Review option D): Review opens on To decide, or on every state (the setting
        # "Review opens on").
        if getattr(self._user_settings, "review_start_state", "decide") == "decide":
            self._review_state_filter = "decide"
        # 0.7.80: the saved take-over waits (Settings > Integrations > Automation access).
        self.writer_takeover_access = self.writer_takeover_access.with_settings(self._user_settings)
        self._plex_verified_configuration: tuple[str, str, str, str, str] | None = None
        with self._session_factory() as plex_verification_session:
            persisted_plex_digest = PlexVerificationRepository(
                plex_verification_session
            ).load_digest()
        persisted_plex_signature = self._plex_configuration_signature(self._user_settings)
        if persisted_plex_digest is not None and all(persisted_plex_signature):
            try:
                expected_plex_digest = plex_configuration_digest(persisted_plex_signature)
            except ValueError:
                pass
            else:
                if persisted_plex_digest == expected_plex_digest:
                    self._plex_verified_configuration = persisted_plex_signature

        self.setWindowTitle(APP_NAME)
        self.resize(1480, 860)
        self.setMinimumSize(1080, 680)

        self.scope_model = QStandardItemModel(0, 2, self)
        self.scope_model.setHorizontalHeaderLabels(["Folder", "Recursion"])
        with self._session_factory() as initial_scope_session:
            initial_root_records = tuple(RootRepository(initial_scope_session).list_roots())
        initial_scope_roots = tuple(
            ScanRoot(root.path, recursive=root.recursive) for root in initial_root_records
        )
        self._review_root_paths = tuple(
            root.path.absolute() for root in initial_root_records if root.available
        )
        # Parented: Qt deletes it with the window, on the GUI thread (see
        # _adopt_parentless_objects).
        self.inventory_model = InventoryTableModel(
            session_factory,
            trusted_tag_folders=self._user_settings.trusted_tag_folders,
            duration_display=self._user_settings.duration_display,
            inventory_filter=InventoryFilter(
                scope_roots=initial_scope_roots,
                scope_required=bool(initial_scope_roots),
                include_unavailable=False,
            ),
            parent=self,
            # 0.8.33: read once, when the window has been built (below), not twice.
            first_read_batched=True,
        )
        self.inventory_model.set_background_reads(lambda: bool(self._defer_startup_work))

        failed = layout_store(session_factory).read_failed
        self.status_label = StripStatusLabel(
            words.ACTIVITY_STRIP_LAYOUT_READ() if failed else words.ACTIVITY_STRIP_READY()
        )
        self.status_label.setProperty("initialReady", not failed)
        self.status_label.setObjectName("scanStatusLabel")
        layout_save_feedback().changed.connect(
            self._list_layout_save_changed, Qt.ConnectionType.QueuedConnection
        )
        if defer_startup_work:
            QTimer.singleShot(0, self, self._retry_list_layouts)
        self.progress_bar = AccessibleProgressBar()
        self.progress_bar.setAccessibleName(words.ACTIVITY_STRIP_PROGRESS())
        self.progress_bar.setMinimumWidth(180)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_percent_label = QLabel("")
        self.progress_percent_label.setObjectName("jobProgressReadout")
        self.progress_percent_label.setAccessibleName(words.ACTIVITY_STRIP_COMPLETE())
        self.progress_percent_label.setMinimumWidth(52)
        # 0.8.4: the boxed readout shows only while a job reports progress (empty, it read as a
        # stray box beside Transaction History).
        self.progress_percent_label.hide()
        self.progress_bar.readout_changed.connect(self._show_progress_readout)
        self.progress_bar.hide()

        # 0.7.74: work that took minutes on the GUI thread with a production library runs in
        # background tasks (the results are applied on the GUI thread; stale ones are ignored):
        # Settings > Safety > Current backup usage (a walk of the recovery folder) always; with
        # ``defer_startup_work`` (the desktop application) also the Review queue, the
        # restart-safe Undo history and the cache statistics, after the window is shown.
        self._defer_startup_work = defer_startup_work
        # Background loads asked for while the window is built start when it has been built
        # (the next event-loop turn): started during the build, they took the GIL from it.
        self._window_constructed = False
        self._after_construction: list[Callable[[], None]] = []
        # Asked by _release_background_threads (its name ends in _cancellation): a measurement
        # still walking the recovery folder stops at its next folder when the window goes.
        self._background_task_cancellation = ScanCancellationToken()
        # 0.8.15: a finished check's findings are a banner with Scan these folders (a modal box
        # before); tests replace this hook.
        self.ask_coverage_audit: Callable[[QWidget | None, dict[str, Any]], str] = (
            lambda _parent, result: self.banners.coverage_audit(
                result, self.scan_controller.scan_coverage_next_steps
            )
        )
        self._undo_restore_runner = TaskRunner(self)
        self._undo_restore_runner.succeeded.connect(self._on_restart_safe_undo_restored)
        self._undo_restore_runner.failed.connect(self._on_restart_safe_undo_failed)
        self._undo_restore_baseline: tuple[int, int, int] | None = None
        self._recovery_attention_runner = TaskRunner(self)
        self._recovery_attention_runner.succeeded.connect(self._on_transaction_recovery_inspected)
        # 0.8.63: approvals a failed Apply marked as used although it put the files back.
        self._rolled_back_approvals_runner = TaskRunner(self)
        self._rolled_back_approvals_runner.succeeded.connect(self._on_rolled_back_approvals_read)
        # 0.8.64: final frame repairs whose cleanup waits (a notice, Try again now, Keep both).
        self.repair_cleanup_controller = RepairCleanupController(self)
        # The Review selection (what the selected proposal is, its candidates and links) and the
        # Review rows; the Review page, its controllers and the window read them.
        self.review_selection = ReviewSelectionState()
        self._review_items: Sequence[ReviewQueueItem] = []
        # State several controllers write (the cover lookup, the cover write, Review's Apply and
        # approvals; Clear all backups and the maintenance job): it stays on the window.
        self._queued_approve_and_apply_after_artwork_discovery: (
            tuple[ReviewDecisionTarget, ...] | None
        ) = None
        self._queued_file_apply_after_artwork_generation: int | None = None
        self._queued_file_apply_after_artwork_discovery: Callable[[], None] | None = None
        self._queued_bulk_apply_after_artwork_discovery = False
        self._pending_bundled_artwork: BundledArtworkApply | None = None
        self._pending_bundled_artwork_source: Path | None = None
        self._pending_artwork_embed_generation: int | None = None
        self._artwork_workflow_operation_id: str | None = None
        self._backup_clear_workflow_operation_id: str | None = None
        self._backup_clear_source: Path | None = None

        # The controllers of the window's groups of slots (docs/developer/main-window-map.md),
        # children of the window, created before the pages that connect to them are built.
        # The Settings tabs' controls (ui/settings_controls.py).
        self.settings_controls = SettingsControls(self)
        # The Settings form: load, read back, validate and save (ui/settings_form.py).
        self.settings_form = SettingsForm(self)
        self.named_profiles = NamedProfilesController(self)
        # Activity's journal, the former History (ui/history_controller.py).
        self.history_controller = HistoryController(self)
        # Duplicates' builder and its fingerprint look-alikes (ui/look_alikes_controller.py).
        self.look_alikes_controller = LookAlikesController(self)
        # Review's cover lookup and choice (ui/artwork_lookup_controller.py).
        self.artwork_lookup_controller = ArtworkLookupController(self)
        # Review's cover write and its Undo (ui/artwork_apply_controller.py).
        self.artwork_apply_controller = ArtworkApplyController(self)
        # 0.8.65 review: an approval's chosen cover is saved after the approval.
        self.approval_cover_saves = ApprovalCoverSaves(self)
        # Review's Apply of tags and paths, and its Undo (ui/review_apply_controller.py).
        self.review_apply_controller = ReviewApplyController(self)
        # Settings > Safety's backups and recovery capacity (ui/backup_controls.py).
        self.backup_controls = BackupControls(self)
        # Database, update, SQLite, cache and credential maintenance (ui/maintenance_controller.py).
        self.maintenance_controller = MaintenanceController(self)
        # Sync to Plex and the connection test (ui/plex_sync_controller.py).
        self.plex_sync_controller = PlexSyncController(self)
        # Review's approvals and keep-unresolved decisions (ui/review_approvals_controller.py).
        self.review_approvals_controller = ReviewApprovalsController(self)
        # Automated Library processing (ui/library_processing_controller.py).
        self.library_processing_controller = LibraryProcessingController(self)
        # Rename selected files and its Undo (ui/filename_rename_controller.py).
        self.filename_rename_controller = FilenameRenameController(self)
        # Move to the Recycle Bin from Library and Review (ui/library_delete_controller.py).
        self.library_delete_controller = LibraryDeleteController(self)
        # Identification, Deep Research and Research's actions (ui/identification_controller.py).
        self.identification_controller = IdentificationController(self)

        # Review's page and its widgets (ui/review_page.py).
        self.review_page = ReviewPage(self)
        # Review's queue, its filters, the apply bar and moving on (ui/review_queue_controller.py).
        self.review_queue_controller = ReviewQueueController(self)
        # Review's comparison rows, field locks and values (ui/review_fields_controller.py).
        self.review_fields_controller = ReviewFieldsController(self)
        # What the selected Review proposal shows and allows (ui/review_selection_controller.py).
        self.review_selection_controller = ReviewSelectionController(self)
        # Reviewer decisions and Write a cover (ui/reviewer_decisions_controller.py).
        self.reviewer_decisions_controller = ReviewerDecisionsController(self)
        # Library's page, its filters and the Albums hooks (ui/library_page.py).
        self.library_page = LibraryPage(self)
        # Library's enabled actions and selections (ui/library_actions_controller.py).
        self.library_actions_controller = LibraryActionsController(self)
        # The database writer lease and Take over writing (ui/writer_lease_controller.py).
        self.writer_lease_controller = WriterLeaseController(self)
        # 0.8.58: keys a read-only window stores, and their references (ui/credential_writes.py).
        self.credential_references = CredentialReferences(self)
        # Workspace navigation, Help and the first-run setup (ui/navigation_controller.py).
        self.navigation_controller = NavigationController(self)
        # The activity strip and the recent jobs table (ui/job_surface_controller.py).
        self.job_surface_controller = JobSurfaceController(self)
        # The Assistant panel's hooks (ui/assistant_hooks.py).
        self.assistant_hooks = AssistantHooks(self)
        # Fingerprinting (ui/fingerprint_controller.py).
        self.fingerprint_controller = FingerprintController(self)
        # The integrity audit and final-frame repair (ui/audio_tools_controller.py).
        self.audio_tools_controller = AudioToolsController(self)
        # Full Auto Process (ui/full_auto_controller.py).
        self.full_auto_controller = FullAutoController(self)
        # The scan scope, scans and the library coverage check (ui/scan_controller.py).
        self.scan_controller = ScanController(self)
        # 0.8.64: the checks for new playlists (ui/playlist_check_controller.py).
        self.playlist_check_controller = PlaylistCheckController(self)
        # Tools and the tools' windows (ui/tools_wiring.py).
        self.tools_wiring = ToolsWiring(self)
        # 0.8.58: the accuracy report and the refit preview (built when first asked for).
        self.accuracy_controller = AccuracyController(self)
        # 0.8.21: the right-click menu of every track list (ui/track_menu_controller.py).
        self.track_menu_controller = TrackMenuController(self)
        # 0.8.x (faster start-up): the pages built when first opened (ui/lazy_pages.py).
        self.lazy_pages = LazyPages(self)
        # 0.7.74: the Library's model reads its first page once, when the window is built.
        with self.inventory_model.batched_reloads():
            self._build_ui()
            window_part(self, "the icons and menus")
            decorate_action_buttons(self)
            self.track_menu_controller.install()
            self.settings_form.apply_display_scale(
                self._user_settings.font_size, self._user_settings.table_row_height_mode
            )
            # 0.8.4: Follow Windows switches between Midnight and Daylight with Windows.
            self._theme_follower = WindowsThemeFollower(
                lambda: (self._user_settings.theme, self._user_settings.font_size),
                self,
                # 0.8.35 (part QA): the window's keyed sheet, restyled a turn at a time.
                apply=lambda theme, font_size: apply_window_appearance(self, theme, font_size),
            )
            # 0.7.71 (part D): Settings > Appearance & diagnostics > Accessibility.
            apply_reduced_motion(self._user_settings.reduced_motion)
            window_part(self, "the library view")
            if defer_startup_work:
                self._when_constructed(self._restore_restart_safe_undo_in_background)
            else:
                self._restore_restart_safe_artwork_undo()
                self._restore_restart_safe_file_undo()
                self._restore_restart_safe_bulk_file_undo()
            self.scan_controller.load_roots()
            if defer_startup_work:
                # 0.7.88 (part A): do the roots need a rescan after a scan-rule change?
                self._when_constructed(self.scan_controller.refresh_library_coverage)
                self._library_coverage_timer = QTimer(self)
                self._library_coverage_timer.setInterval(_LIBRARY_COVERAGE_REFRESH_MS)
                self._library_coverage_timer.timeout.connect(
                    self.scan_controller.refresh_library_coverage
                )
                self._library_coverage_timer.start()
        # The one reload above reset the model after the table had selected its first row.
        self.library_page.inventory_table.select_initial_row()
        # 0.8.33: the scan action's words follow the library read once, at the batch's end.
        self.library_actions_controller.update_scope_actions()
        # 0.8.33: Home's album index is classified off the GUI thread when Albums is shown.
        self.albums_controller.classify_when_shown = defer_startup_work
        self.library_processing_controller.restore_library_processing_checkpoint()
        # 0.8.62: the Library jobs an earlier session paused (their checkpoints on disk) show
        # paused at their position, ready to continue.
        self.fingerprint_controller.restore_paused()
        self.audio_tools_controller.restore_paused()
        self.identification_controller.restore_paused()
        self.full_auto_controller.restore_paused()
        self.library_page.refresh_summary()
        if show_disk_alerts:
            QTimer.singleShot(
                0, lambda: self.maintenance_controller.refresh_cache_status(show_alert=True)
            )
        QTimer.singleShot(0, self.banners.follow_provider_credentials)
        if defer_startup_work:
            # 0.8.62: a cover facts read an earlier session paused shows in the activity strip.
            QTimer.singleShot(5_000, self, self.follow_paused_cover_facts_read)
            # 0.8.63: so does a check of outdated integrity verdicts.
            QTimer.singleShot(5_500, self, self.follow_paused_integrity_recheck)
            # 0.8.63: and approvals a failed Apply marked as used (the database only).
            QTimer.singleShot(6_000, self, self.check_rolled_back_approvals)
            # 0.9.11: samples of the Sound workshop that a crash left behind go.
            QTimer.singleShot(6_500, self, lambda: remove_old_samples_later(cache_dir))
        window_part(self, "the background services")
        # 0.7.72 (part A): scheduled update checks. Only a window given the shared state file
        # (the desktop application; tests pass their own) schedules checks; every window
        # records its explicit checks.
        self._update_checker_factory: Callable[[str], Any] | None = update_checker_factory
        self._update_check_cancellation = UpdateCheckCancellation()
        self._update_scheduler: DesktopUpdateScheduler = DesktopUpdateScheduler(
            self,
            store=UpdateCheckStateStore(update_state_path),
            settings=lambda: self._user_settings,
            busy=lambda: self._safe_mode or self._has_active_job(),
            checker_factory=self.maintenance_controller.update_checker,
            cancellation=self._update_check_cancellation,
            startup_delay_ms=self._UPDATE_CHECK_STARTUP_DELAY_MS,
            busy_retry_ms=self._UPDATE_CHECK_BUSY_RETRY_MS,
        )
        self._update_scheduler.setObjectName("updateCheckScheduler")
        self._update_scheduler.completed.connect(
            self.maintenance_controller.on_scheduled_update_completed
        )
        self._update_scheduler.check_failed.connect(
            self.maintenance_controller.on_scheduled_update_failed
        )
        remembered = self._update_scheduler.remembered_result()
        if remembered is not None:
            self.maintenance_controller.show_update_result(
                remembered[0], trigger="remembered", at=remembered[1]
            )
        if update_state_path is not None and not self._safe_mode:
            self._update_scheduler.start()
        # 0.7.95: SQLite's releases, paced like the update checks
        # (ui/sqlite_updates.py); never while a job or a maintenance action runs.
        self._sqlite_monitor: DesktopSqliteMonitor = DesktopSqliteMonitor(
            self,
            updates=SqliteUpdates(
                store=SqliteUpdateStateStore(
                    None
                    if update_state_path is None
                    else update_state_path.parent / SQLITE_UPDATE_STATE_FILE_NAME
                ),
                folder=self._sqlite_folder,
            ),
            settings=lambda: self._user_settings,
            busy=lambda: self._safe_mode or self._has_active_job(),
        )
        self._sqlite_monitor.setObjectName("sqliteUpdateMonitor")
        self._sqlite_monitor.changed.connect(self.maintenance_controller.on_sqlite_check_changed)
        self.maintenance_controller.refresh_sqlite_status()
        if (
            update_state_path is not None
            and self._sqlite_folder is not None
            and not self._safe_mode
        ):
            self._sqlite_monitor.start()
        self._window_constructed = True
        QTimer.singleShot(0, self, self.maintenance_controller.refresh_unused_restore_copies)
        # 0.8.33: Settings > Appearance & diagnostics > Responsiveness monitor.
        self.responsiveness_monitor: ResponsivenessMonitor | None = None
        self.apply_responsiveness_monitor()
        self._release_collector = collect_for_window(self) if defer_startup_work else None
        if defer_startup_work:
            QTimer.singleShot(2_000, self, self.install_offers.on_startup)
            QTimer.singleShot(4_000, self, self.install_offers.check_earlier_commands)
            QTimer.singleShot(
                self._PENDING_GEOMETRY_DELAY_MS, self, lambda: pending_geometry(self).start()
            )
            QTimer.singleShot(self._LAZY_MODULES_DELAY_MS, self, self.lazy_pages.load_ahead)
            QTimer.singleShot(
                self._LAZY_PREBUILD_DELAY_MS, self, self.lazy_pages.prebuild_after_start_up
            )
            QTimer.singleShot(
                self._FAILURE_MESSAGES_DELAY_MS, self, self.shell.arm_failure_messages
            )
            # 0.8.63: the recovery folder's start-up count (ui/recovery_count.py), so the first
            # Apply after a start finds its figures instead of waiting for a whole count.
            QTimer.singleShot(
                RECOVERY_COUNT_START_DELAY_MS, self, self.backup_controls.start_recovery_count
            )
            # 0.8.64: Plex plays for the Genre explorer, read again when over a day old
            # (ui/plex_plays_freshness.py), once start-up has settled.
            from beatneat.ui.plex_plays_freshness import START_DELAY_MS, start_freshness

            QTimer.singleShot(START_DELAY_MS, self, lambda: start_freshness(self))
            # A theme or Text size switch lays the hidden pages out again.
            window_restyler(self).finished.connect(lambda: pending_geometry(self).start())
        if getattr(self, "_summary_due_after_construction", False):
            self._summary_due_after_construction: bool = False
            self.library_page.refresh_summary()
        if self._after_construction:
            QTimer.singleShot(0, self, self._start_work_after_construction)
        QTimer.singleShot(0, self, self.artwork_apply_controller.resume_confirmed_cover_writes)
        self._database_writer_changed.connect(
            self.artwork_apply_controller.resume_confirmed_cover_writes
        )

    def apply_responsiveness_monitor(self) -> None:
        """Start, stop or re-tune the responsiveness monitor from the settings (0.8.33).

        Only the desktop application watches (``defer_startup_work``, with a Logs folder);
        the log is ``responsiveness.jsonl`` beside the diagnostic log.
        """

        settings = self._user_settings
        monitor = self.responsiveness_monitor
        log_path = self._diagnostics_log_path
        if (
            not settings.responsiveness_monitor_enabled
            or log_path is None
            or not self._defer_startup_work
        ):
            if monitor is not None:
                monitor.stop()
            return
        threshold = settings.responsiveness_monitor_threshold_ms
        if monitor is None:
            monitor = self.responsiveness_monitor = ResponsivenessMonitor(
                log_path.parent, threshold_ms=threshold, parent=self
            )
        monitor.set_threshold(threshold)
        monitor.start()

    def _when_constructed(self, start: Callable[[], None]) -> None:
        """Run ``start`` now, or on the first event-loop turn after the window is built."""

        if self._window_constructed:
            start()
        else:
            self._after_construction.append(start)

    @Slot()
    def _start_work_after_construction(self) -> None:
        queued, self._after_construction = self._after_construction, []
        for start in queued:
            if not self._background_task_cancellation.is_cancelled():
                start()

    # 0.7.74: the three restart-safe Undo receipts count their changes, so a restore that ran
    # in the background never replaces a receipt a write or an Undo set (or cleared) meanwhile.
    def _receipt_changed(self, kind: str) -> None:
        changes: dict[str, int] = self.__dict__.setdefault("_undo_receipt_changes", {})
        changes[kind] = changes.get(kind, 0) + 1

    def _receipt_change_count(self, kind: str) -> int:
        changes: dict[str, int] = self.__dict__.get("_undo_receipt_changes", {})
        return changes.get(kind, 0)

    @property
    def _last_artwork_receipt(self) -> ArtworkMutationReceipt | None:
        return cast(ArtworkMutationReceipt | None, self.__dict__.get("_artwork_receipt_value"))

    @_last_artwork_receipt.setter
    def _last_artwork_receipt(self, receipt: ArtworkMutationReceipt | None) -> None:
        self.__dict__["_artwork_receipt_value"] = receipt
        self._receipt_changed("artwork")

    @property
    def _last_file_receipt(self) -> MetadataMutationReceipt | None:
        return cast(MetadataMutationReceipt | None, self.__dict__.get("_file_receipt_value"))

    @_last_file_receipt.setter
    def _last_file_receipt(self, receipt: MetadataMutationReceipt | None) -> None:
        self.__dict__["_file_receipt_value"] = receipt
        self._receipt_changed("file")

    @property
    def _last_bulk_file_receipt(self) -> BulkMetadataMutationReceipt | None:
        return cast(BulkMetadataMutationReceipt | None, self.__dict__.get("_bulk_receipt_value"))

    @_last_bulk_file_receipt.setter
    def _last_bulk_file_receipt(self, receipt: BulkMetadataMutationReceipt | None) -> None:
        self.__dict__["_bulk_receipt_value"] = receipt
        self._receipt_changed("bulk")

    def set_safe_mode(self, enabled: bool) -> None:
        """Apply a session-only fail-closed mode without changing persisted preferences."""
        self._safe_mode = enabled
        if hasattr(self, "settings_controls"):
            self.settings_controls.refresh_program_controls()
        if hasattr(self, "assistant"):
            # Safe Mode sends nothing: the Assistant shows why instead of its input.
            self.assistant.refresh()
        if hasattr(self, "maintenance_controller"):
            self.maintenance_controller.refresh_acoustid_link_control()
        if not enabled:
            return
        self.writer_lease_controller.refresh_window_title()
        self.status_label.setText(words.ACTIVITY_STRIP_SAFE())
        self.status_label.setProperty("tone", "neutral")
        if hasattr(self.settings_controls, "safe_mode_status"):
            self.settings_controls.safe_mode_status.setText(
                "Safe Mode active · network, automatic processing, and media writes are disabled."
            )
            self.settings_controls.safe_mode_status.setProperty("tone", "neutral")
        if hasattr(self.settings_controls, "check_updates_button"):
            self.settings_controls.check_updates_button.setEnabled(False)
        if hasattr(self, "_update_scheduler"):
            # 0.7.72: no scheduled update check in Safe Mode.
            self._update_scheduler.stop()
            self.settings_controls.update_check_status.setText(
                "Update checks are off in Safe Mode; nothing is checked or installed."
            )
        if hasattr(self, "_sqlite_monitor"):
            # 0.7.95: no SQLite check or update in Safe Mode either.
            self._sqlite_monitor.stop()
        if hasattr(self.settings_controls, "check_sqlite_button"):
            self.settings_controls.check_sqlite_button.setEnabled(False)
        if hasattr(self.settings_controls, "plex_test_button"):
            self.settings_controls.plex_test_button.setEnabled(False)
        if hasattr(self.settings_controls, "import_settings_profile_button"):
            self.settings_controls.import_settings_profile_button.setEnabled(False)
            self.settings_controls.import_settings_profile_button.setToolTip(
                "Settings imports are disabled because Safe Mode cannot replace saved preferences."
            )
        save_settings_button = self.findChild(QPushButton, "saveSettingsButton")
        if save_settings_button is not None:
            save_settings_button.setEnabled(False)
            save_settings_button.setToolTip(
                "Safe Mode uses session-only overrides and cannot replace saved preferences."
            )
        if hasattr(self, "settings_workspace"):
            self.settings_workspace.set_read_only(True)
        # 0.8.64 (owner, T1019b): Safe Mode offers no key storage; each key's buttons say why,
        # those built later too (a Settings group's editors are built when first shown).
        lock_key_controls(self, SAFE_MODE_KEY_REASON)
        if hasattr(self, "settings_workspace") and not self._key_controls_locked:
            self._key_controls_locked = True
            self.settings_workspace.deferred_editors_ready.connect(
                lambda root: lock_key_controls(root, SAFE_MODE_KEY_REASON)
            )
        self.review_selection_controller.update_file_write_actions()
        self.artwork_lookup_controller.update_artwork_write_actions()
        self.look_alikes_controller.refresh_page()

    def show_startup_recovery_notice(self, notice: SessionRecoveryNotice) -> None:
        """Surface actionable crash evidence without reserving a permanent status bar."""

        if not notice.crash_report_available:
            return
        # 0.8.15: a banner with Show crash report (Settings > Updates and diagnostics).
        self.banners.crash_report()

    def show_startup_notice(self, title: str, message: str, *, warning: bool) -> None:
        """A notice no click asked for (0.8.15): a warning is a banner, the rest a completion
        message (``ui/window_banners.py``)."""

        self.banners.notice(title, message, warning=warning)

    def show_startup_health_notice(self, title: str, message: str) -> None:
        """A warning about the database's own state at startup (a scheduled restore or making
        the database smaller that needs attention): a banner Home's Configuration and health
        lists, left out on Library and Review (0.8.61)."""

        self.banners.notice(title, message, warning=True, health_notice=True)

    def _show_notice_box(self, title: str, message: str, *, warning: bool, name: str = "") -> None:
        """A non-modal box answering the user's own click (a refusal of what they started)."""

        icon = QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Information
        box = show_notice("box", icon, title, message, parent=self)
        if name:
            box.setObjectName(name)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.setModal(False)
        self._operation_message_boxes.add(box)
        box.finished.connect(
            lambda _result, current=box: self._operation_message_boxes.discard(current)
        )
        box.open()

    @property
    def database_writer_state(self) -> DesktopWriterState:
        """``ready`` without a lease (tests, embedders): such a window writes as before."""

        writer = self.writer_lease_controller._database_writer
        return "ready" if writer is None else writer.state

    def _show_audio_integrity_status(self, text: str) -> None:
        self.library_page.audio_integrity_status.setText(text)
        self.library_page.audio_integrity_status.show()

    def inspect_transaction_recovery_in_background(self) -> None:
        """Startup: inspect the transactions that need attention off the GUI thread (0.7.74).

        The desktop application inspected them before it built the window (reading the
        journals and checking the files of each recovery-required entry on the share). The
        same notice now opens when the inspection finds any; nothing is changed either way.
        """

        session_factory = self._session_factory

        def inspect(_progress: object) -> RecoveryAttentionReport:
            return RecoveryAttentionService(
                file_store=FileTransactionEventStore(session_factory),
                artwork_store=ArtworkTransactionEventStore(session_factory),
                bulk_store=BulkFileTransactionEventStore(session_factory),
                duplicate_recovery_store=DuplicateRecoveryEventStore(session_factory),
            ).inspect()

        self._recovery_attention_runner.start("recovery_attention", inspect)

    def check_rolled_back_approvals(self) -> None:
        """0.8.63: count, off the GUI thread and from the database alone, the approvals a failed
        Apply marked as used although it put the files back; a notice offers the tool."""

        from beatneat.automation.rolled_back_approval_operations import (
            RolledBackApprovalOperations,
        )

        session_factory = self._session_factory

        def read(_progress: object) -> dict[str, Any]:
            return RolledBackApprovalOperations(session_factory).notice()

        self._rolled_back_approvals_runner.start("rolled_back_approvals", read)

    @Slot(str, object)
    def _on_rolled_back_approvals_read(self, _phase: str, notice: object) -> None:
        if isinstance(notice, dict):
            self.banners.rolled_back_approvals(notice, self.open_rolled_back_approvals)

    def open_rolled_back_approvals(self) -> None:
        """The banner promises to show the files straight away."""

        self.open_earlier_tool("rolled_back_approvals", audit=True)

    def open_earlier_tool(self, key: str, *, audit: bool = False, library: bool = False) -> None:
        """Open Activity or Review directly. Only Library's links inherit its selection."""
        from beatneat.ui.selection_tools import for_tracks
        from beatneat.ui.tool_catalog import ADAPTERS

        def show(paths: tuple[Path, ...]) -> None:
            self.lazy_pages.ensure(Workspace.TOOLS)
            self.tools_workspace.open_tool(
                key,
                origin=self.tools_wiring.tool_origin(),
                adapter=for_tracks(ADAPTERS[key], paths) if paths else None,
                filters={"target": "selected"} if paths else None,
                audit_on_open=audit,
            )

        selection = self.library_actions_controller
        if library and (snapshot := selection.large_selection()) is not None:
            self.track_menu_controller._with_paths(snapshot, show)
        else:
            show(selection.selected_inventory_paths() if library else ())

    @Slot(str, object)
    def _on_transaction_recovery_inspected(self, _phase: str, report: object) -> None:
        if isinstance(report, RecoveryAttentionReport):
            if report.total:
                self.show_transaction_recovery_notice(report)
            # 0.8.9: Activity's interrupted-changes banner follows the same report.
            if hasattr(self, "activity_controller"):
                self.activity_controller.set_recovery(report)

    def show_transaction_recovery_notice(self, report: RecoveryAttentionReport) -> None:
        """Connect the startup warning directly to its exact current History rows."""

        self.history_controller.render_recovery_attention(report)
        # 0.8.15: a banner with Open in Activity; 0.8.61: it names the files and opens Check
        # and resolve first (Home's Configuration and health lists it with the same button).
        self.banners.recovery_attention(
            report, self._open_recovery_attention_history, self._check_recovery_entries
        )

    @Slot()
    def _check_recovery_entries(self) -> None:
        self.open_recovery_check()

    def open_recovery_check(
        self, operation_ids: Sequence[str] | None = None, *, start: int = 0
    ) -> RecoveryCheckDialog | None:
        """0.8.61: Check and resolve for these recovery entries (default: every entry the
        recovery list shows now, the ones needing attention first)."""

        if operation_ids is None:
            operation_ids = self.history_controller.recovery_entry_ids()
        ids = list(dict.fromkeys(operation_ids))
        if not ids:
            return None
        previous = getattr(self, "recovery_check_dialog", None)
        if isinstance(previous, RecoveryCheckDialog):
            previous.close()
        dialog = RecoveryCheckDialog(
            self,
            ids,
            start=start,
            on_changed=self.history_controller.after_recovery_resolution,
            open_in_review=self.history_controller.open_paths_in_review,
        )
        self.recovery_check_dialog = dialog
        dialog.open()
        dialog.start_check()
        return dialog

    @Slot()
    def _open_recovery_attention_history(self) -> None:
        # 0.8.9: Activity's journal holds the recovery list (the former History tab).
        self.navigation.setCurrentRow(Workspace.ACTIVITY)
        self.history_controller.reload_recovery_attention_history()
        self.activity_workspace.show_journal()
        self.history_controller.history_tabs.setCurrentWidget(
            self.history_controller.history_workspace.recovery_attention_tab
        )
        self.history_controller.recovery_attention_table.setFocus()

    def resume_recovered_jobs(self, recovered_count: int) -> None:
        """Resume only opted-in local work; otherwise leave recovered rows visibly queued."""
        if recovered_count < 1:
            return
        if self._user_settings.automatic_fingerprinting and not self._safe_mode:
            self._automatic_fingerprint_cycle = True
            QTimer.singleShot(0, self.fingerprint_controller.start_next_automatic_fingerprint_batch)
            self.status_label.setText(words.ACTIVITY_STRIP_RECOVERED(n=recovered_count))
            return
        self.status_label.setText(words.ACTIVITY_STRIP_RETRY(n=recovered_count))

    # ---- 0.7.88 (part A): the library coverage (application/library_coverage.py) ----------

    # -- 0.7.71 (part C): reviewer decisions and the cover-only write -------------------------
    # The views live in ui/reviewer_decisions.py and ui/cover_only_dialog.py; these methods
    # hand them the Review and Library selections and refresh the window after a change.

    # -- the Assistant side panel -------------------------------------------------------------

    def _create_ui_automation_service(self) -> AutomationService:
        bind = self._session_factory.kw.get("bind")
        if bind is None:
            raise RuntimeError("The application database is unavailable.")
        platform_paths = AppPaths.from_platform()
        database_path = database_path_of(self._session_factory) or platform_paths.database_path
        paths_config = AppPaths(
            data_dir=database_path.parent,
            cache_dir=self._cache_dir if self._cache_dir is not None else platform_paths.cache_dir,
            log_dir=(
                self._diagnostics_log_path.parent
                if self._diagnostics_log_path is not None
                else platform_paths.log_dir
            ),
            database_path=database_path,
        )
        # The desktop startup has loaded the module before the window appears.
        from beatneat.automation.service import AutomationService

        service = AutomationService(
            paths=paths_config,
            engine=bind,
            session_factory=self._session_factory,
        )
        # 0.8.15: derived rows (remembered file checks, cover facts) only while this
        # window may write.
        # 0.8.61: and never once the window is closing (its lease is released after), so a
        # run of this service (Check matched tracks against MusicBrainz) stores nothing then.
        service.derived_writes_gate = lambda: (
            not self._safe_mode
            and self.database_writer_state == "ready"
            and not self.__dict__.get("_components_shut_down", False)
        )
        writer = self.writer_lease_controller._database_writer
        if writer is not None:
            service.writer_lease = writer.automation_lease
        self.local_run_managers().add(service.operation_runs)
        return service

    def local_run_managers(self) -> LocalRunManagers:
        """0.8.62: the run managers of this window's own automation services, whose runs
        closing the window always pauses (``ui/close_policy.py``)."""

        managers = self.__dict__.get("_local_run_managers")
        if not isinstance(managers, LocalRunManagers):
            managers = LocalRunManagers()
            self.__dict__["_local_run_managers"] = managers
        return managers

    def apply_close_policy(self) -> CloseReport:
        """0.8.62: the close is allowed: pause this window's own operation runs (always) and
        apply "When you close the window during a server job" to the server runs it started or
        continued (once; ``ui/close_policy.py``)."""

        done = self.__dict__.get("_close_policy_report")
        if isinstance(done, CloseReport):
            return done
        # 0.8.64: the overnight measurement stops looking first, so the pause below is never
        # taken for the user's (the server that takes the writer back continues it at once).
        self.__dict__["_overnight_measure_stopped"] = True
        overnight = self.__dict__.get("_overnight_measure_monitor")
        # 0.9.7: the background playlist tag read's look stops too, for the same reason.
        self.__dict__["_playlist_tag_catch_up_stopped"] = True
        playlist_tags = self.__dict__.get("_playlist_tag_catch_up_monitor")
        # 0.9.11: the look for new songs of the Sound workshop too.
        self.__dict__["_sound_new_songs_stopped"] = True
        new_songs = self.__dict__.get("_sound_new_songs_monitor")
        # 0.9.12: and the look for the nightly playlist copies.
        self.__dict__["_playlist_copies_stopped"] = True
        copies = self.__dict__.get("_playlist_copies_monitor")
        choice = self._user_settings.server_job_on_window_close
        managers = self.local_run_managers().managers()
        # 0.9.11: writing is given back only once no change of this window runs any more.
        writer = self.writer_lease_controller._database_writer
        deadline = desktop_end.begin_waiting(self)

        def pause() -> CloseReport:
            if overnight is not None:
                overnight.stop(timeout=2.0)
            if playlist_tags is not None:
                playlist_tags.stop(timeout=2.0)
            if new_songs is not None:
                new_songs.stop(timeout=2.0)
            if copies is not None:
                copies.stop(timeout=2.0)
            return apply_close_policy(choice, managers, writer=writer, deadline=deadline)

        report = wait_for_pause(
            self, pause, lambda: desktop_end.waiting_words(self, managers, writer)
        )
        self.__dict__["_close_policy_report"] = report
        return report

    def queue_media_server_refresh(self, receipt_ids: Sequence[str]) -> None:
        """Offer projected desktop write receipts to the shared refresh service."""
        if not receipt_ids or self._safe_mode or getattr(self, "_components_shut_down", False):
            return
        from beatneat.application.media_server_refresh import media_servers_enabled

        if not media_servers_enabled(self._user_settings):
            return
        from beatneat.ui.media_server_follow_up import DesktopMediaServerFollowUp

        follow_up = getattr(self, "_media_server_follow_up", None)
        if follow_up is None:
            follow_up = DesktopMediaServerFollowUp(
                self,
                self._session_factory,
                self.shell.announce,
                reported=self.shell.refresh_media_server_needs,
            )
            self._media_server_follow_up = follow_up
        follow_up.enqueue(receipt_ids)

    def report_media_server_refresh(self, report: object) -> None:
        if report is not None and not getattr(self, "_components_shut_down", False):
            from beatneat.ui.media_server_follow_up import report_media_server_follow_up

            report_media_server_follow_up(report, self.shell.announce)

    def _queue_live_list_refresh(
        self,
        path: Path,
        *,
        review: bool = False,
        duplicates: bool = False,
        research: bool = False,
        history: bool = False,
    ) -> None:
        """Coalesce persisted per-file changes into stable, visible list updates."""

        if self._close_committed or getattr(self, "_components_shut_down", False):
            return
        self._live_list_refresh_paths.add(Path(path))
        if review:
            self._live_list_refresh_surfaces.add("review")
        if duplicates:
            self._live_list_refresh_surfaces.add("duplicates")
        if research:
            self._live_list_refresh_surfaces.add("research")
        if history:
            self._live_list_refresh_surfaces.add("history")
        if not self._live_list_refresh_timer.isActive():
            self._live_list_refresh_timer.start()

    @Slot()
    def _flush_live_list_refreshes(self) -> None:
        """Refresh changed rows once per event-loop burst without reordering the Library."""

        if self._close_committed or getattr(self, "_components_shut_down", False):
            return
        paths = tuple(self._live_list_refresh_paths)
        surfaces = frozenset(self._live_list_refresh_surfaces)
        if "duplicates" in surfaces:
            self.look_alikes_controller.library_changed()
        self._live_list_refresh_paths.clear()
        self._live_list_refresh_surfaces.clear()

        # Refreshing records in place keeps the current SQL sort position, selection, and
        # scroll location stable while a batch runs. Terminal handlers still perform one
        # full reload so filters and ordering become exact after the job completes.
        self.inventory_model.refresh_records(paths)

        visible_workspace = self.navigation.currentRow()
        if visible_workspace == Workspace.REVIEW and "review" in surfaces:
            if self._defer_startup_work:
                # 0.7.80: one read at a time while the batch runs (each took ~11 s on the GUI
                # thread with production's queue); the terminal handler's refresh is exact.
                self.review_queue_controller.reload_review_queue_in_background()
            else:
                self.review_queue_controller.reload_review_queue()
        elif visible_workspace == 3 and "history" in surfaces:
            self.history_controller.reload_all_history()
        elif visible_workspace == 4 and "research" in surfaces:
            self.identification_controller.read_finished_tracks()

    @Slot()
    def cancel_scan(self) -> None:
        """Request cooperative cancellation of the active scan."""
        queued_processing = len(self._pending_library_processing_batches)
        self._pending_library_processing_batches.clear()
        if queued_processing:
            self.library_processing_controller.update_background_queue_status()
        if self.scan_controller.job.cancellation is not None:
            self.scan_controller.job.cancellation.request_cancel()
        if self.fingerprint_controller.job.cancellation is not None:
            self.fingerprint_controller.job.cancellation.request_cancel()
        if self._identification_cancellation is not None:
            self._identification_cancellation.request_cancel()
        if self.audio_tools_controller.integrity_job.cancellation is not None:
            self.audio_tools_controller.integrity_job.cancellation.request_cancel()
        if self._library_processing_cancellation is not None:
            self._library_processing_cancellation.request_cancel()
            self._library_processing_status_suspended = True
            self.library_processing_controller._library_processing_eta_timer.stop()
        if self.full_auto_controller.job.cancellation is not None:
            self.full_auto_controller.job.cancellation.request_cancel()
        if self._exact_duplicate_cancellation is not None:
            self._exact_duplicate_cancellation.request_cancel()
        if self._cover_art_cancellation is not None:
            self._cover_art_cancel_reason = "manual"
            self._cover_art_cancellation.request_cancel()
        if self._plex_sync_cancellation is not None:
            self._plex_sync_cancellation.request_cancel()
        self.cancel_button.setEnabled(False)
        if self._plex_sync_cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_PLEX())
        elif self._cover_art_cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_ART())
            self.review_page.cover_art_metadata_status.setText(
                "Cancelling artwork search; discovered previews remain visible."
            )
        elif self.full_auto_controller.job.cancellation is not None:
            self.status_label.setText(
                words.ACTIVITY_STRIP_CANCEL_BATCHES()
                if self._library_processing_cancellation is not None
                else words.ACTIVITY_STRIP_CANCEL_AUTO()
            )
        elif self._library_processing_cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_PROCESSING())
        elif self.audio_tools_controller.integrity_job.cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_INTEGRITY())
            self.library_page.audio_integrity_status.setText("Cancelling the integrity check…")
        elif self._exact_duplicate_cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_BYTES())
        elif self._identification_cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_IDENTIFY())
            self._identification_pause_requested = False
            self.library_workspace.set_identification_activity(
                "Cancelling the active provider request; completed results remain saved.",
                active=True,
            )
            self.library_page.pause_identification_button.setEnabled(False)
            self.library_page.cancel_identification_button.setEnabled(False)
        elif self.fingerprint_controller.job.cancellation is not None:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_FINGERPRINT())
        else:
            self.status_label.setText(words.ACTIVITY_STRIP_CANCEL_FILE())

    @staticmethod
    def _plex_configuration_signature(
        settings: UserSettings,
    ) -> tuple[str, str, str, str, str]:
        return plex_configuration_signature(settings)

    def _has_active_job(
        self,
        *,
        ignore_identification: bool = False,
        ignore_library_processing: bool = False,
        ignore_full_auto: bool = False,
        ignore_cover_discovery: bool = False,
        ignore_automatic_plex: bool = False,
    ) -> bool:
        return (
            self._blocking_job_key(
                ignore_identification=ignore_identification,
                ignore_library_processing=ignore_library_processing,
                ignore_full_auto=ignore_full_auto,
                ignore_cover_discovery=ignore_cover_discovery,
                ignore_automatic_plex=ignore_automatic_plex,
            )
            is not None
        )

    def _review_blocking_job(self) -> str | None:
        """Review checks the affected tracks separately. Cover discovery reads no files."""
        return self._blocking_job_key(
            ignore_identification=True,
            ignore_library_processing=True,
            ignore_automatic_plex=True,
            ignore_cover_discovery=True,
        )

    def _retry_after_job(self, key: str) -> str:
        """Name the actual conflict with the same translated caption as Activity."""
        if key == "duplicate_write":
            name = words.ACTIVITY_JOB_AUTO_DEDUPLICATE()
        elif key == "file_recovery":
            name = messages_review.FILE_RECOVERY()
        else:
            name = job_name(self.jobs_for(key)[0].label)
        return messages_review.RETRY_AFTER_JOB(job=name)

    def _blocking_job_key(
        self,
        *,
        ignore_identification: bool = False,
        ignore_library_processing: bool = False,
        ignore_full_auto: bool = False,
        ignore_cover_discovery: bool = False,
        ignore_automatic_plex: bool = False,
    ) -> str | None:
        """Return the first task that conflicts with the requested foreground action.

        Identification is media-read-only and snapshot-checked, so Review, artwork, duplicate,
        maintenance, and transaction actions may run beside it. Library pipeline jobs still treat
        identification as conflicting because they share inventory lifecycle state.

        ``ignore_cover_discovery`` (0.8.36, part RA): the selected proposal's automatic cover
        search only reads from the cover providers, never a file, and its result is dropped once
        the rows change; Rename and the Undo routes run beside it. They were refused while it ran,
        and the click was lost (it starts each time a Review row is selected, so right after a
        write's short refresh). Review can also ignore the automatic Plex follow-up for
        a verified write. A manual Plex operation still has the usual conflict check.
        """

        ignored = {
            key
            for key, ignore in (
                ("identification", ignore_identification),
                # Until the worker knows its paths, disjointness cannot be established.
                (
                    "library_processing",
                    ignore_library_processing
                    and not self.library_processing_controller.preparing_inventory,
                ),
                ("full_auto", ignore_full_auto),
                (
                    "plex_sync",
                    ignore_automatic_plex and self.plex_sync_controller.automatic_followup_running,
                ),
                (
                    "cover_art",
                    ignore_cover_discovery and self._cover_art_operation == "discovery",
                ),
            )
            if ignore
        }
        # 0.8.34 (part SA): the controllers' jobs listed once, not once per job key.
        duplicates = getattr(self, "duplicates_controller", None)
        if duplicates is not None and duplicates.write_running():
            return "duplicate_write"
        # 0.8.67: Try again now on Home moves files, as any other write does.
        home_cards = getattr(getattr(self, "shell", None), "home_cards", None)
        if home_cards is not None and home_cards.recovering:
            return "file_recovery"
        threads: dict[str, QThread | None] = {}
        for job in self.controller_jobs():
            threads.setdefault(job.key, job.thread)
        return next(
            (
                key
                for key in self._CONFLICTING_JOBS
                if key not in ignored
                and (threads[key] if key in threads else getattr(self, f"_{key}_thread", None))
                is not None
            ),
            None,
        )

    def _active_background_processing_paths(self) -> frozenset[Path]:
        """Return exact tracks whose current read phase must not overlap a media write."""

        paths: set[Path] = set()
        if self._identification_thread is not None:
            paths.update(self._identification_active_paths)
            if self.identification_controller._identification_current_path is not None:
                paths.add(self.identification_controller._identification_current_path.absolute())
        if self._library_processing_thread is not None:
            paths.update(self._library_processing_active_paths)
            if self.library_processing_controller._library_processing_current_path is not None:
                paths.add(
                    self.library_processing_controller._library_processing_current_path.absolute()
                )
        if (
            self.full_auto_controller.job.thread is not None
            and self.full_auto_controller._full_auto_current_path is not None
        ):
            paths.add(self.full_auto_controller._full_auto_current_path.absolute())
        return frozenset(paths)

    def _background_processing_conflicts(self, paths: tuple[Path, ...]) -> bool:
        active = self._active_background_processing_paths()
        return bool(active) and any(path.absolute() in active for path in paths)

    def _provider_settings_ready(self) -> bool:
        return bool(
            self._user_settings.online_lookup_enabled
            and self._user_settings.acoustid_enabled
            and self._user_settings.musicbrainz_enabled
            and application_key_configured(self._user_settings.acoustid_credential_ref)
        )

    def _deep_research_settings_ready(self) -> bool:
        return bool(
            self._user_settings.online_lookup_enabled and self._user_settings.musicbrainz_enabled
        )

    def _reject_start_while_busy(self) -> bool:
        blocking = self._blocking_job_key()
        if blocking is None:
            return False
        message = waits_for(blocking)
        self.status_label.setText(message)
        self.status_label.setToolTip(message)
        self.library_actions_controller.update_library_actions()
        return True

    def _adopt_parentless_objects(self) -> int:
        """Parent the window's parentless, Python-owned widgets and models to the window.

        A Qt object held only by Python is deleted when its wrapper is freed. After the window is
        deleted its wrappers are cyclic garbage, and Python's collector runs in whichever thread
        allocates when its threshold trips: a worker thread deleting a widget crashes later on
        the GUI thread. As children of the window they are deleted with it, by Qt, here. Returns
        how many were adopted (the objects the window and its controllers hold; components parent
        theirs).
        """

        adopted = 0
        holders: list[object] = [self, *self.window_controllers()]
        for holder in holders:
            for value in list(vars(holder).values()):
                if (
                    isinstance(value, (QWidget, QAbstractItemModel))
                    and value is not self
                    and shiboken6.isValid(value)
                    and shiboken6.ownedByPython(value)
                    and value.parent() is None
                    and value.thread() == self.thread()
                ):
                    value.setParent(self)
                    adopted += 1
        return adopted

    def controller_jobs(self) -> list[WindowJob[Any]]:
        """The background jobs the window's controllers run (``JobController.jobs``)."""

        return [
            job
            for controller in self.window_controllers()
            if isinstance(controller, JobController)
            for job in controller.jobs()
        ]

    def register_tool_job(self, job: WindowJob[Any], bar: QWidget | None = None) -> None:
        """A tool window's long job (the genre repair, 0.8.22; 0.8.23 every tool window)
        joins the activity strip, whose Pause, Continue and Cancel act on it like a controller's,
        and its window's own bar (``bar``) follows the strip's timer."""

        # One job per tool: a window opened again replaces the one it had before.
        jobs: list[WindowJob[Any]] = [
            item for item in self.__dict__.get("_tool_jobs", []) if item.key != job.key
        ]
        jobs.append(job)
        self.__dict__["_tool_jobs"] = jobs
        if bar is None and isinstance(job.bar, QWidget):
            bar = job.bar
        if bar is not None:
            bars: list[QWidget] = [
                item
                for item in self.__dict__.get("_tool_bars", [])
                if shiboken6.isValid(item) and item.objectName() != bar.objectName()
            ]
            bars.append(bar)
            self.__dict__["_tool_bars"] = bars

    def tool_bars(self) -> list[QWidget]:
        """The tool windows' own job bars (``register_tool_job``)."""

        return [bar for bar in self.__dict__.get("_tool_bars", ()) if shiboken6.isValid(bar)]

    def tool_jobs(self) -> list[WindowJob[Any]]:
        """The tool windows' jobs (``register_tool_job``)."""

        return list(self.__dict__.get("_tool_jobs", ()))

    def jobs_for(self, *keys: str) -> list[WindowJob[Any]]:
        """The controllers' jobs named ``keys``, in that order (0.8.22: a place's job
        controls act on its own jobs)."""

        by_key = {job.key: job for job in self.controller_jobs()}
        return [by_key[key] for key in keys if key in by_key]

    def job_thread(self, key: str) -> QThread | None:
        """The running thread of the job ``key`` (``fingerprint``, ``scan``, ``cover_art``...):
        a controller's job, or one the window still holds (its ``_<key>_thread``)."""

        for job in self.controller_jobs():
            if job.key == key:
                return job.thread
        return cast(QThread | None, getattr(self, f"_{key}_thread", None))

    def window_controllers(self) -> list[WindowController]:
        """The controllers of the window's moved groups (docs/developer/main-window-map.md).

        0.8.34 (part SA): the controllers registered themselves (``WindowController``); a
        ``findChildren`` per call ran about 150 times per Review queue arrival."""

        return [
            child
            for child in registered_controllers(self)
            if shiboken6.isValid(child) and child.parent() is self
        ]

    def first_data_reads(self) -> tuple[tuple[str, bool], ...]:
        """The reads the window needs before it is usable, each with whether it has arrived
        (0.8.64): the first page of the Library's tracks and, when the window opens on Home,
        Home's library summary. The desktop's start waits for them (bounded) before it shows
        the window, with their progress on the start-up window."""

        reads: list[tuple[str, bool]] = []
        shell = self.__dict__.get("shell")
        home = shell.first_home_read() if shell is not None else None
        if home is not None:
            reads.append(("Home's library summary", home))
        model = self.__dict__.get("inventory_model")
        if model is not None:
            reads.append(("the Library's first page of tracks", not model.reloading))
        return tuple(reads)

    def release_after_stopped_build(self) -> int:
        """End or set aside the threads of a window whose build stopped part-way (the start was
        cancelled) and return how many still run (0.8.64). A part not built yet is skipped: its
        threads never started; every thread a built part started is found as a closed window's
        are."""

        try:
            self._release_background_threads()
        except Exception:  # a part the stopped build never reached
            workers = [
                runner.worker
                for runner in self.findChildren(TaskRunner)
                if shiboken6.isValid(runner) and runner.worker is not None
            ]
            thread_lifetime.release_threads_before_destruction(
                self,
                cancellations=[],
                workers=workers,
                wait_ms=self._DESTRUCTION_THREAD_WAIT_MS,
            )
        return thread_lifetime.running_detached_threads()

    def _release_background_threads(self) -> dict[str, int]:
        """Cancel every job, wait a bounded time for its thread, detach any still running.

        ``closeEvent`` refuses to close while a job runs, but a window can still be deleted
        without a successful close (``deleteLater`` after an ignored close, as pytest-qt does);
        deleting a still-running ``QThread`` child would abort the process (0.7.44).
        """

        if getattr(self, "_cover_art_cancellation", None) is not None:
            self._cover_art_cancel_reason = "closing"
        # 0.8.14: deleted without a close, the components stop as a close stops them: their
        # reads deliver nowhere, their timers stop, a running cover facts read is told to stop.
        self._shut_down_components()
        # And the window's parentless Qt objects become its children, so Qt deletes them with
        # it, here on the GUI thread; left to Python, the cyclic collector freed them in
        # whichever thread allocated next (a worker's), which crashed Linux CI (0.8.14 qt-3).
        self._adopt_parentless_objects()
        cancellations: list[object] = [
            value
            for name, value in vars(self).items()
            if name.endswith("_cancellation") and value is not None
        ]
        workers: list[object] = [
            value
            for name, value in vars(self).items()
            if name.endswith("_worker") and value is not None
        ]
        # The jobs the window's controllers run (ui/window_jobs.py): asked, not scanned.
        for job in self.controller_jobs():
            if job.cancellation is not None:
                cancellations.append(job.cancellation)
            if job.worker is not None:
                workers.append(job.worker)
        # 0.7.74: the background tasks' workers too (backup usage, cache, Review, Undo);
        # 0.8.14: every TaskRunner below the window, not only the window's own (Home's read, the
        # Albums view's reads and thumbnail lanes, Tools' badges, the cover facts window): a
        # thread that outlives the wait is detached with its worker parked, never deleted here.
        workers.extend(
            runner.worker
            for runner in self.findChildren(TaskRunner)
            if shiboken6.isValid(runner) and runner.worker is not None
        )
        return thread_lifetime.release_threads_before_destruction(
            self,
            cancellations=cancellations,
            workers=workers,
            wait_ms=self._DESTRUCTION_THREAD_WAIT_MS,
        )

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # 0.8.4 (part B): back in front, no Windows notification needs its icon any more.
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
            and hasattr(self, "shell")
        ):
            self.shell.window_activated()

    def _retry_list_layouts(self) -> None:
        retry_list_preferences(self._session_factory)

    @Slot(object, bool)
    def _list_layout_save_changed(self, factory: object, failed: bool) -> None:
        if factory is not self._session_factory:
            return
        self.status_label.layout_save_changed(failed)
        if hasattr(self, "activity_workspace"):
            self.activity_workspace.set_list_layout_save_failed(failed)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cooperatively stop an active worker before allowing Qt to destroy it."""
        if self.__dict__.get("_pausing_for_close"):
            event.ignore()
            return
        # 0.8.11: closing the window yourself (its close button, Alt+F4)
        # with unsaved settings asks first; a close by code (a finished job's) does not.
        spontaneous = getattr(event, "spontaneous", None)
        if (
            callable(spontaneous)
            and spontaneous()
            and not self.navigation_controller.confirm_close_with_unsaved_settings()
        ):
            event.ignore()
            return
        if self.install_offers.busy:
            self.status_label.setText(words.ACTIVITY_EXIT_SHORTCUTS())
            event.ignore()
            return
        # 0.8.22: every job is on the job base, so closing asks each controller's jobs
        # (the jobs with a closing status: a scan, a research run, a write ...).
        previews: list[WindowJob[Any]] = []
        for job in self.controller_jobs():
            if job.abandon_before_confirmation is not None:
                previews.append(job)
                continue
            if self._refuse_close_for(job, event):
                return
        # 0.8.67: Try again now on Home finishes the song it is at, then the window closes.
        home_cards = getattr(getattr(self, "shell", None), "home_cards", None)
        if home_cards is not None and home_cards.recovering:
            home_cards.stop_recovery()
            self._close_after_scan = True
            self.status_label.setText(words.ACTIVITY_EXIT_INTERRUPTED())
            event.ignore()
            return
        # 0.8.10: a removal or restore of duplicate copies finishes first.
        if hasattr(self, "duplicates_controller") and self.duplicates_controller.write_running():
            self.status_label.setText(words.ACTIVITY_EXIT_DUPLICATES())
            event.ignore()
            return
        # 0.8.17: the Albums view's cover write finishes first too.
        albums = self.__dict__.get("albums_controller")
        if albums is not None and albums.writing:
            self.status_label.setText(words.ACTIVITY_EXIT_COVERS())
            event.ignore()
            return
        # 0.8.9: a tool's write or an Activity Undo of a tool's write finishes first.
        if hasattr(self, "tools_workspace") and self.tools_workspace.writing:
            self.status_label.setText(words.ACTIVITY_EXIT_TOOL())
            event.ignore()
            return
        if hasattr(self, "activity_controller") and self.activity_controller.busy:
            self.status_label.setText(words.ACTIVITY_EXIT_UNDO())
            event.ignore()
            return
        # 0.8.59: a hand-over to the automation server that has started finishes first (it
        # takes at most about a minute; a wait for this window's work just ends).
        if self.writer_lease_controller.handover_running():
            self.status_label.setText(words.ACTIVITY_EXIT_HANDOVER())
            event.ignore()
            return
        # 0.8.62: one policy for every job this window started: its own runs pause at their
        # safe point (always), and its server jobs follow "When you close the window during a
        # server job" (keep running there, or pause). The window's own jobs paused above.
        if self.review_apply_controller.recording_queued_server_approval():
            self._close_after_scan = True
            self.status_label.setText(words.ACTIVITY_EXIT_APPROVAL())
            event.ignore()
            return
        # Giving up a preview detaches its worker. Do so only once the other
        # close checks agree. Full Auto can cross into a write while we ask,
        # so check its locked boundary before the read-only previews.
        for job in sorted(previews, key=lambda item: item.key != "full_auto"):
            if self._refuse_close_for(job, event):
                return
        # 0.9.7: the close is allowed. A server this window drained starts again now, on a
        # background thread, and the status line says so at once (it took about two seconds
        # on this thread, with no sign of life); the rest of the close runs meanwhile.
        # A slow close can process timers before component shutdown. Delayed Review
        # actions must already know that the window will not accept another write.
        self._close_committed = True
        queued_count = self.review_apply_controller.stop_queued_applies_for_close()
        self.writer_lease_controller.begin_close_handback()
        self.__dict__["_pausing_for_close"] = True
        try:
            self.apply_close_policy()
        finally:
            self.__dict__["_pausing_for_close"] = False
        self._close_after_scan = False
        cover_count = self.artwork_apply_controller.waiting_cover_count()
        messages = []
        if queued_count:
            messages.append(words.ACTIVITY_STRIP_APPROVED(n=queued_count))
        if cover_count:
            messages.append(words.ACTIVITY_STRIP_COVERS(n=cover_count))
        if messages:
            message = "\n".join(messages)
            self.status_label.setText(message)
            if callable(spontaneous) and spontaneous():
                show_notice("information", self, words.ACTIVITY_STRIP_WAITING_APPROVAL(), message)
        for behavior in self.findChildren(PersistentTableBehavior):
            behavior.flush()
        self._shut_down_components()
        self._layout_close_retry = retry_list_preferences(self._session_factory)
        # 0.8.36 (part RC): the shared worker processes end with the window, not at the
        # interpreter's exit (a work in progress was stopped above; a read still running works
        # its remaining items in this process).
        self.__dict__["_pausing_for_close"] = True
        try:
            wait_for_pause(self, _close_pools)
        finally:
            self.__dict__["_pausing_for_close"] = False
        super().closeEvent(event)
        if event.isAccepted() and self._release_collector is not None:
            self._release_collector()

    def _refuse_close_for(self, job: WindowJob[Any], event: QCloseEvent) -> bool:
        """Refuse the close while ``job`` runs: ask it to stop, say what closing waits for."""

        if job.closing_status is None or not job.running():
            return False
        if job.leave_unconfirmed_preview():
            return False
        if job.before_close is not None:
            job.before_close()
        if job.cancels_on_close:
            job.request_cancel()
        self._close_after_scan = True
        if job.disables_cancel_button:
            self.cancel_button.setEnabled(False)
        self.status_label.setText(closing_notice(job.closing_status))
        event.ignore()
        return True

    def _shut_down_components(self) -> None:
        """Stop every component's timers and reads and drop their later results (once).

        ``closeEvent`` calls it when the window closes; ``_release_background_threads`` calls it
        when the window is deleted without a close (``deleteLater`` after an ignored close, as
        pytest-qt and the window-lifetime tests do), so a deleted window keeps no timer, no read
        whose result could reach it and no application signal pointing into it either.
        """

        if getattr(self, "_components_shut_down", False):
            return
        self._components_shut_down = True
        self.lazy_pages.stop_building()
        # A closed window can outlive its database until Qt delivers deferred deletes.
        self._live_list_refresh_timer.stop()
        self._live_list_refresh_paths.clear()
        self._live_list_refresh_surfaces.clear()
        if guidance := self.__dict__.get("guidance"):
            guidance.stop_first_run()
        if surface := self.__dict__.get("job_surface_controller"):
            surface.save_review_keys_hint()
        if follow_up := self.__dict__.get("_media_server_follow_up"):
            follow_up.shutdown()
        # 0.8.64: the hourly check of Plex plays stops, and a running read between pages.
        if "_plex_plays_control" in self.__dict__:
            from beatneat.ui.plex_plays_freshness import stop_freshness

            stop_freshness(self)
        # 0.7.72: a scheduled update check never delays closing: it is cancelled and its thread
        # released (bounded wait, then detached by thread_lifetime).
        if hasattr(self, "_update_scheduler"):
            self._update_scheduler.shutdown()
        if hasattr(self, "_sqlite_monitor"):
            self._sqlite_monitor.shutdown()
        # 0.7.80: closing stops the window's wait for a take-over (the server keeps draining).
        if self._writer_takeover_cancellation is not None:
            self._writer_takeover_cancellation.request_cancel()
        # 0.8.5: closing stops Home's poll timer and removes the completion messages (each one
        # disconnects from the application's focusChanged); before this the shell's shutdown
        # was never called and a closed window kept both until it was deleted.
        if hasattr(self, "shell"):
            self.shell.shutdown()
        # 0.8.15: the banners' free-space check stops and every banner goes.
        if hasattr(self, "needs_you"):
            self.needs_you.shutdown()
        if hasattr(self, "banners"):
            self.banners.shutdown()
        # 0.8.5: Review's keys stop with the window.
        if hasattr(self, "review_keyboard"):
            self.review_keyboard.shutdown()
        # 0.8.10: the Duplicates controller's timer stops and later results are dropped.
        if hasattr(self, "duplicates_controller"):
            self.duplicates_controller.shutdown()
        # The Assistant: a running question is cancelled and its result dropped.
        if hasattr(self, "assistant"):
            self.assistant.shutdown()
        # 0.8.9: Activity's and Tools' reads still running deliver nowhere.
        if hasattr(self, "activity_controller"):
            self.activity_controller.shutdown()
        # 0.8.65 review: a chosen cover still downloading after its approval is not saved.
        if hasattr(self, "approval_cover_saves"):
            self.approval_cover_saves.shutdown()
        if hasattr(self, "tools_workspace"):
            self.tools_workspace.shutdown()
        if hasattr(self, "_audio_origin_dialog"):
            self._audio_origin_dialog.shutdown()
        # 0.8.11: the save bar's refresh timer stops with the window.
        if hasattr(self, "settings_change_tracker"):
            self.settings_change_tracker.shutdown()
        # The Albums view: its refresh and thumbnail timers stop and its reads deliver nowhere.
        if hasattr(self, "albums_controller"):
            self.albums_controller.shutdown()
        # Review: a dragged divider position waiting for its save delay is saved now.
        if hasattr(self, "review_workspace"):
            self.review_workspace.flush_split_save()
        # 0.8.58: so is Settings' column divider.
        if hasattr(self, "settings_workspace"):
            self.settings_workspace.flush_share_save()
        # Part AF: a running cover facts read stops with the window.
        self._shutdown_cover_facts()
        # 0.8.63: so does a check of outdated integrity verdicts (paused, kept for Continue).
        self._shutdown_integrity_recheck()
        if self._changed_files_page is not None:
            self._changed_files_page.shutdown()
        # 0.8.33: the responsiveness monitor's watchdog stops with the window.
        monitor = getattr(self, "responsiveness_monitor", None)
        if monitor is not None:
            monitor.stop()
        # The controllers of the window's moved groups stop their timers and reads.
        for controller in self.window_controllers():
            controller.shutdown()

    def _set_scanning_state(self, scanning: bool) -> None:
        """Make the captured scan scope visibly immutable while a worker is active."""
        self._configure_cancel_action(fingerprinting=False)
        idle = not scanning and not self._has_active_job()
        self.library_page.scan_button.setEnabled(idle)
        self.library_page.add_button.setEnabled(idle)
        self.library_page.add_files_button.setEnabled(idle)
        self.library_page.recursive_checkbox.setEnabled(idle)
        self.library_page.scope_view.setEnabled(idle)
        if not idle:
            self.library_page.process_library_button.setEnabled(False)
            self.library_page.full_auto_process_button.setEnabled(False)
            self.library_page.sync_plex_button.setEnabled(False)
            self.library_page.approve_all_proposals_button.setEnabled(False)
            self.library_page.fingerprint_button.setEnabled(False)
            self.library_page.identify_button.setEnabled(False)
            self.library_page.research_selected_button.setEnabled(False)
            self.library_page.audio_integrity_button.setEnabled(False)
            self.review_page.rename_selected_files_button.setEnabled(False)
        else:
            self.library_actions_controller.update_scope_actions()
            self.library_actions_controller.update_library_actions()
        self.cancel_button.setEnabled(scanning)
        if scanning:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.show()
        else:
            self.progress_bar.hide()

    def _configure_cancel_action(self, *, fingerprinting: bool, identifying: bool = False) -> None:
        if identifying:
            self.cancel_button.setText("Cancel Identification")
            self.cancel_button.setAccessibleName("Cancel active identification")
            self.cancel_button.setToolTip(
                "End the identification job after the current provider request or file."
            )
            return
        if fingerprinting:
            self.cancel_button.setText("Cancel Fingerprinting")
            self.cancel_button.setAccessibleName("Cancel active fingerprinting")
            self.cancel_button.setToolTip("End the active fingerprint job after the current file.")
            return
        self.cancel_button.setText("Cancel")
        self.cancel_button.setAccessibleName("Cancel active scan")
        self.cancel_button.setToolTip("End the active read-only scan after the current file.")

    def _build_ui(self) -> None:
        window_part(self, "the top bar and menu")
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.top_bar = TopBar(theme=self._user_settings.theme)
        self.top_bar.theme_requested.connect(self.navigation_controller.change_theme_from_top_bar)
        self.top_bar.check_server_action.triggered.connect(
            self.writer_lease_controller.check_writer_server
        )
        self.top_bar.writer_chip.clicked.connect(self.writer_lease_controller.explain_writer)
        self.top_bar.take_over_writing_requested.connect(
            self.writer_lease_controller.take_over_writing
        )
        self.top_bar.stop_takeover_requested.connect(
            self.writer_lease_controller.stop_writer_takeover
        )
        # 0.8.59: hand writing to a read-only automation server (ui/writer_handover.py).
        self.top_bar.hand_writing_requested.connect(
            self.writer_lease_controller.hand_writing_to_server
        )
        # 0.9.7: give writing back to the server this window took it from.
        self.top_bar.give_back_requested.connect(self.writer_lease_controller.give_writing_back)
        root_layout.addWidget(self.top_bar)
        # 0.8.15: the banner area; what used to pop up without a click (read-only, a full cache
        # volume, background problems) waits there (ui/window_banners.py). 0.8.62: it no longer
        # stacks over the pages; it is the Needs you list's (ui/needs_you.py, below).
        self.banners = WindowBanners(
            self, free_percent=self.maintenance_controller.cache_free_percent
        )
        workspace_layout = QHBoxLayout()
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)
        root_layout.addLayout(workspace_layout, 1)

        # 0.9.13: the main menu (ui/main_menu.py): the pages in their boxes, what needs you in
        # words, and the button that makes it narrow. The rows come from the workspace map
        # (ui/navigation_map.py), Home first.
        self.main_menu = MainMenu(
            navigation_icon, choice=getattr(self._user_settings, "main_menu_form", "fit_window")
        )
        self.navigation_panel = self.main_menu
        self.navigation = self.main_menu.list
        self.navigation_rail = self.main_menu.rail
        self.navigation_collapse_button = self.main_menu.button
        workspace_layout.addWidget(self.main_menu)
        self.main_menu.follow(root)

        # 0.8.37 (part UX): never asks the hidden pages for a height that follows the width.
        self.workspace_stack = WorkspaceStack()
        self.workspace_stack.setObjectName("workspaceStack")
        self.workspace_stack.setAccessibleName(words.NAV_STACK())
        # The workspace column: the workspace stack beside the rail (and beside the Help and
        # Assistant panels, which stay full height). 0.8.62: the Needs you list opens over it.
        self.workspace_column = QWidget()
        self.workspace_column.setObjectName("workspaceColumn")
        column_layout = QVBoxLayout(self.workspace_column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(0)
        column_layout.addWidget(self.workspace_stack, 1)
        workspace_layout.addWidget(self.workspace_column, 1)

        # The pages in Workspace order: a rail row and its page share one index.
        window_part(self, "Home")
        self.home_workspace = HomeWorkspace()
        self.workspace_stack.addWidget(self.home_workspace)
        window_part(self, "the Library page")
        self.workspace_stack.addWidget(self.library_page.build_page())
        window_part(self, "the Review page")
        self.workspace_stack.addWidget(self.review_page.build_page())
        # 0.8.x (faster start-up): Duplicates, Tools and Analytics are built when first opened;
        # until then the stack holds a placeholder at their index (ui/lazy_pages.py).
        self.workspace_stack.addWidget(
            self.lazy_pages.placeholder(
                Workspace.DUPLICATES, self.look_alikes_controller.build_duplicates_page
            )
        )
        # 0.8.9: Tools and Activity (Activity holds the former History tabs as its journal).
        self.workspace_stack.addWidget(
            self.lazy_pages.placeholder(Workspace.TOOLS, self.tools_wiring.build_tools_page)
        )
        window_part(self, "the Activity page")
        self.workspace_stack.addWidget(self._build_activity_page())
        research_route = QWidget()
        research_route.setObjectName("researchRoutePlaceholder")
        self.workspace_stack.addWidget(research_route)
        # 0.8.6: Analytics, before Settings (ui/analytics_workspace.py).
        self.workspace_stack.addWidget(
            self.lazy_pages.placeholder(Workspace.ANALYTICS, self._build_analytics_page)
        )
        window_part(self, "the Settings page")
        self.workspace_stack.addWidget(self._build_settings_page())
        # 0.8.x (faster start-up): the full guide builds its sections when first opened.
        window_part(self, "Help")
        self.documentation_workspace = DocumentationWorkspace(
            width_mode=self._user_settings.documentation_width, settings=self._user_settings
        )
        self.documentation_workspace.workspace_requested.connect(
            self.navigation_controller.go_to_workspace
        )
        self.documentation_workspace.settings_requested.connect(self._open_documented_setting)
        self.documentation_workspace.widgets_built.connect(self.lazy_pages.finish)
        self.workspace_stack.addWidget(self.documentation_workspace)
        # 0.8.62: each workspace but Home has a Needs you
        # button in its title row, placed when the page is first shown; it opens the notices
        # (the banners that used to stack over the pages) and the needs Home lists.
        window_part(self, "the side panels and shortcuts")
        self.needs_you = NeedsYouHub(self.workspace_column, self.banners.area, self)
        self.needs_you.follow_stack(self.workspace_stack)
        self.lazy_pages.page_built.connect(self._place_needs_you)
        self.shell = ShellWiring(self, self.home_workspace, root=root)
        self.toast_host = self.shell.toast_host
        # 0.8.4 (part D): the Help side panel beside the workspace (it pushes, never covers),
        # the guided tour and the first-run setup (ui/guidance.py).
        self.guidance = GuidanceController(
            self,
            workspace_stack=self.workspace_stack,
            help_button=self.top_bar.help_button,
            session_factory=self._session_factory,
            open_workspace_page=self.navigation_controller.open_workspace_page,
            show_full_guide=self.navigation_controller.show_documentation,
            open_setting=self._open_documented_setting,
            first_run_environment=self.navigation_controller.first_run_environment,
            apply_first_run=self.navigation_controller.apply_first_run,
            connect_account=self.navigation_controller.connect_first_run_account,
            check_fpcalc=self.navigation_controller.check_fpcalc,
            assistant_step=self.navigation_controller.assistant_step,
            start_scan=self.navigation_controller.start_first_run_scan,
            # The tour's completion-messages stop shows an example message here.
            toast_host=self.toast_host,
            # 0.8.x: the tour's stops on pages built on first open need those pages.
            prepare_tour=self._prepare_tour,
            # 0.8.59: a setting's value now, and Help's "Ask the Assistant".
            current_settings=lambda: self._user_settings,
            ask_assistant=self.assistant_hooks.ask_about_help,
            assistant_available=self.assistant_hooks.assistant_available,
        )
        self.help_panel = self.guidance.help_panel
        workspace_layout.addWidget(self.help_panel)
        self.top_bar.help_requested.connect(self.guidance.toggle_help)
        # 0.8.59: Home's Take the tour, like Help's Take the tour again (it offers to resume).
        self.home_workspace.tour_requested.connect(lambda: self.guidance.tour.request(short=True))
        # The Assistant side panel (ui/assistant_controller.py): on the right side it shares
        # with Help, one at a time; the top bar's Assistant button and Ctrl+Shift+A open it.
        self.assistant_panel = AssistantPanel()
        workspace_layout.addWidget(self.assistant_panel)
        self.assistant = AssistantController(
            self,
            self.assistant_panel,
            self.assistant_hooks.assistant_host(),
            button=self.top_bar.assistant_button,
            consent_store=DatabaseConsentStore(self._session_factory),
            provider_factory=lambda settings, key: build_provider(
                settings, key, connect=saved_connect(self._session_factory, settings)
            ),
        )
        self.assistant.share_side_with(self.help_panel)
        # Found by the window's thread release (``*_runner``, ``*_cancellation``).
        self._assistant_runner = self.assistant.runner
        self._assistant_cancellation = self.assistant.cancellation
        self.top_bar.assistant_requested.connect(self.assistant_hooks.toggle_assistant)
        self._assistant_shortcut = QShortcut(QKeySequence("Ctrl+Shift+A"), self)
        self._assistant_shortcut.setObjectName("assistantShortcut")
        self._assistant_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._assistant_shortcut.activated.connect(self.assistant_hooks.toggle_assistant)
        self.workspace_stack.currentChanged.connect(self.assistant_hooks.assistant_context_changed)
        # What the Assistant sees follows the Library and Review selections while it is open.
        for table in (self.library_page.inventory_table, self.review_page.review_table):
            selection = table.selectionModel()
            if selection is not None:
                selection.selectionChanged.connect(self.assistant_hooks.assistant_selection_changed)
        self.workspace_stack.currentChanged.connect(self.guidance.workspace_changed)
        # 0.8.61: Back and Forward: the top bar's buttons, and the places they follow.
        self.top_bar.back_requested.connect(self.navigation_controller.navigate_workspace_back)
        self.top_bar.forward_requested.connect(
            self.navigation_controller.navigate_workspace_forward
        )
        self.navigation_controller.watch_places()
        self.navigation.currentRowChanged.connect(self.navigation_controller.on_workspace_changed)
        self.navigation.clicked.connect(self.navigation_controller.rail_selected)
        self.navigation.activated.connect(self.navigation_controller.rail_selected)
        # 0.8.4 (part B): the window opens on Home.
        self.navigation.setCurrentRow(Workspace.HOME)
        self.navigation_controller.record_workspace_visit(Workspace.HOME)

        # Ctrl+1, Ctrl+2... open the visible rail rows in rail order.
        self._workspace_shortcuts: list[QShortcut] = []
        for sequence, workspace in workspace_shortcuts():
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            shortcut.activated.connect(
                lambda target=workspace: self.navigation_controller.activate_rail(target)
            )
            self._workspace_shortcuts.append(shortcut)

        # 0.9.10: Ctrl+K finds a tool from every page (it worked on the Tools list alone).
        self._find_tool_shortcut = QShortcut(QKeySequence("+".join(FIND_TOOL_KEYS)), self)
        self._find_tool_shortcut.activated.connect(self.tools_wiring.find_tool)

        # 0.8.4 (part D): F1 and ? open Help on what the user looks at.
        self.guidance.install_shortcuts()
        # 0.8.5: Review's keys (J, P, A, K, U, S, E, C, /, Ctrl+Enter), on while Review is shown;
        # and the tour's examples of the apply bar and the write confirmation.
        self.review_keyboard: ReviewKeyboard = ReviewKeyboard(
            self,
            {
                "next": lambda: self.review_queue_controller.move_review_selection(1),
                "previous": lambda: self.review_queue_controller.move_review_selection(-1),
                "approve": self.review_queue_controller.approve_from_keyboard,
                "keep": self.review_queue_controller.keep_from_keyboard,
                "search": self.review_page.focus_review_search,
                "undo_decision": self.review_queue_controller.withdraw_selected_approval,
                "skip": self.review_queue_controller.skip_review_proposal,
                "evidence": self.review_workspace.toggle_evidence,
                "correct": self.review_queue_controller.correct_review_values,
                "apply": self.review_queue_controller.apply_approved_from_bar,
            },
            is_available=lambda: (
                QApplication.activePopupWidget() is None and not self.review_workspace.album_open
            ),
        )
        self.review_keyboard.set_enabled(self.navigation.currentRow() == Workspace.REVIEW)
        self.guidance.register_sample("review-apply-bar", self.review_page.stage_apply_bar_sample)
        self.guidance.register_sample(
            "write-confirmation", self.review_page.stage_confirmation_sample
        )
        # 0.8.59: Review's bulk bar with an example selection.
        self.guidance.register_sample("review-bulk-bar", self.review_page.stage_bulk_bar_sample)
        # 0.8.9: an example Activity row with Undo, and a tool's five steps before its audit.
        self.guidance.register_sample("activity-row", self.review_page.stage_activity_row_sample)
        self.guidance.register_sample("tool-run", self.tools_wiring.show_sample)
        self.guidance.register_sample(
            "settings-save-bar", self.settings_workspace.stage_save_bar_sample
        )

        if reminder := take_desktop_reminder():
            line = QLabel(reminder)
            line.setObjectName("ignoredSettingReminder")
            line.setProperty("typeStyle", "caption")
            line.setTextFormat(Qt.TextFormat.PlainText)
            line.setAccessibleName(reminder)
            line.setWordWrap(True)
            line.setContentsMargins(12, 4, 12, 4)
            root_layout.addWidget(line)

        job_surface = self.job_surface_controller.build_job_surface()
        self.job_surface_controller.show_review_keys(
            self.navigation.currentRow() == Workspace.REVIEW
        )
        # Reserve space for a message instead of covering controls in the current workspace.
        self.shell.toast_host.docked = True
        root_layout.addWidget(self.shell.toast_host, 0, Qt.AlignmentFlag.AlignRight)
        root_layout.addWidget(job_surface)
        self.shell.follow_activity_strip(job_surface)
        # 0.8.22: Pause, Continue and Cancel in each job's own place.
        self.job_surface_controller.install_job_bars()

        self.setCentralWidget(root)
        self.navigation_controller.refresh_environment_card()
        self.navigation_controller.install_control_help()
        self.shell.watch_mouse_navigation(root)

    _research_workspace: ResearchPage | None = None

    @property
    def research_workspace(self) -> ResearchPage:
        """Opening Check your matches again doesn't need the lookup form."""
        if self._research_workspace is None:
            page = ResearchPage(
                self.identification_controller.research_jobs,
                parent=self,
                session_factory=self._session_factory,
            )
            self._research_workspace = page
            page.hide()
            self.identification_controller.connect_research_page(page)
            page.recheck_requested.connect(self.tools_wiring.switch_research_part)
        return self._research_workspace

    if not TYPE_CHECKING:

        def __getattr__(self, name: str) -> Any:
            # 0.8.x (faster start-up): a page built on first open sets its attributes then.
            workspace = LAZY_PAGE_ATTRIBUTES.get(name)
            if workspace is None:
                raise AttributeError(name)
            raise AttributeError(
                f"{name} does not exist yet: {workspace.name.title()} is built when it is first "
                f"opened. Open it, or call window.lazy_pages.ensure(Workspace.{workspace.name}) "
                "first (tests: tests/ui/lazy_pages.py)."
            )

    @Slot(str, str)
    def _open_documented_setting(self, tab_key: str, control_name: str) -> None:
        """Documentation deep link: open Settings on one tab and focus the named control."""

        workspace = self.settings_workspace
        if self.navigation.currentRow() != Workspace.SETTINGS:
            workspace.open_setting(tab_key, control_name)
            self.navigation.setCurrentRow(Workspace.SETTINGS)
        workspace.open_setting(tab_key, control_name)

    @Slot(str)
    def _show_progress_readout(self, text: str) -> None:
        """The activity strip's percent readout: its text, and shown only while it has some."""

        self.progress_percent_label.setText(text)
        self.progress_percent_label.setVisible(bool(text))

    # -- 0.8.5: deciding fast and applying in batches ---------------------------------------------

    @Slot()
    def _open_apply_history(self) -> None:
        """Open Activity at the newest change, where Apply work can be inspected or undone.

        0.8.9: Activity replaced History; its journal keeps the File transactions tab.
        """

        self.history_controller.history_tabs.setCurrentIndex(2)
        self.activity_controller.open_latest()

    def _restore_restart_safe_artwork_undo(self) -> None:
        artwork_store = ArtworkTransactionEventStore(self._session_factory)
        event = artwork_store.latest_undoable_apply()
        try:
            self._last_artwork_receipt = (
                None if event is None else undoable_artwork_receipt(artwork_store, event)
            )
        except ArtworkMutationError as exc:
            self._last_artwork_receipt = None
            self.review_page.cover_art_metadata_status.setText(
                "Prior artwork transaction requires manual review before Undo."
            )
            self.review_page.cover_art_metadata_status.setToolTip(safe_status_error(str(exc)))
        self.artwork_lookup_controller.update_artwork_write_actions()

    def _restore_restart_safe_undo_in_background(self) -> None:
        """Restore the cover, tag/path and bulk Undo of the previous session off the GUI
        thread (0.7.74; production: ~33 s of every start, plus hashing the files it verifies).

        Until it arrives the three Undo actions stay unavailable, as with no undoable
        transaction. A receipt a write or an Undo sets (or clears) meanwhile is newer: it is kept,
        and the restored one of that kind is dropped (the receipts count their changes).
        """

        self._undo_restore_baseline = (
            self._receipt_change_count("artwork"),
            self._receipt_change_count("file"),
            self._receipt_change_count("bulk"),
        )
        session_factory = self._session_factory
        self._undo_restore_runner.start(
            "restart_safe_undo", lambda _progress: _load_restart_safe_undo(session_factory)
        )

    @Slot(str, object)
    def _on_restart_safe_undo_restored(self, _phase: str, result: object) -> None:
        baseline, self._undo_restore_baseline = self._undo_restore_baseline, None
        if not isinstance(result, _RestartSafeUndo) or baseline is None:
            return
        if self._receipt_change_count("artwork") == baseline[0]:
            self._last_artwork_receipt = result.artwork_receipt
            if result.artwork_error is not None:
                self.review_page.cover_art_metadata_status.setText(
                    "Prior artwork transaction requires manual review before Undo."
                )
                self.review_page.cover_art_metadata_status.setToolTip(result.artwork_error)
        if self._receipt_change_count("file") == baseline[1]:
            self._last_file_receipt = result.file_receipt
            controller = self.full_auto_controller
            if (
                result.auto_run
                and result.auto_paths
                and controller.job.thread is None
                and controller.panel_run is None
            ):
                controller.last_run = result.auto_run
                controller.saved_paths = result.auto_paths
                self.library_workspace.show_auto.show()
            if result.file_error is not None:
                self.review_page.review_action_status.setText(
                    "Tag/path Undo history requires attention"
                )
                self.review_page.review_action_status.setToolTip(result.file_error)
        if self._receipt_change_count("bulk") == baseline[2]:
            self._last_bulk_file_receipt = result.bulk_receipt
            if result.bulk_error is not None:
                self.review_page.review_action_status.setText(
                    "Bulk Undo history requires attention"
                )
                self.review_page.review_action_status.setToolTip(result.bulk_error)
        self.artwork_lookup_controller.update_artwork_write_actions()
        self.review_selection_controller.update_file_write_actions()
        # 0.8.65: Activity's rows were drawn before the receipts arrived.
        self.activity_controller.update_undo_state()
        receipt = self._last_artwork_receipt
        if (
            receipt is not None
            and self._review_items
            and self.review_queue_controller.review_items_at((receipt.source_path,))
        ):
            # Its Review row says "artwork updated"; it was drawn before the receipt arrived.
            self.review_queue_controller.show_review_queue(self._review_items)

    @Slot(str, str)
    def _on_restart_safe_undo_failed(self, _phase: str, message: str) -> None:
        # Nothing is restored: the Undo actions stay unavailable (fail closed), as when the
        # restore found a transaction that requires review.
        self._undo_restore_baseline = None
        self.review_page.review_action_status.setText(
            "Undo history from the previous session is unavailable"
        )
        self.review_page.review_action_status.setToolTip(safe_status_error(message))
        self.artwork_lookup_controller.update_artwork_write_actions()
        self.review_selection_controller.update_file_write_actions()

    def _restore_restart_safe_file_undo(self) -> None:
        try:
            self._last_file_receipt = MetadataMutationExecutor(
                event_store=FileTransactionEventStore(self._session_factory)
            ).latest_undoable_receipt(include_linked_moves=True)
        except MetadataMutationError as exc:
            self._last_file_receipt = None
            self.review_page.review_action_status.setText(
                "Tag/path Undo history requires attention"
            )
            self.review_page.review_action_status.setToolTip(safe_status_error(str(exc)))
        self.review_selection_controller.update_file_write_actions()

    def _restore_restart_safe_bulk_file_undo(self) -> None:
        try:
            self._last_bulk_file_receipt = BulkMetadataMutationExecutor(
                event_store=BulkFileTransactionEventStore(self._session_factory),
                file_event_store=FileTransactionEventStore(self._session_factory),
                project=FileProjectionService(session_factory=self._session_factory).project,
            ).latest_undoable_receipt(include_linked_moves=True)
        except (BulkMetadataMutationError, MetadataMutationError, ValueError) as exc:
            self._last_bulk_file_receipt = None
            self.review_page.review_action_status.setText("Bulk Undo history requires attention")
            self.review_page.review_action_status.setToolTip(safe_status_error(str(exc)))
        self.review_selection_controller.update_file_write_actions()

    def _show_operation_warning(self, title: str, message: str, *, key: str = "") -> None:
        """A problem a job ran into: a banner (0.8.15; a box before), never blocking the window.

        A refusal that answers the user's own click uses ``_show_notice_box`` instead.
        """

        self.banners.problem(title, message, key=key)

    def _show_operation_failure(
        self,
        title: str,
        message: str,
        *,
        actions: tuple[BannerAction, ...] = (),
        key: str = "",
    ) -> None:
        """0.8.62 (T0998): a write that failed ("Apply stopped", "Bulk Apply stopped"): a
        failure banner whatever its title's words, so Needs you counts it as a failure and the
        corner message shows it. Its actions come with it in one update, so Home's
        Configuration and health row carries them at once."""

        self.banners.problem(title, message, tone="danger", actions=actions, key=key)

    def _record_workflow_activity(
        self,
        *,
        operation_kind: Literal[
            "metadata_apply", "bulk_apply", "artwork_embed", "research", "backup_clear", "plex_sync"
        ],
        event_type: Literal["STARTED", "COMPLETED", "FAILED", "CANCELLED", "BLOCKED"],
        source_path: Path | str,
        message: str,
        operation_id: str | None = None,
        refresh_views: bool = True,
    ) -> str:
        """Persist an operational outcome even when no media transaction could begin.

        0.8.20: an operation keeps the scope its STARTED event named; a later event
        that names another one (the renamed file of an Apply that renamed it, the selection the
        user moved to meanwhile) is recorded under the STARTED scope, which the store requires
        ("Workflow transition scope does not match its operation"; the event was lost).
        """

        activity_id = operation_id or uuid4().hex
        scopes: dict[str, Path | str] = self.__dict__.setdefault("_workflow_scopes", {})
        if event_type == "STARTED":
            scopes[activity_id] = source_path
            while len(scopes) > 256:
                scopes.pop(next(iter(scopes)))
        else:
            source_path = scopes.pop(activity_id, source_path)
        # 0.7.71 (part D): the diagnostic log (diagnostics_enabled) records the same outcome.
        diagnostic_event(
            "workflow_activity",
            operation_id=activity_id,
            operation_kind=operation_kind,
            event_type=event_type,
            source=str(source_path),
            message=message,
        )
        try:
            WorkflowActivityEventStore(self._session_factory).append(
                operation_id=activity_id,
                operation_kind=operation_kind,
                event_type=event_type,
                source_path=source_path,
                message=message,
            )
        except Exception as exc:
            detail = safe_status_error(str(exc) or type(exc).__name__)
            self.review_page.review_action_status.setToolTip(
                f"{message}\nRecording in Activity failed: {detail}"
            )
            diagnostic_event(
                "workflow_activity_not_recorded",
                operation_id=activity_id,
                error=type(exc).__name__,
                detail=detail,
            )
            return activity_id
        if refresh_views:
            self.job_surface_controller.refresh_job_drawer()
            if hasattr(self.history_controller, "operation_history_model"):
                self.history_controller.reload_operation_history()
        return activity_id

    def _historical_eta_seconds_per_item(self, profile: WorkflowTimingProfile) -> float | None:
        """Read a robust persisted estimate without ever blocking an operation on history."""

        try:
            return WorkflowActivityEventStore(self._session_factory).historical_seconds_per_item(
                profile
            )
        except Exception:
            return None

    def _configured_fingerprint_adapter(self, settings: UserSettings) -> FingerprintAdapter:
        """0.7.97 part A (P3-4): the injected fpcalc adapter with the error-tolerant
        decode fallback of ``fingerprint_decode_fallback``."""

        adapter = self._fingerprint_adapter_factory(settings.fingerprint_executable)
        configure_decode_fallback(adapter, settings)
        return adapter

    def _library_spelling_cache(self) -> LibrarySpellingCache:
        """The Library's artist spellings (0.7.90 part B), read at most every five minutes."""

        cache = getattr(self, "_library_spellings", None)
        if cache is None:
            cache = LibrarySpellingCache(self._session_factory)
            self._library_spellings = cache
        return cache

    def _library_album_cache(self) -> LibraryAlbumSpellingCache:
        """The Library's album spellings (0.7.91), read at most every five minutes."""

        cache = getattr(self, "_library_albums", None)
        if cache is None:
            cache = LibraryAlbumSpellingCache(self._session_factory)
            self._library_albums = cache
        return cache

    def _open_audio_file(self, path: Path) -> tuple[bool, str]:
        """Ask Windows to open one current regular audio file with its registered player."""

        problem = audio_file_problem(path)  # 0.7.47: the checks library.play shares
        if problem is not None:
            return False, problem
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            return False, "Windows could not open the default audio player."
        return True, f"Opened {path.name} in the default audio player."

    @Slot(object)
    def _open_inventory_audio_file(self, emitted_index: object) -> None:
        index = emitted_index if isinstance(emitted_index, QPersistentModelIndex) else None
        if index is None or not index.isValid():
            return
        try:
            path = self.inventory_model.record_at(index.row()).path
        except IndexError:
            return
        _opened, message = self._open_audio_file(path)
        self.status_label.setText(message)

    @Slot(object)
    def _open_review_audio_file(self, emitted_index: object) -> None:
        index = emitted_index if isinstance(emitted_index, QPersistentModelIndex) else None
        # The File column, and (0.8.58, Review option D: File is in the Columns menu) the Title
        # column, the list's first one.
        if index is None or not index.isValid() or index.column() not in {0, 2}:
            return
        try:
            path = Path(self.review_queue_controller.review_item_at_row(index.row()).path)
        except IndexError:
            return
        _opened, message = self._open_audio_file(path)
        self.review_page.review_action_status.setText(message)

    # -- 0.7.47: built-in Play / Stop (ui/playback_controller.py, the library.play engine) ----

    def _playback_operations(self) -> PlaybackOperations:
        return self._automation_service_for_window()._playback()

    def _desktop_playback(self) -> DesktopPlaybackController:
        controller: DesktopPlaybackController | None = getattr(self, "_playback_controller", None)
        if controller is None:
            controller = DesktopPlaybackController(
                self._playback_operations, fallback=self._open_audio_file, parent=self
            )
            controller.status_changed.connect(self._show_playback_status)
            self._playback_controller = controller
        return controller

    @Slot()
    def _play_selected_inventory_file(self) -> None:
        paths = self.library_actions_controller.selected_inventory_paths()
        if len(paths) != 1:
            self.status_label.setText(words.ACTIVITY_STRIP_SELECT_TRACK())
            return
        self._playback_surface = "library"
        self._desktop_playback().play(paths[0])

    @Slot()
    def _stop_playback(self) -> None:
        self._desktop_playback().stop()

    @Slot(str, bool)
    def _show_playback_status(self, message: str, active: bool) -> None:
        self.library_workspace.set_playing(active)
        self.look_alikes_controller.show_playback(message, active)
        surface = getattr(self, "_playback_surface", "library")
        if self.lazy_pages.is_built(Workspace.TOOLS):
            # 0.9.10: Trim neither shows nor stops a song that was started in another place.
            shown = (message, active) if surface == "trim" else ("", False)
            self.tools_workspace.show_trim_playback(*shown)
        if surface == "trim":
            return
        if surface == "duplicates":
            if self.lazy_pages.is_built(Workspace.DUPLICATES):
                self.duplicates_workspace.set_playback(message, active)
        else:
            self.status_label.setText(message)

    # The windows and actions each tool of Tools opens (ui/tool_catalog.TOOL_GROUPS).
    _SELECTION_TOOLS: Final = {
        "loudness_tags": "Select up to 256 tracks in Library, then open Loudness tags again.",
    }

    def _build_analytics_page(self) -> QWidget:
        """Analytics (0.8.6); its figures are read off the GUI thread in the desktop application
        (on it in tests and embedders). 0.8.x: built when first opened."""

        # 0.8.61: the tabs and the filter menu share the whole Library's genre split until the
        # next write (the workspace clears it with its figures).
        shared = SharedReads()
        # 0.8.62: imported when Analytics is first built (its modules stay out of start-up).
        from beatneat.ui.genres_time_wiring import genres_time_section

        workspace = AnalyticsWorkspace(
            read_tab=lambda tab_id, filters: compute_tab(
                self._session_factory, tab_id, filters, shared=shared
            ),
            read_options=lambda: filter_options(self._session_factory, shared=shared),
            filtered_options=lambda filters, choices: filter_options(
                self._session_factory, filters=filters, choices=choices
            ),
            shared=shared,
            background=lambda: bool(getattr(self, "_defer_startup_work", False)),
            # 0.8.58: the accuracy report's tab (ui/accuracy_controller.py).
            accuracy_panel=self.accuracy_controller.build_panel(),
            # Genre explorer is built when its upper tab is first opened.
            sections=(genres_time_section(self),),
            # 0.8.35 (part QA): built in its place (see LazyPages.ensure).
            parent=self.workspace_stack,
        )
        workspace.drill_requested.connect(self.library_page.open_analytics_drill)
        workspace.settings_requested.connect(self._open_chart_settings)
        workspace.audio_origin_requested.connect(lambda: self._show_audio_origin_audit(workspace))
        # 0.8.61: the "Clicking a chart" setting (a plain click opens a mark, or selects it).
        workspace.set_plain_click_selects(self._user_settings.analytics_chart_click == "select")
        self.analytics_workspace = workspace
        return workspace

    def _open_chart_settings(self) -> None:
        self.navigation.setCurrentRow(Workspace.SETTINGS)
        if self.navigation.currentRow() == Workspace.SETTINGS:
            self.settings_workspace.open_shortcut("analytics_chart_click")

    def _show_audio_origin_audit(self, workspace: AnalyticsWorkspace) -> None:
        from beatneat.ui.lossy_origin_dialog import AudioOriginDialog

        dialog = getattr(self, "_audio_origin_dialog", None)
        if not isinstance(dialog, AudioOriginDialog):
            dialog = AudioOriginDialog(
                self,
                self._create_ui_automation_service,
                workspace.refresh,
                session_factory=self._session_factory,
            )
            self._audio_origin_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.refresh()

    def _place_needs_you(self, index: int) -> None:
        """0.8.62: a page built on first open gets its Needs you button (ui/needs_you.py)."""

        page = self.workspace_stack.widget(index)
        if page is not None:
            self.needs_you.scan(page)

    def _build_activity_page(self) -> QWidget:
        """Activity (0.8.9): one row per thing done; the former History is its journal."""

        journal = self.history_controller.build_history_page()
        workspace = ActivityWorkspace(
            journal,
            ActivityCallbacks(
                refresh=lambda: self.activity_controller.refresh(),
                undo=lambda entry: self.activity_controller.undo(entry),
                revoke=lambda entry: self.activity_controller.revoke(entry),
                resume_scan=lambda entry: self.activity_controller.resume_scan(entry),
                load_detail=lambda entry: self.activity_controller.load_detail(entry),
                open_journal=lambda tab: self.activity_controller.open_journal(tab),
                settle_interrupted=lambda: self.activity_controller.settle_interrupted(),
                open_interrupted_in_review=(
                    lambda: self.activity_controller.open_interrupted_in_review()
                ),
                undo_chunk=lambda entry, chunk: self.activity_controller.undo_chunk(entry, chunk),
                open_recycle_bin=lambda: self.activity_controller.open_recycle_bin(),
                check_interrupted=lambda: self.activity_controller.check_interrupted(),
                undo_stopped_batch=(
                    lambda entry: self.activity_controller.undo_stopped_batch(entry)
                ),
                write_saved_covers=lambda: self.activity_controller.write_saved_covers(),
                show_related=lambda operation: self.activity_controller.focus_operation(operation),
                open_repairs=lambda: self.open_earlier_tool("release_ids"),
            ),
        )
        # 0.8.33: the desktop application builds Activity's rows a few at a time.
        workspace.incremental = bool(self._defer_startup_work)
        self.activity_workspace = workspace
        self.activity_controller = ActivityController(self, workspace)
        return workspace

    def _build_settings_page(self) -> QWidget:
        workspace = SettingsWorkspace(
            SettingsCallbacks(
                show_documentation=self.navigation_controller.show_documentation,
                save_settings=self.settings_form.save_settings,
                try_rules=self.settings_form.try_rules,
                explain_songs=self.settings_form.explain_songs,
                # 0.8.4 (part D): explanations open in Help (the panel is built after Settings).
                show_setting_details=lambda button: self.guidance.show_setting_details(button),
                # 0.8.11: the save bar, the profile card and the
                # Always show advanced switch.
                discard_settings=self.settings_form.discard_settings_changes,
                change_profile=self.settings_form.change_settings_profile,
                reset_to_profile=self.settings_form.reset_settings_to_profile,
                show_advanced_changed=self.settings_form.save_show_advanced,
                open_named_profiles=self.named_profiles.open,
                read_named_baseline=self.named_profiles.load_baseline,
                save_pins=self._save_settings_pins,
                refresh_comparison=lambda: self.settings_change_tracker.refresh(),
                # 0.8.61: Help on a row without an info button (as F1 opens it).
                show_setting_help=lambda references, control: self.guidance.show_setting_help(
                    references, control
                ),
            ),
            SettingsTabFactories(
                library=self.settings_controls.build_library_tab,
                fingerprinting=self.settings_controls.build_fingerprint_tab,
                providers=self.settings_controls.build_provider_tab,
                naming=self.settings_controls.build_naming_tab,
                artwork=self.settings_controls.build_artwork_tab,
                integrations=self.settings_controls.build_integrations_tab,
                safety=self.settings_controls.build_safety_tab,
                appearance_diagnostics=self.settings_controls.build_appearance_tab,
            ),
            # 0.8.37 (part UX): the desktop places the groups' pages after start-up.
            inbox_window=self,
            defer_group_pages=bool(self._defer_startup_work),
            database=database_path_of(self._session_factory),
        )
        self.settings_workspace = workspace
        if not self._safe_mode:
            with self._session_factory() as session:
                if unread := UserSettingsRepository(session).unread():
                    workspace.show_unread_choices(unread.choices())
        # 0.8.35 (part QA): the desktop adds a group's Advanced info buttons a form per turn.
        workspace.progressive_info = bool(self._defer_startup_work)
        self.settings_save_status = workspace.save_status
        self._settings_leave_prompt = None
        workspace.set_profile(self._user_settings.settings_starting_profile)
        workspace.set_show_advanced(self._user_settings.settings_show_advanced)
        # 0.8.58: the divider between the names and the controls, where the user left it
        # (interface state, not a setting; until it is dragged, each group's names column fits its
        # widest description).
        workspace.set_description_share(self._load_settings_columns().description_share)
        workspace.description_share_changed.connect(self._save_settings_columns)
        workspace.pinned_fields = self._load_settings_pins()
        # 0.8.11: the save bar's unsaved changes and the profile marks
        # follow every edit (debounced); closing the window stops it (closeEvent).
        self.settings_change_tracker = SettingsChangeTracker(
            workspace,
            collect=self.settings_form.settings_from_controls,
            saved=lambda: self._user_settings,
            named_baseline=lambda: self.named_profiles.chosen,
            named_change=self.named_profiles.draft_change,
        )
        self.settings_change_tracker.draft_changed.connect(
            self.settings_controls.write_safety_panel.show_draft
        )
        self.settings_change_tracker.schedule()
        return workspace

    def _load_settings_pins(self) -> tuple[str, ...]:
        try:
            with self._session_factory() as session:
                return SettingsPinsRepository(session, self.settings_workspace.pinnable).load()
        except Exception:
            return ()

    def _save_settings_pins(self, fields: tuple[str, ...]) -> bool:
        if self._safe_mode or self.database_writer_state != "ready":
            return False
        try:
            with self._session_factory.begin() as session:
                SettingsPinsRepository(session, self.settings_workspace.pinnable).save(fields)
        except Exception:
            return False
        return True

    def _load_settings_columns(self) -> SettingsColumnsState:
        try:
            with self._session_factory() as session:
                return SettingsColumnsStateRepository(session).load()
        except Exception:  # an unreadable database keeps the default
            return SettingsColumnsState()

    def _save_settings_columns(self, share: object) -> None:
        # Interface state, not a setting: a read-only window keeps it unsaved.
        try:
            state = SettingsColumnsState(description_share=valid_settings_columns_share(share))
            with self._session_factory.begin() as session:
                SettingsColumnsStateRepository(session).save(state)
        except Exception:
            return

    # -- 0.8.11: save bar, profiles, Always show advanced ----------------

    # -- 0.7.95: the bundled SQLite and its updates --------------------------------

    def _playlist_carry_scope(
        self,
        sources: Sequence[Path],
        *,
        operation_kind: str,
        successors: Mapping[Path, Path] | None = None,
        moving: bool = True,
    ) -> AbstractContextManager[PlaylistCarryScope]:
        """Record the Plex playlist entries of files about to move (0.7.45).

        The same capture the automation interfaces use (``automation/plex_playlist_operations``):
        a moved file's static playlist entries go to its successor's Plex item once Plex knows it.
        0.8.x (unreleased): the same scope records a renamed file's Plex rating, plays and tags
        (``plex_rename_user_data_carry``), so it opens when either carry is on.
        """

        settings = self._user_settings
        carries = settings.plex_playlist_carry or (settings.plex_rename_user_data_carry == "carry")
        if not moving or not sources or not carries:
            return nullcontext(inactive_scope())
        try:
            operations = self._automation_service_for_window()._plex_playlists()
        except Exception:  # an unavailable database must not block the confirmed file change
            return nullcontext(inactive_scope())
        return operations.scope(
            list(sources),
            operation_kind=operation_kind,
            successors=successors,
            moving=moving,
        )

    def _automation_service_for_window(self) -> AutomationService:
        bind = self._session_factory.kw.get("bind")
        if bind is None:
            raise RuntimeError("The application database is unavailable.")
        from beatneat.automation.service import AutomationService  # on first use (0.8.x)

        platform_paths = AppPaths.from_platform()
        database_path = database_path_of(self._session_factory) or platform_paths.database_path
        service = AutomationService(
            paths=AppPaths(
                data_dir=database_path.parent,
                cache_dir=self._cache_dir or platform_paths.cache_dir,
                log_dir=(
                    self._diagnostics_log_path.parent
                    if self._diagnostics_log_path is not None
                    else platform_paths.log_dir
                ),
                database_path=database_path,
            ),
            engine=bind,
            session_factory=self._session_factory,
        )
        # 0.8.62: closing the window pauses this service's runs (ui/close_policy.py).
        self.local_run_managers().add(service.operation_runs)
        return service

    def _operation_scope_from_selection(self) -> tuple[list[ScanRoot], tuple[Path, ...]]:
        """Build a scan scope from checked rows, or all rows when none are checked."""

        selected = sorted(
            {index.row() for index in self.library_page.scope_view.selectionModel().selectedRows()}
        )
        rows = selected if selected else list(range(self.scope_model.rowCount()))
        roots: list[ScanRoot] = []
        files: list[Path] = []
        for row in rows:
            path_item = self.scope_model.item(row, 0)
            recursion_item = self.scope_model.item(row, 1)
            path = self.scan_controller.scope_path(path_item)
            if path_item.data(Qt.ItemDataRole.UserRole) == "file":
                files.append(path)
            else:
                recursive = recursion_item.data(Qt.ItemDataRole.UserRole) is True
                roots.append(ScanRoot(path, recursive=recursive))
        return roots, tuple(files)

    # The window's public interface: thin delegates to its controllers (app.py, the shell,
    # the tour and tests call these) --------------------------------

    @Slot()
    def save_settings(self) -> None:
        """Validate and save the Settings controls (``SettingsForm.save_settings``)."""
        self.settings_form.save_settings()

    def has_unsaved_settings(self) -> bool:
        """Settings changed in the controls and not saved (``SettingsForm``)."""
        return self.settings_form.has_unsaved_settings()

    @Slot()
    def approve_selected_candidate(self) -> None:
        """Approve the selected proposal without writing (``ReviewApprovalsController``)."""
        self.review_approvals_controller.approve_selected_candidate()

    @Slot()
    def keep_selected_unresolved(self) -> None:
        """Keep the selected proposal unresolved, with a reason (``ReviewApprovalsController``)."""
        self.review_approvals_controller.keep_selected_unresolved()

    @Slot()
    def start_identification_selected(self) -> None:
        """Identify the selected fingerprinted tracks (``IdentificationController``)."""
        self.identification_controller.start_identification_selected()

    def open_albums(self, album_filter: str | None = "needs_attention") -> None:
        """Library's Albums view on ``album_filter`` (``LibraryPage.open_albums``)."""
        self.library_page.open_albums(album_filter)

    def attach_database_writer(self, writer: DesktopWriter) -> None:
        """Follow the desktop's database writer lease (``WriterLeaseController``)."""
        self.writer_lease_controller.attach_database_writer(writer)

    def report_database_write_refused(self, message: str) -> None:
        """Show a change the lease refused, from any thread (``WriterLeaseController``)."""
        self.writer_lease_controller.report_database_write_refused(message)

    def writer_takeover_route(self) -> TakeoverRoute | None:
        """The drain route to the lease holder while read-only (``WriterLeaseController``)."""
        return self.writer_lease_controller.writer_takeover_route()

    def show_read_only_notice(self) -> None:
        """Show the read-only banner again (``WriterLeaseController``)."""
        self.writer_lease_controller.show_read_only_notice()

    @Slot()
    def take_over_writing(self) -> None:
        """Take over writing from the API server holding the lease (``WriterLeaseController``)."""
        self.writer_lease_controller.take_over_writing()

    def _browser_review_launcher(self) -> Any:
        """0.8.62 (T0913): Open Review in a browser and its sign-out (made on first use)."""

        launcher = getattr(self, "_review_browser_launcher", None)
        if launcher is None:
            from beatneat.ui.browser_review_launch import BrowserReviewLauncher

            launcher = BrowserReviewLauncher(
                self,
                lambda: self._user_settings,
                self.toast_host.show_message,
                connect_writer=self.writer_lease_controller.connect_tool_server,
            )
            self._review_browser_launcher = launcher
        return launcher

    @Slot()
    def open_review_in_browser(self) -> None:
        """Open Review in a browser on this computer with a one-time sign-in (0.8.62)."""
        self._browser_review_launcher().open_review()

    @Slot()
    def sign_out_browser_review(self) -> None:
        """Sign out every Review in a browser session (0.8.62)."""
        self._browser_review_launcher().sign_out_all()

    @Slot()
    def stop_writer_takeover(self) -> None:
        """Stop waiting for a take-over (``WriterLeaseController``)."""
        self.writer_lease_controller.stop_writer_takeover()

    @Slot()
    def hand_writing_to_server(self) -> None:
        """Hand writing to the read-only automation server (``WriterLeaseController``)."""
        self.writer_lease_controller.hand_writing_to_server()

    @Slot()
    def give_writing_back(self) -> None:
        """Give writing back to the server this window took it from (0.9.7)."""
        self.writer_lease_controller.give_writing_back()

    def wait_for_server_restart(self, timeout: float | None = None) -> bool:
        """After the event loop: wait for the closing window's start of the drained server
        (``WriterLeaseController.begin_close_handback``, 0.9.7)."""
        return self.writer_lease_controller.wait_for_server_restart(timeout)

    def let_server_continue(self, holder: LeaseHolder) -> None:
        """Let the server continue: cancel a drain (``WriterLeaseController``)."""
        self.writer_lease_controller.let_server_continue(holder)

    def current_workspace(self) -> Workspace:
        """The workspace page shown, Documentation included (``NavigationController``)."""
        return self.navigation_controller.current_workspace()

    @Slot(str)
    def show_documentation(self, section_id: str) -> None:
        """Open the full guide on one section (``NavigationController``)."""
        self.navigation_controller.show_documentation(section_id)

    def _prepare_tour(self) -> None:
        self.lazy_pages.build_all()
        self.home_workspace.prepare_tour()

    def start_guidance(self, *, first_install: bool) -> None:
        """The first-run setup, or else the tour's offer (``NavigationController``)."""
        self.navigation_controller.start_guidance(first_install=first_install)

    def add_scope_root(self, path: Path, *, recursive: bool) -> None:
        """Add a folder to the scope with its recursion (``ScanController``)."""
        self.scan_controller.add_scope_root(path, recursive=recursive)

    def add_scope_files(self, paths: Sequence[Path]) -> None:
        """Add audio files to this session's scope (``ScanController``)."""
        self.scan_controller.add_scope_files(paths)

    @Slot()
    def choose_folder(self) -> None:
        """Add the chosen folder (``ScanController``)."""
        self.scan_controller.choose_folder()

    @Slot()
    def choose_files(self) -> None:
        """Add the chosen audio files (``ScanController``)."""
        self.scan_controller.choose_files()

    @Slot()
    def remove_selected_root(self) -> None:
        """Remove the selected folders and files from the scope (``ScanController``)."""
        self.scan_controller.remove_selected_root()

    @Slot()
    def start_scan(self) -> None:
        """Start a read-only scan of the scope (``ScanController``)."""
        self.scan_controller.start_scan()


def _chromaprint_adapter(executable: str) -> FingerprintAdapter:
    return ChromaprintAdapter(executable=executable)


def _close_pools() -> None:
    """Join the last processes before returning from close, without blocking Qt."""
    from sys import modules

    shutdown_worker_pool(wait_seconds=1.0)
    genre_reads = modules.get("beatneat.application.genre_history.reads")
    if genre_reads is not None:
        genre_reads.close_worker(wait_seconds=1.0)
