"""The Activity workspace (0.8.9, Activity and Tools): one row per thing you did.

Activity replaces the History workspace and the transaction drawer as the place to see and undo
what happened. From top to bottom:

* the title row: **Activity**, **Search activity** (titles, artists, albums, folders) and **All
  journal entries**, which opens the step-level journal (the former History tabs and the
  transaction drawer's table) in this workspace;
* the filter chips (Everything, File changes, Decisions, Duplicates, Plex, Tools, Scans, and Inbox
  once an Inbox folder has worked), which wrap where the window is narrow;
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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from html import escape
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QHideEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyleOptionButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.activity_feed import (
    ACTIVITY_FILTERS,
    CHUNK_RUN_PREFIX,
    COVER_UNDO,
    FORMAT_RENAME,
    LEVELING_UNDO_OPERATION,
    PLEX_ARTIST_UNDO,
    SETTLEMENT_PREVIEW,
    SETTLEMENT_UNDO,
    TRIM_RUN_PREFIX,
    ActivityChunk,
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
    group_by_day,
)
from beatneat.application.program_activity import PROGRAM_SOURCES, PROGRAM_UNDO_OPERATIONS
from beatneat.db.activity_repository import JournalStep
from beatneat.messages import Message, display_time, viewing_draft
from beatneat.ui import messages_activity as activity
from beatneat.ui import messages_inbox as inbox_msg
from beatneat.ui import messages_pages as pages
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import (
    ACTIVITY_GLYPH_SHAPES,
    ACTIVITY_GLYPH_STROKE,
    action_icon,
    paint_state_glyph,
    set_action_icon,
)
from beatneat.ui.activity_labels import (
    entry_words,
    field_words,
    match_name,
    related_receipt,
    said_undone,
    track_words,
    undo_item_words,
)
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.documentation_rendering import FlowLayout, theme_tokens
from beatneat.ui.duplicate_why_panel import WrapLabel
from beatneat.ui.focus_order import show_in_view
from beatneat.ui.home_activity import is_undo, verified
from beatneat.ui.inbox_look import Aside
from beatneat.ui.journal_labels import event_label
from beatneat.ui.layout_items import layout_widgets
from beatneat.ui.messages_earlier_changes import REPAIR_EARLIER
from beatneat.ui.messages_playlist_additions import ADDED_UNDO_LIST, ADDED_UNDO_LIST_TIP
from beatneat.ui.page_controls import PageControls
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.window_text import local_stamp
from beatneat.ui.window_widgets import WorkspaceStack
from beatneat.ui.wrapping_row import WrappingRowLayout
from beatneat.ui.write_access_question import ReadOnlyReason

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
# 0.9.13: behind another page one row is built in a turn of the window, with this pause (ms) before
# the next one. When a turn came late by this much (ms), something else is going on in the window
# (another page opens): the rows wait until it was calm for so long (s).
BEHIND_PAUSE_MS: Final = 16
BEHIND_LATE_MS: Final = 25
BEHIND_CALM_S: Final = 0.2
# 0.8.69: more new rows than this are built a few at a time with the whole list.
ROWS_AT_ONCE: Final = 8
# A row's glyph: a painted shape (``action_icons.ACTIVITY_GLYPH_SHAPES``) in a small rounded
# square, and the word a screen reader and the tooltip give it.
_KINDS: Final = {
    "write": msg.ACTIVITY_KIND_WRITE,
    "decision": msg.ACTIVITY_KIND_DECISION,
    "read": msg.ACTIVITY_KIND_READ,
    "duplicates": msg.ACTIVITY_FILTER_DUPLICATES,
    "tool": msg.ACTIVITY_KIND_TOOL,
    "stopped": msg.ACTIVITY_KIND_STOPPED,
}
KIND_WORDS: Final = {**{kind: name.text for kind, name in _KINDS.items()}, "plex": "Plex"}
_FILTER_NAMES: Final[dict[str, tuple[Message | None, Message]]] = {
    "everything": (msg.ACTIVITY_FILTER_EVERYTHING, msg.ACTIVITY_FILTER_SHOW_ALL),
    "file_changes": (msg.ACTIVITY_FILTER_FILES, msg.ACTIVITY_FILTER_SHOW_FILES),
    "decisions": (msg.ACTIVITY_FILTER_DECISIONS, msg.ACTIVITY_FILTER_SHOW_DECISIONS),
    "duplicates": (msg.ACTIVITY_FILTER_DUPLICATES, msg.ACTIVITY_FILTER_SHOW_DUPLICATES),
    "plex": (None, msg.ACTIVITY_FILTER_SHOW_PLEX),
    "tools": (msg.ACTIVITY_FILTER_TOOLS, msg.ACTIVITY_FILTER_SHOW_TOOLS),
    "scans": (msg.ACTIVITY_FILTER_SCANS, msg.ACTIVITY_FILTER_SHOW_SCANS),
}
KIND_GLYPHS: Final[dict[str, tuple[str, str]]] = {
    kind: (ACTIVITY_GLYPH_SHAPES[kind], word) for kind, word in KIND_WORDS.items()
}
# The journal's events in plain words (the step list of a row's journal fold).
_STEPS: Final = {
    "INTENT_RECORDED": msg.ACTIVITY_STEP_INTENT_RECORDED,
    "PREPARED": msg.ACTIVITY_STEP_PREPARED,
    "PROMOTION_INTENT": msg.ACTIVITY_STEP_PROMOTION_INTENT,
    "TARGET_PROMOTED": msg.ACTIVITY_STEP_TARGET_PROMOTED,
    "SOURCE_REMOVAL_INTENT": msg.ACTIVITY_STEP_SOURCE_REMOVAL_INTENT,
    "FILESYSTEM_COMMITTED": msg.ACTIVITY_STEP_FILESYSTEM_COMMITTED,
    "PROJECTION_INTENT": msg.ACTIVITY_STEP_PROJECTION_INTENT,
    "PROJECTION_UPDATED": msg.ACTIVITY_STEP_PROJECTION_UPDATED,
    "COMMITTED": msg.ACTIVITY_STEP_COMMITTED,
    "RECOVERED_COMMITTED": msg.ACTIVITY_STEP_RECOVERED_COMMITTED,
    "MEMBER_COMMITTED": msg.ACTIVITY_STEP_MEMBER_COMMITTED,
    "MEMBER_RESTORED": msg.ACTIVITY_STEP_MEMBER_RESTORED,
    "MEMBER_UNDONE": msg.ACTIVITY_STEP_MEMBER_UNDONE,
    "STARTED": msg.ACTIVITY_STEP_STARTED,
    "COMPLETED": msg.ACTIVITY_STEP_COMPLETED,
}
STEP_WORDS: Final = {key: label.text for key, label in _STEPS.items()}
# The journals whose rows fold their verified steps ("Journal: N verified steps").
STEP_JOURNALS: Final = frozenset(
    {
        "file",
        "bulk",
        "artwork",
        "filename",
        "recovery",
        "plex_nfo",
        "album_cover_file",
        "album_move_recovery",
    }
)
# 0.8.59: the journals whose rows read their details when first opened: those with steps, and
# Audio leveling and Format conversion runs (their files, each with its tool's own Undo).
# 0.9.13: the songs of an addition to playlists stand in its journal, too.
DETAIL_JOURNALS: Final = STEP_JOURNALS | {"format_conversion", "playlist_addition"}
# 0.8.59: the label of Activity's sticky choice to open each row's journal with the row.
ALWAYS_SHOW_JOURNAL: Final = msg.ACTIVITY_FEED_ALWAYS.text
# 0.8.59: at most this many files of a leveling or conversion run show their own Undo.
UNDO_ITEM_LIMIT: Final = 200
# The journal tab ``open_journal`` names for a row's journal.
JOURNAL_TABS: Final[dict[str, str]] = {
    "album_move_recovery": "recovery_attention",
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
    show_related: Callable[[str], None] = lambda _operation: None
    open_repairs: Callable[[], None] = lambda: None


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
    can_check: bool = True


def local_time(moment: datetime) -> str:
    """A UTC moment as the user's local short time ("10:42")."""

    return display_time(moment)


