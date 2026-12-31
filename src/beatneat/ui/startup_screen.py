"""Native startup checklist. Work reports through queued signals to the GUI thread.

0.8.64: the window appears before the program loads (``ui/startup_launch.py`` shows it), so this
module imports only PySide6, the theme tokens and the start-up progress types; a test fails when
it imports more (``tests/unit/test_v0864_startup_light_imports.py``). It shows every start-up
task with its status and time, an overall bar with the time left (from the last start's
timings), and Cancel: at once where nothing would be lost, "Stop after this step" where a step
cannot stop safely part-way (a restore, a compaction, a database upgrade). Esc and closing the
window mean Cancel.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QPaintEvent,
    QScreen,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat import APP_NAME
from beatneat.application.job_progress import QUIET_SECONDS
from beatneat.application.startup_admission import StartupAdmission, StartupRestartRequired
from beatneat.application.startup_progress import (
    NOT_NEEDED_DETAIL,
    UNINTERRUPTIBLE_STEPS,
    StartupCancelled,
    StartupEvent,
    StartupSpan,
    StartupStep,
    observe_startup,
    skipped_status,
    startup_step,
)
from beatneat.application.startup_timings import StartupTimings
from beatneat.ui.brand import Wordmark
from beatneat.ui.messages_tools_shared import WORK_QUIET
from beatneat.ui.theme import (
    DISPLAY_FAMILIES,
    SPACE,
    TEXT_FAMILIES,
    TEXT_SIZE_FACTORS,
    THEME_CHOICES,
    THEME_TOKENS,
    TYPE_SCALE,
    resolve_theme,
    text_size_factor,
)
from beatneat.ui.widget_paint import widget_painter

SLOW_START_MS = 500
# The time bar stays short of full while a step still runs (one running over its usual time).
_UNFINISHED_CAP = 0.99
# A step forecast "Not needed" that starts after all keeps "Not needed" while it only checks
# (a few milliseconds); still running after this long, it shows as running (seconds).
_NO_OP_GRACE_SECONDS = 0.5
# The screens the window has measured, kept: a screen's Python wrapper let go after each look
# made a later window's construction crash at times (seen in the offscreen test suite).
_SCREENS: set[QScreen] = set()
_CLOCK_MS = 250
_OPAQUE_STEPS = frozenset({StartupStep.RESTORE, StartupStep.COMPACTION, StartupStep.INTEGRITY})
_UPDATE_WAIT = "Waiting for the update to finish"
STARTUP_SCREEN_CHOICES = ("always", "slow", "never")
# Steps counted in parts read "3 of 6"; database revisions read as a percent, as before.
# The widest texts a row's status and time take (the window is made wide enough for them).
_WIDEST_STATUSES = ("Working · 12 of 13 · about 10 s left", "Working · 99% · about 1 min 30 s left")
_WIDEST_ELAPSED = "1 min 30 s"
_WIDEST_COUNT = "14 of 14 steps · about 59 s left"
_MINIMUM_WIDTH = 560
# The overall bar keeps at least this width beside its count on a narrow screen.
_BAR_MINIMUM = 96
_COUNTED_IN_PARTS = frozenset(
    {StartupStep.PROGRAM, StartupStep.RECOVERY, StartupStep.WINDOW, StartupStep.FIRST_DATA}
)
# The steps whose finished work stays after Cancel (the Cancel message says so).
_CHANGING_STEPS = (
    StartupStep.RESTORE,
    StartupStep.COMPACTION,
    StartupStep.MIGRATIONS,
    StartupStep.RECOVERY,
)


def _time_text(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest:02d} s"


def _shown_theme(theme: str) -> str:
    """The token theme ``theme`` shows now: ``ui/appearance.effective_theme``'s rule, without
    loading that module (Follow Windows reads Windows' light or dark setting)."""

    windows_dark: bool | None = None
    if QGuiApplication.instance() is not None:
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            windows_dark = True
        elif scheme == Qt.ColorScheme.Light:
            windows_dark = False
    return resolve_theme(theme, windows_dark=windows_dark)


@dataclass(frozen=True, slots=True)
class StartupView:
    mode: str
    theme: str
    font_size: str
    timings: StartupTimings | None
    # 0.8.64: the steps this start will skip, known before they run (application/startup_forecast).
    not_needed: frozenset[StartupStep] = frozenset()
    # 0.8.64: the choices were read from the saved settings (once the database is open). Before
    # that they come from the copy beside the database (T1015c: ``confirmed`` False), which
    # decides until the saved settings arrive and never replaces them.
    confirmed: bool = True
    # 0.8.64 (T1015d): the choices were read (the saved settings or the copy), not defaults
    # standing in for a copy that was not there or could not be read. Such defaults never
    # replace choices that were read: a later read that fails keeps what the first one found.
    choices_known: bool = True


def startup_view_from(
    saved: Mapping[str, object] | None,
    timings: StartupTimings | None,
    *,
    not_needed: frozenset[StartupStep] = frozenset(),
    confirmed: bool = True,
    choices_known: bool = True,
) -> StartupView:
    """The start-up window's choices from the saved settings document; a missing or invalid
    value falls back to its default (only when slow, Follow Windows, Medium text).
    ``confirmed`` is False for choices that are not the saved settings (the copy beside the
    database, read before it opens)."""

    saved = saved or {}
    mode = saved.get("startup_screen")
    theme = saved.get("theme")
    font_size = saved.get("font_size")
    return StartupView(
        mode if isinstance(mode, str) and mode in STARTUP_SCREEN_CHOICES else "slow",
        theme if isinstance(theme, str) and theme in THEME_CHOICES else "system",
        font_size if isinstance(font_size, str) and font_size in TEXT_SIZE_FACTORS else "medium",
        timings,
        not_needed,
        confirmed,
        choices_known,
    )


class StatusLabel(QLabel):
    """A start-up row's status (0.8.65): its text is the whole status, whatever the font.

    When the row is narrower than the status (a narrow screen, a large font), only its painting
    is shortened with "…"; the window says it in full as its tooltip. Before, the text itself
    was shortened, so what a row said depended on the font's metrics: on one laptop's fonts the
    window row read "Working · 1 of …" and the count was gone."""

    def shown_text(self) -> str:
        """The text painted: the whole status, or as much as fits followed by "…"."""

        width = self.contentsRect().width()
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, width)

    def paintEvent(self, event: QPaintEvent) -> None:
        shown = self.shown_text()
        if shown == self.text():
            super().paintEvent(event)
            return
        with widget_painter(self) as painter:
            self.drawFrame(painter)
            self.style().drawItemText(
                painter,
                self.contentsRect(),
                int(self.alignment()),
                self.palette(),
                self.isEnabled(),
                shown,
                self.foregroundRole(),
            )


