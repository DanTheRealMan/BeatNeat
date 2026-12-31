"""The job surface: the activity strip, the navigation panel's width and the recent jobs table.

``JobSurfaceController`` builds the window's bottom strip (the activity strip that opens Activity
at the newest change, the update and SQLite notices, the job progress readout's place) and the
journal's recent jobs tab, keeps the recent jobs table current (``refresh_job_drawer``: scans,
writes and workflow events, newest first, sortable), collapses and widens the navigation rail,
and resumes an interrupted scan from its saved folders (``resume_scan_job``). The progress bar,
its readout and the status line stay on the window, where every job reports.

0.8.20: the strip also names every running desktop job and what finished last
(``ui/activity_strip.py``, ``strip_jobs``), and the recent jobs table is read off the GUI thread
in the desktop application (``refresh_job_drawer``; it read six journals after every write).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, cast

import shiboken6
from PySide6.QtCore import QSize, Qt, QThread, Slot
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListView,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.activity_feed import scan_folders
from beatneat.application.scan_service import ScanService
from beatneat.audio.media import inspect_media
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import ScanJobRepository
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEvent,
    WorkflowActivityEventStore,
)
from beatneat.messages import Message, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui import thread_lifetime
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.activity_strip import ActivityStripJobs, running_line
from beatneat.ui.background_workers import ScanCancellationToken, ScanWorker
from beatneat.ui.history_workspace import RECENT_JOBS_FIT
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.job_controls import JobControlBar, current_job, place_after
from beatneat.ui.job_inventory import (
    LIBRARY_JOB_KEYS,
    MAINTENANCE_JOB_KEYS,
    REVIEW_JOB_KEYS,
    STRIP_JOB_KEYS,
)
from beatneat.ui.journal_labels import event_label, kind_label
from beatneat.ui.journal_time import JournalTimeItem
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior, SortableHeaderView
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_jobs import WindowJob

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow


# 0.8.62: the role of a Recent jobs row's reason (its first cell).
JOB_DETAIL_ROLE = int(Qt.ItemDataRole.UserRole) + 7


@dataclass(frozen=True, slots=True)
class _TransactionJob:
    """Structured presentation data carried from a read alongside the original sort keys."""

    family: Message
    operation_id: str
    kind: str
    event_type: str
    position: int
    settled: bool
    members: int | None


@dataclass(frozen=True, slots=True)
class _WorkflowJob:
    operation_id: str
    kind: str
    event_type: str


@dataclass(frozen=True, slots=True)
class RecentActivity:
    """One scan or latest durable write-transaction state for the activity drawer."""

    label: str
    state: str
    progress: str
    errors: int
    updated_at: datetime
    scope: str
    scan_job_id: str | None = None
    raw_scan_state: str | None = None
    # 0.8.62: why it failed or stopped, in plain words (a workflow outcome's message, a batch's
    # or a file's recorded reason); shown under the table for the selected row and as the row's
    # tooltip. Before, a failed Bulk Apply showed only its state and an error count.
    detail: str = ""
    scan_progress: tuple[int, int] | None = None
    operation: _TransactionJob | _WorkflowJob | None = None
    implicit_scope: bool = False

    def rendered(self) -> RecentActivity:
        """Translate only after sorting and on the GUI thread. Paths and reasons stay raw."""

        if not viewing_draft():
            return self
        if self.raw_scan_state is not None and self.scan_job_id is not None:
            progress = self.progress
            if self.scan_progress is not None:
                completed, seen = self.scan_progress
                progress = f"{display_number(completed)} / {display_number(seen)}"
            return replace(
                self,
                label=f"{words.ACTIVITY_SCAN_NAME()} · {self.scan_job_id[:8]}",
                state=event_label(self.raw_scan_state, title=True),
                progress=progress,
                scope=words.ACTIVITY_SCAN_SELECTED() if self.implicit_scope else self.scope,
            )
        job = self.operation
        if job is None:
            return self
        scope = words.ACTIVITY_SCAN_SELECTED_FILE() if self.implicit_scope else self.scope
        kind = kind_label(job.kind, title=True)
        state = event_label(job.event_type, title=True)
        if isinstance(job, _TransactionJob):
            family = job.family()
            if job.settled:
                state = words.ACTIVITY_JOBS_SETTLED()
            if job.members is not None:
                scope = words.ACTIVITY_JOBS_SCOPE(n=job.members)
            progress = words.ACTIVITY_JOBS_STEP(kind=kind, position=job.position)
        else:
            family = words.ACTIVITY_WORKFLOW_IDENTIFY() if job.kind == "research" else kind
            progress = kind
        return replace(
            self,
            label=f"{family} · {job.operation_id[:8]}",
            state=state,
            progress=progress,
            scope=scope,
        )


class RecentTransactionEvent(Protocol):
    """Shared read-only shape of durable transaction and recovery activity events."""

    operation_id: str
    transaction_kind: str
    event_type: str
    event_index: int
    payload: dict[str, object]
    occurred_at: datetime


def _activity_path_label(value: object) -> str:
    return value if isinstance(value, str) and value else "Selected file"


def _fixed_jobs(job: WindowJob[Any]) -> Callable[[], list[WindowJob[Any]]]:
    """A bar's job list of one job (0.8.23)."""

    def jobs() -> list[WindowJob[Any]]:
        return [job]

    return jobs


