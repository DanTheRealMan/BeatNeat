"""Home's Recent activity rows (0.8.59, grouped batches).

One row per run with its count, under day labels (Today, Yesterday, then the date), newest
first. A coloured stripe on the left says what kind of change it was:

* amber: it changed files (tags, covers, names, leveling, conversions, removals to recovery);
* indigo: Plex only (a sync, an artist repair); the files are unchanged;
* grey: an Undo, or a change that was undone later;
* red: it failed or was interrupted, with the reason.

A row with several changes opens in place to its first changes (what each write replaced, old
-> new) and a link to all of them in Activity. **Undo…** shows where Activity offers it, through
Activity's own Undo (the window's Undo slot or the tool's Undo, after the one confirmation); a
row never writes. Filter chips (All, Writes, Removals, Undone) narrow the card in place; the
choice is Home's own (Activity keeps its filter).

The rows are Activity's (``activity_feed.read_home_activity``), read off the GUI thread; a
row's changes are read when it is first opened.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from PySide6.QtCore import QDate, QEvent, QLocale, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.activity_feed import (
    COVER_UNDO,
    FORMAT_CONVERSION_JOURNAL,
    FORMAT_RENAME,
    LETTER_REPAIR,
    PLEX_ARTIST_UNDO,
    SETTLEMENT_PREVIEW,
    SETTLEMENT_UNDO,
    TOOL_SOURCES,
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
    FieldChange,
    WriteDescription,
)
from beatneat.application.program_activity import PROGRAM_SOURCES, ProgramChange
from beatneat.application.sound_activity import (
    BY_WORKSHOP,
    SOUND_COPY_TAGS,
    SOUND_REPLACED,
    SOUND_SOURCES,
)
from beatneat.application.split_activity import BY_SPLIT, SPLIT_ALBUM
from beatneat.messages import display_time, viewing_draft
from beatneat.ui import messages_moved_folder as moved
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.documentation_rendering import FlowLayout, theme_tokens
from beatneat.ui.home_glyphs import HomeGlyph, paint_home_glyph
from beatneat.ui.messages_tools_audio import SOUND_BY
from beatneat.ui.messages_tools_split import SPLIT_BY
from beatneat.ui.program_words import program_words
from beatneat.ui.widget_paint import widget_painter

# The filter chips, in order: (key, label).
HOME_CHIPS: Final[tuple[tuple[str, str], ...]] = (
    ("all", "All"),
    ("writes", "Writes"),
    ("removals", "Removals"),
    ("undone", "Undone"),
)
# How many of an opened row's changes the card lists; the rest are in Activity.
KID_ROWS: Final = 3
# Under this row width the actions move under the detail line.
NARROW_ROW: Final = 440
# The journals whose rows read their changes when opened (Activity's detail read).
DETAIL_JOURNALS: Final = frozenset(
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
_FILE_JOURNALS: Final = frozenset({"file", "bulk", "artwork", "filename"})
_REMOVALS: Final = frozenset({"duplicate_removal", "library_removal", "folder_art"})
_STOPPED: Final = frozenset({"failed", "stopped", "interrupted"})
# The stripe of each tone (theme tokens): amber changed files, indigo Plex only, grey Undo, red.
STRIPE_TOKENS: Final[dict[str, str]] = {
    "write": "write_danger",
    "plex": "accent",
    "undo": "line_strong",
    "fail": "danger",
}
# Who made a write, by its source (``ActivityEntry.source``).
_BY: Final[dict[str, str]] = {
    "review": "by you",
    "full_auto": "by Full Auto",
    "audio_leveling": "by Audio leveling",
    "format_conversion": "by Format conversion",
    **dict.fromkeys(SOUND_SOURCES, BY_WORKSHOP),
    SPLIT_ALBUM: BY_SPLIT,
}


# What a row is ---------------------------------------------------------------------------------


def is_removal(entry: ActivityEntry) -> bool:
    change = entry.change
    return entry.journal == "recovery" or (change is not None and change.category in _REMOVALS)


def is_undo(entry: ActivityEntry) -> bool:
    """The row is an Undo (it restored files), not a change that was undone later."""

    change = entry.change
    if change is not None:
        return change.is_undo
    return entry.title.startswith(("Restored", "Undid"))


def row_tone(entry: ActivityEntry) -> str:
    """``fail``, ``undo``, ``plex`` or ``write``: the row's stripe and its icon's colour."""

    if entry.kind == "stopped" or entry.outcome in _STOPPED:
        return "fail"
    if entry.outcome == "undone" or is_undo(entry):
        return "undo"
    if entry.kind == "plex" or (entry.source == "plex_sync" and not entry.writes_files):
        return "plex"
    return "write"


def row_shape(entry: ActivityEntry) -> str:
    """The row's icon (``home_glyphs.HOME_GLYPHS``), by the kind of change."""

    if is_undo(entry) and entry.outcome != "undone":
        return "undo"
    journal = entry.journal
    if journal in {"file", "bulk"}:
        return "tag"
    if journal in {"artwork", "artist_image", "album_cover_file"}:
        return "picture"
    if journal == "filename":
        return "rename"
    if journal == "recovery":
        return "bin"
    if journal == "lossless_conversion":
        return "swap"
    if journal == "format_conversion":
        if entry.source == SOUND_COPY_TAGS:
            return "tag"
        return "levels" if entry.source in {"audio_leveling", SOUND_REPLACED} else "swap"
    if journal in {"plex_artist_repair", "plex_album_merge", "plex_nfo"} or entry.kind == "plex":
        return "plex"
    if journal == "workflow":
        if entry.source == "plex_sync":
            return "plex"
        if entry.source == "full_auto" or entry.writes_files:
            return "tag"
        if entry.source == "backup_clear":
            return "bin"
        return "warning" if entry.kind == "stopped" else "wrench"
    return "warning" if entry.kind == "stopped" else "wrench"


