"""The Activity workspace (0.8.9, Activity and Tools): one row per thing you did.

Activity replaces the History workspace and the transaction drawer as the place to see and undo
what happened. From top to bottom:

* the title row: **Activity**, the filter chips (Everything, File changes, Decisions, Duplicates,
  Plex, Tools, Scans), **Search activity** (titles, artists, albums, folders) and **All journal
  entries**, which opens the step-level journal (the former History tabs and the transaction
  drawer's table) in this workspace;
* **interrupted changes first**: a banner (``activityInterruptedBanner``) names a transaction the
  app closed in the middle of, in plain words, with the existing recovery choices;
* the rows, newest first, under day headings (Today, Yesterday, then dates), times local. Each
  row has a painted kind glyph (a pencil for a change to files, a check for a decision, a
  circular arrow for a scan, two squares for duplicates, the Plex chevron, a wrench for a tool,
  a triangle for something stopped), a plain sentence, one line of what it touched and what was
  verified, and its action: amber **Undo…** for a write the existing Undo can reverse (it asks
  through the one structured confirmation), **Revoke** for approvals not applied yet, **Resume
  scan** for an interrupted scan. A row expands to its tracks and folds the journal under
  "Journal: N verified steps".

The rows come from ``application/activity_feed.py``; the window reads them off the GUI thread
(``ui/activity_wiring.py``) and hands them in. This widget never reads the database and never
writes: its actions are callbacks the controller routes to the existing write paths.

0.8.33 (a responsive desktop): a row builds its tracks, chunks and journal steps when it is first
expanded (they are hidden until then; 50 track lines a row for every row took most of the 49 s
Activity blocked the window on production), a change of what Undo may do updates each row's
action in place instead of building every row again, and with ``incremental`` (the desktop
application) the rows are built a few at a time, about ``RENDER_BUDGET_MS`` per event-loop turn,
newest first, so the window answers while a long list fills in.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from PySide6.QtCore import QEvent, QLocale, QObject, QRect, QRectF, QSize, Qt, QTime, QTimer, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.activity_feed import (
    ACTIVITY_FILTERS,
    LEVELING_UNDO_OPERATION,
    SETTLEMENT_PREVIEW,
    SETTLEMENT_UNDO,
    ActivityChunk,
    ActivityDetail,
    ActivityEntry,
    group_by_day,
)
from beatneat.db.activity_repository import JournalStep
from beatneat.ui.action_icons import (
    ACTIVITY_GLYPH_SHAPES,
    ACTIVITY_GLYPH_STROKE,
    paint_state_glyph,
)
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.page_controls import PageControls
from beatneat.ui.table_widgets import LAYOUT_SAVE_NOTICE

# A bounded snapshot supplies the count. Only the chosen page gets row widgets.
PAGE_ROWS: Final = 250
# Typing in the search waits this long (ms) before the rows are read again.
SEARCH_PAUSE_MS: Final = 350
# 0.8.33: with ``ActivityWorkspace.incremental``, how long (ms) one event-loop turn builds rows.
RENDER_BUDGET_MS: Final = 8.0
# 0.8.34 (part SB): the rows (and day headings) are placed in blocks of this many, each block a
# widget of its own in the list. A row added to the last block lays out that block and the list's
# blocks, not every row: with 1,000 rows each event-loop turn of a render took 150-300 ms of Qt
# layout (a row's wrapped labels measured again for the whole list), and scrolling while the rows
# filled in stalled for as long.
BLOCK_ROWS: Final = 25
# A row's glyph: a painted shape (``action_icons.ACTIVITY_GLYPH_SHAPES``) in a small rounded
# square, and the word a screen reader and the tooltip give it.
KIND_WORDS: Final[dict[str, str]] = {
    "write": "File change",
    "decision": "Review decision",
    "read": "Scan or read",
    "duplicates": "Duplicates",
    "plex": "Plex",
    "tool": "Tool",
    "stopped": "Stopped: needs attention",
}
KIND_GLYPHS: Final[dict[str, tuple[str, str]]] = {
    kind: (ACTIVITY_GLYPH_SHAPES[kind], word) for kind, word in KIND_WORDS.items()
}
# The journal's events in plain words (the step list of a row's journal fold).
STEP_WORDS: Final[dict[str, str]] = {
    "INTENT_RECORDED": "Intent recorded before anything changed",
    "PREPARED": "Backup made and the new copy verified",
    "PROMOTION_INTENT": "Ready to put the verified copy in place",
    "TARGET_PROMOTED": "Verified copy put in place",
    "SOURCE_REMOVAL_INTENT": "Original file set aside",
    "FILESYSTEM_COMMITTED": "File change committed",
    "PROJECTION_INTENT": "Library update recorded",
    "PROJECTION_UPDATED": "Library updated",
    "COMMITTED": "Committed",
    "RECOVERED_COMMITTED": "Committed after recovery",
    "MEMBER_COMMITTED": "One file of the batch committed",
    "MEMBER_RESTORED": "One file restored",
    "MEMBER_UNDONE": "One file undone",
    "STARTED": "Started",
    "COMPLETED": "Completed",
}
# The journals whose rows fold their verified steps ("Journal: N verified steps").
STEP_JOURNALS: Final = frozenset(
    {"file", "bulk", "artwork", "filename", "recovery", "plex_nfo", "album_cover_file"}
)
# 0.8.59: the journals whose rows read their details when first opened: those with steps, and
# Audio leveling and Format conversion runs (their files, each with its tool's own Undo).
DETAIL_JOURNALS: Final = STEP_JOURNALS | {"format_conversion"}
# 0.8.59: the label of Activity's sticky choice to open each row's journal with the row.
ALWAYS_SHOW_JOURNAL: Final = "Always show the journal"
# 0.8.59: at most this many files of a leveling or conversion run show their own Undo.
UNDO_ITEM_LIMIT: Final = 200
# The journal tab ``open_journal`` names for a row's journal.
JOURNAL_TABS: Final[dict[str, str]] = {
    "file": "file",
    "bulk": "bulk",
    "artwork": "artwork",
    "filename": "filename",
    "recovery": "operations",
    "decisions": "decisions",
    "workflow": "operations",
    "scan": "jobs",
}


@dataclass(frozen=True, slots=True)
class ActivityCallbacks:
    """What the workspace asks the window for; none of it runs here."""

    refresh: Callable[[], None]
    undo: Callable[[ActivityEntry], None]
    revoke: Callable[[ActivityEntry], None]
    resume_scan: Callable[[ActivityEntry], None]
    load_detail: Callable[[ActivityEntry], None]
    open_journal: Callable[[str], None]
    settle_interrupted: Callable[[], None]
    open_interrupted_in_review: Callable[[], None]
    # 0.8.23: the Undo of one chunk of a chunked run (the row's details).
    undo_chunk: Callable[[ActivityEntry, ActivityChunk], None] = lambda _entry, _chunk: None
    open_recycle_bin: Callable[[], None] = lambda: None
    # 0.8.61: Check and resolve (ui/recovery_check_dialog) for the interrupted changes.
    check_interrupted: Callable[[], None] = lambda: None
    # 0.8.65: "Undo everything this batch wrote…" of a stopped Bulk Apply that kept files.
    undo_stopped_batch: Callable[[ActivityEntry], None] = lambda _entry: None
    # 0.8.65 review: "Write them now…" for the covers approvals saved that are still owed.
    write_saved_covers: Callable[[], None] = lambda: None


@dataclass(frozen=True, slots=True)
class UndoState:
    """Which rows the window's Undo can reverse now, and why not when it cannot."""

    can_undo: Callable[[ActivityEntry], bool]
    enabled: bool = True
    blocked_reason: str = ""
    entry_blocker: Callable[[ActivityEntry], str | None] | None = None


@dataclass(frozen=True, slots=True)
class InterruptedSummary:
    """The interrupted transactions the banner names."""

    total: int
    sentence: str
    detail: str
    can_settle: bool
    can_review: bool


def local_time(moment: datetime) -> str:
    """A UTC moment as the user's local short time ("10:42")."""

    local = (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).astimezone()
    return QLocale.system().toString(
        QTime(local.hour, local.minute, local.second), QLocale.FormatType.ShortFormat
    )


