"""The parts of the Tools page (0.9.9): the rows, the groups that fold, the filters, the search's
results, the banners and the check-up's panel. ``ui/tools_workspace.py`` puts them together.

The page is one list. Every row is a button: a click or Enter opens the tool. It says what the
tool does, what it touches ("Changes files", "Reads only") and, as a badge, what is known about it.
A badge states a fact BeatNeat saved; a tool without a saved result has no badge.

Every colour is a theme token (``ui/activity_tools_styles.py``): amber marks what changes files,
Plex or another program, and no state is told by its colour alone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from html import escape
from typing import Final

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent, QPainter, QPaintEvent, QPolygonF
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.library_checkup import covering_tools
from beatneat.application.tool_states import ToolState
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.messages import display_date, display_time, text_locale
from beatneat.ui import review_messages as m
from beatneat.ui.design_system import STATE_BY_KEY, StateBadge
from beatneat.ui.focus_order import show_in_view
from beatneat.ui.toast import announce
from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY, ToolEntry
from beatneat.ui.tool_header import Touch, touch_words
from beatneat.ui.tool_words import (
    badge_words,
    open_words,
    tool_age,
    tool_description,
    tool_name,
)
from beatneat.ui.tools_search import ToolMatch
from beatneat.ui.words_first_layout import WordsFirstLayout
from beatneat.ui.wrapping_row import WrappingRowLayout

ATTENTION: Final = "attention"
NEVER: Final = "never"
READS: Final = "reads"
RECENT: Final = "recent"
ALL: Final = "all"

# The Duplicates workspace as a row of Audio files. It is no tool of the catalog: nothing opens it
# by a tool's key.
DUPLICATES: Final = "duplicates"
DUPLICATES_ENTRY: Final = ToolEntry(
    DUPLICATES,
    m.TOOLS_LIST_DUPLICATES.text,
    m.TOOLS_LIST_DUPLICATES_WHAT.text,
    "audio",
    "page",
    "duplicates",
    search_aliases=("Remove copies", "Duplicate songs"),
)

# What a tool changes when it has no page that declares it (``touches``) yet.
_TOUCHES: Final[Mapping[str, tuple[Touch, ...]]] = {
    "plex_sync": ("plex",),
    "plex_artists": ("plex",),
    "album_duplicates": ("plex",),
    "playlists": ("plex", "files"),
    "rolled_back_approvals": ("records",),
}
# These write covers, sidecars or playlist files; the music files stay as they are.
_OTHER_FILES: Final = frozenset({"playlists", "plex_sidecars", "media_servers"})
# A chip says what changes; how Undo works is told on the tool's page.
_SHOWN: Final = frozenset({"reads", "records", "files", "plex", "server"})
# Findings that ask for a decision or another program's step rather than a repair.
_TO_REVIEW: Final = frozenset(
    {
        "lossless",
        "look_alikes",
        "research",
        "backup_compare",
        "folder_art",
        "media_servers",
        "plex_sidecars",
        "plex_sync",
    }
)
# These keep a record of every run, so no record means they never ran.
_RECORDED: Final = frozenset(
    {
        "audio_leveling",
        "audio_trim",
        "sound_workshop",
        "tempo_key",
        "changed_files",
        "musicbrainz_recheck",
    }
)
NO_RECORD: Final = "No saved result"
_RUN_KINDS: Final = frozenset({"activity", "conversion", "preset"})
# These are read live, from the last sync, the last audio check or the covers read so far.
_LIVE_KINDS: Final = frozenset({"sync", "integrity", "covers"})
# Something was checked, although the state is "not started": the rest waits for its first check.
_PARTLY_KINDS: Final = frozenset({"integrity", "audit", "again"})


def moment_words(moment: datetime, now: datetime | None = None) -> str:
    """When something happened, to stand inside a sentence: "today at 06:10", "yesterday at
    21:05", else the date."""

    day = moment.astimezone().date()
    today = (now or datetime.now(UTC)).astimezone().date()
    if day == today:
        return m.TOOLS_LIST_TODAY(time=display_time(moment))
    if day == today - timedelta(days=1):
        return m.TOOLS_LIST_YESTERDAY(time=display_time(moment))
    return display_date(day)


