"""Review's hover card (0.8.x unreleased, part H; the approved design).

Hovering a row of Review's proposal queue for about a second (0.8.65: twice the half second of
before) shows a short card with the gist of the proposal, built from the same structured why as
the Why this proposal area (``domain/why.py``), in the design's order:

1. the header: the state pill (Needs review, Ready, Approved, Applied) and the file name, elided
   and muted;
2. a damaged file's damage first, in the damage banner's words;
3. the verdict: one or two sentences, the names in bold;
4. the Song match and Album choice meters (the value, a bar and the word);
5. only the values that change, the old value struck through, → and the new one; an album that
   is already right says "✓ already right";
6. "Check before approving" (or "Listen before approving"): at most two reasons (one that asks
   for a listen first, then doubts about the file or the song, then the engine's warnings, then
   the rest), then "and N more in Why this proposal"; left out when there is no reason;
7. the footer: the sources by verdict (a dot and the words: agree, disagree, used), the rules
   checked and "Details below · E evidence".

With several rows selected, hovering one of them summarises the selection instead ("3 need
review · 1 asks for a listen"). ``review_row_hover`` chooses the card (default), a plain
tooltip with the path and the verdict (``short_text``) or nothing (``off``).

**Speed.** Nothing here runs while the table paints: the pointer's row is looked up on a mouse
move, the delay is a single-shot timer, and the why is built only for the row the pointer rests
on, off the GUI thread (``TaskRunner``), then remembered by candidate id (``HoverWhyCache``) for
the next hover. A card whose row the pointer left before its why was ready is dropped. Leaving
the row and the card, scrolling, Esc, another window or the queue reloading closes it.

**Place.** 0.8.65: the card follows the pointer. It opens beside the pointer,
just under the hovered row, and moves with the pointer along that row; at the window's right edge
it goes to the pointer's left, and with no room below the row it goes above it, always inside the
window.

**Accessibility.** The card never takes the keyboard focus (the keyboard path is the Why area and
the evidence drawer); meaning never rests on colour alone (words beside every dot, ✓ and !
marks, strike-through); every colour is a theme token (``ui/review_theme.py``). It shows no rule
code or version number and never writes anything.
"""

from __future__ import annotations

import html
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Final, Literal

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QCursor, QFontMetrics, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.metadata_comparison import (
    describe_difference,
    difference_runs,
)
from beatneat.application.review_rows import REVIEW_FIELD_LABELS, review_field_pairs
from beatneat.application.why_rules import RULES_BY_ID
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.why import WhyDocument, WhyMeter, WhyReviewReason, WhySegment
from beatneat.messages import Message, inline_field, viewing_draft
from beatneat.ui import messages_review
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.help_panel import KeyHint
from beatneat.ui.help_topics import KeyHintSpec
from beatneat.ui.review_comparison_label import highlighted_difference
from beatneat.ui.review_confidence import review_confidence
from beatneat.ui.review_items import review_damage_lines, review_values_differ
from beatneat.ui.review_labels import difference_label, facet_label
from beatneat.ui.review_removals import removal_summary, removed
from beatneat.ui.review_why_panel import WhyMeterBar, review_why_extras
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.why_reasons import display_reason
from beatneat.ui.why_values import display_meter
from beatneat.ui.why_verdict import display_verdict
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

HoverMode = Literal["card", "short_text", "off"]
HOVER_MODES: Final[tuple[str, ...]] = ("card", "short_text", "off")
# The wait over a row before the card appears: 0.8.65 twice the design's half
# second.
PREVIOUS_HOVER_DELAY_MS: Final = 500
HOVER_DELAY_MS: Final = 2 * PREVIOUS_HOVER_DELAY_MS
# How far the card keeps from the pointer, beside it.
POINTER_GAP: Final = 16
# The pointer may cross the gap between the row and the card without closing it.
CLOSE_GRACE_MS: Final = 250
# Keys that do nothing alone: the card stays while one is held.
_HELD_KEYS: Final = frozenset(
    {Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta}
)
# At most about 420 px wide, and never taller than the window (less this margin).
CARD_MAX_WIDTH: Final = 420
WINDOW_MARGIN: Final = 8
# How many reasons the card lists before "and N more in Why this proposal".
MAX_CHECKS: Final = 2
# How many damage findings follow the damage line.
MAX_DAMAGE_LINES: Final = 2
# Whys remembered by candidate id (a hover of a row seen before shows at once).
CACHE_SIZE: Final = 512
# The pill's words, by state.
_STATES: Final = {
    "review": words.NEEDS_REVIEW,
    "ready": words.LIBRARY_BADGE_READY,
    "approved": words.LIBRARY_BADGE_APPROVED,
    "applied": words.LIBRARY_BADGE_APPLIED,
    "undone": messages_review.UNDONE_ROW,
    "kept": words.WHY_KEPT,
}
STATE_WORDS: Final = {key: message.text for key, message in _STATES.items()}


def _change_label(name: str) -> str:
    key = "album_artist" if name == "names" else name
    return facet_label(f"change:{key}", REVIEW_FIELD_LABELS[key])


# -- what the card says (no widgets) ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HoverChange:
    """One value the proposal changes (``old`` → ``new``), or the album kept (``kept``)."""

    label: str
    new: str
    old: str | None = None
    kept: bool = False

    @property
    def difference_label(self) -> str:
        return "" if self.kept else difference_label(describe_difference(self.old, self.new))


@dataclass(frozen=True, slots=True)
class HoverSourceCount:
    """The sources with one verdict: ``agree``, ``disagree`` or ``used``, and the words."""

    verdict: Literal["agree", "disagree", "used"]
    count: int
    text: str


