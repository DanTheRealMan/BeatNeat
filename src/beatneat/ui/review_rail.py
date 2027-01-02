"""Review's header and filters (0.8.58).

* :class:`ReviewStateSegment`: the title row's state segment with counts (To decide, Approved,
  Applied, Kept, Skipped). At most one is chosen; choosing the chosen one again shows every
  state ("all"). It replaced the All, To decide, Approved and Applied chips.
* :class:`ReviewDecidedProgress`: the slim progress line, "37 of 214 decided · about 20 min" (the
  time from the approval pace Home shows, ``application.review_pace``).
* :class:`ReviewFiltersRail`: the filters rail on the left, each entry with its live count
  (``ui/review_facets.py``), and the other lists (damaged files, your decisions, the inbox).
  0.9.11: an entry with nothing in the whole list is left out; Show all filters brings it back.
* :class:`ReviewFilterChipRow`: the chips above the list that mirror the rail's choices, each
  with ✕ to remove it.

Widgets only: the queue controller filters and counts; every colour is a theme token
(``ui/review_theme.py``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from math import ceil
from typing import Final

from PySide6.QtCore import QPointF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QPainter, QPaintEvent, QPen, QPolygonF, QResizeEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.review_pace import BulkReviewPace
from beatneat.messages import display_number
from beatneat.ui import messages_review
from beatneat.ui import review_messages as words
from beatneat.ui.review_facets import GROUPS, Facet
from beatneat.ui.review_labels import facet_label, group_label
from beatneat.ui.tool_choices import ResponsiveChoice
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.wrapping_row import WrappingRowLayout

# The state segment, in order: (key, label, what it shows).
_STATE_MESSAGES: Final = (
    ("decide", words.STATE_DECIDE, words.TIP_DECIDE),
    ("approved", words.STATE_APPROVED, words.TIP_APPROVED),
    ("applied", words.STATE_APPLIED, words.TIP_APPLIED),
    ("kept", words.STATE_KEPT, words.TIP_KEPT),
    ("skipped", words.STATE_SKIPPED, words.TIP_SKIPPED),
)
# Saved-view definitions and the default search index use the stable English source.
STATE_SEGMENTS: Final[tuple[tuple[str, str, str], ...]] = tuple(
    (key, title.text, hint.text) for key, title, hint in _STATE_MESSAGES
)
# The width of the filters rail (the design's 220 px), and of its boxes: the scroll bar has its own
# room beside them, so nothing moves when it comes or goes.
RAIL_WIDTH: Final = 220
RAIL_BOX_WIDTH: Final = 204
# Its width where it stands alone: the Filters button of a narrow window opens it.
RAIL_ALONE_WIDTH: Final = 360
# The entries with rules of their own: a setting offers the first, the second is a list.
_LETTERS: Final = "issue:letters"
_DAMAGED: Final = "list:damaged"
# One entry at Medium text: a line of words and 4 px above and below it, or a little more.
_ENTRY_HEIGHT: Final = 26
# The other lists the rail opens: (key, label, what it lists).
_LIST_MESSAGES: Final = (
    (
        "damaged",
        words.QUEUE_DAMAGED,
        "Every damaged source kept for manual review, with or without a proposal; never written "
        "automatically.",
    ),
    (
        "decisions",
        words.HOME_DECISIONS,
        "The decisions you recorded for tracks (keep, hold, your values, a chosen or rejected "
        "release, a cover), stale first: revoke, reconcile, open the track.",
    ),
    ("inbox", words.QUEUE_INTAKE, messages_review.INBOX_HINT.text),
)


OTHER_LISTS: Final[tuple[tuple[str, str, str], ...]] = tuple(
    (key, label.text, tip) for key, label, tip in _LIST_MESSAGES
)


def state_label(key: str) -> str:
    if key == "all":
        return words.QUEUE_ALL()
    return next(title() for name, title, _tip in _STATE_MESSAGES if key == name)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


class ReviewStateSegment(ResponsiveChoice):
    """The state segment: at most one state chosen ("all" when none), each with its count.

    Kept for the controllers that drove the state chips: ``filter_changed``, ``set_current``,
    ``current``, ``set_counts`` and ``buttons``."""

    filter_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(words.RAIL_STATE(), lines=1, gap=0, parent=parent)
        self.reset_label = words.RAIL_ALL()
        self.setObjectName("reviewStateSegment")
        self.setAccessibleName("Show proposals by state")
        self.setToolTip("Choose a state; choose it again to show every proposal.")
        layout = self.row_layout
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(False)
        self.buttons: dict[str, QPushButton] = {}
        self._labels = {key: label() for key, label, _tip in _STATE_MESSAGES}
        last = len(STATE_SEGMENTS) - 1
        for position, (key, _title, tooltip) in enumerate(_STATE_MESSAGES):
            button = QPushButton(self._labels[key])
            button.setObjectName(f"reviewSegment_{key}")
            button.setProperty("reviewSegment", True)
            button.setProperty(
                "segmentPosition",
                "first" if position == 0 else "last" if position == last else "middle",
            )
            button.setProperty("actionIcon", "none")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(words.TIP_RESET(tip=tooltip()))
            self._group.addButton(button)
            layout.addWidget(button)
            self.buttons[key] = button
            button.clicked.connect(lambda checked=False, value=key: self._clicked(value, checked))
        self._current = "all"

    def minimumSizeHint(self) -> QSize:
        # The wrapping title row can move us down. Reserve the whole compact selection
        # before it takes width away, even while the buttons are still showing.
        hint = super().minimumSizeHint()
        metrics = self.menu.fontMetrics()
        labels = [self.reset_label, *(button.text() for button in self.buttons.values())]
        longest = max(metrics.horizontalAdvance(text) for text in labels)
        padding = 3 * metrics.height()
        hint.setWidth(self.caption.sizeHint().width() + longest + padding)
        return hint

    def _clicked(self, key: str, checked: bool) -> None:
        chosen = key if checked else "all"
        self.set_current(chosen)
        self.filter_changed.emit(chosen)

    def set_counts(self, counts: Mapping[str, int]) -> None:
        """Each state's count: ``counts[key]`` or ``counts["state:" + key]``."""

        self.prefer_menu = True
        for key, button in self.buttons.items():
            raw = counts.get(f"state:{key}", counts.get(key, 0))
            count = max(0, int(raw or 0))
            if count:
                self.prefer_menu = False
            button.setText(words.STATE_NUMBER(word=self._labels[key], count=count))
            button.setAccessibleName(words.STATE_A11Y(word=self._labels[key], count=count))
        self.adapt()

    def set_current(self, key: str) -> None:
        """Choose ``key`` (``all``: none)."""

        self._current = key if key in self.buttons else "all"
        for name, button in self.buttons.items():
            wanted = name == self._current
            if button.isChecked() != wanted:
                button.blockSignals(True)
                button.setChecked(wanted)
                button.blockSignals(False)
        self.adapt()

    def current(self) -> str:
        return self._current


