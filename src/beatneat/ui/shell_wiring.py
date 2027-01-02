"""The window's side of the 0.8.4 shell (part B): Home, completion messages, notifications.

``ShellWiring`` connects the Home workspace, the completion-message host and the Windows
notifier to the main window, so ``main_window`` only builds it and calls it:

* ``announce`` at a completion point (an Apply, a scan, fingerprinting, a duplicate action, a
  restore or an Undo): a completion message, and a Windows notification when the job was long
  and the window is in the background. Errors never come here: they keep their banners and
  dialogs. 0.8.62: a new failure in the Needs you list shows a short failure message in the same
  corner (``failure_messages``, ``ui/needs_you_messages.py``), armed once start-up settled
  (``arm_failure_messages``).
* ``refresh_home`` reads Home's facts off the GUI thread in the desktop application (the way the
  window reads Review and History) and on it in tests and embedders; since 0.8.6 that read also
  holds the library health (``application.library_analytics.read_home_health``), and the health
  panel's Open Analytics and drill-downs open Analytics, Library or History.
* a completed job marks Analytics' figures stale too (0.8.6), and the window's shutdown stops
  its reads.
* Activity's Undo of a Review write uses the same existing route and confirmation.
* "View" on a completion message, Home's **All activity** and a click on a recent change open
  Activity (0.8.9), which replaced History, at the right row.
* the mouse's back and forward buttons and Alt+Left / Alt+Right (Cmd+[ / Cmd+] on macOS) walk
  the places visited, as the top bar's Back and Forward do (0.8.61,
  ui/navigation_controller.py).
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Generator
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Slot
from PySide6.QtGui import QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QMessageBox,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.activity_feed import ActivityEntry, read_home_activity
from beatneat.application.album_index import AlbumIndex, read_album_index
from beatneat.application.home_overview import (
    HomeOverview,
    RecentChange,
    read_home_overview,
    read_recent_changes,
)
from beatneat.application.home_status import (
    DecisionWeek,
    HomeConfiguration,
    HomeProviderHealth,
    HomeRuntime,
    fingerprint_health,
    oldest_proposal,
    past_removals_to_review,
    read_home_configuration,
    read_home_provider_health,
    read_home_runtime,
    recent_decision_weeks,
    timestamp,
)
from beatneat.application.job_progress import percent_of
from beatneat.application.library_analytics import HomeHealth, read_home_health
from beatneat.application.library_checkup import CheckupRunOverview, read_checkup_run_overview
from beatneat.application.over_long_paths import HealthPaths, health_paths
from beatneat.application.review_pace import (
    BulkReviewPace,
    ReviewPace,
    recent_review_paces,
)
from beatneat.application.tool_findings import ToolFindings
from beatneat.application.tool_states import ToolState, read_tool_states
from beatneat.application.unreadable_files import (
    HealthFingerprints,
    health_fingerprint_failures,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.operation_run_repository import OperationRunRepository, RunCard
from beatneat.db.repositories import RootRepository
from beatneat.ui import messages_activity, thread_lifetime
from beatneat.ui import review_messages as msg
from beatneat.ui.albums_controller import home_counts, home_line
from beatneat.ui.deferred_layout import DeferredSteps
from beatneat.ui.desktop_notifications import CompletionNotifier
from beatneat.ui.desktop_writer import menu_writer_text
from beatneat.ui.dialog_write_job import duplicate_swaps_job, unreadable_removal_job
from beatneat.ui.home_cards_wiring import HomeCardsWiring
from beatneat.ui.home_configuration import (
    COVERAGE_CHECK_DESTINATION,
    MOVED_FOLDER_DESTINATION,
    RESCAN_DESTINATION,
    configuration_rows,
    coverage_rows,
    moved_folder_rows,
)
from beatneat.ui.home_dashboard import StatusRow, Tone
from beatneat.ui.home_interface_state import HomeInterfaceStore
from beatneat.ui.home_run_controls import (
    HomeRunControls,
    window_job_operation,
    window_job_run_id,
)
from beatneat.ui.home_workspace import CHANGE_ROWS_READ, HomeWorkspace, RunningJob
from beatneat.ui.job_inventory import LONG_JOBS
from beatneat.ui.library_delete_controller import read_restorable_removals
from beatneat.ui.menu_notice import menu_notice
from beatneat.ui.navigation_history import BACK_SHORTCUT, FORWARD_SHORTCUT
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.needs_you_messages import FailureMessages
from beatneat.ui.notices import show_notice
from beatneat.ui.service_task import Progress, TaskRunner, Work
from beatneat.ui.shell_banners import split_detail
from beatneat.ui.toast import FOCUS_SHORTCUT, CompletionMessage, Toast, ToastHost
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_words import tool_name
from beatneat.ui.tools_checkup import LibraryCheckup, desktop_findings
from beatneat.ui.tools_list import DUPLICATES_ENTRY
from beatneat.ui.window_jobs import WindowJob

if TYPE_CHECKING:
    from beatneat.application.job_checkpoints import JobCheckpoint
    from beatneat.ui.decode_verify_dialog import DecodeVerifyPage
    from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog
    from beatneat.ui.duplicates_workspace import DuplicatesWorkspace
    from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog

# How often Home's running jobs follow the window while Home is shown and a job runs.
HOME_POLL_MS: Final = 750
# 0.8.59: while nothing runs in the window (a paused or finished job, or none), Home looks again
# this rarely; a job that starts shows at once when Home is opened.
HOME_IDLE_POLL_MS: Final = 5_000
# 0.8.59: while a server run is queued or running, Home reads the runs this often (its percentage
# and time left move); once none is, the Home settings' refresh time again (30 s by default).
HOME_RUN_POLL_MS: Final = 2_000
# The journal's tabs (the former History, ui/history_workspace.py), in their order; 0.8.9 adds
# the former transaction drawer's table as "Recent jobs".
HISTORY_TABS: Final[dict[str, int]] = {
    "decisions": 0,
    "operations": 1,
    "file": 2,
    "filename": 3,
    "bulk": 4,
    "artwork": 5,
    "recovery_attention": 6,
    "jobs": 7,
}
_HOME_SETTINGS_FIELDS: Final = {
    "mirror": "musicbrainz_mirror_url",
    "plex": "plex_server_url",
    "media_servers": "media_server_jellyfin",
    **{
        kind: f"media_server_{kind}"
        for kind in ("jellyfin", "emby", "navidrome", "jriver", "kodi", "lidarr")
    },
    "acoustid": "fingerprint_executable",
    "acoustid_key": "acoustid_credential_ref",
    "assistant": "assistant_provider",
    "updates": "update_check_schedule",
    "sqlite_update": "sqlite_auto_update",
    "manifest": "library_manifest_check_schedule",
    "intake_settings": "intake_check_schedule",
    "player_history": "media_server_history_copy",
    "player_retry": "jriver_update_mode",
    # 0.8.59: the schedules Running and next lists.
    "deep_checkup": "library_checkup_deep_schedule",
    "accuracy_report": "accuracy_report_schedule",
    # 0.8.64: the overnight measurement of mood, tempo and key.
    "overnight_measure": "overnight_measure",
    # 0.8.59: a drive low on space (Configuration and health): the threshold it is measured by.
    "disk_space": "cache_space_warning_percent",
}
# 0.8.63 (T1002): a waiting need's Send opens that program's Send waiting changes.
_WAITING_PREVIEWS: Final = {
    "jriver_waiting": "jriverMediaServerSendWaiting",
    "kodi_waiting": "kodiMediaServerSendWaiting",
}
_HOME_SETTINGS_ACTIONS: Final = {
    "database": ("appearance_diagnostics", "databaseSizeStatus"),
    "backups": ("appearance_diagnostics", "databaseBackupButton"),
    "recovery": ("safety", "backupUsageStatus"),
}
# 0.8.59: a Configuration and health need copied from a banner opens what the banner's first
# button does: its destination is this prefix and the banner's key.
BANNER_DESTINATION: Final = "banner:"
# The window's jobs (MainWindow.job_thread keys) and how Home names them while they run.
_JOBS: Final[tuple[tuple[str, str], ...]] = (
    ("scan", "Scanning"),
    ("fingerprint", "Fingerprinting"),
    ("identification", "Researching"),
    ("audio_integrity", "Checking audio"),
    ("library_processing", "Processing the library"),
    ("full_auto", "Full Auto"),
    ("exact_duplicate", "Comparing duplicate files byte for byte"),
    ("library_delete", "Moving files to the Recycle Bin"),
    ("auto_deduplicate", "Removing duplicate copies"),
    ("cover_art", "Looking up covers"),
    ("artwork_preflight", "Checking a cover before writing"),
    ("artwork_mutation", "Embedding covers"),
    ("review_approval", "Recording an approval"),
    ("file_preflight", "Checking files before writing"),
    ("file_mutation", "Writing tags"),
    ("filename_preflight", "Checking new file names"),
    ("filename_mutation", "Renaming files"),
    ("maintenance", "Maintenance"),
    ("plex_sync", "Syncing Plex"),
    # 0.8.20: Synchronize now after a Recycle Bin move whose Plex rescan was unverified.
    ("plex_removal_rescan", "Asking Plex to rescan removed files' folders"),
)
# Jobs that report their progress in Review's progress line or status rather than the activity
# strip's status line (0.8.20: the approval, and the covers in Review's cover status).
_REVIEW_STATUS_JOBS: Final = frozenset({"file_mutation", "file_preflight", "review_approval"})
_COVER_STATUS_JOBS: Final = frozenset({"artwork_preflight", "artwork_mutation"})


@dataclass(frozen=True, slots=True)
class _HomeActivityRead:
    changes: tuple[RecentChange, ...]
    entries: tuple[ActivityEntry, ...] | None
    filename_undo: str | None
    removals_asked: tuple[str, ...]
    restorable: dict[str, str]
    playlist_recovery: list[dict[str, Any]] | None = None


@dataclass(frozen=True, slots=True)
class _HomeTrendsRead:
    days: int
    health: HomeHealth | None


@dataclass(frozen=True, slots=True)
class _HomeAlbumsRead:
    index: AlbumIndex | None
    counts: tuple[int, int, int] | None
    offer_index: bool


@dataclass(frozen=True, slots=True)
class _SavedChecks:
    """Home can be open before Tools. The worker reads the same facts in that case."""

    states: dict[str, ToolState]
    overview: CheckupRunOverview
    approvals: int | None
    plex: bool
    sidecars: bool
    refit: bool

    def findings(self, groups: int | None) -> ToolFindings:
        result = desktop_findings(
            self.states,
            overview=self.overview,
            plex_enabled=self.plex,
            tool_enabled=lambda key: key != "plex_sidecars" or self.sidecars,
            approvals=self.approvals,
            duplicates=groups,
        )
        return replace(result, clear=False) if self.refit else result


@dataclass(frozen=True, slots=True)
class _HomeQualityRead:
    paths: HealthPaths | None
    fingerprints: HealthFingerprints | None
    splits: str | None
    splits_checked: bool
    decode_line: str | None
    decode_damage: tuple[int, int] | None
    decode_checked: bool
    checkup: _SavedChecks | None
    # 0.8.63: the Library tracks an older version of the integrity audit checked.
    outdated: int | None = None
    # 0.8.64: the files the Full decode check found playing with glitches, and the verified files
    # of those in scope (said under All good).
    decode_glitches: int = 0
    decode_verified: tuple[int, int] = (0, 0)
    # 0.8.64: the overnight measurement's BPM and key suggestions to review, and their run.
    measured_suggestions: tuple[int, str | None] | None = None


@dataclass(frozen=True, slots=True)
class _StatusRead:
    runtime: HomeRuntime | None
    configuration: HomeConfiguration | None
    providers: HomeProviderHealth | None
    past_removals: int | None = None
    oldest_proposal_at: datetime | None = None
    decision_weeks: tuple[DecisionWeek, ...] = ()
    decision_pace: ReviewPace | None = None
    # 0.8.58: the bulk actions' figure, beside the one-at-a-time figure above.
    decision_bulk_pace: BulkReviewPace | None = None
    deep_checkup_plex_offer: str | None = None
    # 0.8.59: what each running run works on (paths: this computer's Home only).
    current_items: dict[str, str] = field(default_factory=dict)
    inbox: tuple[StatusRow, ...] = ()


def job_seconds(thread: object) -> float | None:
    """How long a job thread has run, from ``thread_lifetime.start_worker``'s mark."""

    started = thread_lifetime.started_at(thread)
    return None if started is None else max(0.0, time.monotonic() - started)