@dataclass(frozen=True, slots=True)
class RowBadge:
    """A badge: a state of the vocabulary, or "fact" (when a tool ran last) or "hint" (what is
    needed first, or that a result is out of date)."""

    style: str
    text: str
    tip: str = ""


@dataclass(frozen=True, slots=True)
class RowFacts:
    """What the list knows about one tool."""

    badge: RowBadge | None = None
    # Something to do: a finding, or a run that failed.
    attention: bool = False
    trouble: bool = False
    never: bool = False
    # A saved check stands behind the badge.
    checked: bool = False
    # 0.9.9: the check covered everything the tool can check, found nothing, and no file
    # changed since.
    clear: bool = False


def newer_than_check(state: ToolState) -> bool:
    """Whether the tool did its work after the saved check: what it is now is then the news."""

    badge, audit = state.badge, state.audit
    return (
        audit is not None
        and badge is not None
        and badge.kind in _LIVE_KINDS
        and badge.moment is not None
        and badge.moment >= audit.at
    )


def check_now(state: ToolState) -> tuple[ToolAuditRecord, bool] | None:
    """The check to show for a tool, and whether it is out of date. A newer audio check brings its
    own number of damaged tracks; a newer sync or cover read only makes the saved one old, when it
    says something else."""

    audit, badge = state.audit, state.badge
    if audit is None:
        return None
    # 0.9.9: a result that may come from one folder is no answer for the Library.
    old = state.audit_stale or not (audit.whole or audit.attention)
    if badge is None or badge.moment is None or not newer_than_check(state):
        return audit, old
    if badge.kind == "integrity":
        return (
            ToolAuditRecord(
                badge.moment, badge.count, state.tooltip, unread=badge.unread, never=badge.never
            ),
            False,
        )
    trouble = state.state in {"ready", "blocked", "failed"}
    return audit, old or audit.attention is not trouble


def row_facts(
    key: str, state: ToolState | None, now: datetime | None = None, *, selected: int = 0
) -> RowFacts:
    """A tool's badge and what the filters go by: its live state or its saved check, whichever is
    newer."""

    if state is None:
        return RowFacts()
    moment = now or datetime.now(UTC)
    text, tip = badge_words(state)
    if state.state in {"blocked", "failed"}:
        return RowFacts(RowBadge(state.state, text, tip), True, True, checked=True)
    audit = None if newer_than_check(state) else state.audit
    if audit is None and key == "plex_sync" and state.state == "applied":
        synced = None if state.badge is None else state.badge.moment
        changed = None if state.badge is None else state.badge.changed_at
        if synced is not None and changed is not None and changed > synced:
            old = m.TOOLS_LIST_SYNCED(when=moment_words(synced, moment))
            return RowFacts(RowBadge("hint", old, tip or old), checked=True)
    if audit is not None and state.audit_stale:
        old = m.TOOLS_LIST_CHANGED_SINCE(when=moment_words(audit.at, moment))
        return RowFacts(RowBadge("hint", old, audit.summary or old), audit.attention, checked=True)
    if audit is not None and audit.found:
        found = (
            m.TOOLS_LIST_TO_REVIEW(n=audit.found)
            if key in _TO_REVIEW
            else m.TOOLS_BADGE_TO_FIX(count=audit.found)
        )
        return RowFacts(RowBadge("ready", found, audit.summary or found), True, checked=True)
    if audit is not None and not audit.clear:
        # A result without its scope may come from one folder: it is no answer for the tool.
        # Files that wait for their first check are a fact, not a finding.
        left = open_words(audit.unread, audit.unsolved, audit.never) or m.TOOLS_CHECK_AGAIN()
        if key == "backup_compare" and audit.unsolved and not audit.unread:
            left = m.BACKUPS_LIST_GONE(n=audit.unsolved)
        style = "ready" if audit.attention else "not_started" if audit.never else "hint"
        return RowFacts(RowBadge(style, left, audit.summary or left), audit.attention, checked=True)
    kind = "" if state.badge is None else state.badge.kind
    if state.state == "ready":
        return RowFacts(RowBadge("ready", text, tip), True, checked=True)
    if audit is not None and (state.state != "applied" or kind in _RUN_KINDS):
        clear = f"OK · {tool_age(audit.at, moment)}"
        return RowFacts(
            RowBadge("applied", clear, audit.summary or clear), checked=True, clear=True
        )
    if key == "plex_sidecars":
        if selected == 1:
            return RowFacts()
        return RowFacts(RowBadge("hint", m.TOOLS_LIST_SELECT_ONE(), m.TOOLS_LIST_SELECT_ONE_TIP()))
    if key == "cover_only":
        return RowFacts(RowBadge("hint", m.TOOLS_LIST_SELECT(), m.TOOLS_BADGE_CHOOSE()))
    if kind in _RUN_KINDS:
        return RowFacts(RowBadge("fact", text, tip))
    if state.text == NO_RECORD:
        if key not in _RECORDED:
            return RowFacts()
        never = m.TOOLS_BADGE_NEVER()
        return RowFacts(RowBadge("not_started", never, never), never=True)
    known, done = state.state in STATE_BY_KEY, state.state == "applied"
    partly = kind in _PARTLY_KINDS
    return RowFacts(
        RowBadge(state.state if known else "not_started", text, tip),
        never=state.state == "not_started"
        and not partly
        and kind != "sync"
        and state.run_finished_at is None,
        checked=done or partly,
        clear=done and (audit is not None or kind in {"integrity", "covers"}),
    )