@dataclass(frozen=True, slots=True)
class StartupRow:
    status: QLabel
    elapsed: QLabel


class StartupDialog(QDialog):
    cancel_update_wait = Signal()
    # 0.8.64: Cancel, Esc or closing the window while the start runs.
    cancel_requested = Signal()
    # "Stop after this step" (a step that cannot stop safely part-way).
    stop_after_step_chosen = Signal()

    def __init__(self, icon: QIcon, view: StartupView, *, started_at: float | None = None) -> None:
        super().__init__()
        self.setObjectName("startupDialog")
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icon)
        self.setAccessibleName("BeatNeat startup")
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._running = True
        self._waiting_for_update = False
        self._asking_to_stop = False
        self._stopping = False
        self._log_path: Path | None = None
        self._latest: dict[StartupStep, tuple[StartupEvent, float]] = {}
        # 0.8.64: a step shown "Not needed" that has just started (its check of whether it is
        # needed): shown as running only if it is still running after a moment.
        self._held: dict[StartupStep, tuple[StartupEvent, float]] = {}
        # The full status texts (a narrow screen shows them shortened, with "…").
        self._status_texts: dict[StartupStep, str] = {}
        self._status_cap: int | None = None
        self._count_cap: int | None = None
        self._view = view
        self._started_at = time.monotonic() if started_at is None else started_at
        timings = view.timings
        self._usual: dict[StartupStep, float] = {}
        if timings is not None:
            for step in StartupStep:
                usual = timings.usual_seconds(step)
                if usual is not None:
                    self._usual[step] = usual
        self.rows: dict[StartupStep, StartupRow] = {}

        column = QVBoxLayout(self)
        self._column = column
        column.setContentsMargins(*(SPACE[5],) * 4)
        column.setSpacing(SPACE[4])
        heading = QHBoxLayout()
        heading.setSpacing(SPACE[3])
        mark = QLabel()
        mark.setPixmap(icon.pixmap(36, 36))
        heading.addWidget(mark)
        title = Wordmark(height=26)
        title.setObjectName("startupTitle")
        heading.addWidget(title, 1)
        column.addLayout(heading)
        self._heading = heading
        self.access_mode = QLabel()
        self.access_mode.setObjectName("startupAccessMode")
        self.access_mode.hide()
        column.addWidget(self.access_mode)

        self.overall = QProgressBar()
        self.overall.setAccessibleName("Startup steps checked")
        self.overall.setRange(0, len(StartupStep))
        self.overall.setValue(0)
        self.overall.setTextVisible(False)
        self.count_label = QLabel(f"0 of {len(StartupStep)} steps")
        # 0.8.64: the whole count is its accessible name (a narrow window shortens the text).
        self.count_label.setAccessibleName(self.count_label.text())
        self.progress_panel = QWidget()
        progress = QHBoxLayout(self.progress_panel)
        self._progress_row = progress
        progress.setContentsMargins(0, 0, 0, 0)
        progress.setSpacing(SPACE[3])
        progress.addWidget(self.overall, 1)
        progress.addWidget(self.count_label)
        column.addWidget(self.progress_panel)

        checklist_panel = QWidget()
        checklist_panel.setObjectName("startupChecklist")
        checklist = QGridLayout(checklist_panel)
        self._checklist_grid = checklist
        self._checklist_panel = checklist_panel
        self._cells: list[QLabel] = []
        self._names: dict[StartupStep, QLabel] = {}
        self._row_pitch = 0
        checklist.setContentsMargins(0, 0, SPACE[1], 0)
        checklist.setHorizontalSpacing(SPACE[5])
        checklist.setVerticalSpacing(SPACE[2])
        checklist.setColumnStretch(0, 1)
        for row, step in enumerate(StartupStep):
            name = QLabel(step.value)
            name.setAccessibleName(step.value)  # in full, however short the label shows it
            status = StatusLabel("Waiting")
            status.setAccessibleName(f"{step.value}, waiting")
            elapsed = QLabel()
            elapsed.setObjectName("startupElapsed")
            elapsed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            checklist.addWidget(name, row, 0)
            checklist.addWidget(status, row, 1)
            checklist.addWidget(elapsed, row, 2)
            self._cells.extend((name, status, elapsed))
            self._names[step] = name
            self.rows[step] = StartupRow(status, elapsed)
        self.checklist = QScrollArea()
        self.checklist.setAccessibleName("Startup checklist")
        self.checklist.setFrameShape(QFrame.Shape.NoFrame)
        self.checklist.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.checklist.setWidgetResizable(True)
        self.checklist.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.checklist.setWidget(checklist_panel)
        # A drag or a page step lands on a whole row (actionTriggered comes only from the person
        # scrolling, never while the window is being deleted).
        self.checklist.verticalScrollBar().actionTriggered.connect(self._snap_to_row)
        column.addWidget(self.checklist)
        self.message = QLabel()
        self.message.setObjectName("startupMessage")
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.hide()
        column.addWidget(self.message)
        self.wait_elapsed = QLabel()
        self.wait_elapsed.setObjectName("startupElapsed")
        self.wait_elapsed.hide()
        column.addWidget(self.wait_elapsed)

        self.buttons = QHBoxLayout()
        self.buttons.addStretch(1)
        self.view_log = QPushButton("View log")
        self.view_log.clicked.connect(self._open_log)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        self.retry = QPushButton("Retry")
        self.retry.setDefault(True)
        self.retry.clicked.connect(self.accept)
        # 0.8.64: Cancel while the start runs; the two answers when a step cannot stop part-way.
        self.keep_starting = QPushButton("Keep starting")
        self.keep_starting.clicked.connect(self.keep_going)
        self.stop_after_step = QPushButton("Stop after this step")
        self.stop_after_step.clicked.connect(self.stop_after_step_chosen.emit)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAccessibleName("Cancel the start")
        self.cancel_button.clicked.connect(self._ask_to_cancel)
        for button in (
            self.view_log,
            self.close_button,
            self.retry,
            self.keep_starting,
            self.stop_after_step,
            self.cancel_button,
        ):
            button.setMinimumHeight(24)
            button.hide()
            self.buttons.addWidget(button)
        self.cancel_button.show()
        column.addLayout(self.buttons)

        self.setMinimumWidth(_MINIMUM_WIDTH)
        self._appearance = ("", "")
        self.apply_appearance(view.theme, view.font_size)
        self._clock = QTimer(self)
        self._clock.setInterval(_CLOCK_MS)
        self._clock.timeout.connect(self._render)
        self._clock.start()

    def apply_appearance(self, theme: str, font_size: str) -> None:
        """Style the window for a saved theme and Text size (again when the saved settings,
        read after the window appeared, differ from its last choices)."""

        if self._appearance == (theme, font_size):
            return
        self._appearance = (theme, font_size)
        tokens = THEME_TOKENS[_shown_theme(theme)]
        factor = text_size_factor(font_size)
        display_families = ", ".join(f'"{family}"' for family in DISPLAY_FAMILIES)
        text_families = ", ".join(f'"{family}"' for family in TEXT_FAMILIES)
        self.setStyleSheet(
            f"""
            QDialog#startupDialog {{
                background: {tokens["surface"]};
                color: {tokens["text"]};
            }}
            QWidget#startupChecklist, QScrollArea {{ background: {tokens["surface"]}; }}
            QLabel, QPushButton {{
                color: {tokens["text"]};
                font-family: {text_families};
                font-size: {TYPE_SCALE["body"] * factor:g}pt;
            }}
            QLabel#startupTitle {{
                font-family: {display_families};
                font-size: {TYPE_SCALE["title"] * factor:g}pt;
                font-weight: 600;
            }}
            QLabel#startupElapsed, QLabel#startupMessage, QLabel#startupAccessMode {{
                color: {tokens["text2"]};
            }}
            QProgressBar {{
                background: {tokens["sunk"]};
                border: 1px solid {tokens["line_strong"]};
                border-radius: {tokens["key_radius"]};
                color: {tokens["text"]};
                min-height: 22px;
                text-align: center;
            }}
            QProgressBar::chunk {{ background: {tokens["accent"]}; }}
            QPushButton {{
                background: {tokens["raised"]};
                border: 2px solid {tokens["line_strong"]};
                border-radius: {tokens["control_radius"]};
                padding: 3px 12px;
                color: {tokens["text"]};
            }}
            QPushButton:hover {{ background: {tokens["raised2"]}; }}
            QPushButton:default {{ border-color: {tokens["accent"]}; }}
            QPushButton:disabled {{ color: {tokens["text2"]}; }}
            QPushButton:focus {{
                background: {tokens["accent_bg"]};
                border-color: {tokens["focus"]};
            }}
            """
        )
        self._fit_checklist()

    # ---- every step in view (0.8.64) ------------------------------------------------------
    # Room the window keeps besides the list: its title bar and frame (not known before it is
    # shown) and a gap to the screen's edge.
    _FRAME_RESERVE = 40
    _FRAME_SIDES = 16

    def _available_geometry(self) -> tuple[int, int] | None:
        # The window's own screen once it is shown; before, the primary screen (where it opens).
        screen: QScreen | None = (
            self.screen() if self.isVisible() else QGuiApplication.primaryScreen()
        )
        if screen is None:
            return None
        _SCREENS.add(screen)
        available = screen.availableGeometry()
        return available.width(), available.height()

    def _available_height(self) -> int:
        geometry = self._available_geometry()
        return 768 if geometry is None else geometry[1]

    def _available_width(self) -> int:
        geometry = self._available_geometry()
        return 1024 if geometry is None else geometry[0]

    def _checklist_width_room(self) -> int:
        """The width the window may take: the screen's available width less its frame."""

        frame = self._FRAME_SIDES
        if self.isVisible():
            frame = max(frame, self.frameGeometry().width() - self.width())
        return self._available_width() - frame - SPACE[3]

    def _checklist_room(self) -> int:
        """The height the list may take: the screen's available height less everything else
        the window shows (the access line and two lines of message are kept for)."""

        column = self._column
        margins = column.contentsMargins()
        line = self.message.fontMetrics().lineSpacing()
        message = 2 * line
        if self.message.isVisibleTo(self):
            window = min(self.maximumWidth(), max(self.width(), self.minimumWidth()))
            width = window - margins.left() - margins.right()
            message = max(message, self.message.heightForWidth(width))
        others = (
            self._heading_height()
            + self.progress_panel.sizeHint().height()
            + line  # the access line ("Opening with write access.")
            + message
            + self._buttons_height()
            + 5 * column.spacing()
        )
        frame = self._FRAME_RESERVE
        if self.isVisible():
            # Only a window on the screen has a frame: asked before, Qt may read a native
            # window that does not exist yet.
            frame = max(frame, self.frameGeometry().height() - self.height())
        return (
            self._available_height() - frame - SPACE[3] - margins.top() - margins.bottom() - others
        )

    def _heading_height(self) -> int:
        # The layout made here, never one returned by itemAt (whose wrapper could delete it).
        return self._heading.sizeHint().height()

    def _buttons_height(self) -> int:
        return max(self.buttons.sizeHint().height(), self.cancel_button.sizeHint().height())

    def use_timings(self, timings: StartupTimings | None) -> None:
        """The last start's timings, when they arrive after the window was made (0.8.64: the
        window is made from the copy of its choices at once; the timings follow from a thread)."""

        if timings is None or self._view.timings is not None:
            return
        self._view = replace(self._view, timings=timings)
        self._usual = {}
        for step in StartupStep:
            usual = timings.usual_seconds(step)
            if usual is not None:
                self._usual[step] = usual
        self._render()

    def _fit_checklist(self) -> None:
        """Show all the steps without scrolling: rows closer together when needed. Only a
        screen too short for them gets a list of whole rows that scrolls a row at a time."""

        self.ensurePolished()
        # The width first: a narrow window wraps its message onto more lines.
        self._fit_width(scroll_bar=0)
        rows = len(self.rows)
        row = max(cell.sizeHint().height() for cell in self._cells)
        bar = self.checklist.verticalScrollBar()
        room = 0
        # Rows closer together first; on a short screen, the window's parts closer too.
        for between_parts, row_spacings in ((SPACE[4], (SPACE[2], SPACE[1], 0)), (SPACE[2], (0,))):
            self._column.setSpacing(between_parts)
            room = self._checklist_room()
            for spacing in row_spacings:
                full = rows * row + (rows - 1) * spacing
                if full <= room:
                    self._checklist_grid.setVerticalSpacing(spacing)
                    self._row_pitch = 0
                    self.checklist.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                    self.checklist.setFixedHeight(full)
                    self._checklist_panel.setFixedHeight(full)
                    bar.setValue(0)
                    self._hold_height()
                    return
        spacing = SPACE[1]
        pitch = row + spacing
        visible = max(1, min(rows, (room + spacing) // pitch))
        self._checklist_grid.setVerticalSpacing(spacing)
        self._row_pitch = pitch
        self.checklist.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.checklist.setFixedHeight(visible * pitch - spacing)
        # Exactly the rows, so every scroll position is a whole number of rows.
        self._checklist_panel.setFixedHeight(rows * pitch - spacing)
        self._fit_width(scroll_bar=bar.sizeHint().width())
        bar.setSingleStep(pitch)
        self._show_row(next(reversed(self._latest), StartupStep.INSTALLATION))
        self._hold_height()

    def _hold_height(self) -> None:
        """Tall enough for all it shows, a message wrapped onto several lines included (Qt's
        minimum height for the window counts such a message as one line)."""

        column = self._column
        if not self.isVisible() or not column.hasHeightForWidth():
            return
        height = column.totalHeightForWidth(self.width())
        if self.height() < height:
            self.resize(self.width(), height)

    def _fit_width(self, *, scroll_bar: int) -> None:
        """Wide enough for the widest status, time and count, within the screen's width: on a
        narrow screen (a small one at 150 % or 200 %) the columns move closer and the longest
        texts are shortened with "…" (each says it in full as its tooltip)."""

        metrics = self.rows[StartupStep.INSTALLATION].status.fontMetrics()
        status_width = max(metrics.horizontalAdvance(text) for text in _WIDEST_STATUSES)
        elapsed_width = metrics.horizontalAdvance(_WIDEST_ELAPSED)
        names = max(metrics.horizontalAdvance(step.value) for step in StartupStep)
        count_width = self.count_label.fontMetrics().horizontalAdvance(_WIDEST_COUNT)
        grid = self._checklist_grid
        margins = grid.contentsMargins()
        outer = self._column.contentsMargins()
        sides = outer.left() + outer.right()
        fixed = margins.left() + margins.right() + SPACE[2] + scroll_bar  # SPACE[2]: rounding
        room = self._checklist_width_room()
        name_cap: int | None = None
        status_cap: int | None = None
        spacing = SPACE[5]
        for spacing in (SPACE[5], SPACE[3], SPACE[2]):
            if names + status_width + elapsed_width + 2 * spacing + fixed + sides <= room:
                break
        else:
            # Shorten the statuses first, down to a one-word status, then the step names.
            left = room - sides - fixed - 2 * spacing - elapsed_width
            shortest = metrics.horizontalAdvance("Not needed")
            status_cap = max(shortest, left - names)
            if status_cap == shortest:
                name_cap = max(metrics.horizontalAdvance("Check…"), left - shortest)
        grid.setHorizontalSpacing(spacing)
        for step, label in self._names.items():
            label.setText(self._shortened(label, step.value, name_cap))
            label.setToolTip(step.value if name_cap is not None else "")
            label.setMinimumWidth(0 if name_cap is None else name_cap)
        for cells in self.rows.values():
            cells.status.setMinimumWidth(status_width if status_cap is None else status_cap)
            cells.elapsed.setMinimumWidth(elapsed_width)
        # The count beside the bar keeps one width, so the bar does not change size as it counts.
        count_room = max(0, room - sides - _BAR_MINIMUM - self._progress_row.spacing())
        self._count_cap = None if count_width <= count_room else count_room
        self.count_label.setMinimumWidth(min(count_width, count_room))
        self._status_cap = status_cap
        for step, text in self._status_texts.items():
            self._show_status(step, text)
        used = (
            (names if name_cap is None else name_cap)
            + (status_width if status_cap is None else status_cap)
            + elapsed_width
            + 2 * spacing
            + fixed
            + sides
        )
        minimum = min(max(_MINIMUM_WIDTH, used), room)
        self.setMinimumWidth(minimum)
        self.setMaximumWidth(max(minimum, room))

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        # The window's frame is known now: the list is fitted again with it.
        self._fit_checklist()

    def _visible_rows(self) -> int:
        pitch = self._row_pitch
        spacing = self._checklist_grid.verticalSpacing()
        return max(1, (self.checklist.height() + spacing) // pitch) if pitch else len(self.rows)

    def _snap_to_row(self, _action: int) -> None:
        pitch = self._row_pitch
        bar = self.checklist.verticalScrollBar()
        position = bar.sliderPosition()
        if pitch and position % pitch:
            bar.setSliderPosition(round(position / pitch) * pitch)

    def _show_row(self, step: StartupStep) -> None:
        """Scroll a list of whole rows so ``step``'s row is in it (nothing without a scroll)."""

        pitch = self._row_pitch
        if not pitch:
            return
        index = list(StartupStep).index(step)
        visible = self._visible_rows()
        bar = self.checklist.verticalScrollBar()
        first = bar.value() // pitch
        if index < first:
            first = index
        elif index >= first + visible:
            first = index - visible + 1
        bar.setValue(min(first, len(self.rows) - visible) * pitch)

    @property
    def stopping(self) -> bool:
        return self._stopping

    def update_progress(self, event: StartupEvent) -> None:
        now = time.monotonic()
        if self._quick_check(event):
            self._held[event.step] = (event, now)
            self._render()
            return
        self._held.pop(event.step, None)
        self._latest[event.step] = (event, now)
        self._render()
        if event.state == "working":
            self._show_row(event.step)

    def _quick_check(self, event: StartupEvent) -> bool:
        """``event`` starts a step shown "Not needed" (no count yet): the step checks whether
        it is needed, which takes milliseconds, so the row keeps "Not needed" meanwhile."""

        latest = self._latest.get(event.step)
        return (
            event.state == "working"
            and event.completed is None
            and event.step not in self._held
            and latest is not None
            and latest[0].state == "skipped"
            and skipped_status(latest[0].detail) == "Not needed"
        )

    def _release_held(self, now: float) -> None:
        for step, (event, received) in list(self._held.items()):
            if now - received >= _NO_OP_GRACE_SECONDS:
                del self._held[step]
                self._latest[step] = (event, received)
                self._show_row(step)

    def _remaining_seconds(self, now: float) -> float | None:
        """The time left from the last start's timings; None without any (a first start), and
        while a step still to finish has neither a usual time nor a count (0.8.64: the bar
        then counts steps, so it never fills before the start is done)."""

        if not self._usual:
            return None
        remaining = 0.0
        for step in StartupStep:
            usual = self._usual.get(step)
            latest = self._latest.get(step)
            if latest is None:
                if usual is None:
                    return None
                remaining += usual
                continue
            event, received = latest
            if event.state != "working":
                continue
            counted = event.remaining_seconds
            if counted is not None:
                remaining += counted
            elif usual is not None:
                remaining += max(0.0, usual - (event.elapsed + now - received))
            else:
                return None
        return remaining

    def _render(self) -> None:
        now = time.monotonic()
        self._release_held(now)
        settled = 0
        not_needed = 0
        for step, (event, received) in self._latest.items():
            row = self.rows[step]
            active = event.state == "working"
            status = event.state.capitalize()
            if event.state == "skipped":
                # 0.8.64: a step this start skips is "Not needed" and counts out of the steps.
                status = skipped_status(event.detail)
            if status == "Not needed":
                not_needed += 1
            elif not active:
                settled += 1
            if active and event.total and event.completed is not None:
                if step in _COUNTED_IN_PARTS:
                    status += f" · {event.completed} of {event.total}"
                else:
                    status += f" · {event.percent}%"
            if active and now - received >= QUIET_SECONDS:
                self._change_status(step, WORK_QUIET(n=int(now - received)))
            else:
                if active and event.remaining_seconds:
                    status += f" · about {_time_text(event.remaining_seconds)} left"
                self._change_status(step, status)
            elapsed = _time_text(event.elapsed + (now - received if active else 0))
            row.elapsed.setText(elapsed)
            if self._waiting_for_update and step == StartupStep.UPDATE:
                self.wait_elapsed.setText(f"{elapsed} elapsed")
        running = len(StartupStep) - not_needed
        steps = f"{settled} of {running} steps"
        remaining = self._remaining_seconds(now)
        if remaining is None:
            self.overall.setRange(0, running)
            self.overall.setValue(settled)
            self._show_count(steps)
            return
        spent = max(0.0, now - self._started_at)
        done = settled == running
        fraction = spent / (spent + remaining) if spent + remaining > 0 else 0.0
        # Full only when every step has finished, not while one runs over its usual time.
        fraction = 1.0 if done else min(_UNFINISHED_CAP, fraction)
        self.overall.setRange(0, 1000)
        self.overall.setValue(min(1000, round(fraction * 1000)))
        left = f" · about {_time_text(remaining)} left" if remaining >= 1 and not done else ""
        self._show_count(steps + left)

    def _shortened(self, label: QLabel, text: str, cap: int | None) -> str:
        if cap is None:
            return text
        return label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, cap)

    def _change_status(self, step: StartupStep, status: str) -> None:
        if self._status_texts.get(step) != status:
            self._status_texts[step] = status
            self._show_status(step, status)

    def _show_status(self, step: StartupStep, status: str) -> None:
        label = self.rows[step].status
        label.setText(status)  # whole: StatusLabel shortens only its painting (0.8.65)
        label.setAccessibleName(f"{step.value}, {status}")
        label.setToolTip(status if self._status_cap is not None else "")

    def _show_count(self, text: str) -> None:
        label = self.count_label
        shown = self._shortened(label, text, self._count_cap)
        if label.text() != shown:
            label.setText(shown)
        label.setToolTip(text if self._count_cap is not None else "")
        if label.accessibleName() != text:
            label.setAccessibleName(text)  # the whole count, however short the label shows it

    def set_detail(self, event: StartupEvent) -> None:
        if not self._running or self._asking_to_stop or self._stopping:
            return
        held = self._held.get(event.step)
        if held is not None and held[0] is event:
            return  # a step shown "Not needed" checking whether it is needed
        detail = event.detail
        if event.step == StartupStep.LEASE and event.state == "done" and detail:
            self.access_mode.setText(detail)
            self.access_mode.show()
            return
        timings = self._view.timings
        if event.state == "working" and event.step in _OPAQUE_STEPS and timings is not None:
            prior = timings.usual_seconds(event.step)
            if prior is not None:
                detail = f"{detail} Usually about {_time_text(prior)}.".strip()
        if detail and event.state == "working":
            if event.step in _COUNTED_IN_PARTS and event.total and event.completed is not None:
                # 0.8.64: the running row's own count, updated with it ("3 of 6" in both).
                detail = f"{detail.rstrip('.')} · {event.completed} of {event.total}"
            self.message.setText(detail)
            self.message.show()
        elif event.state == "working":
            self.message.hide()

    # ---- Cancel (0.8.64) ------------------------------------------------------------------
    def _ask_to_cancel(self) -> None:
        if self._running and not self._stopping and not self._asking_to_stop:
            self.cancel_requested.emit()

    def ask_stop_after(self, step: StartupStep) -> None:
        """``step`` cannot stop safely part-way: offer to stop as soon as it ends."""

        if not self._running or self._stopping:
            return
        self._asking_to_stop = True
        self.message.setText(
            f"{step.value} can't stop safely part-way. "
            "BeatNeat can stop as soon as this step ends, and starts nothing after it."
        )
        self.message.show()
        self.cancel_button.hide()
        self.keep_starting.show()
        self.stop_after_step.show()
        # The window grows to hold the question (within the screen: the list made room).
        self._fit_checklist()
        self.stop_after_step.setDefault(True)
        self.stop_after_step.setFocus()

    def keep_going(self) -> None:
        """Back to the running start after "Keep starting"."""

        self._asking_to_stop = False
        self.keep_starting.hide()
        self.stop_after_step.hide()
        self.message.hide()
        if self._running and not self._stopping:
            self.cancel_button.show()

    def show_stopping(self, *, after_step: bool) -> None:
        self._asking_to_stop = False
        self._stopping = True
        self.keep_starting.hide()
        self.stop_after_step.hide()
        self.cancel_button.show()
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("Stopping…")
        if after_step:
            message = "Stopping after this step…"
        elif self._changed_something():
            message = "Stopping… the finished steps are kept, and nothing more is changed."
        else:
            message = "Stopping… nothing has been changed."
        self.message.setText(message)
        self.message.show()

    def _changed_something(self) -> bool:
        """A step that changes the database has finished (a restore, a compaction, database
        updates) or the recovery of interrupted work has begun (each part it begins is kept)."""

        for step in _CHANGING_STEPS:
            latest = self._latest.get(step)
            if latest is None:
                continue
            state = latest[0].state
            if state == "done" or (step == StartupStep.RECOVERY and state == "working"):
                return True
        return False

    def waiting_for_update(self) -> None:
        self._waiting_for_update = True
        self.checklist.hide()
        self.progress_panel.hide()
        self.wait_elapsed.show()
        self.cancel_button.hide()
        self.close_button.show()
        self._render()
        self.adjustSize()
        self.close_button.setFocus()

    def show_failure(
        self, step: StartupStep, explanation: str, *, can_retry: bool, log_path: Path | None
    ) -> None:
        self._running = False
        self._waiting_for_update = False
        self._asking_to_stop = False
        self.wait_elapsed.hide()
        self._clock.stop()
        self._log_path = log_path
        self.message.setText(f"Startup stopped.\n{step.value}\n{explanation}".strip())
        self.message.show()
        self._fit_checklist()
        for button in (self.cancel_button, self.keep_starting, self.stop_after_step):
            button.hide()
        self.close_button.show()
        self.retry.setVisible(can_retry)
        self.view_log.setVisible(log_path is not None)
        self.adjustSize()
        self._hold_height()
        if can_retry:
            self.retry.setFocus()
        else:
            self.close_button.setFocus()

    def _open_log(self) -> None:
        if self._log_path is not None and not QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self._log_path))
        ):
            self.message.setText(self.message.text() + " The log could not be opened.")

    def reject(self) -> None:
        if self._waiting_for_update:
            self.cancel_update_wait.emit()
        elif self._asking_to_stop:
            # Esc answers the question "Keep starting".
            self.keep_going()
        elif self._running:
            self._ask_to_cancel()
        else:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._running:
            event.ignore()
            if self._waiting_for_update:
                self.cancel_update_wait.emit()
            else:
                self._ask_to_cancel()
        else:
            super().closeEvent(event)

    def handoff(self) -> None:
        self._clock.stop()
        self.hide()