@dataclass(frozen=True, slots=True)
class HoverCardContent:
    """Everything one card shows, in order (see the module)."""

    state: str
    file_name: str
    path: str
    verdict: tuple[WhySegment, ...]
    song_match: WhyMeter
    album_choice: WhyMeter | None
    changes: tuple[HoverChange, ...] = ()
    checks: tuple[str, ...] = ()
    more_checks: int = 0
    listen: bool = False
    damage: tuple[str, ...] = ()
    sources: tuple[HoverSourceCount, ...] = ()
    rules_checked: int = 0

    @property
    def state_word(self) -> str:
        return _STATES.get(self.state, words.NEEDS_REVIEW)()

    @property
    def verdict_text(self) -> str:
        return "".join(segment.text for segment in self.verdict)

    @property
    def check_title(self) -> str:
        return words.WHY_LISTEN() if self.listen else words.WHY_CHECK()

    @property
    def more_text(self) -> str:
        return words.QUEUE_CHECK_MORE(n=self.more_checks) if self.more_checks else ""

    @property
    def rules_text(self) -> str:
        if not self.rules_checked:
            return ""
        return words.QUEUE_CHECKED(n=self.rules_checked)

    def texts(self) -> list[str]:
        """Every string the card shows, in order (the guard tests check them all)."""

        lines = [self.state_word, self.file_name, *self.damage, self.verdict_text]
        for meter in (self.song_match, self.album_choice):
            if meter is not None:
                lines.extend((meter.label, meter.value, meter.word))
        for change in self.changes:
            lines.append(change.label)
            if change.kept:
                lines.extend((change.new, words.QUEUE_CORRECT()))
            else:
                lines.extend(
                    value for value in (change.old, change.new, change.difference_label) if value
                )
        if self.checks:
            lines.extend((self.check_title, *self.checks))
            if self.more_text:
                lines.append(self.more_text)
        lines.extend(source.text for source in self.sources)
        if self.rules_text:
            lines.append(self.rules_text)
        lines.extend((words.QUEUE_DETAILS(), "E", inline_field(words.DETAIL_HEADING())))
        return [line for line in lines if line]


def hover_state(item: ReviewQueueItem, document: WhyDocument | None = None) -> str:
    """The pill's state: applied, approved, kept, needs review, or ready (a proposal waiting
    for a decision that the engine does not ask a person to check)."""

    if item.apply_undone:
        return "undone"
    if item.candidate_status == "applied":
        return "applied"
    if item.review_state == ReviewState.APPROVED.value:
        return "approved"
    if item.review_state == ReviewState.REJECTED.value:
        return "kept"
    if item.review_state == ReviewState.REQUIRED.value and (
        document is None or document.review.required or document.review.reasons
    ):
        return "review"
    return "ready"


def _file_name(path: str) -> str:
    return PureWindowsPath(path).name or path


def _same(left: str | None, right: str | None) -> bool:
    return not review_values_differ(left, right)


def hover_changes(item: ReviewQueueItem, document: WhyDocument) -> tuple[HoverChange, ...]:
    """Only the values the proposal changes, in the why's order; the album kept says so.

    The why's steps say which values change (``changed``); the old value is the file's current
    one. A song that changes is shown as its title and artist, each only when it differs.
    """

    changes: list[HoverChange] = []
    values = {
        "album": (item.current_album, item.proposed_album),
        "date": (item.current_date, item.proposed_date),
        "names": (item.current_album_artist, item.proposed_album_artist),
        "genre": (
            "; ".join(split_genre_values((item.current_genre,))),
            "; ".join(split_genre_values((item.proposed_genre,))) if item.proposed_genre else None,
        ),
    }
    for step in document.steps:
        if step.field == "song":
            for key, song_before, song_after in (
                ("title", item.current_title, item.proposed_title),
                ("artist", item.current_artist, item.proposed_artist),
            ):
                if song_after and not _same(song_before, song_after):
                    changes.append(HoverChange(_change_label(key), song_after, song_before or None))
            continue
        if step.field not in values or step.field in item.cleared_fields:
            continue
        old, new = values[step.field]
        if new is None and step.changed and step.field != "genre":
            new = step.value
        if new and not _same(old, new):
            changes.append(HoverChange(_change_label(step.field), new, old or None))
        elif step.field == "album":
            changes.append(HoverChange(_change_label("album"), step.value, kept=True))
    # A manual approval can remove fields absent from the recorded explanation.
    if item.cleared_fields:
        changes.extend(
            HoverChange(_change_label(name), removed(), before)
            for name, before, _ in review_field_pairs(item)
            if name in item.cleared_fields
        )
    for label, old, new in (
        (words.FIELD_COMPOSER(), item.current_composer, item.proposed_composer),
        (words.FIELD_PRODUCER(), item.current_producer, item.proposed_producer),
        (words.FIELD_PUBLISHER(), item.current_publisher, item.proposed_publisher),
    ):
        if new and not _same(old, new):
            changes.append(HoverChange(label, new, old or None))
    return tuple(changes)


def hover_reasons(
    item: ReviewQueueItem, document: WhyDocument, state: str
) -> tuple[WhyReviewReason, ...]:
    """The reasons to check before approving (none once the proposal is approved or applied):
    the engine's, then the ones Review adds for the file itself, as the Why area lists them."""

    if state in {"approved", "applied", "undone", "kept"}:
        return ()
    extra, _notes = review_why_extras(item)
    return prioritized_reasons((*document.review.reasons, *extra))