def step_words(step: JournalStep) -> str:
    if step.journal == "recovery" and step.event_type in {"STARTED", "COMPLETED"}:
        starting = step.event_type == "STARTED"
        if step.recovery_kind in {"duplicate_restore", "folder_art_restore"}:
            return pages.ACTIVITY_RESTORING() if starting else pages.ACTIVITY_RESTORED()
        if step.recovery_kind in {"duplicate_remove", "library_delete", "folder_art_remove"}:
            return pages.ACTIVITY_REMOVING() if starting else pages.ACTIVITY_REMOVED()
    if step.journal == "album_cover_file" and step.event_type == "PREPARED":
        return msg.ACTIVITY_STEP_ALBUM()
    if step.journal == "plex_nfo" and step.event_type == "PREPARED":
        return msg.ACTIVITY_STEP_SIDECAR()
    step_message = _STEPS.get(step.event_type)
    if step_message:
        return step_message()
    if viewing_draft():
        return event_label(step.event_type)
    return step.event_type.replace("_", " ").capitalize()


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
        self.setAccessibleName(msg.ACTIVITY_FILTER_NAME())
        layout = _ChipFlow(self, spacing=6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, original in ACTIVITY_FILTERS:
            title, accessible = _FILTER_NAMES[key]
            button = QPushButton(title() if title else original)
            button.setObjectName(f"activityChip_{key}")
            # One design for every filter row (ui/theme.py).
            button.setProperty("filterChip", True)
            button.setProperty("actionIcon", "none")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName(accessible())
            self._group.addButton(button)
            layout.addWidget(button)
            self.buttons[key] = button
            button.clicked.connect(
                lambda _checked=False, value=key: self.filter_changed.emit(value)
            )
        # The runs of the Inbox: a page of their own beside the feed. No read has this filter, so
        # the chip isn't one of ``buttons``; it shows once there are runs.
        self.inbox = QPushButton(inbox_msg.INBOX_HEADING())
        self.inbox.setObjectName("activityChip_inbox")
        self.inbox.setProperty("filterChip", True)
        self.inbox.setProperty("actionIcon", "none")
        self.inbox.setCheckable(True)
        self.inbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inbox.setAccessibleName(inbox_msg.INBOX_RUNS_SHOWN())
        self.inbox.hide()
        self._group.addButton(self.inbox)
        layout.addWidget(self.inbox)
        self.buttons["everything"].setChecked(True)

    def current(self) -> str:
        return next(
            (key for key, button in self.buttons.items() if button.isChecked()), "everything"
        )

    def set_current(self, key: str) -> None:
        button = self.buttons.get(key)
        if button is not None:
            button.setChecked(True)


class _Search(QLineEdit):
    """As wide as what it says while it is empty, where the row has the room."""

    def sizeHint(self) -> QSize:
        said = self.fontMetrics().horizontalAdvance(self.placeholderText()) + 36
        return QSize(max(220, said), super().sizeHint().height())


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

    def __init__(
        self,
        kind: str,
        *,
        writes: bool,
        artwork: bool = False,
        paused: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self.shape = "artwork" if artwork else ACTIVITY_GLYPH_SHAPES.get(kind, "dot")
        if paused:
            self.shape = "paused"
        word = _KINDS.get(kind, msg.NAV_ACTIVITY)() if kind != "plex" else "Plex"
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
        with widget_painter(self) as painter:
            if self.shape == "paused":
                color = self.palette().color(self.foregroundRole())
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(color, 1.5))
                circle = self.glyph_rect().adjusted(1, 1, -1, -1)
                painter.drawEllipse(circle)
                paint_state_glyph(
                    painter, "exclamation", circle.adjusted(3, 3, -3, -3), color, stroke=0.15
                )
                return
            if self.shape == "artwork":
                icon = action_icon(
                    "artwork", size=18, color=self.palette().color(self.foregroundRole())
                )
                icon.paint(painter, self.glyph_rect().toRect())
                return
            paint_state_glyph(
                painter,
                self.shape,
                self.glyph_rect(),
                self.palette().color(self.foregroundRole()),
                stroke=ACTIVITY_GLYPH_STROKE,
            )


class _SongLabel(WrapLabel):
    """Keep long names selectable, including the last character at any width."""

    def __init__(
        self, name: str, parent: QWidget, *, emphasis: str = "", hit: bool = False
    ) -> None:
        self._emphasis = emphasis
        self._hit = hit
        super().__init__(name, parent)
        self.setProperty("typeStyle", "body")
        if emphasis:
            self.setTextFormat(Qt.TextFormat.RichText)

    def text(self) -> str:
        """Keep invisible wrap points and highlighting out of the file name."""
        return self.words()

    def setText(self, text: str, /) -> None:
        if self._emphasis:
            tokens = theme_tokens(self)
            lead, found, tail = text.partition(self._emphasis)
            if found:
                style = (
                    f"color:{tokens['accent']};background-color:{tokens['accent_bg']}"
                    if self._hit
                    else f"color:{tokens['ok']}"
                    if self._emphasis == "✓"
                    else f"color:{tokens['text']}"
                )
                text = escape(lead) + f'<b style="{style}">{escape(found)}</b>' + escape(tail)
            else:
                text = escape(text)
            text = text.replace("\n", "<br>")
        super().setText(text)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if self._emphasis and event.type() in {QEvent.Type.PaletteChange, QEvent.Type.StyleChange}:
            self.setText(self._lines)

    def heightForWidth(self, width: int) -> int:
        if self._emphasis:
            return QLabel.heightForWidth(self, width)
        return super().heightForWidth(width)


class _JournalFold(QPushButton):
    """Paint the fold marker even when the display font lacks the triangle characters."""

    def initStyleOption(self, option: QStyleOptionButton, /) -> None:
        super().initStyleOption(option)
        option.text = option.text.removeprefix("▸ ").removeprefix("▾ ")


class _RowDetails(QFrame):
    """What a row shows while it is open: its chunks, its tracks and its journal."""

    def __init__(self, row: ActivityRow) -> None:
        # Parented at once: shown without a parent, a widget is a window of its own, and every
        # row flashed one on Windows while Activity built its page (0.8.12).
        super().__init__(row)
        self.hide()
        self.setObjectName("activityRowDetails")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)
        self.tracks_box = QVBoxLayout()
        self.tracks_box.setSpacing(8)
        layout.addLayout(self.tracks_box)
        pager = QHBoxLayout()
        self.previous_songs = QPushButton(pages.ACTIVITY_SONGS_BACK(), self)
        self.next_songs = QPushButton(pages.ACTIVITY_SONGS_NEXT(), self)
        self.previous_songs.setObjectName("activitySongsPrevious")
        self.next_songs.setObjectName("activitySongsNext")
        for control in (self.previous_songs, self.next_songs):
            control.hide()
            pager.addWidget(control)
        pager.addStretch()
        layout.addLayout(pager)
        # 0.8.23: a chunked run's chunks, each with its own Undo (a run stopped
        # part-way can be undone a chunk at a time; the row's Undo reverses them all).
        self.chunks_box = QVBoxLayout()
        self.chunks_box.setSpacing(4)
        layout.addLayout(self.chunks_box)
        self.journal_button = _JournalFold("", self)
        self.journal_button.setObjectName("activityJournalFold")
        self.journal_button.setProperty("kind", "quiet")
        self.journal_button.setCheckable(True)
        self.journal_button.setVisible(row.entry.journal in STEP_JOURNALS)
        layout.addWidget(self.journal_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.steps_box = QFrame(self)
        self.steps_box.setObjectName("activityJournalSteps")
        self.steps_layout = QVBoxLayout(self.steps_box)
        self.steps_layout.setContentsMargins(16, 0, 0, 0)
        self.steps_layout.setSpacing(4)
        self.steps_box.hide()
        layout.addWidget(self.steps_box)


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
        self._undo_start = 0  # the first file of the page of them that shows
        self.setObjectName("activityRow")
        self.setProperty("activityKey", entry.key)
        self.setProperty("outcome", entry.outcome)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 8, 16, 8)
        outer.setSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(12)
        time_label = QLabel(local_time(entry.at))
        time_label.setObjectName("activityTime")
        time_label.setProperty("typeStyle", "caption")
        time_label.setMinimumWidth(52)
        stamp = (
            local_stamp(entry.at, seconds=True)
            if viewing_draft()
            else entry.at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
        )
        time_label.setToolTip(msg.ACTIVITY_ROW_WHEN(stamp=stamp))
        line.addWidget(time_label, 0, Qt.AlignmentFlag.AlignTop)
        # Amber marks only what changed files (design decision 3).
        paused = entry.source == "full_auto" and entry.outcome == "stopped"
        self.glyph = ActivityGlyph(
            "stopped" if paused else entry.kind,
            writes=entry.writes_files and entry.kind != "stopped" and not paused,
            artwork=entry.journal == "artwork" and entry.kind == "write",
            paused=paused,
        )
        line.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(4)
        self._title, detail_text = entry_words(entry)
        name = match_name(entry.match) if entry.match else ""
        self.title_label = _SongLabel("activityRowTitle", self, emphasis=name, hit=True)
        self.title_label.set_words(self._title)
        self.title_label.setAccessibleName(self._title)
        self.title_label.setProperty("typeStyle", "bodyStrong")
        self.title_label.setWordWrap(True)
        words.addWidget(self.title_label)
        if entry.outcome == "undone" and not is_undo(entry) and "undone" not in entry.detail:
            detail_text = said_undone(detail_text) if entry.detail else msg.ACTIVITY_ROW_UNDONE()
        self.detail_label = _SongLabel("activityRowDetail", self)
        self.detail_label.set_words(detail_text)
        self.detail_label.setAccessibleName(detail_text)
        if entry.match and entry.match.path:
            self.detail_label.setAccessibleDescription(entry.match.path)
            self.detail_label.setToolTip(entry.match.path)
        self.detail_label.setProperty(
            "warning", entry.kind == "stopped" or entry.outcome in {"failed", "stopped"}
        )
        words.addWidget(self.detail_label)
        line.addLayout(words, 1)
        statuses = []
        if entry.match and not entry.at_least:
            if verified(entry) and (
                entry.journal in {"bulk", "file", "artwork"} or entry.source == "full_auto"
            ):
                check = QLabel("✓", self)
                check.setObjectName("activityVerified")
                line.addWidget(check)
                statuses.append(activity.FOUND_VERIFIED())
            statuses.extend(track.title for track in entry.refreshes)
            for text in statuses:
                status = _SongLabel("activityJournalStep", self)
                status.set_words(text)
                status.setAccessibleName(text)
                line.addWidget(status)
        if link := related_receipt(entry):
            line.addWidget(self._related_button(link.operation, detail_text, self))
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
        self.expand_button.setAccessibleName(msg.ACTIVITY_ROW_OPEN(title=self._title))
        self.expand_button.setToolTip(msg.ACTIVITY_ROW_TIP())
        self.expand_button.setMinimumSize(28, 28)
        self.expand_button.toggled.connect(self.set_expanded)
        line.addWidget(self.expand_button, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(line)

        # 0.9.13: what the row shows when it is opened is made then (``details``).
        self._details: _RowDetails | None = None
        self._details_at = time_label.minimumWidth() + self.glyph.width() + 24
        # 0.8.33: the chunks, tracks and journal steps are built when the row is first expanded
        # (``_show_contents``).
        self._contents_shown = False
        self._journal_caption = msg.ACTIVITY_ROW_JOURNAL()
        self._journal_name = ""
        self._detail: ActivityDetail | None = None
        self._pending_song = 0
        self._detail_requested = False
        self._recycled_list: QPlainTextEdit | None = None
        announced = [local_time(entry.at), self._title, detail_text, *statuses]
        if self.glyph.kind == "stopped":
            announced.insert(1, self.glyph.accessibleName())
        self.setAccessibleName(". ".join(announced))
        if entry.match and entry.match.path:
            self.setAccessibleDescription(entry.match.path)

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

    def fit(self, width: int) -> None:
        """Take the look, the width and the height of the list while the row is out of view."""

        for part in (self, *self.findChildren(QWidget)):
            part.ensurePolished()
        self.resize(width, self.height())
        self._fit_height()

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
        if (entry.undo_applies or entry.undo_operation == SETTLEMENT_PREVIEW) and undo.can_undo(
            entry
        ):
            reason = undo.entry_blocker(entry) if undo.enabled and undo.entry_blocker else None
            # 0.9.7 (owner ruling): only read-only: clickable, and the click asks to switch.
            asks = isinstance(reason, ReadOnlyReason)
            return ("undo", undo.enabled and (asks or not reason), reason or undo.blocked_reason)
        if entry.batch_undo_operation_id and not entry.batch_undo_blocked:
            # 0.8.65: a stopped Bulk Apply that kept files it wrote can put them all back. When
            # none can be put back (0.8.65 review), the row says why in its words instead. When
            # the process that writes can't be reached (0.8.65 verification), the button is
            # unavailable and says why before anything is read or asked.
            reason = undo.entry_blocker(entry) if undo.enabled and undo.entry_blocker else None
            asks = isinstance(reason, ReadOnlyReason)
            return (
                "batch_undo",
                undo.enabled and (asks or not reason),
                reason or undo.blocked_reason,
            )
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
            old.setToolTip(self._undo_tooltip(bool(spec[1]), spec[2]))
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

    def _undo_tooltip(self, enabled: bool, blocked_reason: object) -> str:
        if blocked_reason and (not enabled or isinstance(blocked_reason, ReadOnlyReason)):
            # 0.9.7: clickable only because this window is read-only: it still says why.
            return str(blocked_reason)
        if self.entry.undo_operation == SETTLEMENT_PREVIEW:
            return msg.HOME_SETTLE_TIP()
        if self.entry.undo_operation == SETTLEMENT_UNDO:
            return msg.HOME_RESTORE_FOLDER()
        if self.entry.source == "album_cover_group":
            return msg.ACTIVITY_ACTION_PICTURES_TIP()
        if self.entry.source == "album_cover_file" and self.entry.tracks:
            return msg.ACTIVITY_ACTION_CONFIRM(detail=self.entry.tracks[0].detail)
        if self.entry.source == "audio_repair":
            return msg.ACTIVITY_ACTION_REPAIR()
        if (
            self.entry.source in {*PROGRAM_SOURCES, FORMAT_RENAME}
            or self.entry.undo_operation == PLEX_ARTIST_UNDO
        ):
            return msg.HOME_CONFIRMATION()
        return msg.HOME_RESTORE_FILES()

    def _action_button(self, undo: UndoState) -> QPushButton | None:
        entry = self.entry
        spec = self._action_spec = self._spec_for(undo)
        if spec is not None and spec[0] == "undo":
            count = entry.undo_targets
            label = msg.HOME_UNDO() if count <= 1 else msg.HOME_UNDO_ALL(count=count)
            if entry.links and not is_undo(entry):
                label = activity.LINK_UNDO(n=count)
            if entry.source == "album_cover_group":
                label = msg.HOME_UNDO_PICTURE(n=entry.count)
            button = QPushButton(label)
            button.setObjectName("activityUndoButton")
            # Undo writes files: amber, and the one structured confirmation follows.
            button.setProperty("kind", "write")
            button.setProperty("writeAction", True)
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(
                label + " · " + self._title
                if entry.matched_query or entry.links
                else msg.HOME_UNDO_NAME(title=self._title)
            )
            if entry.undo_operation == SETTLEMENT_PREVIEW:
                button.setText(msg.HOME_SETTLE())
                button.setAccessibleName(msg.ACTIVITY_ACTION_SETTLE_NAME(title=self._title))
            button.setEnabled(bool(spec[1]))
            button.setToolTip(self._undo_tooltip(bool(spec[1]), spec[2]))
            button.clicked.connect(lambda: self._callbacks.undo(self.entry))
            return button
        if spec is not None and spec[0] == "batch_undo":
            # Explain what the action changes.
            grouped = entry.journal == "file"
            action = (
                msg.HOME_UNDO().removesuffix("…") if grouped else msg.ACTIVITY_ACTION_UNDO_BATCH()
            )
            if grouped and entry.matched_query and entry.undo_targets > 1:
                action = msg.HOME_UNDO_ALL(count=entry.undo_targets).removesuffix("…")
            button = QPushButton(f"{action}…")
            button.setObjectName("activityBatchUndoButton")
            # It writes files: amber, and the one structured confirmation follows.
            button.setProperty("kind", "write")
            button.setProperty("writeAction", True)
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(msg.ACTIVITY_ACTION_NAMED(action=action, title=self._title))
            button.setEnabled(bool(spec[1]))
            # 0.9.7: clickable only because this window is read-only: it still says why.
            reason = spec[2]
            button.setToolTip(
                str(reason)
                if reason and (not spec[1] or isinstance(reason, ReadOnlyReason))
                else msg.ACTIVITY_ACTION_UNDO_GROUP()
                if grouped
                else msg.ACTIVITY_ACTION_UNDO_BATCH_TIP()
            )
            button.clicked.connect(lambda: self._callbacks.undo_stopped_batch(self.entry))
            return button
        if spec is not None and spec[0] == "revoke":
            count = len(entry.revoke_paths)
            button = QPushButton(
                msg.ACTIVITY_ACTION_REVOKE()
                if count == 1
                else msg.ACTIVITY_ACTION_REVOKE_COUNT(n=count)
            )
            button.setObjectName("activityRevokeButton")
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(msg.ACTIVITY_ACTION_REVOKE_NAME(title=self._title))
            button.setToolTip(msg.ACTIVITY_ACTION_REVOKE_TIP())
            button.clicked.connect(lambda: self._callbacks.revoke(self.entry))
            return button
        if spec is not None and spec[0] == "scan":
            button = QPushButton(msg.ACTIVITY_ACTION_SCAN())
            button.setObjectName("activityResumeScanButton")
            button.setProperty("actionIcon", "none")
            button.setAccessibleName(msg.ACTIVITY_CONTROL_CONTINUE(name=self._title))
            button.setToolTip(msg.ACTIVITY_ACTION_SCAN_TIP())
            button.clicked.connect(lambda: self._callbacks.resume_scan(self.entry))
            return button
        return None

    # Expanding -------------------------------------------------------------------------------

    @property
    def details(self) -> _RowDetails:
        """What the open row shows, made by the first one who asks. A closed row has five
        widgets less without it (0.9.13)."""

        if (made := self._details) is not None:
            return made
        details = self._details = _RowDetails(self)
        details.previous_songs.clicked.connect(lambda: self._page_songs(-50))
        details.next_songs.clicked.connect(lambda: self._page_songs(50))
        details.journal_button.toggled.connect(self._show_steps)
        self._set_journal_caption(self._journal_caption)
        stops: list[QWidget] = [
            self.expand_button,
            details.previous_songs,
            details.next_songs,
            details.journal_button,
        ]
        tab = JOURNAL_TABS.get(self.entry.journal)
        if tab is not None and self.entry.journal not in STEP_JOURNALS:
            # A decision, scan or workflow row: its journal is one tab of all journal entries.
            stops.append(link := self._journal_link(tab))
            cast(QVBoxLayout, details.layout()).addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
        for before, after in pairwise(stops):
            QWidget.setTabOrder(before, after)
        line = QHBoxLayout()
        line.setSpacing(0)
        if self.entry.journal in {"bulk", "file"}:
            line.addSpacing(self._details_at)
        line.addWidget(details)
        cast(QVBoxLayout, self.layout()).addLayout(line)
        return details

    @property
    def tracks_box(self) -> QVBoxLayout:
        return self.details.tracks_box

    @property
    def journal_button(self) -> QPushButton:
        return self.details.journal_button

    @property
    def steps_box(self) -> QFrame:
        return self.details.steps_box

    @property
    def expanded(self) -> bool:
        return self._details is not None and not self._details.isHidden()

    @property
    def _reads_detail(self) -> bool:
        return (
            self.entry.journal in DETAIL_JOURNALS
            or bool(self.entry.folded_file_operations)
            or self._trim_run
        )

    @property
    def _trim_run(self) -> bool:
        return self.entry.key.startswith(f"{TRIM_RUN_PREFIX}:")

    def set_expanded(self, expanded: bool) -> None:
        if self.expand_button.isChecked() != expanded:
            self.expand_button.setChecked(expanded)
            return
        if expanded:
            self._show_contents()
            if self.always_show_journal:
                self.show_journal()
        if expanded or self._details is not None:
            self.details.setVisible(expanded)
        self.expand_button.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self.expand_button.setAccessibleName(
            (msg.ACTIVITY_ROW_CLOSE if expanded else msg.ACTIVITY_ROW_OPEN)(title=self._title)
        )
        if expanded and not self._detail_requested and self._reads_detail:
            self._detail_requested = True
            # 0.8.59: the arrow says whether the fold is open ("Always show the journal").
            self._set_journal_caption(msg.ACTIVITY_ROW_READING())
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
        self._detail_requested = True
        count = detail.verified_steps
        caption = activity.LINK_DETAILS if self.entry.links else msg.ACTIVITY_ROW_VERIFIED
        self._set_journal_caption(caption(n=count), name=True)
        if self._contents_shown:
            self._show_tracks(
                detail.tracks, detail.track_count, max(0, self._pending_song - detail.track_offset)
            )
            self._fill_steps(detail.steps, detail.verified_steps)
            self._show_recycled_files(detail)
            self._show_undo_items(detail)

    def forget_detail(self) -> None:
        """0.8.59: the details changed (an Undo of one of its files): read them again when the
        row is opened next, or now when it is open."""

        self._detail = None
        self._pending_song = 0
        self._detail_requested = False
        if self.expanded and self._reads_detail:
            self._detail_requested = True
            self._callbacks.load_detail(self.entry)

    def _show_contents(self) -> None:
        """The chunks, tracks and journal steps, built the first time the row is expanded."""

        if self._contents_shown:
            return
        self._contents_shown = True
        self._show_chunks(self.entry)
        detail = self._detail
        self._show_tracks(
            detail.tracks if detail is not None else self.entry.tracks,
            detail.track_count if detail is not None else 0,
        )
        if detail is not None:
            self._fill_steps(detail.steps, detail.verified_steps)
            self._show_recycled_files(detail)
            self._show_undo_items(detail)

    def _show_undo_items(self, detail: ActivityDetail, start: int | None = None) -> None:
        """0.8.59: each file of a leveling or conversion run, with its tool's own Undo of that
        file (amber: it changes files; the one structured confirmation follows). ``start``: the
        first file of another page; without it the page stays (0.9.10)."""

        focus = QApplication.focusWidget()
        focused = focus is not None and any(line.isAncestorOf(focus) for line in self._undo_lines)
        was_at = "" if start is not None or focus is None else focus.property("undoItem") or ""
        items = (
            detail.undo_albums
            + detail.undo_items
            + tuple(
                ActivityChunk("", 0, "", title=activity.CHANGE_UNAVAILABLE(path=path))
                for path in detail.undo_unavailable
            )
        )
        if start is None:
            start = self._undo_start if self._undo_start < len(items) else 0
        self._undo_start = start
        for line in self._undo_lines:
            self.details.chunks_box.removeWidget(line)
            line.hide()
            line.deleteLater()
        self._undo_lines = []
        stop = start + UNDO_ITEM_LIMIT
        for item in items[start:stop]:
            line = QWidget(self.details)
            line.setObjectName("activityUndoItem")
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 0, 0, 0)
            title = undo_item_words(self.entry, item)
            label = QLabel(title + (f" · {msg.HOME_UNDONE()}" if item.undone else ""), line)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setObjectName("activityUndoItemTitle")
            label.setProperty("typeStyle", "caption")
            label.setWordWrap(True)
            layout.addWidget(label, 1)
            if not item.undone and item.undo_operation:
                leveling = item.undo_operation == LEVELING_UNDO_OPERATION
                button = QPushButton(
                    activity.UNDO_ALBUM()
                    if item.album_parent
                    else msg.ACTIVITY_ACTION_REPAIRED()
                    if item.with_repairs
                    else msg.ACTIVITY_ACTION_SONG()
                    if item.review_path or self._trim_run
                    else msg.ACTIVITY_ACTION_PICTURE()
                    if self.entry.source == "album_cover_group"
                    else msg.ACTIVITY_ACTION_TRACK()
                    if leveling
                    else ADDED_UNDO_LIST()
                    if item.undo_operation == PROGRAM_UNDO_OPERATIONS["playlist_addition"]
                    else msg.ACTIVITY_ACTION_FILE(),
                    line,
                )
                button.setObjectName(
                    "activityUndoAlbumButton" if item.album_parent else "activityUndoItemButton"
                )
                button.setProperty("undoItem", item.operation_id)
                button.setProperty("kind", "write")
                button.setProperty("writeAction", True)
                button.setProperty("actionIcon", "none")
                button.setAccessibleName(msg.HOME_UNDO_NAME(title=title))
                button.setToolTip(
                    # 0.8.61 (part repair-on-apply): both, in the right order.
                    activity.ALBUM_SCOPE(album=item.title)
                    if item.album_parent
                    else msg.ACTIVITY_ACTION_REPAIRED_TIP()
                    if item.with_repairs
                    else msg.ACTIVITY_ACTION_SONG_TIP()
                    if item.review_path
                    else msg.ACTIVITY_ACTION_PICTURE_TIP()
                    if self.entry.source == "album_cover_group"
                    else msg.HOME_RESTORE_FILES()
                    if item.undo_operation == COVER_UNDO
                    else msg.ACTIVITY_ACTION_TRACK_TIP()
                    if self._trim_run
                    else ADDED_UNDO_LIST_TIP()
                    if item.undo_operation == PROGRAM_UNDO_OPERATIONS["playlist_addition"]
                    else msg.ACTIVITY_ACTION_FILE_TIP()
                )
                button.clicked.connect(
                    lambda _checked=False, chosen=item: self._callbacks.undo_chunk(
                        self.entry, chosen
                    )
                )
                layout.addWidget(button)
            self.details.chunks_box.addWidget(line)
            self._undo_lines.append(line)
        if len(items) > UNDO_ITEM_LIMIT:
            page = QWidget(self.details)
            controls = QHBoxLayout(page)
            controls.setContentsMargins(0, 0, 0, 0)
            for text, target in (
                (msg.ACTIVITY_ACTION_PREVIOUS(), start - UNDO_ITEM_LIMIT),
                (msg.ACTIVITY_ACTION_NEXT(), stop),
            ):
                button = QPushButton(text, page)
                button.setEnabled(0 <= target < len(items))
                button.clicked.connect(
                    lambda _checked=False, offset=target: self._show_undo_items(detail, offset)
                )
                controls.addWidget(button)
            self.details.chunks_box.addWidget(page)
            self._undo_lines.append(page)
        if focused:
            self._focus_undo_item([item.operation_id for item in items], was_at)

    def _focus_undo_item(self, items: list[str], was_at: str) -> None:
        """The buttons were made anew while one of them had the focus: to the same file, or to
        the next one that can still be undone; on another page to its first."""

        buttons = [
            button
            for line in self._undo_lines
            for button in line.findChildren(QPushButton)
            if button.isEnabled()
        ]
        at = items.index(was_at) if was_at in items else 0
        files = [button for button in buttons if button.property("undoItem")]
        target = next(
            (button for button in files if items.index(button.property("undoItem")) >= at),
            next(iter(files[-1:] or buttons), self.expand_button),
        )
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        QTimer.singleShot(0, target, lambda: show_in_view(target))  # once it has its place

    def _show_recycled_files(self, detail: ActivityDetail) -> None:
        if not detail.recycled_files or self._recycled_list is not None:
            return
        layout = self.details.layout()
        if layout is None:
            return
        instruction = QLabel(
            msg.ACTIVITY_RECYCLE_INFO(),
            self.details,
        )
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        files = self._recycled_list = QPlainTextEdit(self.details)
        files.setObjectName("activityRecycledFiles")
        files.setAccessibleName(msg.ACTIVITY_RECYCLE_LIST())
        files.setReadOnly(True)
        files.setTabChangesFocus(True)
        files.setMaximumHeight(120)
        files.setPlainText(
            "\n\n".join(
                f"{file.path}\n"
                + msg.ACTIVITY_RECYCLE_REMOVED(
                    stamp=local_stamp(file.removed_at, seconds=True)
                    if viewing_draft()
                    else file.removed_at.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                    batch=file.batch,
                )
                for file in detail.recycled_files
            )
        )
        layout.addWidget(files)
        if sys.platform == "win32":
            button = QPushButton(msg.ACTIVITY_RECYCLE_OPEN(), self.details)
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
        self._set_journal_caption(msg.ACTIVITY_ROW_READ_ERROR(), opened=False)

    def _show_chunks(self, entry: ActivityEntry) -> None:
        for position, chunk in enumerate(entry.chunks, start=1):
            line = QWidget(self.details)
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(
                msg.ACTIVITY_ACTION_CHUNK(position=position, n=chunk.count)
                + (f" · {msg.HOME_UNDONE()}" if chunk.undone else ""),
                line,
            )
            label.setObjectName("activityChunk")
            label.setProperty("typeStyle", "caption")
            layout.addWidget(label, 1)
            if not chunk.undone:
                button = QPushButton(msg.ACTIVITY_ACTION_UNDO_CHUNK(), line)
                button.setObjectName("activityChunkUndoButton")
                button.setProperty("kind", "write")
                button.setProperty("writeAction", True)
                button.setProperty("actionIcon", "none")
                button.setToolTip(msg.ACTIVITY_ACTION_CHUNK_TIP())
                button.clicked.connect(
                    lambda _checked=False, item=chunk: self._callbacks.undo_chunk(self.entry, item)
                )
                layout.addWidget(button)
            self.details.chunks_box.addWidget(line)

    def _page_songs(self, delta: int) -> None:
        next_start = self._song_start + delta
        if next_start < 0 or next_start >= len(self._songs):
            offset = self._detail.track_offset if self._detail else 0
            self._pending_song = offset + next_start
            self.details.previous_songs.setEnabled(False)
            self.details.next_songs.setEnabled(False)
            self._set_journal_caption(msg.ACTIVITY_ROW_READING())
            self._callbacks.load_detail(replace(self.entry, detail_offset=self._pending_song))
            return
        self._show_tracks(self._songs, self._song_total, next_start)
        self._fit_height()

    def _related_button(self, operation: str, scope: str, parent: QWidget) -> QPushButton:
        action = activity.LINK_REMOVE if is_undo(self.entry) else activity.LINK_RESTORE
        jump = QPushButton(action() + " →", parent)
        jump.setObjectName("activityRelated")
        jump.setAccessibleName(action() + " · " + scope)
        jump.setProperty("actionIcon", "none")
        jump.setMinimumHeight(24)
        jump.clicked.connect(lambda: self._callbacks.show_related(operation))
        return jump

    def _show_restore(self, track: ActivityTrack) -> None:
        panel = QWidget(self.details)
        panel.setObjectName("activityRestorePaths")
        lines = QGridLayout(panel)
        lines.setContentsMargins(0, 4, 0, 4)
        lines.setHorizontalSpacing(12)
        lines.setVerticalSpacing(8)
        lines.setColumnMinimumWidth(0, 84)
        lines.setColumnStretch(1, 1)
        source = {
            "managed_recovery": pages.ACTIVITY_RECOVERY(),
            "windows_recycle_bin": pages.ACTIVITY_BIN(),
        }.get(track.destination or "", track.destination)
        for n, (caption, value) in enumerate(
            (
                (activity.LINK_PATH(), track.path),
                (activity.LINK_FROM(), source),
                (activity.LINK_KEPT(), track.kept_path),
            )
        ):
            if value:
                key = QLabel(caption, panel)
                key.setObjectName("activityRestoreField")
                key.setProperty("typeStyle", "body")
                lines.addWidget(key, n, 0, Qt.AlignmentFlag.AlignTop)
                label = _SongLabel("activityTrack", panel)
                label.set_words(value)
                label.setAccessibleName(f"{caption} {value}")
                lines.addWidget(label, n, 1)
        notes = [track.kept_name, track.current_name]
        if track.replacement:
            notes.append(pages.ACTIVITY_REPLACEMENT(path=track.replacement))
        if track.plays_to:
            notes.append(pages.ACTIVITY_PLAYS_TO(path=track.plays_to))
        if any(notes):
            extra = _SongLabel("activityTrack", panel)
            extra.set_words(" · ".join(filter(None, notes)))
            extra.setAccessibleName(extra.words())
            lines.addWidget(extra, 3, 1)
        self.tracks_box.addWidget(panel)

    def _show_tracks(self, tracks: Sequence[object], total: int = 0, start: int = 0) -> None:
        self._songs, self._song_total, self._song_start = tracks, total, start
        offset = self._detail.track_offset if self._detail else 0
        can_read = self.entry.journal == "playlist_addition" or (
            self.entry.key.startswith(f"{CHUNK_RUN_PREFIX}:") and self.entry.journal == "file"
        )
        available = max(len(tracks), total if can_read else 0)
        self.details.previous_songs.setVisible(available > 50)
        self.details.next_songs.setVisible(available > 50)
        self.details.previous_songs.setEnabled(offset + start > 0)
        self.details.next_songs.setEnabled(offset + start + 50 < available)
        while self.tracks_box.count():
            item = self.tracks_box.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        shown = tracks[start : start + 50]
        # Several separate restores may belong to the group. Put each beside its own copy.
        restores = (
            {op: link for link in self.entry.links for op in link.copies}
            if len(self.entry.links) > 1
            else {}
        )
        for index, track in enumerate(shown, start):
            if isinstance(track, ActivityTrack):
                if self.entry.links and is_undo(self.entry) and track.path and track.operation:
                    self._show_restore(track)
                    continue
                title, detail = track_words(self.entry, index, track)
            else:
                title = getattr(track, "title", "")
                detail = getattr(track, "detail", "")
            words = f"{title} — {detail}" if detail else str(title)
            emphasize = self.entry.journal in {"file", "bulk"} and bool(detail)
            label = _SongLabel("activityTrack", self.details, emphasis=title if emphasize else "")
            path = getattr(track, "path", None)
            # 0.8.37 (part LE): every tag the write changed, old -> new, under the path.
            changes = [field_words(change) for change in getattr(track, "changes", ())]
            lines = [*([str(path)] if path else []), *changes]
            if lines:
                label.setToolTip("\n".join(lines))
                original = getattr(track, "original_path", None)
                if path and path not in detail:
                    location = f"{original} → {path}" if original and original != path else path
                    words += "\n" + location
                if len(changes) > 3:
                    words += "\n" + "\n".join(changes[3:])
            label.set_words(words)
            label.setAccessibleName(words)
            self.tracks_box.addWidget(label)
            label.show()
            if isinstance(track, ActivityTrack) and (link := restores.get(track.operation)):
                stamp = local_stamp(link.at, seconds=False)
                jump = self._related_button(link.operation, words, self.details)
                jump.setText(f"{activity.LINK_RESTORE()} · {stamp} →")
                self.tracks_box.addWidget(jump, 0, Qt.AlignmentFlag.AlignLeft)
        if (total := max(total, len(tracks))) > offset + start + len(shown):
            more = QLabel(msg.ACTIVITY_ROW_MORE(n=total - offset - start - len(shown)))
            more.setObjectName("activityTrack")
            more.setProperty("typeStyle", "caption")
            self.tracks_box.addWidget(more)
        if not shown:
            workflow = self.entry.journal == "workflow" and self.entry.journal not in STEP_JOURNALS
            empty = QLabel(msg.ACTIVITY_ROW_SINGLE() if workflow else "", self.details)
            empty.setObjectName("activityTrack")
            empty.setProperty("typeStyle", "caption")
            empty.setVisible(workflow)
            self.tracks_box.addWidget(empty)

    def _set_journal_caption(
        self, caption: str, *, opened: bool | None = None, name: bool = False
    ) -> None:
        self._journal_caption = caption
        if name:
            self._journal_name = caption
        if self._details is None:
            return
        self.journal_button.setAccessibleName(self._journal_name)
        expanded = self.journal_button.isChecked() if opened is None else opened
        self.journal_button.setText(("▾ " if expanded else "▸ ") + caption)
        set_action_icon(self.journal_button, "caret-down" if expanded else "play", size=14)

    def _show_steps(self, shown: bool) -> None:
        self.steps_box.setVisible(shown)
        self._set_journal_caption(self._journal_caption, opened=shown)

    def _fill_steps(self, steps: Sequence[JournalStep], total: int) -> None:
        while self.details.steps_layout.count():
            item = self.details.steps_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        files = {
            track.operation: track
            for track in self._songs
            if isinstance(track, ActivityTrack) and track.operation
        }
        for step in steps[:200]:
            caption = f"{local_time(step.occurred_at)}  {step_words(step)}"
            if step.cover:
                reason = {
                    "manual": pages.COVER_MANUAL,
                    "missing": pages.COVER_MISSING_REASON,
                    "ranked": pages.COVER_RANKED,
                    "better_quality": pages.COVER_QUALITY,
                    "higher_confidence": pages.COVER_MATCH,
                }.get(step.cover["selection_reason"])
                if reason is not None:
                    caption += " · " + " · ".join(
                        (reason(), step.cover["release_id"], step.cover["payload_sha256"])
                    )
            track = files.get(step.operation_id) or files.get(step.parent)
            if track:
                caption += " · " + track.title
            if path := step.source_path or (track.path if track else None):
                caption += " · " + path
            if (
                self.entry.links
                and is_undo(self.entry)
                and step.recovery_kind == "duplicate_restore"
                and step.event_type in {"STARTED", "COMPLETED"}
                and track
                and track.destination
                and track.destination != "windows_recycle_bin"
            ):
                words = (
                    activity.LINK_CHECKED
                    if step.event_type == "STARTED"
                    else activity.LINK_COMPLETE
                )
                caption = f"✓  {words()} · {local_time(step.occurred_at)}"
            label = _SongLabel(
                "activityJournalStep",
                self.steps_box,
                emphasis="✓" if caption.startswith("✓") else "",
            )
            label.set_words(caption)
            label.setAccessibleName(caption)
            label.setToolTip(f"{step.journal} · {step.operation_id} · {step.event_type}")
            self.details.steps_layout.addWidget(label)
        if total > 200:
            more = QLabel(msg.ACTIVITY_ROW_MORE_STEPS(n=total - 200))
            more.setProperty("typeStyle", "caption")
            self.details.steps_layout.addWidget(more)
        tab = JOURNAL_TABS.get(self.entry.journal)
        if tab is not None:
            self.details.steps_layout.addWidget(
                self._journal_link(tab), 0, Qt.AlignmentFlag.AlignLeft
            )

    def _journal_link(self, tab: str) -> QPushButton:
        link = QPushButton(msg.ACTIVITY_ROW_OPEN_ALL())
        link.setObjectName("activityOpenJournalButton")
        link.setProperty("kind", "quiet")
        link.setProperty("actionIcon", "none")
        link.setToolTip(msg.ACTIVITY_ROW_OPEN_ALL_TIP())
        link.clicked.connect(lambda: self._callbacks.open_journal(tab))
        return link


