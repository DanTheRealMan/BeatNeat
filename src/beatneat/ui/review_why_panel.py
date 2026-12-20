"""Review's "Why this proposal" area (0.8.x, part W; the approved design).

0.8.65: part of the top Proposal card, under its header, opened by a
downward caret and folded by default (``review_why_pane_start``); open, it grows the card, which
scrolls. Until 0.8.64 it was docked at the bottom of the proposal behind a draggable grip. It
shows one candidate's structured why (``domain/why.py``), in the design's order:

1. the heading, the state word and two meters (how sure the song match is, how settled the album
   choice is);
2. the verdict: one or two plain sentences, the names in bold;
3. "Check before approving", indigo, only when the engine gives a reason (or "Listen before
   approving" when a reason asks for a listen); a proposal the user approved gets a quiet ✓ note
   instead;
4. "How it was decided", open by default: one numbered step per value in order of precedence,
   each with "Decided by", the precedence chips (✓ kept, ✕ overruled and struck through) and the
   checks it passed;
5. "Evidence used", folded, with a summary line ("8 sources · 2 disagree");
6. "Rules checked", folded: the rules that ran but changed nothing, grouped;
7. "Other notes", only when the mapping left something unrecognised (in plain words);
8. the footer: Open the full evidence (E) and Copy as text (the full technical text with its
   versions, for support).

The folded sections remember whether the user opened them (``ui-review-why-v1``, interface state
the window saves). Nothing here writes a file and nothing is amber; meaning never rests on colour
alone (✓, ✕, ! and strike-through carry it too, and every row has an accessible name). Every
colour is a theme token (``ui/review_theme.py``).
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeyEvent, QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.why_builder import versions_text, why_text
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.why import (
    WhyDocument,
    WhyMeter,
    WhyReviewReason,
    WhySource,
    WhyStep,
    plain_words,
)
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.help_panel import KeyHint
from beatneat.ui.help_topics import KeyHintSpec
from beatneat.ui.review_keys import with_key
from beatneat.ui.why_confidence import display_confidence
from beatneat.ui.why_evidence import display_source
from beatneat.ui.why_reasons import display_reason
from beatneat.ui.why_rule_labels import display_group, display_step
from beatneat.ui.why_values import display_meter, display_values
from beatneat.ui.why_verdict import display_verdict
from beatneat.ui.wrapping_row import WrappingRowLayout

# The sections that fold, with their default state ("How it was decided" open).
SECTION_DEFAULTS: Final[dict[str, bool]] = {"steps": True, "evidence": False, "rules": False}
# The state words of the heading, by the proposal's Review state.
STATE_WORDS: Final[dict[str, str]] = {
    "review": "Needs your review",
    "approved": "Approved",
    "applied": "Applied",
    "kept": "Kept as is",
}
# The source verdicts' glyphs: ✓ agrees or leads, ! disagrees, an en dash informs.
INFO_GLYPH: Final = "\u2013"
# Between two precedence chips: a single right-pointing angle quotation mark.
CHIP_SEPARATOR: Final = "\u203a"
_VERDICT_GLYPHS: Final[dict[str, str]] = {
    "agrees": "✓",
    "leads": "✓",
    "used": "✓",
    "disagrees": "!",
    "compared": INFO_GLYPH,
    "none": INFO_GLYPH,
}
EMPTY_TEXT: Final = words.WHY_EMPTY.text


_STATES = {
    "review": words.WHY_REVIEW,
    "approved": words.STATE_APPROVED,
    "applied": words.STATE_APPLIED,
    "kept": words.WHY_KEPT,
}
_FIELDS = {
    "source": words.WHY_SOURCE,
    "song": words.WHY_SONG,
    "album": words.FIELD_ALBUM,
    "date": words.WHY_DATE,
    "names": words.WHY_NAMES,
    "track": words.FIELD_TRACK,
    "genre": words.FIELD_GENRE,
}
_GROUPS = {
    "identity": words.WHY_IDENTITY,
    "album": words.WHY_ALBUM_RULE,
    "date": words.WHY_DATES,
    "names": words.WHY_CREDITS,
    "track": words.WHY_POSITION,
    "sources": words.WHY_ORIGINS,
    "engine": words.WHY_ENGINE,
}
_VERDICTS = {
    "agrees": words.WHY_AGREES,
    "disagrees": words.WHY_DISAGREES,
    "leads": words.WHY_LEADS,
    "used": words.WHY_USED,
    "compared": words.WHY_COMPARED,
    "none": words.WHY_ONLY,
}
_METERS = {"Song match": words.WHY_MATCH, "Album choice": words.WHY_ALBUM}


@dataclass(frozen=True, slots=True)
class WhyShown:
    """What the panel shows: the document, the proposal's state and the technical sentence."""

    document: WhyDocument
    state: str = "review"
    technical: str = ""
    # Phrases Review adds to the sentence for the file itself (a duration anomaly, a kept
    # spelling): shown as reasons or checks, in plain words.
    extra_reasons: tuple[WhyReviewReason, ...] = ()
    extra_notes: tuple[str, ...] = ()
    # 0.8.37 part AI: the track's stored AI research report and cover reading, judged
    # against the shown candidate (application/ai_evidence.why_sources).
    extra_sources: tuple[WhySource, ...] = ()
    open_spectrogram: Callable[[], None] | None = None
    overall_confidence: WhyMeter | None = None
    confidence_mode: str = ""