def chip_of(entry: ActivityEntry) -> str | None:
    """The chip a row counts under besides All: Undone, Removals or Writes (changes to files,
    their Undos and the writes that stopped); a Plex-only row is in All alone."""

    if entry.outcome == "undone":
        return "undone"
    if is_removal(entry):
        return "removals"
    files = (
        entry.writes_files
        or "file_changes" in entry.filters
        or "tools" in entry.filters
        or entry.journal in _FILE_JOURNALS
    )
    if not files or (entry.kind == "plex" and not entry.writes_files):
        return None
    return "writes"


def in_chip(entry: ActivityEntry, chip: str) -> bool:
    return chip == "all" or chip_of(entry) == chip


def chip_counts(entries: Sequence[ActivityEntry]) -> dict[str, int]:
    counts = dict.fromkeys((key for key, _label in HOME_CHIPS), 0)
    counts["all"] = len(entries)
    for entry in entries:
        chip = chip_of(entry)
        if chip is not None:
            counts[chip] += 1
    return counts


def expandable(entry: ActivityEntry) -> bool:
    """Open a group or an interrupted album in place to see its members."""

    return (
        entry.journal == "album_move_recovery"
        or entry.count > 1
        or bool(entry.folded_file_operations)
        or len(entry.tracks) > 1
    )


def needs_detail(entry: ActivityEntry) -> bool:
    """An opened row reads its changes (``read_activity_detail``) rather than showing the
    tracks it carries."""

    return entry.journal in DETAIL_JOURNALS or bool(entry.folded_file_operations)


def verified(entry: ActivityEntry) -> bool:
    """A write whose backups and result were verified (every committed write is)."""

    if entry.outcome != "done" or entry.in_part or is_undo(entry):
        return False
    if entry.change is not None:
        return entry.journal in _FILE_JOURNALS
    return entry.journal in {"format_conversion", "lossless_conversion"} or (
        entry.source == "full_auto" and entry.writes_files
    )


# Words -----------------------------------------------------------------------------------------


def _local(moment: datetime) -> datetime:
    return (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).astimezone()


def short_time(moment: datetime) -> str:
    """The local short time: '2:12 PM' (the Windows format)."""

    return display_time(moment)


def time_span(first: datetime, last: datetime) -> str:
    """'2:12 PM', or '1:36 PM to 1:48 PM' for a run; a run over midnight names its first day."""

    if last - first < timedelta(minutes=1):
        return short_time(last)
    if _local(first).date() != _local(last).date():
        return msg.HOME_SPAN(
            start=f"{day_label(first, last).capitalize()} {short_time(first)}", end=short_time(last)
        )
    return msg.HOME_SPAN(start=short_time(first), end=short_time(last))