def _duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes:,} min" if minutes < 120 else f"{minutes // 60:,} h {minutes % 60} min"


def bulk_seconds(left: int, pace: BulkReviewPace) -> float:
    """The time ``left`` decisions take in bulk actions of your usual size, at your bulk pace."""

    return ceil(left / max(1, pace.decisions_per_batch)) * pace.seconds_per_batch


class ReviewDecidedProgress(QWidget):
    """ "37 of 214 decided · about 20 min · 3 min in bulk" over a slim bar: the time left at
    your pace one at a time and, where a bulk action applies (two or more left), at your bulk
    pace (0.8.58: the two figures Home shows)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewDecidedProgress")
        self.setAccessibleName(words.QUEUE_PROGRESS())
        self.setMinimumWidth(180)
        self.setMaximumWidth(280)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.decided_label = QLabel("")
        self.decided_label.setObjectName("reviewDecidedLabel")
        self.decided_label.setProperty("typeStyle", "caption")
        line.addWidget(self.decided_label, 1)
        self.time_label = QLabel("")
        self.time_label.setObjectName("reviewTimeLeftLabel")
        self.time_label.setProperty("typeStyle", "caption")
        line.addWidget(self.time_label)
        layout.addLayout(line)
        self.bar = QProgressBar()
        self.bar.setObjectName("reviewDecidedBar")
        self.bar.setAccessibleName(words.QUEUE_PROGRESS())
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        layout.addWidget(self.bar)
        self.set_progress(0, 0, None)

    def set_progress(
        self,
        decided: int,
        total: int,
        seconds_per_decision: float | None,
        bulk: BulkReviewPace | None = None,
    ) -> None:
        """``decided`` of ``total``; ``seconds_per_decision``: your pace one at a time, ``bulk``:
        your bulk pace (each None: not known, or Home's approval pace is turned off)."""

        decided = max(0, min(int(decided), int(total)))
        total = max(0, int(total))
        self.decided_label.setText(words.DECIDED(count=decided, total=total))
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(decided)
        left = total - decided
        # A bulk action needs two or more rows.
        in_bulk = bulk if left >= 2 else None
        parts: list[str] = []
        if seconds_per_decision is not None and left > 0:
            parts.append(words.QUEUE_ABOUT(time=_duration(left * seconds_per_decision)))
        if in_bulk is not None:
            bulk_text = words.HOME_BULK_TIME(time=_duration(bulk_seconds(left, in_bulk)))
            parts.append(bulk_text if parts else words.QUEUE_ABOUT(time=bulk_text))
        minutes_text = " · ".join(parts)
        self.time_label.setText(minutes_text)
        self.time_label.setVisible(bool(minutes_text))
        paces = []
        if seconds_per_decision is not None:
            paces.append(f"about {max(1, round(seconds_per_decision))} s a decision one at a time")
        if bulk is not None:
            paces.append(
                f"about {max(1, round(bulk.seconds_per_batch))} s per bulk action of "
                f"{bulk.decisions_per_batch:,}"
            )
        pace = (
            f" The time left uses your approval pace as Home shows it: {' and '.join(paces)}."
            if paces
            else " The time left shows once Home knows your approval pace (Settings > "
            "Appearance > Home)."
        )
        self.setToolTip(
            f"{decided:,} of {total:,} proposals are approved or applied; {left:,} wait for a "
            f"decision.{pace}"
        )
        self.setAccessibleDescription(self.toolTip())


class _RailButton(QPushButton):
    """Use the wrapped label's height, including when the font changes."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(_ENTRY_HEIGHT)
        self.setProperty("actionIcon", "none")
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def sizeHint(self) -> QSize:
        layout = self.layout()
        return layout.sizeHint() if layout else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return QSize(0, _ENTRY_HEIGHT)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)


class _RailMark(QLabel):
    """A small sign beside the words: chosen, open or folded. It is drawn in the style sheet's
    colour, so it needs no glyph of the font."""

    _LINES: Final[Mapping[str, tuple[tuple[float, float], ...]]] = {
        "chosen": ((1.5, 5.8), (4.3, 8.6), (9.5, 2.6)),
        "open": ((1.5, 3.5), (5.5, 7.5), (9.5, 3.5)),
        "folded": ((3.5, 1.5), (7.5, 5.5), (3.5, 9.5)),
    }

    def __init__(self, shape: str = "") -> None:
        super().__init__()
        self.setObjectName("reviewRailArrow" if shape else "reviewRailMark")
        self.setFixedSize(11, 11)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.shape = shape

    def set_shape(self, shape: str) -> None:
        if shape != self.shape:
            self.shape = shape
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        line = self._LINES.get(self.shape)
        if line is None:
            return
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(self.palette().color(self.foregroundRole()), 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in line]))


class _RailCount(QLabel):
    """An entry's number. Its room is that of the entry's highest number, whatever the filters
    leave, so a name never wraps differently when a number changes."""

    room = 0

    def keep_room(self, characters: int) -> None:
        if characters != self.room:
            self.room = characters
            self.updateGeometry()

    def sizeHint(self) -> QSize:
        room = self.fontMetrics().horizontalAdvance("0" * self.room) + 1
        return super().sizeHint().expandedTo(QSize(room, 0))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class _RailBox(QFrame):
    """One box for the entries of a group, with a hairline between two of them."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewRailMembers")
        self.setAccessibleName(title)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(1)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        rows = self.findChildren(ReviewRailEntry, options=Qt.FindChildOption.FindDirectChildrenOnly)
        tops = sorted(row.y() for row in rows if not row.isHidden())
        with widget_painter(self) as painter:
            # Width 0: one pixel of the screen, also at 125 or 150 percent.
            painter.setPen(QPen(self.palette().color(self.foregroundRole()), 0))
            for top in tops[1:]:
                painter.drawLine(1, top - 1, self.width() - 2, top - 1)


class _Disclosure(_RailButton):
    """The heading of a group: a click folds its box away or brings it back."""

    def __init__(self, key: str, title: str) -> None:
        super().__init__()
        self.title = title
        self.active = 0
        self.setObjectName(f"reviewRailHeading_{key}")
        self.setProperty("reviewRailHeading", True)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.members = _RailBox(title, self)
        self.column = self.members.column
        line = QHBoxLayout(self)
        line.setContentsMargins(5, 4, 8, 4)
        line.setSpacing(4)
        self.label = QLabel()
        self.label.setObjectName("reviewRailTitle")
        self.label.setWordWrap(True)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        line.addWidget(self.label, 1)
        self.arrow = _RailMark("open")
        line.addWidget(self.arrow)
        self.toggled.connect(self.describe)
        self.setChecked(True)

    def describe(self) -> None:
        opened = self.isChecked()
        self.members.setVisible(opened)
        words_shown = self.title
        if not opened and self.active:
            words_shown += " · " + words.RAIL_ACTIVE(n=self.active)
        self.label.setText(words_shown)
        self.arrow.set_shape("open" if opened else "folded")
        self.setAccessibleName(words_shown)
        self.setAccessibleDescription(words.WHY_EXPANDED() if opened else words.WHY_COLLAPSED())


class ReviewRailEntry(_RailButton):
    """One rail entry: its name on the left, its count on the right. A chosen one has a check mark
    and an outline; one with nothing to show steps back (``railQuiet``) but stays in its place."""

    def __init__(self, key: str, label: str, tooltip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.label_text = label
        self.setObjectName(f"reviewRail_{key.replace(':', '_')}")
        self.setAccessibleName(label)
        self.setProperty("reviewRailEntry", True)
        self.setProperty("actionIcon", "none")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self._empty = self._quiet = False
        self.line = row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 7, 5)
        row.setSpacing(4)
        # The mark's room is always there: a click never moves or wraps the name.
        self.mark = _RailMark()
        row.addWidget(self.mark)
        self.name = QLabel(label)
        self.name.setObjectName("reviewRailEntryName")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.name, 1)
        # Empty until the first count is known.
        self.count = _RailCount()
        self.count.setObjectName("reviewRailEntryCount")
        self.count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.count)
        self.name.setWordWrap(True)
        if key.startswith("list:"):
            self.setCheckable(False)
            self.count.hide()
            row.addWidget(_RailMark("folded"))
        self.toggled.connect(self._show_state)
        self._show_state(False)

    def _show_state(self, checked: bool) -> None:
        self.mark.set_shape("chosen" if checked else "")
        quiet = self._empty and not checked
        if quiet != self._quiet:
            self._quiet = quiet
            for label in (self.name, self.count):
                label.setProperty("railQuiet", quiet)
                _repolish(label)

    def width_needed(self) -> int:
        """The width that keeps the longest word of the name whole beside the number."""

        words_wide = map(self.name.fontMetrics().horizontalAdvance, self.label_text.split())
        edges = self.line.contentsMargins()
        around = edges.left() + self.mark.width() + 2 * self.line.spacing() + edges.right()
        return around + max(words_wide) + self.count.sizeHint().width()

    def set_count(self, count: int) -> None:
        shown = display_number(max(0, count))
        self.count.setText(shown)
        self.setAccessibleName(f"{self.label_text}: {shown}")
        self._empty = count <= 0
        self._show_state(self.isChecked())


