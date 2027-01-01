"""One group of Fingerprint look-alikes: its copies side by side, with Keep, Remove and Play.

0.9.10. ``GroupView`` shows the group the page steps through. A card says what its copy is, marks
where it differs from the others and which value is better, and says whether the copy stays. The
page (``look_alikes_page.py``) decides what a choice does; the cards only ask.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.duplicate_service import DuplicateCandidateMember
from beatneat.application.look_alikes import FACTS, Fact, LookAlike
from beatneat.db.plex_facts import PlexFact, PlexFactIdentity
from beatneat.db.repositories import normalize_path
from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_ranking_text import origin_text, sound_text
from beatneat.ui.duplicate_refusals import display_reasons
from beatneat.ui.duplicate_why import ahead_sentence, playback_words
from beatneat.ui.duplicates_presenter import plays, stars
from beatneat.ui.focus_order import leave_arrows_to_page
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.home_running import ElidedLabel
from beatneat.ui.look_alikes_keys import action_of
from beatneat.ui.look_alikes_model import FACT_NAMES, GroupRow, sure_words
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.window_text import format_bytes, format_confidence
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout

# A group with more copies shows this many cards first; a button shows the others.
FIRST_CARDS: Final = 12
_CARD_WIDTH: Final = 250
_CHECK_WORDS: Final = {
    "pass": msg.LOOK_ALIKES_CHECK_PASSED,
    "attention": msg.LOOK_ALIKES_CHECK_NOTED,
    "repairable": msg.LOOK_ALIKES_CHECK_REPAIRABLE,
    "fail": msg.LOOK_ALIKES_CHECK_PROBLEM,
    "damaged": msg.LOOK_ALIKES_CHECK_DAMAGED,
    "outdated": msg.LOOK_ALIKES_CHECK_OLD,
    "not_checked": msg.LOOK_ALIKES_CHECK_NEVER,
}


class _RowWords(QLabel):
    """Words in a wrapping row: as wide as they are, so a line break comes only where the row
    ends (a plain wrapping label asks for a narrow block)."""

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self.text()) + 2 * self.margin() + 2
        return QSize(width, self.heightForWidth(width))


def _label(name: str, style: str = "body", *, text: str = "", row: bool = False) -> QLabel:
    label = _RowWords(text) if row else QLabel(text)
    label.setObjectName(name)
    label.setProperty("typeStyle", style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _pill(name: str, tone: str, emphasis: str, text: str = "") -> QLabel:
    pill = QLabel(text)
    pill.setObjectName(name)
    pill.setProperty("tone", tone)
    pill.setProperty("emphasis", emphasis)
    return pill


def _button(name: str, text: str, tip: str = "", *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    if kind:
        button.setProperty("kind", kind)
    if tip:
        button.setToolTip(tip)
    return button


def saved_plex_words(fact: PlexFact | None) -> str:
    if fact is None:
        return msg.DUP_PLEX_UNKNOWN()
    return msg.DUP_PLEX_SAVED(facts=f"{stars(fact.rating)} · {plays(fact.plays)}")


def fact_words(
    member: DuplicateCandidateMember, fact: Fact, duration: Callable[[float], str]
) -> str:
    """One fact of a copy as people read it."""

    if fact == "quality":
        parts = [member.path.suffix.lstrip(".").upper()]
        if member.bitrate is not None:
            parts.append(msg.LOOK_ALIKES_RATE(rate=round(member.bitrate / 1000)))
        if member.sample_rate is not None:
            parts.append(msg.LOOK_ALIKES_SAMPLES(rate=round(member.sample_rate / 1000, 1)))
        if member.channels == 1:
            parts.append(msg.LOOK_ALIKES_MONO())
        elif member.channels is not None and member.channels > 2:
            parts.append(msg.LOOK_ALIKES_CHANNELS(count=member.channels))
        if member.made_from is not None:
            parts.append(origin_text(member.made_from.phrase))
        if member.sound is not None and (words := sound_text(member.sound.document())):
            parts.append(words)
        return " · ".join(parts)
    if fact == "check":
        if member.playback.decoded is not None and (
            member.damaged or member.integrity == "repairable"
        ):
            return playback_words(member.playback)
        return _CHECK_WORDS[member.integrity]()
    if fact == "length":
        seconds = member.duration_seconds
        return msg.LOOK_UNKNOWN() if seconds is None else duration(seconds)
    if fact == "size":
        return format_bytes(member.size_bytes)
    if fact == "identified":
        if not member.identified_title:
            return msg.LOOK_UNIDENTIFIED()
        names = (member.identified_title, member.identified_artist, member.identified_album)
        words = " · ".join(name for name in names if name)
        score = member.identification_confidence_score
        return words if score is None else f"{words} · {format_confidence(score)}"
    if fact == "tags":
        tags = (member.title, member.artist, member.album)
        return " · ".join(tag for tag in tags if tag) or msg.LOOK_ALIKES_NO_TAGS()
    return msg.LOOK_ALIKES_HAS_COVER() if member.artwork_count else msg.LOOK_ALIKES_NO_COVER()


def held_words(found: LookAlike, held: str) -> str:
    """Why no copy is suggested: in words for this page where it has them, else in those that
    Duplicates has for the same reason."""

    if held == "kept_copy_damaged":
        return msg.LOOK_ALIKES_NONE_SOUND()
    if held == "kept_copy_detail_unproven":
        return msg.LOOK_ALIKES_NONE_DETAIL()
    if held == "kept_copy_unmeasured":
        return msg.LOOK_ALIKES_NONE_MEASURED()
    if held == "kept_copy_origin_unclear" and found.unread:
        return msg.LOOK_ALIKES_NONE_UNREAD()
    if held == "kept_copy_origin_unclear" and found.lossless_beside_lossy:
        return msg.LOOK_ALIKES_NONE_PROVEN()
    reason = display_reasons.get(held)
    return msg.LOOK_ALIKES_NONE_HELD(reason=reason) if reason else msg.LOOK_ALIKES_NO_SUGGESTION()


def suggestion_words(found: LookAlike) -> str:
    """Which copy BeatNeat would keep and why, or why it names none."""

    if found.held is not None:
        return held_words(found, found.held)
    number = next(at for at, each in enumerate(found.members, 1) if each.path == found.suggested)
    words = [msg.LOOK_ALIKES_SUGGEST(number=number), ahead_sentence(found.decided_by)]
    if found.suggested_unchecked:
        words.append(msg.LOOK_ALIKES_SUGGEST_UNCHECKED())
    return " ".join(sentence for sentence in words if sentence)


class CopyPanel(QFrame):
    """One copy. A click or a focused control makes it the current one, which the keys act on."""

    entered = Signal(object)
    keep_chosen = Signal(object, bool)
    play_asked = Signal(object)

    def __init__(
        self,
        row: GroupRow,
        member: DuplicateCandidateMember,
        number: int,
        duration: Callable[[float], str],
    ) -> None:
        super().__init__()
        self.path = member.path
        self.identity = PlexFactIdentity(
            member.inventory_record_id,
            normalize_path(member.path),
            member.size_bytes,
            member.modified_time_ns,
        )
        self.number = number
        # The scope cards' frame: a border, and the accent around the chosen one.
        self.setObjectName("toolPageScopeCard")
        self.setProperty("chosen", False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.went = member.path in row.removed
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 12)
        column.setSpacing(6)
        head = WrappingRowLayout()
        head.setSpacing(8)
        kind = member.path.suffix.lstrip(".").upper()
        self.title = _label(
            "lookAlikesCopyTitle",
            "heading",
            text=msg.LOOK_ALIKES_COPY_TITLE(number=number, format=kind),
        )
        self.title.setWordWrap(False)
        head.addWidget(self.title)
        self.suggested = _pill(
            "lookAlikesSuggested", "accent", "outline", msg.LOOK_ALIKES_SUGGESTED()
        )
        self.suggested.setToolTip(msg.LOOK_ALIKES_SUGGESTED_TIP())
        self.suggested.setVisible(member.path == row.found.suggested)
        head.addWidget(self.suggested)
        self.own: QLabel | None = None
        if (song := row.found.own.get(member.path)) is not None:
            words = msg.LOOK_ALIKES_OWN_COPY(name=Path(song).name)
            self.own = _pill("lookAlikesOwnCopy", "neutral", "outline", words)
            self.own.setToolTip(msg.LOOK_ALIKES_OWN_COPY_TIP(path=song))
            head.addWidget(self.own)
        self.state = _pill("lookAlikesCopyState", "ok", "solid")
        head.addWidget(self.state)
        column.addLayout(head)
        self.file = ElidedLabel(
            "lookAlikesCopyFile", style="bodyStrong", mode=Qt.TextElideMode.ElideMiddle
        )
        self.file.set_full_text(member.path.name)
        column.addWidget(self.file)
        self.folder = ElidedLabel(
            "lookAlikesCopyFolder", style="caption", mode=Qt.TextElideMode.ElideMiddle
        )
        self.folder.set_full_text(str(member.path.parent))
        self.folder.setToolTip(str(member.path))
        column.addWidget(self.folder)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        self.values: dict[str, QLabel] = {}
        for line, fact in enumerate(FACTS):
            self._add_fact(grid, line, fact, row, member, duration)
        column.addLayout(grid)
        self.plex = _label("lookAlikesPlex", "caption")
        column.addWidget(self.plex)
        self.bytes = _label("lookAlikesCopyBytes", "caption")
        self.bytes.hide()
        column.addWidget(self.bytes)
        column.addStretch(1)
        foot = WrappingRowLayout()
        foot.setSpacing(8)
        self.play_button = _button(
            "lookAlikesPlayButton", msg.DUP_CARD_PLAY(), msg.LOOK_ALIKES_PLAY_TIP()
        )
        self.play_button.clicked.connect(lambda: self.play_asked.emit(self.path))
        self.set_playing(False)
        self.play_button.setEnabled(not self.went)
        foot.addWidget(self.play_button)
        self.choice = Segmented(
            "lookAlikesChoice",
            msg.LOOK_ALIKES_COPY_TITLE(number=number, format=kind),
            (("keep", msg.LOOK_ALIKES_KEEP()), ("remove", msg.DUP_CARD_DROP())),
            arrows_choose=False,
        )
        # Left and Right go to the copy beside this one, from every button too.
        leave_arrows_to_page(self.play_button)
        for value, tip in (
            ("keep", msg.LOOK_ALIKES_KEEP_TIP()),
            ("remove", msg.LOOK_ALIKES_REMOVE_TIP()),
        ):
            button = self.choice.button(value)
            if button is not None:
                button.setToolTip(tip)
        self.choice.changed.connect(lambda value: self.keep_chosen.emit(self.path, value == "keep"))
        foot.addWidget(self.choice)
        column.addLayout(foot)
        # A focused button makes its copy the current one too.
        for button in (self.play_button, self.choice.button("keep"), self.choice.button("remove")):
            if button is not None:
                button.installEventFilter(self)
        self.set_choice(row)

    def _add_fact(
        self,
        grid: QGridLayout,
        line: int,
        fact: Fact,
        row: GroupRow,
        member: DuplicateCandidateMember,
        duration: Callable[[float], str],
    ) -> None:
        better = row.found.differs.get(fact)
        name, words = FACT_NAMES[fact](), fact_words(member, fact, duration)
        key = _label("lookAlikesFactName", "caption", text=name)
        grid.addWidget(key, line, 0, Qt.AlignmentFlag.AlignTop)
        value = _label(
            f"lookAlikesFact_{fact}", "body" if better is None else "bodyStrong", text=words
        )
        spoken = f"{name}: {words}"
        cell = QHBoxLayout()
        cell.setSpacing(6)
        cell.addWidget(value, 1)
        distinction = {
            "quality": msg.LOOK_ALIKES_HIGHER_RATE,
            "tags": msg.LOOK_ALIKES_MORE_TAGS,
            "identified": msg.LOOK_ALIKES_IDENTIFIED,
        }.get(fact)
        if distinction and better and member.inventory_record_id in better:
            cell.addWidget(
                _pill("lookAlikesBetter", "neutral", "outline", distinction()),
                0,
                Qt.AlignmentFlag.AlignTop,
            )
            spoken = f"{spoken}, {distinction()}"
        value.setAccessibleName(spoken)
        grid.addLayout(cell, line, 1)
        self.values[fact] = value

    def set_choice(self, row: GroupRow) -> None:
        """Say whether the copy stays. Until the group is decided every copy does."""

        goes = self.path in row.marked
        tone, emphasis, words = (
            ("neutral", "solid", msg.LOOK_ALIKES_CHIP_REMOVED())
            if self.went
            else ("danger", "solid", msg.LOOK_ALIKES_GOES())
            if goes
            else ("ok", "solid", msg.LOOK_ALIKES_STAYS())
        )
        self.state.setText(words)
        if self.state.property("tone") != tone:
            self.state.setProperty("tone", tone)
            self.state.setProperty("emphasis", emphasis)
            restyle(self.state)
        self.choice.set_value("remove" if goes else "keep", quiet=True)
        self.choice.setVisible(not row.gone and not self.went)
        self.setAccessibleName(f"{self.title.text()}, {self.path.name}, {words}")

    def set_current(self, current: bool) -> None:
        if self.property("chosen") != current:
            self.setProperty("chosen", current)
            restyle(self)

    def set_playing(self, playing: bool) -> None:
        self.play_button.setText(msg.LOOK_STOP() if playing else msg.DUP_CARD_PLAY())
        spoken = msg.LOOK_ALIKES_STOP_COPY if playing else msg.LOOK_ALIKES_PLAY_COPY
        self.play_button.setAccessibleName(spoken(number=self.number, name=self.path.name))

    def set_bytes(self, words: str) -> None:
        self.bytes.setText(words)
        self.bytes.setVisible(bool(words))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.entered.emit(self.path)
        super().mousePressEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:
        self.entered.emit(self.path)
        super().focusInEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            self.entered.emit(self.path)
        return super().eventFilter(watched, event)


@dataclass(frozen=True, slots=True)
class GroupPlace:
    """Where the group stands in the list the page steps through."""

    at: int
    total: int


class GroupView(QWidget):
    """The group's name, why it is sure or not, its copies, and what to do with it."""

    keep_chosen = Signal(object, bool)
    play_asked = Signal(object)
    # A key was pressed (``look_alikes_keys``): "next", "keep", "3"…
    key_pressed = Signal(str)
    # The current copy moved by a key: the page scrolls to its card.
    moved_to = Signal(object)
    copies_shown = Signal()

    def __init__(self, duration: Callable[[float], str]) -> None:
        super().__init__()
        self.setObjectName("lookAlikesGroup")
        self._duration = duration
        self.cards: list[CopyPanel] = []
        self.row: GroupRow | None = None
        self.current: Path | None = None
        self._playing: Path | None = None
        # Gives a new card its right-click menu.
        self.menu_hook: Callable[[CopyPanel], object] | None = None
        self._bytes: dict[str, tuple[str, Mapping[Path, str]]] = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        line = WrappingRowLayout()
        line.setSpacing(8)
        self.list_button = _button(
            "lookAlikesListButton", msg.LOOK_ALIKES_TO_LIST(), msg.LOOK_ALIKES_TO_LIST_TIP()
        )
        line.addWidget(self.list_button)
        self.title_label = _label("lookAlikesSong", "heading", row=True)
        line.addWidget(self.title_label)
        self.place_label = _label("lookAlikesPlace", "caption")
        self.place_label.setWordWrap(False)
        line.addWidget(self.place_label)
        line.addStretch()
        self.previous_button = _button(
            "lookAlikesPreviousButton", msg.LOOK_ALIKES_PREVIOUS(), msg.LOOK_ALIKES_PREVIOUS_TIP()
        )
        line.addWidget(self.previous_button)
        self.next_button = _button(
            "lookAlikesNextButton", msg.LOOK_ALIKES_NEXT(), msg.LOOK_ALIKES_NEXT_TIP()
        )
        line.addWidget(self.next_button)
        column.addLayout(line)
        why = WrappingRowLayout()
        why.setSpacing(8)
        self.sure_pill = _pill("lookAlikesSure", "ok", "solid")
        why.addWidget(self.sure_pill)
        self.why_label = _label("lookAlikesWhy", row=True)
        why.addWidget(self.why_label)
        self.suggestion_label = _label("lookAlikesSuggestion", row=True)
        why.addWidget(self.suggestion_label)
        column.addLayout(why)
        self.decision_label = _label("lookAlikesDecision", "bodyStrong")
        column.addWidget(self.decision_label)
        actions = WrappingRowLayout()
        actions.setSpacing(8)
        self.suggested_button = _button(
            "lookAlikesKeepSuggestedButton",
            msg.LOOK_ALIKES_KEEP_SUGGESTED(),
            msg.LOOK_ALIKES_KEEP_SUGGESTED_TIP(),
            kind="primary",
        )
        actions.addWidget(self.suggested_button)
        self.all_button = _button(
            "lookAlikesKeepAllButton", msg.LOOK_ALIKES_KEEP_ALL(), msg.LOOK_ALIKES_KEEP_ALL_TIP()
        )
        actions.addWidget(self.all_button)
        self.undo_button = _button(
            "lookAlikesUndoChoiceButton",
            msg.LOOK_ALIKES_UNDO_CHOICE(),
            msg.LOOK_ALIKES_UNDO_CHOICE_TIP(),
        )
        actions.addWidget(self.undo_button)
        self.bytes_button = _button(
            "lookAlikesBytesButton", msg.DUP_CARD_BYTES(), msg.DUP_CARD_BYTES_TIP()
        )
        actions.addWidget(self.bytes_button)
        column.addLayout(actions)
        self.bytes_label = _label("lookAlikesBytesResult", "caption")
        self.bytes_label.hide()
        column.addWidget(self.bytes_label)
        self._columns = EqualColumnsLayout(minimum=_CARD_WIDTH)
        self._columns.setSpacing(10)
        column.addLayout(self._columns)
        self.more_button = _button("lookAlikesMoreCopiesButton", "")
        self.more_button.clicked.connect(lambda: self._add_cards(None))
        self.more_button.hide()
        column.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)
        # What the player says. It stands below the copies, so they don't move when a song starts.
        self.player_label = _label("lookAlikesPlayer", "caption")
        self.player_label.hide()
        column.addWidget(self.player_label)
        self.keys_label = _label("lookAlikesKeys", "caption", text=msg.LOOK_ALIKES_KEYS())
        column.addWidget(self.keys_label)
        leave_arrows_to_page(
            self.list_button,
            self.previous_button,
            self.next_button,
            self.suggested_button,
            self.all_button,
            self.undo_button,
            self.bytes_button,
            self.more_button,
        )
        # The room under a short group stays here, below the keys.
        column.addStretch(1)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

    # The group ---------------------------------------------------------------------------------

    def show_group(self, row: GroupRow, place: GroupPlace) -> None:
        """Show ``row``. The best copy is the current one, or the one that was, when the same
        group is shown again."""

        same = self.row is not None and self.row.key == row.key
        before = self.current if same else None
        focused = QApplication.focusWidget()
        held = same and any(
            card is focused or (focused is not None and card.isAncestorOf(focused))
            for card in self.cards
        )
        self.row = row
        self._clear_cards()
        found = row.found
        self.title_label.setText(found.song)
        self.place_label.setText(msg.LOOK_ALIKES_PLACE(at=place.at + 1, total=place.total))
        self.previous_button.setEnabled(place.at > 0)
        self.next_button.setEnabled(place.at + 1 < place.total)
        self.sure_pill.setText(msg.LOOK_ALIKES_SURE() if found.sure else msg.LOOK_ALIKES_EAR())
        self.sure_pill.setProperty("tone", "ok" if found.sure else "neutral")
        self.sure_pill.setProperty("emphasis", "solid" if found.sure else "outline")
        restyle(self.sure_pill)
        self.why_label.setText(sure_words(found))
        self._add_cards(FIRST_CARDS)
        summary, words = self._bytes.get(row.key, ("", {}))
        self._show_bytes(summary, words)
        self.refresh()
        shown = [card.path for card in self.cards]
        self.set_current(
            next((path for path in (before, found.order[0]) if path in shown), shown[0])
        )
        if held:
            self.focus_copy()

    def _clear_cards(self) -> None:
        for card in self.cards:
            self._columns.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.cards = []

    def _add_cards(self, limit: int | None) -> None:
        row = self.row
        if row is None:
            return
        members = row.found.members
        for number in range(len(self.cards), len(members) if limit is None else limit):
            if number >= len(members):
                break
            card = CopyPanel(row, members[number], number + 1, self._duration)
            card.plex.setText(saved_plex_words(None))
            card.entered.connect(self.set_current)
            card.keep_chosen.connect(self.keep_chosen)
            card.play_asked.connect(self.play_asked)
            card.set_playing(card.path == self._playing)
            self._columns.addWidget(card)
            self.cards.append(card)
            if self.menu_hook is not None:
                self.menu_hook(card)
        self.copies_shown.emit()
        left = len(members) - len(self.cards)
        self.more_button.setText(msg.LOOK_ALIKES_MORE_COPIES(n=left))
        self.more_button.setToolTip(self.more_button.text())
        self.more_button.setVisible(left > 0)
        _summary, words = self._bytes.get(row.key, ("", {}))
        for card in self.cards:
            card.set_bytes(words.get(card.path, ""))

    def show_plex(self, facts: tuple[PlexFact, ...]) -> None:
        current = {fact.identity: fact for fact in facts}
        for card in self.cards:
            card.plex.setText(saved_plex_words(current.get(card.identity)))

    def refresh(self) -> None:
        """Follow the group's decision."""

        row = self.row
        if row is None:
            return
        for card in self.cards:
            card.set_choice(row)
        self.decision_label.setText(self._decision(row))
        self.suggestion_label.setText(suggestion_words(row.found))
        self.suggestion_label.setVisible(not row.gone)
        self.suggested_button.setEnabled(row.found.suggested is not None and not row.gone)

    @staticmethod
    def _decision(row: GroupRow) -> str:
        if row.gone:
            words = msg.LOOK_ALIKES_ONE_LEFT()
        elif row.remove is None:
            words = msg.LOOK_ALIKES_NOTHING_MARKED()
        elif not row.remove:
            words = msg.LOOK_ALIKES_KEPT_ALL()
        else:
            stay = row.found.group.total_members - len(row.remove)
            words = msg.LOOK_ALIKES_MARKED(stay=stay, n=len(row.remove))
        return " ".join(part for part in (row.note, words) if part)

    # The current copy --------------------------------------------------------------------------

    def set_current(self, path: object) -> None:
        if not any(card.path == path for card in self.cards):
            return
        self.current = path if isinstance(path, Path) else None
        for card in self.cards:
            card.set_current(card.path == path)

    def step_copy(self, by: int) -> None:
        """Make the copy beside the current one current, and bring it into view."""

        at = next((at for at, card in enumerate(self.cards) if card.path == self.current), 0)
        at = max(0, min(len(self.cards) - 1, at + by))
        self.focus_copy(self.cards[at].path)

    def focus_copy(self, path: Path | None = None) -> None:
        wanted = path or self.current
        card = next((card for card in self.cards if card.path == wanted), None)
        if card is None:
            return
        self.set_current(card.path)
        # A new column is shown only in the next round of events, and the focus would wait for it.
        card.show()
        card.setFocus(Qt.FocusReason.OtherFocusReason)
        self.moved_to.emit(card)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """The page's keys, from any copy or button that did not take the key itself."""

        if action := action_of(event):
            self.key_pressed.emit(action)
            event.accept()
            return
        super().keyPressEvent(event)

    # Listening and the byte check --------------------------------------------------------------

    def set_playing(self, path: Path | None) -> None:
        self._playing = path
        for card in self.cards:
            card.set_playing(card.path == path)

    def show_playback(self, message: str) -> None:
        self.player_label.setText(message)
        self.player_label.setVisible(bool(message))

    def set_bytes(self, key: str, summary: str, words: Mapping[Path, str]) -> None:
        """What a byte check of ``key`` found. It stays until the group is read again."""

        self._bytes[key] = (summary, dict(words))
        if self.row is not None and self.row.key == key:
            self._show_bytes(summary, words)

    def forget_bytes(self, keys: Iterable[str] | None = None) -> None:
        """These groups (None: all of them) were read again, so an earlier answer is over."""

        for key in tuple(self._bytes) if keys is None else keys:
            self._bytes.pop(key, None)
        summary, words = self._bytes.get("" if self.row is None else self.row.key, ("", {}))
        self._show_bytes(summary, words)

    def _show_bytes(self, summary: str, words: Mapping[Path, str]) -> None:
        self.bytes_label.setText(summary)
        self.bytes_label.setVisible(bool(summary))
        for card in self.cards:
            card.set_bytes(words.get(card.path, ""))


__all__ = ["FIRST_CARDS", "CopyPanel", "GroupPlace", "GroupView", "fact_words", "suggestion_words"]