def day_label(moment: datetime, now: datetime | None = None) -> str:
    """'Today', 'Yesterday', else the short local date ('Mon 24 Nov')."""

    local = _local(moment).date()
    today = _local(now or datetime.now(UTC)).date()
    if local == today:
        return msg.HOME_TODAY().capitalize()
    if local == today - timedelta(days=1):
        return msg.HOME_YESTERDAY().capitalize()
    if viewing_draft():
        return msg.HOME_DATE(date=local)
    return QLocale.system().toString(QDate(local.year, local.month, local.day), "ddd d MMM")


_CHIP_LABELS = {
    "all": msg.HOME_ALL,
    "writes": msg.HOME_WRITES,
    "removals": msg.HOME_REMOVALS,
    "undone": msg.HOME_UNDO_FILTER,
}
_SOURCES = {
    "review": msg.HOME_BY_YOU,
    "full_auto": msg.HOME_BY_AUTO,
    "audio_leveling": msg.HOME_BY_LEVEL,
    "format_conversion": msg.HOME_BY_CONVERSION,
    **dict.fromkeys(SOUND_SOURCES, SOUND_BY),
    SPLIT_ALBUM: SPLIT_BY,
}


def _change_title(entry: ActivityEntry) -> str:
    """Render standard journal changes from their categories. Keep tool-specific titles intact."""
    change = entry.change
    if isinstance(entry.description, ProgramChange):
        return program_words(entry.description)[0]
    if change is not None and entry.source == LETTER_REPAIR:
        return msg.LETTERS_UNDONE() if change.is_undo else msg.LETTERS_REPAIRED()
    if not viewing_draft() or change is None or entry.source in TOOL_SOURCES:
        return entry.title
    names = {
        "tags": (msg.HOME_WROTE, msg.HOME_RESTORED),
        "batch": (msg.HOME_WROTE, msg.HOME_RESTORED),
        "artwork": (msg.HOME_EMBEDDED, msg.HOME_RESTORED_COVER),
        "filename": (msg.HOME_RENAMED, msg.HOME_RESTORED_NAME),
        "duplicate_removal": (msg.HOME_RECYCLED_DUPLICATE, msg.HOME_RESTORED_DUPLICATE),
        "folder_art": (msg.HOME_MOVED_ART, msg.FOLDER_ART_RESTORED),
        "library_removal": (msg.HOME_RECYCLED, msg.HOME_RECYCLED),
    }
    title = names[change.category][int(change.is_undo)](n=change.count).rstrip(".")
    return with_older(entry, title)


def with_older(entry: ActivityEntry, title: str) -> str:
    """A title with a count: 0.9.10, it says when older ones of the same series follow. The
    English titles have it already ("at least 1,000 tracks")."""

    return f"{title} · {msg.ACTIVITY_SERIES_OLDER()}" if entry.at_least else title


def series_words(entry: ActivityEntry) -> str:
    """What the Undo of such a row takes back, and the way to the rest ("": it is counted whole)."""

    if not entry.at_least:
        return ""
    if entry.batch_undo_operation_id is None and entry.undo_operation != COVER_UNDO:
        return msg.ACTIVITY_SERIES_REST()
    covers = entry.undo_operation == COVER_UNDO  # those that are back already are known
    return msg.ACTIVITY_SERIES_UNDO(n=entry.undo_asked if covers else entry.count)


def undo_lost(entry: ActivityEntry) -> list[str]:
    """0.9.13: why this change, or a part of it, can't be undone any more."""

    if entry.undo_moved_to is None:
        return []
    lost = moved.MOVED_UNDO_PARTLY_LOST if entry.undo_moved_in_part else moved.MOVED_UNDO_LOST
    return [lost(folder=entry.undo_moved_to)]


def row_detail(entry: ActivityEntry) -> str:
    """The row's second line: what it touched, when (local time), who did it, and what else."""

    return " · ".join([_row_detail(entry), *undo_lost(entry)])


