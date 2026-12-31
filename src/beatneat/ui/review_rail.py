"""Review's header and filters (0.8.58).

* :class:`ReviewStateSegment`: the title row's state segment with counts (To decide, Approved,
  Applied, Kept, Skipped). At most one is chosen; choosing the chosen one again shows every
  state ("all"). It replaced the All, To decide, Approved and Applied chips.
* :class:`ReviewDecidedProgress`: the slim progress line, "37 of 214 decided · about 20 min" (the
  time from the approval pace Home shows, ``application.review_pace``).
* :class:`ReviewFiltersRail`: the filters rail on the left, each entry with its live count
  (``ui/review_facets.py``), and the other lists (damaged files, your decisions, the inbox).
* :class:`ReviewFilterChipRow`: the chips above the list that mirror the rail's choices, each
  with ✕ to remove it.

Widgets only: the queue controller filters and counts; every colour is a theme token
(``ui/review_theme.py``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from math import ceil
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.review_pace import BulkReviewPace
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.review_facets import GROUPS, Facet
from beatneat.ui.review_labels import facet_label, group_label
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
# The width of the filters rail (the design's 220 px).
RAIL_WIDTH: Final = 220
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
    ("inbox", words.QUEUE_INTAKE, "New music waiting in the intake folder."),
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


class ReviewStateSegment(QWidget):
    """The state segment: at most one state chosen ("all" when none), each with its count.

    Kept for the controllers that drove the state chips: ``filter_changed``, ``set_current``,
    ``current``, ``set_counts`` and ``buttons``."""

    filter_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewStateSegment")
        self.setAccessibleName("Show proposals by state")
        self.setToolTip("Choose a state; choose it again to show every proposal.")
        layout = WrappingRowLayout(self) if viewing_draft() else QHBoxLayout(self)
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

    def _clicked(self, key: str, checked: bool) -> None:
        chosen = key if checked else "all"
        self.set_current(chosen)
        self.filter_changed.emit(chosen)

    def set_counts(self, counts: Mapping[str, int]) -> None:
        """Each state's count: ``counts[key]`` or ``counts["state:" + key]``."""

        for key, button in self.buttons.items():
            raw = counts.get(f"state:{key}", counts.get(key, 0))
            count = max(0, int(raw or 0))
            button.setText(words.STATE_NUMBER(word=self._labels[key], count=count))
            button.setAccessibleName(words.STATE_A11Y(word=self._labels[key], count=count))

    def set_current(self, key: str) -> None:
        """Choose ``key`` (``all``: none)."""

        self._current = key if key in self.buttons else "all"
        for name, button in self.buttons.items():
            wanted = name == self._current
            if button.isChecked() != wanted:
                button.blockSignals(True)
                button.setChecked(wanted)
                button.blockSignals(False)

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


class ReviewRailEntry(QPushButton):
    """One rail entry: its name on the left, its count on the right; checked while chosen."""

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
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(30)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 10, 0)
        row.setSpacing(8)
        self.name = QLabel(label)
        self.name.setObjectName("reviewRailEntryName")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.name, 1)
        self.count = QLabel("0")
        self.count.setObjectName("reviewRailEntryCount")
        self.count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.count)
        if viewing_draft():
            # Keep a second line available for long names beside the count.
            self.name.setWordWrap(True)
            self.setFixedHeight(max(30, self.name.heightForWidth(RAIL_WIDTH - 100) + 8))
        self.toggled.connect(self._show_state)
        self._show_state(False)

    def _show_state(self, checked: bool) -> None:
        for label in (self.name, self.count):
            label.setProperty("railActive", checked)
            _repolish(label)

    def set_count(self, count: int) -> None:
        shown = display_number(max(0, count))
        self.count.setText(shown)
        self.setAccessibleName(f"{self.label_text}: {shown}")


