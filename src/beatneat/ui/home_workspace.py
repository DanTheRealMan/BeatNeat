"""The read-only Home dashboard and its links to workspaces.

0.8.62: Home's header is one row. The library status line
sits beside the title (it wraps under itself when the row is narrow) and "Updated 5 min ago"
beside Refresh, with the trend period and Take the tour; a narrow Home puts the controls under
the title (``_fit_header``). Home has no Needs you button: its Configuration and health card
lists every need, and the other workspaces have the button in their title row
(``ui/needs_you.py``)."""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QPaintEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayoutItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.activity_feed import ActivityDetail, ActivityEntry, entry_for_change
from beatneat.application.home_overview import (
    HomeOverview,
    RecentChange,
    change_title,
    plural,
)
from beatneat.application.home_status import DecisionWeek, HomeRuntime
from beatneat.application.library_analytics import HOME_TREND_DAYS, HomeHealth
from beatneat.application.review_pace import BulkReviewPace, ReviewPace
from beatneat.config import HOME_SECTION_LABELS, HomeSection
from beatneat.db.home_overview_repository import LibraryStatusCounts
from beatneat.db.operation_run_repository import RunCard
from beatneat.messages import display_date, display_time, viewing_draft
from beatneat.platform_paths import library_location_notice
from beatneat.ui import messages_home as first
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON, set_action_icon
from beatneat.ui.activity_workspace import InterruptedSummary, UndoState
from beatneat.ui.charts import format_bytes
from beatneat.ui.deferred_layout import DeferredSteps, deferred_layout_timer, showing_together
from beatneat.ui.home_activity import (
    HomeActivityChips,
    HomeActivityRow,
    HomeInterruptedRow,
    chip_counts,
    day_label,
    in_chip,
    needs_detail,
)
from beatneat.ui.home_configuration_panel import ConfigurationPanel
from beatneat.ui.home_dashboard import (
    LibraryFigures,
    StatusRow,
    freshness,
)
from beatneat.ui.home_decisions import DecisionsPanel
from beatneat.ui.home_glyphs import HomeGlyph
from beatneat.ui.home_health import HomeHealthPanel
from beatneat.ui.home_running import (
    API_SERVER,
    JobView,
    RunningPanel,
    count_line,
    local_view,
    other_view,
    run_label,
    server_view,
)
from beatneat.ui.layout_items import layout_entries, measured
from beatneat.ui.library_workspace import PipelineCounts, next_pipeline_action
from beatneat.ui.segment_width import keep_room_for_checked_words
from beatneat.ui.window_jobs import WindowJob

if TYPE_CHECKING:
    from beatneat.application.unreadable_files import HealthFingerprints

CHANGE_ROWS_READ = 24
_MIN_CHANGE_ROWS = 6
# 0.8.61: the narrowest the cards beside Configuration and health get when its column is given
# the width of its wide form (they are 433 px wide in a 1600 px window's three columns).
COMPANION_MIN_WIDTH = 430
# 0.8.62: the header stays one row while the status line keeps at least about this many
# characters beside the title; narrower, the controls go under the title.
STATUS_MIN_CHARACTERS = 28
# What an empty chip of Recent activity is out of ("No writes among the latest changes.").
_CHIP_WORDS = {
    "writes": msg.HOME_NO_WRITES,
    "removals": msg.HOME_NO_REMOVALS,
    "undone": msg.HOME_NO_UNDO,
}


@dataclass(frozen=True, slots=True)
class RunningJob:
    """One job the window is running, as Home lists it."""

    label: str
    detail: str = ""
    done: int | None = None
    total: int | None = None
    key: str = ""


@dataclass(frozen=True, slots=True)
class NextStep:
    """The next step card's words for one pipeline action."""

    action: str
    title: str
    detail: str
    button: str


def next_step_for(counts: PipelineCounts) -> NextStep:
    """Offer existing proposals before retrying songs still waiting for a match."""

    action, _ribbon_label, _context = next_pipeline_action(counts)
    if counts.awaiting_review or counts.approved:
        action = "open_review"
    if action == "add_folder":
        return NextStep(
            action,
            msg.HOME_ADD_MUSIC(),
            msg.HOME_CHOOSE_SCOPE() if viewing_draft() else first.ADD(),
            msg.HOME_ADD(),
        )
    if action == "scan" and counts.indexed == 0:
        return NextStep(
            action,
            msg.HOME_SCAN_LIBRARY(),
            msg.HOME_INVENTORY() if viewing_draft() else first.READ(),
            first.SCAN(),
        )
    if action in {"filter_not_fingerprinted", "filter_ready_to_identify"}:
        return NextStep(
            "process",
            msg.HOME_IDENTIFY(n=counts.indexed) if viewing_draft() else first.FIND(),
            (
                msg.HOME_NEED_FINGERPRINT(n=counts.not_fingerprinted)
                if counts.not_fingerprinted
                else msg.HOME_NEED_IDENTIFY(n=counts.ready_to_identify)
            )
            if viewing_draft()
            else first.LOOKUP(),
            msg.STEP_IDENTIFY() if viewing_draft() else first.PROCESS(n=counts.indexed),
        )
    if action == "open_review" and counts.awaiting_review:
        count = counts.awaiting_review
        return NextStep(
            action,
            msg.HOME_REVIEW(n=count),
            msg.HOME_AWAITING_REVIEW(n=count) if viewing_draft() else first.REVIEW(),
            msg.HOME_START_REVIEW(),
        )
    if action == "open_review":
        count = counts.approved
        return NextStep(
            action,
            msg.HOME_APPLY(n=count),
            msg.HOME_APPROVAL_NOTE(n=count),
            msg.HOME_OPEN_APPROVALS(),
        )
    if action == "open_applied":
        count = counts.applied
        return NextStep(
            action,
            msg.HOME_WRITTEN(n=count),
            msg.HOME_APPLIED_NOTE(n=count),
            msg.HOME_VIEW_APPLIED(),
        )
    return NextStep(
        action,
        msg.HOME_NOTHING_WAITING() if viewing_draft() else first.EMPTY(),
        msg.HOME_NOTHING_PENDING() if viewing_draft() else first.AGAIN(),
        msg.HOME_SCAN_CHANGES(),
    )


# The next step button's icon (ui/action_icons.py) for each pipeline action.
_NEXT_STEP_ICONS: dict[str, str] = {
    "add_folder": "folder_add",
    "scan": "scan",
    "process": "fingerprint",
    "progress": "sync",
    "filter_ready_to_identify": "identify",
    "open_review": "approve",
    "open_applied": "check",
}


def next_step_icon(step: NextStep) -> str:
    """The drawn icon key of the next step's button (never the generic fallback)."""

    return _NEXT_STEP_ICONS.get(step.action, "scan")


def status_line(status: LibraryStatusCounts | None, now: datetime | None = None) -> str:
    """Tracks, albums, artists and the last scan, in local time."""

    if status is None:
        return msg.HOME_READING_LIBRARY()
    if status.tracks == 0:
        return msg.HOME_NO_TRACKS()
    parts = [
        msg.HOME_TRACK_COUNT(n=status.tracks),
        msg.HOME_ALBUM_COUNT(n=status.albums),
        msg.HOME_ARTIST_COUNT(n=status.artists),
    ]
    if status.last_scan_at is None:
        parts.append(msg.HOME_NO_SCAN())
    else:
        parts.append(msg.HOME_LAST_SCAN(when=format_when(status.last_scan_at, now)))
    return " · ".join(parts)


def change_detail(change: RecentChange, now: datetime | None = None) -> str:
    """When, and what kind of change: the row's second line."""

    parts: list[str] = []
    if change.name:
        parts.append(change.name)
    parts.append(_when_span(change.first_at, change.last_at, now))
    if change.category == "tags" and not change.is_undo:
        if change.count == 1:
            parts.append(msg.HOME_TAGS_FOLDER() if change.moved else msg.HOME_TAGS())
        elif change.moved:
            parts.append(msg.HOME_MOVED(n=change.moved))
    elif change.category == "batch":
        parts.append(msg.HOME_BATCH_UNDO() if change.is_undo else msg.HOME_BATCH())
    elif change.is_undo:
        parts.append(msg.HOME_UNDONE())
    return " · ".join(parts)


def format_when(value: datetime, now: datetime | None = None, *, capital: bool = False) -> str:
    """``today 10:42``, ``yesterday 09:15`` or the Windows short date and time, local time."""

    local = (value if value.tzinfo is not None else value.replace(tzinfo=UTC)).astimezone()
    current = (now or datetime.now(UTC)).astimezone()
    time_text = display_time(local)
    if local.date() == current.date():
        day = msg.HOME_TODAY()
    elif local.date() == current.date() - timedelta(days=1):
        day = msg.HOME_YESTERDAY()
    elif viewing_draft():
        day = msg.HOME_DATE(date=local.date())
    else:
        day = display_date(local.date())
    text = f"{day} {time_text}"
    return text[:1].upper() + text[1:] if capital else text