def review_why_extras(
    item: ReviewQueueItem,
) -> tuple[tuple[WhyReviewReason, ...], tuple[str, ...]]:
    """The reasons and notes Review adds to its top candidate's why for the file itself: a
    duration anomaly (a reason, one that asks for a listen when the lengths disagree; a note for
    an unreliable header), a kept spelling (a note) and audio that cannot be read (a reason), in
    plain words. The Why area and the hover card both show them (0.8.x unreleased, part H)."""

    reasons: list[WhyReviewReason] = []
    notes: list[str] = []
    if item.duration_phrase:
        text = plain_words(item.duration_phrase)
        if item.duration_kind == "header":
            notes.append(text)
        else:
            reasons.append(WhyReviewReason(text=text, listen=item.duration_kind == "mismatch"))
    if item.spelling_phrase:
        notes.append(plain_words(item.spelling_phrase))
    # 0.8.29 (part Y): the audio cannot be read (the proposal came from the tags, the file name
    # and the length alone).
    unreadable = getattr(item, "unreadable_phrase", None)
    if unreadable:
        reasons.append(WhyReviewReason(text=str(unreadable)))
    return tuple(reasons), tuple(notes)


def elide_path(path: str, keep: int = 2) -> str:
    """A long path with its middle folders as "…": the drive, the first folder, "…", the last
    ``keep`` parts ("M:\\Music\\…\\Armageddon [Original Soundtrack]\\Aerosmith - Song.mp3")."""

    parts = PureWindowsPath(path).parts
    if len(parts) <= keep + 3:
        return path
    head = parts[0].rstrip("\\/")
    return "\\".join((head, parts[1], "…", *parts[-keep:]))


def _clear(layout: QVBoxLayout | QGridLayout | WrappingRowLayout) -> None:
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
            _clear(child)  # type: ignore[arg-type]


def _mark(glyph: str, object_name: str, width: int, height: int | None = None) -> GlyphLabel:
    """A small fixed-size glyph label (a mark in a circle, a verdict glyph): the glyph is
    painted in the label's text colour (``GlyphLabel``), never typed in a font."""

    label = GlyphLabel(glyph)
    label.setObjectName(object_name)
    label.setAccessibleName(label.glyph_words())
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    if height is None:
        label.setFixedWidth(width)
    else:
        label.setFixedSize(width, height)
    return label


def _label(
    text: str,
    object_name: str,
    *,
    wrap: bool = True,
    rich: bool = False,
    selectable: bool = False,
    parent: QWidget | None = None,
    glyph: str = "",
    gap: int = 6,
) -> QLabel:
    """A label of the Why area; with ``glyph`` (✓, ✕) the glyph is painted before the text in
    the label's colour (``GlyphLabel``), so it reads the same in every font."""

    label = GlyphLabel(glyph, parent=parent, gap=gap) if glyph else QLabel(parent)
    label.setObjectName(object_name)
    label.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(wrap)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


class WhyMeterBar(QWidget):
    """The meter's 6 px bar: the track (``sunk``) and the fill (``accent``), painted from the
    palette the stylesheet sets on it (``QWidget#reviewWhyMeterBar``)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewWhyMeterBar")
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._percent = 0
        self._fill = QWidget(self)
        self._fill.setObjectName("reviewWhyMeterFill")
        self._fill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    @property
    def percent(self) -> int:
        return self._percent

    def set_percent(self, percent: int) -> None:
        self._percent = max(0, min(100, int(percent)))
        self._place_fill()

    def resizeEvent(self, event: object) -> None:
        self._place_fill()

    def _place_fill(self) -> None:
        width = round(self.width() * self._percent / 100)
        self._fill.setGeometry(0, 0, width, self.height())
        self._fill.setVisible(width > 0)


class WhyMeterCard(QFrame):
    """One meter: its label and value, the bar and a word ("Song match 70 % · Needs review")."""

    def __init__(self, role: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewWhySongMeter" if role == "song" else "reviewWhyAlbumMeter")
        self.setProperty("whyMeter", True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.label = _label("", "reviewWhyMeterLabel")
        self.value = _label("", "reviewWhyMeterValue", wrap=False)
        self.value.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        top.addWidget(self.label, 1)
        top.addWidget(self.value)
        layout.addLayout(top)
        self.bar = WhyMeterBar()
        layout.addWidget(self.bar)
        self.word = _label("", "reviewWhyMeterWord")
        layout.addWidget(self.word)

    def set_meter(self, meter: WhyMeter) -> None:
        label = _METERS[meter.label]() if meter.label in _METERS else meter.label
        self.label.setText(label)
        self.value.setText(meter.value)
        self.word.setText(meter.word)
        self.bar.set_percent(meter.percent)
        spoken = f"{label}: {meter.value}, {meter.word}"
        self.setAccessibleName(spoken)
        self.bar.setAccessibleName(f"{label}: {meter.value}")
        self.setToolTip(spoken)


class WhySection(QWidget):
    """A section that folds: its header (a checkable button with a chevron and a summary) and
    its body. ``toggled(open)`` reports the user's choice so the window remembers it."""

    toggled = Signal(bool)

    def __init__(
        self,
        key: str,
        title: str,
        *,
        open_by_default: bool,
        divider: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.title = title
        self.setObjectName(f"reviewWhySection_{key}")
        # A folded section sits under a line across the panel's width (the design).
        self.setProperty("whyDivider", divider)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.toggle = QToolButton()
        self.toggle.setObjectName(f"reviewWhy{key.title()}Toggle")
        self.toggle.setProperty("whyToggle", True)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(open_by_default)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(
            Qt.ArrowType.DownArrow if open_by_default else Qt.ArrowType.RightArrow
        )
        self.toggle.setText(title.upper())
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggle.toggled.connect(self._on_toggled)
        header.addWidget(self.toggle)
        # 0.8.26: in a narrow pane the summary wraps beside the toggle, never cut short.
        self.summary = _label("", "reviewWhySectionSummary")
        self.summary.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.summary, 1)
        layout.addLayout(header)
        self.body = QWidget()
        self.body.setObjectName(f"reviewWhySectionBody_{key}")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 4)
        self.body_layout.setSpacing(8)
        layout.addWidget(self.body)
        self.body.setVisible(open_by_default)
        self._describe()

    @property
    def is_open(self) -> bool:
        return self.toggle.isChecked()

    def set_open(self, value: bool) -> None:
        """Open or fold without reporting it (the remembered choice is being restored)."""

        self.toggle.blockSignals(True)
        self.toggle.setChecked(value)
        self.toggle.blockSignals(False)
        self._apply(value)

    def set_summary(self, text: str) -> None:
        self.summary.setText(text)
        self.summary.setToolTip(text)
        self._describe()

    def _on_toggled(self, value: bool) -> None:
        self._apply(value)
        self.toggled.emit(value)

    def _apply(self, value: bool) -> None:
        self.body.setVisible(value)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if value else Qt.ArrowType.RightArrow)
        self._describe()

    def _describe(self) -> None:
        summary = self.summary.text()
        self.toggle.setAccessibleName(f"{self.title}{f', {summary}' if summary else ''}")
        self.toggle.setAccessibleDescription(
            words.WHY_EXPANDED() if self.is_open else words.WHY_COLLAPSED()
        )
        action = words.WHY_FOLD if self.is_open else words.WHY_UNFOLD
        title = self.title if viewing_draft() else self.title[0].lower() + self.title[1:]
        self.toggle.setToolTip(action(title=title))


