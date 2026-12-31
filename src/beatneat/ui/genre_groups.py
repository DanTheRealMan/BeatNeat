"""The group cards of the Genres page (0.9.9): decide by kind of fix, then look closer.

A check of a big library finds thousands of tracks, and nobody reads them row by row. Each card
is one kind of fix: how many tracks it holds, its commonest changes, where the genres come from
and a tick. The card of the tracks that no repair writes has no tick.

``read_groups`` reads the plan's ``groups`` (``application/genre_repair.groups``), so a card says
what the plan holds, never an estimate. A part of a group is its tracks of one source: the person
can show and repair one source at a time, and a repair marks only the parts that it took.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from html import escape
from typing import Any, Final

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.genre_hierarchy import HIERARCHY_SOURCE
from beatneat.domain.genre_restore import REASON_LABELS, SOURCE_LABELS
from beatneat.messages import Message, display_number
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.genre_repair_text import GENRE_JOINER, LEFT_ALONE, counts_of, label_of
from beatneat.ui.tool_model import Change
from beatneat.ui.wrapping_row import EqualColumnsLayout

CARD_EXAMPLES: Final = 2
# The order of the cards; a reason that is not named here stands before the last one.
_NAMES: Final[dict[str, Message]] = {
    "junk": words.GENRE_REASON_JUNK,
    "missing": words.GENRE_REASON_MISSING,
    "spelling": words.GENRES_SPELLING,
    "merge": words.GENRES_MERGE,
    "list": words.GENRES_LIST,
    "descriptor": words.GENRES_DESCRIPTOR,
    "holiday": words.GENRE_REASON_HOLIDAY,
    "lost": words.GENRES_LOST,
    "hierarchy": words.GENRE_REASON_HIERARCHY,
    LEFT_ALONE: words.GENRES_LEFT,
}
# A Holiday genre is right for most people, so its group waits for a tick.
_UNTICKED: Final = frozenset({"holiday"})
_HELD: Final[dict[str, Message]] = {
    "no_source": words.GENRES_NO_SOURCE,
    "refused": words.GENRES_LETTERS,
    "replaced": words.GENRES_SINCE,
    "content_label": words.GENRES_LABELS,
    "genre_rules": words.GENRES_HELD,
    "one_genre": words.GENRES_ONE_GENRE,
}


# A group's tracks of one source: (group, source).
type Part = tuple[str, str]


@dataclass(frozen=True, slots=True)
class GenreGroup:
    """One kind of fix: its tracks, their size and what would change."""

    key: str
    files: int
    size_bytes: int
    examples: tuple[Change, ...]
    note: str
    # The sources of these tracks, and whether a repair took them all since the check.
    sources: tuple[str, ...] = ()
    done: bool = False

    @property
    def writable(self) -> bool:
        return self.key != LEFT_ALONE

    @property
    def ready(self) -> bool:
        """A repair can take it."""

        return self.writable and not self.done

    @property
    def parts(self) -> frozenset[Part]:
        return frozenset((self.key, source) for source in self.sources)

    @property
    def name(self) -> str:
        message = _NAMES.get(self.key)
        return message() if message is not None else REASON_LABELS.get(self.key, self.key)


def read_groups(
    plan: Mapping[str, Any], *, source: str = "", done: Collection[Part] = ()
) -> tuple[GenreGroup, ...]:
    """The groups that hold a track, in the order of the cards. ``source``: only its tracks.
    ``done``: what a repair took since the check; a group shows what is left of it."""

    found: Mapping[str, Mapping[str, Any]] = plan.get("groups") or {}
    known = [key for key in _NAMES if key != LEFT_ALONE]
    order = [*known, *(key for key in found if key not in _NAMES), LEFT_ALONE]
    settings = plan.get("settings") or {}
    groups = (
        _group(key, found[key], settings, source=source, done=done) for key in order if key in found
    )
    return tuple(group for group in groups if group is not None)


def _group(
    key: str,
    entry: Mapping[str, Any],
    settings: Mapping[str, Any],
    *,
    source: str,
    done: Collection[Part],
) -> GenreGroup | None:
    parts: Mapping[str, Mapping[str, Any]] = entry.get("by_source") or {}
    shown = [name for name in parts if source in {"", name}]
    if source and not shown:
        return None
    left = [name for name in shown if (key, name) not in done]
    taken = left or shown
    if len(taken) < len(parts):
        chosen = [parts[name] for name in taken]
        entry = {
            "files": sum(int(part["files"]) for part in chosen),
            "bytes": sum(int(part["bytes"]) for part in chosen),
            "sources": {name: parts[name]["files"] for name in taken},
            "examples": sorted(
                (example for part in chosen for example in part["examples"]),
                key=lambda example: -int(example["files"]),
            ),
        }
    return GenreGroup(
        key,
        int(entry.get("files") or 0),
        int(entry.get("bytes") or 0),
        tuple(_change(example) for example in entry.get("examples") or ()),
        _note(key, entry, settings),
        tuple(taken),
        done=bool(shown) and not left,
    )


def _change(example: Mapping[str, Any]) -> Change:
    return Change(
        GENRE_JOINER.join(map(str, example.get("current") or ())),
        GENRE_JOINER.join(map(str, example.get("values") or ())),
    )


def _note(key: str, group: Mapping[str, Any], settings: Mapping[str, Any]) -> str:
    """Where the genres of a group come from, or why its tracks are left alone."""

    if key == LEFT_ALONE:
        held = group.get("held") or {}
        return "\n".join(
            _HELD[why](n=int(count)) if why in _HELD else f"{why}: {display_number(int(count))}"
            for why, count in held.items()
        )
    single = settings.get("genre_values") == "single"
    if key == "list":
        return words.GENRES_FROM_LIST_ONE() if single else words.GENRES_FROM_LIST()
    if key == "descriptor" and settings.get("genre_descriptors") == "add_style" and not single:
        return words.GENRES_FROM_DESCRIPTOR()
    fixed = {
        "spelling": words.GENRES_FROM_SPELLING,
        "merge": words.GENRES_FROM_MERGE,
        "hierarchy": words.GENRES_FROM_ORDER,
    }.get(key)
    if fixed is not None:
        return fixed()
    sources = sorted((group.get("sources") or {}).items(), key=lambda item: -int(item[1]))
    return words.GENRES_FROM(sources=counts_of(dict(sources), SOURCE_LABELS)) if sources else ""


class GroupCard(QFrame):
    """A group's tick, name, number, commonest changes and "Look at 1,203"."""

    ticked = Signal()
    look_requested = Signal(str)

    def __init__(self, group: GenreGroup, *, ticked: bool = True) -> None:
        super().__init__()
        # The look of the scope cards; the tick alone says that a group is chosen.
        self.setObjectName("toolPageScopeCard")
        self.group = group
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.tick: QCheckBox | None = None
        if group.writable:
            self.tick = QCheckBox()
            self.tick.setObjectName("genreGroupTick")
            self.tick.setChecked(ticked and not group.done)
            self.set_blocked("")
            self.tick.setAccessibleName(words.GENRES_TICK_NAME(group=group.name, n=group.files))
            if group.done:
                self.tick.setToolTip(words.GENRES_GROUP_DONE())
            self.tick.toggled.connect(lambda _on: self.ticked.emit())
            head.addWidget(self.tick, 0, Qt.AlignmentFlag.AlignTop)
        self.name_label = _label("toolPageHeadline", group.name)
        head.addWidget(self.name_label, 1)
        self.count_label = _label("toolPageHeadline", display_number(group.files), wrap=False)
        head.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(head)
        self.example_label = _label("toolPageMessage", "")
        self.example_label.setTextFormat(Qt.TextFormat.RichText)
        self.example_label.setText("<br>".join(map(_markup, group.examples[:CARD_EXAMPLES])))
        self.example_label.setAccessibleName(
            ". ".join(change.spoken() for change in group.examples[:CARD_EXAMPLES])
        )
        self.example_label.setVisible(bool(group.examples))
        column.addWidget(self.example_label)
        self.note_label = _label("toolPageScopeNote", group.note)
        column.addWidget(self.note_label)
        if not group.writable:
            column.addWidget(_label("toolPageScopeNote", words.GENRES_NEVER_WRITTEN()))
        if group.done:
            column.addWidget(_label("toolPageMessage", words.GENRES_GROUP_DONE()))
        column.addStretch(1)
        self.look_button = QPushButton(words.GENRES_LOOK(n=group.files))
        self.look_button.setObjectName("genreGroupLook")
        self.look_button.setProperty("kind", "quiet")
        self.look_button.setProperty("actionIcon", "none")
        self.look_button.setAccessibleName(words.GENRES_LOOK_NAME(group=group.name, n=group.files))
        self.look_button.clicked.connect(lambda: self.look_requested.emit(group.key))
        column.addWidget(self.look_button, 0, Qt.AlignmentFlag.AlignLeft)

    def set_blocked(self, reason: str) -> None:
        """Why this group can't be ticked now; a repaired group says that itself."""

        if self.tick is not None:
            done = words.GENRES_GROUP_DONE() if self.group.done else ""
            set_action_blocker(self.tick, reason or done)