def _reason_priority(reason: WhyReviewReason) -> tuple[int, int]:
    if reason.listen:
        return (0, 0)
    if reason.rule is None or reason.rule.group == "identity":
        # Review's own phrases for the file (its audio, its length) and doubts about which
        # song it is.
        return (1, 0)
    spec = RULES_BY_ID.get(reason.rule.id)
    if spec is not None and spec.role == "flag":
        return (2, 0)
    return (3, spec.rank if spec is not None else 50)


def prioritized_reasons(reasons: Sequence[WhyReviewReason]) -> tuple[WhyReviewReason, ...]:
    """The reasons in the order the card lists its two: those that ask for a listen, then
    doubts about the file or which song it is, then the engine's warnings, then the rest by the
    deciding rule's precedence; the why's own order breaks ties. Why this proposal lists them all
    in the why's order."""

    ranked = sorted(enumerate(reasons), key=lambda pair: (*_reason_priority(pair[1]), pair[0]))
    return tuple(reason for _index, reason in ranked)


def hover_sources(document: WhyDocument) -> tuple[HoverSourceCount, ...]:
    """The sources by verdict: those that agree (a source that leads agrees), disagree and
    were used. The first count names the noun ("2 sources agree · 1 disagrees · 3 used")."""

    agree = sum(1 for source in document.sources if source.verdict in {"agrees", "leads"})
    disagree = sum(1 for source in document.sources if source.verdict == "disagrees")
    used = sum(1 for source in document.sources if source.verdict == "used")
    groups: tuple[tuple[Literal["agree", "disagree", "used"], int, Message, Message], ...] = (
        ("agree", agree, words.QUEUE_AGREE, words.QUEUE_AGREE),
        ("disagree", disagree, words.QUEUE_DISAGREE, words.QUEUE_ALSO_DISAGREE),
        ("used", used, words.QUEUE_USED, words.QUEUE_ALSO_USED),
    )
    counts: list[HoverSourceCount] = []
    for verdict, count, first, later in groups:
        if count:
            message = later if counts else first
            counts.append(HoverSourceCount(verdict, count, message(n=count)))
    return tuple(counts)


def hover_card_content(
    item: ReviewQueueItem, document: WhyDocument, *, confidence: WhyMeter | None = None
) -> HoverCardContent:
    """The card of one Review row, from its item and its top candidate's why."""

    state = hover_state(item, document)
    reasons = hover_reasons(item, document, state)
    if viewing_draft() and document.origin == "recorded":
        reasons = tuple(
            display_reason(reason) if reason in document.review.reasons else reason
            for reason in reasons
        )
        if document.wording:
            document = replace(
                document,
                verdict=display_verdict(document),
                song_match=display_meter(document.song_match, document.wording),
                album_choice=display_meter(document.album_choice, document.wording),
            )
    damage: tuple[str, ...] = ()
    if item.damaged_source:
        findings = review_damage_lines(item)
        damage = (words.QUEUE_DAMAGE(), *(f"• {line}" for line in findings[:MAX_DAMAGE_LINES]))
        if len(findings) > MAX_DAMAGE_LINES:
            damage += (words.QUEUE_FINDINGS(n=len(findings) - MAX_DAMAGE_LINES),)
    return HoverCardContent(
        state=state,
        file_name=_file_name(item.path),
        path=item.path,
        verdict=document.verdict,
        song_match=confidence or document.song_match,
        album_choice=None if confidence is not None else document.album_choice,
        changes=hover_changes(item, document),
        checks=tuple(reason.text for reason in reasons[:MAX_CHECKS]),
        more_checks=max(0, len(reasons) - MAX_CHECKS),
        listen=any(reason.listen for reason in reasons),
        damage=damage,
        sources=hover_sources(document),
        rules_checked=document.rules_checked_count,
    )


def hover_short_text(item: ReviewQueueItem, document: WhyDocument | None) -> str:
    """``short_text``: the file's full path and the verdict (a damaged file's damage first)."""

    lines = [item.path]
    if item.damaged_source:
        lines.append(words.QUEUE_DAMAGE())
    if document is not None and document.verdict_text:
        if viewing_draft() and document.origin == "recorded" and document.wording:
            lines.append("".join(part.text for part in display_verdict(document)))
        else:
            lines.append(document.verdict_text)
    if item.cleared_fields:
        lines.append(removal_summary(item.cleared_fields))
    return "\n".join(lines)


def selection_summary(
    items: Sequence[ReviewQueueItem], documents: Mapping[str, WhyDocument]
) -> tuple[str, ...]:
    """The lines summarising several selected rows ("3 need review · 1 asks for a listen")."""

    counts: dict[str, int] = {}
    listen = 0
    damaged = 0
    for item in items:
        document = documents.get(item.top_candidate_id)
        state = hover_state(item, document)
        counts[state] = counts.get(state, 0) + 1
        extra, _notes = review_why_extras(item)
        reasons = (*(document.review.reasons if document is not None else ()), *extra)
        if state not in {"approved", "applied", "undone", "kept"} and any(
            reason.listen for reason in reasons
        ):
            listen += 1
        if item.damaged_source:
            damaged += 1
    parts: list[str] = []
    for state, message in (
        ("review", words.QUEUE_NEEDS_COUNT),
        ("ready", words.QUEUE_READY_COUNT),
        ("approved", words.QUEUE_APPROVED_COUNT),
        ("applied", words.QUEUE_APPLIED_COUNT),
        ("undone", words.RECOVERY_ROW_UNDONE),
        ("kept", words.QUEUE_KEPT_COUNT),
    ):
        count = counts.get(state, 0)
        if count:
            parts.append(message(n=count))
        if state == "review" and listen:
            # The listens qualify the rows that wait for a decision ("3 need review · 1 asks
            # for a listen").
            parts.append(words.QUEUE_LISTEN_COUNT(n=listen))
    lines = [" · ".join(parts)]
    if damaged:
        lines.append(words.QUEUE_DAMAGE_COUNT(n=damaged))
    return tuple(line for line in lines if line)