def _row_detail(entry: ActivityEntry) -> str:
    when = time_span(entry.first_at, entry.at)
    change = entry.change
    if change is None:
        source = _BY.get(entry.source)
        dropped = {source or "", "From Full Auto", "backups verified"}
        facts = entry.description
        detail = program_words(facts)[1] if isinstance(facts, ProgramChange) else entry.detail
        words = [part.rstrip(".") for part in detail.split(" · ") if part and part not in dropped]
        head, rest = ([], words) if entry.source == "full_auto" else (words[:1], words[1:])
        return " · ".join([*head, when, *([_SOURCES[entry.source]()] if source else []), *rest])
    parts: list[str] = []
    if change.category == "batch":
        parts.append(
            msg.HOME_BATCH_UNDO().capitalize() if change.is_undo else msg.HOME_BATCH().capitalize()
        )
    elif change.name:
        parts.append(change.name)
    parts.append(when)
    if change.category in {"tags", "batch"}:
        tool = TOOL_SOURCES.get(entry.source)
        parts.append(
            msg.HOME_BY(tool=tool) if tool else _SOURCES.get(entry.source, msg.HOME_BY_YOU)()
        )
    if change.is_undo:
        parts.append(msg.HOME_FROM_VERIFIED())
    elif change.category in {"tags", "batch"} and change.moved:
        parts.append(msg.HOME_MOVED(n=change.moved))
    elif change.category == "filename":
        parts.append(msg.HOME_NAMES_ONLY())
    elif change.category == "duplicate_removal":
        parts.append(msg.HOME_RECOVERABLE())
    elif change.category in {"library_removal", "folder_art"}:
        parts.append(msg.HOME_MANAGED())
    if series := series_words(entry):
        parts.append(series)
    if entry.outcome == "undone" and not is_undo(entry):
        parts.append(msg.HOME_LATER_UNDONE())
    elif (
        viewing_draft()  # else the title says it
        and isinstance(entry.description, WriteDescription)
        and entry.description.already_back
    ):
        parts.append(msg.ACTIVITY_GROUP_BACK(n=entry.description.already_back))
    return " · ".join(parts)


def state_word(entry: ActivityEntry) -> str:
    """The badge after the title: Undone, Failed, Stopped or Interrupted; none for the rest."""

    if entry.outcome == "undone":
        return msg.HOME_UNDO_FILTER()
    if entry.outcome == "interrupted":
        return msg.HOME_INTERRUPTED()
    if entry.outcome == "stopped":
        return msg.HOME_JOB_STOPPED()
    if entry.outcome == "failed" or entry.kind == "stopped":
        return msg.HOME_FAILED()
    return ""


def change_words(change: FieldChange) -> str:
    """'Album Low Tide Radio → Low Tide Radio (Deluxe)', 'Year added 2011'."""

    if change.before is None and change.after is not None:
        return f"{change.label} added {change.after}"
    if change.after is None and change.before is not None:
        return f"{change.label} removed"
    return f"{change.label} {change.before or ''} → {change.after or ''}".replace("  ", " ")


def kid_words(track: ActivityTrack) -> tuple[str, str]:
    """One change of an opened row: the track, and what its write replaced (or did)."""

    if track.changes:
        return track.title, " · ".join(change_words(change) for change in track.changes[:2])
    return track.title, track.detail