def step_words(step: JournalStep) -> str:
    if step.journal == "album_cover_file" and step.event_type == "PREPARED":
        return "Album cover staged and verified"
    if step.journal == "plex_nfo" and step.event_type == "PREPARED":
        return "Reviewed sidecar staged and verified"
    return STEP_WORDS.get(step.event_type, step.event_type.replace("_", " ").capitalize())


class _ChipFlow(FlowLayout):
    """The filter chips' layout (0.8.x unreleased, part U): on one line, as wide as the chips,
    when there is room (its size hint), centred in its height; narrower, the chips wrap onto
    another line at their own width instead of being squashed (Large text at the minimum window
    width cut their words)."""

    def sizeHint(self) -> QSize:
        hints = [item.sizeHint() for item in self._items]
        if not hints:
            return QSize()
        width = sum(hint.width() for hint in hints) + self._spacing * (len(hints) - 1)
        return QSize(width, max(hint.height() for hint in hints))

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.sizeHint())  # a chip at its own width
        return size

    def setGeometry(self, rect: QRect) -> None:
        used = self.heightForWidth(rect.width())
        top = max(0, (rect.height() - used) // 2)
        super().setGeometry(rect.adjusted(0, top, 0, 0))


class ActivityFilterChips(QWidget):
    """The filter row: one chip is checked."""

    filter_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("activityFilters")
        self.setAccessibleName("Show activity by kind")
        layout = _ChipFlow(self, spacing=6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, label in ACTIVITY_FILTERS:
            button = QPushButton(label)
            button.setObjectName(f"activityChip_{key}")
            # The Review chips' look (ui/review_theme.py): one design for every filter row.
            button.setProperty("reviewChip", True)
            button.setProperty("actionIcon", "none")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName(f"Show {label.lower()}")
            self._group.addButton(button)
            layout.addWidget(button)
            self.buttons[key] = button
            button.clicked.connect(
                lambda _checked=False, value=key: self.filter_changed.emit(value)
            )
        self.buttons["everything"].setChecked(True)

    def current(self) -> str:
        return next(
            (key for key, button in self.buttons.items() if button.isChecked()), "everything"
        )

    def set_current(self, key: str) -> None:
        button = self.buttons.get(key)
        if button is not None:
            button.setChecked(True)


class ActivityGlyph(QLabel):
    """A row's kind glyph: a painted shape on a small rounded square.

    The QSS styles the square and the shape's colour by the ``kind`` and ``writes`` properties
    (``activity_tools_styles``: ``text-2`` on ``raised-2``, a write's ``write-text`` on
    ``write-soft``, a stopped row's ``danger`` on ``danger-bg``); the shape is painted in the
    label's text colour the way ``StateBadge`` paints a state's glyph, so every kind stays
    distinct without colour. The label has no text; its accessible name is the kind's word.
    """

    SIDE = 32
    # The painted shape's side as a share of the square.
    GLYPH_SHARE = 0.56

    def __init__(self, kind: str, *, writes: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.shape = ACTIVITY_GLYPH_SHAPES.get(kind, "dot")
        word = KIND_WORDS.get(kind, "Activity")
        self.setObjectName("activityGlyph")
        self.setProperty("kind", kind)
        self.setProperty("writes", writes)
        self.setProperty("glyphShape", self.shape)
        self.setFixedSize(self.SIDE, self.SIDE)
        self.setAccessibleName(word)
        self.setToolTip(word)

    def glyph_rect(self) -> QRectF:
        side = min(self.width(), self.height()) * self.GLYPH_SHARE
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        paint_state_glyph(
            painter,
            self.shape,
            self.glyph_rect(),
            self.palette().color(self.foregroundRole()),
            stroke=ACTIVITY_GLYPH_STROKE,
        )
        painter.end()


class ActivityRow(QFrame):
    """One thing you did: glyph, sentence, what it touched, its action; expands to its tracks."""

    expanded_changed = Signal(bool)

    def __init__(
        self,
        entry: ActivityEntry,
        callbacks: ActivityCallbacks,
        undo: UndoState,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self._height_timer = deferred_layout_timer(self, self._fit_height)
        self._callbacks = callbacks
        # 0.8.59: Activity's "Always show the journal": opening the row opens its journal too.
        self.always_show_journal = False
        # 0.8.59: the lines of a leveling or conversion run's files, each with its Undo.
        self._undo_lines: list[QWidget] = []
        self.setObjectName("activityRow")
        self.setProperty("activityKey", entry.key)
        self.setProperty("outcome", entry.outcome)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(12)
        time_label = QLabel(local_time(entry.at))
        time_label.setObjectName("activityTime")
        time_label.setProperty("typeStyle", "caption")
        time_label.setMinimumWidth(52)
        time_label.setToolTip(entry.at.astimezone().strftime("%Y-%m-%d %H:%M:%S (local time)"))
        line.addWidget(time_label, 0, Qt.AlignmentFlag.AlignTop)
        # Amber marks only what changed files (design decision 3).
        self.glyph = ActivityGlyph(
            entry.kind, writes=entry.writes_files and entry.kind != "stopped"
        )
        line.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.title_label = QLabel(entry.title)
        self.title_label.setObjectName("activityRowTitle")
        self.title_label.setProperty("typeStyle", "bodyStrong")
        self.title_label.setWordWrap(True)
        words.addWidget(self.title_label)
        detail_text = entry.detail
        if entry.outcome == "undone" and "undone" not in detail_text:
            detail_text = f"{detail_text} · undone later" if detail_text else "Undone later"
        self.detail_label = QLabel(detail_text)
        self.detail_label.setObjectName("activityRowDetail")
        self.detail_label.setProperty("typeStyle", "caption")
        self.detail_label.setWordWrap(True)
        words.addWidget(self.detail_label)
        line.addLayout(words, 1)
        self._line = line
        self._action_spec: tuple[object, ...] | None = None
        self.action_button = self._action_button(undo)
        if self.action_button is not None:
            line.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignTop)
        self.expand_button = QToolButton()
        self.expand_button.setObjectName("activityExpandButton")
        self.expand_button.setCheckable(True)
        self.expand_button.setProperty("actionIcon", "none")
        self.expand_button.setArrowType(Qt.ArrowType.RightArrow)
        self.expand_button.setAccessibleName(f"Show the details of: {entry.title}")
        self.expand_button.setToolTip("Show the tracks and the journal of this change")
        self.expand_button.setMinimumSize(28, 28)
        self.expand_button.toggled.connect(self.set_expanded)
        line.addWidget(self.expand_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(line)

        self.details = QFrame()
        self.details.setObjectName("activityRowDetails")
        details_layout = QVBoxLayout(self.details)
        details_layout.setContentsMargins(12, 8, 12, 8)
        details_layout.setSpacing(4)
        self.tracks_box = QVBoxLayout()
        self.tracks_box.setSpacing(4)
        details_layout.addLayout(self.tracks_box)
        # 0.8.23: a chunked run's chunks, each with its own Undo (a run stopped
        # part-way can be undone a chunk at a time; the row's Undo reverses them all).
        self.chunks_box = QVBoxLayout()
        self.chunks_box.setSpacing(4)
        details_layout.addLayout(self.chunks_box)
        # 0.8.33: the chunks, tracks and journal steps are built when the row is first expanded
        # (``_show_contents``); the details are hidden until then.
        self._contents_shown = False
        # Parented at once: shown without a parent, a widget is a window of its own, and every
        # row flashed one on Windows while Activity built its page (0.8.12).
        self.journal_button = QPushButton("▸ Journal", self.details)
        self.journal_button.setObjectName("activityJournalFold")
        self.journal_button.setProperty("kind", "quiet")
        self.journal_button.setProperty("actionIcon", "none")
        self.journal_button.setCheckable(True)
        self.journal_button.setVisible(entry.journal in STEP_JOURNALS)
        self.journal_button.toggled.connect(self._show_steps)
        details_layout.addWidget(self.journal_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.steps_box = QFrame()
        self.steps_box.setObjectName("activityJournalSteps")
        self.steps_layout = QVBoxLayout(self.steps_box)
        self.steps_layout.setContentsMargins(16, 0, 0, 0)
        self.steps_layout.setSpacing(4)
        self.steps_box.hide()
        details_layout.addWidget(self.steps_box)
        tab = JOURNAL_TABS.get(entry.journal)
        if tab is not None and entry.journal not in STEP_JOURNALS:
            # A decision, scan or workflow row: its journal is one tab of all journal entries.
            details_layout.addWidget(self._journal_link(tab), 0, Qt.AlignmentFlag.AlignLeft)
        outer.addWidget(self.details)
        self.details.hide()
        self._detail: ActivityDetail | None = None
        self._detail_requested = False
        self._recycled_list: QPlainTextEdit | None = None
        self.setAccessibleName(f"{local_time(entry.at)}. {entry.title}. {detail_text}")

    # Height ----------------------------------------------------------------------------------
    #
    # 0.8.34 (part SB): a row tells the list a fixed height, fitted to its own width, instead of a
    # height for every width: each layout pass of the list asked every row's wrapped labels for
    # their height again (about a dozen text layouts per row and pass), so with 1,000 rows each
    # turn of a render took 150-300 ms and scrolling while the rows filled in stalled. The height
    # is fitted again when the row's width changes or its contents ask for another layout
    # (expanded, its tracks or journal arrived, its action changed).

    def hasHeightForWidth(self) -> bool:
        return False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._height_timer.start()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self._height_timer.start()
        return super().event(event)

    def _fit_height(self) -> None:
        width = self.width()
        layout = self.layout()
        if layout is None or width <= 0:
            return
        height = layout.totalHeightForWidth(width)
        if height > 0 and (self.minimumHeight() != height or self.maximumHeight() != height):
            self.setFixedHeight(height)

    # The action ------------------------------------------------------------------------------

    def _spec_for(self, undo: UndoState) -> tuple[object, ...] | None:
        """What the row's action is under ``undo`` (None: no action)."""

        entry = self.entry
        if (
            entry.outcome not in {"undone", "failed", "stopped"}
            or entry.undo_operation == SETTLEMENT_PREVIEW
        ) and undo.can_undo(entry):
            reason = undo.entry_blocker(entry) if undo.enabled and undo.entry_blocker else None
            return ("undo", undo.enabled and not reason, reason or undo.blocked_reason)
        if entry.batch_undo_operation_id and not entry.batch_undo_blocked:
            # 0.8.65: a stopped Bulk Apply that kept files it wrote can put them all back. When
            # none can be put back (0.8.65 review), the row says why in its words instead. When
            # the process that writes can't be reached (0.8.65 verification), the button is
            # unavailable and says why before anything is read or asked.
            reason = undo.entry_blocker(entry) if undo.enabled and undo.entry_blocker else None
            return ("batch_undo", undo.enabled and not reason, reason or undo.blocked_reason)
        if entry.revoke_paths:
            return ("revoke",)
        if entry.scan_job_id:
            return ("scan",)
        return None

    def apply_undo(self, undo: UndoState) -> None:
        """0.8.33: follow a new Undo state in place; the action button is replaced only when
        what it offers changed (the rows are no longer all built again)."""

        spec = self._spec_for(undo)
        if spec == self._action_spec:
            return
        old = self.action_button
        previous = self._action_spec
        if (
            old is not None
            and spec is not None
            and previous is not None
            and (spec[0] == previous[0] == "undo")
        ):
            # The same Undo, now enabled or not: the button follows in place.
            self._action_spec = spec
            old.setEnabled(bool(spec[1]))
            old.setToolTip(self._undo_tooltip(bool(spec[1]), str(spec[2])))
            return
        if old is not None:
            self._line.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.action_button = self._action_button(undo)
        if self.action_button is not None:
            self._line.insertWidget(
                self._line.indexOf(self.expand_button),
                self.action_button,
                0,
                Qt.AlignmentFlag.AlignTop,
            )

    def _undo_tooltip(self, enabled: bool, blocked_reason: str) -> str:
        if not enabled and blocked_reason:
            return blocked_reason
        if self.entry.undo_operation == SETTLEMENT_PREVIEW:
            return "Compare the folder now with the earlier file and choose what to keep."
        if self.entry.undo_operation == SETTLEMENT_UNDO:
            return "Restore the folder as it was before this choice. A confirmation follows."
        if self.entry.source == "album_cover_group":
            return "Check the saved pictures and choose whether to undo the ones that still match."
        if self.entry.source == "album_cover_file" and self.entry.tracks:
            return f"{self.entry.tracks[0].detail} A confirmation follows."
        if self.entry.source == "audio_repair":
            return (
                "Restore the original audio bytes recorded for this repair. A confirmation follows."
            )
        return (
            "Restore the exact files and paths from their verified backups. A confirmation follows."
        )

    def _action_button(self, undo: UndoState) -> QPushButton | None:
        entry = self.entry
        spec = self._action_spec = self._spec_for(undo)
        if spec is not None and spec[0] == "undo":
            label = "Undo…" if entry.count <= 1 else f"Undo all {entry.count:,}…"
            if entry.source == "album_cover_group":
                label = "Undo 1 picture…" if entry.count == 1 else f"Undo {entry.count:,} pictures…"
            button = QPushButton(label)
            button.setObjectName("activityUndoButton")
            # Undo writes files: amber, and the one structured confirmation follows.
            button.setProperty("kind", "write")
            button.setProperty("writeAction", True)
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(f"Undo: {entry.title}")
            if entry.undo_operation == SETTLEMENT_PREVIEW:
                button.setText("Settle this…")
                button.setAccessibleName(f"Settle this · {entry.title}")
            button.setEnabled(bool(spec[1]))
            button.setToolTip(self._undo_tooltip(bool(spec[1]), str(spec[2])))
            button.clicked.connect(lambda: self._callbacks.undo(self.entry))
            return button
        if spec is not None and spec[0] == "batch_undo":
            # Explain what the action changes.
            grouped = entry.journal == "file"
            action = "Undo" if grouped else "Undo everything this batch wrote"
            button = QPushButton(f"{action}…")
            button.setObjectName("activityBatchUndoButton")
            # It writes files: amber, and the one structured confirmation follows.
            button.setProperty("kind", "write")
            button.setProperty("writeAction", True)
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(f"{action}: {entry.title}")
            button.setEnabled(bool(spec[1]))
            button.setToolTip(
                str(spec[2])
                if not spec[1] and spec[2]
                else "Preview these Review changes and put the files back newest first."
                if grouped
                else "Put back every file this Bulk Apply wrote and kept, newest first, each "
                "from its verified backup. A file changed since, or without a backup, is left "
                "as it is and listed. A confirmation follows."
            )
            button.clicked.connect(lambda: self._callbacks.undo_stopped_batch(self.entry))
            return button
        if spec is not None and spec[0] == "revoke":
            count = len(entry.revoke_paths)
            button = QPushButton("Revoke" if count == 1 else f"Revoke {count:,}")
            button.setObjectName("activityRevokeButton")
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(f"Revoke: {entry.title}")
            button.setToolTip(
                "Withdraw the approvals not applied yet; the proposals wait for a decision "
                "again. No file changes."
            )
            button.clicked.connect(lambda: self._callbacks.revoke(self.entry))
            return button
        if spec is not None and spec[0] == "scan":
            button = QPushButton("Continue scan")
            button.setObjectName("activityResumeScanButton")
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(f"Continue: {entry.title}")
            button.setToolTip("Continue the scan from its saved folders (read-only).")
            button.clicked.connect(lambda: self._callbacks.resume_scan(self.entry))
            return button
        return None

    # Expanding -------------------------------------------------------------------------------

    @property
    def expanded(self) -> bool:
        return not self.details.isHidden()

    def set_expanded(self, expanded: bool) -> None:
        if self.expand_button.isChecked() != expanded:
            self.expand_button.setChecked(expanded)
            return
        if expanded:
            self._show_contents()
            if self.always_show_journal:
                self.show_journal()
        self.details.setVisible(expanded)
        self.expand_button.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self.expand_button.setAccessibleName(
            f"{'Hide' if expanded else 'Show'} the details of: {self.entry.title}"
        )
        if (
            expanded
            and not self._detail_requested
            and (self.entry.journal in DETAIL_JOURNALS or self.entry.folded_file_operations)
        ):
            self._detail_requested = True
            # 0.8.59: the arrow says whether the fold is open ("Always show the journal").
            arrow = "▾" if self.journal_button.isChecked() else "▸"
            self.journal_button.setText(f"{arrow} Journal: reading…")
            self._callbacks.load_detail(self.entry)
        self.expanded_changed.emit(expanded)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_expanded(not self.expanded)
        super().mouseReleaseEvent(event)

    def show_journal(self) -> None:
        """0.8.59: open the row's journal fold (a row whose journal has steps)."""

        if self.entry.journal in STEP_JOURNALS and not self.journal_button.isChecked():
            self.journal_button.setChecked(True)

    def set_detail(self, detail: ActivityDetail) -> None:
        self._detail = detail
        count = detail.verified_steps
        noun = "verified step" if count == 1 else "verified steps"
        arrow = "▾" if self.journal_button.isChecked() else "▸"
        self.journal_button.setText(f"{arrow} Journal: {count:,} {noun}")
        self.journal_button.setAccessibleName(f"Journal: {count:,} {noun}")
        if self._contents_shown:
            self._show_tracks(detail.tracks)
            self._fill_steps(detail.steps)
            self._show_recycled_files(detail)
            self._show_undo_items(detail)

    def forget_detail(self) -> None:
        """0.8.59: the details changed (an Undo of one of its files): read them again when the
        row is opened next, or now when it is open."""

        self._detail = None
        self._detail_requested = False
        if self.expanded and (
            self.entry.journal in DETAIL_JOURNALS or self.entry.folded_file_operations
        ):
            self._detail_requested = True
            self._callbacks.load_detail(self.entry)

    def _show_contents(self) -> None:
        """The chunks, tracks and journal steps, built the first time the row is expanded."""

        if self._contents_shown:
            return
        self._contents_shown = True
        self._show_chunks(self.entry)
        detail = self._detail
        self._show_tracks(detail.tracks if detail is not None else self.entry.tracks)
        if detail is not None:
            self._fill_steps(detail.steps)
            self._show_recycled_files(detail)
            self._show_undo_items(detail)

    def _show_undo_items(self, detail: ActivityDetail, start: int = 0) -> None:
        """0.8.59: each file of a leveling or conversion run, with its tool's own Undo of that
        file (amber: it changes files; the one structured confirmation follows)."""

        for line in self._undo_lines:
            self.chunks_box.removeWidget(line)
            line.hide()
            line.deleteLater()
        self._undo_lines = []
        stop = start + UNDO_ITEM_LIMIT
        for item in detail.undo_items[start:stop]:
            line = QWidget(self.details)
            line.setObjectName("activityUndoItem")
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(item.title + (" · undone" if item.undone else ""), line)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setObjectName("activityUndoItemTitle")
            label.setProperty("typeStyle", "caption")
            label.setWordWrap(True)
            layout.addWidget(label, 1)
            if not item.undone:
                leveling = item.undo_operation == LEVELING_UNDO_OPERATION
                button = QPushButton(
                    "Undo the change and its repair…"
                    if item.with_repairs
                    else "Undo this song…"
                    if item.review_path
                    else "Undo this picture…"
                    if self.entry.source == "album_cover_group"
                    else "Undo this track…"
                    if leveling
                    else "Undo this file…",
                    line,
                )
                button.setObjectName("activityUndoItemButton")
                button.setProperty("kind", "write")
                button.setProperty("writeAction", True)
                button.setProperty("actionIcon", "none")
                button.setAccessibleName(f"Undo: {item.title}")
                button.setToolTip(
                    # 0.8.61 (part repair-on-apply): both, in the right order.
                    "Undo the tag change first, then the repair Apply ran before it, each "
                    "through its own Undo, so the file is exactly as it was before Apply. The "
                    "row's own Undo undoes the tag change alone and keeps the repair. A "
                    "confirmation follows."
                    if item.with_repairs
                    else "Review the Undo for this song alone. Earlier audio repairs stay in place."
                    if item.review_path
                    else "Move just this matching picture into managed recovery after confirmation."
                    if self.entry.source == "album_cover_group"
                    else "Undo this file with its tool's own Undo: the changed file goes to "
                    "managed recovery and the original is in its place again. A confirmation "
                    "follows."
                )
                button.clicked.connect(
                    lambda _checked=False, chosen=item: self._callbacks.undo_chunk(
                        self.entry, chosen
                    )
                )
                layout.addWidget(button)
            self.chunks_box.addWidget(line)
            self._undo_lines.append(line)
        if len(detail.undo_items) > UNDO_ITEM_LIMIT and self.entry.journal in {
            "file",
            "album_cover_file",
        }:
            page = QWidget(self.details)
            controls = QHBoxLayout(page)
            controls.setContentsMargins(0, 0, 0, 0)
            for text, target in (
                ("Previous Undo choices", start - UNDO_ITEM_LIMIT),
                ("Next Undo choices", stop),
            ):
                button = QPushButton(text, page)
                button.setEnabled(0 <= target < len(detail.undo_items))
                button.clicked.connect(
                    lambda _checked=False, offset=target: self._show_undo_items(detail, offset)
                )
                controls.addWidget(button)
            self.chunks_box.addWidget(page)
            self._undo_lines.append(page)

    def _show_recycled_files(self, detail: ActivityDetail) -> None:
        if not detail.recycled_files or self._recycled_list is not None:
            return
        layout = self.details.layout()
        if layout is None:
            return
        instruction = QLabel(
            "These files stay in the Windows Recycle Bin, including items removed before "
            "managed recovery became the default. Right-click a file in the Recycle Bin "
            "and choose Restore to put it back.",
            self.details,
        )
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        files = self._recycled_list = QPlainTextEdit(self.details)
        files.setObjectName("activityRecycledFiles")
        files.setAccessibleName(
            "Recycled files with their original paths, removal times and batches"
        )
        files.setReadOnly(True)
        files.setTabChangesFocus(True)
        files.setMaximumHeight(120)
        files.setPlainText(
            "\n\n".join(
                f"{file.path}\nRemoved {file.removed_at.astimezone():%Y-%m-%d %H:%M:%S}"
                f" · Batch {file.batch}"
                for file in detail.recycled_files
            )
        )
        layout.addWidget(files)
        if sys.platform == "win32":
            button = QPushButton("Show the Recycle Bin", self.details)
            button.setObjectName("activityOpenRecycleBin")
            button.setProperty("kind", "quiet")
            button.setMinimumHeight(24)
            button.clicked.connect(self._callbacks.open_recycle_bin)
            layout.addWidget(button)

    def track_paths(self) -> tuple[str, ...]:
        """The files this row names (its detail's tracks once read, else the entry's)."""

        tracks = self._detail.tracks if self._detail is not None else self.entry.tracks
        return tuple(dict.fromkeys(str(track.path) for track in tracks if track.path))

    def detail_failed(self) -> None:
        self._detail_requested = False
        self.journal_button.setText("▸ Journal: could not be read · open the row again")

    def _show_chunks(self, entry: ActivityEntry) -> None:
        for position, chunk in enumerate(entry.chunks, start=1):
            line = QWidget(self.details)
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(
                f"Chunk {position:,} · {chunk.count:,} file{'' if chunk.count == 1 else 's'}"
                + (" · undone" if chunk.undone else ""),
                line,
            )
            label.setObjectName("activityChunk")
            label.setProperty("typeStyle", "caption")
            layout.addWidget(label, 1)
            if not chunk.undone:
                button = QPushButton("Undo this chunk…", line)
                button.setObjectName("activityChunkUndoButton")
                button.setProperty("kind", "write")
                button.setProperty("writeAction", True)
                button.setProperty("actionIcon", "none")
                button.setToolTip(
                    "Restore only this chunk's files from their verified backups. The row's "
                    "Undo restores every chunk of the run, newest first."
                )
                button.clicked.connect(
                    lambda _checked=False, item=chunk: self._callbacks.undo_chunk(self.entry, item)
                )
                layout.addWidget(button)
            self.chunks_box.addWidget(line)

    def _show_tracks(self, tracks: Sequence[object]) -> None:
        while self.tracks_box.count():
            item = self.tracks_box.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        shown = list(tracks)[:50]
        for track in shown:
            title = getattr(track, "title", "")
            detail = getattr(track, "detail", "")
            label = QLabel(f"{title} — {detail}" if detail else str(title))
            label.setObjectName("activityTrack")
            label.setProperty("typeStyle", "caption")
            label.setWordWrap(True)
            path = getattr(track, "path", None)
            # 0.8.37 (part LE): every tag the write changed, old -> new, under the path.
            changes = [change.text() for change in getattr(track, "changes", ())]
            lines = [*([str(path)] if path else []), *changes]
            if lines:
                label.setToolTip("\n".join(lines))
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.tracks_box.addWidget(label)
        if len(list(tracks)) > len(shown):
            more = QLabel(f"and {len(list(tracks)) - len(shown):,} more")
            more.setObjectName("activityTrack")
            more.setProperty("typeStyle", "caption")
            self.tracks_box.addWidget(more)
        if not shown:
            empty = QLabel(
                ""
                if self.entry.journal in STEP_JOURNALS
                else "One step: this row is the whole record."
                if self.entry.journal == "workflow"
                else "",
                self.details,
            )
            empty.setObjectName("activityTrack")
            empty.setProperty("typeStyle", "caption")
            empty.setVisible(bool(empty.text()))
            self.tracks_box.addWidget(empty)

    def _show_steps(self, shown: bool) -> None:
        self.steps_box.setVisible(shown)
        text = self.journal_button.text()
        if text.startswith(("▸", "▾")):
            self.journal_button.setText(("▾" if shown else "▸") + text[1:])

    def _fill_steps(self, steps: Sequence[JournalStep]) -> None:
        while self.steps_layout.count():
            item = self.steps_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for step in steps[:200]:
            label = QLabel(f"{local_time(step.occurred_at)}  {step_words(step)}")
            label.setObjectName("activityJournalStep")
            label.setProperty("typeStyle", "caption")
            label.setToolTip(f"{step.journal} · {step.operation_id} · {step.event_type}")
            self.steps_layout.addWidget(label)
        if len(steps) > 200:
            more = QLabel(f"and {len(steps) - 200:,} more steps")
            more.setProperty("typeStyle", "caption")
            self.steps_layout.addWidget(more)
        tab = JOURNAL_TABS.get(self.entry.journal)
        if tab is not None:
            self.steps_layout.addWidget(self._journal_link(tab), 0, Qt.AlignmentFlag.AlignLeft)

    def _journal_link(self, tab: str) -> QPushButton:
        link = QPushButton("Open all journal entries")
        link.setObjectName("activityOpenJournalButton")
        link.setProperty("kind", "quiet")
        link.setProperty("actionIcon", "none")
        link.setToolTip(
            "Open the step-level journal (Activity > All journal entries) at this kind."
        )
        link.clicked.connect(lambda: self._callbacks.open_journal(tab))
        return link


class ActivityWorkspace(QWidget):
    """Activity: the title row, interrupted changes first, the rows; or the journal."""

    # 0.8.59: the user switched "Always show the journal" (the window remembers it as interface
    # state, off the GUI thread).
    always_show_journal_changed = Signal(bool)
    page_size_changed = Signal(int)

    # 0.8.35 (part QA): while the list's width changes again within this long of the change
    # before (a drag of the window's border), the rows keep their width and are wrapped again at
    # the new one once the drag pauses. Each row measures its wrapped height at every width:
    # 100-150 ms a step with 200 rows on the production copy. The first change is followed at
    # once.
    REFLOW_PAUSE_MS = 100
    _reflow_timer: QTimer
    _width_held: bool

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Resize
            and watched is getattr(self, "scroll_area", None)
            and hasattr(self, "_reflow_timer")
            and isinstance(event, QResizeEvent)
        ):
            old = event.oldSize()
            if old.isValid() and old.width() != event.size().width():
                if self._reflow_timer.isActive() and not self._width_held:
                    # A drag: before the scroll area gives the list the new width.
                    self.list_panel.setFixedWidth(self.list_panel.width())
                    self._width_held = True
                self._reflow_timer.start()
        return super().eventFilter(watched, event)

    def _release_width(self) -> None:
        if self._width_held:
            self._width_held = False
            self.list_panel.setMinimumWidth(0)
            self.list_panel.setMaximumWidth(16_777_215)  # QWIDGETSIZE_MAX

    def __init__(
        self,
        journal_view: QWidget,
        callbacks: ActivityCallbacks,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("activityPage")
        self._callbacks = callbacks
        self._entries: tuple[ActivityEntry, ...] = ()
        self._undo = UndoState(lambda _entry: False)
        self._page = 0
        self._page_size = PAGE_ROWS
        self._loaded_page = (self._page, self._page_size)
        self._page_read_error = False
        self._total_rows: int | None = None
        self._rows: dict[str, ActivityRow] = {}
        # 0.8.21: called with each row as it is built (its right-click menu).
        self.row_menu_hook: Callable[[ActivityRow], None] | None = None
        # 0.8.33: build the rows a few at a time (``RENDER_BUDGET_MS`` per event-loop turn);
        # the desktop application sets it, tests and embedders build every row at once.
        self.incremental = False
        self._plan: list[tuple[str, object]] = []
        self._plan_index = 0
        self._plan_position = 1
        # Where the list was scrolled when the render started (None: leave it), and the value
        # last restored (another scroll since stops the restoring).
        self._plan_scroll: int | None = None
        self._scroll_set: int | None = None
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(0)
        self._render_timer.timeout.connect(self._continue_render)
        # 0.8.34 (part SB): the block the next row goes into, and how many it holds.
        self._block_layout: QVBoxLayout | None = None
        self._block_fill = 0
        self._blocks: list[QWidget] = []
        self._expanded: set[str] = set()
        self._details: dict[str, ActivityDetail] = {}
        self._read_at: datetime | None = None
        self._loaded = False
        self._list_layout_save_failed = False
        self._truncated = False
        # The result of the last action (Revoke, an Undo), shown until the view changes.
        self._notice = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 12)
        layout.setSpacing(12)

        self.pages = QStackedWidget()
        self.pages.setObjectName("activityPages")
        layout.addWidget(self.pages, 1)

        feed_page = QWidget()
        feed_page.setObjectName("activityFeedPage")
        feed_layout = QVBoxLayout(feed_page)
        feed_layout.setContentsMargins(0, 0, 0, 0)
        feed_layout.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(16)
        title = QLabel("Activity")
        title.setObjectName("activityTitle")
        title.setAccessibleName("Activity workspace")
        title_row.addWidget(title)
        self.filters = ActivityFilterChips()
        self.filters.filter_changed.connect(lambda _key: self._view_changed(read=True))
        # 0.8.x (unreleased): the chips take the room the search leaves (they wrap in it).
        title_row.addWidget(self.filters, 1)
        self.search = QLineEdit()
        self.search.setObjectName("activitySearch")
        self.search.setAccessibleName("Search activity")
        self.search.setPlaceholderText("Search by track, artist, album or folder")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(220)
        self.search.textChanged.connect(lambda _text: self._search_changed())
        # The rows are read again once typing pauses.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_PAUSE_MS)
        self._search_timer.timeout.connect(lambda: self._view_changed(read=True))
        title_row.addWidget(self.search)
        self.journal_button = QPushButton("All journal entries")
        self.journal_button.setObjectName("activityAllJournalButton")
        self.journal_button.setProperty("actionIcon", "none")
        self.journal_button.setToolTip(
            "Every decision, transaction step and recovery item, with the recent jobs table."
        )
        self.journal_button.clicked.connect(lambda: self.show_journal())
        title_row.addWidget(self.journal_button)
        feed_layout.addLayout(title_row)

        self.interrupted_banner = QFrame()
        self.interrupted_banner.setObjectName("activityInterruptedBanner")
        self.interrupted_banner.setAccessibleName("Interrupted changes")
        banner = QHBoxLayout(self.interrupted_banner)
        banner.setContentsMargins(16, 12, 16, 12)
        banner.setSpacing(12)
        banner_words = QVBoxLayout()
        banner_words.setSpacing(4)
        self.interrupted_title = QLabel()
        self.interrupted_title.setObjectName("activityInterruptedTitle")
        self.interrupted_title.setProperty("typeStyle", "bodyStrong")
        self.interrupted_title.setWordWrap(True)
        banner_words.addWidget(self.interrupted_title)
        self.interrupted_text = QLabel()
        self.interrupted_text.setObjectName("activityInterruptedText")
        self.interrupted_text.setWordWrap(True)
        banner_words.addWidget(self.interrupted_text)
        banner.addLayout(banner_words, 1)
        self.settle_button = QPushButton("Check and settle")
        self.settle_button.setObjectName("activitySettleButton")
        self.settle_button.setProperty("actionIcon", "none")
        self.settle_button.setToolTip(
            "The existing recovery: check each file and finish recording the change, or record "
            "that the original was never replaced. No media file is written."
        )
        self.settle_button.clicked.connect(callbacks.settle_interrupted)
        banner.addWidget(self.settle_button, 0, Qt.AlignmentFlag.AlignVCenter)
        # 0.8.61: each file as it is now, and the user's own resolution (no file changes).
        self.check_button = QPushButton("Check and resolve")
        self.check_button.setObjectName("activityInterruptedCheckButton")
        self.check_button.setProperty("actionIcon", "none")
        self.check_button.setToolTip(
            "See each affected file as it is now and mark what BeatNeat can't prove as "
            "resolved. No file is changed."
        )
        self.check_button.clicked.connect(callbacks.check_interrupted)
        banner.addWidget(self.check_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.review_button = QPushButton("Open in Review")
        self.review_button.setObjectName("activityInterruptedReviewButton")
        self.review_button.setProperty("actionIcon", "none")
        self.review_button.setToolTip(
            "Decide the affected files again in Review; a fresh decision is needed before any "
            "write."
        )
        self.review_button.clicked.connect(callbacks.open_interrupted_in_review)
        banner.addWidget(self.review_button, 0, Qt.AlignmentFlag.AlignVCenter)
        details = QPushButton("Details")
        details.setObjectName("activityInterruptedDetailsButton")
        details.setProperty("kind", "quiet")
        details.setProperty("actionIcon", "none")
        details.setToolTip("Open each interrupted transaction in the journal's recovery list.")
        details.clicked.connect(lambda: callbacks.open_journal("recovery_attention"))
        banner.addWidget(details, 0, Qt.AlignmentFlag.AlignVCenter)
        self.interrupted_banner.hide()
        feed_layout.addWidget(self.interrupted_banner)

        # 0.8.65 review: the covers approvals saved whose Apply could not write them yet.
        self.saved_covers_banner = QFrame()
        self.saved_covers_banner.setObjectName("activitySavedCoversBanner")
        self.saved_covers_banner.setAccessibleName("Covers waiting to be written")
        covers_line = QHBoxLayout(self.saved_covers_banner)
        covers_line.setContentsMargins(16, 12, 16, 12)
        covers_line.setSpacing(12)
        covers_words = QVBoxLayout()
        covers_words.setSpacing(4)
        self.saved_covers_title = QLabel()
        self.saved_covers_title.setObjectName("activitySavedCoversTitle")
        self.saved_covers_title.setProperty("typeStyle", "bodyStrong")
        self.saved_covers_title.setWordWrap(True)
        covers_words.addWidget(self.saved_covers_title)
        self.saved_covers_text = QLabel()
        self.saved_covers_text.setObjectName("activitySavedCoversText")
        self.saved_covers_text.setWordWrap(True)
        covers_words.addWidget(self.saved_covers_text)
        covers_line.addLayout(covers_words, 1)
        self.write_saved_covers_button = QPushButton("Write them now…")
        self.write_saved_covers_button.setObjectName("activityWriteSavedCoversButton")
        # It writes files: amber, and the one structured confirmation follows.
        self.write_saved_covers_button.setProperty("kind", "write")
        self.write_saved_covers_button.setProperty("writeAction", True)
        self.write_saved_covers_button.setProperty("actionIcon", "none")
        self.write_saved_covers_button.setToolTip(
            "Embed each waiting cover through the verified cover write (backup, journal, Undo). "
            "A confirmation lists the files first."
        )
        self.write_saved_covers_button.clicked.connect(callbacks.write_saved_covers)
        covers_line.addWidget(self.write_saved_covers_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.saved_covers_banner.hide()
        feed_layout.addWidget(self.saved_covers_banner)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("activityScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_panel = QFrame()
        self.list_panel.setObjectName("activityList")
        self.list_panel.setAccessibleName("Activity, newest first")
        self.list_layout = QVBoxLayout(self.list_panel)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        # The tour's example row (hidden until its stop): first, kept across renders.
        self.sample_row = _sample_row()
        self.sample_row.hide()
        self.list_layout.addWidget(self.sample_row)
        self.list_layout.addStretch(1)
        self.scroll_area.setWidget(self.list_panel)
        feed_layout.addWidget(self.scroll_area, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(self._request_page)
        self.pager.page_size_changed.connect(self._change_page_size)
        self.pager.set_state(0, self._page_size, None)
        self.pager.setEnabled(False)
        feed_layout.addWidget(self.pager)
        # 0.8.35 (part QA): a drag of the window's border keeps the rows' width until it pauses
        # (``REFLOW_PAUSE_MS``).
        self._width_held = False
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setObjectName("activityReflowTimer")
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.setInterval(self.REFLOW_PAUSE_MS)
        self._reflow_timer.timeout.connect(self._release_width)
        self.scroll_area.installEventFilter(self)

        footer = QHBoxLayout()
        self.status_label = QLabel("Reading activity…")
        self.status_label.setObjectName("activityStatus")
        self.status_label.setProperty("typeStyle", "caption")
        self.status_label.setWordWrap(True)
        footer.addWidget(self.status_label, 1)
        # 0.8.59: depth one click away, with a sticky "always show" (like Review's evidence):
        # an opened row shows its verified journal steps at once. Interface state, not a setting.
        self.always_show_journal_checkbox = QCheckBox(ALWAYS_SHOW_JOURNAL)
        self.always_show_journal_checkbox.setObjectName("activityAlwaysShowJournalCheckBox")
        self.always_show_journal_checkbox.setAccessibleName(
            "Always show the journal steps when a row is opened"
        )
        self.always_show_journal_checkbox.setToolTip(
            "Open each row's journal with the row, so its verified steps show at once. "
            "BeatNeat remembers this choice."
        )
        self.always_show_journal_checkbox.toggled.connect(self._always_show_journal_toggled)
        footer.addWidget(self.always_show_journal_checkbox, 0, Qt.AlignmentFlag.AlignTop)
        feed_layout.addLayout(footer)
        self.pages.addWidget(feed_page)

        journal_page = QWidget()
        journal_page.setObjectName("activityJournalPage")
        journal_layout = QVBoxLayout(journal_page)
        journal_layout.setContentsMargins(0, 0, 0, 0)
        journal_layout.setSpacing(8)
        back = QPushButton("Back to Activity")
        back.setObjectName("activityBackButton")
        back.setProperty("kind", "quiet")
        back.setProperty("actionIcon", "none")
        back.setAccessibleName("Back to Activity")
        back.clicked.connect(self.show_feed)
        journal_layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        journal_layout.addWidget(journal_view, 1)
        self.journal_view = journal_view
        self.pages.addWidget(journal_page)

    # Pages -----------------------------------------------------------------------------------

    def show_journal(self) -> None:
        self.pages.setCurrentIndex(1)

    def show_feed(self) -> None:
        self.pages.setCurrentIndex(0)

    @property
    def journal_shown(self) -> bool:
        return self.pages.currentIndex() == 1

    # Rows ------------------------------------------------------------------------------------

    @property
    def entries(self) -> tuple[ActivityEntry, ...]:
        return self._entries

    @property
    def loaded(self) -> bool:
        return self._loaded

    def read_spec(self) -> tuple[str, str | None, int, int]:
        query = " ".join(self.search.text().split())
        return self.filters.current(), query or None, self._page_size, self._page * self._page_size

    def set_page_size(self, size: int) -> None:
        self._page_size = size
        if self._loaded:
            self._request_page(0)
        else:
            self.pager.set_state(0, size, None)

    def _change_page_size(self, size: int) -> None:
        self.set_page_size(size)
        self.page_size_changed.emit(size)

    def _request_page(self, page: int) -> None:
        if self._total_rows is None:
            self._show_page(page)
            return
        self._page = page
        self.scroll_to_top()
        self.pager.set_state(page, self._page_size, None)
        self.pager.setEnabled(False)
        self._search_timer.stop()
        self._callbacks.refresh()

    def _show_page(self, page: int) -> None:
        self._page = page
        self.scroll_to_top()
        self._render()

    def reset_view(self) -> None:
        """Everything, no search, the first page; without reading (the caller reads)."""

        self._search_timer.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.filters.blockSignals(True)
        self.filters.set_current("everything")
        self.filters.blockSignals(False)
        self._page = 0

    def visible_entries(self) -> list[ActivityEntry]:
        matching = self._matching_entries()
        if self._total_rows is not None:
            return matching
        start = self._page * self._page_size
        return matching[start : start + self._page_size]

    def _matching_entries(self) -> list[ActivityEntry]:
        key = self.filters.current()
        query = self.search.text().strip()
        return [
            entry
            for entry in self._entries
            if entry.in_filter(key) and (not query or entry.matches(query))
        ]

    def row(self, key: str) -> ActivityRow | None:
        return self._rows.get(key)

    def rows(self) -> list[ActivityRow]:
        return list(self._rows.values())

    def set_feed(
        self,
        entries: Sequence[ActivityEntry],
        read_at: datetime,
        *,
        truncated: bool = False,
        total_rows: int | None = None,
        offset: int = 0,
        undo: UndoState | None = None,
    ) -> None:
        if undo is not None:
            self._undo = undo
        self._entries = tuple(entries)
        self._read_at = read_at
        self._loaded = True
        self._total_rows = total_rows
        if total_rows is not None:
            self._page = offset // self._page_size
        self._loaded_page = (self._page, self._page_size)
        if self._page_read_error:
            self._page_read_error = False
            self._notice = ""
            self.status_label.setToolTip("")
        self._truncated = truncated
        present = {entry.key for entry in self._entries}
        self._details = {key: detail for key, detail in self._details.items() if key in present}
        self._render()

    def set_undo_state(self, state: UndoState) -> None:
        # 0.8.33: each row built follows the state in place; the rows still to be built take it.
        self._undo = state
        for row in self._rows.values():
            row.apply_undo(state)

    def set_detail(self, key: str, detail: ActivityDetail) -> None:
        self._details[key] = detail
        row = self._rows.get(key)
        if row is not None:
            row.set_detail(detail)

    def forget_detail(self, key: str) -> None:
        """0.8.59: a row's details changed (an Undo of one of its files): read them again."""

        self._details.pop(key, None)
        row = self._rows.get(key)
        if row is not None:
            row.forget_detail()

    # The journal's sticky "always show" ------------------------------------------------------

    @property
    def always_show_journal(self) -> bool:
        return self.always_show_journal_checkbox.isChecked()

    def set_always_show_journal(self, always: bool) -> None:
        """The remembered choice (read at start): reflect it without saving it again."""

        box = self.always_show_journal_checkbox
        box.blockSignals(True)
        box.setChecked(always)
        box.blockSignals(False)
        self._apply_always_show_journal(always)

    def _always_show_journal_toggled(self, always: bool) -> None:
        self._apply_always_show_journal(always)
        self.always_show_journal_changed.emit(always)

    def _apply_always_show_journal(self, always: bool) -> None:
        # Turned on: every open row shows its journal now; turned off, the folds stay as they
        # are (as Review's evidence drawer stays open) and the next rows opened keep them shut.
        for row in self._rows.values():
            row.always_show_journal = always
            if always and row.expanded:
                row.show_journal()

    def detail_failed(self, key: str) -> None:
        row = self._rows.get(key)
        if row is not None:
            row.detail_failed()

    def scroll_to_top(self) -> None:
        """Show the newest rows (the scroll a render restores is dropped)."""

        self._plan_scroll = None
        self.scroll_area.verticalScrollBar().setValue(0)

    def page_read_failed(self, detail: str) -> None:
        self._page_read_error = True
        if self._loaded:
            self._page, self._page_size = self._loaded_page
        self.pager.set_state(self._page, self._page_size, self._total_rows)
        self.pager.setEnabled(True)
        self.show_notice("Activity could not be read · try again.")
        self.status_label.setToolTip(detail[:500])

    def set_list_layout_save_failed(self, failed: bool) -> None:
        self._list_layout_save_failed = failed
        count = self._total_rows if self._total_rows is not None else len(self._matching_entries())
        self.status_label.setText(self._status_text(count))

    def show_notice(self, text: str) -> None:
        """Say what the last action did (a Revoke, an Undo) until the view changes."""

        self._notice = text
        self.status_label.setText(text)

    def _search_changed(self) -> None:
        # The rows read so far are narrowed at once; the read follows when typing pauses.
        self._view_changed(read=False)
        self._search_timer.start()

    def _view_changed(self, *, read: bool) -> None:
        self._notice = ""
        if read and self._total_rows is not None:
            self._request_page(0)
            return
        self._show_page(0)
        if read:
            self._search_timer.stop()
            self._callbacks.refresh()

    def _clear_rows(self) -> None:
        # Everything between the example row (first) and Show more and the stretch (last): the
        # blocks of rows (0.8.34) and the empty-list text.
        while self.list_layout.count() > 2:
            item = self.list_layout.takeAt(1)
            widget = item.widget() if item is not None else None
            if widget is not None:
                # Hidden at once: a removed row is deleted only on the next event-loop turn.
                widget.hide()
                widget.deleteLater()
        self._rows = {}
        self._blocks = []
        self._block_layout = None
        self._block_fill = 0

    def _render(self) -> None:
        scroll = self.scroll_area.verticalScrollBar().value()
        self._render_timer.stop()
        self._clear_rows()
        matching = self._matching_entries()
        count = self._total_rows
        if count is None:
            count = len(matching)
            self._page = max(0, min(self._page, (count - 1) // self._page_size))
            start = self._page * self._page_size
            shown = matching[start : start + self._page_size]
        else:
            shown = matching
        now = datetime.now(UTC)
        plan: list[tuple[str, object]] = []
        for label, day_entries in group_by_day(
            shown, today=now, to_local=lambda moment: moment.astimezone()
        ):
            plan.append(("heading", label))
            plan.extend(("entry", entry) for entry in day_entries)
        self._plan = plan
        self._plan_index = 0
        self._plan_position = 1
        self._plan_scroll = scroll
        self._scroll_set = None
        if not shown:
            empty = QLabel(self._empty_text())
            empty.setObjectName("activityEmpty")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            self.list_layout.insertWidget(1, empty)
        self.pager.set_state(self._page, self._page_size, count if self._loaded else None)
        self.pager.setEnabled(self._loaded)
        self.status_label.setText(self._status_text(count))
        self._build_rows(RENDER_BUDGET_MS if self.incremental else None)

    def rendering(self) -> bool:
        """0.8.33: rows of the last render are still to be built (``incremental``)."""

        return self._plan_index < len(self._plan)

    def finish_render(self, until_key: str | None = None) -> None:
        """Build the rows still to be built now (up to and including ``until_key``'s row)."""

        self._build_rows(None, until_key=until_key)

    def _continue_render(self) -> None:
        self._build_rows(RENDER_BUDGET_MS)

    def _build_rows(self, budget_ms: float | None, *, until_key: str | None = None) -> None:
        started = time.perf_counter()
        plan = self._plan
        while self._plan_index < len(plan):
            kind, value = plan[self._plan_index]
            self._plan_index += 1
            if kind == "heading":
                label = str(value)
                heading = QLabel(label)
                heading.setObjectName("activityDayHeading")
                heading.setProperty("typeStyle", "label")
                heading.setAccessibleName(label)
                self._place(heading)
                continue
            if not isinstance(value, ActivityEntry):
                continue
            entry = value
            row = ActivityRow(entry, self._callbacks, self._undo)
            row.always_show_journal = self.always_show_journal_checkbox.isChecked()
            row.expanded_changed.connect(
                lambda expanded, key=entry.key: self._remember_expanded(key, expanded)
            )
            self._place(row)
            self._rows[entry.key] = row
            if self.row_menu_hook is not None:
                self.row_menu_hook(row)
            detail = self._details.get(entry.key)
            if detail is not None:
                row.set_detail(detail)
                row._detail_requested = True
            if entry.key in self._expanded:
                row.set_expanded(True)
            if until_key is not None and entry.key == until_key:
                break
            if budget_ms is not None and (time.perf_counter() - started) * 1000 >= budget_ms:
                break
        self._restore_scroll()
        if self._plan_index < len(plan):
            self._render_timer.start()

    def _place(self, widget: QWidget) -> None:
        """Add a heading or a row at the end of the rows built so far: in the last block, or
        in a new block when that one is full (0.8.34, ``BLOCK_ROWS``)."""

        block_layout = self._block_layout
        if block_layout is None or self._block_fill >= BLOCK_ROWS:
            block = QWidget()
            block.setObjectName("activityBlock")
            block_layout = QVBoxLayout(block)
            block_layout.setContentsMargins(0, 0, 0, 0)
            block_layout.setSpacing(0)
            self.list_layout.insertWidget(self._plan_position, block)
            self._plan_position += 1
            self._blocks.append(block)
            self._block_layout = block_layout
            self._block_fill = 0
        block_layout.addWidget(widget)
        self._block_fill += 1

    def _restore_scroll(self) -> None:
        """Keep the list where it was scrolled before the render, until it is scrolled since."""

        target = self._plan_scroll
        if target is None:
            return
        bar = self.scroll_area.verticalScrollBar()
        if self._scroll_set is not None and bar.value() != self._scroll_set:
            self._plan_scroll = None  # scrolled meanwhile (a focused row, the user)
            return
        bar.setValue(target)
        self._scroll_set = bar.value()

    def _remember_expanded(self, key: str, expanded: bool) -> None:
        if expanded:
            self._expanded.add(key)
        else:
            self._expanded.discard(key)

    def _empty_text(self) -> str:
        if not self._loaded:
            return "Reading activity…"
        if self.search.text().strip():
            return "Nothing matches your search. Try fewer words or another filter."
        if self.filters.current() != "everything":
            return "Nothing of this kind yet."
        return "Nothing has happened yet. Scans, decisions and changes appear here, newest first."

    def _status_text(self, matching: int) -> str:
        if self._notice:
            return self._notice
        if self._list_layout_save_failed:
            return LAYOUT_SAVE_NOTICE
        if not self._loaded:
            return "Reading activity…"
        parts = ["One row per thing you did", "times are local"]
        if self._total_rows is not None:
            parts.insert(1, f"{matching:,} matching")
        elif self._truncated:
            parts.insert(1, f"the newest {matching:,}")
        if self._truncated:
            parts.append("older activity is in All journal entries")
        return (
            " · ".join(parts) + ". Undo restores the exact files and paths from verified backups."
        )

    def focus_operation(self, operation_id: str) -> bool:
        """Show the row that holds this operation: clear the filters, expand it, scroll to it."""

        entry = next(
            (entry for entry in self._entries if operation_id in entry.operation_ids), None
        )
        if entry is None:
            return False
        self.show_feed()
        if not entry.in_filter(self.filters.current()) or (
            self.search.text().strip() and not entry.matches(self.search.text())
        ):
            # Shown whatever the filter: everything again (the rows read stay; no read here).
            self.reset_view()
        self._expanded.add(entry.key)
        if self._total_rows is None:
            self._show_page(self._matching_entries().index(entry) // self._page_size)
        else:
            self._render()
        if entry.key not in self._rows:
            self.finish_render(entry.key)
        row = self._rows.get(entry.key)
        if row is None:
            return False
        row.set_expanded(True)
        self._plan_scroll = None
        self.scroll_area.ensureWidgetVisible(row, 0, 40)
        row.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    # The tour's example ----------------------------------------------------------------------

    def show_sample_row(self) -> QWidget:
        """The tour's Activity stop: the example row, its Undo disabled and connected to
        nothing (it never writes); ``remove_sample_row`` hides it again."""

        self.show_feed()
        self.sample_row.show()
        self._plan_scroll = None
        self.scroll_area.verticalScrollBar().setValue(0)
        return self.sample_row

    def remove_sample_row(self) -> None:
        self.sample_row.hide()

    # Interrupted changes ---------------------------------------------------------------------

    def set_saved_covers(self, names: Sequence[str]) -> None:
        """0.8.65 review: the covers approvals saved that a write applied and no write embedded
        yet, by their files' names (none: the banner hides)."""

        count = len(names)
        if not count:
            self.saved_covers_banner.hide()
            return
        # 0.8.65 trial merge: the same name and count as the desktop's banner and the server's
        # owed covers (every cover confirmed with its approval that Write them now offers).
        noun = "confirmed cover" if count == 1 else "confirmed covers"
        verb = "is" if count == 1 else "are"
        self.saved_covers_title.setText(f"{count:,} {noun} {verb} waiting to be written")
        shown = ", ".join(names[:3]) + (f" and {count - 3:,} more" if count > 3 else "")
        self.saved_covers_text.setText(
            f"{shown}. Their tags were applied, but the cover their approval saved is not in the "
            "file yet (embedding was off, the window closed first, or a file failed). The covers "
            "stay saved."
        )
        self.saved_covers_banner.show()

    def set_interrupted(self, summary: InterruptedSummary | None) -> None:
        if summary is None or summary.total <= 0:
            self.interrupted_banner.hide()
            return
        self.interrupted_title.setText(summary.sentence)
        self.interrupted_text.setText(summary.detail)
        self.settle_button.setVisible(summary.can_settle)
        self.review_button.setVisible(summary.can_review)
        self.interrupted_banner.show()


def _sample_row() -> ActivityRow:
    """An example "Wrote 3 tracks" row for the tour: every action connected to nothing."""

    now = datetime.now(UTC)
    entry = ActivityEntry(
        key="sample:activity",
        kind="write",
        filters=("file_changes",),
        title="Example: Wrote 3 tracks",
        detail="From Review · 3 files tagged, 3 moved to album folders · backups verified",
        at=now,
        first_at=now,
        count=3,
        writes_files=True,
    )
    callbacks = ActivityCallbacks(
        refresh=lambda: None,
        undo=lambda _entry: None,
        revoke=lambda _entry: None,
        resume_scan=lambda _entry: None,
        load_detail=lambda _entry: None,
        open_journal=lambda _tab: None,
        settle_interrupted=lambda: None,
        open_interrupted_in_review=lambda: None,
    )
    row = ActivityRow(entry, callbacks, UndoState(lambda _entry: True, enabled=False))
    row.setObjectName("activityRowSample")
    row.expand_button.setEnabled(False)
    if row.action_button is not None:
        row.action_button.setToolTip("An example: this Undo does nothing.")
    return row


__all__ = [
    "ALWAYS_SHOW_JOURNAL",
    "DETAIL_JOURNALS",
    "JOURNAL_TABS",
    "KIND_GLYPHS",
    "KIND_WORDS",
    "PAGE_ROWS",
    "STEP_WORDS",
    "ActivityCallbacks",
    "ActivityFilterChips",
    "ActivityGlyph",
    "ActivityRow",
    "ActivityWorkspace",
    "InterruptedSummary",
    "UndoState",
    "local_time",
    "step_words",
]