class ReviewFiltersRail(QScrollArea):
    """The filters rail: the saved queues, issues, what changes and evidence, each entry with
    its count, saved filter access, and the other lists. Every group is one box under a quiet
    heading that folds it.

    An entry that nothing in the whole list has (whatever the other filters are) is left out, a
    group without entries with its heading; the tick ``all_filters`` shows them all. A chosen
    entry and the entries of a filter the person saved always stay. While the person works
    nothing leaves: an entry that falls to 0 stays, gray, until Review is opened again
    (``open_again``) or shows another list. The folded groups, the entries and the tick are
    remembered (``layout_state``, ``restore_layout``)."""

    facet_toggled = Signal(str, bool)
    list_requested = Signal(str)
    # The user folded or opened a group or used the tick (False), or the window closes (True):
    # what is shown can be remembered.
    layout_kept = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewFiltersRail")
        self.setAccessibleName(words.QUEUE_FILTERS())
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._alone = False
        self.setFixedWidth(RAIL_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        content = QWidget()
        content.setObjectName("reviewFiltersRailContent")
        self._column = layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, RAIL_WIDTH - RAIL_BOX_WIDTH, 8)
        layout.setSpacing(0)
        self.entries: dict[str, ReviewRailEntry] = {}
        # The entries that stand in the list without the tick; until the first count, those
        # remembered or each group's main ones.
        self._standing: set[str] = {_DAMAGED}
        # What each entry has in the whole list, as far as it is known, and which list that is.
        self._whole: dict[str, int] = {}
        self._place: str | None = None
        self._remembered = False
        self._saved: frozenset[str] = frozenset()
        self._letters = False
        self.headings: dict[str, _Disclosure] = {}
        for group in GROUPS:
            heading = _Disclosure(group.key, group_label(group.key, group.label))
            self.headings[group.key] = heading
            self._standing.update(group.always)
            for facet in group.facets:
                heading.column.addWidget(self._entry(facet))
        self.nothing_label = QLabel(words.RAIL_NOTHING())
        self.nothing_label.setObjectName("reviewRailNothing")
        self.nothing_label.setWordWrap(True)
        self.nothing_label.hide()
        layout.addWidget(self.nothing_label)
        self.all_filters = WrappingCheckBox(words.RAIL_ALL_FILTERS())
        self.all_filters.setObjectName("reviewAllFiltersCheckBox")
        self.all_filters.setToolTip(words.RAIL_ALL_FILTERS_TIP())
        self.all_filters.setAccessibleDescription(self.all_filters.toolTip())
        self.all_filters.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button = ReviewRailEntry(
            "save", words.QUEUE_SAVE(), "Name the current Review filters or reopen a saved preset."
        )
        self.save_button.setCheckable(False)
        self.save_button.count.hide()
        self.save_button.setObjectName("reviewSaveFiltersButton")
        self.save_button.setAccessibleName(words.QUEUE_SAVE_NAME())
        self.save_button.setAccessibleDescription(self.save_button.toolTip())
        save_box = _RailBox(words.QUEUE_SAVE_NAME())
        save_box.column.addWidget(self.save_button)
        other = _Disclosure("other", words.QUEUE_OTHER())
        self.headings["other"] = other
        self.list_buttons: dict[str, ReviewRailEntry] = {}
        for key, label, tooltip in _LIST_MESSAGES:
            if key == "inbox":
                tooltip = messages_review.INBOX_HINT()
            button = ReviewRailEntry(f"list:{key}", label(), tooltip)
            button.clicked.connect(lambda _checked=False, name=key: self.list_requested.emit(name))
            self.list_buttons[key] = button
            other.column.addWidget(button)
        self.restore_button = ReviewRailEntry("list:restore", words.LOST_APPROVALS_NAME(), "")
        other.column.addWidget(self.restore_button)
        self._rows = {**self.entries, _DAMAGED: self.list_buttons["damaged"]}
        # The room above a group goes with it.
        self._gaps: dict[str, QSpacerItem] = {}
        for key, heading in self.headings.items():
            if key == "other":
                layout.addSpacing(8)
                layout.addWidget(self.all_filters)
                layout.addItem(self._gaps.setdefault("tick", QSpacerItem(0, 6)))
                layout.addWidget(save_box)
            self._gaps[key] = gap = QSpacerItem(0, 6)
            layout.addItem(gap)
            layout.addWidget(heading)
            layout.addWidget(heading.members)
            heading.clicked.connect(lambda: self.layout_kept.emit(False))
        layout.addStretch(1)
        self.setWidget(content)
        self._arrange()
        self.all_filters.toggled.connect(self._all_filters_changed)

    def _entry(self, facet: Facet) -> ReviewRailEntry:
        tooltip = words.LETTERS_FILTER_TIP() if facet.key == "issue:letters" else facet.tooltip
        if facet.key == "issue:warning":
            tooltip = words.WARNING_TIP()
        entry = ReviewRailEntry(facet.key, facet_label(facet.key, facet.label), tooltip)
        entry.clicked.connect(
            lambda checked=False, key=facet.key: self.facet_toggled.emit(key, checked)
        )
        self.entries[facet.key] = entry
        return entry

    def resizeEvent(self, event: QResizeEvent) -> None:
        """The boxes keep their width with and without the scroll bar."""

        super().resizeEvent(event)
        box = self.width() - (RAIL_WIDTH - RAIL_BOX_WIDTH)
        self._column.setContentsMargins(0, 0, max(0, self.viewport().width() - box), 8)

    def fit_width(self, alone: bool | None = None) -> None:
        """Take the rail's width: 220 px, more only where Large text needs it for a long word
        beside a long number; ``alone``, as the Filters button shows it, 360 px."""

        if alone is not None:
            self._alone = alone
        shown = [entry.width_needed() for entry in self.entries.values() if not entry.isHidden()]
        edges = RAIL_WIDTH - RAIL_BOX_WIDTH + 2
        self.setFixedWidth(
            RAIL_ALONE_WIDTH
            if self._alone
            else max([RAIL_WIDTH, *(need + edges for need in shown)])
        )

    def layout_state(self) -> tuple[frozenset[str], dict[str, int], bool]:
        """The folded groups, the entries that stand in the list when Review opens again, with
        the room of their numbers, and the tick."""

        return (
            frozenset(key for key, heading in self.headings.items() if not heading.isChecked()),
            {key: row.count.room for key, row in self._rows.items() if self._stays(key)},
            self.all_filters.isChecked(),
        )

    def restore_layout(
        self, folded: Iterable[str], shown: Mapping[str, int], everything: bool = False
    ) -> None:
        """Start as the rail was left, so that nothing moves when the counts arrive. Nothing
        remembered shows each group's main entries."""

        closed = set(folded)
        for key, heading in self.headings.items():
            heading.setChecked(key not in closed)
        for key, row in self._rows.items():
            row.count.keep_room(shown.get(key, 1))
        if shown.keys() & self._rows.keys():
            self._remembered = True
            self._standing = shown.keys() & self._rows.keys()
        with QSignalBlocker(self.all_filters):
            self.all_filters.setChecked(everything)
        self._arrange()

    def _stays(self, key: str) -> bool:
        """Whether an entry stands in the list by itself: the whole list has something for it,
        it is chosen or it belongs to a filter the person saved. While its number is not known
        it stays as it was."""

        found = self._whole[key] > 0 if key in self._whole else key in self._standing
        return found or self._rows[key].isChecked() or key in self._saved

    def _arrange(self, *, anew: bool = False) -> None:
        """Show the entries that stand in the list, or all of them with the tick. An entry
        leaves only when the list starts ``anew``."""

        staying = {key for key in self._rows if self._stays(key)}
        self._standing = staying if anew else self._standing | staying
        everything = self.all_filters.isChecked()
        offered = self._rows.keys() - (set() if self._letters else {_LETTERS})
        for key, row in self._rows.items():
            row.setVisible(key in offered and (everything or key in self._standing))
        above = False
        for group in GROUPS:
            heading = self.headings[group.key]
            shown = any(not self.entries[facet.key].isHidden() for facet in group.facets)
            self._gaps[group.key].changeSize(0, 6 if shown and above else 0)
            heading.setVisible(shown)
            heading.members.setVisible(shown and heading.isChecked())
            above = above or shown
        self.nothing_label.setVisible(not above)
        left_out = len(offered - self._standing)
        self.all_filters.setText(
            words.RAIL_ALL_FILTERS_MORE(n=left_out)
            if left_out and not everything and (self._whole or self._remembered)
            else words.RAIL_ALL_FILTERS()
        )
        ticking = everything or left_out > 0
        self.all_filters.setVisible(ticking)
        self._gaps["tick"].changeSize(0, 6 if ticking else 0)
        self.fit_width()
        # Lay it out now, from the entries up: no frame shows a box with the room of what left.
        self._column.invalidate()
        columns = [heading.column for heading in self.headings.values()]
        for line in (*(row.line for row in self._rows.values()), *columns, self._column):
            line.activate()

    def _all_filters_changed(self) -> None:
        self._arrange(anew=True)
        # The list grows above the tick: keep it at hand.
        QTimer.singleShot(0, self.all_filters, lambda: self.ensureWidgetVisible(self.all_filters))
        self.layout_kept.emit(False)

    def open_again(self) -> None:
        """Review is opened again: the entries with nothing leave now."""

        self._arrange(anew=True)

    def keep_saved(self, keys: Iterable[str]) -> None:
        """The entries of the filters the person saved always stay."""

        self._saved = frozenset(keys)
        self._arrange()

    def focus_first(self) -> None:
        """Move the keyboard to the first group shown."""

        next(h for h in self.headings.values() if not h.isHidden()).setFocus()

    def set_active(self, keys: Iterable[str]) -> None:
        """Check the chosen entries (without sending ``facet_toggled``)."""

        chosen = set(keys)
        for key, entry in self.entries.items():
            if entry.isChecked() != (key in chosen):
                entry.blockSignals(True)
                entry.setChecked(key in chosen)
                entry.blockSignals(False)
                entry._show_state(key in chosen)

        for group in GROUPS:
            heading = self.headings[group.key]
            heading.active = sum(facet.key in chosen for facet in group.facets)
            heading.describe()
        self._arrange()

    def set_counts(
        self, counts: Mapping[str, int], totals: Mapping[str, int], place: str = "all"
    ) -> None:
        """Each entry's count under the other filters, and in the whole list (``totals``), which
        decides what is left out. ``place`` is that list (Waiting, Applied): another one starts
        anew, as does the first count."""

        for key, entry in self.entries.items():
            if key == _LETTERS and not entry.isEnabled():
                continue  # its own count is still read (``set_letter_count``)
            count, total = int(counts.get(key, 0)), int(totals.get(key, 0))
            entry.set_count(count)
            entry.count.keep_room(len(display_number(max(0, count, total))))
            self._whole[key] = total
        anew, self._place = place != self._place, place
        self._arrange(anew=anew)

    def set_letter_count(self, enabled: bool, bits: int | None, *, failed: bool) -> None:
        """Garbled letters is offered by its setting and counted apart, before ``set_counts``."""

        entry = self.entries[_LETTERS]
        self._letters = enabled
        entry.setEnabled(enabled and bits is not None)
        if not entry.isEnabled():
            self._whole.pop(_LETTERS, None)
        if enabled and bits is None:
            if failed:
                self._standing.add(_LETTERS)
            entry.count.setText("—" if failed else "…")
            label = words.LETTERS_FILTER_ERROR() if failed else words.LETTERS_FILTER_PENDING()
            entry.setAccessibleName(label)
            entry.setToolTip(label)
        else:
            entry.setToolTip(words.LETTERS_FILTER_TIP())
        self._arrange()

    def set_list_count(self, key: str, count: int | None) -> None:
        """The count beside one of the other lists (None: no count). Damaged files with nothing
        in it is left out as the filters are."""

        button = self.list_buttons.get(key)
        if button is None:
            return
        button.count.setVisible(count is not None)
        if count is not None:
            button.set_count(count)
            button.count.keep_room(len(display_number(max(0, count))))
            if button is self._rows[_DAMAGED]:
                first = _DAMAGED not in self._whole
                self._whole[_DAMAGED] = count
                if first and count <= 0:
                    self._standing.discard(_DAMAGED)
                self._arrange()