# Widgets -------------------------------------------------------------------------------------


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def _label(text: str, name: str, *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


class _TitleFlow(FlowLayout):
    """A row's title line: its items left to right, centred on their line, on more lines when
    they do not fit (a hidden item takes no room)."""

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        left, top = rect.x(), rect.y()
        right, width = rect.right() + 1, rect.width()
        lines: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        x = left
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            if width > 0:
                hint.setWidth(min(hint.width(), width))
            if x > left and x + hint.width() > right:
                lines.append([])
                x = left
            lines[-1].append((item, hint))
            x += hint.width() + self._spacing
        y = top
        for line in lines:
            if not line:
                continue
            height = max(hint.height() for _item, hint in line)
            if apply:
                x = left
                for item, hint in line:
                    item.setGeometry(QRect(QPoint(x, y + (height - hint.height()) // 2), hint))
                    x += hint.width() + self._spacing
            y += height + self._spacing
        return max(0, y - self._spacing - top)


class _Disclosure(QAbstractButton):
    """A batch row's chevron: right when closed, down when open."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeActivityDisclosure")
        self.setCheckable(True)
        self.setFixedSize(16, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def sizeHint(self) -> QSize:
        return QSize(16, 24)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            tokens = theme_tokens(self)
            if self.hasFocus():
                painter.setPen(QColor(tokens["focus"]))
                painter.drawRoundedRect(QRectF(0.5, 2.5, 15, 19), 4, 4)
            paint_home_glyph(
                painter,
                "chevron_down" if self.isChecked() else "chevron_right",
                QRectF(1, 5, 14, 14),
                QColor(tokens["text2"]),
            )


class HomeActivityChips(QWidget):
    """All, Writes, Removals, Undone, each with its count; an empty chip is dimmed."""

    chip_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeActivityChips")
        self.setAccessibleName(msg.HOME_ACTIVITY_KIND())
        layout = FlowLayout(self, spacing=6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, _ in HOME_CHIPS:
            label = _CHIP_LABELS[key]()
            button = QPushButton(label)
            button.setObjectName(f"homeActivityChip_{key}")
            button.setProperty("homeChip", True)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(button)
            layout.addWidget(button)
            self.buttons[key] = button
            button.clicked.connect(lambda _checked=False, value=key: self.chip_changed.emit(value))
        self.buttons["all"].setChecked(True)
        self._counts: dict[str, int] = {}

    def current(self) -> str:
        return next((key for key, button in self.buttons.items() if button.isChecked()), "all")

    def set_current(self, key: str) -> None:
        button = self.buttons.get(key)
        if button is not None:
            button.setChecked(True)

    def set_counts(self, counts: dict[str, int]) -> None:
        if counts == self._counts:
            return
        self._counts = dict(counts)
        for key, _ in HOME_CHIPS:
            label = _CHIP_LABELS[key]()
            count = counts.get(key, 0)
            button = self.buttons[key]
            button.setText(f"{label}  {msg.HOME_NUMBER(value=count)}")
            button.setAccessibleName(msg.HOME_SHOW_KIND(label=label.lower(), count=count))
            empty = key != "all" and count == 0 and not button.isChecked()
            if button.property("empty") != empty:
                button.setProperty("empty", empty)
                _repolish(button)
            button.setToolTip(
                msg.HOME_EMPTY_KIND() if empty else f"{label}: {msg.HOME_NUMBER(value=count)}"
            )


class HomeActivityRow(QFrame):
    """One run: the stripe, the chevron when it opens, the kind's icon, the sentence with its
    count, the detail line, Undo… where Activity offers it, and View."""

    toggled = Signal(str, bool)
    retry_requested = Signal(str)

    def __init__(
        self,
        entry: ActivityEntry,
        *,
        first: bool,
        can_undo: bool,
        undo_enabled: bool,
        undo_reason: str,
        on_undo: Callable[[ActivityEntry], None],
        on_view: Callable[[ActivityEntry], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.entry = entry
        self._on_undo = on_undo
        self._on_view = on_view
        tone = row_tone(entry)
        self.tone = tone
        self.setObjectName("homeChangeRow")
        self.setProperty("activityKey", entry.key)
        self.setProperty("first", first)
        self.setProperty("tone", tone)
        self.setProperty("outcome", entry.outcome)
        self.setProperty("open", False)
        self._expandable = expandable(entry)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(18, 6, 4, 6)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(0)
        if self._expandable:
            disclosure = _Disclosure(self)
            disclosure.setAccessibleName(msg.HOME_SHOW_CHANGES(title=_change_title(entry)))
            disclosure.setToolTip(msg.HOME_SHOW_RUN())
            disclosure.toggled.connect(self.set_expanded)
            self.disclosure: QWidget = disclosure
        else:
            self.disclosure = QWidget(self)
            self.disclosure.setObjectName("homeActivitySpacer")
            self.disclosure.setFixedSize(16, 24)
        self._grid.addWidget(self.disclosure, 0, 0, Qt.AlignmentFlag.AlignTop)
        self.kind = HomeGlyph(
            row_shape(entry), name="homeActivityKind", side=24, share=0.67, tone=tone, parent=self
        )
        self._grid.addWidget(self.kind, 0, 1, Qt.AlignmentFlag.AlignTop)
        words = QWidget(self)
        words.setObjectName("homeActivityWords")
        words_layout = QVBoxLayout(words)
        words_layout.setContentsMargins(0, 0, 0, 0)
        words_layout.setSpacing(0)
        # The sentence, its count, its state and Verified on one line, wrapping when narrow.
        title_line = _TitleFlow(spacing=8)
        self.title = _label(_change_title(entry), "homeChangeTitle")
        self.title.setMinimumHeight(24)
        title_line.addWidget(self.title)
        self.count = _label(msg.HOME_NUMBER(value=entry.count), "homeActivityCount")
        self.count.setVisible(entry.count > 1)
        title_line.addWidget(self.count)
        word = state_word(entry)
        # Undone, Failed, Stopped, Interrupted: a small badge with its icon.
        failed = entry.outcome in {"failed", "interrupted"} or (
            entry.kind == "stopped" and entry.outcome not in {"undone", "stopped"}
        )
        badge_tone = "fail" if failed else "neutral"
        self.state_badge = QFrame(self)
        self.state_badge.setObjectName("homeChangeStateBadge")
        self.state_badge.setProperty("tone", badge_tone)
        badge = QHBoxLayout(self.state_badge)
        badge.setContentsMargins(6, 1, 8, 1)
        badge.setSpacing(4)
        badge.addWidget(
            HomeGlyph(
                "undo" if entry.outcome == "undone" else "warning",
                name="homeChangeStateMark",
                side=12,
                share=1.0,
                tone=badge_tone,
            )
        )
        self.state = _label(word, "homeChangeState")
        self.state.setProperty("tone", badge_tone)
        badge.addWidget(self.state)
        self.state_badge.setVisible(bool(word))
        title_line.addWidget(self.state_badge)
        self.verified = GlyphLabel("✓", msg.HOME_VERIFIED(), self, gap=4)
        self.verified.setObjectName("homeActivityVerified")
        self.verified.setVisible(verified(entry))
        self.verified.setToolTip(msg.HOME_VERIFIED_TIP())
        title_line.addWidget(self.verified)
        words_layout.addLayout(title_line)
        self.detail = _label(row_detail(entry), "homeChangeDetail", wrap=True)
        words_layout.addWidget(self.detail)
        self._words = words
        self._grid.addWidget(words, 0, 2)
        self._grid.setColumnStretch(2, 1)
        self.action_box = QWidget(self)
        self.action_box.setObjectName("homeActivityActions")
        actions = QHBoxLayout(self.action_box)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)
        self.undo_button: QPushButton | None = None
        self.retry_button: QPushButton | None = None
        if entry.journal == "file_waiting" and len(entry.operation_ids) == 1:
            retry = QPushButton(msg.HOME_TRY_NOW(), self.action_box)
            retry.setObjectName("homeRetryFileRecoveryButton")
            retry.setAccessibleName(msg.HOME_RETRY_NOW())
            retry.setToolTip(msg.HOME_RETRY_NOW_TIP())
            retry.setMinimumHeight(24)
            retry.clicked.connect(lambda: self.retry_requested.emit(entry.operation_ids[0]))
            actions.addWidget(retry)
            self.retry_button = retry
        self._actions_layout = actions
        view = QPushButton(msg.HOME_VIEW(), self.action_box)
        view.setObjectName("homeChangeViewButton")
        view.setProperty("kind", "quiet")
        view.setProperty("actionIcon", NO_ACTION_ICON)
        view.setAccessibleName(msg.HOME_VIEW_NAME(title=_change_title(entry)))
        view.setToolTip(msg.HOME_VIEW_CHANGE())
        view.clicked.connect(lambda: self._on_view(self.entry))
        actions.addWidget(view)
        self.view_button = view
        self._narrow = False
        self._wide_minimum = NARROW_ROW
        self._width_timer = deferred_layout_timer(self, self._follow_width)
        self._grid.addWidget(self.action_box, 0, 3, Qt.AlignmentFlag.AlignTop)
        self.kids = QFrame(self)
        self.kids.setObjectName("homeActivityKids")
        self._kids_layout = QVBoxLayout(self.kids)
        self._kids_layout.setContentsMargins(14, 2, 0, 2)
        self._kids_layout.setSpacing(2)
        self.kids.hide()
        self._grid.addWidget(self.kids, 1, 2, 1, 2)
        self._detail: ActivityDetail | None = None
        self.apply_undo(can_undo, undo_enabled, undo_reason)
        self.setAccessibleName(f"{_change_title(entry)}. {self.detail.text()}")

    # The action -------------------------------------------------------------------------------

    def apply_undo(self, can_undo: bool, enabled: bool, reason: str) -> None:
        """Follow what Activity's Undo offers for this row now, in place."""

        entry = self.entry
        settling = entry.undo_operation == SETTLEMENT_PREVIEW
        offered = can_undo and (settling or entry.undo_applies)
        if not offered:
            if self.undo_button is not None:
                self._actions_layout.removeWidget(self.undo_button)
                self.undo_button.hide()
                self.undo_button.deleteLater()
                self.undo_button = None
            return
        button = self.undo_button
        if button is None:
            count = entry.undo_targets
            label = msg.HOME_UNDO() if count <= 1 else msg.HOME_UNDO_ALL(count=count)
            if entry.source == "album_cover_group":
                label = msg.HOME_UNDO_PICTURE(n=entry.count)
            button = QPushButton(label, self.action_box)
            button.setObjectName("homeUndoButton")
            # Undo writes files: amber, and Activity's one confirmation follows.
            button.setProperty("kind", "write")
            button.setProperty("writeAction", True)
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setAccessibleName(msg.HOME_UNDO_NAME(title=_change_title(entry)))
            if settling:
                button.setText(msg.HOME_SETTLE())
                button.setAccessibleName(
                    f"{msg.HOME_SETTLE().rstrip('…')} · {_change_title(entry)}"
                )
            button.clicked.connect(lambda: self._on_undo(self.entry))
            self._actions_layout.insertWidget(0, button)
            self.undo_button = button
        button.setEnabled(enabled)
        button.setToolTip(
            reason
            if not enabled and reason
            else msg.HOME_SETTLE_TIP()
            if settling
            else msg.HOME_RESTORE_FOLDER()
            if entry.undo_operation == SETTLEMENT_UNDO
            else msg.HOME_REVIEW_PICTURES()
            if entry.source == "album_cover_group"
            else f"{entry.tracks[0].detail} {msg.HOME_CONFIRMATION()}"
            if entry.source == "album_cover_file" and entry.tracks
            else msg.HOME_CONFIRMATION()
            if entry.source in {*PROGRAM_SOURCES, FORMAT_RENAME}
            or entry.undo_operation == PLEX_ARTIST_UNDO
            else msg.HOME_RESTORE_FILES()
        )

    # Opening ------------------------------------------------------------------------------------

    @property
    def expanded(self) -> bool:
        return not self.kids.isHidden()

    def set_expanded(self, expanded: bool) -> None:
        if not self._expandable:
            return
        disclosure = self.disclosure
        if isinstance(disclosure, _Disclosure) and disclosure.isChecked() != expanded:
            disclosure.setChecked(expanded)
            return
        if expanded == self.expanded:
            return
        if expanded:
            self._fill_kids()
        self.kids.setVisible(expanded)
        if isinstance(disclosure, _Disclosure):
            disclosure.setAccessibleName(
                (msg.HOME_HIDE_CHANGES if expanded else msg.HOME_SHOW_CHANGES)(
                    title=_change_title(self.entry)
                )
            )
        self.setProperty("open", expanded)
        _repolish(self)
        self.toggled.emit(self.entry.key, expanded)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._expandable:
            self.set_expanded(not self.expanded)
        super().mouseReleaseEvent(event)

    def set_detail(self, detail: ActivityDetail | None) -> None:
        self._detail = detail
        if self.expanded:
            self._fill_kids()

    def _fill_kids(self) -> None:
        layout = self._kids_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        detail = self._detail
        tracks: Sequence[ActivityTrack]
        if detail is not None:
            tracks = detail.tracks
        elif needs_detail(self.entry):
            reading = _label(msg.HOME_READING_CHANGES(), "homeActivityKidDetail")
            layout.addWidget(reading)
            reading.show()
            return
        else:
            tracks = self.entry.tracks
        for track in tracks[:KID_ROWS]:
            title, words = kid_words(track)
            kid = QWidget(self.kids)
            kid.setObjectName("homeActivityKid")
            kid_layout = QVBoxLayout(kid)
            kid_layout.setContentsMargins(0, 1, 0, 1)
            kid_layout.setSpacing(0)
            kid_layout.addWidget(_label(title, "homeActivityKidTitle", wrap=True))
            if words:
                kid_layout.addWidget(_label(words, "homeActivityKidDetail", wrap=True))
            if track.path:
                kid.setToolTip(track.path)
            layout.addWidget(kid)
            kid.show()
        total = max(self.entry.count, len(tracks))
        more = total - min(len(tracks), KID_ROWS)
        # 0.8.59: a leveling or conversion run lists its files here; Activity's details undo
        # them one at a time with the tool's own Undo.
        per_file_undo = (
            self.entry.journal == FORMAT_CONVERSION_JOURNAL and self.entry.outcome == "done"
        )
        if more > 0 or not tracks or per_file_undo:
            if not tracks:
                text = msg.HOME_CHANGES_IN_ACTIVITY()
            elif more > 0:
                text = msg.HOME_MORE_CHANGES(n=more, total=total)
            else:
                text = msg.HOME_UNDO_FILES()
            link = QPushButton(text, self.kids)
            link.setObjectName("homeActivityMoreButton")
            link.setProperty("kind", "quiet")
            link.setProperty("actionIcon", NO_ACTION_ICON)
            link.setAccessibleName(msg.HOME_ALL_CHANGES(total=total))
            link.clicked.connect(lambda: self._on_view(self.entry))
            layout.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
            link.show()

    def detail_failed(self) -> None:
        self._detail = ActivityDetail(self.entry.key, (), ())
        if self.expanded:
            self._fill_kids()

    # Width -----------------------------------------------------------------------------------

    def set_first(self, first: bool) -> None:
        if self.property("first") != first:
            self.setProperty("first", first)
            _repolish(self)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        # Let a containing layout give the row too little room for the wide form.
        return QSize(min(hint.width(), NARROW_ROW), hint.height())

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self._width_timer.start()
        return super().event(event)

    def _follow_width(self) -> None:
        if not self._narrow:
            self._wide_minimum = max(NARROW_ROW, self._grid.minimumSize().width())
        narrow = self.width() < self._wide_minimum
        if narrow == self._narrow:
            return
        self._narrow = narrow
        grid = self._grid
        grid.removeWidget(self.action_box)
        grid.removeWidget(self.kids)
        if narrow:
            grid.addWidget(self.action_box, 1, 2, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(self.kids, 2, 1, 1, 3)
        else:
            grid.addWidget(self.action_box, 0, 3, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(self.kids, 1, 2, 1, 2)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        # The stripe: what kind of change this was, at the row's left edge.
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme_tokens(self)[STRIPE_TOKENS.get(self.tone, "line")]))
            painter.drawRoundedRect(QRectF(0, 6, 4, max(4, self.height() - 12)), 2, 2)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange:
            self.update()


class HomeInterruptedRow(QFrame):
    """Changes the app stopped in the middle of: a red row first, opening Activity's banner
    with the existing recovery choices (Check and settle, Review the files)."""

    open_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeActivityInterrupted")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(12)
        layout.addWidget(
            HomeGlyph("warning", name="homeActivityInterruptedMark", side=28, tone="fail"),
            0,
            Qt.AlignmentFlag.AlignTop,
        )
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = _label("", "homeChangeTitle", wrap=True)
        words.addWidget(self.title)
        self.detail = _label("", "homeActivityInterruptedDetail", wrap=True)
        words.addWidget(self.detail)
        layout.addLayout(words, 1)
        button = QPushButton(msg.HOME_CHECK_ACTIVITY())
        button.setObjectName("homeActivityInterruptedButton")
        button.setProperty("actionIcon", NO_ACTION_ICON)
        button.setToolTip(msg.HOME_CHECK_ACTIVITY_TIP())
        button.clicked.connect(self.open_requested)
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        self.button = button
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    def show_summary(self, sentence: str, detail: str) -> None:
        self.title.setText(sentence)
        self.detail.setText(detail)
        self.setAccessibleName(f"{sentence} {detail}")


__all__ = [
    "DETAIL_JOURNALS",
    "HOME_CHIPS",
    "KID_ROWS",
    "HomeActivityChips",
    "HomeActivityRow",
    "HomeInterruptedRow",
    "chip_counts",
    "chip_of",
    "day_label",
    "expandable",
    "in_chip",
    "kid_words",
    "needs_detail",
    "row_detail",
    "row_shape",
    "row_tone",
    "short_time",
    "state_word",
    "time_span",
    "verified",
]