class ReviewFiltersRail(QScrollArea):
    """The filters rail: the saved queues, issues, what changes and evidence, each entry with
    its count, saved filter access, and the other lists."""

    facet_toggled = Signal(str, bool)
    list_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewFiltersRail")
        self.setAccessibleName(words.QUEUE_FILTERS())
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedWidth(RAIL_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        content = QWidget()
        content.setObjectName("reviewFiltersRailContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 8)
        layout.setSpacing(2)
        self.entries: dict[str, ReviewRailEntry] = {}
        self._always: set[str] = set()
        self.headings: dict[str, QLabel] = {}
        for position, group in enumerate(GROUPS):
            heading = self._heading(group_label(group.key, group.label), first=position == 0)
            heading.setObjectName(f"reviewRailHeading_{group.key}")
            self.headings[group.key] = heading
            layout.addWidget(heading)
            for facet in group.facets:
                entry = self._entry(facet)
                layout.addWidget(entry)
            self._always.update(group.always)
        self.save_button = QPushButton(words.QUEUE_SAVE())
        self.save_button.setObjectName("reviewSaveFiltersButton")
        self.save_button.setProperty("kind", "quiet")
        self.save_button.setProperty("actionIcon", "none")
        self.save_button.setAccessibleName(words.QUEUE_SAVE_NAME())
        self.save_button.setToolTip("Name the current Review filters or reopen a saved preset.")
        self.save_button.setAccessibleDescription(self.save_button.toolTip())
        layout.addWidget(self.save_button)
        layout.addWidget(self._heading(words.QUEUE_OTHER()))
        self.list_buttons: dict[str, ReviewRailEntry] = {}
        for key, label, tooltip in _LIST_MESSAGES:
            button = ReviewRailEntry(f"list:{key}", label(), tooltip)
            button.setCheckable(False)
            button.count.hide()
            button.clicked.connect(lambda _checked=False, name=key: self.list_requested.emit(name))
            self.list_buttons[key] = button
            layout.addWidget(button)
        layout.addStretch(1)
        self.setWidget(content)

    def _heading(self, text: str, *, first: bool = False) -> QLabel:
        heading = QLabel(text.upper())
        heading.setObjectName("reviewRailHeading")
        heading.setProperty("reviewRailHeading", True)
        heading.setProperty("firstHeading", first)
        heading.setAccessibleName(text)
        return heading

    def _entry(self, facet: Facet) -> ReviewRailEntry:
        tooltip = words.LETTERS_FILTER_TIP() if facet.key == "issue:letters" else facet.tooltip
        if facet.key == "issue:warning":
            tooltip = words.WARNING_TIP()
        entry = ReviewRailEntry(facet.key, facet_label(facet.key, facet.label), tooltip)
        if facet.key == "issue:letters":
            entry.hide()
        entry.clicked.connect(
            lambda checked=False, key=facet.key: self.facet_toggled.emit(key, checked)
        )
        self.entries[facet.key] = entry
        return entry

    def set_active(self, keys: Iterable[str]) -> None:
        """Check the chosen entries (without sending ``facet_toggled``)."""

        chosen = set(keys)
        for key, entry in self.entries.items():
            if entry.isChecked() != (key in chosen):
                entry.blockSignals(True)
                entry.setChecked(key in chosen)
                entry.blockSignals(False)
                entry._show_state(key in chosen)

    def set_counts(self, counts: Mapping[str, int], totals: Mapping[str, int]) -> None:
        """Each entry's count under the other filters; an entry no proposal has (``totals``)
        hides, but the group's main ones and the chosen ones."""

        for key, entry in self.entries.items():
            entry.set_count(int(counts.get(key, 0)))
            entry.setVisible(
                key in self._always or entry.isChecked() or int(totals.get(key, 0)) > 0
            )

    def set_letter_count(self, enabled: bool, bits: int | None, *, failed: bool) -> None:
        entry = self.entries["issue:letters"]
        entry.setVisible(enabled)
        entry.setEnabled(enabled and bits is not None)
        if enabled and bits is None:
            entry.count.setText("—" if failed else "…")
            label = words.LETTERS_FILTER_ERROR() if failed else words.LETTERS_FILTER_PENDING()
            entry.setAccessibleName(label)
            entry.setToolTip(label)
        else:
            entry.setToolTip(words.LETTERS_FILTER_TIP())

    def set_list_count(self, key: str, count: int | None) -> None:
        """The count beside one of the other lists (None: no count)."""

        button = self.list_buttons.get(key)
        if button is None:
            return
        button.count.setVisible(count is not None)
        if count is not None:
            button.set_count(count)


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