class ReviewFilterChip(QPushButton):
    """One chosen filter above the list; a click removes it."""

    def __init__(self, key: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(f"{label}  ✕", parent)
        self.key = key
        self.setObjectName(f"reviewFilterChip_{key.replace(':', '_')}")
        self.setProperty("reviewFilterChip", True)
        self.setProperty("actionIcon", "none")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(words.QUEUE_REMOVE(label=label))
        self.setToolTip(self.accessibleName() + ".")


class ReviewFilterChipRow(QWidget):
    """The chips of the chosen rail filters (hidden while none is chosen)."""

    removed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewFilterChipRow")
        self.setAccessibleName(words.QUEUE_ACTIVE())
        self._layout = WrappingRowLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self.chips: dict[str, ReviewFilterChip] = {}
        self.hide()

    def set_filters(self, filters: Iterable[tuple[str, str]]) -> None:
        wanted = list(filters)
        if [chip for chip in self.chips] == [key for key, _label in wanted]:
            return
        for chip in self.chips.values():
            self._layout.removeWidget(chip)
            chip.deleteLater()
        self.chips = {}
        for key, label in wanted:
            chip = ReviewFilterChip(key, label, self)
            chip.clicked.connect(lambda _checked=False, name=key: self.removed.emit(name))
            self._layout.addWidget(chip)
            self.chips[key] = chip
        self.setVisible(bool(wanted))


__all__ = [
    "OTHER_LISTS",
    "RAIL_ALONE_WIDTH",
    "RAIL_BOX_WIDTH",
    "RAIL_WIDTH",
    "STATE_SEGMENTS",
    "ReviewDecidedProgress",
    "ReviewFilterChip",
    "ReviewFilterChipRow",
    "ReviewFiltersRail",
    "ReviewRailEntry",
    "ReviewStateSegment",
    "state_label",
]