@dataclass(frozen=True, slots=True)
class _Day:
    """Identify headings by the local day, including a rollover of Today or Yesterday."""

    day: date
    today: date
    caption: str = field(compare=False)


class _RowBlock(QWidget):
    """Up to ``BLOCK_ROWS`` headings and rows of the list.

    0.9.13: when a page is opened, Qt gives every widget on it its look, its place and a show
    event in one turn of the window. With 250 rows that took 0.6 s in 0.9.12, and 1.4 s since a
    row has more to say. So the blocks put their rows away when Activity is left, and stay as
    high as they were. Opened again, the blocks that the view reaches bring their rows back at
    once, and the others in the turns after, one by one. Nothing in view moves."""

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.rows = QWidget(self)
        self.rows.setObjectName("activityBlock")
        self.lines = QVBoxLayout(self.rows)
        self.lines.setContentsMargins(0, 0, 0, 0)
        self.lines.setSpacing(0)
        outer.addWidget(self.rows)
        self.away = False
        # The width that the rows have while they are away.
        self.measured = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if self.away and event.type() == QEvent.Type.LayoutRequest:
            self.keep_room()  # a row got its details, or another button
        return super().eventFilter(watched, event)

    def put_away(self, width: int) -> None:
        """Take the rows, which were measured for this width, out of view."""

        if not self.away:
            self.away = True
            self.measured = width
            self.setFixedHeight(self.height())
            self.rows.hide()
            self.rows.installEventFilter(self)

    def measure(self, width: int) -> None:
        """Measure the rows that are away again, when the list has another width."""

        if self.measured != width:
            self.measured = width
            for line in layout_widgets(self.lines):
                if isinstance(line, ActivityRow):
                    line.fit(width)
            self.keep_room()

    def keep_room(self) -> None:
        """Rows that are away have their places too, and the block is as high as they are."""

        height = self.lines.totalSizeHint().height()
        self.rows.resize(self.measured, height)
        self.lines.activate()
        self.setFixedHeight(height)

    def bring(self, width: int) -> None:
        """The rows come back into view, or will with their page."""

        if not self.away:
            return
        self.measure(width)
        self.away = False
        self.rows.removeEventFilter(self)
        self.setMinimumHeight(0)
        self.setMaximumHeight(16_777_215)  # QWIDGETSIZE_MAX
        self.rows.show()