class StartupPresenter(QObject):
    """Own the checklist and let one pre-window worker finish while Qt paints it."""

    _view_ready = Signal(object)
    _progress = Signal(object)
    _show_update_wait = Signal()
    # 0.8.64: the update waited for has finished (only this ends its wait).
    _update_done = Signal(object)
    _finished = Signal()

    def __init__(
        self,
        icon: QIcon,
        *,
        delay_ms: int = SLOW_START_MS,
        launched_at: float | None = None,
    ) -> None:
        super().__init__()
        self._icon = icon
        self._delay_ms = delay_ms
        self._delay = QTimer(self)
        self._delay.setInterval(delay_ms)
        self._delay.setSingleShot(True)
        self._delay.timeout.connect(self._on_slow_start)
        self._view: StartupView | None = None
        # 0.8.64: "Only when startup is slow" counts its half second from the launch.
        self._launched_at = launched_at
        self._started_at = 0.0
        self._delay_started = False
        self._slow = False
        self._waiting_for_update = False
        self._cancel = threading.Event()
        self._events: dict[StartupStep, StartupEvent] = {}
        # 0.8.64: whether the start was handed over (a read that ends later changes nothing),
        # how long the launch waited for an update before the program loaded, and whether a
        # failure is shown.
        self._handed_off = False
        self._carried_update: float | None = None
        self._failing = False
        self._progress.connect(self.report, Qt.ConnectionType.QueuedConnection)
        self._view_ready.connect(self.preferences_ready, Qt.ConnectionType.QueuedConnection)
        self._show_update_wait.connect(self._enter_update_wait, Qt.ConnectionType.QueuedConnection)
        self._update_done.connect(self._leave_update_wait, Qt.ConnectionType.QueuedConnection)
        self.dialog: StartupDialog | None = None
        self.failed_step: StartupStep | None = None
        if launched_at is not None:
            self._start_delay()

    @property
    def view(self) -> StartupView | None:
        return self._view

    @property
    def events(self) -> tuple[StartupEvent, ...]:
        return tuple(self._events.values())

    @property
    def cancel_event(self) -> threading.Event:
        """Set once Cancel was chosen (the start stops at its next safe point)."""
        return self._cancel

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    @property
    def answering(self) -> bool:
        """Whether the start-up window can be shown (``never`` shows nothing to answer for)."""
        view = self._view
        return view is None or view.mode != "never"

    def _start_delay(self) -> None:
        if self._delay_started:
            return
        self._delay_started = True
        started = self._launched_at if self._launched_at is not None else time.monotonic()
        self._started_at = started
        waited_ms = (time.monotonic() - started) * 1000
        self._delay.start(max(0, round(self._delay_ms - waited_ms)))

    def read_view_in_background(self, read: Callable[[], StartupView]) -> None:
        """Read the last start's timings and the steps this start will skip on a thread
        (0.8.64): the database's size may be slow to look at (a network drive), and nothing
        waits for them. They apply on the GUI thread when they arrive (choices that come with
        them never replace the saved settings); a read that fails sends nothing."""

        def run() -> None:
            try:
                view = read()
            except Exception:  # the window goes on without the timings
                return
            if not self._handed_off:
                self._view_ready.emit(view)

        threading.Thread(target=run, name="startup-preferences", daemon=True).start()

    def carry_update_wait(self, seconds: float) -> None:
        """The launch waited ``seconds`` for an update before the program loaded (0.8.64): its
        row shows "Done" with that time, and the start's own check has no row unless it waits
        again."""

        self._carried_update = seconds
        self.report(
            StartupEvent(
                StartupStep.UPDATE, "done", seconds, detail="Waited before the program loaded."
            )
        )

    def use_saved_choices(self, startup_screen: str, theme: str, font_size: str) -> None:
        """The saved settings' choices, once the database is open (0.8.64, T1015c; from any
        thread): they decide from then on. Where they differ from the copy that decided so far,
        the window shows or goes now."""

        self._view_ready.emit(
            startup_view_from(
                {"startup_screen": startup_screen, "theme": theme, "font_size": font_size},
                None,
                confirmed=True,
            )
        )

    def repaint(self) -> None:
        """Paint the start-up window now, without running any other event."""
        if self.dialog is not None:
            self.dialog.repaint()

    @Slot(object)
    def preferences_ready(self, view: StartupView) -> None:
        """The start-up window's choices have arrived, and decide: before the database opens,
        the copy beside it (or the defaults); once it is open, the saved settings (0.8.64,
        T1015c). Choices that are not the saved settings never replace the saved settings,
        defaults standing in for a copy that could not be read never replace choices that were
        read (T1015d), and a view without timings keeps the timings already known."""

        if self._handed_off:
            return  # 0.8.64: the start was handed over; a read that ended later changes nothing
        # 0.8.64: the steps this start will skip show "Not needed" now, not "Waiting".
        for step in StartupStep:
            if step in view.not_needed and step not in self._events:
                self.report(StartupEvent(step, "skipped", 0.0, detail=NOT_NEEDED_DETAIL))
        current = self._view
        if current is not None:
            timings = view.timings if view.timings is not None else current.timings
            keep = (current.confirmed and not view.confirmed) or (
                current.choices_known and not view.choices_known
            )
            chosen = current if keep else view
            view = replace(chosen, timings=timings)
        self._view = view
        if self._waiting_for_update or self._failing:
            return  # only the update's own outcome ends its wait; a failure stays shown
        self._apply_view()

    def _apply_view(self) -> None:
        view = self._view
        if view is None:
            return
        dialog = self.dialog
        if dialog is not None:
            if view.mode == "never":
                self.dialog = None
                dialog.handoff()
                dialog.deleteLater()
                return
            dialog.apply_appearance(view.theme, view.font_size)
            dialog.use_timings(view.timings)
        if view.mode == "always" or (self._slow and view.mode == "slow"):
            self._show(view)

    @Slot(object)
    def _leave_update_wait(self, view: StartupView) -> None:
        """The update has finished (0.8.64): its row keeps "Done" and its time, and the
        checklist comes back as the settings decide."""

        waiting_dialog = self.dialog if self._waiting_for_update else None
        self._waiting_for_update = False
        if waiting_dialog is not None:
            self.dialog = None
            self._slow = True
        self.preferences_ready(view)
        if waiting_dialog is not None:
            waiting_dialog.handoff()
            waiting_dialog.deleteLater()

    @Slot()
    def _enter_update_wait(self) -> None:
        self._waiting_for_update = True
        # A reservation is checked before the database opens. The safety notice uses the
        # appearance the start-up window already shows (the system's when it has none).
        known = self._view
        view = self._view = StartupView(
            "always",
            known.theme if known is not None else "system",
            known.font_size if known is not None else "medium",
            None,
        )
        if self.dialog is not None:
            self.dialog.handoff()
            self.dialog.deleteLater()
            self.dialog = None
        dialog = self._show(view)
        dialog.cancel_update_wait.connect(self.cancel_update_wait)
        self.report(StartupEvent(StartupStep.UPDATE, "working", 0, detail=_UPDATE_WAIT))
        dialog.waiting_for_update()
        if known is not None:
            self._view = known

    @Slot()
    def cancel_update_wait(self) -> None:
        self._cancel.set()

    @Slot(object)
    def report(self, event: StartupEvent) -> None:
        self._events[event.step] = event
        if event.fatal and self.failed_step is None:
            self.failed_step = event.step
        if self.dialog is not None:
            self.dialog.update_progress(event)
            self.dialog.set_detail(event)

    @Slot()
    def _on_slow_start(self) -> None:
        self._slow = True
        view = self._view
        if view is not None and view.mode == "slow":
            self._show(view)

    def _show(self, view: StartupView) -> StartupDialog:
        if self.dialog is not None:
            return self.dialog
        dialog = self.dialog = StartupDialog(
            self._icon, view, started_at=self._started_at or time.monotonic()
        )
        dialog.cancel_requested.connect(self.request_cancel)
        dialog.stop_after_step_chosen.connect(self._stop_after_step)
        for event in self._events.values():
            dialog.update_progress(event)
            dialog.set_detail(event)
        if self._cancel.is_set():
            dialog.show_stopping(after_step=False)
        dialog.show()
        return dialog

    # ---- Cancel (0.8.64) ------------------------------------------------------------------
    def _uninterruptible_step(self) -> StartupStep | None:
        running = [
            step
            for step, event in self._events.items()
            if event.state == "working" and step in UNINTERRUPTIBLE_STEPS
        ]
        return running[-1] if running else None

    @Slot()
    def request_cancel(self) -> None:
        """Cancel: at once, or "Stop after this step" while a step cannot stop part-way."""

        if self._cancel.is_set():
            return
        step = self._uninterruptible_step()
        if step is not None and self.dialog is not None:
            self.dialog.ask_stop_after(step)
            return
        self._stop(after_step=False)

    @Slot()
    def _stop_after_step(self) -> None:
        self._stop(after_step=True)

    def _stop(self, *, after_step: bool) -> None:
        self._cancel.set()
        if self.dialog is not None:
            self.dialog.show_stopping(after_step=after_step)

    def pump(self) -> None:
        """Let the start-up window paint and answer (on the GUI thread, between two parts of
        the start's own GUI-thread work), then stop there when Cancel was chosen."""

        application = QCoreApplication.instance()
        if application is not None and self.answering:
            application.processEvents()
        if self._cancel.is_set():
            raise StartupCancelled

    def wait_for_first_reads(
        self,
        reads: Callable[[], Sequence[tuple[str, bool]]],
        span: StartupSpan,
        *,
        limit_seconds: float,
    ) -> bool:
        """Run the event loop until every one of ``reads`` (name, arrived) has arrived, Cancel
        is chosen or ``limit_seconds`` pass; True when all arrived."""

        outcome: list[bool] = []
        deadline = time.monotonic() + limit_seconds
        # The loop and the timer belong to this call, not to the presenter: ``check`` holds the
        # presenter, and a child timer deleted later would release the presenter's last
        # reference from inside its own destruction.
        loop = QEventLoop()

        def check() -> None:
            if outcome:
                return
            statuses = tuple(reads())
            waiting = [name for name, arrived in statuses if not arrived]
            if statuses:
                done = len(statuses) - len(waiting)
                detail = f"Reading {_joined(waiting)}." if waiting else "Read."
                span.progress(done, len(statuses), detail)
            if self._cancel.is_set() or not waiting or time.monotonic() >= deadline:
                outcome.append(not waiting)
                loop.quit()

        check()
        if not outcome:
            timer = QTimer()
            timer.setInterval(50)
            timer.timeout.connect(check)
            timer.start()
            try:
                loop.exec()
            finally:
                timer.stop()
                timer.timeout.disconnect(check)
        if self._cancel.is_set():
            raise StartupCancelled
        return outcome[0]

    def run[T](
        self,
        work: Callable[[Callable[[], None]], T],
        read_view: Callable[[], StartupView],
        *,
        admission: StartupAdmission | None = None,
    ) -> T:
        result: Future[T] = Future()
        loop = QEventLoop(self)
        self._finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)

        def prepare() -> None:
            wait_started = time.monotonic()
            try:
                with observe_startup(self._progress.emit, cancel=self._cancel):
                    waited: list[bool] = []

                    def show_wait() -> None:
                        waited.append(True)
                        self._show_update_wait.emit()

                    carried = self._carried_update
                    if carried is None:
                        with startup_step(StartupStep.UPDATE) as update:
                            if admission is not None:
                                admission.wait(self._cancel, show_wait)
                            if not waited:
                                update.skip("No update was waiting.")
                    else:
                        # 0.8.64: the launch waited for the update before the program loaded;
                        # its row keeps "Done" and its time unless this check waits again.
                        if admission is not None:
                            admission.wait(self._cancel, show_wait)
                        if waited:
                            elapsed = carried + time.monotonic() - wait_started
                            self._progress.emit(StartupEvent(StartupStep.UPDATE, "done", elapsed))
                    # 0.8.64 (T1015c): the choices from the copy beside the database and the
                    # steps this start will skip, read again here (an update may have changed
                    # them): small files only. Nothing opens the database before the restore
                    # and the compaction; the saved settings reconcile once it is open.
                    view = read_view()
                    if waited:
                        self._update_done.emit(view)
                    else:
                        self._view_ready.emit(view)

                    def check_update() -> None:
                        if admission is not None and admission.update_pending():
                            with startup_step(StartupStep.UPDATE):
                                admission.wait(self._cancel, self._show_update_wait.emit)
                            self._update_done.emit(view)

                    result.set_result(work(check_update))
            except StartupRestartRequired as error:
                self._progress.emit(
                    StartupEvent(
                        StartupStep.INSTALLATION,
                        "failed",
                        time.monotonic() - wait_started,
                        fatal=True,
                    )
                )
                result.set_exception(error)
            except BaseException as error:
                result.set_exception(error)
            finally:
                self._finished.emit()

        worker = threading.Thread(target=prepare, name="desktop-startup")
        self._start_delay()
        worker.start()
        try:
            loop.exec()
        finally:
            worker.join()
            self._finished.disconnect(loop.quit)
        return result.result()

    def show_main_window_step(self) -> None:
        view = self._view
        if self.dialog is None and view is not None and view.mode == "slow":
            elapsed = time.monotonic() - self._started_at
            timings = view.timings
            usual = timings.usual_seconds(StartupStep.WINDOW) if timings is not None else None
            # Qt cannot deliver the delay timer during synchronous window construction.
            if usual is None or (elapsed + usual) * 1000 >= self._delay.interval():
                self._show(view)
        if self.dialog is not None:
            self.dialog.repaint()

    def handoff(self) -> None:
        """The start has ended or the desktop takes over: the checklist goes at once. A read of
        the settings still under way ends by itself (0.8.64: nothing waits for it here), and
        what it brings changes nothing."""

        self._handed_off = True
        self._delay.stop()
        if self.dialog is not None:
            self.dialog.handoff()

    def failure(self, explanation: str, *, can_retry: bool, log_path: Path | None) -> bool:
        if self._view is None or self._view.mode == "never":
            return False
        self._failing = True
        self._delay.stop()
        dialog = self._show(self._view)
        dialog.show_failure(
            self.failed_step or StartupStep.FOLDERS,
            explanation,
            can_retry=can_retry,
            log_path=log_path,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted


def _joined(names: Sequence[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]