def group_badge(facts: Mapping[str, RowFacts], *, sync: RowFacts | None = None) -> RowBadge | None:
    """One badge for a whole group: what needs the person, else whether all is well. ``sync``:
    Sync to Plex, whose state speaks for the Plex group while nothing needs attention.

    0.9.9: all is well only when every tool that checks the whole Library did so and no file
    changed since. Before that the badge says how many did."""

    waiting = [item for item in facts.values() if item.attention]
    if waiting:
        style = "blocked" if any(item.trouble for item in waiting) else "ready"
        badge = waiting[0].badge
        if len(waiting) == 1 and badge is not None and badge.style != "hint":
            return badge
        return RowBadge(style, m.TOOLS_LIST_NEED(n=len(waiting)))
    if sync is not None and sync.checked:
        return sync.badge
    saved = [key for key, item in facts.items() if item.checked]
    covers = {key: facts[key] for key in covering_tools(facts, saved)}
    clear = sum(item.clear for item in covers.values())
    if covers and clear == len(covers):
        tip = m.TOOLS_LIST_CHECKED_OF(checked=clear, total=len(covers))
        return RowBadge("applied", m.TOOLS_LIST_NOTHING(), tip)
    if any(item.checked for item in covers.values()):
        waiting_for = [
            tool_name(key, TOOLS_BY_KEY[key].name) for key, item in covers.items() if not item.clear
        ]
        return RowBadge(
            "fact",
            m.TOOLS_LIST_COVERED(checked=clear, total=len(covers)),
            m.TOOLS_LIST_COVERED_TIP(tools=list_words(waiting_for)),
        )
    if any(item.never for item in facts.values()):
        return RowBadge("not_started", m.TOOLS_BADGE_NEVER())
    return None


def row_touches(entry: ToolEntry, *, plex: bool = True) -> tuple[Touch, ...]:
    """What the tool changes: as its page declares it, else as this file does. Without Plex,
    Playlists changes playlist files only."""

    if entry.key == "playlists" and not plex:
        return ("files",)
    adapter = ADAPTERS.get(entry.key)
    # A tool with a tab per task opens at one that may only read: ``tool_touches`` speaks for all.
    declared: Sequence[Touch] = (
        getattr(adapter, "tool_touches", ()) or getattr(adapter, "touches", ()) or ()
    )
    if not declared:
        declared = _TOUCHES.get(entry.key, ("files",)) if entry.writes else ("reads",)
    return tuple(touch for touch in declared if touch in _SHOWN) or ("reads",)


def list_words(names: Sequence[str]) -> str:
    """Names in a sentence, in the sentence's language: "A, B and C"."""

    return text_locale().createSeparatedList(list(names))