class WhyStepRow(QWidget):
    """One numbered step: the field, the value, Decided by, the precedence chips, the checks."""

    def __init__(self, number: int, step: WhyStep, *, last: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("reviewWhyStep")
        self.step = step
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        rail = QVBoxLayout()
        rail.setContentsMargins(0, 0, 0, 0)
        rail.setSpacing(4)
        self.number = QLabel(str(number))
        self.number.setObjectName("reviewWhyStepNumber")
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.number.setFixedSize(24, 24)
        self.number.setAccessibleName(words.WHY_STEP(number=number))
        rail.addWidget(self.number, 0, Qt.AlignmentFlag.AlignHCenter)
        if not last:
            line = QFrame()
            line.setObjectName("reviewWhyStepLine")
            line.setFixedWidth(2)
            line.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
            rail.addWidget(line, 1, Qt.AlignmentFlag.AlignHCenter)
        else:
            rail.addStretch(1)
        row.addLayout(rail)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 16 if not last else 4)
        body.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        name = _FIELDS[step.field]() if step.field in _FIELDS else step.label
        field = _label(name.upper(), "reviewWhyStepField", wrap=False)
        field.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        head.addWidget(field)
        if step.changed:
            changes = _label(words.WHY_CHANGES(), "reviewWhyStepChanges", wrap=False)
            changes.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            changes.setAccessibleName(words.WHY_CHANGED(field=name))
            head.addWidget(changes)
        head.addStretch(1)
        body.addLayout(head)
        self.value = _label(step.value, "reviewWhyStepValue", selectable=True)
        body.addWidget(self.value)
        if step.detail:
            detail_text = elide_path(step.detail) if step.detail_is_path else step.detail
            detail = _label(detail_text, "reviewWhyStepDetail", selectable=True)
            detail.setProperty("pathDetail", step.detail_is_path)
            if step.detail_is_path:
                detail.setToolTip(step.detail)
            body.addWidget(detail)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        grid.setColumnMinimumWidth(0, 74)
        grid.setColumnStretch(1, 1)
        decided_caption = _label(words.WHY_DECIDED(), "reviewWhyStepCaption", wrap=False)
        decided_caption.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        grid.addWidget(decided_caption, 0, 0, Qt.AlignmentFlag.AlignTop)
        self.decided_by = _label(step.decided_by.name, "reviewWhyStepRule", selectable=True)
        grid.addWidget(self.decided_by, 0, 1)
        self.chips: list[QLabel] = []
        if step.precedence:
            caption = _label(words.WHY_PRECEDENCE(), "reviewWhyStepCaption", wrap=False)
            caption.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            grid.addWidget(caption, 1, 0, Qt.AlignmentFlag.AlignTop)
            chips = QWidget()
            chips.setObjectName("reviewWhyChips")
            chip_row = WrappingRowLayout(chips)
            chip_row.setContentsMargins(0, 0, 0, 0)
            chip_row.setSpacing(8)
            # 0.8.26: a chip and the separator after it wrap together, so a line never starts
            # with a separator.
            for index, chip in enumerate(step.precedence):
                label_text = html.escape(chip.label)
                face = label_text if chip.kept else f"<s>{label_text}</s>"
                pill = _label(
                    face,
                    "reviewWhyChip",
                    wrap=False,
                    rich=True,
                    glyph="✓" if chip.kept else "✕",
                    gap=5,
                )
                pill.setProperty("kept", chip.kept)
                pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                state = words.WHY_KEPT_CHIP if chip.kept else words.WHY_REJECTED_CHIP
                hint = words.WHY_KEPT_HINT if chip.kept else words.WHY_REJECTED_HINT
                pill.setAccessibleName(state(label=chip.label))
                pill.setToolTip(hint(label=chip.label))
                self.chips.append(pill)
                if index == len(step.precedence) - 1:
                    chip_row.addWidget(pill)
                    continue
                separator = _label(CHIP_SEPARATOR, "reviewWhyChipSeparator", wrap=False)
                separator.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                separator.setAccessibleName(words.WHY_THEN())
                pair = QHBoxLayout()
                pair.setContentsMargins(0, 0, 0, 0)
                pair.setSpacing(8)
                pair.addWidget(pill)
                pair.addWidget(separator)
                chip_row.addLayout(pair)
            grid.addWidget(chips, 1, 1)
        body.addLayout(grid)
        self.checks: list[QLabel] = []
        for check in step.checks:
            line = _label(check.name, "reviewWhyStepCheck", selectable=True, glyph="✓", gap=8)
            line.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            line.setAccessibleName(words.WHY_PASSED(name=check.name))
            body.addWidget(line)
            self.checks.append(line)
        row.addLayout(body, 1)
        spoken = [words.WHY_STEP_VALUE(number=number, field=name, value=step.value)]
        if step.changed:
            spoken.append(words.WHY_CHANGES())
        spoken.append(words.WHY_DECIDED_BY(rule=step.decided_by.name))
        self.setAccessibleName(". ".join(spoken))