# -- the cache ---------------------------------------------------------------------------------


class HoverWhyCache:
    """Whys remembered by candidate id, the least recently used dropped first."""

    def __init__(self, capacity: int = CACHE_SIZE) -> None:
        self._capacity = capacity
        self._documents: OrderedDict[str, WhyDocument] = OrderedDict()

    def get(self, candidate_id: str) -> WhyDocument | None:
        document = self._documents.get(candidate_id)
        if document is not None:
            self._documents.move_to_end(candidate_id)
        return document

    def put(self, candidate_id: str, document: WhyDocument) -> None:
        self._documents[candidate_id] = document
        self._documents.move_to_end(candidate_id)
        while len(self._documents) > self._capacity:
            self._documents.popitem(last=False)

    def snapshot(self) -> dict[str, WhyDocument]:
        return dict(self._documents)

    def drop(self, candidate_id: str) -> None:
        self._documents.pop(candidate_id, None)

    def clear(self) -> None:
        self._documents.clear()

    def __contains__(self, candidate_id: object) -> bool:
        return candidate_id in self._documents

    def __len__(self) -> int:
        return len(self._documents)


# -- the widget --------------------------------------------------------------------------------


def _label(text: str, object_name: str, *, wrap: bool = True, rich: bool = False) -> QLabel:
    label = QLabel()
    label.setObjectName(object_name)
    label.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(wrap)
    label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return label