def make_badge(badge: RowBadge) -> QLabel:
    """A badge as wide as its words (0.8.36: never a glyph and an ellipsis)."""

    label: QLabel
    if badge.style in STATE_BY_KEY:
        label = StateBadge(badge.style)
        label.setObjectName("toolStateBadge")
    else:
        label = QLabel()
        label.setObjectName("toolFactBadge")
        label.setProperty("hint", badge.style == "hint")
    label.setText(badge.text)
    label.setAccessibleName(badge.text)
    label.setToolTip(badge.tip or badge.text)
    label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return label


class RowButton(QPushButton):
    """A button that holds more than one line of words. Enter works as a click, and Up and Down
    go to the rows beside it."""

    stepped = Signal(int)
    entered = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("actionIcon", "none")
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def sizeHint(self) -> QSize:
        layout = self.layout()
        return super().sizeHint() if layout is None else layout.sizeHint()

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        return super().minimumSizeHint() if layout is None else layout.minimumSize()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.entered.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.modifiers() in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        ):
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if not event.isAutoRepeat():
                    self.click()
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self.stepped.emit(-1 if event.key() == Qt.Key.Key_Up else 1)
                event.accept()
                return
        super().keyPressEvent(event)


def _words(name: str, what: str, prefix: str) -> QWidget:
    box = QWidget()
    box.setObjectName(f"{prefix}Words")
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    title = QLabel(name)
    title.setObjectName(f"{prefix}Name")
    title.setTextFormat(Qt.TextFormat.PlainText)
    title.setProperty("typeStyle", "bodyStrong")
    title.setWordWrap(True)
    column.addWidget(title)
    note = QLabel(what)
    note.setObjectName(f"{prefix}What")
    note.setTextFormat(Qt.TextFormat.PlainText)
    note.setProperty("typeStyle", "caption")
    note.setWordWrap(True)
    column.addWidget(note)
    return box


class ToolListRow(RowButton):
    """One tool: its name, what it does, what it touches and its badge. The row opens it."""

    def __init__(
        self, entry: ToolEntry, open_tool: Callable[[str], None], *, plex: bool = True
    ) -> None:
        super().__init__()
        self.entry = entry
        self.setObjectName(f"toolOpen_{entry.key}")
        self.setProperty("toolRow", True)
        self._name = tool_name(entry.key, entry.name)
        self._what = tool_description(entry.key, entry.what)
        layout = WordsFirstLayout(self)
        layout.setContentsMargins(16, 9, 14, 9)
        layout.addWidget(_words(self._name, self._what, "toolRow"))
        facts = QWidget()
        facts.setObjectName("toolRowFacts")
        # On one line beside the words; a narrow page breaks them, it never cuts one.
        self._facts_row = WrappingRowLayout(facts)
        self._facts_row.setContentsMargins(0, 0, 0, 0)
        self._facts_row.setSpacing(10)
        self._facts_row.setLineSpacing(4)
        self.touches: tuple[Touch, ...] = ()
        self.chips: list[QLabel] = []
        self.badge: QLabel | None = None
        self.facts = RowFacts()
        self._arrow = QLabel("\u203a")
        self._arrow.setObjectName("toolRowArrow")
        self._facts_row.addWidget(self._arrow)
        layout.addWidget(facts)
        self.setAccessibleDescription(self._what)
        self.setToolTip(m.TOOLS_HUB_OPEN_TOOL(name=self._name))
        self.clicked.connect(lambda: open_tool(entry.key))
        self.set_plex(plex)

    @property
    def open_button(self) -> QPushButton:
        """What opens the tool: the whole row."""

        return self

    def set_plex(self, plex: bool) -> None:
        """What the tool touches, now that Plex is set up or not."""

        touches = row_touches(self.entry, plex=plex)
        if touches == self.touches:
            return
        self.touches = touches
        for chip in self.chips:
            self._facts_row.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self.chips = []
        for touch in touches:
            text, tip = touch_words(touch, server=m.TOOLS_LIST_MEDIA_SERVERS())
            if touch == "files" and self.entry.key in _OTHER_FILES:
                tip = m.TOOLS_LIST_OTHER_FILES()
            chip = QLabel(text)
            chip.setObjectName("toolPageTouch")
            chip.setProperty("touch", touch)
            chip.setToolTip(tip)
            chip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.chips.append(chip)
        self._place()
        self._speak()

    def set_state(self, state: ToolState | None) -> None:
        self.set_facts(row_facts(self.entry.key, state))

    def set_facts(self, facts: RowFacts) -> None:
        if facts == self.facts and (facts.badge is None) == (self.badge is None):
            return
        self.facts = facts
        if self.badge is not None:
            self._facts_row.removeWidget(self.badge)
            self.badge.hide()
            self.badge.deleteLater()
            self.badge = None
        if facts.badge is not None:
            self.badge = make_badge(facts.badge)
        self._place()
        self._speak()

    def _place(self) -> None:
        """What the tool touches, then its badge, then the arrow."""

        while self._facts_row.count():
            self._facts_row.takeAt(0)
        badge = () if self.badge is None else (self.badge,)
        for part in (*self.chips, *badge, self._arrow):
            self._facts_row.addWidget(part)

    def _speak(self) -> None:
        parts = [self._name, *(chip.text() for chip in self.chips)]
        if self.badge is not None:
            parts.append(self.badge.text())
        self.setAccessibleName(", ".join(parts))