class GroupCards(QWidget):
    """The cards side by side, as many to a line as fit, and the choice of one source."""

    changed = Signal()
    look_requested = Signal(str)
    source_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageScopeCards")
        self.setAccessibleName(words.GENRES_GROUPS_NAME())
        self.cards: dict[str, GroupCard] = {}
        self._ticks: dict[str, bool] = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        self.source_row = QWidget()
        # A few cards leave room below them, none beside the filter.
        self.source_row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        line = QHBoxLayout(self.source_row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        caption = QLabel(words.GENRES_SOURCE())
        line.addWidget(caption)
        self.source_choice = QComboBox()
        self.source_choice.setObjectName("genresSourceFilter")
        self.source_choice.setAccessibleName(words.GENRES_SOURCE())
        self.source_choice.setToolTip(words.GENRES_SOURCE_TIP())
        self.source_choice.currentIndexChanged.connect(lambda _index: self.source_changed.emit())
        caption.setBuddy(self.source_choice)
        line.addWidget(self.source_choice)
        line.addStretch(1)
        self.source_row.hide()
        column.addWidget(self.source_row)
        self._layout = EqualColumnsLayout(minimum=290)
        self._layout.setSpacing(8)
        column.addLayout(self._layout)
        column.addStretch(1)

    @property
    def source(self) -> str:
        """The one source whose tracks the cards show and Repair takes; "" for all of them."""

        return str(self.source_choice.currentData() or "")

    def offer_sources(self, groups: Sequence[GenreGroup]) -> None:
        """The sources of a new check. The chosen one stays while the check has it."""

        found = dict.fromkeys(source for group in groups for source in group.sources)
        labels = {**SOURCE_LABELS, **HIERARCHY_SOURCE}
        chosen = self.source
        with QSignalBlocker(self.source_choice):
            self.source_choice.clear()
            self.source_choice.addItem(words.GENRE_EVERY_SOURCE(), "")
            for source in sorted(found, key=lambda source: label_of(source, labels).casefold()):
                self.source_choice.addItem(label_of(source, labels), source)
            self.source_choice.setCurrentIndex(max(0, self.source_choice.findData(chosen)))
        self.source_row.setVisible(len(found) > 1)

    def start_ticks(self, groups: Sequence[GenreGroup], *, ticked: bool = True) -> None:
        """The ticks of a new check. Without ``ticked`` no group starts chosen: nothing could
        undo its repair."""

        self._ticks = {group.key: ticked and group.key not in _UNTICKED for group in groups}

    def untick(self, keys: Collection[str]) -> None:
        """These groups are not chosen any more. Their cards show it the next time they are
        shown."""

        self._ticks.update(dict.fromkeys(keys, False))

    def show_groups(self, groups: Sequence[GenreGroup]) -> None:
        """Show these groups; the ticks stay, also of the groups that are not shown."""

        for card in self.cards.values():
            self._layout.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.cards = {}
        for group in groups:
            card = GroupCard(group, ticked=self._ticks.get(group.key, False))
            card.ticked.connect(self._ticked)
            card.look_requested.connect(self.look_requested)
            self._layout.addWidget(card)
            self.cards[group.key] = card

    def _ticked(self) -> None:
        for key, card in self.cards.items():
            if card.tick is not None and not card.group.done:
                self._ticks[key] = card.tick.isChecked()
        self.changed.emit()

    @property
    def groups(self) -> tuple[GenreGroup, ...]:
        return tuple(card.group for card in self.cards.values())

    def ticked(self) -> tuple[GenreGroup, ...]:
        return tuple(
            card.group for card in self.cards.values() if card.tick and card.tick.isChecked()
        )

    def tick_all(self, on: bool) -> None:
        for card in self.cards.values():
            if card.tick is not None and not card.group.done:
                card.tick.setChecked(on)

    def set_ticks_enabled(self, on: bool, reason: str = "") -> None:
        """While a repair runs, and in a group that it took, the ticks stay as they are."""

        set_action_blocker(self.source_choice, reason, enabled=on)
        for card in self.cards.values():
            card.set_blocked(reason)


def _markup(change: Change) -> str:
    """The genres now in bold, then the genres after (data, escaped)."""

    return f"<b>{escape(change.shown_now())}</b> → {escape(change.shown_after())}"


def _label(name: str, text: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


__all__ = ["LEFT_ALONE", "GenreGroup", "GroupCard", "GroupCards", "Part", "read_groups"]