class _DayHeading(QLabel):
    def __init__(self, day: _Day) -> None:
        super().__init__(day.caption)
        self.day = day
        self.setObjectName("activityDayHeading")
        self.setProperty("typeStyle", "heading")
        self.setAccessibleName(day.caption)


if TYPE_CHECKING:
    from beatneat.ui.earlier_changes_page import EarlierChangesPage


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
        self.earlier_changes: EarlierChangesPage | None = None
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
        self._plan: list[tuple[str, ActivityEntry | _Day]] = []
        self._plan_index = 0
        self._plan_position = 1
        # Where the list was scrolled when the render started (None: leave it), and the value
        # last restored (another scroll since stops the restoring).
        self._plan_scroll: int | None = None
        self._jump: tuple[str, QWidget | None] | None = None
        self._scroll_set: int | None = None
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(0)
        self._render_timer.timeout.connect(self._continue_render)
        # 0.9.13: when the next turn behind another page is due, and from when the window was
        # calm for long enough to build a row.
        self._turn_due = self._calm_from = 0.0
        # 0.8.34 (part SB): the blocks of rows, and how many rows the last one holds.
        self._shelves: list[_RowBlock] = []
        self._block_fill = 0
        self._expanded: set[str] = set()
        # 0.9.1: the first row in view (key, y) and the focus (key, part) to give back while
        # the list is built anew (``_hold_view``).
        self._held_view: tuple[tuple[str, int] | None, tuple[str, str] | None] = (None, None)
        self._anchor_set: int | None = None
        # The focused row's place on the page, and the row that got the focus back.
        self._focus_place: int | None = None
        self._focused_back: str | None = None
        # Whether the reader was looking at the focused row: only then may it move the list.
        self._focus_seen = False
        self._details: dict[str, ActivityDetail] = {}
        self._read_at: datetime | None = None
        self._loaded = False
        self._list_layout_save_failed = False
        self._truncated = False
        # The result of the last action (Revoke, an Undo), shown until the view changes.
        self._notice = ""
        self.notice_revision = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 12)
        layout.setSpacing(12)

        self.pages: QStackedWidget = WorkspaceStack()
        self.pages.setObjectName("activityPages")
        layout.addWidget(self.pages, 1)

        feed_page = QWidget()
        feed_page.setObjectName("activityFeedPage")
        feed_layout = QVBoxLayout(feed_page)
        feed_layout.setContentsMargins(0, 0, 0, 0)
        feed_layout.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.setSpacing(16)
        title = QLabel(msg.NAV_ACTIVITY())
        title.setObjectName("activityTitle")
        title.setAccessibleName(msg.ACTIVITY_WORKSPACE())
        title_row.addWidget(title)
        title_row.addWidget(Aside(inbox_msg.INBOX_NEWEST_FIRST()), 1)
        self.filters = ActivityFilterChips()
        self.filters.filter_changed.connect(lambda _key: self._view_changed(read=True))
        self.search = _Search()
        self.search.setObjectName("activitySearch")
        self.search.setAccessibleName(msg.ACTIVITY_FILTER_SEARCH())
        self.search.setPlaceholderText(activity.FOUND_HINT())
        self.search.setToolTip(msg.ACTIVITY_FILTER_PLACEHOLDER())
        enable_search_clear(self.search)
        self.search.setMinimumWidth(220)
        self.search.textChanged.connect(lambda _text: self._search_changed())
        # The rows are read again once typing pauses.
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_PAUSE_MS)
        self._search_timer.timeout.connect(lambda: self._view_changed(read=True))
        title_row.addWidget(self.search)
        self.journal_button = QPushButton(msg.ACTIVITY_FEED_JOURNAL())
        self.journal_button.setObjectName("activityAllJournalButton")
        self.journal_button.setProperty("actionIcon", "none")
        self.journal_button.setToolTip(msg.ACTIVITY_FEED_JOURNAL_TIP())
        self.journal_button.clicked.connect(lambda: self.show_journal())
        title_row.addWidget(self.journal_button)
        feed_layout.addLayout(title_row)
        # The chips have a row of their own (0.9.13); they wrap where it is narrow.
        feed_layout.addWidget(self.filters)

        self.repair_button = QPushButton(REPAIR_EARLIER())
        self.repair_button.setObjectName("repairEarlierChanges")
        self.repair_button.setProperty("kind", "quiet")
        self.repair_button.setProperty("actionIcon", "none")
        self.repair_button.clicked.connect(callbacks.open_repairs)
        feed_layout.addWidget(self.repair_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.interrupted_banner = QFrame()
        self.interrupted_banner.setObjectName("activityInterruptedBanner")
        self.interrupted_banner.setAccessibleName(msg.ACTIVITY_BANNER_NAME())
        banner = QVBoxLayout(self.interrupted_banner)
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
        actions = WrappingRowLayout()
        actions.setSpacing(12)
        banner.addLayout(actions)
        self.settle_button = QPushButton(msg.ACTIVITY_BANNER_SETTLE())
        self.settle_button.setObjectName("activitySettleButton")
        self.settle_button.setProperty("actionIcon", "none")
        self.settle_button.setToolTip(msg.ACTIVITY_BANNER_SETTLE_TIP())
        self.settle_button.clicked.connect(callbacks.settle_interrupted)
        actions.addWidget(self.settle_button)
        # 0.8.61: each file as it is now, and the user's own resolution (no file changes).
        self.check_button = QPushButton(msg.ACTIVITY_BANNER_RESOLVE())
        self.check_button.setObjectName("activityInterruptedCheckButton")
        self.check_button.setProperty("actionIcon", "none")
        self.check_button.setToolTip(msg.ACTIVITY_BANNER_RESOLVE_TIP())
        self.check_button.clicked.connect(callbacks.check_interrupted)
        actions.addWidget(self.check_button)
        self.review_button = QPushButton(msg.ACTIVITY_BANNER_REVIEW())
        self.review_button.setObjectName("activityInterruptedReviewButton")
        self.review_button.setProperty("actionIcon", "none")
        self.review_button.setToolTip(msg.ACTIVITY_BANNER_REVIEW_TIP())
        self.review_button.clicked.connect(callbacks.open_interrupted_in_review)
        actions.addWidget(self.review_button)
        details = QPushButton(msg.ACTIVITY_BANNER_DETAILS())
        details.setObjectName("activityInterruptedDetailsButton")
        details.setProperty("kind", "quiet")
        details.setProperty("actionIcon", "none")
        details.setToolTip(msg.ACTIVITY_BANNER_DETAILS_TIP())
        details.clicked.connect(lambda: callbacks.open_journal("recovery_attention"))
        actions.addWidget(details)
        self.interrupted_banner.hide()
        feed_layout.addWidget(self.interrupted_banner)

        # 0.8.65 review: the covers approvals saved whose Apply could not write them yet.
        self.saved_covers_banner = QFrame()
        self.saved_covers_banner.setObjectName("activitySavedCoversBanner")
        self.saved_covers_banner.setAccessibleName(msg.ACTIVITY_COVERS_NAME())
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
        self.write_saved_covers_button = QPushButton(msg.ACTIVITY_COVERS_WRITE())
        self.write_saved_covers_button.setObjectName("activityWriteSavedCoversButton")
        # It writes files: amber, and the one structured confirmation follows.
        self.write_saved_covers_button.setProperty("kind", "write")
        self.write_saved_covers_button.setProperty("writeAction", True)
        self.write_saved_covers_button.setProperty("actionIcon", "none")
        self.write_saved_covers_button.setToolTip(msg.ACTIVITY_COVERS_WRITE_TIP())
        self.write_saved_covers_button.clicked.connect(callbacks.write_saved_covers)
        covers_line.addWidget(self.write_saved_covers_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.saved_covers_banner.hide()
        feed_layout.addWidget(self.saved_covers_banner)

        self.lyrics_banner = QFrame()
        self.lyrics_banner.setObjectName("activityLyricsBanner")
        lyrics_line = QVBoxLayout(self.lyrics_banner)
        self.lyrics_file = QLabel()
        self.lyrics_file.setTextFormat(Qt.TextFormat.PlainText)
        self.lyrics_file.setWordWrap(True)
        self.lyrics_file.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.lyrics_banner.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.lyrics_file.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByKeyboard
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        lyrics_line.addWidget(self.lyrics_file)
        self.keep_lyrics = QPushButton(msg.ACTIVITY_LYRICS_KEEP())
        self.keep_lyrics.setAccessibleName(self.keep_lyrics.text())
        self.keep_lyrics.setMinimumHeight(28)
        lyrics_line.addWidget(self.keep_lyrics, 0, Qt.AlignmentFlag.AlignLeft)
        self.lyrics_banner.hide()
        feed_layout.addWidget(self.lyrics_banner)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("activityScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_panel = QFrame()
        self.list_panel.setObjectName("activityList")
        self.list_panel.setAccessibleName(msg.ACTIVITY_FEED_LIST())
        self.list_layout = QVBoxLayout(self.list_panel)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        # The tour's example row (hidden until its stop): first, kept across renders.
        self.sample_row = _sample_row()
        self.sample_row.hide()
        self.list_layout.addWidget(self.sample_row)
        self.list_layout.addStretch(1)
        self.scroll_area.setWidget(self.list_panel)
        self.scroll_area.verticalScrollBar().valueChanged.connect(lambda _: self._follow_view())
        from beatneat.ui.service_task import TaskRunner

        self._inbox_reader = TaskRunner(self)
        self._inbox_reader.succeeded.connect(self._received_runs)
        self._inbox_reader.failed.connect(lambda *_: self._inbox_error())
        self._inbox_history: dict[str, Mapping[str, Any]] = {}
        self._inbox_service: Callable[[], Any] | None = None
        self._inbox_write: Callable[[], bool] = lambda: False
        self.inbox_area = QScrollArea()
        self.inbox_area.setObjectName("activityScroll")
        self.inbox_area.setAccessibleName(inbox_msg.INBOX_RUNS_SHOWN())
        self.inbox_area.setWidgetResizable(True)
        self.inbox_area.setFrameShape(QFrame.Shape.NoFrame)
        self.inbox_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inbox_area.hide()
        self.filters.inbox.toggled.connect(self._show_inbox)
        feed_layout.addWidget(self.inbox_area, 1)
        feed_layout.addWidget(self.scroll_area, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(self._request_page)
        self.pager.page_size_changed.connect(self._change_page_size)
        self.pager.set_state(0, self._page_size, None)
        self.pager.setEnabled(False)
        page_row = QHBoxLayout()
        page_row.addWidget(self.pager, 1)
        feed_layout.addLayout(page_row)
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
        self.status_label = QLabel(msg.ACTIVITY_FEED_READING())
        self.status_label.setObjectName("activityStatus")
        self.status_label.setProperty("typeStyle", "caption")
        self.status_label.setWordWrap(True)
        footer.addWidget(self.status_label, 1)
        # 0.8.59: depth one click away, with a sticky "always show" (like Review's evidence):
        # an opened row shows its verified journal steps at once. Interface state, not a setting.
        self.always_show_journal_checkbox = QCheckBox(msg.ACTIVITY_FEED_ALWAYS())
        self.always_show_journal_checkbox.setObjectName("activityAlwaysShowJournalCheckBox")
        self.always_show_journal_checkbox.setAccessibleName(msg.ACTIVITY_FEED_ALWAYS_NAME())
        self.always_show_journal_checkbox.setToolTip(msg.ACTIVITY_FEED_ALWAYS_TIP())
        self.always_show_journal_checkbox.toggled.connect(self._always_show_journal_toggled)
        page_row.addWidget(self.always_show_journal_checkbox)
        feed_layout.addLayout(footer)
        self.pages.addWidget(feed_page)

        journal_page = QWidget()
        journal_page.setObjectName("activityJournalPage")
        journal_layout = QVBoxLayout(journal_page)
        journal_layout.setContentsMargins(0, 0, 0, 0)
        journal_layout.setSpacing(8)
        back = QPushButton(msg.ACTIVITY_FEED_BACK())
        back.setObjectName("activityBackButton")
        back.setProperty("kind", "quiet")
        back.setProperty("actionIcon", "none")
        back.setAccessibleName(msg.ACTIVITY_FEED_BACK())
        back.clicked.connect(self.show_feed)
        journal_layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        journal_layout.addWidget(journal_view, 1)
        self.journal_view = journal_view
        self.pages.addWidget(journal_page)

    # Pages -----------------------------------------------------------------------------------

    def show_journal(self) -> None:
        self.pages.setCurrentIndex(1)

    def connect_inbox(self, service: Callable[[], Any], writable: Callable[[], bool]) -> None:
        self._inbox_service = service
        self._inbox_write = writable
        self.filters.inbox.show()

    def _inbox_error(self) -> None:
        from beatneat.ui.inbox_look import Words

        self.inbox_area.setWidget(Words(inbox_msg.INBOX_UNREAD()))

    def _load_runs(self, offset: int = 0, folder: str | None = None) -> None:
        service = self._inbox_service
        if service is None:
            return

        def read() -> None:
            from beatneat.ui.inbox_activity import activity_row

            def work(_: Any) -> Any:
                args = {"by_run": True, "limit": 12, "offset": offset, "folder": folder}
                data = service().invoke("library.intake.arrivals.list", args)
                return [activity_row(row) for row in data["items"]], data["total"], offset, folder

            self._inbox_reader.start("history", work)

        self._inbox_reader.replace_when_idle(read)

    def _received_runs(self, phase: str, result: Any) -> None:
        from beatneat.ui.inbox_activity import InboxActivity
        from beatneat.ui.inbox_look import Button, Plain, Words, column, line

        if self._inbox_service is None or not self.filters.inbox.isChecked():
            return
        runs, total, offset, folder = result
        additions = (
            [r for r in self._inbox_history.values() if "addition_id" in r]
            if not offset and not folder
            else []
        )
        if not runs and not additions and not offset:
            self.inbox_area.setWidget(Words(inbox_msg.INBOX_NO_RUNS()))
            return
        view = InboxActivity([*additions, *runs], self._inbox_service, writable=self._inbox_write)
        items = column(view)
        if offset or offset + len(runs) < total:
            newer = Button(
                inbox_msg.INBOX_NEWER_RUNS(), lambda: self._load_runs(offset - 12, folder)
            )
            newer.setEnabled(offset > 0)
            older = Button(
                inbox_msg.INBOX_OLDER_RUNS(), lambda: self._load_runs(offset + 12, folder)
            )
            older.setEnabled(offset + len(runs) < total)
            items.addLayout(line(newer, 1, older))
        self.inbox_area.setWidget(Plain(items))

    def show_inbox_runs(
        self,
        runs: Sequence[Mapping[str, Any]],
        service: Callable[[], Any],
        *,
        writable: Callable[[], bool],
    ) -> None:
        from beatneat.ui.inbox_page import InboxActivity

        if runs and runs[0].get("history"):
            self.connect_inbox(service, writable)
            self.filters.inbox.setChecked(True)
            self._load_runs(folder=str(runs[0]["folder"]))
            self.show_feed()
            return
        if not runs and not self._inbox_history:
            self.show_feed()
            return
        # Newest first, as in the feed: what was just reported stands on top and open.
        news = {item["run_id"]: item for item in runs}
        self._inbox_history = news | {
            key: item for key, item in self._inbox_history.items() if key not in news
        }
        self.inbox_area.setWidget(
            InboxActivity(list(self._inbox_history.values()), service, writable=writable)
        )
        self.filters.inbox.show()
        self.filters.inbox.setChecked(True)
        self._inbox_reader.discard()
        self.show_feed()

    def _show_inbox(self, shown: bool) -> None:
        """The runs of the Inbox in the place of the feed, and back."""

        self.inbox_area.setVisible(shown)
        if shown:
            self._load_runs()
        else:
            self._inbox_reader.discard()
        for part in (
            self.scroll_area,
            self.pager,
            self.status_label,
            self.always_show_journal_checkbox,
        ):
            part.setVisible(not shown)
        self.search.setEnabled(not shown)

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
        in_place: bool = False,
    ) -> None:
        """``in_place`` (0.8.69): the page is being read while rows it did not ask for arrive;
        only what differs is built, and what the reader sees stays where it is."""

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
            self.notice_revision += 1
            self.status_label.setToolTip("")
        self._truncated = truncated
        present = {entry.key for entry in self._entries}
        self._details = {key: detail for key, detail in self._details.items() if key in present}
        if not (in_place and self._update_rows()):
            if in_place:
                self._hold_view()
            self._render()

    def shows(self, entries: Sequence[ActivityEntry], total_rows: int | None, offset: int) -> bool:
        """0.8.69: whether the page already shows exactly these rows."""

        return (
            self._entries == tuple(entries)
            and self._total_rows == total_rows
            and self._loaded_page == (offset // self._page_size, self._page_size)
        )

    def carry_open_rows(self, entries: Sequence[ActivityEntry]) -> None:
        """0.8.69: before rows read again by themselves replace the rows shown, a row that is
        open stays open although a newer change joined it: such a row is named after its newest
        change, so its name follows."""

        kept = {entry.key for entry in entries}
        for old in self._entries:
            if old.key in self._expanded and old.key not in kept:
                changes = set(old.operation_ids)
                follower = next((e for e in entries if changes.intersection(e.operation_ids)), None)
                if follower is not None:
                    self._expanded.add(follower.key)

    def read_details_again(self) -> None:
        """0.8.69: something changed elsewhere: forget the details read, and read those of the
        open rows again; a row keeps the ones it shows until the new ones are there."""

        for entry in self._entries:
            if entry.key not in self._details:
                continue
            if entry.key in self._expanded:
                self._callbacks.load_detail(entry)
            else:
                self.forget_detail(entry.key)

    def focused_row(self) -> str | None:
        """0.8.69: the key of the row that holds the keyboard focus."""

        widget = QApplication.focusWidget()
        while widget is not None and widget is not self:
            if isinstance(widget, ActivityRow):
                return widget.entry.key
            widget = widget.parentWidget()
        return None

    def set_undo_state(self, state: UndoState) -> None:
        # 0.8.33: each row built follows the state in place; the rows still to be built take it.
        self._undo = state
        for row in self._rows.values():
            row.apply_undo(state)

    def set_detail(self, key: str, detail: ActivityDetail) -> None:
        self._details[key] = detail
        row = self._rows.get(key)
        if row is not None and row._detail != detail:  # 0.8.69: the same ones stay as they are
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
        self.show_notice(msg.ACTIVITY_FEED_READ_ERROR())
        self.status_label.setToolTip(detail[:500])

    def set_list_layout_save_failed(self, failed: bool) -> None:
        self._list_layout_save_failed = failed
        count = self._total_rows if self._total_rows is not None else len(self._matching_entries())
        self.status_label.setText(self._status_text(count))

    def show_notice(self, text: str) -> None:
        """Say what the last action did (a Revoke, an Undo) until the view changes."""

        self._notice = text
        self.notice_revision += 1
        self.status_label.setText(text)

    def _search_changed(self) -> None:
        # The rows read so far are narrowed at once; the read follows when typing pauses.
        self._view_changed(read=False)
        self._search_timer.start()

    def _view_changed(self, *, read: bool) -> None:
        self._notice = ""
        self.notice_revision += 1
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
        self._shelves = []
        self._block_fill = 0

    def _render(self) -> None:
        scroll = self.scroll_area.verticalScrollBar().value()
        self._render_timer.stop()
        self._jump = None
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
        self._plan = self._rows_planned(shown)
        self._plan_index = 0
        self._plan_position = 1
        self._plan_scroll = scroll
        self._scroll_set = None
        self.list_layout.setStretch(self.list_layout.count() - 1, int(bool(shown)))
        if not shown:
            empty = QLabel(self._empty_text())
            empty.setObjectName("activityEmpty")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            self.list_layout.insertWidget(1, empty, 1)
        self.pager.set_state(self._page, self._page_size, count if self._loaded else None)
        self.pager.setEnabled(self._loaded)
        self.status_label.setText(self._status_text(count))
        self._build_rows(RENDER_BUDGET_MS if self.incremental else None)

    @staticmethod
    def _rows_planned(shown: Sequence[ActivityEntry]) -> list[tuple[str, ActivityEntry | _Day]]:
        """The headings and rows of the list, in order."""

        plan: list[tuple[str, ActivityEntry | _Day]] = []
        today = datetime.now(UTC)
        for label, day_entries in group_by_day(
            shown, today=today, to_local=lambda moment: moment.astimezone()
        ):
            if viewing_draft():
                from beatneat.ui.home_activity import day_label

                label = day_label(day_entries[0].at, today)
            day = _Day(day_entries[0].at.astimezone().date(), today.astimezone().date(), label)
            plan.append(("heading", day))
            plan.extend(("entry", entry) for entry in day_entries)
        return plan

    def _update_rows(self) -> bool:
        """0.8.69: change only the headings and rows that differ. Every other row keeps its
        widget (an open row, a selection, the keyboard focus), and the first row in view stays
        where it is. False when the list has to be built anew: nothing is shown yet, the rows
        aren't laid out as this expects (0.9.1: checked before any widget changes), or more rows
        are new than can be built in one go without the window standing still."""

        if self.rendering() or not self._rows or self._total_rows is None:
            return False
        plan = self._rows_planned(self._matching_entries())
        shown: list[QWidget] = []
        column: dict[int, QVBoxLayout] = {}
        for shelf in self._shelves:
            for widget in layout_widgets(shelf.lines):
                shown.append(widget)
                column[id(widget)] = shelf.lines
        if any(id(row) not in column for row in self._rows.values()):
            return False

        def what(widget: QWidget) -> tuple[str, object]:
            if isinstance(widget, ActivityRow):
                return ("entry", widget.entry)
            if isinstance(widget, _DayHeading):
                return ("heading", widget.day)
            return ("other", None)

        # Both lists are newest first, so what stays is in the same order in both.
        kept: dict[int, QWidget] = {}
        position = 0
        for widget in shown:
            found = next((i for i in range(position, len(plan)) if plan[i] == what(widget)), None)
            if found is not None:
                kept[found] = widget
                position = found + 1
        new = sum(kind == "entry" for i, (kind, _value) in enumerate(plan) if i not in kept)
        if not any(isinstance(widget, ActivityRow) for widget in kept.values()):
            return False
        if new > ROWS_AT_ONCE:
            return False

        bar = self.scroll_area.verticalScrollBar()
        anchor = self._first_row_in_view() if bar.value() > 0 else None
        before = self._y_in_view(anchor) if anchor is not None else 0
        focus = self._focus_target()
        first_row = next(w for w in shown if isinstance(w, ActivityRow))
        lead = first_row.previousInFocusChain()

        staying = {id(widget) for widget in kept.values()}
        for widget in shown:
            if id(widget) not in staying:
                column[id(widget)].removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        rows: dict[str, ActivityRow] = {}
        first = next(iter(kept.values()))
        previous: QWidget | None = None
        for index, (_kind, value) in enumerate(plan):
            current = kept.get(index)
            if current is None:
                current = (
                    self._entry_row(value)
                    if isinstance(value, ActivityEntry)
                    else _DayHeading(value)
                )
                beside = previous if previous is not None else first
                place = column[id(beside)]
                place.insertWidget(place.indexOf(beside) + (previous is not None), current)
                column[id(current)] = place
                current.show()  # a layout leaves a widget out until it is shown
            if isinstance(current, ActivityRow):
                current.apply_undo(self._undo)
                rows[current.entry.key] = current
            previous = current
        self._rows = rows
        self._plan, self._plan_index = plan, len(plan)
        self._plan_scroll = None
        self.pager.set_state(self._page, self._page_size, self._total_rows)
        self.status_label.setText(self._status_text(self._total_rows))
        if new and lead is not None:
            self._follow_visible_order(lead)
        if focus is not None and self.focused_row() != focus[0]:
            self._give_focus(*focus)  # its row was built anew
        if anchor is not None:
            self._settle_layout()
            bar.setValue(bar.value() + self._y_in_view(anchor) - before)
        return True

    def _follow_visible_order(self, lead: QWidget) -> None:
        """0.9.1: a row put into the list comes last in Qt's focus chain, and Qt moves a row
        without its buttons. So each row and its parts follow ``lead`` (what came before the
        first row) in the order of the list."""

        chain: list[QWidget] = [lead]
        for row in self._rows.values():
            chain.append(row)
            part = row.nextInFocusChain()
            while part is not None and part is not row and row.isAncestorOf(part):
                if part.focusPolicy() & Qt.FocusPolicy.TabFocus:
                    chain.append(part)
                part = part.nextInFocusChain()
        for earlier, later in pairwise(chain):
            QWidget.setTabOrder(earlier, later)

    def _first_row_in_view(self) -> ActivityRow | None:
        viewport = self.scroll_area.viewport()
        return next(
            (
                row
                for row in self._rows.values()
                if row.isVisible() and row.mapTo(viewport, QPoint(0, row.height())).y() > 0
            ),
            None,
        )

    def _in_view(self, widget: QWidget) -> bool:
        y = self._y_in_view(widget)
        return y + widget.height() > 0 and y < self.scroll_area.viewport().height()

    def _y_in_view(self, widget: QWidget) -> int:
        return widget.mapTo(self.scroll_area.viewport(), QPoint(0, 0)).y()

    def _focus_target(self) -> tuple[str, str] | None:
        """The row holding the keyboard focus, and the name of its part that holds it."""

        key = self.focused_row()
        if key is None:
            return None
        widget = QApplication.focusWidget()
        return key, widget.objectName() if widget is not None else ""

    def _give_focus(self, key: str, name: str) -> bool:
        row = self._rows.get(key)
        if row is None:
            return False
        self._bring_row(row)
        part = row.findChild(QWidget, name) if name and name != row.objectName() else None
        (part if part is not None and not part.isHidden() else row).setFocus(
            Qt.FocusReason.OtherFocusReason
        )
        return True

    def _hold_view(self) -> None:
        """0.9.1: before the list is built anew while it is being read, remember the first row
        in view, where it is, and the keyboard focus. Each turn of the drawing timer gives them
        back once their rows are built (``_view_back``): the window never builds them at once."""

        bar = self.scroll_area.verticalScrollBar()
        anchor = self._first_row_in_view() if bar.value() > 0 else None
        focus = self._focus_target()
        self._held_view = (
            (anchor.entry.key, self._y_in_view(anchor)) if anchor is not None else None,
            focus,
        )
        self._anchor_set = None
        self._focus_place = list(self._rows).index(focus[0]) if focus is not None else None
        self._focus_seen = focus is not None and self._in_view(self._rows[focus[0]])

    def _view_back(self) -> None:
        anchor, focus = self._held_view
        bar = self.scroll_area.verticalScrollBar()
        if anchor is not None and self._anchor_set is not None and bar.value() != self._anchor_set:
            anchor = None  # scrolled since: the person decides
            self._focus_seen = False
        if anchor is not None and anchor[0] in self._rows:
            # Again each turn: the rows below it make the room the scroll bar needs.
            self._settle_layout()
            bar.setValue(bar.value() + self._y_in_view(self._rows[anchor[0]]) - anchor[1])
            self._plan_scroll = None  # the reader's row decides from now on
            self._anchor_set = bar.value()
        if focus is not None and self._give_focus(*focus):
            self._focused_back = focus[0]
            focus = None
        if not self.rendering():
            if focus is not None and self._rows and self._focus_place is not None:
                # Its row moved on to the next page (or went): the row now at its place, the
                # last one left at the end of the page, takes the focus.
                rows = list(self._rows)
                self._focused_back = rows[min(self._focus_place, len(rows) - 1)]
                self._give_focus(self._focused_back, focus[1])
            shown = self._rows.get(self._focused_back or "")
            if shown is not None and self._focus_seen:
                self._settle_layout()
                self.scroll_area.ensureWidgetVisible(shown, 0, 0)  # it stays in view
            anchor = focus = None
            self._focused_back = self._focus_place = None
        if anchor is None:
            self._anchor_set = None
        self._held_view = (anchor, focus)

    def _settle_layout(self) -> None:
        """Give the rows their places now, not on the next turn of the event loop."""

        for shelf in self._shelves:
            if shelf.away:
                shelf.keep_room()
                continue
            shelf.lines.activate()
            if (outer := shelf.layout()) is not None:
                outer.activate()
        self.list_layout.activate()
        content = self.scroll_area.widget()
        if content is not None:
            QApplication.sendEvent(content, QEvent(QEvent.Type.LayoutRequest))
        QApplication.sendEvent(self.scroll_area, QEvent(QEvent.Type.LayoutRequest))

    def rendering(self) -> bool:
        """0.8.33: rows of the last render are still to be built (``incremental``)."""

        return self._plan_index < len(self._plan)

    def finish_render(self, until_key: str | None = None) -> None:
        """Build the rows still to be built now (up to and including ``until_key``'s row)."""

        self._build_rows(None, until_key=until_key)

    def _continue_render(self) -> None:
        """One turn of the window: the next block that is away, or the next rows."""

        if not self.isVisible():
            self._render_behind()
        elif (shelf := self._next_away()) is not None:
            self._bring(shelf)
            self._render_on()
        else:
            self._build_rows(RENDER_BUDGET_MS)

    def _render_behind(self) -> None:
        """One row behind another page, unless the window has something else to do. Or one block
        that the scroll bar made narrower."""

        now = time.perf_counter()
        if (now - self._turn_due) * 1000 > BEHIND_LATE_MS:
            self._calm_from = now + BEHIND_CALM_S
        if now >= self._calm_from:
            if (shelf := self._unmeasured()) is not None:
                shelf.measure(self.list_panel.width())
            else:
                self._build_rows(0.0)
            self._settle_layout()  # Qt does it by itself only for what shows
        self._render_on()

    def _unmeasured(self) -> _RowBlock | None:
        width = self.list_panel.width()
        return next((s for s in self._shelves if s.away and s.measured != width), None)

    def _build_rows(self, budget_ms: float | None, *, until_key: str | None = None) -> None:
        started = time.perf_counter()
        plan = self._plan
        while self._plan_index < len(plan):
            _, value = plan[self._plan_index]
            self._plan_index += 1
            if isinstance(value, _Day):
                self._place(_DayHeading(value))
                continue
            entry = value
            if ready := self._rows.pop(entry.key, None):
                # A link built just this row early. Move it into sequence without
                # rebuilding its details or losing its expanded state.
                self._place(ready)
                self._rows[entry.key] = ready
                self._bring_row(ready)
            else:
                ready = self._entry_row(entry, self._place)
            if self.incremental and not self.isVisible():
                # Nothing is left to do for this row when the page is opened.
                shelf = self._shelves[-1]
                ready.fit(shelf.measured if shelf.away else self.list_panel.width())
                if shelf.away:
                    shelf.keep_room()
            if until_key is not None and entry.key == until_key:
                break
            if budget_ms is not None and (time.perf_counter() - started) * 1000 >= budget_ms:
                break
        self._restore_scroll()
        if self._held_view != (None, None):
            self._view_back()
        if self._jump and (row := self._rows.get(self._jump[0])) is not None:
            _, previous_focus = self._jump
            self._jump = None
            if QApplication.focusWidget() is previous_focus:
                self._reveal(row)
        self._render_on()

    def _render_on(self) -> None:
        """Go on in the next turn of the window, and behind another page after a pause."""

        if self.isVisible():
            if self.rendering() or self._next_away() is not None:
                self._render_timer.start(0)
        elif self.rendering() or self._unmeasured() is not None:
            self._turn_due = time.perf_counter() + BEHIND_PAUSE_MS / 1000
            self._render_timer.start(BEHIND_PAUSE_MS)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._follow_view()
        self._render_on()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if event.spontaneous():  # the window went to the task bar
            return
        if self.incremental:
            focus = self.focusWidget()
            for shelf in self._shelves:
                if focus is None or not shelf.isAncestorOf(focus):
                    shelf.put_away(shelf.width())
        self._calm_from = time.perf_counter() + BEHIND_CALM_S
        self._render_on()

    # Blocks that are away --------------------------------------------------------------------

    def _from_view(self, shelf: _RowBlock) -> int:
        """How far the block is from what the view shows (up to 0: it is in view)."""

        top = self.scroll_area.verticalScrollBar().value()
        below = shelf.y() - top - self.scroll_area.viewport().height()
        return max(below, top - shelf.y() - shelf.height())

    def _reached(self, shelf: _RowBlock) -> bool:
        return self._from_view(shelf) <= 0

    def _next_away(self) -> _RowBlock | None:
        return min(
            (shelf for shelf in self._shelves if shelf.away), key=self._from_view, default=None
        )

    def _bring(self, shelf: _RowBlock) -> None:
        """Bring the rows of a block back. What the view shows stays where it is, also when the
        rows above it need another height because the window's width changed meanwhile."""

        bar = self.scroll_area.verticalScrollBar()
        height = shelf.height()
        above = shelf.y() + height <= bar.value()
        shelf.bring(self.list_panel.width())
        if above and (more := shelf.lines.totalSizeHint().height() - height):
            self._settle_layout()
            bar.setValue(bar.value() + more)

    def _bring_row(self, row: QWidget) -> None:
        """A row that gets the keyboard focus, or that a link leads to, comes back at once."""

        for shelf in self._shelves:
            if shelf.away and shelf.isAncestorOf(row):
                self._bring(shelf)

    def _follow_view(self) -> None:
        """What is scrolled into view shows its rows before it is painted."""

        if self.isVisible():
            for shelf in self._shelves:
                if shelf.away and self._reached(shelf):
                    self._bring(shelf)

    def focusNextPrevChild(self, next_: bool) -> bool:
        """Tab and Shift+Tab also reach the rows of the next block while it is away."""

        focus = QApplication.focusWidget()
        for place, shelf in enumerate(self._shelves):
            if focus is not None and shelf.isAncestorOf(focus):
                for beside in self._shelves[max(0, place - 1) : place + 2]:
                    self._bring(beside)
        return super().focusNextPrevChild(next_)

    def _entry_row(
        self, entry: ActivityEntry, place: Callable[[QWidget], None] | None = None
    ) -> ActivityRow:
        """One row with what is known of it; ``place`` puts it into the list before its
        details are filled in."""

        # While the worker reads a new query, never show the last query's song or link.
        query = self.read_spec()[1] or ""
        if entry.matched_query != query and (entry.matched_query or entry.count > 1):
            entry = replace(entry, matched_query=query, match=None)
        row = ActivityRow(entry, self._callbacks, self._undo)
        row.always_show_journal = self.always_show_journal_checkbox.isChecked()
        row.expanded_changed.connect(
            lambda expanded, key=entry.key: self._remember_expanded(key, expanded)
        )
        if place is not None:
            place(row)
        self._rows[entry.key] = row
        if self.row_menu_hook is not None:
            self.row_menu_hook(row)
        detail = self._details.get(entry.key)
        if detail is not None:
            row.set_detail(detail)
            row._detail_requested = True
        if entry.key in self._expanded:
            row.set_expanded(True)
        return row

    def _place(self, widget: QWidget) -> None:
        """Add a heading or a row at the end of the rows built so far: in the last block, or
        in a new block when that one is full (0.8.34, ``BLOCK_ROWS``)."""

        if not self._shelves or self._block_fill >= BLOCK_ROWS:
            shelf = _RowBlock()
            self.list_layout.insertWidget(self._plan_position, shelf)
            shelf.show()  # 0.9.1: counted in the list's height now, not a turn later
            self._plan_position += 1
            self._shelves.append(shelf)
            self._block_fill = 0
            if self.incremental and not self.isVisible():
                shelf.put_away(self.list_panel.width())
        self._shelves[-1].lines.addWidget(widget)
        widget.show()  # 0.9.1: as the block; the scroll bar's range follows the rows built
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
            return msg.ACTIVITY_FEED_READING()
        if self.search.text().strip():
            return msg.ACTIVITY_FEED_NO_MATCH()
        if self.filters.current() != "everything":
            return msg.ACTIVITY_FEED_NO_KIND()
        return msg.ACTIVITY_FEED_EMPTY()

    def _status_text(self, matching: int) -> str:
        if self._notice:
            return self._notice
        if self._list_layout_save_failed:
            return msg.ACTIVITY_FEED_LAYOUT_ERROR()
        if not self._loaded:
            return msg.ACTIVITY_FEED_READING()
        parts = [msg.ACTIVITY_FEED_ROWS(), msg.ACTIVITY_FEED_LOCAL()]
        if self._total_rows is not None:
            parts.insert(1, msg.ACTIVITY_FEED_MATCHING(n=matching))
        elif self._truncated:
            parts.insert(1, msg.ACTIVITY_FEED_NEWEST(n=matching))
        if self._truncated:
            parts.append(msg.ACTIVITY_FEED_OLDER())
        return msg.ACTIVITY_FEED_UNDO(summary=" · ".join(parts))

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
            self._render()
        self._jump = None
        self._expanded.add(entry.key)
        if self._total_rows is None:
            page = self._matching_entries().index(entry) // self._page_size
            if page != self._page:
                self._show_page(page)
        if row := self._rows.get(entry.key):
            self._reveal(row)
            return True
        if self.rendering():
            # Build only the requested row now. New blocks go before it until
            # the incremental render reaches its place in the list.
            def ahead(row: QWidget) -> None:
                self.list_layout.insertWidget(self.list_layout.count() - 1, row)
                row.show()

            self._entry_row(entry, ahead)
            self._jump = entry.key, QApplication.focusWidget()
            return True
        return False

    def _reveal(self, row: ActivityRow) -> None:
        self._bring_row(row)
        row.set_expanded(True)
        self._plan_scroll = None
        self.scroll_area.ensureWidgetVisible(row, 0, 40)
        row.setFocus(Qt.FocusReason.OtherFocusReason)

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
        self.saved_covers_title.setText(msg.ACTIVITY_COVERS_WAITING(n=count))
        shown = ", ".join(names[:3])
        if count > 3:
            shown = msg.ACTIVITY_COVERS_MORE(names=shown, n=count - 3)
        self.saved_covers_text.setText(msg.ACTIVITY_COVERS_DETAIL(names=shown))
        self.saved_covers_banner.show()

    def set_interrupted(self, summary: InterruptedSummary | None) -> None:
        if summary is None or summary.total <= 0:
            self.interrupted_banner.hide()
            return
        self.interrupted_title.setText(summary.sentence)
        self.interrupted_text.setText(summary.detail)
        self.settle_button.setVisible(summary.can_settle)
        self.check_button.setVisible(summary.can_check)
        self.review_button.setVisible(summary.can_review)
        self.interrupted_banner.show()


def _sample_row() -> ActivityRow:
    """An example "Wrote 3 tracks" row for the tour: every action connected to nothing."""

    now = datetime.now(UTC)
    entry = ActivityEntry(
        key="sample:activity",
        kind="write",
        filters=("file_changes",),
        title=msg.ACTIVITY_SAMPLE_TITLE(),
        detail=msg.ACTIVITY_SAMPLE_DETAIL(),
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
        row.action_button.setToolTip(msg.ACTIVITY_SAMPLE_UNDO())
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