def _clear_layout(layout: QVBoxLayout | QGridLayout | QHBoxLayout | WrappingRowLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            break
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        child = item.layout()
        if child is not None:
            _clear_layout(child)  # type: ignore[arg-type]


class _SourceDot(QWidget):
    """A small round dot whose colour the stylesheet gives by its ``verdict`` property."""

    def __init__(self, verdict: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewHoverDot")
        self.setProperty("verdict", verdict)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedSize(7, 7)


class ReviewHoverCard(QFrame):
    """The hover card (see the module). It floats over the window and never takes focus."""

    pill: QLabel
    file_label: QLabel

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewHoverCard")
        self.setAccessibleName("Proposal summary")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMouseTracking(True)
        self.setMaximumWidth(CARD_MAX_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.content: HoverCardContent | None = None
        self.summary_lines: tuple[str, ...] = ()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.body = QWidget()
        self.body.setObjectName("reviewHoverBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(16, 12, 16, 12)
        self.body_layout.setSpacing(12)
        self.body_scroll = QScrollArea()
        self.body_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setWidget(self.body)
        outer.addWidget(self.body_scroll)
        self.footer = QFrame()
        self.footer.setObjectName("reviewHoverFooter")
        self.footer_layout = WrappingRowLayout(self.footer)
        self.footer_layout.setContentsMargins(16, 8, 16, 8)
        self.footer_layout.setSpacing(12)
        outer.addWidget(self.footer)
        self.hide()

    # -- building -------------------------------------------------------------------------

    def _header(self, word: str, state: str, file_name: str) -> QWidget:
        header = QWidget()
        header.setObjectName("reviewHoverHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        pill = _label(word, "reviewHoverPill", wrap=False)
        pill.setProperty("pillState", state)
        pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        pill.setAccessibleName(words.WHY_STATE(word=word))
        row.addWidget(pill)
        self.file_label = _label("", "reviewHoverFile", wrap=False)
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.file_label.setProperty("fullText", file_name)
        self.file_label.setAccessibleName(file_name)
        row.addWidget(self.file_label, 1)
        self.pill = pill
        return header

    def _elide(self, label: QLabel, text: str, width: int) -> None:
        label.ensurePolished()
        metrics = QFontMetrics(label.font())
        label.setText(metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, max(40, width)))

    def _meters(self, song: WhyMeter, album: WhyMeter | None) -> QWidget:
        holder = QWidget()
        holder.setObjectName("reviewHoverMeters")
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        for role, meter in (("song", song), ("album", album)):
            if meter is None:
                continue
            box = QWidget()
            box.setObjectName(f"reviewHover{role.title()}Meter")
            column = QVBoxLayout(box)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(4)
            top = QHBoxLayout()
            top.setSpacing(8)
            labels = {"Song match": words.WHY_MATCH, "Album choice": words.WHY_ALBUM}
            label = labels[meter.label]() if meter.label in labels else meter.label
            top.addWidget(_label(label, "reviewHoverMeterLabel", wrap=False), 1)
            top.addWidget(_label(meter.value, "reviewHoverMeterValue", wrap=False))
            column.addLayout(top)
            bar = WhyMeterBar()
            bar.set_percent(meter.percent)
            bar.setAccessibleName(f"{label}: {meter.value}")
            column.addWidget(bar)
            column.addWidget(_label(meter.word, "reviewHoverMeterWord", wrap=False))
            box.setAccessibleName(f"{label}: {meter.value}, {meter.word}")
            row.addWidget(box, 1)
        return holder

    def _changes(self, changes: Sequence[HoverChange], value_width: int) -> QWidget:
        holder = QFrame()
        holder.setObjectName("reviewHoverChanges")
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 12, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        for row, change in enumerate(changes):
            key = _label(change.label, "reviewHoverChangeLabel", wrap=False)
            grid.addWidget(key, row, 0, Qt.AlignmentFlag.AlignTop)
            values = QWidget()
            values.setObjectName("reviewHoverChangeValues")
            flow = WrappingRowLayout(values)
            flow.setContentsMargins(0, 0, 0, 0)
            flow.setSpacing(4)
            if change.kept:
                new = _label("", "reviewHoverNew", wrap=False)
                self._elide(new, change.new, value_width - 110)
                flow.addWidget(new)
                kept = GlyphLabel("✓", words.QUEUE_CORRECT(), gap=4)
                kept.setObjectName("reviewHoverKept")
                kept.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                flow.addWidget(kept)
                spoken = f"{change.label}: {change.new}, {words.QUEUE_CORRECT()}"
            else:
                old = _label("", "reviewHoverOld", wrap=False)
                before_text = change.old or words.QUEUE_EMPTY()
                self._elide(old, before_text, value_width)
                flow.addWidget(old)
                arrow = GlyphLabel("→")
                arrow.setObjectName("reviewHoverArrow")
                arrow.setFixedWidth(14)
                arrow.setAccessibleName(words.QUEUE_BECOMES())
                flow.addWidget(arrow)
                new = _label("", "reviewHoverNew", wrap=False)
                self._elide(new, change.new, value_width)
                before, after = difference_runs(change.old or "", change.new)
                for label, value, runs in ((old, change.old, before), (new, change.new, after)):
                    if value and label.text() == value:
                        label.setTextFormat(Qt.TextFormat.RichText)
                        label.setText(highlighted_difference(runs))
                flow.addWidget(new)
                spoken = f"{change.label}: {before_text} {words.QUEUE_BECOMES()} {change.new}"
                if change.difference_label:
                    style = _label(change.difference_label, "reviewHoverDifference", wrap=False)
                    flow.addWidget(style)
                    spoken += f". {change.difference_label}"
            values.setAccessibleName(spoken)
            grid.addWidget(values, row, 1)
        return holder

    def _checks(self, content: HoverCardContent) -> QWidget:
        box = QFrame()
        box.setObjectName("reviewHoverCheck")
        box.setAccessibleName(f"{content.check_title}: {' '.join(content.checks)}")
        column = QVBoxLayout(box)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(7)
        mark = GlyphLabel("!")
        mark.setObjectName("reviewHoverCheckMark")
        mark.setFixedSize(16, 16)
        mark.setAccessibleName(words.WHY_ATTENTION())
        title_row.addWidget(mark, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(_label(content.check_title, "reviewHoverCheckTitle", wrap=False), 1)
        column.addLayout(title_row)
        for text in content.checks:
            column.addWidget(_label(f"•  {text}", "reviewHoverCheckText"))
        if content.more_text:
            column.addWidget(_label(content.more_text, "reviewHoverMore"))
        return box

    def _footer(self, content: HoverCardContent) -> None:
        _clear_layout(self.footer_layout)
        for source in content.sources:
            item = QWidget()
            item.setObjectName("reviewHoverSource")
            row = QHBoxLayout(item)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            row.addWidget(_SourceDot(source.verdict), 0, Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(_label(source.text, "reviewHoverSourceText", wrap=False))
            item.setAccessibleName(source.text)
            self.footer_layout.addWidget(item)
        if content.rules_text:
            self.footer_layout.addWidget(_label(content.rules_text, "reviewHoverRules", wrap=False))
        self.footer_layout.addStretch(1)
        details = QWidget()
        details.setObjectName("reviewHoverDetails")
        row = QHBoxLayout(details)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(_label(words.QUEUE_DETAILS(), "reviewHoverDetailsText", wrap=False))
        key = KeyHint(KeyHintSpec(("E",), words.WHY_OPEN()))
        key.setObjectName("reviewHoverEvidenceKey")
        key.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(key)
        row.addWidget(
            _label(inline_field(words.DETAIL_HEADING()), "reviewHoverDetailsText", wrap=False)
        )
        details.setAccessibleName(words.QUEUE_DETAILS_KEY())
        self.footer_layout.addWidget(details)
        self.footer.show()

    def show_content(self, content: HoverCardContent) -> None:
        """Lay out one proposal's card."""

        self.content = content
        self.summary_lines = ()
        _clear_layout(self.body_layout)
        value_width = CARD_MAX_WIDTH - 32 - 64 - 10
        self.body_layout.addWidget(
            self._header(content.state_word, content.state, content.file_name)
        )
        self._elide(self.file_label, content.file_name, CARD_MAX_WIDTH - 32 - 120)
        if content.damage:
            damage = QFrame()
            damage.setObjectName("reviewHoverDamage")
            column = QVBoxLayout(damage)
            column.setContentsMargins(12, 8, 12, 8)
            column.setSpacing(4)
            opening = GlyphLabel("!", content.damage[0], gap=6)
            opening.setObjectName("reviewHoverDamageTitle")
            opening.setWordWrap(True)
            column.addWidget(opening)
            for line in content.damage[1:]:
                column.addWidget(_label(line, "reviewHoverDamageText"))
            damage.setAccessibleName(" ".join(content.damage))
            self.body_layout.addWidget(damage)
        verdict = _label(
            "".join(
                f"<b>{html.escape(segment.text)}</b>" if segment.bold else html.escape(segment.text)
                for segment in content.verdict
            ),
            "reviewHoverVerdict",
            rich=True,
        )
        verdict.setAccessibleName(content.verdict_text)
        self.body_layout.addWidget(verdict)
        self.body_layout.addWidget(self._meters(content.song_match, content.album_choice))
        if content.changes:
            self.body_layout.addWidget(self._changes(content.changes, value_width))
        if content.checks:
            self.body_layout.addWidget(self._checks(content))
        self._footer(content)
        self.setAccessibleDescription(content.verdict_text)
        self._fit()

    def show_summary(self, count: int, lines: Sequence[str]) -> None:
        """Lay out the summary of several selected rows."""

        self.content = None
        self.summary_lines = tuple(lines)
        _clear_layout(self.body_layout)
        word = words.LIBRARY_SELECTED(n=count)
        self.body_layout.addWidget(self._header(word, "selection", ""))
        for line in lines:
            self.body_layout.addWidget(_label(line, "reviewHoverSummary"))
        self.body_layout.addWidget(_label(words.QUEUE_HOVER_ONE(), "reviewHoverMore"))
        _clear_layout(self.footer_layout)
        self.footer.hide()
        self.setAccessibleDescription(f"{word}: {' '.join(lines)}")
        self._fit()

    def _fit(self) -> None:
        """Size the card to its content at ``CARD_MAX_WIDTH``, never taller than its window.

        The height is read from the body's and the footer's own layouts, freshly invalidated:
        the outer layout's cached measurement of the body is only renewed by a later layout
        request, so a short card after a tall one would keep the tall card's height.
        """

        self.setFixedWidth(CARD_MAX_WIDTH)
        inner = CARD_MAX_WIDTH - 2  # the frame's one-pixel border on each side
        self.body_layout.invalidate()
        height = self.body_layout.totalHeightForWidth(inner)
        self.body.setMinimumHeight(height)
        self.body_scroll.verticalScrollBar().setValue(0)
        if not self.footer.isHidden():
            self.footer_layout.invalidate()
            height += self.footer_layout.totalHeightForWidth(inner)
        height += 2
        parent = self.parentWidget()
        if parent is not None:
            height = min(height, max(80, parent.height() - 2 * WINDOW_MARGIN))
        self.content_height = height
        self.setFixedHeight(height)
        outer = self.layout()
        if outer is not None:
            outer.invalidate()
            outer.activate()

    def texts(self) -> list[str]:
        """Every string the card shows now (the tests read them)."""

        return [label.text() for label in self.findChildren(QLabel) if label.text()]


def _available_height(row: QRect, window: QRect) -> int:
    above = row.top() - window.top() - 6
    below = window.bottom() - row.bottom() - 6
    return max(0, max(above, below) - WINDOW_MARGIN)


def place_card(size: QSize, row_rect: QRect, pointer: QPoint, window: QRect) -> QPoint:
    """Where the card goes, in window coordinates: beside the pointer (0.8.65: to its left when
    there is no room on its right), just under the hovered row, or above it when there is no
    room below; always inside the window."""

    margin = WINDOW_MARGIN
    x = pointer.x() + POINTER_GAP
    if x + size.width() > window.right() - margin:
        x = pointer.x() - POINTER_GAP - size.width()
    x = max(window.left() + margin, min(x, window.right() - margin - size.width()))
    height = min(size.height(), _available_height(row_rect, window))
    y = row_rect.bottom() + 6
    if y + height > window.bottom() - margin:
        y = row_rect.top() - 6 - height
    return QPoint(x, y)


# -- the controller ----------------------------------------------------------------------------

type WhyBuilder = Callable[[list[str]], Mapping[str, WhyDocument]]


class ReviewHoverController(QObject):
    """Shows the hover card for the Review row under the pointer (see the module).

    ``build_why`` reads the whys of candidate ids (the window's database by default; tests pass
    a fake that counts its calls); it runs on a worker thread, one call at a time.
    """

    def __init__(
        self,
        window: MainWindow,
        table: QTableView,
        *,
        build_why: WhyBuilder | None = None,
        delay_ms: int = HOVER_DELAY_MS,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._table = table
        self._build_why = build_why or self._read_whys
        self.cache = HoverWhyCache()
        # The row each remembered why was built for (``retain`` drops a changed row's why).
        self._built_for: dict[str, ReviewQueueItem] = {}
        from beatneat.ui.table_widgets import RowHelp

        self.short_help = RowHelp(table)
        self.card = ReviewHoverCard(window)
        self.card.installEventFilter(self)
        self._hover_row = -1
        self._shown_row = -1
        # 0.8.65: where the pointer last moved over the queue, in window coordinates.
        self._pointer_pos: QPoint | None = None
        self._wanted: str | None = None
        self._pending: str | None = None
        self._closed = False
        self._app_filter = False
        # The last card's timing, from the delay's end to the card shown (milliseconds).
        self.last_show_ms: float | None = None
        # The last short text shown (``short_text``), for the tests and assistive checks.
        self.last_short_text = ""
        self.builds = 0
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(delay_ms)
        self._delay.timeout.connect(self._on_delay)
        self._grace = QTimer(self)
        self._grace.setSingleShot(True)
        self._grace.setInterval(CLOSE_GRACE_MS)
        self._grace.timeout.connect(self._on_grace)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_built)
        self._runner.failed.connect(self._on_build_failed)
        viewport = table.viewport()
        self._viewport = viewport
        viewport.setMouseTracking(True)
        viewport.installEventFilter(self)
        table.installEventFilter(self)
        table.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        table.horizontalScrollBar().valueChanged.connect(self._on_scrolled)
        model = table.model()
        if model is not None:
            model.modelReset.connect(self._reset)
            model.rowsRemoved.connect(self._reset)
            model.layoutChanged.connect(self._reset)
        window.installEventFilter(self)

    # -- state ----------------------------------------------------------------------------

    @property
    def mode(self) -> HoverMode:
        value = getattr(self._window._user_settings, "review_row_hover", "card")
        return value if value in HOVER_MODES else "card"  # type: ignore[return-value]

    @property
    def hovered_row(self) -> int:
        return self._hover_row

    @property
    def card_visible(self) -> bool:
        return self.card.isVisible()

    def shutdown(self) -> None:
        """The window is closing: stop the timers, ignore a build in flight, hide the card."""

        self._closed = True
        self._delay.stop()
        self._grace.stop()
        self._runner.discard()
        self._wanted = None
        self._pending = None
        self.hide_card()

    def invalidate(self) -> None:
        """Forget every remembered why."""

        self.cache.clear()
        self._built_for.clear()
        self.hide_card()

    def retain(
        self, items: Sequence[ReviewQueueItem], *, positions: Mapping[int, int] | None = None
    ) -> None:
        """The queue was shown again: keep the whys of rows that did not change (a write, a
        decision or new research changes a row, and its why is built again on the next hover).
        """

        if not len(self.cache):
            return
        # 0.8.36 (part RA): the same rows (a filter or a chip shows the loaded list again)
        # change no row; matching them all again took 30-100 ms per filter at scale.
        if items is getattr(self, "_retained_items", None):
            return
        self._retained_items = items
        fresh = {item.top_candidate_id: item for item in items} if positions is None else {}
        for candidate_id, item in list(self._built_for.items()):
            if positions is None:
                current = fresh.get(candidate_id)
            else:
                position = positions.get(item.inventory_record_id)
                current = None if position is None else items[position]
            if current != item:
                self.cache.drop(candidate_id)
                del self._built_for[candidate_id]

    # -- events ---------------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if watched is self.card:
            if kind == QEvent.Type.Enter:
                self._grace.stop()
            elif kind == QEvent.Type.Leave:
                self._grace.start()
            return False
        if (
            kind in {QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride}
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
            and self.card.isVisible()
        ):
            # Esc closes the card first (another Esc then does what it does elsewhere).
            event.accept()
            if kind == QEvent.Type.KeyPress:
                self._reset()
            return True
        if kind in {QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride}:
            if (
                kind == QEvent.Type.KeyPress
                and isinstance(event, QKeyEvent)
                and event.key() not in _HELD_KEYS
            ):
                # 0.9.10: whoever uses the keys doesn't point at a song. The card would cover the
                # details and tell of the row under the resting pointer, not of the chosen one.
                self._delay.stop()
                self._wanted = None
                self.hide_card()
            return False
        if watched is self._window:
            if kind in {QEvent.Type.WindowDeactivate, QEvent.Type.Hide, QEvent.Type.Resize}:
                self.hide_card()
            return False
        if watched is self._table:
            if kind == QEvent.Type.Hide:
                self._reset()
            return False
        if watched is self._viewport:
            if kind == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
                self._pointer_at(event.position().toPoint())
            elif kind == QEvent.Type.Leave:
                self._grace.start()
            elif kind == QEvent.Type.Enter:
                self._grace.stop()
            elif kind == QEvent.Type.Wheel:
                self._reset()
            elif kind == QEvent.Type.ToolTip:
                # The card, the short text or nothing replaces the row's plain tooltip.
                index = self._table.indexAt(self._viewport.mapFromGlobal(QCursor.pos()))
                return index.isValid() or self._hover_row >= 0
            elif kind in {QEvent.Type.MouseButtonPress, QEvent.Type.Hide}:
                self.hide_card()
        return False

    def _pointer_at(self, position: QPoint) -> None:
        if self._closed:
            return
        pointer = self._viewport.mapTo(self._window, position)
        index = self._table.indexAt(position)
        row = index.row() if index.isValid() else -1
        if (
            row != self._hover_row
            or self._pointer_pos is None
            or abs(pointer.x() - self._pointer_pos.x()) >= QApplication.startDragDistance()
        ):
            self._pointer_pos = pointer
        if row == self._hover_row:
            if row >= 0:
                self._grace.stop()
                if self.card.isVisible() and self._shown_row == row:
                    # 0.8.65: the card follows the pointer along its row.
                    self._place(row)
            return
        self._hover_row = row
        self._wanted = None
        self._delay.stop()
        if self._shown_row != row:
            self.hide_card()
        if row < 0 or self.mode == "off":
            return
        self._delay.start()

    def _reset(self) -> None:
        self._delay.stop()
        self._grace.stop()
        self._hover_row = -1
        self._wanted = None
        self.hide_card()

    @Slot()
    def _on_scrolled(self) -> None:
        self._reset()

    @Slot()
    def _on_grace(self) -> None:
        pointer = QCursor.pos()
        if self.card.isVisible() and self.card.rect().contains(self.card.mapFromGlobal(pointer)):
            return
        viewport = self._table.viewport()
        local = viewport.mapFromGlobal(pointer)
        if viewport.rect().contains(local) and self._table.indexAt(local).row() == self._hover_row:
            return
        self._reset()

    # -- showing --------------------------------------------------------------------------

    def _item_at(self, row: int) -> ReviewQueueItem | None:
        try:
            return self._window.review_queue_controller.review_item_at_row(row)
        except (IndexError, AttributeError):
            return None

    def _selected_items(self) -> list[ReviewQueueItem]:
        model = self._table.selectionModel()
        items: list[ReviewQueueItem] = []
        for index in model.selectedRows():
            item = self._item_at(index.row())
            if item is not None:
                items.append(item)
        return items

    def _row_selected(self, row: int) -> bool:
        return bool(self._table.selectionModel().isRowSelected(row))

    @Slot()
    def _on_delay(self) -> None:
        row = self._hover_row
        if self._closed or row < 0 or self.mode == "off":
            return
        item = self._item_at(row)
        if item is None:
            return
        started = time.perf_counter()
        if self.mode == "card" and self._row_selected(row):
            selected = self._selected_items()
            if len(selected) > 1:
                self.card.show_summary(
                    len(selected), selection_summary(selected, self.cache.snapshot())
                )
                self._present(row, started)
                return
        document = self.cache.get(item.top_candidate_id)
        if document is not None:
            self._show(row, item, document, started)
            return
        self._built_for[item.top_candidate_id] = item
        self._request(item.top_candidate_id)

    def _row_rect(self, row: int) -> QRect:
        """The full row in viewport coordinates, even when the File column is hidden."""

        table = self._table
        return QRect(
            0, table.rowViewportPosition(row), table.viewport().width(), table.rowHeight(row)
        )

    def _show(self, row: int, item: ReviewQueueItem, document: WhyDocument, started: float) -> None:
        if self.mode == "short_text":
            viewport = self._table.viewport()
            self.last_short_text = hover_short_text(item, document)
            local = (
                viewport.mapFrom(self._window, self._pointer_pos)
                if self._pointer_pos is not None
                else viewport.mapFromGlobal(QCursor.pos())
            )
            self.short_help.show_at(local, self.last_short_text, self._row_rect(row))
            self._shown_row = row
            self.last_show_ms = (time.perf_counter() - started) * 1000
            return
        confidence, mode = review_confidence(item, self._window._user_settings)
        self.card.show_content(
            hover_card_content(
                item, document, confidence=None if document.kind == "manual_values" else confidence
            )
        )
        self.card.setToolTip(mode)
        self._present(row, started)

    def _place(self, row: int) -> None:
        """Put the card beside the pointer under ``row`` (0.8.65: it follows the pointer)."""

        viewport = self._table.viewport()
        row_rect = self._row_rect(row)
        row_rect.moveTopLeft(viewport.mapTo(self._window, row_rect.topLeft()))
        pointer = (
            self._pointer_pos
            if self._pointer_pos is not None
            else self._window.mapFromGlobal(QCursor.pos())
        )
        if not row_rect.adjusted(0, -2, 0, 2).contains(pointer):
            pointer = QPoint(
                row_rect.left() + min(viewport.width() // 3, 240), row_rect.center().y()
            )
        window_rect = self._window.rect()
        height = min(self.card.content_height, _available_height(row_rect, window_rect))
        self.card.setFixedHeight(height)
        position = place_card(self.card.size(), row_rect, pointer, window_rect)
        if self.card.pos() != position:
            self.card.move(position)

    def _present(self, row: int, started: float) -> None:
        self.card._fit()
        self._place(row)
        self.card.show()
        self.card.raise_()
        self._shown_row = row
        self._listen_for_escape(True)
        self.last_show_ms = (time.perf_counter() - started) * 1000

    def hide_card(self) -> None:
        if self.card.isVisible():
            self.card.hide()
        self.short_help.hide()
        self._shown_row = -1
        self._listen_for_escape(False)

    def _listen_for_escape(self, on: bool) -> None:
        """While the card shows, Esc closes it wherever the focus is."""

        application = QApplication.instance()
        if application is None or on == self._app_filter:
            return
        if on:
            application.installEventFilter(self)
        else:
            application.removeEventFilter(self)
        self._app_filter = on

    # -- building the why off the GUI thread ----------------------------------------------

    def _request(self, candidate_id: str) -> None:
        self._wanted = candidate_id
        if self._runner.busy:
            self._pending = candidate_id
            return
        self._start(candidate_id)

    def _start(self, candidate_id: str) -> None:
        self._pending = None
        build = self._build_why
        self.builds += 1
        self._runner.start(candidate_id, lambda _progress: dict(build([candidate_id])))

    @Slot(str, object)
    def _on_built(self, candidate_id: str, result: object) -> None:
        if self._closed:
            return
        if isinstance(result, dict):
            for key, document in result.items():
                if isinstance(key, str) and isinstance(document, WhyDocument):
                    self.cache.put(key, document)
        if len(self._built_for) > CACHE_SIZE:
            # Forget the rows of whys the cache let go.
            for key in [key for key in self._built_for if key not in self.cache]:
                del self._built_for[key]
        self._after_build(candidate_id)

    @Slot(str, str)
    def _on_build_failed(self, candidate_id: str, _message: str) -> None:
        if self._closed:
            return
        self._after_build(candidate_id)

    def _after_build(self, candidate_id: str) -> None:
        pending = self._pending
        if pending is not None and pending not in self.cache:
            if pending == self._wanted:
                self._start(pending)
                return
            self._pending = None
        if self._wanted != candidate_id or self._hover_row < 0:
            # The pointer moved on before the why was ready: the card is dropped.
            return
        item = self._item_at(self._hover_row)
        document = self.cache.get(candidate_id)
        if item is None or document is None or item.top_candidate_id != candidate_id:
            return
        self._show(self._hover_row, item, document, time.perf_counter())

    def _read_whys(self, candidate_ids: list[str]) -> Mapping[str, WhyDocument]:
        from beatneat.db.review_repository import IdentificationReviewRepository

        with self._window._session_factory() as session:
            return IdentificationReviewRepository(session).why_documents(candidate_ids)


__all__ = [
    "CACHE_SIZE",
    "CARD_MAX_WIDTH",
    "HOVER_DELAY_MS",
    "HOVER_MODES",
    "MAX_CHECKS",
    "POINTER_GAP",
    "PREVIOUS_HOVER_DELAY_MS",
    "STATE_WORDS",
    "HoverCardContent",
    "HoverChange",
    "HoverSourceCount",
    "HoverWhyCache",
    "ReviewHoverCard",
    "ReviewHoverController",
    "hover_card_content",
    "hover_changes",
    "hover_short_text",
    "hover_sources",
    "hover_state",
    "place_card",
    "prioritized_reasons",
    "selection_summary",
]