def _when_span(first: datetime, last: datetime, now: datetime | None) -> str:
    newest = format_when(last, now, capital=True)
    if last - first < timedelta(minutes=1):
        return newest
    oldest = format_when(first, now, capital=True)
    if first.astimezone().date() == last.astimezone().date():
        until = display_time(last.astimezone())
        return msg.HOME_SPAN(start=oldest, end=until)
    return msg.HOME_SPAN(start=oldest, end=format_when(last, now))


class HomeWorkspace(QWidget):
    """Library figures, decisions, configuration, jobs and recent activity."""

    next_step_requested = Signal(str)
    refresh_requested = Signal()
    first_painted = Signal()
    trend_period_changed = Signal(int)
    destination_requested = Signal(str)
    figure_requested = Signal(str)
    local_job_requested = Signal(object)
    history_requested = Signal()
    # 0.8.59: Take the tour in the title row (the guided tour, as Help's Take the tour again).
    tour_requested = Signal()
    # 0.8.6: the health panel's Open Analytics, and a chart's drill-down (a Drill dict).
    analytics_requested = Signal()
    drill_requested = Signal(object)

    # Library health's albums line: Open Albums (Library's Albums view on Needs attention).
    albums_requested = Signal()
    # 0.8.x (unreleased): Library health's paths line: Shorten names.
    shorten_requested = Signal()
    # 0.8.x (unreleased; part Y): the fingerprint lines' Retry and Show files.
    retry_fingerprints_requested = Signal()
    unreadable_requested = Signal()
    # 0.8.37 (part RP): the full-decode line's Show files.
    decode_verify_requested = Signal()
    # 0.8.x (unreleased; part Y9): the split albums line's Open Duplicate albums.
    split_albums_requested = Signal()
    # 0.8.37 (part LE): the recovery folder line's Open Settings.
    recovery_settings_requested = Signal()
    # 0.8.9: (journal, operation_id) of a change's newest transaction; the window opens Activity
    # at its row.
    change_requested = Signal(str, str)
    # 0.8.59 (Your decisions B): Apply… opens Review's Apply confirmation for the approved
    # changes.
    apply_requested = Signal()
    # 0.8.59 (Recent activity B): a row's Undo… (an ActivityEntry; Activity's own Undo), a row
    # opened for its changes (read off the GUI thread), and the interrupted changes' row.
    activity_undo_requested = Signal(object)
    file_retry_requested = Signal(str)
    activity_detail_requested = Signal(object)
    interrupted_requested = Signal()
    # 0.8.59: (RunCard, "pause" | "continue" | "cancel") for a run Running and next lists
    # (0.8.61: no Stop; Cancel has asked first).
    run_control_requested = Signal(object, str)
    # 0.8.59: Library quality's Show N was opened or folded; the
    # shell remembers it across restarts (ui/home_interface_state.py).
    quality_details_toggled = Signal(bool)
    # 0.8.59: a paused run Dismiss hid from Home (its run id); the
    # shell remembers it (ui/home_interface_state.py). The run is untouched.
    run_dismissed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeWorkspace")
        self.setAccessibleName(msg.HOME_WORKSPACE())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("homeScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        self._activity_viewport = scroll.viewport()
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        # 0.8.62: another Text size or theme fits the header row again (only the header).
        self._header_timer = deferred_layout_timer(self, self._refit_header)
        self._activity_fit = QTimer(self)
        self._activity_fit.setSingleShot(True)
        self._activity_fit.timeout.connect(self._render_changes)
        content = QWidget()
        content.setObjectName("homeContent")
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        self._content_layout = layout
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        # 0.8.62: one header row (the module docstring): the title and the status line, then
        # the controls; ``_fit_header`` stacks them when Home is narrow.
        self._header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._header.setSpacing(16)
        self._header_stacked = False
        title_band = QHBoxLayout()
        title_band.setSpacing(12)
        self._title_band = title_band
        self._title = QLabel(msg.HOME_TITLE())
        self._title.setObjectName("homeTitle")
        self._title.setAccessibleName(msg.HOME_TITLE())
        title_band.addWidget(self._title, 0, Qt.AlignmentFlag.AlignBaseline)
        self.status_label = QLabel(status_line(None))
        self.status_label.setObjectName("homeStatusLine")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName(msg.HOME_STATUS())
        title_band.addWidget(self.status_label, 1, Qt.AlignmentFlag.AlignBaseline)
        self._header.addLayout(title_band, 1)
        self.header_controls = QWidget(content)
        self.header_controls.setObjectName("homeHeaderControls")
        controls = QHBoxLayout(self.header_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(12)
        controls.addWidget(self._build_trend_switch())
        # "Updated 5 min ago": when Home last read its facts, beside the Refresh that reads them.
        self.updated_label = QLabel("")
        self.updated_label.setObjectName("homeUpdatedNote")
        controls.addWidget(self.updated_label)
        refresh = QPushButton(msg.HOME_REFRESH())
        refresh.setObjectName("homeRefreshButton")
        refresh.setProperty("kind", "quiet")
        refresh.setAccessibleName(msg.HOME_REFRESH_NAME())
        refresh.setToolTip(msg.HOME_REFRESH_TIP())
        refresh.clicked.connect(self.refresh_requested)
        controls.addWidget(refresh)
        # 0.8.59: the guided tour again from Home (Help keeps its own link).
        self.tour_button = QPushButton(msg.HOME_TOUR())
        self.tour_button.setObjectName("homeTourButton")
        self.tour_button.setProperty("kind", "quiet")
        self.tour_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.tour_button.setAccessibleName(msg.HOME_TOUR_NAME())
        self.tour_button.setToolTip(msg.HOME_TOUR_TIP())
        self.tour_button.clicked.connect(self.tour_requested)
        controls.addWidget(self.tour_button)
        self._header.addWidget(self.header_controls, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(self._header)
        self._location = QLabel(library_location_notice())
        self._location.setObjectName("homeLibraryLocationNotice")
        self._location.setAccessibleName(msg.HOME_LOCATION())
        self._location.setTextFormat(Qt.TextFormat.PlainText)
        self._location.setWordWrap(True)
        self._location.setVisible(bool(self._location.text()))
        layout.addWidget(self._location)
        from beatneat import platform_paths

        folders = platform_paths.automatic_folders()
        self._other_library = None
        if folders:
            from beatneat.ui.other_library_notice import OtherLibraryNotice

            self._other_library = OtherLibraryNotice(folders)
            layout.addWidget(self._other_library)
            self.first_painted.connect(
                self._other_library.start, Qt.ConnectionType.QueuedConnection
            )
        # Independent of asynchronous Home snapshots. A late read must not overwrite the
        # current writer's progress or put the line back after recovery has finished.
        self.recovery_line = QLabel(content)
        self.recovery_line.setObjectName("homeRecoveryProgress")
        self.recovery_line.setAccessibleName(msg.HOME_CHECKING())
        self.recovery_line.setTextFormat(Qt.TextFormat.PlainText)
        self.recovery_line.setWordWrap(True)
        self.recovery_line.hide()
        layout.addWidget(self.recovery_line)

        self._figures = LibraryFigures()
        self._figures.activated.connect(self.figure_requested)
        # 0.8.59: what Your decisions shows, kept here (the card is built after the first frame)
        # and handed to it when it is built.
        self._decision_counts: tuple[int, int] | None = None
        self._decision_queues: dict[str, int | None] = {}
        self._damage: tuple[int, int] | None = None
        self._checkup: tuple[int, datetime, str] | None = None
        self._written: tuple[int | None, int] | None = None
        self._apply_state = ("", "")
        self._layout_ready = False
        self._has_painted = False
        self._defer_cards = False
        self._cards_closed = False
        self._cards_started = False
        self._initial_cards = DeferredSteps(self)
        self._activity_frames = DeferredSteps(self)
        self._trend_frames = DeferredSteps(self)
        self._quality_pending: dict[str, Callable[[], None]] = {}
        # Library quality's remembered Show N, handed to the card when it is built.
        self._quality_details_open = False
        # The paused runs hidden from Running and next (Dismiss), by run id.
        self._dismissed_runs: frozenset[str] = frozenset()
        self._first_steps = self._build_next_step_card()
        self._first_steps.hide()
        layout.addWidget(self._first_steps)

        self._dashboard = QGridLayout()
        self._dashboard.setContentsMargins(0, 0, 0, 0)
        self._dashboard.setSpacing(12)
        self._decisions_and_activity = QWidget(content)
        self._decisions_and_activity.setObjectName("homeDecisionsAndActivity")
        self._decisions_layout = QVBoxLayout(self._decisions_and_activity)
        self._decisions_layout.setContentsMargins(0, 0, 0, 0)
        self._decisions_layout.setSpacing(self._dashboard.spacing())
        self._configuration = ConfigurationPanel()
        self._configuration.activated.connect(self.destination_requested)
        # 0.8.61: the card's column and how many cards share its row (Home's column split).
        self._configuration_column: int | None = None
        self._configuration_companions = 0
        self._configuration.wide_width_changed.connect(self._width_timer.start)
        self._decision_weeks: tuple[DecisionWeek, ...] = ()
        self._approval_pace: ReviewPace | None = None
        self._bulk_approval_pace: BulkReviewPace | None = None
        self._approval_pace_enabled = True
        self._home_runtime: HomeRuntime | None = None
        self._health_panel: HomeHealthPanel | None = None
        self._section_widgets: dict[HomeSection, QWidget] = {
            "figures": self._figures,
            "quality": self._quality_loading(),
            "configuration": self._configuration,
            "jobs": self._build_jobs_panel(),
            "activity": self._build_changes_panel(),
        }
        self._sections: tuple[HomeSection, ...] = tuple(HOME_SECTION_LABELS)
        self._column_count = 0
        layout.addLayout(self._dashboard)
        layout.addStretch(1)
        self._arrange_sections(columns=1)

        self._pipeline_counts: PipelineCounts | None = None
        self._lookup_ready = True
        self._processing_detail = ""
        self._oldest_proposal: datetime | None = None
        self._next_step = next_step_for(PipelineCounts(0, 0, 0, 0, 0, 0))
        self._overview: HomeOverview | None = None
        self._recent_activity: (
            tuple[tuple[RecentChange, ...], tuple[ActivityEntry, ...] | None] | None
        ) = None
        self._activity_read_failed = False
        self._row_keys: list[tuple[str, str]] = []
        self._status_rows: tuple[StatusRow, ...] | None = None
        self._render_next_step()
        self._render_changes()
        self.set_running_jobs(())

    def _build_trend_switch(self) -> QWidget:
        switch = QWidget(self)
        switch.setAccessibleName(msg.HOME_PERIOD())
        layout = QHBoxLayout(switch)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._trend_period = QButtonGroup(switch)
        for days, segment in ((HOME_TREND_DAYS, "first"), (30, "last")):
            button = QPushButton(msg.HOME_LAST_DAYS(days=days), switch)
            button.setObjectName(f"homeTrend{days}Button")
            button.setProperty("segment", True)
            button.setProperty("segmentPosition", segment)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setToolTip(msg.HOME_COMPARE(days=days))
            button.setCheckable(True)
            button.setChecked(days == HOME_TREND_DAYS)
            keep_room_for_checked_words(button, 28)  # bold when checked (padding 14 px a side)
            layout.addWidget(button)
            self._trend_period.addButton(button, days)
        self._trend_period.idToggled.connect(self._on_trend_toggled)
        return switch

    @property
    def trend_days(self) -> int:
        return self._trend_period.checkedId()

    def _on_trend_toggled(self, days: int, checked: bool) -> None:
        if checked:
            self.trend_period_changed.emit(days)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # 0.8.62: another Text size or theme changes what the header row needs.
        timer = getattr(self, "_header_timer", None)  # None while it is being built
        if timer is not None and event.type() in {QEvent.Type.StyleChange, QEvent.Type.FontChange}:
            timer.start()

    def _refit_header(self) -> None:
        if self.isVisible():
            margins = self._content_layout.contentsMargins()
            self._fit_header(self.width() - margins.left() - margins.right())

    @property
    def header_stacked(self) -> bool:
        """Whether the header's controls sit under the title (a narrow Home)."""

        return self._header_stacked

    def header_height(self) -> int:
        """The header's height: the title row (and the controls under it when narrow)."""

        return self._header.geometry().height()

    def _fit_header(self, width: int) -> None:
        """0.8.62: one row while the title, a readable status line and the controls fit in
        ``width``; narrower, the controls go under the title (the status line wraps either
        way)."""

        needed = (
            self._title.sizeHint().width()
            + self._title_band.spacing()
            + self.status_label.fontMetrics().averageCharWidth() * STATUS_MIN_CHARACTERS
            + 16
            + self.header_controls.sizeHint().width()
        )
        stacked = width < needed
        if stacked == self._header_stacked:
            return
        self._header_stacked = stacked
        self._header.setDirection(
            QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        )
        self._header.setSpacing(8 if stacked else 16)
        self._header.setAlignment(
            self.header_controls,
            Qt.AlignmentFlag.AlignLeft if stacked else Qt.AlignmentFlag.AlignVCenter,
        )

    def _follow_width(self) -> None:
        if not self.isVisible() or (self._defer_cards and not self._layout_ready):
            return
        width = self.width()
        margin = 12 if width < 570 else 24
        self._content_layout.setContentsMargins(margin, 20, margin, 20)
        self._fit_header(width - 2 * margin)
        # 0.8.59: Running and next stacks its lanes and goes dense by Home's own width.
        self._running_panel.set_available_width(width - 2 * margin)
        self._figures.arrange(6 if width >= 1040 else 3 if width >= 550 else 2)
        if self._health_panel is not None:
            self._health_panel.set_compact_header(width < 570)
        columns = self._preferred_columns()
        # 0.8.59: Your decisions is built at the first resize (after the widget is built, at any
        # width), then follows the layout.
        build_decisions = not self._layout_ready
        self._layout_ready = True
        if columns != self._column_count or (build_decisions and self._decisions_wanted()):
            self._arrange_sections(columns=columns)
        self._fit_configuration_column(width - 2 * margin)
        self._activity_fit.start()

    def _preferred_columns(self) -> int:
        width = self.width()
        if self.window().width() >= 1600 and width >= 1200:
            return 3
        return 2 if width >= 850 else 1

    def _fit_configuration_column(self, width: int) -> None:
        """0.8.61: give Configuration and health the width of its wide form when the cards
        beside it keep at least ``COMPANION_MIN_WIDTH`` each; otherwise the columns share the
        row equally and the card takes its narrow form (never a squeezed wide one)."""

        grid = self._dashboard
        column = self._configuration_column
        companions = self._configuration_companions
        wanted = 0
        if column is not None and companions > 1:
            scroll_bar = self._activity_viewport.parentWidget()
            extent = 0
            if isinstance(scroll_bar, QScrollArea) and scroll_bar.verticalScrollBar().isVisible():
                extent = scroll_bar.verticalScrollBar().width()
            room = width - extent - grid.spacing() * (companions - 1)
            wide = self._configuration.wide_width()
            if room - wide >= (companions - 1) * COMPANION_MIN_WIDTH:
                wanted = wide
        for index in range(3):
            minimum = wanted if index == column else 0
            if grid.columnMinimumWidth(index) != minimum:
                grid.setColumnMinimumWidth(index, minimum)

    @property
    def has_painted(self) -> bool:
        return self._has_painted

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self._has_painted:
            self._has_painted = True
            self.first_painted.emit()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._width_timer.start()
        if self._defer_cards:
            QTimer.singleShot(0, self, self._start_initial_cards)

    def set_sections(self, sections: tuple[HomeSection, ...]) -> None:
        if sections != self._sections:
            self._sections = sections
            self._arrange_sections(columns=self._column_count)

    def prepare_tour(self) -> None:
        """Make the lazy Decisions card available before the tour looks for its stops."""
        if self._decisions_wanted():
            self._section_widgets["decisions"] = self._build_decisions()
            self._arrange_sections(columns=self._column_count)

    def _decisions_wanted(self) -> bool:
        return "decisions" in self._sections and "decisions" not in self._section_widgets

    def _build_decisions(self) -> DecisionsPanel:
        decisions = DecisionsPanel()
        self._connect_decisions(decisions)
        return decisions

    def _connect_decisions(self, decisions: DecisionsPanel) -> None:
        decisions.analytics_requested.connect(self.analytics_requested)
        decisions.destination_requested.connect(self.destination_requested)
        decisions.apply_requested.connect(self.apply_requested)
        decisions.activity_requested.connect(self.history_requested)
        decisions.decode_requested.connect(self.decode_verify_requested)
        decisions.set_weeks(self._decision_weeks)
        decisions.set_pace(*self._shown_paces())
        if self._decision_counts is not None:
            decisions.set_pipeline(*self._decision_counts)
        decisions.set_oldest_proposal(self._oldest_proposal)
        for key, count in self._decision_queues.items():
            decisions.set_queue(key, count)
        if self._damage is not None:
            decisions.set_damaged(*self._damage)
        if self._checkup is not None:
            decisions.set_checkup(*self._checkup)
        if self._written is not None:
            decisions.set_written(*self._written)
        decisions.set_apply_state(*self._apply_state)

    def defer_card_updates(self) -> None:
        """Enable staged drawing for the desktop window before Home first paints."""

        self._defer_cards = True
        self._configuration.defer_updates()
        self._running_panel.defer_updates()
        self.first_painted.connect(self._start_initial_cards, Qt.ConnectionType.QueuedConnection)

    def _start_initial_cards(self) -> None:
        if not self._cards_closed and not self._cards_started:
            self._cards_started = True
            self._initial_cards.replace(self._build_initial_cards())

    def _build_initial_cards(self) -> Generator[None, None, None]:
        content = self._dashboard.parentWidget()
        if self._decisions_wanted():
            paired = self._preferred_columns() >= 2 and ("decisions", "activity") in pairwise(
                self._sections
            )
            parent = self._decisions_and_activity if paired else content
            decisions = DecisionsPanel(parent, defer_build=True)
            decisions.hide()
            yield from decisions.build_widgets()
            if self._decisions_wanted():
                self._connect_decisions(decisions)
                self._section_widgets["decisions"] = decisions
            else:
                decisions.deleteLater()
            yield
        if self._health_panel is None:
            panel = HomeHealthPanel(content, show_meters=False, defer_build=True)
            panel.hide()
            yield from panel.build_widgets()
            yield
            self._install_health_panel(panel)
            yield
        self._layout_ready = True
        self._column_count = 0  # new cards have not taken their places yet
        self._width_timer.start()
        pending, self._quality_pending = self._quality_pending, {}
        for render in pending.values():
            yield
            render()

    def cancel_card_updates(self) -> None:
        self._cards_closed = True
        if self._other_library:
            self._other_library.shutdown()
        self._initial_cards.clear()
        self._configuration.cancel_updates()
        self._running_panel.cancel_updates()
        self._activity_frames.clear()
        self._trend_frames.clear()
        self._quality_pending.clear()

    def _when_quality_ready(self, key: str, render: Callable[[], None]) -> None:
        if self._defer_cards and self.isVisible() and self._health_panel is None:
            self._quality_pending[key] = render
        else:
            render()

    @property
    def decisions_panel(self) -> DecisionsPanel | None:
        """Your decisions, once built (the first resize after Home is built)."""

        panel = self._section_widgets.get("decisions")
        return panel if isinstance(panel, DecisionsPanel) else None

    def _arrange_sections(self, *, columns: int) -> None:
        self._column_count = columns
        self._configuration.set_compact(columns < 3)
        pair_activity = columns >= 2 and ("decisions", "activity") in pairwise(self._sections)
        if self._layout_ready and self._decisions_wanted():
            self._section_widgets["decisions"] = self._build_decisions()
        self._dashboard.removeWidget(self._decisions_and_activity)
        for existing in self._section_widgets.values():
            self._dashboard.removeWidget(existing)
            self._decisions_layout.removeWidget(existing)
        row, column = 0, 0
        companions = {"quality", "configuration", "decisions"}
        placed: list[QWidget] = []
        rows_of: dict[str, int] = {}
        self._configuration_column = None
        for section in self._sections:
            widget = self._section_widgets.get(section)
            if widget is None or (section == "activity" and pair_activity):
                continue
            if section == "decisions" and pair_activity:
                activity = self._section_widgets["activity"]
                self._decisions_layout.addWidget(widget)
                self._decisions_layout.addWidget(activity)
                placed += [widget, activity]
                widget = self._decisions_and_activity
            if section in companions and columns > 1 and (section != "decisions" or columns == 3):
                self._dashboard.addWidget(widget, row, column, 1, 1, Qt.AlignmentFlag.AlignTop)
                rows_of[section] = row
                if section == "configuration":
                    self._configuration_column = column
                column += 1
                if column == columns:
                    row, column = row + 1, 0
            else:
                if column:
                    row, column = row + 1, 0
                self._dashboard.addWidget(widget, row, 0, 1, columns)
                row += 1
            placed.append(widget)
        # 0.8.61: a section already shown stays shown (showing a hidden widget lays the whole
        # page out; hiding and showing every section did that once per section).
        for widget in (self._decisions_and_activity, *self._section_widgets.values()):
            if widget not in placed:
                widget.hide()
        newly_shown = [widget for widget in placed if widget.isHidden()]
        with showing_together(self._activity_viewport, enabled=bool(newly_shown)):
            for widget in newly_shown:
                widget.show()
        for column in range(3):
            self._dashboard.setColumnStretch(column, int(column < columns))
        home_row = rows_of.get("configuration")
        self._configuration_companions = sum(found == home_row for found in rows_of.values())
        self._activity_fit.start()

    def set_decisions(
        self,
        weeks: tuple[DecisionWeek, ...],
        pace: ReviewPace | None = None,
        bulk_pace: BulkReviewPace | None = None,
    ) -> None:
        """The weekly decisions and the approval pace: one at a time and, 0.8.58, bulk."""

        self._decision_weeks = weeks
        self._approval_pace = pace
        self._bulk_approval_pace = bulk_pace
        decisions = self._section_widgets.get("decisions")
        if isinstance(decisions, DecisionsPanel):
            decisions.set_weeks(weeks)
            decisions.set_pace(*self._shown_paces())
            self._activity_fit.start()

    def set_approval_pace_enabled(self, enabled: bool) -> None:
        """``home_show_approval_pace``: it shows or hides both figures."""

        self._approval_pace_enabled = enabled
        decisions = self._section_widgets.get("decisions")
        if isinstance(decisions, DecisionsPanel):
            decisions.set_pace(*self._shown_paces())
            self._activity_fit.start()

    def _shown_paces(self) -> tuple[ReviewPace | None, BulkReviewPace | None]:
        if not self._approval_pace_enabled:
            return None, None
        return self._approval_pace, self._bulk_approval_pace

    def set_oldest_proposal(self, value: datetime | None) -> None:
        self._oldest_proposal = value
        if (decisions := self.decisions_panel) is not None:
            decisions.set_oldest_proposal(value)
        if self._pipeline_counts is not None:
            self.set_pipeline_counts(self._pipeline_counts)

    def _set_decision_queue(self, key: str, count: int | None) -> None:
        self._decision_queues[key] = count
        if (decisions := self.decisions_panel) is not None:
            decisions.set_queue(key, count)
            self._activity_fit.start()

    def set_measured_suggestions(self, count: int | None) -> None:
        """0.8.64: Your decisions' "N BPM and key suggestions ready to review" (the overnight
        measurement's last finished pass; Review… opens its results)."""

        if count != self._decision_queues.get("measured_suggestions"):
            self._set_decision_queue("measured_suggestions", count)

    def set_outdated_audits(self, count: int | None) -> None:
        """0.8.63: Your decisions' "N files were checked by an older version" (Check again)."""

        if count != self._decision_queues.get("outdated"):
            self._set_decision_queue("outdated", count)

    def set_decode_damage(self, damaged: int | None, undecodable: int = 0) -> None:
        """0.8.59: Your decisions' damaged files (the Full decode check's verdicts)."""

        self._damage = None if damaged is None else (damaged, undecodable)
        if (decisions := self.decisions_panel) is not None:
            decisions.set_damaged(damaged, undecodable)
            self._activity_fit.start()

    def set_apply_state(self, reason: str = "", note: str = "") -> None:
        """0.8.59: why Your decisions' Apply… can't write now, or what it will do."""

        if (reason, note) == self._apply_state:
            return
        self._apply_state = (reason, note)
        if (decisions := self.decisions_panel) is not None:
            decisions.set_apply_state(reason, note)

    def set_status_rows(self, rows: tuple[StatusRow, ...]) -> None:
        # 0.8.61: the shell hands the same rows over at each follow of the window (every
        # 0.75-5 s); the card then only refreshes its ages, and nothing else is laid out.
        drawn = self._configuration.set_rows(rows)
        if rows == self._status_rows:
            if drawn:
                self._activity_fit.start()
            return
        self._status_rows = rows
        self._activity_fit.start()

    @property
    def configuration_panel(self) -> ConfigurationPanel:
        return self._configuration

    def reveal_needs(self) -> None:
        """0.8.62: the Needs you list's Open Home: Configuration and health scrolled into view
        (its needs first), nothing opened."""

        card = self._configuration
        rows = card.need_rows()
        target: QWidget = rows[0] if rows else card
        viewport = self._activity_viewport.parentWidget()
        if isinstance(viewport, QScrollArea):
            viewport.ensureWidgetVisible(card, 0, 24)
            viewport.ensureWidgetVisible(target, 0, 24)
        if rows:
            rows[0].focus_fix()

    def set_duplicate_counts(self, *, groups: int | None, past_removals: int | None = None) -> None:
        if groups is not None and groups != self._decision_queues.get("duplicates"):
            self._set_decision_queue("duplicates", groups)
        if past_removals is not None and past_removals != self._decision_queues.get(
            "past_removals"
        ):
            self._set_decision_queue("past_removals", past_removals)

    def set_checkup_summary(
        self,
        *,
        checked_at: datetime | None,
        findings: int,
        largest: str = "",
        clear: bool = True,
    ) -> None:
        """``clear`` (0.9.9): without findings, whether every check covered everything."""

        if checked_at is None:
            self._checkup = None
            if (decisions := self.decisions_panel) is not None:
                decisions.set_checkup(None, None)
            if self._health_panel is not None:
                self._health_panel.set_checkup_line(None)
            return
        detail = f"Open the check-up · {plural(findings, 'finding')} · {freshness(checked_at)}"
        if largest:
            detail += f" · {largest}"
        self._checkup = (findings, checked_at, largest)
        if (decisions := self.decisions_panel) is not None:
            decisions.set_checkup(findings, checked_at, largest)
        self.health_panel.set_checkup_line(detail.removeprefix("Open the check-up · "), clear=clear)

    # The next step -------------------------------------------------------------------------

    def _build_next_step_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("homeNextStepCard")
        card.setAccessibleName(msg.HOME_STEP())
        layout = QHBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(4)
        caption = QLabel(msg.HOME_STEP().upper())
        caption.setObjectName("homeNextStepCaption")
        words.addWidget(caption)
        self.next_step_title = QLabel()
        self.next_step_title.setObjectName("homeNextStepTitle")
        self.next_step_title.setWordWrap(True)
        words.addWidget(self.next_step_title)
        self.next_step_detail = QLabel()
        self.next_step_detail.setObjectName("homeNextStepDetail")
        self.next_step_detail.setWordWrap(True)
        words.addWidget(self.next_step_detail)
        layout.addLayout(words, 1)
        self.next_step_button = QPushButton()
        self.next_step_button.setObjectName("homeNextStepButton")
        # The one primary action of the card (kind: the design system's button variants).
        self.next_step_button.setProperty("kind", "primary")
        self.next_step_button.clicked.connect(self._emit_next_step)
        layout.addWidget(self.next_step_button, 0, Qt.AlignmentFlag.AlignVCenter)
        return card

    def set_pipeline_counts(self, counts: PipelineCounts) -> None:
        """The counts the pipeline ribbons were drawn with; the card follows the same rule."""

        self._pipeline_counts = counts
        if self._overview is not None:
            self._show_status_counts(self._overview)
        self._figures.set_pipeline(counts.indexed, counts.fingerprint_ready, counts.identified)
        if self._health_panel is not None:
            self._health_panel.set_pipeline(
                counts.indexed, counts.fingerprint_ready, counts.identified
            )
        self._first_steps.show()
        self._update_step(self.running_views())
        pair = (counts.awaiting_review, counts.approved)
        if pair != self._decision_counts:
            self._decision_counts = pair
            if (decisions := self.decisions_panel) is not None:
                decisions.set_pipeline(*pair)
                self._activity_fit.start()

    def set_review_apply_count(self, count: int) -> None:
        """Review can finish refreshing before or after the inventory summary."""
        counts = self._pipeline_counts
        if counts is not None and counts.approved != count:
            self.set_pipeline_counts(replace(counts, approved=count))

    def set_lookup_ready(self, ready: bool) -> None:
        self._lookup_ready = ready
        if self._pipeline_counts is not None:
            self._update_step(self.running_views())

    def set_processing_detail(self, detail: str) -> None:
        if self._processing_detail != detail:
            self._processing_detail = detail
            self._update_step(self.running_views())

    def _update_step(self, views: tuple[JobView, ...]) -> None:
        if self._pipeline_counts is None:
            return
        step = next_step_for(self._pipeline_counts)
        if step.action == "process" and not self._lookup_ready:
            step = NextStep("setup_lookup", first.FIND(), first.PERMISSION(), first.CONFIGURE())
        for job in views:
            key = job.key.partition(":")[2]
            if job.state == "running" and key in {
                "scan",
                "fingerprint",
                "identification",
                "library_processing",
            }:
                after = (
                    first.AFTER_SCAN() if key in {"scan", "fingerprint"} else first.AFTER_LOOKUP()
                )
                if key == "library_processing" and self._processing_detail:
                    detail = f"{self._processing_detail} · {after}"
                else:
                    detail = " · ".join(filter(None, (count_line(job), job.detail, after)))
                step = NextStep("progress", job.name, detail, first.FOLLOW())
                break
        if step != self._next_step:
            self._next_step = step
            self._render_next_step()

    def reveal_progress(self) -> None:
        scroll = self._activity_viewport.parentWidget()
        if isinstance(scroll, QScrollArea):
            scroll.ensureWidgetVisible(self._running_panel)

    @property
    def approvals_next(self) -> bool:
        counts = self._pipeline_counts
        return bool(counts and counts.approved and not counts.awaiting_review)

    @property
    def next_step(self) -> NextStep:
        return self._next_step

    def _render_next_step(self) -> None:
        step = self._next_step
        self.next_step_title.setText(step.title)
        self.next_step_detail.setText(step.detail)
        self.next_step_button.setText(step.button)
        icon_key = next_step_icon(step)
        self.next_step_button.setProperty("actionIcon", icon_key)
        set_action_icon(self.next_step_button, icon_key)
        self.next_step_button.setAccessibleName(msg.HOME_STEP_NAME(button=step.button))
        self.next_step_button.setToolTip(step.detail)

    def _emit_next_step(self) -> None:
        self.next_step_requested.emit(self._next_step.action)

    # Recent changes ------------------------------------------------------------------------

    def _build_changes_panel(self) -> QFrame:
        panel = QFrame()
        self._changes_panel = panel
        panel.setObjectName("homeRecentChanges")
        panel.setAccessibleName(msg.HOME_RECENT())
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(6)
        header = QHBoxLayout()
        heading = QLabel(msg.HOME_RECENT())
        heading.setObjectName("homePanelHeading")
        header.addWidget(heading)
        header.addStretch(1)
        self.all_history_button = QPushButton(msg.HOME_ALL_ACTIVITY())
        self.all_history_button.setObjectName("homeAllHistoryButton")
        self.all_history_button.setProperty("kind", "quiet")
        set_action_icon(self.all_history_button, "history", size=16)
        self.all_history_button.setAccessibleName(msg.HOME_OPEN_ACTIVITY())
        self.all_history_button.setToolTip(msg.HOME_ACTIVITY_TIP())
        self.all_history_button.clicked.connect(self.history_requested)
        header.addWidget(self.all_history_button)
        layout.addLayout(header)
        self._changes_header = header
        # 0.8.59 (Recent activity B): the filter chips, Home's own (Activity keeps its filter).
        self._activity_chips = HomeActivityChips(panel)
        self._activity_chips.chip_changed.connect(self._on_activity_chip)
        self._activity_chips.hide()
        layout.addWidget(self._activity_chips)
        self._interrupted_row = HomeInterruptedRow(panel)
        self._interrupted_row.open_requested.connect(self.interrupted_requested)
        self._interrupted_row.hide()
        layout.addWidget(self._interrupted_row)
        # 0.8.61: the rows sit in their own box, which is hidden while new rows are shown so
        # the page is laid out once for all of them (``showing_together``).
        self._changes_box = QWidget(panel)
        self._changes_box.setObjectName("homeChangesRows")
        self._changes_layout = QVBoxLayout(self._changes_box)
        self._changes_layout.setContentsMargins(0, 0, 0, 0)
        self._changes_layout.setSpacing(0)
        layout.addWidget(self._changes_box)
        self._changes_empty_box = QWidget(panel)
        self._changes_empty_box.setObjectName("homeChangesEmptyBox")
        empty = QVBoxLayout(self._changes_empty_box)
        empty.setContentsMargins(8, 6, 8, 4)
        empty.setSpacing(4)
        self._changes_empty_mark = HomeGlyph(
            "history", name="homeChangesEmptyMark", side=36, share=0.5, parent=panel
        )
        empty.addWidget(self._changes_empty_mark, 0, Qt.AlignmentFlag.AlignHCenter)
        self.changes_empty = QLabel(msg.HOME_READING_ACTIVITY())
        self.changes_empty.setObjectName("homeChangesEmpty")
        self.changes_empty.setWordWrap(True)
        self.changes_empty.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        empty.addWidget(self.changes_empty)
        self._changes_empty_detail = QLabel(msg.HOME_EMPTY_DETAIL())
        self._changes_empty_detail.setObjectName("homeChangesEmptyDetail")
        self._changes_empty_detail.setWordWrap(True)
        self._changes_empty_detail.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        empty.addWidget(self._changes_empty_detail)
        layout.addWidget(self._changes_empty_box)
        self._change_rows: list[HomeActivityRow] = []
        self._day_labels: list[QLabel] = []
        # 0.8.61: rows built to measure that did not fit, kept (hidden) for the next fit, and
        # what the last fit was drawn from (the same inputs draw nothing).
        self._spare_rows: dict[str, HomeActivityRow] = {}
        self._changes_key: tuple[object, ...] | None = None
        self.rows_built = 0
        self._activity_undo: UndoState | None = None
        self._activity_details: dict[str, ActivityDetail] = {}
        self._details_asked: set[str] = set()
        self._expanded: set[str] = set()
        self._converted: tuple[tuple[RecentChange, ...], tuple[ActivityEntry, ...]] = ((), ())
        return panel

    def set_overview(self, overview: HomeOverview) -> None:
        """A background read's facts: the status line and the recent changes."""

        self.set_library_status(overview)
        self.set_recent_activity(overview.changes, overview.activity)

    def clear_library_totals(self, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.setToolTip("")
        self.updated_label.clear()
        self.updated_label.setToolTip("")
        self._first_steps.hide()
        self._figures.clear_totals(message)
        if self._health_panel is not None:
            self._health_panel.quality.hide()

    def set_library_status(self, overview: HomeOverview) -> None:
        if self._recent_activity is not None:
            changes, activity = self._recent_activity
            overview = replace(overview, changes=changes, activity=activity)
        self._overview = overview
        if self._health_panel is not None:
            self._health_panel.quality.setVisible(bool(overview.status and overview.status.tracks))
        self._first_steps.setVisible(
            self._pipeline_counts is not None
            or (overview.status is not None and overview.status.tracks == 0)
        )
        if overview.intake_count != self._decision_queues.get("intake"):
            self._set_decision_queue("intake", overview.intake_count)
        self.updated_label.setText(msg.HOME_UPDATED(when=freshness(overview.read_at).lower()))
        self.updated_label.setToolTip(format_when(overview.read_at))
        self._show_status_counts(overview)

    def _show_status_counts(self, overview: HomeOverview) -> None:
        counts = self._pipeline_counts
        tracks = counts.indexed if counts and counts.fingerprint_ready is not None else None
        current = overview.status
        if tracks is not None and (current is None or current.tracks != tracks):
            # Album, artist and byte totals belong to a different read. Only
            # publish those when they describe the same number of tracks.
            self._figures.set_tracks(tracks, overview.intake_count)
            self.status_label.setText(
                msg.HOME_TRACK_COUNT(n=tracks) if tracks else msg.HOME_NO_TRACKS()
            )
            self.status_label.setToolTip("")
            return
        if current is not None:
            self._figures.set_tracks(current.tracks, overview.intake_count)
        status = status_line(current)
        if overview.intake_count:
            status += " · " + msg.HOME_INBOX(count=overview.intake_count)
        if overview.status is not None and overview.status.size_bytes:
            status += " · " + msg.HOME_DISK(amount=format_bytes(overview.status.size_bytes))
        self.status_label.setText(status)
        self.status_label.setToolTip("")

    def set_recent_activity(
        self, changes: tuple[RecentChange, ...], entries: tuple[ActivityEntry, ...] | None
    ) -> None:
        self._activity_read_failed = False
        self._recent_activity = (changes, entries)
        if self._overview is not None:
            self._overview = replace(self._overview, changes=changes, activity=entries)
        keys = {entry.key for entry in self.activity_entries()}
        self._activity_details = {
            key: detail for key, detail in self._activity_details.items() if key in keys
        }
        self._details_asked &= keys
        self._render_changes()

    def set_activity_read_failed(self) -> None:
        self._activity_read_failed = True
        self._render_changes()

    @property
    def overview(self) -> HomeOverview | None:
        return self._overview

    def change_rows(self) -> tuple[HomeActivityRow, ...]:
        return tuple(self._change_rows)

    def activity_entries(self) -> tuple[ActivityEntry, ...]:
        """Recent activity's rows as read (0.8.59: Activity's rows; a read without them lists
        its recent changes as rows)."""

        if self._recent_activity is None:
            return ()
        changes, entries = self._recent_activity
        if entries is not None:
            return entries[:CHANGE_ROWS_READ]
        changes = changes[:CHANGE_ROWS_READ]
        if self._converted[0] != changes:
            self._converted = (changes, tuple(entry_for_change(change) for change in changes))
        return self._converted[1]

    def set_activity_undo_state(self, state: UndoState | None) -> None:
        """0.8.59: which rows Activity's Undo can reverse now (Undo… shows on those rows)."""

        self._activity_undo = state
        for row in self._change_rows:
            self._apply_row_undo(row)

    def _apply_row_undo(self, row: HomeActivityRow) -> None:
        state = self._activity_undo
        if state is None:
            row.apply_undo(False, False, "")
            return
        row.apply_undo(state.can_undo(row.entry), state.enabled, state.blocked_reason)

    def set_activity_detail(self, key: str, detail: ActivityDetail) -> None:
        """A row's changes, read off the GUI thread when it was opened."""

        self._activity_details[key] = detail
        for row in self._change_rows:
            if row.entry.key == key:
                row.set_detail(detail)
        self._activity_fit.start()

    def activity_detail_failed(self, key: str) -> None:
        self._details_asked.discard(key)
        for row in self._change_rows:
            if row.entry.key == key:
                row.detail_failed()

    def set_interrupted(self, summary: InterruptedSummary | None) -> None:
        """0.8.59: changes the app stopped in the middle of, first in Recent activity."""

        self._interrupted_row.setVisible(summary is not None)
        if summary is not None:
            self._interrupted_row.show_summary(summary.sentence, summary.detail)
        self._activity_fit.start()

    def set_activity_chip(self, key: str) -> None:
        self._activity_chips.set_current(key)
        self._on_activity_chip(key)

    @property
    def activity_chip(self) -> str:
        return self._activity_chips.current()

    def _on_activity_chip(self, key: str) -> None:
        del key
        self._render_changes()

    def _on_row_toggled(self, row: HomeActivityRow, expanded: bool) -> None:
        key = row.entry.key
        if expanded:
            self._expanded.add(key)
            if (
                needs_detail(row.entry)
                and key not in self._activity_details
                and key not in self._details_asked
            ):
                self._details_asked.add(key)
                self.activity_detail_requested.emit(row.entry)
        else:
            self._expanded.discard(key)
        self._activity_fit.start()

    def _activity_height(self) -> int:
        if not self.isVisible():
            return 0
        available = self._activity_viewport.height()
        column = self._changes_panel.parentWidget()
        grid = self._dashboard
        column_index = -1 if column is None else grid.indexOf(column)
        if column is None or column_index < 0:
            return available
        stack = column.layout()
        if stack is None or stack.indexOf(self._changes_panel) < 0:
            return available

        row = cast(tuple[int, int, int, int], grid.getItemPosition(column_index))[0]
        companions = [
            measured(entry)
            for index, entry in layout_entries(grid)
            if index != column_index
            and cast(tuple[int, int, int, int], grid.getItemPosition(index))[0] == row
        ]
        if not companions:
            return available
        used = stack.contentsMargins().top() + stack.contentsMargins().bottom()
        for _index, entry in layout_entries(stack):
            if entry is self._changes_panel:
                continue
            item = measured(entry)
            if not item.isEmpty():
                used += self._home_item_height(item) + stack.spacing()
        return min(available, max(self._home_item_height(item) for item in companions) - used)

    @staticmethod
    def _home_item_height(item: QLayoutItem) -> int:
        width = item.geometry().width()
        height = item.heightForWidth(width) if width > 0 else -1
        return max(item.minimumSize().height(), item.sizeHint().height() if height < 0 else height)

    @staticmethod
    def _widget_height(widget: QWidget, width: int) -> int:
        widget.ensurePolished()
        height = widget.heightForWidth(width) if widget.hasHeightForWidth() else -1
        return height if height >= 0 else widget.sizeHint().height()

    def _render_changes(self) -> None:
        entries = self.activity_entries()
        reading = self._recent_activity is None and not self._activity_read_failed
        self._activity_chips.set_counts(chip_counts(entries))
        self._activity_chips.setVisible(bool(entries))
        chip = self._activity_chips.current()
        shown = [entry for entry in entries if in_chip(entry, chip)]
        self._changes_empty_box.setVisible(not shown)
        self._changes_empty_mark.setVisible(not reading and not entries)
        self._changes_empty_detail.setVisible(not reading)
        if self.changes_empty.property("reading") != reading:
            self.changes_empty.setProperty("reading", reading)
            style = self.changes_empty.style()
            style.unpolish(self.changes_empty)
            style.polish(self.changes_empty)
        if reading:
            self.changes_empty.setText(msg.HOME_READING_ACTIVITY())
        elif self._activity_read_failed:
            self.changes_empty.setText(msg.HOME_ACTIVITY_ERROR())
            self._changes_empty_detail.setText(msg.HOME_RETRY())
        elif not entries:
            self.changes_empty.setText(msg.HOME_NO_CHANGES())
            self._changes_empty_detail.setText(msg.HOME_EMPTY_DETAIL())
        else:
            self.changes_empty.setText(_CHIP_WORDS.get(chip, msg.HOME_NO_RECENT)())
            self._changes_empty_detail.setText(msg.HOME_ACTIVITY_DETAIL())
        panel = self._changes_panel
        layout = cast(QVBoxLayout, panel.layout())
        margins = layout.contentsMargins()
        width = max(0, panel.contentsRect().width() - margins.left() - margins.right())
        available = self._activity_height()
        available -= margins.top() + margins.bottom() + layout.spacing()
        available -= self._changes_header.sizeHint().height()
        for extra in (self._activity_chips, self._interrupted_row):
            if not extra.isHidden():
                available -= self._widget_height(extra, width) + layout.spacing()
        # 0.8.61: a fit asked again with the same rows, room and openings draws nothing (each
        # follow of the window, a resize and every card's change asked for one).
        key = (
            tuple(shown),
            width,
            available,
            frozenset(self._expanded),
            frozenset(self._activity_details),
            panel.fontMetrics().height(),
            datetime.now().date(),
        )
        if key == self._changes_key:
            return
        self._changes_key = key
        steps = self._activity_row_steps(entries, shown, width, available)
        if self._defer_cards and self.isVisible():
            self._activity_frames.replace(steps)
        else:
            self._activity_frames.clear()
            for _ in steps:
                pass

    def _activity_row_steps(
        self,
        entries: tuple[ActivityEntry, ...],
        shown: list[ActivityEntry],
        width: int,
        available: int,
    ) -> Generator[None, None, None]:
        now = datetime.now(UTC)
        entries_by_key = {entry.key: entry for entry in entries}
        for stale_key in [
            key for key, row in self._spare_rows.items() if row.entry != entries_by_key.get(key)
        ]:
            spare = self._spare_rows.pop(stale_key)
            spare.deleteLater()
        previous = {row.entry.key: row for row in self._change_rows}
        previous_days = {label.text(): label for label in self._day_labels}
        plan: list[QWidget] = []
        keys: list[tuple[str, str]] = []
        rows: list[HomeActivityRow] = []
        days: list[QLabel] = []
        provisional_labels: list[QLabel] = []
        try:
            last_day = ""
            for index, entry in enumerate(shown):
                day = day_label(entry.at, now).upper()
                new_day = day != last_day
                heading: QLabel | None = None
                height = 0
                if new_day:
                    heading = previous_days.pop(day, None)
                    if heading is None:
                        heading = self._day_label(day)
                        provisional_labels.append(heading)
                    height += self._widget_height(heading, width)
                visible = previous.get(entry.key)
                existing = (
                    visible
                    if visible is not None and visible.entry == entry
                    else self._spare_rows.get(entry.key)
                )
                row = existing
                if row is None:
                    row = self._activity_row(entry, first=new_day)
                    row.hide()
                    self._spare_rows[entry.key] = row
                    yield
                row.set_first(new_day)
                height += self._widget_height(row, width)
                if existing is None:
                    yield
                # A row you opened stays (the rows after it make room).
                if (
                    index >= _MIN_CHANGE_ROWS
                    and height > available
                    and entry.key not in self._expanded
                ):
                    if row not in self._change_rows:
                        # Kept for the next fit instead of built again (0.8.61).
                        row.hide()
                        self._spare_rows[entry.key] = row
                    break
                available -= height
                if heading is not None:
                    last_day = day
                    plan.append(heading)
                    keys.append(("day", day))
                    days.append(heading)
                plan.append(row)
                keys.append(("row", entry.key))
                rows.append(row)
                if row is visible:
                    previous.pop(entry.key, None)

            if keys == self._row_keys and rows == self._change_rows:
                return
            for widget in (*self._change_rows, *self._day_labels):
                self._changes_layout.removeWidget(widget)
            # New rows are shown together: the page is laid out once, not once per row (0.8.61).
            with showing_together(self._changes_box, enabled=any(w.isHidden() for w in plan)):
                for placed in plan:
                    self._changes_layout.addWidget(placed)
                    if placed.isHidden():
                        placed.show()
            for stale in (
                *previous.values(),
                *(label for label in self._day_labels if label not in days),
            ):
                stale.hide()
                if isinstance(stale, HomeActivityRow) and stale.entry == entries_by_key.get(
                    stale.entry.key
                ):
                    self._spare_rows[stale.entry.key] = stale
                else:
                    stale.deleteLater()
            for row in rows:
                self._spare_rows.pop(row.entry.key, None)
            self._change_rows = rows
            self._day_labels = days
            self._row_keys = keys
        finally:
            for label in provisional_labels:
                if label not in self._day_labels:
                    with suppress(RuntimeError):
                        label.deleteLater()

    def _day_label(self, text: str) -> QLabel:
        label = QLabel(text, self._changes_box)
        label.setObjectName("homeActivityDay")
        label.setAccessibleName(text.capitalize())
        return label

    def _activity_row(self, entry: ActivityEntry, *, first: bool) -> HomeActivityRow:
        state = self._activity_undo
        row = HomeActivityRow(
            entry,
            first=first,
            can_undo=state is not None and state.can_undo(entry),
            undo_enabled=state is not None and state.enabled,
            undo_reason="" if state is None else state.blocked_reason,
            on_undo=self.activity_undo_requested.emit,
            # 0.8.9: View opens Activity at this change's row (its tracks and journal).
            on_view=lambda shown: self.change_requested.emit(shown.journal, shown.operation_ids[0]),
            parent=self._changes_box,
        )
        self.rows_built += 1
        row.retry_requested.connect(self.file_retry_requested.emit)
        detail = self._activity_details.get(entry.key)
        if detail is not None:
            row.set_detail(detail)
        row.toggled.connect(
            lambda _key, expanded, toggled=row: self._on_row_toggled(toggled, expanded)
        )
        if entry.key in self._expanded:
            row.set_expanded(True)
        return row

    # Running and next (0.8.59: ui/home_running.py) -------------------

    def _build_jobs_panel(self) -> QFrame:
        panel = RunningPanel()
        panel.control_requested.connect(self._run_control)
        panel.destination_requested.connect(self.destination_requested)
        panel.next_step_requested.connect(self._emit_next_step)
        self._running_panel = panel
        # The quiet "Nothing is running" box (tests and the tour look for it by this name).
        self.jobs_empty = panel.calm
        self._jobs: tuple[RunningJob, ...] = ()
        self._local_jobs: dict[str, WindowJob[Any]] = {}
        self._local_operations: dict[str, str] = {}
        self._owned_runs: frozenset[str] = frozenset()
        self._current_items: dict[str, str] = {}
        return panel

    @property
    def running_panel(self) -> RunningPanel:
        return self._running_panel

    @property
    def running_jobs(self) -> tuple[RunningJob, ...]:
        return self._jobs

    def set_running_jobs(self, jobs: Sequence[RunningJob]) -> None:
        """The window's running jobs that have no controls of their own."""

        self._jobs = tuple(jobs)
        self._render_running()

    def set_local_job_controls(
        self,
        jobs: Sequence[WindowJob[Any]],
        *,
        operations: dict[str, str] | None = None,
        owned_runs: frozenset[str] = frozenset(),
    ) -> None:
        """The window's jobs with Pause, Stop and Continue that run, or wait to continue.

        ``operations`` names the run a job follows (its icon, unit and whether it writes);
        ``owned_runs`` are the runs these jobs show, so the run list leaves them out."""

        self._local_jobs = {job.key: job for job in jobs if job.active() or job.can_continue()}
        self._local_operations = dict(operations or {})
        self._owned_runs = owned_runs
        self._render_running()

    def set_runtime(self, facts: HomeRuntime, current_items: dict[str, str] | None = None) -> None:
        """The runtime read: the server's runs, paused and interrupted runs, the schedule and
        Done today; ``current_items`` what each running run works on (this computer only)."""

        if current_items is not None:
            self._current_items = current_items
        previous = self._home_runtime
        self._home_runtime = facts
        notice = library_location_notice() or facts.library_location_notice
        self._location.setText(notice)
        self._location.setVisible(bool(notice))
        if previous is None or (previous.scheduled, previous.done_today, previous.writer) != (
            facts.scheduled,
            facts.done_today,
            facts.writer,
        ):
            self._running_panel.set_runtime(facts)
        else:
            self._running_panel.refresh_runtime(facts)
        self._render_running()

    def show_run_error(self, run_id: str, text: str) -> None:
        self._running_panel.show_error(f"run:{run_id}", text)

    def run_card(self, run_id: str) -> RunCard | None:
        runtime = self._home_runtime
        if runtime is None:
            return None
        return next((card for card in runtime.runs if card.run_id == run_id), None)

    def running_views(self) -> tuple[JobView, ...]:
        """What Running and next lists: the window's jobs, then the runs (see ``home_running``)."""

        views: list[JobView] = []
        for key, job in self._local_jobs.items():
            view = local_view(job, operation=self._local_operations.get(key, ""))
            if key.startswith("continued_"):
                view = replace(view, continue_opens=False, continue_tip=msg.HOME_CONTINUE_TIP())
            views.append(view)
        views.extend(
            other_view(job.key, job.label, job.detail, job.done, job.total) for job in self._jobs
        )
        runtime = self._home_runtime
        if runtime is not None:
            server_up = runtime.writer == API_SERVER
            runs = [
                server_view(
                    card, current=self._current_items.get(card.run_id, ""), server_up=server_up
                )
                for card in runtime.runs
                if card.run_id not in self._owned_runs
            ]
            # Dismiss hides a paused run from Home only; once it runs again it shows.
            runs = [
                view
                for view in runs
                if not (view.can_dismiss and view.run_id in self._dismissed_runs)
            ]
            # A queued run says which running server job it waits for.
            first = next((view for view in runs if view.state == "running"), None)
            after = "" if first is None else first.name[:1].lower() + first.name[1:]
            views.extend(
                replace(view, after=after) if view.state == "queued" else view for view in runs
            )
        order = {"running": 0, "pausing": 0, "stopping": 0, "cancelling": 0}
        return tuple(sorted(views, key=lambda view: order.get(view.state, 1)))

    def _render_running(self) -> None:
        views = self.running_views()
        self._running_panel.set_jobs(views)
        self._update_step(views)

    def _run_control(self, key: str, action: str) -> None:
        kind, _, name = key.partition(":")
        if kind == "job":
            job = self._local_jobs.get(name)
            if job is None:
                return
            if action in {"pause", "stop"}:
                job.pause()
            elif action == "cancel" and job.can_cancel():
                # 0.8.61: Cancel asks first, then discards the job's progress (0.8.64: only
                # what the question was about).
                from beatneat.ui.job_choices import cancel_after_asking

                cancel_after_asking(self.window(), job)
            elif action == "continue" and job.can_continue():
                if name.startswith("continued_"):
                    job.continue_()
                else:
                    self.local_job_requested.emit(job)
            self._render_running()
        elif kind == "run":
            card = self.run_card(name)
            if action == "dismiss":
                self.dismiss_run(name)
            elif action == "open" or card is None:
                self.destination_requested.emit("server_runs")
            elif action == "cancel":
                # 0.8.61: Cancel asks first (the run's name and counts, and whether it writes).
                from beatneat.ui.job_choices import confirm_cancel

                if confirm_cancel(
                    self.window(),
                    run_label(card.name or "The job"),
                    done=card.done or 0,
                    total=card.total,
                    unit=card.unit or "items",
                    writes_files=card.writes,
                    paused=card.status in {"paused", "interrupted", "queued"},
                ):
                    self._running_panel.show_error(key, "")
                    self.run_control_requested.emit(card, action)
            else:
                self._running_panel.show_error(key, "")
                self.run_control_requested.emit(card, "pause" if action == "stop" else action)

    # Library health (0.8.6) ----------------------------------------------------------------

    @staticmethod
    def _quality_loading() -> QFrame:
        panel = QFrame()
        panel.setObjectName("homeHealthPanel")
        panel.setAccessibleName(msg.HOME_QUALITY())
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 16, 20, 16)
        title = QLabel(msg.HOME_QUALITY())
        title.setObjectName("homePanelHeading")
        layout.addWidget(title)
        note = QLabel(msg.HOME_READING_QUALITY())
        note.setObjectName("homeHealthNote")
        layout.addWidget(note)
        return panel

    @property
    def health_panel(self) -> HomeHealthPanel:
        if self._health_panel is None:
            panel = HomeHealthPanel(show_meters=False)
            self._install_health_panel(panel)
            self._arrange_sections(columns=self._column_count)
            return panel
        return self._health_panel

    def _install_health_panel(self, panel: HomeHealthPanel) -> None:
        if self._health_panel is not None:
            panel.deleteLater()
            return
        loading = self._section_widgets["quality"]
        self._dashboard.removeWidget(loading)
        loading.hide()
        loading.setObjectName("")
        loading.deleteLater()
        panel.set_compact_header(self.width() < 570)
        self._section_widgets["quality"] = self._health_panel = panel
        if (counts := self._pipeline_counts) is not None:
            panel.set_pipeline(counts.indexed, counts.fingerprint_ready, counts.identified)
        if self._overview is not None:
            status = self._overview.status
            panel.quality.setVisible(bool(status and status.tracks))
        panel.analytics_requested.connect(self.analytics_requested)
        panel.checkup_requested.connect(lambda: self.destination_requested.emit("checkup"))
        panel.drill_requested.connect(self.drill_requested)
        panel.albums_requested.connect(self.albums_requested)
        panel.shorten_requested.connect(self.shorten_requested)
        panel.retry_fingerprints_requested.connect(self.retry_fingerprints_requested)
        panel.unreadable_requested.connect(self.unreadable_requested)
        panel.decode_verify_requested.connect(self.decode_verify_requested)
        panel.split_albums_requested.connect(self.split_albums_requested)
        panel.recovery_settings_requested.connect(self.recovery_settings_requested)
        panel.quality.set_details_open(self._quality_details_open)
        panel.quality.details_toggled.connect(lambda _open: self._activity_fit.start())
        panel.quality.details_toggled.connect(self._quality_toggled)

    @property
    def dismissed_runs(self) -> frozenset[str]:
        return self._dismissed_runs

    def set_dismissed_runs(self, run_ids: frozenset[str]) -> None:
        """The paused runs remembered as dismissed (0.8.59): hidden from Running and next."""

        if run_ids != self._dismissed_runs:
            self._dismissed_runs = run_ids
            self._render_running()

    def dismiss_run(self, run_id: str) -> None:
        """Hide a paused run that can't be stopped from Home (Dismiss); nothing is sent to the
        run."""

        if run_id in self._dismissed_runs:
            return
        self._dismissed_runs = self._dismissed_runs | {run_id}
        self._render_running()
        self.run_dismissed.emit(run_id)

    def set_quality_details_open(self, open_: bool) -> None:
        """Library quality's remembered Show N (0.8.59): applied now, or when the card is
        built."""

        self._quality_details_open = open_
        if self._health_panel is not None:
            self._health_panel.quality.set_details_open(open_)

    def _quality_toggled(self, open_: bool) -> None:
        self._quality_details_open = open_
        self.quality_details_toggled.emit(open_)

    def set_splits_line(self, text: str | None, *, checked: bool = False) -> None:
        """Library health's split albums line (0.8.x, part Y9); ``None`` hides it (``checked``:
        under All good instead, 0.8.59)."""

        self.health_panel.set_splits_line(text, checked=checked)

    def set_fingerprint_lines(self, retry: str | None, unreadable: str | None) -> None:
        """Library health's fingerprint lines (0.8.x, part Y); ``None`` hides a line."""

        self.health_panel.set_fingerprint_lines(retry, unreadable)

    def set_fingerprint_facts(self, facts: HealthFingerprints | None) -> None:
        """Library health's fingerprint lines from the read's facts (0.8.59)."""

        self.health_panel.set_fingerprint_facts(facts)

    def set_decode_line(
        self,
        text: str | None,
        *,
        checked: bool = False,
        glitches: int = 0,
        verified: int = 0,
        in_scope: int = 0,
    ) -> None:
        """Library health's full-decode line (0.8.37, part RP); ``None`` hides it (``checked``:
        under All good instead, 0.8.59; ``glitches``: the files that play with glitches, and
        ``verified`` of ``in_scope`` files, said under All good, 0.8.64)."""

        self.health_panel.set_decode_line(
            text, checked=checked, glitches=glitches, verified=verified, in_scope=in_scope
        )

    def set_recovery_line(self, text: str | None) -> None:
        """Library health's recovery folder line (0.8.37, part LE); ``None`` hides it."""

        if self._health_panel is not None:
            self._health_panel.set_recovery_line(text)

    def set_quality_reading(self, text: str) -> None:
        self._when_quality_ready("progress", lambda: self.health_panel.set_quality_reading(text))

    def set_paths_line(self, text: str | None, *, checked: bool = False) -> None:
        """Library health's paths line ("2 files have paths too long to write · Shorten
        names"); ``None`` hides it (``checked``: under All good instead, 0.8.59)."""

        self.health_panel.set_paths_line(text, checked=checked)

    def set_albums_line(self, text: str, *, counts: tuple[int, int, int] | None = None) -> None:
        """Library health's albums line ("794 albums have no cover · Open Albums")."""

        self._when_quality_ready(
            "albums", lambda: self.health_panel.set_albums_line(text, counts=counts)
        )

    def set_health(self, health: HomeHealth | None, now: datetime | None = None) -> None:
        """A background read's library health (``application.library_analytics``)."""

        taken = (
            ""
            if health is None or health.snapshot_at is None
            else format_when(health.snapshot_at, now)
        )

        def render() -> None:
            steps = self._trend_steps(health, taken)
            if self._defer_cards and self.isVisible():
                self._trend_frames.replace(steps)
            else:
                self._trend_frames.clear()
                for _ in steps:
                    pass

        self._when_quality_ready("trends", render)

    def _trend_steps(self, health: HomeHealth | None, taken: str) -> Generator[None, None, None]:
        self.health_panel.set_health(health, taken=taken)
        yield
        self._figures.set_health(health)
        # 0.8.59: Your decisions' Written stage counts the trend period's changes.
        if health is not None:
            count = health.recent_changes
            if count is None:
                count = health.weekly_changes[-1][1] if health.weekly_changes else 0
            self._written = (count, health.trend_days)
            if (decisions := self.decisions_panel) is not None:
                decisions.set_written(*self._written)
        self._activity_fit.start()


__all__ = [
    "CHANGE_ROWS_READ",
    "HomeWorkspace",
    "NextStep",
    "RunningJob",
    "change_detail",
    "change_title",
    "format_when",
    "next_step_for",
    "next_step_icon",
    "plural",
    "status_line",
]