class JobSurfaceController(WindowController):
    """Builds the activity strip and the recent jobs table and resumes interrupted scans."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.8.20: the recent jobs table, read off the GUI thread in the desktop application.
        self._drawer_runner = TaskRunner(self._window)
        self._drawer_runner.succeeded.connect(self._on_job_drawer_read)
        self._drawer_runner.failed.connect(self._on_job_drawer_read_failed)
        self._drawer_wanted = False
        # The places that have their job controls (install_job_bars).
        self._placed_job_bars: set[str] = set()

    def build_job_surface(self) -> QWidget:
        surface = QWidget()
        surface.setObjectName("jobSurface")
        surface_layout = QVBoxLayout(surface)
        surface_layout.setContentsMargins(0, 0, 0, 0)
        surface_layout.setSpacing(0)

        strip = QWidget()
        strip.setObjectName("jobStatusStrip")
        strip.setAccessibleName(words.ACTIVITY_STRIP_NAME())
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(16, 8, 16, 8)
        activity_label = QLabel(words.ACTIVITY_STRIP_EYEBROW())
        activity_label.setObjectName("jobStatusEyebrow")
        strip_layout.addWidget(activity_label)
        # 0.8.20: every running desktop job, and what finished last (the Activity window at
        # the bottom of the screen showed no activity before).
        self.strip_jobs = ActivityStripJobs(
            self._running_jobs,
            open_activity=self.open_activity_from_strip,
            paused_line=self._paused_line,
            parent=self,
        )
        strip_layout.addWidget(self.strip_jobs.label, 2)
        self.blocker_button = QPushButton(words.WORK_SHOW())
        self.blocker_button.setObjectName("activityStripBlockingJob")
        self.blocker_button.setAccessibleName(words.WORK_SHOW())
        self.blocker_button.clicked.connect(self.open_blocking_job)
        self.blocker_button.hide()
        strip_layout.addWidget(self.blocker_button)
        # 0.8.22: the controls for the first running job (or the last one paused with something
        # to continue), refreshed on the strip's timer. 0.8.61: Pause, Continue and Cancel.
        self.strip_controls = JobControlBar(
            "activityStrip", self.strip_order_jobs, show_line=False, parent=strip
        )
        self.job_bars: list[JobControlBar] = [self.strip_controls]
        self.strip_jobs.timer.timeout.connect(self.refresh_job_bars)
        strip_layout.addWidget(self.strip_controls)
        strip_layout.addWidget(self._window.status_label, 1)
        # 0.8.65: the line of Review's keys is gone (each control's tooltip
        # names its key, and ? lists them in Help, grouped by task). In its place, once, the
        # first time Review opens after the update: "Press ? for keyboard shortcuts".
        self.review_keys_line = QLabel("")
        self.review_keys_line.setObjectName("reviewKeysHint")
        self.review_keys_line.setAccessibleName(words.ACTIVITY_STRIP_KEYS())
        self.review_keys_line.setProperty("typeStyle", "caption")
        self.review_keys_line.setToolTip(words.ACTIVITY_STRIP_KEYS_TIP())
        self.review_keys_line.hide()
        self._review_keys_hint_shown = False
        self._review_keys_hint_pending = False
        strip_layout.addWidget(self.review_keys_line)
        strip_layout.addWidget(self._window.progress_bar)
        strip_layout.addWidget(self._window.progress_percent_label)
        # 0.7.72: a non-modal notice while a check (scheduled or not) found a newer release.
        self.update_notice_button: QPushButton = QPushButton(words.ACTIVITY_STRIP_UPDATE())
        self.update_notice_button.setObjectName("updateNoticeButton")
        self.update_notice_button.setAccessibleName(words.ACTIVITY_STRIP_UPDATE_NAME())
        self.update_notice_button.setToolTip(words.ACTIVITY_STRIP_UPDATE_TIP())
        self.update_notice_button.clicked.connect(
            self._window.maintenance_controller.open_update_notice
        )
        self.update_notice_button.hide()
        strip_layout.addWidget(self.update_notice_button)
        # 0.7.95: a SQLite update staged for the next start, or one available.
        self.sqlite_notice_button: QPushButton = QPushButton(words.ACTIVITY_STRIP_SQLITE())
        self.sqlite_notice_button.setObjectName("sqliteNoticeButton")
        self.sqlite_notice_button.setAccessibleName(words.ACTIVITY_STRIP_SQLITE_NAME())
        self.sqlite_notice_button.clicked.connect(
            self._window.maintenance_controller.open_sqlite_notice
        )
        self.sqlite_notice_button.hide()
        strip_layout.addWidget(self.sqlite_notice_button)
        # 0.8.9: the strip opens Activity (which replaced the transaction drawer); the drawer's
        # table of recent jobs and transactions is a tab of Activity's journal.
        self.activity_strip_button = QPushButton(words.NAV_ACTIVITY())
        self.activity_strip_button.setObjectName("activityStripButton")
        self.activity_strip_button.setAccessibleName(words.ACTIVITY_STRIP_OPEN())
        self.activity_strip_button.setProperty("actionIcon", "history")
        self.activity_strip_button.setToolTip(words.ACTIVITY_STRIP_OPEN_TIP())
        self.activity_strip_button.clicked.connect(self.open_activity_from_strip)
        strip_layout.addWidget(self.activity_strip_button)
        surface_layout.addWidget(strip)
        self.refresh_job_drawer()
        return surface

    def show_review_keys(self, shown: bool) -> None:
        """Review became (``shown``) or stopped being the current workspace.

        0.8.65: the first time Review opens after the update, the strip says once "Press ? for
        keyboard shortcuts" until Review is left; it is remembered (``ui-review-keys-hint-v1``),
        so it never shows again. The strip no longer lists the keys."""

        from beatneat.ui.review_keys import KEYS_HINT

        label = getattr(self, "review_keys_line", None)
        if label is None:
            return
        if not shown:
            label.hide()
            return
        if self._review_keys_hint_shown or self._review_keys_hint_seen():
            return
        self._review_keys_hint_shown = True
        label.setText(words.ACTIVITY_STRIP_KEYS_HINT() if viewing_draft() else KEYS_HINT)
        label.show()
        self._review_keys_hint_pending = True
        if not self._window._defer_startup_work:
            self.save_review_keys_hint()

    def _review_keys_hint_seen(self) -> bool:
        from beatneat.db.ui_state_repository import ReviewKeysHintRepository

        try:
            with self._window._session_factory() as session:
                return ReviewKeysHintRepository(session).seen()
        except Exception:  # an unreadable database: show it this once
            return False

    def save_review_keys_hint(self) -> None:
        """Persist the hint after Review's opening read or when the window closes."""
        if not getattr(self, "_review_keys_hint_pending", False):
            return
        self._review_keys_hint_pending = False
        from beatneat.db.ui_state_repository import ReviewKeysHintRepository

        try:
            with self._window._session_factory.begin() as session:
                ReviewKeysHintRepository(session).mark_seen()
        except Exception:  # interface state: a read-only window keeps it unsaved
            return

    def strip_order_jobs(self) -> list[WindowJob[Any]]:
        """Every controller job in the activity strip's order (the order its line names them)."""

        return [*self._window.jobs_for(*STRIP_JOB_KEYS), *self._window.tool_jobs()]

    def install_job_bars(self) -> None:
        """Pause, Continue and Cancel in each job's own place (0.8.22, 0.8.61): the Library's
        header, Review's cover status, Duplicates' look-alikes and Settings' backup cleanup.

        0.8.x (faster start-up): called again when a page is built on first open
        (``ui/lazy_pages.py``); a place that has its controls already keeps them."""

        window = self._window
        placed = self._placed_job_bars
        library = getattr(window, "library_workspace", None)
        content = None if library is None else library.layout()
        if library is not None and isinstance(content, QBoxLayout) and "libraryJob" not in placed:
            # A row of its own under the Library's header: the line and the three controls.
            bar = self._bar("libraryJob", LIBRARY_JOB_KEYS, parent=library)
            content.insertWidget(1, bar)
            placed.add("libraryJob")
        anchors = (
            # 0.8.26: after the covers' search progress, the cover status people see (the
            # status label itself is hidden and in no layout, so a bar after it was never placed).
            ("reviewJob", REVIEW_JOB_KEYS, "review_page", "cover_art_search_progress"),
            ("maintenanceJob", MAINTENANCE_JOB_KEYS, "settings_controls", "backup_clear_progress"),
            (
                "databaseMaintenanceJob",
                ("maintenance",),
                "settings_controls",
                "database_maintenance_status",
            ),
        )
        # 0.8.23: the Activity Undo and the backup preview's own bars.
        extra = (
            ("activityUndoJob", "activity_controller", "undo_job", "activity_workspace"),
            ("backupPreviewJob", "backup_controls", "preview_job", "settings_controls"),
        )
        for prefix, owner_name, job_name, place_name in extra:
            if prefix in placed:
                continue
            found = getattr(getattr(window, owner_name, None), job_name, None)
            job: WindowJob[Any] | None = found if isinstance(found, WindowJob) else None
            place = getattr(window, place_name, None)
            anchor = getattr(
                place,
                "status_label" if place_name == "activity_workspace" else "backup_retention_status",
                None,
            )
            if job is not None and isinstance(anchor, QWidget):
                # Tried once its place exists (a place that cannot hold it never will).
                placed.add(prefix)
                bar = JobControlBar(prefix, _fixed_jobs(job), parent=anchor.parentWidget())
                if place_after(anchor, bar):
                    self.job_bars.append(bar)
                else:
                    bar.deleteLater()
        for prefix, keys, holder_name, anchor_name in anchors:
            if prefix in placed:
                continue
            anchor = getattr(getattr(window, holder_name, None), anchor_name, None)
            if isinstance(anchor, QWidget):
                placed.add(prefix)
                bar = self._bar(prefix, keys, parent=anchor.parentWidget())
                if not place_after(anchor, bar):
                    self.job_bars.remove(bar)
                    bar.deleteLater()
        self.refresh_job_bars()

    def _bar(self, prefix: str, keys: tuple[str, ...], *, parent: QWidget | None) -> JobControlBar:
        bar = JobControlBar(prefix, lambda: self._window.jobs_for(*keys), parent=parent)
        self.job_bars.append(bar)
        bar.changed.connect(self.refresh_job_bars)
        return bar

    def refresh_job_bars(self) -> None:
        """Every place's job controls follow the jobs (the strip's timer, and each action)."""

        maintenance = getattr(self._window, "maintenance_controller", None)
        if maintenance is not None and hasattr(self._window, "settings_controls"):
            maintenance.refresh_busy_controls(dispatch=True)
        backup = getattr(self._window, "backup_controls", None)
        if backup is not None and hasattr(self._window, "settings_controls"):
            backup._update_backup_plan_actions()
        playlist_check = getattr(self._window, "playlist_check_controller", None)
        if playlist_check is not None:
            playlist_check.refresh_busy_control()
        tool_bars: list[object] = list(getattr(self._window, "tool_bars", list)())
        for bar in [*getattr(self, "job_bars", ()), *tool_bars]:
            if shiboken6.isValid(bar) and isinstance(bar, JobControlBar):
                bar.refresh()
        look_alikes = getattr(self._window, "look_alikes_controller", None)
        if look_alikes is not None:
            look_alikes.refresh_page()
        if hasattr(self, "blocker_button"):
            target = self.strip_controls.target
            self.blocker_button.setVisible(bool(target and target.blocking_run))

    @Slot()
    def open_blocking_job(self) -> None:
        """Show the named job without activating any of its controls."""
        target = self.strip_controls.target
        if target is None or not target.blocking_run:
            return
        run_id = target.blocking_run
        self._window.shell.open_workspace(Workspace.HOME)
        panel = self._window.home_workspace.running_panel
        card = panel.card(f"run:{run_id}")
        # Home may still be reading the server. Its live list fills in place.
        focus = card if card is not None else panel
        focus.setFocus(Qt.FocusReason.OtherFocusReason)
        parent = focus.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(focus)
                break
            parent = parent.parentWidget()

    def _paused_line(self) -> str:
        """Match the strip's Continue button when the worker stopped to save its place."""
        target = current_job(self.strip_order_jobs())
        if target is None or target.state != "stopped":
            return ""
        return running_line((RunningJob(target.label, target.line()),))

    def _running_jobs(self) -> tuple[RunningJob, ...]:
        shell = getattr(self._window, "shell", None)
        if shell is None:
            return ()
        # A job that reports in the strip's status line already shows its detail beside it.
        status = self._window.status_label.text()
        jobs = tuple(
            replace(job, detail="") if job.detail and job.detail == status else job
            for job in shell.running_jobs()
        )
        if not jobs:
            # A paused worker can exit while its saved position still owns Continue.
            # Keep it out of the active jobs that block other work.
            job = current_job(self.strip_order_jobs())
            if job is not None and job.can_continue():
                return (RunningJob(job.label, job.line(), key=job.key),)
        return jobs

    def shutdown(self) -> None:
        """The window closes: the strip's line stops following it; a drawer read is dropped."""

        strip_jobs = getattr(self, "strip_jobs", None)
        if strip_jobs is not None:
            strip_jobs.shutdown()
        self._drawer_wanted = False
        self._drawer_runner.discard()

    def apply_navigation_width(self, width: int) -> None:
        """The expanded rail's width (every label and count whole at the Text size in use)."""

        if viewing_draft():
            width = max(width, self._window.navigation_collapse_button.sizeHint().width())
        self._window._navigation_expanded_width = width
        if not getattr(self, "_navigation_collapsed", False):
            self._window.navigation_panel.setFixedWidth(width)

    @Slot()
    def toggle_navigation_panel(self) -> None:
        collapsed = not getattr(self, "_navigation_collapsed", False)
        self._navigation_collapsed = collapsed
        self._window.navigation_collapse_button.setText(
            words.NAV_MENU() if collapsed else words.NAV_COLLAPSE()
        )
        icon_key = "expand" if collapsed else "collapse"
        self._window.navigation_collapse_button.setProperty("actionIcon", icon_key)
        set_action_icon(self._window.navigation_collapse_button, icon_key)
        self._window.navigation_collapse_button.setAccessibleName(
            words.NAV_EXPAND_NAME() if collapsed else words.NAV_COLLAPSE_NAME()
        )
        width = 76 if collapsed else self._window._navigation_expanded_width
        if viewing_draft():
            width = max(width, self._window.navigation_collapse_button.sizeHint().width())
        self._window.navigation_panel.setFixedWidth(width)
        self._window.navigation.setProperty("collapsed", True if collapsed else None)
        self._window.navigation_rail.set_collapsed(collapsed)
        self._window.navigation.setViewMode(
            QListView.ViewMode.IconMode if collapsed else QListView.ViewMode.ListMode
        )
        self._window.navigation.setFlow(QListView.Flow.TopToBottom)
        self._window.navigation.setWrapping(False)
        self._window.navigation.setGridSize(QSize(width - 4, 44) if collapsed else QSize())
        self._window.navigation.setIconSize(QSize(22, 22) if collapsed else QSize(24, 24))
        style = self._window.navigation.style()
        if style is not None:
            style.unpolish(self._window.navigation)
            style.polish(self._window.navigation)

    @Slot()
    def open_activity_from_strip(self) -> None:
        """The strip's Activity: the running scan's row while one runs, else the newest row."""

        self._window.activity_controller.open_latest(
            "scan" if self._window.scan_controller.job.thread is not None else None
        )

    def build_recent_jobs_tab(self) -> QWidget:
        """The former transaction drawer's table: recent scans and transaction states (0.8.9).

        It is a tab of Activity's journal now; Continue selected scan stays beside it, and an
        interrupted scan's Activity row offers Continue scan.
        """

        tab = QWidget()
        tab.setObjectName("recentJobsHistoryTab")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        self.job_table = QTableView()
        self.job_table.setObjectName("jobDrawerTable")
        self.job_table.setAccessibleName(words.ACTIVITY_JOURNAL_RECENT_NAME())
        self.job_table.setAlternatingRowColors(True)
        self.job_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.job_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.job_model = QStandardItemModel(0, 6, self.job_table)
        self.job_model.setHorizontalHeaderLabels(
            [
                words.ACTIVITY_COLUMN_JOB(),
                words.ACTIVITY_COLUMN_STATE(),
                words.ACTIVITY_COLUMN_PROGRESS(),
                words.ACTIVITY_COLUMN_ERRORS(),
                words.ACTIVITY_COLUMN_UPDATED(),
                words.ACTIVITY_COLUMN_SCOPE(),
            ]
        )
        self.job_table.setModel(self.job_model)
        job_header = SortableHeaderView(self.job_table)
        self.job_table.setHorizontalHeader(job_header)
        job_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        job_header.setStretchLastSection(False)
        for column, width in enumerate((92, 92, 110, 62, 150, 280)):
            self.job_table.setColumnWidth(column, width)
        PersistentTableBehavior(
            self.job_table,
            self._window._session_factory,
            table_id="recent-jobs",
            remember_order=True,
            default_widths=(92, 92, 110, 62, 150, 280),
            default_sort_column=4,
            default_descending=True,
            server_sort=self._sort_job_drawer,
            fit=RECENT_JOBS_FIT,  # 0.8.15: the columns fit the width (ui/table_fit.py)
        )
        layout.addWidget(self.job_table, 1)
        # 0.8.62: the selected row's reason, in plain words (a failed Bulk Apply names its file,
        # why it stopped and what to do).
        self.job_detail_label = QLabel()
        self.job_detail_label.setObjectName("recentJobDetail")
        self.job_detail_label.setProperty("typeStyle", "caption")
        self.job_detail_label.setWordWrap(True)
        self.job_detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.job_detail_label.setVisible(False)
        layout.addWidget(self.job_detail_label)
        job_actions = QHBoxLayout()
        self.resume_scan_job_button = QPushButton(words.ACTIVITY_HISTORY_RESUME())
        self.resume_scan_job_button.setObjectName("resumeScanJobButton")
        self.resume_scan_job_button.setToolTip(words.ACTIVITY_HISTORY_RESUME_TIP())
        self.resume_scan_job_button.setEnabled(False)
        self.resume_scan_job_button.clicked.connect(self._resume_selected_scan_job)
        job_actions.addWidget(self.resume_scan_job_button)
        job_actions.addStretch(1)
        layout.addLayout(job_actions)
        self.job_table.selectionModel().selectionChanged.connect(self.update_resume_scan_action)
        self.job_table.selectionModel().selectionChanged.connect(self.show_selected_job_detail)
        return tab

    def _sort_job_drawer(self, column: int, descending: bool) -> None:
        self._job_sort = (column, descending)
        self.refresh_job_drawer()

    def refresh_job_drawer(self) -> None:
        """Read the recent jobs table again: off the GUI thread in the desktop application
        (0.8.20; 0.8.33: also while the window is built, where the table's remembered order
        read the journals on the GUI thread: most of the 9 s before the window showed on
        production; the read starts once the window is built), here in tests and embedders."""

        if not getattr(self._window, "_defer_startup_work", False):
            self._render_job_drawer(_read_recent_activities(self._window._session_factory))
            return
        self._drawer_wanted = True
        when_constructed = getattr(self._window, "_when_constructed", None)
        if callable(when_constructed):
            when_constructed(self._start_job_drawer_read)
        else:
            self._start_job_drawer_read()

    def _start_job_drawer_read(self) -> None:
        if self._drawer_runner.busy or not self._drawer_wanted:
            return  # a read running takes the request once it has ended
        self._drawer_wanted = False
        session_factory = self._window._session_factory
        self._drawer_runner.start(
            "recent_jobs", lambda _progress: _read_recent_activities(session_factory)
        )

    @Slot(str, object)
    def _on_job_drawer_read(self, _phase: str, result: object) -> None:
        if isinstance(result, list):
            self._render_job_drawer(cast(list[RecentActivity], result))
        if self._drawer_wanted:
            self._start_job_drawer_read()

    @Slot(str, str)
    def _on_job_drawer_read_failed(self, _phase: str, _message: str) -> None:
        if self._drawer_wanted:
            self._start_job_drawer_read()

    def _render_job_drawer(self, read: list[RecentActivity]) -> None:
        column, descending = getattr(self, "_job_sort", (4, True))
        activities = list(read)
        if column == 0:
            activities.sort(key=lambda item: item.label.casefold(), reverse=descending)
        elif column == 1:
            activities.sort(key=lambda item: item.state.casefold(), reverse=descending)
        elif column == 2:
            activities.sort(key=lambda item: item.progress.casefold(), reverse=descending)
        elif column == 3:
            activities.sort(key=lambda item: item.errors, reverse=descending)
        elif column == 4:
            activities.sort(key=lambda item: item.updated_at, reverse=descending)
        else:
            activities.sort(key=lambda item: item.scope.casefold(), reverse=descending)
        self.job_model.removeRows(0, self.job_model.rowCount())
        for original in activities[:12]:
            activity = original.rendered()
            job_item = QStandardItem(activity.label)
            job_item.setData(activity.scan_job_id, Qt.ItemDataRole.UserRole)
            job_item.setData(activity.detail, JOB_DETAIL_ROLE)
            state_item = QStandardItem(activity.state)
            state_item.setData(activity.raw_scan_state, Qt.ItemDataRole.UserRole)
            row = [
                job_item,
                state_item,
                QStandardItem(activity.progress),
                QStandardItem(
                    display_number(activity.errors) if viewing_draft() else str(activity.errors)
                ),
                JournalTimeItem(activity.updated_at),
                QStandardItem(activity.scope),
            ]
            if activity.detail:
                for item in row:
                    item.setToolTip(activity.detail)
            self.job_model.appendRow(row)
        if hasattr(self, "resume_scan_job_button"):
            self.update_resume_scan_action()
        if hasattr(self, "job_detail_label"):
            self.show_selected_job_detail()

    @Slot()
    def show_selected_job_detail(self) -> None:
        """Why the selected row failed or stopped, under the table (0.8.62; hidden if none)."""

        selected = self.job_table.selectionModel().selectedRows()
        detail = ""
        if len(selected) == 1:
            item = self.job_model.item(selected[0].row(), 0)
            value = None if item is None else item.data(JOB_DETAIL_ROLE)
            detail = value if isinstance(value, str) else ""
        self.job_detail_label.setText(detail)
        self.job_detail_label.setVisible(bool(detail))

    @Slot()
    def update_resume_scan_action(self) -> None:
        selected = self.job_table.selectionModel().selectedRows()
        resumable = False
        if len(selected) == 1:
            status = self.job_model.item(selected[0].row(), 1).data(Qt.ItemDataRole.UserRole)
            resumable = status in {"queued", "interrupted"}
        self.resume_scan_job_button.setEnabled(resumable and not self._window._has_active_job())

    @Slot()
    def _resume_selected_scan_job(self) -> None:
        selected = self.job_table.selectionModel().selectedRows()
        if len(selected) != 1:
            self._window.status_label.setText(words.ACTIVITY_JOBS_CHOOSE())
            return
        item = self.job_model.item(selected[0].row(), 0)
        job_id = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(job_id, str):
            self._window.status_label.setText(words.ACTIVITY_JOBS_NO_SCAN())
            return
        self.resume_scan_job(job_id)

    def resume_scan_job(self, job_id: str) -> None:
        """Resume one queued or interrupted scan from its saved scope (the journal's Continue
        Selected Scan, Activity's Continue scan and the job controls' Continue after a Pause)."""

        if self._window._reject_start_while_busy():
            return
        with self._window._session_factory() as session:
            job = ScanJobRepository(session).get(job_id)
        if job is None:
            self._window.status_label.setText(words.ACTIVITY_JOBS_GONE())
            return
        self._window.scan_controller.job.cancellation = ScanCancellationToken()
        # 0.7.98 part B: the unsupported-audio list and the zero-length audit
        # follow the settings. 0.8.36 (part RC): so do the worker processes and the share's
        # read lanes (``ScanService.for_settings``): the desktop's scans read one file at a
        # time before.
        service = ScanService.for_settings(
            self._window._session_factory,
            self._window._user_settings,
            inspector=inspect_media,
            report_finishing=True,
            progress_every=min(100, self._window._user_settings.scan_batch_size),
        )
        self._window.scan_controller.job.thread = QThread(self._window)
        self._window.scan_controller.job.worker = ScanWorker(
            service,
            None,
            self._window.scan_controller.job.cancellation,
            job_id=job_id,
        )
        self._window.scan_controller.job.worker.moveToThread(
            self._window.scan_controller.job.thread
        )
        self._window.scan_controller.job.worker.progress.connect(
            self._window.scan_controller._on_scan_progress
        )
        self._window.scan_controller.job.worker.finished.connect(
            self._window.scan_controller._on_scan_finished
        )
        self._window.scan_controller.job.worker.failed.connect(
            self._window.scan_controller._on_scan_failed
        )
        self._window.scan_controller.job.worker.finished.connect(
            self._window.scan_controller.job.thread.quit
        )
        self._window.scan_controller.job.worker.failed.connect(
            self._window.scan_controller.job.thread.quit
        )
        self._window.scan_controller.job.worker.finished.connect(
            self._window.scan_controller.job.worker.deleteLater
        )
        self._window.scan_controller.job.worker.failed.connect(
            self._window.scan_controller.job.worker.deleteLater
        )
        self._window.scan_controller.job.thread.finished.connect(
            self._window.scan_controller._on_scan_thread_finished
        )
        self._window.scan_controller.job.thread.finished.connect(
            self._window.scan_controller.job.thread.deleteLater
        )
        self._window.status_label.setText(words.ACTIVITY_JOBS_RESUMING(id=job_id[:8]))
        self._window._set_scanning_state(True)
        self._window.scan_controller.begin_scan_progress(
            scope_label=words.ACTIVITY_JOBS_SAVED(id=job_id[:8]),
            selected_files=(),
            initial_files_seen=job.files_seen,
            saved_scope=job.scope_snapshot,
        )
        thread_lifetime.start_worker(
            self._window.scan_controller.job.thread, self._window.scan_controller.job.worker
        )