class ShellWiring(QObject):
    """Home, completion messages and notifications for one main window."""

    def __init__(self, window: Any, home: HomeWorkspace, *, root: QWidget) -> None:
        super().__init__(window)
        self._window = window
        self.home = home
        if window._defer_startup_work:
            home.defer_card_updates()
        self.toast_host = ToastHost(root)
        self.notifier = CompletionNotifier(
            window,
            setting=lambda: str(getattr(window._user_settings, "windows_notifications", "off")),
        )
        self._home_runner = TaskRunner(window)
        self._home_runner.succeeded.connect(self._on_home_read)
        self._home_runner.failed.connect(self._on_home_read_failed)
        self._home_runner.progress.connect(self._on_home_read_progress)
        self._home_wanted = False
        self._home_trends_wanted = False
        self._home_stale = True
        self._home_closed = False
        self._initial_library_read_done = False
        self._review_preload_started = False
        home.first_painted.connect(self._start_review_preload, Qt.ConnectionType.QueuedConnection)
        self._home_reads: deque[tuple[str, Work]] = deque()
        self._deferred_home: dict[str, object] = {}
        self._deferred_status: _StatusRead | None = None
        self._status_frames = DeferredSteps(self)
        self._status_pending_render: _StatusRead | None = None
        self._strip: QWidget | None = None
        self._filename_undo: str | None = None
        self._home_timer = QTimer(self)
        self._home_timer.setInterval(HOME_POLL_MS)
        self._home_timer.timeout.connect(self.follow_window)
        self._status_runner = TaskRunner(window)
        self._inbox_needs: tuple[StatusRow, ...] = ()
        self._status_runner.succeeded.connect(self._on_status_read)
        self._status_runner.failed.connect(self._on_status_failed)
        self._status_epoch = 0
        self._status_error = False
        self._status_runner.busy_changed.connect(self._resume_status_read)
        self._runtime_requested = False
        self._provider_requested = False
        self._runtime_timer = QTimer(self)
        self._runtime_timer.timeout.connect(self._request_status)
        self._runtime_interval_ms = 30_000
        # 0.8.59: Pause, Stop and Continue for the runs Running and next lists.
        self.run_controls = HomeRunControls(window)
        self.run_controls.changed.connect(self._after_run_control)
        self.run_controls.failed.connect(home.show_run_error)
        home.run_control_requested.connect(self._run_control)
        self._provider_timer = QTimer(self)
        self._provider_timer.timeout.connect(lambda: self._request_status(providers=True))
        self._home_configuration: HomeConfiguration | None = None
        self._home_providers: HomeProviderHealth | None = None
        self._home_runtime: HomeRuntime | None = None
        self._last_plex_offer_run: str | None = None
        self._past_removals: int | None = None
        self._saved_checks: _SavedChecks | None = None
        self._live_checks: LibraryCheckup | None = None
        self._last_findings: ToolFindings | None = None
        window.banners.area.changed.connect(self._show_home_status)
        # 0.8.62: the Needs you buttons in the other workspaces' title rows count the same rows
        # as Home's card, and their list opens a check's destination as Home does.
        needs_you = getattr(window, "needs_you", None)
        # 0.8.62: a new failure there also shows a short
        # message in the completion messages' corner, once start-up settled.
        self.failure_messages: FailureMessages | None = None
        if needs_you is not None:
            needs_you.destination_requested.connect(self._needs_destination)
            needs_you.home_requested.connect(self._needs_open_home)
            self.failure_messages = FailureMessages(needs_you, self.toast_host, self)
            # 0.9.13: the main menu says the same in its own box.
            needs_you.changed.connect(self._show_menu_notice)
            window.main_menu.notice_clicked.connect(self._needs_open_home)
        # 0.8.60: the library coverage needs (roots that need a rescan, a check that is due).
        window.scan_controller.coverage_status_changed.connect(self._show_home_status)
        self.apply_home_settings(window._user_settings, refresh=False)
        home.next_step_requested.connect(self._next_step)
        home.refresh_requested.connect(self.refresh_home)
        home.refresh_requested.connect(lambda: window.library_page.refresh_summary_for_table())
        home.trend_period_changed.connect(self._refresh_home_trends)
        home.destination_requested.connect(self._home_destination)
        home.figure_requested.connect(self._home_figure)
        home.local_job_requested.connect(self._open_home_job)
        home.history_requested.connect(lambda: self.open_history())
        # 0.8.6: the health panel's Open Analytics and its charts' drill-downs.
        home.analytics_requested.connect(lambda: self.open_workspace(Workspace.ANALYTICS))
        home.drill_requested.connect(self._home_drill)
        # Library health's albums line opens Library's Albums view on Needs attention.
        home.albums_requested.connect(self._open_albums)
        # 0.8.x (unreleased): the paths line's Shorten names previews the rename of its files.
        home.shorten_requested.connect(self._shorten_paths)
        self._health_paths: HealthPaths | None = None
        # 0.8.x (unreleased; part Y): the fingerprint lines' Retry and Show files.
        home.retry_fingerprints_requested.connect(self._retry_fingerprints)
        home.unreadable_requested.connect(self.open_unreadable_files)
        # Home reports all findings, even while songs are checked in Library.
        home.decode_verify_requested.connect(lambda: self.open_decode_verify(named=()))
        self._decode_page: DecodeVerifyPage | None = None
        home.split_albums_requested.connect(self._open_duplicate_albums)
        # 0.8.37 (part LE): the recovery folder line's Open Settings (Current backup usage).
        home.recovery_settings_requested.connect(
            lambda: window._open_documented_setting("safety", "backupUsageStatus")
        )
        self._health_fingerprints: HealthFingerprints | None = None
        self._unreadable_dialog: UnreadableFilesDialog | None = None
        # 0.8.36 part DQ: Duplicates > More > Past removals to review.
        self._swaps_dialog: DuplicateSwapsDialog | None = None
        self._embedded_swaps: DuplicateSwapsDialog | None = None
        # 0.8.62: the two dialogs' long writes are the window's jobs, so a paused one (kept on
        # disk) shows in the activity strip and on Home while its dialog is closed, also after a
        # restart, and Continue opens the dialog (``ui/dialog_write_job``).
        self.unreadable_removal = unreadable_removal_job(window, self._continue_unreadable_removal)
        self.duplicate_swaps_job = duplicate_swaps_job(window, self._continue_duplicate_swaps)
        # 0.8.9: a recent change opens Activity at its row.
        home.change_requested.connect(self.open_change)
        # 0.8.59: Your decisions' Apply…, Recent activity's Undo…, an opened row's changes.
        self.home_cards = HomeCardsWiring(window, home)
        # 0.8.59: Home's remembered choices (Library quality's Show N), read and saved off the
        # GUI thread.
        self.home_interface = HomeInterfaceStore(window, home)
        self._focus_messages = QShortcut(QKeySequence(FOCUS_SHORTCUT), window)
        self._focus_messages.setContext(Qt.ShortcutContext.WindowShortcut)
        self._focus_messages.activated.connect(self.toast_host.focus_newest)
        # 0.8.61: Alt+Left and Alt+Right; Cmd+[ and Cmd+] on macOS (ui/navigation_history.py).
        self._back = QShortcut(QKeySequence(BACK_SHORTCUT), window)
        self._back.setObjectName("historyBackShortcut")
        self._back.setContext(Qt.ShortcutContext.WindowShortcut)
        self._back.activated.connect(lambda: self._walk_shortcut(back=True))
        self._forward = QShortcut(QKeySequence(FORWARD_SHORTCUT), window)
        self._forward.setObjectName("historyForwardShortcut")
        self._forward.setContext(Qt.ShortcutContext.WindowShortcut)
        self._forward.activated.connect(lambda: self._walk_shortcut(back=False))
        # The mouse's back and forward buttons: presses the widgets under the pointer leave
        # to the window, and presses on scrolled views (tables, lists), which keep them.
        window.installEventFilter(self)

    # Completion messages ---------------------------------------------------------------------

    def announce(
        self,
        title: str,
        detail: str = "",
        *,
        view: Callable[[], None] | None = None,
        view_label: str = "View",
        undo: Callable[[], None] | None = None,
        job: object = None,
        elapsed_seconds: float | None = None,
        operation_id: str | None = None,
        attention: bool = False,
        failed: bool = False,
        on_results_page: bool = False,
    ) -> Toast | None:
        """A job finished: show its completion message and, when due, a Windows notification.

        ``job`` is the job's thread (its run time decides the notification); ``undo`` is the
        write's Undo slot, which asks for its own confirmation.
        """

        self.mark_home_stale()
        controller = getattr(self._window, "activity_controller", None)
        if controller is not None:
            controller.mark_stale()
        show_run = partial(self.open_change, "", operation_id) if operation_id else None
        toast = None
        if failed or not on_results_page:
            toast = self.toast_host.show_message(
                CompletionMessage(
                    title,
                    detail,
                    view=view,
                    view_label=view_label,
                    undo=undo,
                    persistent=failed,
                    tone="danger" if failed else "neutral",
                )
            )
        # 0.8.20: the activity strip says what finished, and when.
        surface = getattr(self._window, "job_surface_controller", None)
        strip_jobs = getattr(surface, "strip_jobs", None)
        if strip_jobs is not None:
            strip_jobs.finished(
                title,
                detail,
                job=job,
                view=show_run,
                undo=undo if operation_id else None,
                attention=attention or failed,
            )
        seconds = elapsed_seconds if elapsed_seconds is not None else job_seconds(job)
        self.notifier.notify(title, detail, elapsed_seconds=seconds, view=view)
        return toast

    def follow_activity_strip(self, strip: QWidget) -> None:
        """Keep the messages above ``strip`` (the activity strip and its drawer)."""

        self._strip = strip
        strip.installEventFilter(self)
        self.toast_host.set_bottom_margin(strip.sizeHint().height())

    # Views ----------------------------------------------------------------------------------

    def open_workspace(self, workspace: Workspace) -> None:
        self._window.navigation.setCurrentRow(int(workspace))

    def open_history(self, tab: str | None = None) -> None:
        """Open Activity (which replaced History) at the newest row of that kind (0.8.9)."""

        window = self._window
        if tab is not None and tab in HISTORY_TABS:
            window.history_controller.history_tabs.setCurrentIndex(HISTORY_TABS[tab])
        controller = getattr(window, "activity_controller", None)
        if controller is None:
            self.open_workspace(Workspace.ACTIVITY)
            return
        controller.open_latest(tab)

    def view_history(self, tab: str) -> Callable[[], None]:
        return lambda: self.open_history(tab)

    def select_journal_tab(self, tab: str) -> None:
        """Show one tab of Activity's journal (the former History tabs and Recent jobs)."""

        index = HISTORY_TABS.get(tab)
        if index is not None:
            self._window.history_controller.history_tabs.setCurrentIndex(index)

    def open_change(self, journal: str, operation_id: str) -> None:
        """Home's recent change: open Activity at the row that holds it."""

        del journal
        controller = getattr(self._window, "activity_controller", None)
        if controller is not None:
            controller.focus_operation(operation_id)

    def view_workspace(self, workspace: Workspace) -> Callable[[], None]:
        return lambda: self.open_workspace(workspace)

    def offer_duplicate_plex_refresh(self, finished: str, *, run_id: str | None = None) -> None:
        if self._window._safe_mode or not self._window._user_settings.plex_enabled:
            return
        if run_id is not None:
            if self._last_plex_offer_run == run_id:
                return
            self._last_plex_offer_run = run_id
        self.announce(
            finished,
            "Open Duplicates to read the latest Plex ratings, plays and playlists.",
            view=self.view_workspace(Workspace.DUPLICATES),
            view_label="Open Duplicates",
        )

    # Home -----------------------------------------------------------------------------------

    def apply_home_settings(self, settings: UserSettings, *, refresh: bool = True) -> None:
        self.home.set_sections(tuple(settings.home_sections))
        self.home.set_approval_pace_enabled(settings.home_show_approval_pace)
        self._runtime_interval_ms = settings.home_system_refresh_seconds * 1_000
        self._runtime_timer.setInterval(self._runtime_interval_ms)
        self._provider_timer.setInterval(settings.home_provider_refresh_minutes * 60_000)
        if refresh:
            self._discard_status_reads()
            self.mark_home_stale()
            if self._home_visible():
                self._request_status(providers=True)

    def _discard_status_reads(self) -> None:
        self._status_epoch += 1
        self._deferred_status = None
        self._status_frames.clear()
        self._status_pending_render = None
        self._status_runner.discard()

    def acoustid_key_stored(self) -> None:
        """Clear the need immediately. An earlier read must not restore it."""
        self._discard_status_reads()
        if self._home_configuration is not None:
            self._home_configuration = replace(
                self._home_configuration, acoustid_key_configured=True, acoustid_warning=False
            )
            self._show_home_status()
        elif self._home_visible():
            self._request_status(providers=True)

    def mark_home_stale(self) -> None:
        self._home_stale = True
        if self._home_visible():
            self.refresh_home()
        # 0.8.6: a completed job changes Analytics' figures too.
        analytics = getattr(self._window, "analytics_workspace", None)
        if analytics is not None:
            analytics.mark_stale()

    def _shorten_paths(self) -> None:
        """Library health's Shorten names: the rename preview of exactly the files whose path
        is too long to write (the one Rename confirmation; nothing changes before it)."""

        paths = self._health_paths
        controller = getattr(self._window, "filename_rename_controller", None)
        if paths is None:
            self._window.status_label.setText("Refresh Home to check the library path lengths.")
            return
        if not paths.paths:
            self._window.status_label.setText("There are no long library paths to shorten.")
            return
        if controller is None:
            self._window.status_label.setText("Shorten names is unavailable in this window.")
            return
        controller.shorten_paths(tuple(Path(path) for path in paths.paths))

    def _retry_fingerprints(self) -> None:
        """Preview the exact set of files from the last Home read before starting a retry."""

        facts = self._health_fingerprints
        controller = getattr(self._window, "fingerprint_controller", None)
        if facts is None:
            self._window.status_label.setText(
                "Refresh Home to check which fingerprints need a retry."
            )
            return
        if not facts.outdated_paths:
            self._window.status_label.setText("There are no older fingerprints to retry.")
            return
        if controller is None:
            self._window.status_label.setText("Retry fingerprints is unavailable in this window.")
            return
        if self._window._reject_start_while_busy():
            return
        scope = tuple(Path(path) for path in facts.outdated_paths)
        message = show_notice("box", self._window)
        message.setWindowTitle("Preview fingerprint retry")
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setText(f"Fingerprint {len(scope):,} files that failed on an older version?")
        message.setInformativeText(
            "The retry reads each file, keeps its audio and tags, and records the new result."
        )
        names = tuple(path.name for path in scope[:50])
        more = f"\n… and {len(scope) - len(names):,} more files." if len(scope) > len(names) else ""
        message.setDetailedText("\n".join(names) + more)
        start = message.addButton("Retry fingerprints", QMessageBox.ButtonRole.AcceptRole)
        cancel = message.addButton(QMessageBox.StandardButton.Cancel)
        message.setDefaultButton(cancel)
        message.exec()
        if message.clickedButton() is not start or self._window._reject_start_while_busy():
            return
        self._window._automatic_fingerprint_cycle = False
        controller.start_fingerprinting_paths(scope, automatic=False)
        self.mark_home_stale()

    def open_unreadable_files(self) -> None:
        """Library health's Show files (0.8.x, part Y): the Unreadable files list."""

        from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog

        dialog = self._unreadable_dialog
        if dialog is not None and self._show_existing_tool_dialog(dialog):
            return
        dialog = UnreadableFilesDialog(self._window)
        self._unreadable_dialog = dialog
        dialog.finished.connect(self._unreadable_closed)
        dialog.open()
        dialog.refresh()

    def _continue_unreadable_removal(self, saved: JobCheckpoint) -> bool:
        """0.8.62: Continue of a paused removal of unreadable files opens the list, which
        checks the files left again and asks for the confirmation again."""

        self.open_unreadable_files()
        dialog = self._unreadable_dialog
        return dialog is not None and dialog.continue_removal(saved)

    def _continue_duplicate_swaps(self, saved: JobCheckpoint) -> bool:
        """0.8.62: Continue of paused swaps opens Past removals to review, which checks the
        swaps left again and asks for the confirmation again."""

        dialog, created = self._show_duplicate_swaps()
        if created:
            dialog.refresh()
        return dialog.continue_swaps(saved)

    def open_decode_verify(self, *, named: tuple[Path, ...] | None = None) -> None:
        """Keep the current run. Only an unspecified scope inherits the Library selection."""

        page = self._decode_page
        if page is None:
            from beatneat.ui.decode_verify_dialog import DecodeVerifyPage
            from beatneat.ui.tools_open_audio import open_flagged_repairs

            page = DecodeVerifyPage(self._window)
            page.repair_requested.connect(
                lambda songs: open_flagged_repairs(self._window.tools_wiring, songs)
            )
            page.activity_requested.connect(lambda: self.open_workspace(Workspace.ACTIVITY))
            self._decode_page = page
        page.open_selection(
            *(
                (named, len(named))
                if named is not None
                else self._window.tools_wiring._selected_audio_scope()
            )
        )
        self._window.tools_wiring.show_tool_form(page)

    def show_past_removals_tab(self, workspace: DuplicatesWorkspace) -> None:
        if self._embedded_swaps is None:
            from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog

            dialog = DuplicateSwapsDialog(
                self._window, parent=workspace.past_removals, embedded=True
            )
            workspace.past_removals_layout.addWidget(dialog, 1)
            workspace.recheck.toggled.connect(dialog.setVisible)
            dialog.setVisible(workspace.recheck.isChecked())
            dialog.pending_count_changed.connect(
                self._window.tools_wiring.update_duplicate_past_count
            )
            self._embedded_swaps = dialog
        self._embedded_swaps.refresh()

    def open_duplicate_swaps(self) -> None:
        dialog, created = self._show_duplicate_swaps()
        if created:
            dialog.refresh()

    def review_duplicate_preview(
        self, preview: dict[str, Any], write_blocker: Callable[[], str | None]
    ) -> bool:
        dialog, _created = self._show_duplicate_swaps()
        return dialog.confirm_preview(preview, write_blocker=write_blocker)

    def _show_duplicate_swaps(self) -> tuple[DuplicateSwapsDialog, bool]:
        """Duplicates > More > Past removals to review (0.8.36 part DQ): the re-audit's swap
        proposals for review."""

        from beatneat.ui.duplicate_swaps_dialog import DuplicateSwapsDialog

        dialog = self._swaps_dialog
        if dialog is not None and self._show_existing_tool_dialog(dialog):
            return dialog, False
        dialog = DuplicateSwapsDialog(self._window)
        self._swaps_dialog = dialog
        dialog.finished.connect(self._swaps_closed)
        dialog.open()
        return dialog, True

    @staticmethod
    def _show_existing_tool_dialog(dialog: DuplicateSwapsDialog | UnreadableFilesDialog) -> bool:
        """Keep a running tool available after its window is closed. Release settled windows."""

        try:
            if dialog.isVisible():
                dialog.raise_()
                dialog.activateWindow()
                return True
            if dialog.busy:
                dialog.open()
                return True
            dialog.shutdown()
            dialog.deleteLater()
        except RuntimeError:  # deleted with its window
            pass
        return False

    def _swaps_closed(self, _result: int) -> None:
        dialog = self._swaps_dialog
        if dialog is not None and not dialog.busy:
            self._swaps_dialog = None
            dialog.deleteLater()
        self.mark_home_stale()

    def _unreadable_closed(self, _result: int) -> None:
        dialog = self._unreadable_dialog
        if dialog is not None and not dialog.busy:
            self._unreadable_dialog = None
            dialog.deleteLater()
        self.mark_home_stale()
        model = getattr(self._window, "inventory_model", None)
        if model is not None:
            model.reload()

    def _open_duplicate_albums(self) -> None:
        """Library health's Open Duplicate albums (0.8.x, part Y9)."""

        wiring = getattr(self._window, "tools_wiring", None)
        if wiring is not None:
            wiring.open_tool_window("album_duplicates")

    def _open_albums(self) -> None:
        opener = getattr(self._window, "open_albums", None)
        if callable(opener):
            opener("needs_attention")

    def _home_drill(self, drill: object) -> None:
        opener = getattr(self._window.library_page, "open_analytics_drill", None)
        if callable(opener):
            opener(drill, None)

    def on_workspace_changed(self, index: int) -> None:
        # 0.8.62: the notices wait in the Needs you list of each workspace's title row (Home
        # lists them in Configuration and health); another workspace closes the list.
        needs_you = getattr(self._window, "needs_you", None)
        if needs_you is not None:
            needs_you.set_workspace(index)
        if index == Workspace.HOME:
            deferred, self._deferred_home = self._deferred_home, {}
            if not self._home_stale:
                for result in deferred.values():
                    self._render_home_section(result)
            status, self._deferred_status = self._deferred_status, None
            if status is not None:
                self._render_status_read(status)
            self.follow_window()
            self._home_timer.start()
            self._runtime_timer.start()
            self._provider_timer.start()
            if self._home_stale:
                self.refresh_home()
            else:
                self._request_status(providers=self._home_providers is None)
        else:
            self._home_timer.stop()
            self._runtime_timer.stop()
            self._provider_timer.stop()
        self._show_home_status()

    def _request_status(self, *, providers: bool = False) -> None:
        self._runtime_requested = True
        self._provider_requested |= providers
        self._resume_status_read(False)

    def _runs_active(self) -> bool:
        runtime = self._home_runtime
        return runtime is not None and any(
            card.status in {"queued", "running"} for card in runtime.runs
        )

    def refresh_media_server_needs(self) -> None:
        """0.8.63 (T1002): after an Apply's media server follow-up, read the programs'
        saved health again even while Home is hidden, so Needs you shows a program that
        did not answer, or its waiting changes, at once."""

        self._provider_requested = True
        self._resume_status_read(False, anywhere=True)

    def _resume_status_read(self, busy: bool, *, anywhere: bool = False) -> None:
        if busy or self._status_runner.busy or not (anywhere or self._home_visible()):
            return
        if not (self._runtime_requested or self._provider_requested):
            return
        # Running and next can publish before the more expensive decision and health reads.
        detailed = not self._runtime_requested
        if detailed:
            self._provider_requested = False
        else:
            self._runtime_requested = False
        settings = self._window._user_settings
        epoch = self._status_epoch
        quick = not detailed and not self._provider_requested and self._runs_active()

        def start() -> None:
            if (anywhere or self._home_visible()) and epoch == self._status_epoch:
                launched = self._status_runner.start(
                    f"home_status:{epoch}",
                    lambda _progress: self._read_status(settings, detailed=detailed, quick=quick),
                )
                if not launched:
                    self._runtime_requested |= not detailed
                    self._provider_requested |= detailed

        self._window._when_constructed(start)

    def _read_status(
        self, settings: UserSettings, *, detailed: bool, quick: bool = False
    ) -> _StatusRead:
        session_factory = self._window._session_factory
        database = database_path_of(session_factory)
        if database is None:
            return _StatusRead(None, None, None)
        if not detailed:
            runtime = read_home_runtime(session_factory, settings, database)
            current = self._read_current_items(runtime)
            offer = None if quick else self._read_deep_checkup_plex_offer(settings)
            inbox: tuple[StatusRow, ...] = ()
            if settings.intake_folders:
                from beatneat.ui.inbox_progress import home_needs

                service = self._window._create_ui_automation_service()
                inbox = home_needs(service.invoke("library.intake.status", {})["folders"])
            return _StatusRead(
                runtime,
                None,
                None,
                deep_checkup_plex_offer=offer,
                current_items=current,
                inbox=inbox,
            )
        with session_factory() as session:
            roots = tuple(root.path for root in RootRepository(session).list_roots())
            proposal_at = oldest_proposal(session)
            now = datetime.now(UTC)
            weeks = recent_decision_weeks(session, now=now)
            paces = (
                recent_review_paces(session, now=now, settings=settings)
                if settings.home_show_approval_pace
                else None
            )
        key, fpcalc = fingerprint_health(settings)
        configuration = read_home_configuration(
            settings, database, roots=roots, acoustid_key_configured=key, fpcalc=fpcalc
        )
        return _StatusRead(
            None,
            configuration,
            read_home_provider_health(settings, database.parent, session_factory=session_factory),
            past_removals=past_removals_to_review(session_factory),
            oldest_proposal_at=proposal_at,
            decision_weeks=weeks,
            decision_pace=None if paces is None else paces.single,
            decision_bulk_pace=None if paces is None else paces.bulk,
        )

    def _read_current_items(self, runtime: HomeRuntime) -> dict[str, str]:
        """What each running run works on (its message or current item), for its monospace
        line; read here, never in ``system.status`` (it can be a path)."""

        running = [card.run_id for card in runtime.runs if card.status == "running"]
        if not running:
            return {}
        with self._window._session_factory() as session:
            return OperationRunRepository(session.connection()).home_current_items(running)

    def _read_deep_checkup_plex_offer(self, settings: UserSettings) -> str | None:
        cache = self._window._cache_dir
        if cache is None or not settings.plex_enabled:
            return None
        if getattr(settings, "library_checkup_deep_schedule", "off") == "off":
            return None
        from beatneat.automation.duplicate_plex_refresh import configuration_key
        from beatneat.automation.duplicate_plex_snapshot import PlexFactsStore
        from beatneat.db.operation_run_repository import OperationRunRepository

        configuration = configuration_key(settings)
        if configuration is None:
            return None
        with self._window._session_factory() as session:
            completion = OperationRunRepository(
                session.connection()
            ).latest_scheduled_deep_checkup()
        if completion is None:
            return None
        run_id, raw_completed = completion
        observed = PlexFactsStore(cache).duplicate_groups(configuration, include_groups=False)
        completed = timestamp(raw_completed)
        observed_at = timestamp(observed.observed_at)
        if completed is not None and (observed_at is None or observed_at < completed):
            return run_id
        return None

    def _on_status_read(self, _phase: str, result: object) -> None:
        if _phase != f"home_status:{self._status_epoch}" or not isinstance(result, _StatusRead):
            return
        self._status_error = False
        self._home_runtime = result.runtime or self._home_runtime
        self._home_configuration = result.configuration or self._home_configuration
        self._home_providers = result.providers or self._home_providers
        if result.runtime is not None:
            self._inbox_needs = result.inbox
            # 0.8.59: a queued or running server run is read every 2 s; else rarely.
            interval = HOME_RUN_POLL_MS if self._runs_active() else self._runtime_interval_ms
            if self._runtime_timer.interval() != interval:
                self._runtime_timer.setInterval(interval)
        if result.deep_checkup_plex_offer is not None:
            self.offer_duplicate_plex_refresh(
                "Weekly deep check-up finished", run_id=result.deep_checkup_plex_offer
            )
        if result.configuration is not None:
            self._past_removals = result.past_removals
            if result.configuration.last_backup is not None:
                self._window.maintenance_controller.show_verified_backup(
                    result.configuration.last_backup
                )
        if self._home_visible():
            self._render_status_read(result)
        else:
            self._deferred_status = self._merge_status_render(self._deferred_status, result)
        self._show_home_status()

    @staticmethod
    def _merge_status_render(previous: _StatusRead | None, result: _StatusRead) -> _StatusRead:
        if previous is None:
            return result
        if result.configuration is not None:
            if result.runtime is not None:
                return result
            return replace(result, runtime=previous.runtime, current_items=previous.current_items)
        if result.runtime is not None:
            return replace(previous, runtime=result.runtime, current_items=result.current_items)
        return previous

    def _render_status_read(self, result: _StatusRead) -> None:
        if self._window._defer_startup_work:
            self._status_pending_render = self._merge_status_render(
                self._status_pending_render, result
            )
            self._status_frames.replace(self._render_status_steps(self._status_pending_render))
        else:
            for _ in self._render_status_steps(result):
                pass

    def _render_status_steps(self, result: _StatusRead) -> Generator[None, None, None]:
        if self._home_visible() and result.runtime is not None:
            self.home.set_runtime(result.runtime, result.current_items)
            yield
        if not self._home_visible():
            self._deferred_status = self._merge_status_render(self._deferred_status, result)
        elif result.configuration is not None:
            self.home.set_oldest_proposal(result.oldest_proposal_at)
            self.home.set_decisions(
                result.decision_weeks, result.decision_pace, result.decision_bulk_pace
            )
            self._show_home_queue_counts()
        self._status_pending_render = None

    def _on_status_failed(self, phase: str, _message: str) -> None:
        if phase == f"home_status:{self._status_epoch}":
            self._status_error = True
            self._show_home_status()

    def _show_home_status(self) -> None:
        """Home's Configuration and health rows, and (0.8.62) the Needs you buttons' count:
        the buttons follow the notices on every page, Home only while it shows."""

        window = self._window
        area = window.banners.area
        needs_you = getattr(window, "needs_you", None)
        home_visible = self._home_visible()
        if not home_visible and needs_you is None:
            return
        rows: tuple[StatusRow, ...] = ()
        if self._home_configuration is not None:
            rows = configuration_rows(
                self._home_configuration,
                self._home_runtime,
                self._home_providers,
                read_only=window._safe_mode or window.database_writer_state != "ready",
                recovery_configured=bool(window._user_settings.backup_directory),
                plex_updates_waiting=window.plex_sync_controller.pending_automatic_count,
                backup_phase=window.maintenance_controller.backup_phase,
                stopped_here=window.writer_lease_controller.drained_server is not None,
            )
        # 0.8.60: the Library page's coverage notice is a need here.
        rows += self._inbox_needs
        rows += coverage_rows(window.scan_controller.library_coverage_status)
        rows += moved_folder_rows(window.scan_controller.missing_folders)
        if self._status_error:
            rows += (
                StatusRow(
                    "Dashboard check",
                    msg.HOME_RETRY_STATUS(),
                    msg.HOME_COULD_NOT_READ(),
                    "attention",
                    destination="refresh",
                    need=msg.HOME_STATUS_ERROR(),
                    why=msg.HOME_RETRY_STATUS(),
                    action=msg.HOME_REFRESH(),
                    failing=True,
                    icon="alert",
                ),
            )
        titles = {row.label for row in rows}
        for banner in area.banners():
            spec = banner.spec
            # 0.8.59: a banner's need opens what the banner's first button opens (on Home the
            # banner area is hidden and its needs are listed in Configuration and health).
            first = spec.actions[0].label if spec.actions else ""
            opens = f"{BANNER_DESTINATION}{spec.key}" if first else ""
            if spec.key == "writer" and "Writing" in titles:
                # 0.8.62: the row stands for the notice (the Needs you list shows the notice).
                rows = tuple(
                    (
                        replace(row, destination=opens, action=first, banner=spec.key)
                        if first
                        else replace(row, banner=spec.key)
                    )
                    if row.label == "Writing" and row.tone == "attention"
                    else row
                    for row in rows
                )
                continue
            if spec.title not in titles:
                tone: Tone = "attention" if spec.tone in {"warning", "danger"} else "neutral"
                rows += (
                    StatusRow(
                        spec.title,
                        spec.text,
                        "Needs you" if tone == "attention" else "Notice",
                        tone,
                        destination=opens,
                        need=spec.title if tone == "attention" else "",
                        why=split_detail(spec.text)[0],
                        action=first,
                        failing=spec.tone == "danger",
                        icon="warning" if tone == "attention" else "state_info",
                        banner=spec.key,
                    ),
                )
                titles.add(spec.title)
        if home_visible:
            self.home.set_status_rows(rows)
        if needs_you is not None:
            # The rows before Home's first read of its checks carry the notices only: the
            # first rows with the checks are what was there at start (no failure message).
            needs_you.set_rows(rows, checks_read=self._home_configuration is not None)

    @Slot()
    def _show_menu_notice(self) -> None:
        """0.9.13: what Needs you says, in the main menu's words. Nothing is read here."""

        window = self._window
        needs_you = window.needs_you
        if window._safe_mode:
            writer = msg.NAV_SAFE_MODE()
        elif window.database_writer_state == "recovering":
            writer = msg.NAV_FINISHING()
        else:
            holder = window.writer_lease_controller._database_writer
            writer = menu_writer_text(getattr(holder, "holder_record", None))
        backup = getattr(self._home_configuration, "last_backup", None)
        last_copy = ""
        if backup is not None:
            days = (datetime.now(UTC) - backup.completed_at).days
            last_copy = msg.NAV_COPY_DAYS(n=days) if days > 0 else msg.NAV_COPY_TODAY()
        window.main_menu.show_notice(
            menu_notice(needs_you.rows(), needs_you.summary, writer=writer, last_copy=last_copy)
        )

    def arm_failure_messages(self) -> None:
        """0.8.62: start-up has settled; a new failure in Needs you shows a message from now
        on (the failures from before wait in the list without one)."""

        if self.failure_messages is not None:
            self.failure_messages.arm()

    def _needs_destination(self, destination: str) -> None:
        """0.8.62: a check's button in the Needs you list opens what Home's card opens; Home's
        own Refresh opens Home first (it reads what Home shows)."""

        if destination == "refresh":
            self.open_workspace(Workspace.HOME)
        self._home_destination(destination)

    def _needs_open_home(self) -> None:
        """0.8.62: the Needs you list's Open Home: Home, at Configuration and health."""

        self.open_workspace(Workspace.HOME)
        QTimer.singleShot(0, self.home.reveal_needs)

    def refresh_home(self) -> None:
        """Reread the library facts and refresh the dashboard's saved health."""

        window = self._window
        self._home_stale = False
        if window._defer_startup_work:
            self.home.clear_library_totals(msg.HOME_UPDATING_TOTALS())
        self._request_status(providers=True)
        if not window._defer_startup_work:
            for phase, work in self._plan_home_reads():
                self._apply_home_section(phase, work(lambda *_progress: None))
            return
        self._home_wanted = True
        window._when_constructed(self._start_home_read)

    @Slot(int)
    def _refresh_home_trends(self, _days: int) -> None:
        self._home_trends_wanted = True
        self._window._when_constructed(self._start_home_read)

    def _start_home_read(self) -> None:
        if self._home_runner.busy or self._home_closed:
            return
        if self._home_wanted:
            self._home_wanted = self._home_trends_wanted = False
            self._deferred_home.clear()
            self._home_reads = deque(self._plan_home_reads())
        elif self._home_trends_wanted:
            self._home_trends_wanted = False
            self._home_reads = deque(item for item in self._home_reads if item[0] != "trends")
            self._home_reads.appendleft(("trends", self._home_trends_work()))
        if self._home_reads:
            phase, work = self._home_reads.popleft()
            self._home_runner.start(phase, work)

    def _plan_home_reads(self) -> list[tuple[str, Work]]:
        factory = self._window._session_factory
        settings = self._window._user_settings
        controller = getattr(self._window, "albums_controller", None)
        index = None if controller is None or controller.stale else controller.index
        return [
            ("library", lambda _: read_home_overview(factory, with_changes=False)),
            ("activity", lambda _: self._read_home_activity(factory)),
            ("trends", self._home_trends_work()),
            ("albums", lambda _: self._read_home_albums(factory, index)),
            ("quality", lambda progress: self._read_home_quality(factory, settings, progress)),
        ]

    def _home_trends_work(self) -> Work:
        factory = self._window._session_factory
        days = self.home.trend_days
        return lambda _: self._read_home_trends(factory, days)

    @staticmethod
    def _read_home_activity(factory: SessionFactory) -> _HomeActivityRead:
        # Activity includes Plex syncs, conversions and failures. The journal-only fallback
        # stays available if that richer feed could not be read.
        try:
            feed = read_home_activity(factory, limit=CHANGE_ROWS_READ)
        except Exception:
            changes = read_recent_changes(factory, limit=CHANGE_ROWS_READ)
            entries = None
        else:
            entries = feed.entries
            changes = tuple(entry.change for entry in entries if entry.change is not None)
        filename_undo: str | None = None
        if any(
            change.journal == "filename" and change.operation_id is not None and not change.undone
            for change in changes
            if not change.is_undo
        ):
            latest = FilenameRenameEventStore(factory).latest_undoable_apply()
            filename_undo = None if latest is None else latest.operation_id
        try:
            asked, restorable = read_restorable_removals(factory, changes)
        except Exception:  # Undo still knows the removals from this session.
            asked, restorable = (), {}
        from beatneat.automation.plex_arrange_state import change_of
        from beatneat.db.plex_arrange_journal import PlexArrangeJournal

        pending = [change_of(head).document() for head in PlexArrangeJournal(factory).open_heads()]
        return _HomeActivityRead(changes, entries, filename_undo, asked, restorable, pending)

    @staticmethod
    def _read_home_trends(factory: SessionFactory, days: int) -> _HomeTrendsRead:
        from beatneat.application.home_files import written_songs

        health = None
        with suppress(Exception):  # the panel reports a read failure
            health = replace(
                read_home_health(factory, trend_days=days),
                recent_changes=written_songs(factory, days),
            )
        return _HomeTrendsRead(days, health)

    @staticmethod
    def _read_home_albums(factory: SessionFactory, index: AlbumIndex | None) -> _HomeAlbumsRead:
        offer_index = index is None
        if offer_index:
            with suppress(Exception):  # the Albums view can still read its own index
                index = read_album_index(factory)
        return _HomeAlbumsRead(index, None if index is None else home_counts(index), offer_index)

    @staticmethod
    def _read_home_quality(
        factory: SessionFactory, settings: UserSettings, progress: Progress
    ) -> _HomeQualityRead:
        progress(0, 5, "Reading path lengths…")
        paths = None
        with suppress(Exception):
            paths = health_paths(factory, settings)
        progress(1, 5, "Reading fingerprint results…")
        fingerprints = None
        with suppress(Exception):
            fingerprints = health_fingerprint_failures(factory, settings)
        progress(2, 5, "Reading Plex album checks…")
        splits = None
        with suppress(Exception):
            from beatneat.automation.plex_split_merge import pending_line

            database = database_path_of(factory)
            splits = None if database is None else pending_line(database.parent)
        splits_checked = (
            settings.plex_enabled and settings.plex_merge_split_albums_after_writes != "off"
        )
        progress(3, 5, "Reading full decode results…")
        decode_line = None
        decode_checked = False
        decode_damage = None
        decode_glitches = 0
        decode_verified = (0, 0)
        with suppress(Exception):
            from beatneat.application.decode_damage import health_decode

            decode = health_decode(factory)
            decode_line, decode_checked = decode.line, decode.checked
            decode_damage = (decode.damaged + decode.undecodable, decode.undecodable)
            decode_glitches = decode.glitches
            decode_verified = (decode.verified, decode.in_scope)
        progress(4, 5, "Reading the last library check-up…")
        checkup = None
        with suppress(OSError, SQLAlchemyError):
            from beatneat.ui.tools_workspace import _read_refit, _waiting_approvals

            states = read_tool_states(factory)
            covers = states.get("cover_facts")
            overview = read_checkup_run_overview(
                factory, current_scope_tracks=None if covers is None else covers.scope_tracks
            )
            checkup = _SavedChecks(
                states,
                overview,
                _waiting_approvals(factory),
                settings.plex_enabled,
                settings.plex_music_nfo_enabled,
                _read_refit(factory) is not None,
            )
        outdated = None
        with suppress(OSError, SQLAlchemyError):
            from beatneat.automation.integrity_recheck_runs import count_outdated

            outdated = count_outdated(factory)
        suggestions = None
        with suppress(OSError, SQLAlchemyError):
            from beatneat.application.overnight_measure_home import overnight_suggestions

            database = database_path_of(factory)
            if database is not None:
                suggestions = overnight_suggestions(factory, database.parent)
        return _HomeQualityRead(
            paths,
            fingerprints,
            splits,
            splits_checked,
            decode_line,
            decode_damage,
            decode_checked,
            checkup,
            outdated,
            decode_glitches,
            decode_verified,
            suggestions,
        )

    def _on_home_read_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase == "quality" and not self._home_wanted and self._home_visible():
            # A worker emits the English stage. Render its caption in the GUI's catalog.
            stages = (
                msg.HOME_READ_PATHS,
                msg.HOME_READ_PRINTS,
                msg.HOME_READ_PLEX,
                msg.HOME_READ_DECODE,
                msg.HOME_READ_LAST,
            )
            stage = next((item() for item in stages if item.text == text), text)
            self.home.set_quality_reading(
                msg.HOME_READ_PROGRESS(step=stage, done=done, total=total)
            )

    def _on_home_read(self, phase: str, result: object) -> None:
        if not self._home_wanted:
            self._apply_home_section(phase, result)
            if phase == "library":
                self._initial_library_read_done = True
                self._start_review_preload()
        self._start_home_read()

    def _on_home_read_failed(self, phase: str, message: str) -> None:
        if not self._home_wanted:
            if phase == "library":
                self.home.clear_library_totals(msg.HOME_READ_ERROR())
                self.home.status_label.setToolTip(message[:500])
                self._home_stale = True
                self._initial_library_read_done = True
                self._start_review_preload()
            elif phase == "activity":
                self.home.set_activity_read_failed()
            elif phase == "quality":
                self.home.set_quality_reading(msg.HOME_CHECKS_ERROR())
        self._start_home_read()

    @Slot()
    def _start_review_preload(self) -> None:
        if self._home_closed or self._review_preload_started or not self._initial_library_read_done:
            return
        if self.home.isVisible() and not self.home.has_painted:
            return
        self._review_preload_started = True
        self._window.review_queue_controller.load_review_queue_at_start()

    def _apply_home_section(self, phase: str, result: object) -> None:
        if isinstance(result, _HomeActivityRead):
            if result.playlist_recovery is not None:
                from beatneat.ui.tools_open_plex import show_playlist_recovery

                show_playlist_recovery(self._window, result.playlist_recovery)
            self._filename_undo = result.filename_undo
            delete = getattr(self._window, "library_delete_controller", None)
            if delete is not None:
                delete.remember_restorable(result.removals_asked, result.restorable)
        elif isinstance(result, _HomeAlbumsRead):
            controller = getattr(self._window, "albums_controller", None)
            if result.offer_index and result.index is not None and controller is not None:
                controller.offer_index(result.index)
        elif isinstance(result, _HomeQualityRead):
            self._health_paths = result.paths
            self._health_fingerprints = result.fingerprints
        if self._window._defer_startup_work and not self._home_visible():
            self._deferred_home[phase] = result
        else:
            self._render_home_section(result)

    def _render_home_section(self, result: object) -> None:
        if isinstance(result, HomeOverview):
            self.home.set_library_status(result)
            self._window.review_page.set_inbox_waits(result.intake_count)
        elif isinstance(result, _HomeActivityRead):
            self.home.set_recent_activity(result.changes, result.entries)
            self.home_cards.refresh_actions()
        elif isinstance(result, _HomeTrendsRead) and result.days == self.home.trend_days:
            self.home.set_health(result.health)
        elif isinstance(result, _HomeAlbumsRead):
            self.home.set_albums_line(home_line(result.counts), counts=result.counts)
        elif isinstance(result, _HomeQualityRead):
            self.home._when_quality_ready("checks", lambda: self._render_home_quality(result))

    def _render_home_quality(self, read: _HomeQualityRead) -> None:
        self.home.set_quality_reading("")
        self._saved_checks = read.checkup
        self._last_findings = None
        self._refresh_home_findings()
        self.home.set_paths_line(
            None if read.paths is None else read.paths.line, checked=read.paths is not None
        )
        self.home.set_fingerprint_facts(read.fingerprints)
        self.home.set_splits_line(read.splits, checked=read.splits_checked)
        verified, in_scope = read.decode_verified
        self.home.set_decode_line(
            read.decode_line,
            checked=read.decode_checked,
            glitches=read.decode_glitches,
            verified=verified,
            in_scope=in_scope,
        )
        if read.decode_damage is not None:
            self.home.set_decode_damage(*read.decode_damage)
        if read.outdated is not None:
            self.home.set_outdated_audits(read.outdated)
        if read.measured_suggestions is not None:
            count, run_id = read.measured_suggestions
            self._measured_suggestions_run = run_id
            self.home.set_measured_suggestions(count)
        self.show_recovery_line()
        self._show_home_queue_counts()

    def show_recovery_line(self) -> None:
        """Library health's recovery folder line, from the last measurement in memory (0.8.37,
        part LE; no I/O): at each Home read and when a background measurement lands."""

        controls = getattr(self._window, "backup_controls", None)
        if controls is not None:
            self.home.set_recovery_line(controls.home_recovery_line())

    def _home_visible(self) -> bool:
        window = self._window
        stack = getattr(window, "workspace_stack", None)
        return stack is not None and stack.currentWidget() is self.home

    def first_home_read(self) -> bool | None:
        """Whether Home's library summary has arrived since the window opened (a failed read
        counts: Home says so); None while another workspace is shown (0.8.64: the start-up
        window waits for it before it shows a window that opens on Home)."""

        if not self._home_visible():
            return None
        return self._initial_library_read_done

    def follow_window(self) -> None:
        """Home's running jobs and duplicate group count from the window's cached state."""

        window = self._window
        controls = [*window.controller_jobs(), *window.tool_jobs()]
        controlled = {job.key for job in controls if job.progress.started or job.can_continue()}
        shown = [job for job in controls if job.active() or job.can_continue()]
        owned = {run_id for job in shown if (run_id := window_job_run_id(job)) is not None}
        self.home.set_local_job_controls(
            controls,
            operations={job.key: window_job_operation(job) for job in shown},
            owned_runs=frozenset(owned | self.run_controls.owned_run_ids()),
        )
        others = tuple(job for job in self.running_jobs() if job.key not in controlled)
        self.home.set_running_jobs(others)
        self._show_home_status()
        self._show_home_queue_counts()
        self.home_cards.refresh_actions()
        # 0.8.59: follow the window often only while one of its jobs runs.
        busy = bool(others) or any(job.active() and job.state != "paused" for job in controls)
        interval = HOME_POLL_MS if busy else HOME_IDLE_POLL_MS
        if self._home_timer.interval() != interval:
            self._home_timer.setInterval(interval)

    def _show_home_queue_counts(self) -> None:
        self._refresh_home_findings()
        rail = getattr(self._window, "navigation_rail", None)
        if rail is not None:
            self.home.set_duplicate_counts(
                groups=rail.duplicate_groups, past_removals=self._past_removals
            )

    def _refresh_home_findings(self) -> None:
        tools = getattr(self._window, "tools_workspace", None)
        page = getattr(tools, "_checkup", None)
        if isinstance(page, LibraryCheckup) and page is not self._live_checks:
            self._live_checks = page
            page.changed.connect(self._refresh_home_findings)
        if self._live_checks is not None and self._live_checks.has_results:
            result = self._live_checks.findings
        elif self._saved_checks is not None:
            wiring = getattr(self._window, "tools_wiring", None)
            counts = getattr(wiring, "_duplicate_counts", None)
            result = self._saved_checks.findings(None if counts is None else counts[0])
        else:
            return
        if self._last_findings != result:
            self._last_findings = result
            self._show_home_findings(result)

    def _show_home_findings(self, result: ToolFindings) -> None:
        summary = result.summary()
        key = summary.largest_tool or ""
        entry = DUPLICATES_ENTRY if key == DUPLICATES_ENTRY.key else TOOLS_BY_KEY.get(key)
        name = tool_name(key, entry.name) if entry is not None else ""
        self.home.set_checkup_summary(
            # Home hides an undated result. Before the first check, date the queue observation
            # only here, never in the Library check-up history.
            checked_at=summary.checked_at or (datetime.now(UTC) if summary.findings else None),
            findings=summary.findings,
            largest=f"{name}, {summary.largest_count:,}" if name and summary.largest_count else "",
            clear=summary.clear,
        )

    def running_jobs(self) -> tuple[RunningJob, ...]:
        window = self._window
        jobs: list[RunningJob] = []
        strip_used = False
        controller_jobs = window.controller_jobs()
        # 0.8.22: a job on the job base names its progress against the whole scope and
        # its estimated time left (0.8.61: "54,321 of 147,907 files done · 37% · about 1 h 20
        # min left").
        lines = {
            job.key: job.line() for job in controller_jobs if job.active() and job.progress.started
        }
        for attribute, label in _JOBS:
            thread = window.job_thread(attribute)
            if thread is None:
                continue
            known = lines.get(attribute, "")
            elapsed = None if known else job_seconds(thread)
            timed = bool(known) or elapsed is not None
            job_line = known if elapsed is None else msg.WORK_ELAPSED(n=int(elapsed))
            if attribute == "maintenance":
                maintenance = window.maintenance_controller
                detail = " · ".join(
                    part for part in (maintenance.activity_detail, job_line) if part
                )
                jobs.append(RunningJob(maintenance.job.label, detail, key=attribute))
                continue
            if attribute == "identification" and (
                getattr(window.identification_controller, "_identification_mode", "")
                == "deep_research"
            ):
                label = "Deep research"
            if attribute in _REVIEW_STATUS_JOBS:
                line = getattr(window.review_page, "review_progress", None)
                status = getattr(window.review_page, "review_action_status", None)
                detail = (
                    line.step_text(counts=not job_line)
                    if line is not None and line.busy
                    else status.text()
                    if status is not None
                    else ""
                )
                jobs.append(
                    RunningJob(
                        label,
                        " · ".join(part for part in (job_line, detail) if part),
                        key=attribute,
                    )
                )
                continue
            if attribute in _COVER_STATUS_JOBS:
                status = getattr(window.review_page, "cover_art_metadata_status", None)
                text = status.text() if status is not None else ""
                jobs.append(
                    RunningJob(
                        label, " · ".join(part for part in (job_line, text) if part), key=attribute
                    )
                )
                continue
            if timed:
                jobs.append(RunningJob(label, job_line, key=attribute))
                strip_used = True
                continue
            if strip_used:
                jobs.append(RunningJob(label, key=attribute))
                continue
            strip_used = True
            bar = window.progress_bar
            done: int | None = None
            total: int | None = None
            if not bar.isHidden():
                total = bar.maximum() or 0
                done = bar.value() if total else 0
            jobs.append(RunningJob(label, window.status_label.text(), done, total, key=attribute))
        # Jobs using a task runner, and jobs with their own page, can lack a
        # named thread in _JOBS. Keep them in step with their controls.
        shown = {item.key for item in jobs}
        for job in controller_jobs:
            if job.key not in shown and job.active():
                detail = job.line()
                if not detail and (elapsed := job_seconds(job.thread)) is not None:
                    detail = msg.WORK_ELAPSED(n=int(elapsed))
                jobs.append(RunningJob(job.label, detail, key=job.key))
        # 0.8.22: the tool windows' long jobs (the genre repair), with their line.
        for tool_job in getattr(window, "tool_jobs", list)():
            if tool_job.active():
                jobs.append(RunningJob(tool_job.label, tool_job.line(), key=tool_job.key))
        # 0.8.20: the writes that run outside the window's job threads.
        for running, label in (
            (_flag(getattr(window, "albums_controller", None), "writing"), "Writing album covers"),
            (
                _flag(getattr(window, "tools_workspace", None), "writing")
                and not _flag(
                    getattr(window.plex_sync_controller, "_tool_sync_form", None), "writing"
                ),
                "Writing a tool's changes",
            ),
            (_flag(getattr(window, "activity_controller", None), "busy"), "Undoing a change"),
            (
                _called(getattr(window, "duplicates_controller", None), "write_running"),
                "Removing duplicate copies",
            ),
        ):
            if running:
                jobs.append(RunningJob(label))
        plex = window.plex_sync_controller
        pending_plex = plex.pending_automatic_count
        if pending_plex and not plex.sync_job.active() and not plex.sync_job.can_continue():
            jobs.append(
                RunningJob(
                    "Waiting to update Plex",
                    msg.ACTIVITY_JOB_PENDING(n=pending_plex),
                    key="plex_followup_waiting",
                    running=False,
                )
            )
        if queued := window.review_apply_controller.queued_review_action_status:
            jobs.append(
                RunningJob(
                    "Apply queued",
                    queued.removeprefix("Apply queued · "),
                    key="review_apply_waiting",
                    running=False,
                )
            )
        from beatneat.ui import messages_settings as settings_words

        if window.maintenance_controller.checking_destination:
            jobs.append(RunningJob(settings_words.BACKUP_CHECKING()))
        if window.backup_controls.counting_space:
            jobs.append(RunningJob(settings_words.COUNT_JOB()))
        activity = getattr(window, "activity_controller", None)
        if _flag(activity, "searching"):
            jobs.append(RunningJob(messages_activity.FOUND_BUSY(), key="activity_search"))
        # 0.9.13: how far each job is, for the ring in the main menu.
        states = {
            job.key: (percent_of(job.progress.done, job.progress.total), job.state != "paused")
            for job in controller_jobs
            if job.active()
        }
        for place, item in enumerate(jobs):
            percent, running = states.get(item.key, (None, item.running))
            jobs[place] = replace(
                item, share=None if percent is None else percent / 100, running=running
            )
        return tuple(jobs)

    def undo_route(self, change: RecentChange) -> Callable[[], None] | None:
        """The existing Undo slot that reverses exactly this change, or None."""

        window = self._window
        operation = change.operation_id
        if change.is_undo or change.undone:
            return None
        if operation is None and change.category not in {"library_removal", "duplicate_removal"}:
            # The ordinary writer journals undo one transaction per row.
            return None
        if change.journal == "file":
            receipt = window._last_file_receipt
            if receipt is not None and receipt.operation_id == operation:
                return window.review_apply_controller.undo_last_file_changes  # type: ignore[no-any-return]
        elif change.journal == "bulk":
            receipt = window._last_bulk_file_receipt
            if receipt is not None and receipt.operation_id == operation:
                return window.review_apply_controller.undo_last_bulk_file_changes  # type: ignore[no-any-return]
        elif change.journal == "artwork":
            receipt = window._last_artwork_receipt
            if receipt is not None and receipt.operation_id == operation:
                return window.artwork_apply_controller.undo_last_artwork_change  # type: ignore[no-any-return]
        elif change.journal == "filename":
            if self._filename_undo == operation:
                return window.filename_rename_controller.undo_last_filename_change  # type: ignore[no-any-return]
        elif change.journal == "recovery" and change.category == "library_removal":
            # 0.8.36 (part RA): a Library removal into the recovery folder, byte-verified.
            delete = window.library_delete_controller
            operations = change.operation_ids
            if delete.can_restore(operations):
                return lambda: delete.undo_library_removal(operations)
        elif change.journal == "recovery" and change.category == "duplicate_removal":
            delete = window.library_delete_controller
            restorable = tuple(
                operation for operation in change.operation_ids if delete.can_restore((operation,))
            )
            if restorable:
                return lambda: delete.undo_library_removal(restorable, duplicate_copies=True)
        return None

    def undo_blocked_reason(self) -> str:
        """Why Undo cannot run now ("" when it can): Safe Mode, or a job is running."""

        window = self._window
        if getattr(window, "_safe_mode", False):
            return msg.ACTIVITY_BLOCK_UNDO_SAFE.text
        if window._has_active_job(ignore_identification=True, ignore_cover_discovery=True):
            return msg.ACTIVITY_BLOCK_UNDO_JOB.text
        tools = getattr(window, "tools_workspace", None)
        if tools is not None and tools.writing:
            return msg.ACTIVITY_BLOCK_UNDO_TOOL.text
        return ""

    def _walk_shortcut(self, *, back: bool) -> None:
        """Alt+Left and Alt+Right: Help's own Back and Forward while the focus is in Help (0.8.59:
        one window shortcut for both, since two would be ambiguous and neither would act), else
        the places visited (0.8.61: as the top bar's Back and Forward)."""

        help_panel = getattr(self._window, "help_panel", None)
        focus = QApplication.focusWidget()
        if (
            help_panel is not None
            and help_panel.isVisible()
            and focus is not None
            and help_panel.isAncestorOf(focus)
        ):
            (help_panel.go_back if back else help_panel.go_forward)()
            return
        self._walk_history(back=back)

    def _home_destination(self, destination: str) -> None:
        if destination == "acoustid_connect":
            self._window.maintenance_controller.connect_acoustid_account()
        elif destination == "review":
            self._next_step("open_review")
            self._window.review_page.show_identification_proposals()
        elif destination == "duplicates":
            self.open_workspace(Workspace.DUPLICATES)
        elif destination == "past_removals":
            self.open_duplicate_swaps()
        elif destination == "intake" or destination.startswith("intake:"):
            self.open_workspace(Workspace.REVIEW)
            review = self._window.review_page
            if destination.startswith("intake:"):
                review.intake_inbox.folder = Path(destination.removeprefix("intake:"))
                if review.review_queue_tabs.currentWidget() is review.intake_inbox:
                    review.intake_inbox.reload()
            review.review_queue_tabs.setCurrentWidget(review.intake_inbox)
        elif destination == "checkup":
            self.open_workspace(Workspace.TOOLS)
            self._window.lazy_pages.ensure(Workspace.TOOLS)
            self._window.tools_workspace.show_checkup()
        elif destination == "overnight_suggestions":
            # 0.8.64: BPM and key on the overnight pass's suggestions (its own preview).
            run_id = getattr(self, "_measured_suggestions_run", None)
            if run_id:
                self._window.tools_wiring.open_tempo_key_run(run_id)
        elif destination == "integrity_recheck":
            # 0.8.63: Check again: Integrity check on the files an older version checked,
            # started (a paused check has its own Continue).
            self._window.open_integrity_recheck(start=True)
        elif destination in {"server", "server_runs", "writer"}:
            self.open_history("jobs")
        elif destination == "profile":
            self.open_workspace(Workspace.SETTINGS)
        elif destination == "refresh":
            self.refresh_home()
        elif destination == RESCAN_DESTINATION:
            self._window.scan_controller.scan_roots_needing_rescan()
        elif destination.startswith(MOVED_FOLDER_DESTINATION):
            self._window.scan_controller.open_moved_folder(
                destination.removeprefix(MOVED_FOLDER_DESTINATION)
            )
        elif destination == COVERAGE_CHECK_DESTINATION:
            scan = self._window.scan_controller
            if scan.coverage_check_running:
                # Running already: Settings' Library coverage shows its progress, with Cancel
                # Check (0.8.61: the Library page no longer shows a coverage notice).
                self._window.navigation_controller.setup_open_settings(
                    "library_coverage_check_days"
                )
            else:
                scan.toggle_library_coverage_audit()
        elif destination.startswith(BANNER_DESTINATION):
            banner = self._window.banners.area.banner(destination.removeprefix(BANNER_DESTINATION))
            buttons = banner.action_buttons() if banner is not None else ()
            if buttons:
                buttons[0].click()
        elif (control := _WAITING_PREVIEWS.get(destination)) is not None:
            # 0.8.63 (T1002): a program's "Send…" opens its waiting changes' preview.
            self._window._open_documented_setting("plex", control)
            button = self._window.settings_workspace.find_control(control)
            if isinstance(button, QAbstractButton) and button.isEnabled():
                button.click()
        elif field := _HOME_SETTINGS_FIELDS.get(destination):
            self._window.navigation_controller.setup_open_settings(field)
        elif action := _HOME_SETTINGS_ACTIONS.get(destination):
            self._window._open_documented_setting(*action)

    def _open_home_job(self, job: WindowJob[Any]) -> None:
        """Continue on Home opens the owning page; the job's page decides when to resume."""

        window = self._window
        if self.run_controls.is_follower(job):
            # A run continued from Home has no page of its own: Continue goes on at once.
            job.continue_()
            return
        if window.lazy_pages.is_built(Workspace.TOOLS) and window.tools_workspace.show_job(job):
            if window.tools_workspace.current_moved_page() is None:
                self.open_workspace(Workspace.TOOLS)
            return
        look_alikes = window.look_alikes_controller
        if job in look_alikes.jobs():
            # A removal that a restart left paused: its page was not opened yet.
            look_alikes.open_tool()
            return
        if job.key == "cover_facts_read":
            # The library may have started reading after a scan, without an open form.
            window.open_cover_facts_dialog()
            return
        if job.key == "musicbrainz_recheck":
            # 0.9.9: its page was not open yet (a check an earlier session paused).
            window.tools_wiring.open_musicbrainz_recheck()
            return
        bar = job.bar
        if isinstance(bar, QWidget):
            owner = bar.window()
            if owner is not self._window:
                owner.show()
                owner.raise_()
                owner.activateWindow()
                return
        # 0.8.62: a dialog's paused write (its dialog closed, or a restart) opens its dialog.
        if job is self.unreadable_removal.job:
            self.open_unreadable_files()
            return
        if job is self.duplicate_swaps_job.job:
            self.open_duplicate_swaps()
            return
        place = next((item.place for item in LONG_JOBS if item.key == job.key), None)
        targets = {
            "library": Workspace.LIBRARY,
            "review": Workspace.REVIEW,
            "duplicates": Workspace.DUPLICATES,
            "settings": Workspace.SETTINGS,
        }
        self.open_workspace(targets.get(place, Workspace.TOOLS) if place else Workspace.TOOLS)

    def _run_control(self, card: RunCard, action: str) -> None:
        """Running and next's Pause, Continue and Cancel of a run (``ui/home_run_controls``;
        Cancel has asked first)."""

        controls = self.run_controls
        if action in {"pause", "stop"}:
            controls.pause(card.run_id)
        elif action == "cancel":
            controls.cancel(card.run_id)
        elif action == "continue":
            controls.continue_(card)
        self.follow_window()

    def _after_run_control(self) -> None:
        self.follow_window()
        if self._home_visible():
            self._request_status()

    def _home_figure(self, key: str) -> None:
        if key == "library":
            self.open_workspace(Workspace.LIBRARY)
        elif key in {"lossless", "changes"}:
            self.open_workspace(Workspace.ANALYTICS)
        else:
            self.home.health_panel.open_share(key)

    def _next_step(self, action: str) -> None:
        window = self._window
        if action == "setup_lookup":
            dialog = window.guidance.show_first_run()
            if dialog is not None:
                dialog.show_identification()
            return
        if action == "open_review":
            self.open_workspace(Workspace.REVIEW)
            queue = window.review_queue_controller
            queue.clear_review_filters()
            approved = self.home.approvals_next
            queue.set_review_state_filter("approved" if approved else "decide")
            if approved:
                window.review_workspace.reveal_apply_destination()
            return
        if action == "process":
            window.library_processing_controller.process_home_scope()
            return
        if action == "scan":
            window.library_page.scope_view.clearSelection()
            window.scan_controller.start_scan()
            return
        # The folder chooser itself is the action. Keep Home in view for Scan now.
        window.library_page.handle_pipeline_action(action)

    # Back and Forward: the mouse's back and forward buttons (XButton1, XButton2) --------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        strip = self._strip
        if strip is not None and watched is strip:
            if event.type() in {QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide}:
                self.toast_host.set_bottom_margin(strip.height())
            return False
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
            button = event.button()
            if (
                button in {Qt.MouseButton.BackButton, Qt.MouseButton.ForwardButton}
                and isinstance(watched, QWidget)
                and watched.window() is self._window
            ):
                self._walk_history(back=button == Qt.MouseButton.BackButton)
                return True
        return False

    def _walk_history(self, *, back: bool) -> None:
        if back:
            self._window.navigation_controller.navigate_workspace_back()
        else:
            self._window.navigation_controller.navigate_workspace_forward()

    def watch_mouse_navigation(self, root: QWidget) -> None:
        """Also take the back and forward buttons on every list and table below ``root``.

        0.8.37 (part UX): only item views. They accept a press of any button, so the back and
        forward buttons never reach the window from them; a text view or a plain scroll area
        passes those buttons on to its parents, and the window's own filter takes them there.
        A filter is a call into Python for every event of its viewport (each paint too): the
        viewports of every scroll area made thousands of them at start-up, a millisecond each
        while another thread runs Python. The lists of choice boxes are left out too: each box
        has one, in its own popup window, where the buttons never navigated.
        """

        window = root.window()
        for area in root.findChildren(QAbstractItemView):
            viewport = area.viewport()
            if viewport is not None and area.window() is window:
                viewport.installEventFilter(self)

    def window_activated(self) -> None:
        self.notifier.window_activated()

    def shutdown(self) -> None:
        """The window is closing: stop Home's poll, remove every message (0.8.5) and stop
        Analytics' reads (0.8.6).

        Each message is dismissed, which disconnects it from the application's ``focusChanged``,
        and the tour's example message goes too, so a closed window keeps no timers running
        and no application signal pointing into it while it waits for its deferred delete.
        """

        self._home_timer.stop()
        self._runtime_timer.stop()
        self._provider_timer.stop()
        self._runtime_requested = False
        self._status_runner.discard()
        self._status_frames.clear()
        self._status_pending_render = None
        self.home.cancel_card_updates()
        self.run_controls.shutdown()
        self._home_closed = True
        self._home_reads.clear()
        self._deferred_home.clear()
        self._home_runner.discard()
        self.home_cards.shutdown()
        self.home_interface.shutdown()
        if self.failure_messages is not None:
            self.failure_messages.shutdown()
        self.toast_host.dismiss_all()
        self.toast_host.remove_sample()
        # 0.8.6: Analytics ignores a read still running and starts no other.
        analytics = getattr(self._window, "analytics_workspace", None)
        if analytics is not None:
            analytics.shutdown()
        # 0.8.x (unreleased; part H): Review's hover card stops its timers and ignores a why
        # still being built.
        review_page = getattr(self._window, "review_page", None)
        hover = getattr(review_page, "review_hover", None) if review_page is not None else None
        if hover is not None:
            with suppress(RuntimeError):  # already deleted
                hover.shutdown()
        # 0.8.x (unreleased; part Y): the Unreadable files list stops its work and closes.
        dialog, self._unreadable_dialog = self._unreadable_dialog, None
        if dialog is not None:
            with suppress(RuntimeError):  # already deleted
                dialog.shutdown()
        # 0.8.37 (part RP): the Full decode check stops and closes.
        decode, self._decode_page = getattr(self, "_decode_page", None), None
        if decode is not None:
            with suppress(RuntimeError):  # already deleted
                decode.shutdown()
        # 0.8.36 part DQ: the past removals' swap proposals stop their work and close.
        swaps, self._swaps_dialog = self._swaps_dialog, None
        embedded, self._embedded_swaps = self._embedded_swaps, None
        for view in (swaps, embedded):
            if view is not None:
                with suppress(RuntimeError):  # already deleted
                    view.shutdown()


def _flag(owner: object, name: str) -> bool:
    """``owner.name`` as a bool (False when there is no owner yet)."""

    return owner is not None and bool(getattr(owner, name, False))


def _called(owner: object, name: str) -> bool:
    """``owner.name()`` as a bool (False when there is no owner yet)."""

    method = getattr(owner, name, None) if owner is not None else None
    return bool(method()) if callable(method) else False


__all__ = [
    "HISTORY_TABS",
    "HOME_IDLE_POLL_MS",
    "HOME_POLL_MS",
    "HOME_RUN_POLL_MS",
    "ShellWiring",
    "job_seconds",
]