class _FoldArrow(QLabel):
    """The triangle of a group's heading: down while it is open, else to the right. It is drawn,
    so it needs no glyph of the font."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolsGroupArrow")
        self.setFixedSize(16, 16)
        self._open = False

    def set_open(self, opened: bool) -> None:
        self._open = opened
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.palette().color(self.foregroundRole()))
        corners = [QPointF(3.5, 5.5), QPointF(12.5, 5.5), QPointF(8.0, 11.0)]
        if not self._open:
            corners = [corner.transposed() for corner in corners]
        painter.drawPolygon(QPolygonF(corners))


class ToolGroupPanel(QFrame):
    """A group: a heading that folds it, one badge for all its tools, and its rows."""

    fold_asked = Signal(str)

    def __init__(self, key: str, name: str) -> None:
        super().__init__()
        self.key = key
        self._name = name
        self.setObjectName(f"toolsGroup_{key}")
        self.setProperty("toolsGroup", True)
        self.setAccessibleName(m.TOOLS_HUB_GROUP(group=name))
        column = QVBoxLayout(self)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        self.header = RowButton()
        self.header.setObjectName("toolsGroupHeader")
        self.header.clicked.connect(lambda: self.fold_asked.emit(self.key))
        line = WordsFirstLayout(self.header)
        line.setContentsMargins(14, 9, 14, 9)
        title = QWidget()
        title.setObjectName("toolsGroupTitle")
        title_row = QHBoxLayout(title)
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        self._arrow = _FoldArrow()
        title_row.addWidget(self._arrow)
        heading = QLabel(name)
        heading.setObjectName("toolsGroupHeading")
        title_row.addWidget(heading)
        self.note = QLabel()
        self.note.setObjectName("toolsGroupNote")
        self.note.setProperty("typeStyle", "caption")
        self.note.setWordWrap(True)
        title_row.addWidget(self.note, 1)
        line.addWidget(title)
        self._badge_row = line
        self.badge: QLabel | None = None
        self._shown_badge: RowBadge | None = None
        column.addWidget(self.header)
        self._column = column
        self._body: QWidget | None = None
        self.open = True
        self.set_open(False)

    @property
    def body(self) -> QWidget:
        """The box of the rows (built when the group first unfolds)."""

        body = self._body
        if body is None:
            body = self._body = QWidget()
            body.setObjectName("toolsGroupRows")
            self._rows = QVBoxLayout(body)
            self._rows.setContentsMargins(0, 0, 0, 0)
            self._rows.setSpacing(0)
            if not self.open:
                body.hide()
            self._column.addWidget(body)
        return body

    def add(self, widget: QWidget) -> None:
        _ = self.body
        self._rows.addWidget(widget)

    def add_first(self, widget: QWidget) -> None:
        """A note above the rows."""

        _ = self.body
        self._rows.insertWidget(0, widget)

    def set_note(self, text: str) -> None:
        self.note.setText(text)
        self._speak()

    def set_badge(self, badge: RowBadge | None) -> None:
        if badge == self._shown_badge:
            return
        self._shown_badge = badge
        if self.badge is not None:
            self._badge_row.removeWidget(self.badge)
            self.badge.hide()
            self.badge.deleteLater()
            self.badge = None
        if badge is not None:
            self.badge = make_badge(badge)
            self._badge_row.addWidget(self.badge)
        self._speak()

    def set_open(self, opened: bool) -> None:
        if opened == self.open:
            return
        self.open = opened
        self._arrow.set_open(opened)
        self.header.setProperty("folded", not opened)
        self.header.style().polish(self.header)
        if self._body is not None or opened:
            self.body.setVisible(opened)
        self._speak()

    def _speak(self) -> None:
        parts = [self._name, self.note.text()]
        if self.badge is not None:
            parts.append(self.badge.text())
        self.header.setAccessibleName(", ".join(part for part in parts if part))
        action = m.TOOLS_LIST_FOLD() if self.open else m.TOOLS_LIST_UNFOLD()
        self.header.setAccessibleDescription(action)
        self.header.setToolTip(action)


class ListBanner(QFrame):
    """A line in a coloured box with its buttons; they go under the words where it is narrow.
    ``tone``: "accent", "danger", "ok" or "" (plain)."""

    def __init__(self, name: str, tone: str = "") -> None:
        super().__init__()
        self.setObjectName(name)
        self.setProperty("toolsBanner", tone or "plain")
        row = WordsFirstLayout(self)
        row.setContentsMargins(14, 10, 14, 10)
        self.words = QLabel()
        self.words.setObjectName("toolsBannerWords")
        self.words.setTextFormat(Qt.TextFormat.RichText)
        self.words.setWordWrap(True)
        row.addWidget(self.words)
        self._buttons, self._button_row = button_box()
        row.addWidget(self._buttons)
        self._buttons.hide()
        self.text = ""
        self.hide()

    def set_words(self, title: str, note: str = "") -> None:
        """``title`` in bold, then ``note``; both are plain words."""

        text = f"{title} {note}".strip()
        if text == self.text:
            return
        self.text = text
        self.words.setText(f"<b>{escape(title)}</b> {escape(note)}".strip())
        self.words.setAccessibleName(text)
        self.setAccessibleName(text)

    def add_button(self, name: str, text: str, run: Callable[[], object]) -> QPushButton:
        button = action_button(name, text)
        button.clicked.connect(lambda _checked=False: run())
        self._button_row.addWidget(button)
        self._buttons.show()
        return button


def button_box() -> tuple[QWidget, WrappingRowLayout]:
    """Buttons side by side, on more lines where one is too narrow."""

    box = QWidget()
    box.setObjectName("toolsButtons")
    row = WrappingRowLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    return box, row


def action_button(name: str, text: str, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    if kind:
        button.setProperty("kind", kind)
    button.setMinimumHeight(28)
    return button


class CheckupPanel(QFrame):
    """The Library check-up above the list: when it ran, what it found, and the way in. While the
    Library is empty it says what comes first."""

    def __init__(
        self,
        *,
        check: Callable[[], None],
        review: Callable[[], None],
        add_folder: Callable[[], None] | None,
    ) -> None:
        super().__init__()
        # The guided tour points at this name.
        self.setObjectName("toolsCheckupHeader")
        row = WordsFirstLayout(self)
        row.setContentsMargins(16, 12, 16, 12)
        words = QWidget()
        words.setObjectName("toolsCheckupWords")
        column = QVBoxLayout(words)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        self.title = QLabel(m.TOOLS_CHECK_TITLE())
        self.title.setObjectName("toolsCheckupTitle")
        self.title.setWordWrap(True)
        column.addWidget(self.title)
        self.line = QLabel(m.TOOLS_CHECK_READING())
        self.line.setObjectName("toolsCheckupLine")
        self.line.setWordWrap(True)
        column.addWidget(self.line)
        row.addWidget(words)
        buttons, button_row = button_box()
        row.addWidget(buttons)
        self.check_button = action_button("toolsCheckupAgain", m.TOOLS_CHECK_AGAIN())
        self.check_button.setToolTip(m.TOOLS_CHECK_AGAIN_TIP())
        self.check_button.clicked.connect(lambda: check())
        button_row.addWidget(self.check_button)
        self.review_button = action_button(
            "toolsCheckupReview", m.TOOLS_LIST_SHOW_CHECKUP(), "primary"
        )
        self.review_button.clicked.connect(lambda: review())
        button_row.addWidget(self.review_button)
        self.folder_button = action_button("toolsAddFolder", m.TOOLS_LIST_ADD_FOLDER(), "primary")
        if add_folder is not None:
            self.folder_button.clicked.connect(lambda: add_folder())
        self._can_add = add_folder is not None
        self.folder_button.hide()
        button_row.addWidget(self.folder_button)

    def show_empty(self) -> None:
        """No track in the Library: nothing can be checked yet."""

        self._set(m.TOOLS_LIST_SCAN_FIRST(), m.TOOLS_LIST_SCAN_NOTE())
        self.check_button.hide()
        self.review_button.hide()
        self.folder_button.setVisible(self._can_add)

    def show_result(self, title: str, line: str, findings: int) -> None:
        self._set(title, line)
        self.review_button.setText(
            m.TOOLS_LIST_REVIEW(n=findings) if findings else m.TOOLS_LIST_SHOW_CHECKUP()
        )
        self.check_button.show()
        self.review_button.show()
        self.folder_button.hide()

    def _set(self, title: str, line: str) -> None:
        self.title.setText(title)
        self.line.setText(line)
        self.setAccessibleName(f"{title}. {line}")


class ToolFinder(QLineEdit):
    """The search box. Up and Down go through the results, Enter opens one, Escape clears."""

    moved = Signal(int)
    chosen = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.text().strip():
            self.moved.emit(-1 if key == Qt.Key.Key_Up else 1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.chosen.emit()
        elif key == Qt.Key.Key_Escape and self.text():
            self.clear()
        else:
            super().keyPressEvent(event)
            return
        event.accept()


class ToolSearchResults(QWidget):
    """What the search found, as rows that open their tool; or the closest tools and Help."""

    opened = Signal(object)
    help_asked = Signal(str)

    def __init__(self, *, can_search_help: bool) -> None:
        super().__init__()
        self.setObjectName("toolsResults")
        self.setAccessibleName(m.TOOLS_LIST_RESULTS())
        self._can_search_help = can_search_help
        self._query = ""
        self.matches: tuple[ToolMatch, ...] = ()
        self.rows: list[RowButton] = []
        self.current = -1
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        self._list = QFrame()
        self._list.setObjectName("toolsResultList")
        self._rows = QVBoxLayout(self._list)
        self._rows.setContentsMargins(1, 1, 1, 1)
        self._rows.setSpacing(0)
        column.addWidget(self._list)
        self.keys = QLabel(m.TOOLS_LIST_SEARCH_KEYS())
        self.keys.setObjectName("toolsSearchKeys")
        self.keys.setWordWrap(True)
        column.addWidget(self.keys)
        self.no_match = QLabel()
        self.no_match.setObjectName("toolsNoMatch")
        self.no_match.setTextFormat(Qt.TextFormat.PlainText)
        self.no_match.setWordWrap(True)
        column.addWidget(self.no_match)
        self._closest = QWidget()
        self._closest.setObjectName("toolsClosest")
        self._closest_row = WrappingRowLayout(self._closest)
        self._closest_row.setContentsMargins(0, 0, 0, 0)
        self._closest_row.setSpacing(4)
        self.closest: list[QPushButton] = []
        column.addWidget(self._closest)
        self.help_button = action_button("toolsSearchHelp", "")
        self.help_button.clicked.connect(lambda: self.help_asked.emit(self._query))
        column.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignLeft)

    def show_matches(
        self, query: str, matches: Sequence[ToolMatch], closest: Sequence[ToolMatch] = ()
    ) -> None:
        """The results of ``query``; ``closest`` stands in for them when there is none."""

        self._query = " ".join(query.split())
        changed = tuple(matches) != self.matches
        if changed:
            self._show_rows(matches)
        found = bool(matches)
        self._list.setVisible(found)
        self.keys.setVisible(found)
        self.no_match.setVisible(not found)
        self._closest.setVisible(not found and bool(closest))
        self.help_button.setVisible(not found and self._can_search_help)
        self._show_closest(() if found else closest)
        if not self._query:
            return  # the search was cleared: the whole list is back
        if found:
            if changed:
                announce(self, m.TOOLS_LIST_MATCHED(n=len(self.matches)))
            return
        words = m.TOOLS_LIST_NO_MATCH(query=self._query)
        self.no_match.setText(words)
        self.help_button.setText(m.TOOLS_LIST_SEARCH_HELP(query=self._query))
        if closest:
            words += f" {m.TOOLS_LIST_CLOSEST()} {list_words([match.name for match in closest])}"
        announce(self, words)

    def move_by(self, step: int) -> None:
        """Up or Down: go to the result before or after the chosen one, and say it. The keyboard
        goes along when it is on a result, so that Enter opens the result that was said."""

        if not self.rows:
            return
        on_result = any(row.hasFocus() for row in self.rows)
        self._choose((self.current + step) % len(self.rows))
        if on_result:
            row = self.rows[self.current]
            row.setFocus(Qt.FocusReason.OtherFocusReason)
            show_in_view(row)
            return  # a control that gets the keyboard is said by itself
        match = self.matches[self.current]
        announce(
            self,
            m.TOOLS_LIST_RESULT(name=match.name, number=self.current + 1, total=len(self.rows)),
        )

    def open_current(self) -> bool:
        """Enter: the chosen result, or the only tool that comes close to a typing slip."""

        if not self.matches and len(self.closest) == 1:
            self.closest[0].click()
            return True
        if not 0 <= self.current < len(self.matches):
            return False
        self.opened.emit(self.matches[self.current])
        return True

    @property
    def current_row(self) -> QWidget | None:
        return self.rows[self.current] if 0 <= self.current < len(self.rows) else None

    def _show_rows(self, matches: Sequence[ToolMatch]) -> None:
        for row in self.rows:
            self._rows.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows = []
        self.matches = tuple(matches)
        self.current = -1
        for match in self.matches:
            row = RowButton()
            row.setObjectName(f"toolsResult_{match.action or match.key}")
            row.setProperty("toolsResult", True)
            line = QHBoxLayout(row)
            line.setContentsMargins(14, 9, 14, 9)
            line.addWidget(_words(match.name, match.what, "toolsResult"), 1)
            row.setAccessibleName(match.name)
            row.setAccessibleDescription(match.what)
            row.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            row.clicked.connect(lambda _checked=False, chosen=match: self.opened.emit(chosen))
            row.stepped.connect(self.move_by)
            row.entered.connect(partial(self._choose, len(self.rows)))
            self._rows.addWidget(row)
            self.rows.append(row)
        if self.rows:
            self._choose(0)

    def _choose(self, index: int) -> None:
        for position in {self.current, index}:
            if 0 <= position < len(self.rows):
                row = self.rows[position]
                row.setProperty("chosen", position == index)
                row.style().unpolish(row)
                row.style().polish(row)
        self.current = index

    def _show_closest(self, matches: Sequence[ToolMatch]) -> None:
        while (item := self._closest_row.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self.closest = []
        if not matches:
            return
        label = QLabel(m.TOOLS_LIST_CLOSEST())
        label.setObjectName("toolsClosestLabel")
        self._closest_row.addWidget(label)
        for match in matches:
            button = action_button(f"toolsClosest_{match.key}", match.name, "quiet")
            button.setToolTip(match.what)
            button.clicked.connect(lambda _checked=False, chosen=match: self.opened.emit(chosen))
            self._closest_row.addWidget(button)
            self.closest.append(button)


__all__ = [
    "ALL",
    "ATTENTION",
    "DUPLICATES",
    "DUPLICATES_ENTRY",
    "NEVER",
    "NO_RECORD",
    "READS",
    "RECENT",
    "CheckupPanel",
    "ListBanner",
    "RowBadge",
    "RowButton",
    "RowFacts",
    "ToolFinder",
    "ToolGroupPanel",
    "ToolListRow",
    "ToolSearchResults",
    "action_button",
    "button_box",
    "check_now",
    "group_badge",
    "list_words",
    "make_badge",
    "moment_words",
    "newer_than_check",
    "row_facts",
    "row_touches",
]