def _read_recent_activities(session_factory: SessionFactory) -> list[RecentActivity]:
    """The recent scans, transaction states and workflow outcomes (any thread; 0.8.20)."""

    with session_factory() as session:
        jobs = ScanJobRepository(session).list_recent(limit=100)
    activities = [
        RecentActivity(
            label=f"Scan · {job.id[:8]}",
            state=job.status.replace("_", " ").title(),
            progress=f"{job.files_completed} / {job.files_seen}",
            errors=job.error_count,
            updated_at=job.updated_at,
            scope=(folders := scan_folders(job.scope_snapshot)) or "Selected files",
            scan_progress=(job.files_completed, job.files_seen),
            implicit_scope=not folders,
            scan_job_id=job.id,
            raw_scan_state=job.status,
        )
        for job in jobs
    ]
    transaction_groups: tuple[tuple[Message, Sequence[RecentTransactionEvent], str], ...] = (
        (
            words.ACTIVITY_JOBS_ARTWORK,
            cast(
                Sequence[RecentTransactionEvent],
                ArtworkTransactionEventStore(session_factory).list_recent(limit=100),
            ),
            "source_path",
        ),
        (
            words.ACTIVITY_JOBS_TAGS,
            cast(
                Sequence[RecentTransactionEvent],
                FileTransactionEventStore(session_factory).list_recent(limit=100),
            ),
            "target",
        ),
        (
            words.ACTIVITY_JOBS_BULK,
            cast(
                Sequence[RecentTransactionEvent],
                BulkFileTransactionEventStore(session_factory).list_recent(limit=100),
            ),
            "member_count",
        ),
        (
            words.ACTIVITY_JOBS_DUPLICATE,
            cast(
                Sequence[RecentTransactionEvent],
                DuplicateRecoveryEventStore(session_factory).list_recent(
                    limit=100, artifact="other"
                ),
            ),
            "source_path",
        ),
        # 0.7.43: folder-art quarantines apart, so they never push the other removals out.
        (
            words.ACTIVITY_JOBS_FOLDER,
            cast(
                Sequence[RecentTransactionEvent],
                DuplicateRecoveryEventStore(session_factory).list_recent(
                    limit=100, artifact="folder_art"
                ),
            ),
            "source_path",
        ),
    )
    for label, events, scope_key in transaction_groups:
        latest_by_operation: dict[str, RecentTransactionEvent] = {}
        for event in events:
            latest_by_operation.setdefault(event.operation_id, event)
        for event in latest_by_operation.values():
            event_type = str(event.event_type)
            payload = event.payload
            settled_bulk = (
                event.transaction_kind == "bulk_file_apply"
                and event_type == "RECOVERY_REQUIRED"
                and payload.get("recovery_resolution") == "settled_partial"
            )
            scope_value = payload.get(scope_key)
            if scope_key == "target" and not scope_value:
                scope_value = payload.get("source")
            implicit_scope = False
            members = None
            if scope_key == "member_count":
                count = scope_value or 0
                if type(count) is int and count >= 0:
                    members = count
                scope = f"{count} {'file' if members == 1 else 'files'}"
            else:
                scope = _activity_path_label(scope_value)
                implicit_scope = not isinstance(scope_value, str) or not scope_value
            code = str(getattr(event, "display_kind", "") or event.transaction_kind)
            kind = code.replace("_", " ").title()
            activities.append(
                RecentActivity(
                    label=f"{label.text} · {event.operation_id[:8]}",
                    operation=_TransactionJob(
                        label,
                        event.operation_id,
                        code,
                        event_type,
                        event.event_index + 1,
                        settled_bulk,
                        members,
                    ),
                    implicit_scope=implicit_scope,
                    state="Stopped (settled)"
                    if settled_bulk
                    else event_type.replace("_", " ").title(),
                    progress=f"{kind} step {event.event_index + 1}",
                    errors=int(
                        not settled_bulk
                        and (
                            event_type in {"ABORTED", "RECOVERY_REQUIRED"}
                            or bool(payload.get("error_message"))
                        )
                    ),
                    updated_at=event.occurred_at,
                    scope=scope,
                    detail=transaction_detail(payload),
                )
            )
    latest_workflow_by_operation: dict[str, WorkflowActivityEvent] = {}
    for workflow_event in WorkflowActivityEventStore(session_factory).list_recent(limit=100):
        latest_workflow_by_operation.setdefault(workflow_event.operation_id, workflow_event)
    for workflow_event in latest_workflow_by_operation.values():
        operation_label = (
            "Identification"
            if workflow_event.operation_kind == "research"
            else workflow_event.operation_kind.replace("_", " ").title()
        )
        activities.append(
            RecentActivity(
                label=f"{operation_label} · {workflow_event.operation_id[:8]}",
                state=workflow_event.event_type.title(),
                progress=(
                    "Identification / Research"
                    if workflow_event.operation_kind == "research"
                    else workflow_event.operation_kind.replace("_", " ").title()
                ),
                errors=int(workflow_event.event_type == "FAILED"),
                updated_at=workflow_event.occurred_at,
                scope=_activity_path_label(workflow_event.source_path),
                operation=_WorkflowJob(
                    workflow_event.operation_id,
                    workflow_event.operation_kind,
                    workflow_event.event_type,
                ),
                implicit_scope=not workflow_event.source_path,
                detail=(
                    workflow_event.message
                    if workflow_event.event_type in {"FAILED", "BLOCKED", "CANCELLED"}
                    else ""
                ),
            )
        )
    return activities


def transaction_detail(payload: dict[str, object]) -> str:
    """A journal event's recorded reason (0.8.62): a batch's ``error_message``, else a file
    write's ``failure`` reason; empty when it recorded none."""

    message = payload.get("error_message")
    if isinstance(message, str) and message.strip():
        return message
    failure = payload.get("failure")
    if isinstance(failure, dict):
        for key in ("reason", "message"):
            value = failure.get(key)
            if isinstance(value, str) and value.strip():
                text = value.strip()
                return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")
    return ""