class WhyEvidenceRow(QWidget):
    """One source and its verdict (glyph, name, detail, the verdict word)."""

    def __init__(self, source: WhySource, *, first: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("reviewWhyEvidenceRow")
        self.setProperty("firstRow", first)
        self.setProperty("verdict", source.verdict)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        glyph = _mark(_VERDICT_GLYPHS.get(source.verdict, INFO_GLYPH), "reviewWhyEvidenceGlyph", 18)
        glyph.setProperty("verdict", source.verdict)
        glyph.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(_label(source.name, "reviewWhyEvidenceName"))
        if source.detail:
            text.addWidget(_label(source.detail, "reviewWhyEvidenceDetail", selectable=True))
        row.addLayout(text, 1)
        verdict_text = _VERDICTS.get(source.verdict, words.WHY_ONLY)()
        verdict = _label(verdict_text, "reviewWhyEvidenceVerdict", wrap=False)
        verdict.setProperty("verdict", source.verdict)
        verdict.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        row.addWidget(verdict, 0, Qt.AlignmentFlag.AlignTop)
        self.setAccessibleName(f"{source.name}: {verdict_text}. {source.detail}".strip())


# 0.8.65: the panel's side margins inside the top card.
WHY_INSET: Final = 10


class _WhyTitle(QPushButton):
    """A full-width toggle with room for the title, state and compact figures."""

    resized = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.resized.emit()


class ReviewWhyPanel(QFrame):
    """The Why area (see the module docstring)."""

    open_evidence_requested = Signal()
    # (section key, open): the user opened or folded a section.
    section_toggled = Signal(str, bool)
    copied = Signal(str)
    expanded_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reviewWhyPanel")
        self.setAccessibleName(words.WHY())
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._shown: WhyShown | None = None
        self._mood_lines: tuple[str, ...] | None = None
        self._expanded = True
        outer = QVBoxLayout(self)
        # 0.8.65: inside the top card (its own 16 px margins), a 10 px inset.
        outer.setContentsMargins(WHY_INSET, 8, WHY_INSET, 8)
        outer.setSpacing(8)

        self.heading_row = _WhyTitle()
        self.heading_row.setObjectName("reviewWhyHeadingRow")
        self.heading_row.setAutoDefault(False)
        self.heading_row.setMinimumHeight(28)
        self.heading_row.setCursor(Qt.CursorShape.PointingHandCursor)
        self.heading_row.clicked.connect(self._toggle_expanded)
        heading = WrappingRowLayout(self.heading_row)
        heading.setContentsMargins(4, 4, 4, 4)
        heading.setSpacing(8)
        title = QHBoxLayout()
        title.setContentsMargins(0, 0, 0, 0)
        title.setSpacing(4)
        self._caret = _label("", "reviewWhyCaret", wrap=False)
        self._caret.setFixedWidth(16)
        title.addWidget(self._caret)
        self.heading = _label(words.WHY(), "reviewWhyHeading", wrap=False)
        self.heading.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        title.addWidget(self.heading)
        heading.addLayout(title)
        heading.addStretch(1)
        self.state_label = _label("", "reviewWhyState", wrap=False)
        self.state_label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        heading.addWidget(self.state_label)
        self.compact_figures = (
            _label("", "reviewWhyCompactSong", wrap=False),
            _label("", "reviewWhyCompactAlbum", wrap=False),
        )
        for figure in self.compact_figures:
            figure.setProperty("whyCompactFigure", True)
            figure.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            heading.addWidget(figure)
        for label in (self._caret, self.heading, self.state_label, *self.compact_figures):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._figures_timer = deferred_layout_timer(self, self._fit_compact_figures)
        self.heading_row.resized.connect(self._figures_timer.start)
        outer.addWidget(self.heading_row)

        self.body = QWidget()
        self.body.setObjectName("reviewWhyBody")
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(16)
        outer.addWidget(self.body)
        self.empty_label = _label(words.WHY_EMPTY(), "reviewWhyEmpty")
        body.addWidget(self.empty_label)
        self.mood_evidence = _label("", "reviewWhyMoodEvidence", selectable=True)
        self.mood_evidence.setAccessibleName(words.WHY_MEASURED())
        body.addWidget(self.mood_evidence)
        self.mood_evidence.hide()

        self.content = QWidget()
        self.content.setObjectName("reviewWhyContent")
        content = QVBoxLayout(self.content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(16)
        meters = QHBoxLayout()
        meters.setSpacing(12)
        self.song_meter = WhyMeterCard("song")
        self.album_meter = WhyMeterCard("album")
        meters.addWidget(self.song_meter, 1)
        meters.addWidget(self.album_meter, 1)
        content.addLayout(meters)
        self.verdict = _label("", "reviewWhyVerdict", rich=True, selectable=True)
        content.addWidget(self.verdict)

        self.check_box = QFrame()
        self.check_box.setObjectName("reviewWhyCheck")
        self.check_box.setAccessibleName(words.WHY_CHECK())
        check_row = QHBoxLayout(self.check_box)
        check_row.setContentsMargins(12, 12, 12, 12)
        check_row.setSpacing(12)
        mark = _mark("!", "reviewWhyCheckMark", 22, 22)
        mark.setAccessibleName(words.WHY_ATTENTION())
        check_row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        check_text = QVBoxLayout()
        check_text.setSpacing(4)
        self.check_title = _label(words.WHY_CHECK(), "reviewWhyCheckTitle")
        check_text.addWidget(self.check_title)
        self.check_reasons = QVBoxLayout()
        self.check_reasons.setSpacing(4)
        check_text.addLayout(self.check_reasons)
        check_row.addLayout(check_text, 1)
        content.addWidget(self.check_box)

        self.settled_box = QFrame()
        self.settled_box.setObjectName("reviewWhySettled")
        settled_row = QHBoxLayout(self.settled_box)
        settled_row.setContentsMargins(12, 12, 12, 12)
        settled_row.setSpacing(12)
        tick = _mark("✓", "reviewWhySettledMark", 22, 22)
        tick.setAccessibleName(words.WHY_SETTLED())
        settled_row.addWidget(tick, 0, Qt.AlignmentFlag.AlignTop)
        self.settled_text = _label("", "reviewWhySettledText")
        settled_row.addWidget(self.settled_text, 1)
        content.addWidget(self.settled_box)

        self.steps_section = WhySection(
            "steps", words.WHY_STEPS(), open_by_default=SECTION_DEFAULTS["steps"]
        )
        self.steps_section.set_summary(words.WHY_PRIORITY())
        self.steps_section.toggled.connect(lambda value: self.section_toggled.emit("steps", value))
        content.addWidget(self.steps_section)

        self.evidence_section = WhySection(
            "evidence",
            words.WHY_SOURCES(),
            open_by_default=SECTION_DEFAULTS["evidence"],
            divider=True,
        )
        self.evidence_section.toggled.connect(
            lambda value: self.section_toggled.emit("evidence", value)
        )
        self.evidence_list = QFrame()
        self.evidence_list.setObjectName("reviewWhyEvidenceList")
        self.evidence_rows = QVBoxLayout(self.evidence_list)
        self.evidence_rows.setContentsMargins(0, 0, 0, 0)
        self.evidence_rows.setSpacing(0)
        self.evidence_section.body_layout.addWidget(self.evidence_list)
        content.addWidget(self.evidence_section)

        self.rules_section = WhySection(
            "rules", words.WHY_RULES(), open_by_default=SECTION_DEFAULTS["rules"], divider=True
        )
        self.rules_section.toggled.connect(lambda value: self.section_toggled.emit("rules", value))
        self.rules_intro = _label(
            words.WHY_RULES_INTRO(),
            "reviewWhyRulesIntro",
        )
        self.rules_section.body_layout.addWidget(self.rules_intro)
        self.rules_groups = QVBoxLayout()
        self.rules_groups.setSpacing(12)
        self.rules_section.body_layout.addLayout(self.rules_groups)
        content.addWidget(self.rules_section)

        self.notes_box = QWidget()
        self.notes_box.setObjectName("reviewWhyNotes")
        notes = QVBoxLayout(self.notes_box)
        notes.setContentsMargins(0, 0, 0, 0)
        notes.setSpacing(4)
        notes_title = _label(words.WHY_NOTES().upper(), "reviewWhyNotesTitle", wrap=False)
        notes_title.setAccessibleName(words.WHY_NOTES())
        notes.addWidget(notes_title)
        self.notes_list = QVBoxLayout()
        self.notes_list.setSpacing(4)
        notes.addLayout(self.notes_list)
        content.addWidget(self.notes_box)
        body.addWidget(self.content)

        footer = QFrame()
        footer.setObjectName("reviewWhyFooter")
        # The footer's actions wrap in a narrow pane.
        footer_row = WrappingRowLayout(footer)
        footer_row.setContentsMargins(0, 12, 0, 16)
        footer_row.setSpacing(16)
        self.open_evidence_button = QPushButton(words.WHY_OPEN())
        # The way into the evidence drawer keeps its 0.8.5 objectName (tests and the tour).
        self.open_evidence_button.setObjectName("reviewSeeEvidenceButton")
        self.open_evidence_button.setProperty("kind", "quiet")
        self.open_evidence_button.setProperty("actionIcon", "none")
        self.open_evidence_button.setAccessibleName(words.WHY_OPEN_KEY())
        self.open_evidence_button.setToolTip(
            with_key(
                "evidence",
                words.WHY_OPEN(),
                words.WHY_OPEN_HINT(),
            )
        )
        self.open_evidence_button.clicked.connect(self.open_evidence_requested)
        evidence_link = QHBoxLayout()
        evidence_link.setContentsMargins(0, 0, 0, 0)
        evidence_link.setSpacing(4)
        evidence_link.addWidget(self.open_evidence_button)
        self.evidence_key = KeyHint(KeyHintSpec(("E",), words.WHY_OPEN()))
        self.evidence_key.setObjectName("reviewWhyEvidenceKey")
        evidence_link.addWidget(self.evidence_key)
        footer_row.addLayout(evidence_link)
        self.copy_button = QPushButton(words.WHY_COPY())
        self.copy_button.setObjectName("reviewWhyCopyButton")
        self.copy_button.setProperty("kind", "quiet")
        self.copy_button.setProperty("actionIcon", "none")
        self.copy_button.setAccessibleName(words.WHY_COPY_NAME())
        self.copy_button.setToolTip(words.WHY_COPY_HINT())
        self.copy_button.clicked.connect(self.copy_as_text)
        footer_row.addWidget(self.copy_button)
        self.spectrogram_button = QPushButton(words.WHY_SPECTRUM())
        self.spectrogram_button.setAccessibleName(words.WHY_SPECTRUM_NAME())
        self.spectrogram_button.setMinimumHeight(24)
        self.spectrogram_button.setProperty("kind", "quiet")
        self.spectrogram_button.clicked.connect(self._open_spectrogram)
        footer_row.addWidget(self.spectrogram_button)
        footer_row.addStretch(1)
        self.metadata_actions = QWidget()
        actions = QVBoxLayout(self.metadata_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(16)
        actions.addWidget(footer)
        body.addWidget(self.metadata_actions)
        self.footer = footer

        self.wikidata_release_actions = QWidget()
        wikidata_layout = QVBoxLayout(self.wikidata_release_actions)
        wikidata_layout.setContentsMargins(0, 0, 0, 0)
        wikidata_layout.setSpacing(4)
        self.wikidata_release_lookup = QPushButton(words.WHY_WIKIDATA())
        self.wikidata_release_lookup.setObjectName("reviewWikidataReleaseButton")
        self.wikidata_release_lookup.setAccessibleName(words.WHY_WIKIDATA_NAME())
        self.wikidata_release_lookup.setToolTip(words.WHY_WIKIDATA_HINT())
        self.wikidata_release_lookup.setProperty("kind", "quiet")
        self.wikidata_release_lookup.setMinimumHeight(24)
        wikidata_layout.addWidget(self.wikidata_release_lookup, 0, Qt.AlignmentFlag.AlignLeft)
        self.wikidata_release_status = _label("", "reviewWikidataReleaseStatus", rich=True)
        self.wikidata_release_status.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self.wikidata_release_status.setOpenExternalLinks(True)
        self.wikidata_release_status.setMinimumHeight(24)
        self.wikidata_release_status.hide()
        wikidata_layout.addWidget(self.wikidata_release_status)
        actions.addWidget(self.wikidata_release_actions)
        self.wikidata_release_actions.hide()

        self.gemini_actions = QWidget()
        gemini_layout = WrappingRowLayout(self.gemini_actions)
        gemini_layout.setContentsMargins(0, 0, 0, 8)
        gemini_layout.setSpacing(8)
        self.gemini_ask = QPushButton(words.WHY_ASK())
        self.gemini_ask.setObjectName("reviewGeminiAskButton")
        self.gemini_ask.setToolTip(words.WHY_ASK_HINT())
        self.gemini_view = QPushButton(words.WHY_VIEW())
        self.gemini_view.setObjectName("reviewGeminiViewButton")
        self.gemini_view.setToolTip(words.WHY_VIEW_HINT())
        self.gemini_status = _label("", "reviewGeminiStatus")
        for control in (self.gemini_ask, self.gemini_view):
            control.setProperty("kind", "quiet")
            control.setMinimumHeight(24)
            gemini_layout.addWidget(control)
        gemini_layout.addWidget(self.gemini_status)
        actions.addWidget(self.gemini_actions)
        self.gemini_actions.hide()
        self.step_rows: list[WhyStepRow] = []
        self.evidence_row_widgets: list[WhyEvidenceRow] = []
        self.clear()
        self.set_expanded(True)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def focus_chain(self) -> list[QWidget]:
        """The heading, then the controls Tab reaches inside the body, in reading order (the
        section toggles, the footer's actions, the Wikidata and Gemini ones). Tab skips the
        hidden ones, so a folded Why is only its heading. Its rows hold no Tab stop."""

        controls = [
            widget
            for widget in self.body.findChildren(QWidget)
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        ]
        return [self.heading_row, *controls]

    def _toggle_expanded(self) -> None:
        self.set_expanded(not self._expanded)
        self.expanded_toggled.emit(self._expanded)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        layout = self.layout()
        if layout is not None:
            margin = 8 if expanded else 4
            layout.setContentsMargins(WHY_INSET, margin, WHY_INSET, margin)
        if expanded:
            self._render_body()
        self.body.setVisible(expanded)
        self.state_label.setVisible(
            expanded and self._shown is not None and self._mood_lines is None
        )
        action = words.WHY_HIDE() if expanded else words.WHY_SHOW()
        self.heading_row.setAccessibleName(action)
        self.heading_row.setAccessibleDescription(action)
        self.heading_row.setToolTip(action)
        # 0.8.65: in the top card it opens downward: a downward caret opens it, an upward one
        # folds it again.
        set_action_icon(self._caret, "caret-up" if expanded else "caret-down", size=16)
        self._fit_compact_figures()

    def _fit_compact_figures(self) -> None:
        # The title and caret share one layout item. Keep each percentage whole and on that row.
        remaining = (
            self.heading_row.width() - self.heading.sizeHint().width() - self._caret.width() - 4 - 8
        )
        for figure in self.compact_figures:
            width = figure.sizeHint().width() + 8
            fits = (
                not self._expanded
                and self._mood_lines is None
                and bool(figure.text())
                and width <= remaining
            )
            figure.setVisible(fits)
            if fits:
                remaining -= width

    # -- sections -----------------------------------------------------------------------------

    @property
    def sections(self) -> dict[str, WhySection]:
        return {
            "steps": self.steps_section,
            "evidence": self.evidence_section,
            "rules": self.rules_section,
        }

    def set_open_sections(self, states: dict[str, bool]) -> None:
        """Restore the remembered open or folded sections (not reported back)."""

        for key, section in self.sections.items():
            section.set_open(states.get(key, SECTION_DEFAULTS[key]))

    def open_sections(self) -> dict[str, bool]:
        return {key: section.is_open for key, section in self.sections.items()}

    # -- content ------------------------------------------------------------------------------

    @property
    def shown(self) -> WhyShown | None:
        return self._shown

    def clear(self) -> None:
        """No proposal: the heading and a short hint."""

        self._shown = None
        self._body_current = False
        for figure in self.compact_figures:
            figure.clear()
        self._fit_compact_figures()
        self.state_label.hide()
        self.state_label.setText("")
        self.content.hide()
        self.empty_label.show()
        self.open_evidence_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.spectrogram_button.hide()
        self._apply_mood_visibility()

    def show_mood_lines(self, lines: tuple[str, ...] | None) -> None:
        """Show selected Mood evidence in the common Why pane."""
        self._mood_lines = lines
        if lines is not None:
            self.mood_evidence.setText("\n".join(lines) if lines else words.WHY_MOOD())
            self._apply_mood_visibility()
        else:
            self.mood_evidence.hide()
            self.metadata_actions.show()
            if self._shown is None:
                self.clear()
            else:
                self.show_why(self._shown)
        self._fit_compact_figures()

    def _apply_mood_visibility(self) -> None:
        if self._mood_lines is None:
            return
        self.mood_evidence.show()
        self.metadata_actions.hide()
        self.empty_label.hide()
        self.content.hide()
        self.state_label.hide()
        self.open_evidence_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.spectrogram_button.hide()

    def _open_spectrogram(self) -> None:
        if self._shown is not None and self._shown.open_spectrogram is not None:
            self._shown.open_spectrogram()

    def show_why(self, shown: WhyShown) -> None:
        """Show one proposal's why."""

        self._shown = shown
        self._body_current = False
        document = shown.document
        self.empty_label.hide()
        self.content.show()
        self.open_evidence_button.setEnabled(True)
        self.copy_button.setEnabled(True)
        self.spectrogram_button.setVisible(shown.open_spectrogram is not None)
        word = _STATES.get(shown.state, words.WHY_REVIEW)()
        self.state_label.setText(word)
        self.state_label.setAccessibleName(words.WHY_STATE(word=word))
        if self.state_label.property("whyState") != shown.state:
            self.state_label.setProperty("whyState", shown.state)
            self._repolish(self.state_label)
        self.state_label.setVisible(self._expanded)
        if shown.overall_confidence is not None:
            meter = shown.overall_confidence
            self.compact_figures[0].setText(f"{meter.value} · {meter.word}")
            self.compact_figures[0].setAccessibleName(f"{meter.label} {meter.value}, {meter.word}")
            self.compact_figures[0].setToolTip(shown.confidence_mode)
            self.compact_figures[1].clear()
        else:
            for figure, meter, name in zip(
                self.compact_figures,
                (document.song_match, document.album_choice),
                ("Song match", "Album choice"),
                strict=True,
            ):
                figure.setText(
                    f"{_METERS[name]()} {meter.percent} %" if meter.label == name else ""
                )
        self._fit_compact_figures()
        if self._expanded:
            self._render_body()
        self._apply_mood_visibility()

    def _render_body(self) -> None:
        """Build the details for the current proposal when the Why body can be seen."""

        shown = self._shown
        if self._body_current or shown is None or self._mood_lines is not None:
            return
        document = shown.document
        draft = document.origin == "recorded" and viewing_draft()
        if draft and document.wording:
            document = replace(
                document,
                verdict=display_verdict(document),
                steps=tuple(display_values(step, document) for step in document.steps),
                song_match=display_meter(document.song_match, document.wording),
                album_choice=display_meter(document.album_choice, document.wording),
            )
        self.song_meter.set_meter(shown.overall_confidence or document.song_match)
        self.song_meter.setToolTip(shown.confidence_mode)
        self.album_meter.setVisible(shown.overall_confidence is None)
        if shown.overall_confidence is None:
            self.album_meter.set_meter(document.album_choice)
        self.verdict.setText(
            "".join(
                f"<b>{html.escape(segment.text)}</b>" if segment.bold else html.escape(segment.text)
                for segment in document.verdict
            )
        )
        self.verdict.setAccessibleName(document.verdict_text)
        if draft:
            document = replace(
                document,
                steps=tuple(display_step(step) for step in document.steps),
                rules_checked=tuple(display_group(group) for group in document.rules_checked),
            )
        self._show_review(shown)
        self._show_steps(document.steps)
        names = {source.name for source in document.sources}
        sources = document.sources
        if draft:
            sources = tuple(display_source(source) for source in sources)
        self._show_evidence(
            (
                *sources,
                *(source for source in shown.extra_sources if source.name not in names),
            ),
            display_confidence(document) if draft else document.confidence,
        )
        self._show_rules(document)
        self._show_notes((*document.notes, *shown.extra_notes))
        self._body_current = True

    def _show_review(self, shown: WhyShown) -> None:
        document = shown.document
        _clear(self.check_reasons)
        settled = shown.state in {"approved", "applied"}
        recorded = document.review.reasons
        if document.origin == "recorded" and viewing_draft():
            recorded = tuple(display_reason(reason) for reason in recorded)
        reasons = (*recorded, *shown.extra_reasons)
        if settled:
            self.check_box.hide()
            manual = document.kind == "manual_values"
            if shown.state == "applied":
                text = words.WHY_MANUAL_DONE() if manual else words.WHY_DONE()
            else:
                text = words.WHY_MANUAL_READY() if manual else words.WHY_READY()
            self.settled_text.setText(text)
            self.settled_box.setAccessibleName(text)
            self.settled_box.show()
            return
        self.settled_box.hide()
        if not reasons and not document.review.required:
            self.check_box.hide()
            return
        listen = any(reason.listen for reason in reasons)
        if reasons:
            title = words.WHY_LISTEN() if listen else words.WHY_CHECK()
        else:
            title = words.WHY_REVIEW()
        self.check_title.setText(title)
        texts = [reason.text for reason in reasons] or [words.WHY_DEFAULT()]
        for text in texts:
            self.check_reasons.addWidget(
                _label(text, "reviewWhyCheckText", selectable=True, parent=self.check_box)
            )
        self.check_box.setAccessibleName(f"{title}: {' '.join(texts)}")
        self.check_box.show()

    def _show_steps(self, steps: Sequence[WhyStep]) -> None:
        _clear(self.steps_section.body_layout)
        self.step_rows = []
        holder = QWidget()
        holder.setObjectName("reviewWhySteps")
        holder.setAccessibleName(words.WHY_STEP_COUNT(n=len(steps)))
        rows = QVBoxLayout(holder)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        for index, step in enumerate(steps, start=1):
            row = WhyStepRow(index, step, last=index == len(steps))
            rows.addWidget(row)
            self.step_rows.append(row)
        self.steps_section.body_layout.addWidget(holder)
        self.steps_section.setVisible(bool(steps))

    def _show_evidence(self, sources: Sequence[WhySource], confidence: Sequence[str] = ()) -> None:
        _clear(self.evidence_rows)
        self.evidence_row_widgets = []
        # 0.8.37 part AC2: the evidence confidence first, one plain sentence per field.
        self.confidence_labels: list[QLabel] = []
        for line in confidence:
            label = _label(line, "reviewWhyConfidenceText", selectable=True)
            label.setAccessibleName(words.WHY_CONFIDENCE(line=line))
            self.evidence_rows.addWidget(label)
            self.confidence_labels.append(label)
        for index, source in enumerate(sources):
            row = WhyEvidenceRow(source, first=index == 0)
            self.evidence_rows.addWidget(row)
            self.evidence_row_widgets.append(row)
        disagree = sum(1 for source in sources if source.disagrees)
        count = len(sources)
        summary = words.WHY_SOURCE_COUNT(n=count)
        if disagree:
            summary += " · " + words.WHY_CONFLICT_COUNT(n=disagree)
        elif count:
            summary += " · " + words.WHY_NONE_DISAGREE()
        self.evidence_section.set_summary(summary)
        self.evidence_section.setVisible(bool(sources) or bool(confidence))

    def _show_rules(self, document: WhyDocument) -> None:
        _clear(self.rules_groups)
        for group in document.rules_checked:
            box = QWidget()
            box.setObjectName("reviewWhyRuleGroup")
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(0, 0, 0, 0)
            box_layout.setSpacing(8)
            label = _GROUPS[group.group]() if group.group in _GROUPS else group.label
            box_layout.addWidget(_label(label, "reviewWhyRuleGroupLabel", wrap=False))
            chips = QWidget()
            chips.setObjectName("reviewWhyRuleChips")
            chip_row = WrappingRowLayout(chips)
            chip_row.setContentsMargins(0, 0, 0, 0)
            chip_row.setSpacing(8)
            for rule in group.rules:
                chip = _label(rule.name, "reviewWhyRuleChip", wrap=False)
                chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                chip_row.addWidget(chip)
            box_layout.addWidget(chips)
            box.setAccessibleName(f"{label}: {', '.join(rule.name for rule in group.rules)}")
            self.rules_groups.addWidget(box)
        count = document.rules_checked_count
        self.rules_section.set_summary(words.WHY_OTHER_RULES(n=count) if count else "")
        self.rules_section.setVisible(count > 0)

    def _show_notes(self, notes: Iterable[str]) -> None:
        _clear(self.notes_list)
        shown = [note for note in notes if note]
        for note in shown:
            line = _label(f"•  {note}", "reviewWhyNote", selectable=True)
            self.notes_list.addWidget(line)
        self.notes_box.setVisible(bool(shown))

    # -- Copy as text -------------------------------------------------------------------------

    def text_for_copy(self) -> str:
        if self._shown is None:
            return ""
        shown = self._shown
        text = why_text(shown.document, shown.technical, confidence=shown.overall_confidence)
        extra = [reason.text for reason in shown.extra_reasons] + list(shown.extra_notes)
        if extra:
            text = text.replace(
                "\n\nTechnical text:",
                "\n" + "\n".join(f"- {line}" for line in extra) + "\n\nTechnical text:",
                1,
            )
        return text

    def copy_as_text(self) -> None:
        text = self.text_for_copy()
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        self.copied.emit(text)

    def versions_line(self) -> str:
        return "" if self._shown is None else versions_text(self._shown.document)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)


__all__ = [
    "EMPTY_TEXT",
    "SECTION_DEFAULTS",
    "STATE_WORDS",
    "ReviewWhyPanel",
    "WhyEvidenceRow",
    "WhyMeterBar",
    "WhyMeterCard",
    "WhySection",
    "WhyShown",
    "WhyStepRow",
    "elide_path",
    "review_why_extras",
]
