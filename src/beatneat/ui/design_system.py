"""Shared design-target shell, state vocabulary, and the environment card."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat import __version__
from beatneat.messages import viewing_draft
from beatneat.ui import messages_review
from beatneat.ui import messages_writer_access as access_labels
from beatneat.ui import messages_writer_controls as msg
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import (
    NO_ACTION_ICON,
    STATE_GLYPH_SHAPES,
    lock_icon,
    paint_state_glyph,
)
from beatneat.ui.appearance import THEME_SWITCH_CHOICES
from beatneat.ui.brand import Wordmark
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.history_buttons import HistoryButton
from beatneat.ui.library_labels import badge_word
from beatneat.ui.table_paint import TextItemDelegate, TextTableModel
from beatneat.ui.widget_paint import widget_painter


@dataclass(frozen=True, slots=True)
class StatePresentation:
    """One truthful state word with its tone, emphasis, glyph and user-facing meaning.

    ``tone`` is ``neutral``, ``accent``, ``ok`` or ``danger`` (amber is not a state tone: it
    belongs to writes); ``emphasis`` is ``solid`` (settled) or ``outline`` (pending). The word
    always shows; tone, emphasis and glyph add meaning but never replace it.
    """

    key: str
    word: str
    tone: str
    emphasis: str
    glyph: str
    meaning: str


STATE_VOCABULARY: tuple[StatePresentation, ...] = (
    StatePresentation(
        "not_started", "Not started", "neutral", "outline", "○", "No attempt has been made."
    ),
    StatePresentation(
        "read",
        "Read",
        "neutral",
        "solid",
        "●",
        "Tags and technical facts were read. Not identified yet.",
    ),
    StatePresentation(
        "no_match", "No match", "neutral", "outline", "∅", "The provider answered with nothing."
    ),
    StatePresentation(
        "retryable",
        "Retryable",
        "neutral",
        "outline",
        "↻",
        "A temporary failure; safe to run again.",
    ),
    StatePresentation(
        "unresolved",
        "Unresolved",
        "neutral",
        "outline",
        "?",
        "Candidates existed but none was good enough.",
    ),
    # 0.8.10: an identified track whose tags already match (nothing to review or write).
    StatePresentation(
        "up_to_date",
        "Up to date",
        "neutral",
        "solid",
        "✓",
        "Identified; its tags already match, so nothing needs to change.",
    ),
    StatePresentation(
        "ready", "Ready", "accent", "solid", "→", "A proposal is waiting for your decision."
    ),
    StatePresentation(
        "approved",
        "Approved",
        "accent",
        "outline",
        "✓",
        "You decided; nothing is written yet.",
    ),
    StatePresentation(
        "applied",
        "Applied",
        "ok",
        "solid",
        "✓",
        "Written and verified. File Undo requires a kept backup or recovery copy.",
    ),
    # 0.9.10: before, a song stayed Applied after its change was undone.
    StatePresentation(
        "undone",
        "Undone",
        "neutral",
        "solid",
        "↻",
        "A written change was undone. The file is as it was before.",
    ),
    StatePresentation(
        "blocked",
        "Blocked",
        "danger",
        "outline",
        "!",
        "Something must be set up first (a key, a tool).",
    ),
    StatePresentation(
        "failed", "Failed", "danger", "solid", "✕", "Stopped for good; needs your attention."
    ),
)
STATE_BY_KEY = {state.key: state for state in STATE_VOCABULARY}
# The Albums view: an album's cover, a second small vocabulary built the same way (the same tones,
# emphases and painted glyphs; no cover state is amber). An album shows one badge, by precedence
# (``application/album_index.BADGE_ORDER``), and reuses Approved, Ready and Applied from
# STATE_VOCABULARY with their own meanings.
COVER_STATE_VOCABULARY: tuple[StatePresentation, ...] = (
    StatePresentation(
        "no_cover", "No cover", "neutral", "outline", "∅", "No track of the album embeds a cover."
    ),
    StatePresentation(
        "some_missing",
        "Some missing",
        "neutral",
        "outline",
        "◐",
        "Some tracks embed a cover, some do not.",
    ),
    StatePresentation(
        "check_cover",
        "Check cover",
        "neutral",
        "outline",
        "?",
        "A stand-in cover written when no original was found, or a cover chosen in Review that "
        "is still waiting to be written.",
    ),
    StatePresentation(
        "mixed_covers",
        "Mixed covers",
        "neutral",
        "outline",
        "⧉",
        "The album's tracks embed different pictures.",
    ),
    StatePresentation(
        "small_cover",
        "Small cover",
        "neutral",
        "outline",
        "◳",
        "The album's cover is under the size set in Settings (Albums view: small cover).",
    ),
)
COVER_STATE_BY_KEY = {state.key: state for state in COVER_STATE_VOCABULARY}
# Every badge a model may name in STATE_KEY_ROLE: the track states and the cover states.
ALL_STATES_BY_KEY = {**STATE_BY_KEY, **COVER_STATE_BY_KEY}
ALL_STATES_BY_KEY["review_check"] = StatePresentation(
    "review_check", "Check", "accent", "outline", "!", STATE_BY_KEY["ready"].meaning
)
STATE_TONES = ("neutral", "accent", "ok", "danger")
STATE_EMPHASES = ("solid", "outline")


def state_badge_text(state: StatePresentation) -> str:
    """The glyph and the word as text ("✓ Approved"), for logs, tooltips and plain-text places.

    A ``StateBadge`` shows the word as text and paints the glyph (``state_glyph_shape``)."""

    return f"{state.glyph} {state.word}"


def state_glyph_shape(state: StatePresentation) -> str:
    """The painted shape of a state's glyph (``action_icons.STATE_GLYPH_SHAPES``)."""

    return "warning" if state.key == "review_check" else STATE_GLYPH_SHAPES[state.glyph]


def reserve_glyph_margin(label: QLabel, wanted: int) -> None:
    """Reserve ``wanted`` pixels of ``label``'s left margin for a painted glyph (0.8.35).

    The style sheet adds its padding and border to a label's contents margins when it first
    polishes it (and takes them off when it lets go of it), so the left margin is that box plus
    the glyph's reserve. Only the reserve changes here; it used to set the whole margin, so a
    theme or Text size switch, which re-polishes the label and tells it its style changed, threw
    the box away and painted the glyph over the badge's border."""

    reserved = getattr(label, "_glyph_reserve", 0)
    if reserved == wanted:
        return
    margins = label.contentsMargins()
    label._glyph_reserve = wanted  # type: ignore[attr-defined]
    label.setContentsMargins(
        max(0, margins.left() - reserved + wanted), margins.top(), margins.right(), margins.bottom()
    )


class StateBadge(QLabel):
    """Color-independent state badge generated from the shared vocabulary.

    The QSS styles it by its ``tone`` and ``emphasis`` properties (``ui/theme.py``). The word is
    the label's text; the glyph is painted before it as a small vector shape in the badge's text
    colour, sized from the badge's font (the type scale at the Text size), so it renders the same
    in every font and on every platform. The accessible name is the word alone, so a screen
    reader never reads the glyph.
    """

    # The glyph's side as a share of the font's height, and the gap before the word.
    GLYPH_SCALE = 0.62
    GLYPH_GAP = 4

    def __init__(self, state_key: str, parent: QWidget | None = None) -> None:
        presentation = ALL_STATES_BY_KEY[state_key]
        super().__init__(presentation.word, parent)
        self.presentation = presentation
        self.setProperty("tone", presentation.tone)
        self.setProperty("emphasis", presentation.emphasis)
        self.setProperty("stateKey", presentation.key)
        # A badge is as wide as its glyph and word: it never stretches across a column.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(presentation.word)
        self.setAccessibleDescription(presentation.meaning)
        self.setToolTip(presentation.meaning)
        self._reserve_glyph()

    @property
    def glyph_shape(self) -> str:
        return state_glyph_shape(self.presentation)

    def glyph_size(self) -> int:
        """The painted glyph's side in pixels, from the badge's current font."""

        return max(7, round(self.fontMetrics().height() * self.GLYPH_SCALE))

    def glyph_rect(self) -> QRectF:
        """Where the glyph is painted: left of the word, centred on the text line."""

        size = self.glyph_size()
        contents = self.contentsRect()
        return QRectF(
            contents.left() - self.GLYPH_GAP - size,
            contents.top() + (contents.height() - size) / 2,
            size,
            size,
        )

    def _reserve_glyph(self) -> None:
        reserve_glyph_margin(self, self.glyph_size() + self.GLYPH_GAP)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # The Text size and the theme re-polish the badge: the glyph follows its font.
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._reserve_glyph()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        with widget_painter(self) as painter:
            paint_state_glyph(
                painter,
                self.glyph_shape,
                self.glyph_rect(),
                self.palette().color(self.foregroundRole()),
            )


# The glyphs a GlyphLabel paints alone, in words, for a screen reader (the label has no text).
GLYPH_WORDS: dict[str, str] = {
    "circle": "Not started",
    "dot": "Done",
    "slashed_circle": "None",
    "cycle": "Retry",
    "question": "Unknown",
    "arrow": "Next",
    "check": "Yes",
    "exclamation": "Attention",
    "cross": "No",
}


class GlyphLabel(QLabel):
    """A label whose leading glyph is painted, not typed (0.8.26).

    The design system's badge glyphs (``action_icons.STATE_GLYPH_SHAPES``: ○ ● ∅ ↻ ? → ✓ ! ✕ and
    the cover states' ◐ ⧉ ◳) are missing from the bundled fonts, or drawn there in a shape that
    reads as something else (IBM Plex Sans' ✓ looks like a √). A label that leads with one paints
    it as the same small vector shape a StateBadge uses, in the label's text colour, so the theme's
    QSS ``color`` for the label decides it and it renders the same in every font, theme and Text
    size. The text after the glyph is the label's own (plain or rich, selectable or not), set in
    by the glyph and ``gap``; a wrapping label puts the glyph on its first line. With no text the
    glyph is centred in the label (a mark in a circle, a verdict glyph). Any other character
    (an en dash, say) is drawn as text in the glyph's place.
    """

    GLYPH_SCALE = StateBadge.GLYPH_SCALE

    def __init__(
        self,
        glyph: str,
        text: str = "",
        parent: QWidget | None = None,
        *,
        gap: int = 6,
    ) -> None:
        super().__init__(parent)
        self._glyph = glyph
        self._gap = gap
        super().setText(text)
        self._reserve_glyph()

    @property
    def glyph(self) -> str:
        return self._glyph

    @property
    def glyph_shape(self) -> str | None:
        """The painted shape (``STATE_GLYPH_SHAPES``), or None for a glyph drawn as text."""

        return STATE_GLYPH_SHAPES.get(self._glyph)

    def set_glyph(self, glyph: str) -> None:
        self._glyph = glyph
        self.update()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._reserve_glyph()

    def glyph_size(self) -> int:
        """The painted glyph's side in pixels, from the label's current font."""

        return max(7, round(self.fontMetrics().height() * self.GLYPH_SCALE))

    def glyph_rect(self) -> QRectF:
        """Where the glyph is painted: centred when alone, else left of the text; on the first
        line when the label wraps or is aligned to the top, else centred on the label."""

        size = self.glyph_size()
        contents = self.contentsRect()
        line = min(self.fontMetrics().height(), contents.height())
        on_first_line = self.wordWrap() or bool(self.alignment() & Qt.AlignmentFlag.AlignTop)
        if on_first_line:
            top = contents.top() + (line - size) / 2
        else:
            top = contents.top() + (contents.height() - size) / 2
        if not self.text():
            return QRectF(contents.left() + (contents.width() - size) / 2, top, size, size)
        return QRectF(contents.left() - self._gap - size, top, size, size)

    def sizeHint(self) -> QSize:
        return self._fit(super().sizeHint())

    def minimumSizeHint(self) -> QSize:
        return self._fit(super().minimumSizeHint())

    def _fit(self, hint: QSize) -> QSize:
        if self.text():
            return hint
        # A glyph alone: at least the glyph's side wide and a text line tall.
        margins = self.contentsMargins()
        frame = 2 * self.frameWidth()
        width = self.glyph_size() + margins.left() + margins.right() + frame
        height = self.fontMetrics().height() + margins.top() + margins.bottom() + frame
        return QSize(max(hint.width(), width), max(hint.height(), height))

    def _reserve_glyph(self) -> None:
        reserve_glyph_margin(self, self.glyph_size() + self._gap if self.text() else 0)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # The Text size and the theme re-polish the label: the glyph follows its font.
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._reserve_glyph()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        with widget_painter(self) as painter:
            color = self.palette().color(self.foregroundRole())
            box = self.glyph_rect()
            shape = self.glyph_shape
            if shape is not None:
                paint_state_glyph(painter, shape, box, color)
            elif self._glyph:
                painter.setPen(color)
                painter.setFont(self.font())
                wide = QRectF(box.left() - box.width(), box.top(), box.width() * 3, box.height())
                flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip
                painter.drawText(wide, int(flags), self._glyph)

    def glyph_words(self) -> str:
        """The glyph in words ("Yes" for a check), for an accessible name when it stands alone."""

        shape = self.glyph_shape
        return GLYPH_WORDS.get(shape, "") if shape is not None else ""


# 0.8.10: the table cell form of a StateBadge. A model returns the state key in this
# role (or None); ``StateBadgeDelegate`` paints the word and the glyph as a pill.
STATE_KEY_ROLE = int(Qt.ItemDataRole.UserRole) + 140

# The pill's colours by (tone, emphasis): (text, fill, border) theme token names, the same as the
# StateBadge rules of ui/theme.py.
_BADGE_TOKENS: dict[tuple[str, str], tuple[str, str | None, str]] = {
    ("neutral", "solid"): ("text2", "raised2", "raised2"),
    ("neutral", "outline"): ("text2", None, "line_strong"),
    ("accent", "solid"): ("accent", "accent_bg", "accent_bg"),
    ("accent", "outline"): ("accent", None, "accent"),
    ("ok", "solid"): ("ok", "ok_bg", "ok_bg"),
    ("ok", "outline"): ("ok", None, "ok"),
    ("danger", "solid"): ("danger", "danger_bg", "danger_bg"),
    ("danger", "outline"): ("danger", None, "danger"),
}


def badge_colours(
    state: StatePresentation, tokens: dict[str, str]
) -> tuple[QColor, QColor | None, QColor]:
    """The text, fill (None: transparent) and border colours of a state's pill."""

    text, fill, border = _BADGE_TOKENS[(state.tone, state.emphasis)]
    return (
        QColor(tokens[text]),
        None if fill is None else QColor(tokens[fill]),
        QColor(tokens[border]),
    )


def state_badge_width(font: QFont, word: str) -> int:
    """The width a state pill needs for ``word`` in ``font`` (glyph, gaps and padding)."""

    badge_font = QFont(font)
    badge_font.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetrics(badge_font)
    glyph = max(7, round(metrics.height() * StateBadge.GLYPH_SCALE))
    return 16 + glyph + StateBadge.GLYPH_GAP + metrics.horizontalAdvance(word) + 12


def paint_state_badge(
    painter: QPainter,
    box: QRectF,
    state: StatePresentation,
    tokens: dict[str, str],
    font: QFont,
    *,
    word: str | None = None,
) -> QRectF:
    """Paint one state pill at the left of ``box``: glyph then word, at the font's size.

    Returns the pill's rectangle. ``word`` replaces the state's word (a live stage such as
    "Fingerprinting…" shown with the neutral outline look); the glyph is then left out.
    """

    label = state.word if word is None else word
    badge_font = QFont(font)
    badge_font.setWeight(QFont.Weight.DemiBold)
    painter.save()
    painter.setFont(badge_font)
    # Measured on the painter's device, so a high-DPI screen elides nothing that fits.
    metrics = painter.fontMetrics()
    painter.restore()
    glyph = 0 if word is not None else max(7, round(metrics.height() * StateBadge.GLYPH_SCALE))
    gap = 0 if glyph == 0 else StateBadge.GLYPH_GAP
    height = min(box.height() - 2, metrics.height() + 6)
    # A little slack, so rounding never elides a word that fits.
    width = min(box.width(), 20 + glyph + gap + metrics.horizontalAdvance(label))
    pill = QRectF(box.left(), box.top() + (box.height() - height) / 2, width, height)
    text_colour, fill, border = badge_colours(state, tokens)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(border, 1))
    painter.setBrush(fill if fill is not None else Qt.BrushStyle.NoBrush)
    radius = height / 2
    painter.drawRoundedRect(pill.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    left = pill.left() + 8
    if glyph:
        paint_state_glyph(
            painter,
            state_glyph_shape(state),
            QRectF(left, pill.top() + (height - glyph) / 2, glyph, glyph),
            text_colour,
        )
        left += glyph + gap
    painter.setFont(badge_font)
    painter.setPen(text_colour)
    text_box = QRectF(left, pill.top(), max(0.0, pill.right() - 8 - left), height)
    painter.drawText(
        text_box,
        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
        metrics.elidedText(label, Qt.TextElideMode.ElideRight, int(text_box.width())),
    )
    painter.restore()
    return pill


class StateBadgeDelegate(TextItemDelegate):
    """Paint a table cell's state as a StateBadge pill (0.8.10).

    The model gives the state key in ``STATE_KEY_ROLE`` and the cell's words in the display
    role (the state's word, or a live stage such as "Fingerprinting…"). Rows stay neutral: the
    delegate draws the ordinary cell surface (selection, hover) and the pill on it. The colours
    follow the window's theme (``documentation_rendering.theme_tokens``).
    """

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        key = index.data(STATE_KEY_ROLE)
        state = ALL_STATES_BY_KEY.get(key) if isinstance(key, str) else None
        if state is None:
            super().paint(painter, option, index)
            return
        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        words = surface.text
        surface.text = ""
        widget = surface.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, surface, painter, widget)
        tokens = theme_tokens(widget) if widget is not None else {}
        if not tokens:
            return
        box = QRectF(option.rect).adjusted(6, 2, -4, -2)
        paint_state_badge(
            painter,
            box,
            state,
            tokens,
            option.font,
            word=None if words in {"", state.word} else words,
        )

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + 40, hint.height())


# -- 0.8.36 (part RD): Review's rows are neutral; the State column shows a
# StateBadge and the Confidence column the slim Song match bar beside the number.

_TOKENS_BY_SELECTION: dict[int, dict[str, str]] = {}


def option_tokens(option: QStyleOptionViewItem, widget: QWidget | None) -> dict[str, str]:
    """The theme tokens of a cell, found from its palette's Highlight (the views' selection
    colour is ``accent-soft``, which differs per theme), else from the widget. One dictionary
    look-up per cell."""

    if not _TOKENS_BY_SELECTION:
        from beatneat.ui.theme import THEME_TOKENS

        for tokens in THEME_TOKENS.values():
            _TOKENS_BY_SELECTION[QColor(tokens["accent_bg"]).rgb()] = tokens
    found = _TOKENS_BY_SELECTION.get(option.palette.color(QPalette.ColorRole.Highlight).rgb())
    if found is not None:
        return found
    return theme_tokens(widget) if widget is not None else {}


# The vocabulary state each Review state's first words name; any other words (a recheck, a
# rescan, missing artwork) show as a neutral outlined pill with those words.
_REVIEW_STATE_KEYS: dict[str, str] = {
    "ready": "ready",
    "approved": "approved",
    "applied": "applied",
    "artwork updated": "applied",
    "undone": "undone",
    "no changes": "up_to_date",
}


_UNDONE_AT = re.compile(r"undone at (\d\d:\d\d)")


def _sentence(text: str) -> str:
    """Sentence case for words drawn from Review's state text ("Metadata Changes")."""

    text = text.strip()
    return text[:1].upper() + text[1:].lower() if text else text


_REVIEW_DETAILS = {
    message.text: message
    for message in (
        words.QUEUE_NAME_DISAGREES,
        words.QUEUE_COVER_KEPT,
        words.QUEUE_COVER_WAITING,
        words.AUDIO_LEVEL_UNDONE,
        words.QUEUE_UNDO_AVAILABLE,
        words.QUEUE_ALBUM_RECHECK,
        words.LIBRARY_COVER,
        words.QUEUE_COVER_ONLY,
        words.HOME_RESCAN,
        words.QUEUE_METADATA_CHANGES,
        words.QUEUE_ARTWORK_NEEDED,
        words.QUEUE_PATH_CHANGE,
        words.QUEUE_ARTWORK_UPDATED,
    )
}


def _review_detail(text: str) -> str:
    message = _REVIEW_DETAILS.get(text)
    return message() if message else text


def review_state_parts(text: str) -> tuple[StatePresentation, str | None, str]:
    """Only cache source words. A translated state keeps its normal glyph and tone."""
    state, word, detail = _review_state_parts(text)
    if not viewing_draft():
        return state, word, detail
    if word is not None:
        return state, _review_detail(word), ""
    undone_at = _UNDONE_AT.fullmatch(state.word.casefold())
    shown = messages_review.UNDONE_AT(time=undone_at[1]) if undone_at else badge_word(state.key)
    return replace(state, word=shown), None, _review_detail(detail)


@lru_cache(maxsize=512)
def _review_state_parts(text: str) -> tuple[StatePresentation, str | None, str]:
    """A Review State text as (the state, the pill's own words or None, the words after it).

    "Ready · Metadata Changes" is Ready + "Metadata changes"; "Applied · Undo available" is
    Applied + "Undo available"; "No Changes" is Up to date; "Album Recheck Needed" is a neutral
    pill reading "Album recheck needed"."""

    head, _separator, rest = text.partition(" · ")
    folded = head.strip().casefold()
    if _UNDONE_AT.fullmatch(folded):  # the pill keeps its sign and names the time
        return replace(STATE_BY_KEY["undone"], word=_sentence(head)), None, _sentence(rest)
    key = _REVIEW_STATE_KEYS.get(folded)
    if key is None:
        return STATE_BY_KEY["unresolved"], _sentence(text) or "—", ""
    detail = rest
    if folded == "artwork updated":
        detail = "Artwork updated" + (f" · {rest}" if rest else "")
    return STATE_BY_KEY[key], None, _sentence(detail)


class ReviewStateBadgeDelegate(TextItemDelegate):
    """Review's State column: the StateBadge of the row's state and, after it, its detail in
    ``text-2`` ("Ready" then "Metadata changes"). The cell's text (search, sort, tests) is
    unchanged; only the painting differs."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        text = surface.text
        if not text:
            super().paint(painter, option, index)
            return
        surface.text = ""
        widget = surface.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, surface, painter, widget)
        tokens = option_tokens(option, widget)
        if not tokens:
            return
        state, word, detail = review_state_parts(text)
        box = QRectF(option.rect).adjusted(6, 2, -6, -2)
        pill = paint_state_badge(painter, box, state, tokens, option.font, word=word)
        if detail and pill.right() + 12 < box.right():
            painter.save()
            painter.setPen(QColor(tokens["text2"]))
            painter.setFont(option.font)
            rest = QRectF(pill.right() + 8, box.top(), box.right() - pill.right() - 8, box.height())
            painter.drawText(
                rest,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                painter.fontMetrics().elidedText(
                    detail, Qt.TextElideMode.ElideRight, int(rest.width())
                ),
            )
            painter.restore()


@lru_cache(maxsize=256)
def percent_of(text: str) -> float | None:
    """The fraction a Confidence cell shows ("87%" is 0.87; "—" none)."""

    digits = text.strip().rstrip("%").strip()
    try:
        value = float(digits)
    except ValueError:
        return None
    return max(0.0, min(1.0, value / 100.0))


_BAR_COLOURS: dict[str, tuple[QColor, QColor]] = {}


def confidence_bar_colours(tokens: dict[str, str]) -> tuple[QColor, QColor]:
    """The table confidence bar's track (``line``) and fill (``accent``), made once per theme."""

    key = tokens["accent_bg"]
    colours = _BAR_COLOURS.get(key)
    if colours is None:
        colours = (QColor(tokens["line"]), QColor(tokens["accent"]))
        _BAR_COLOURS[key] = colours
    return colours


class ConfidenceBarDelegate(TextItemDelegate):
    """Review's Confidence column: the number, right-aligned, then the slim Song match bar (6 px,
    a ``line`` track and an ``accent`` fill: Why this proposal's meter in a table). No bar
    without a score; the bar leaves when the column is too narrow for it. 0.8.58 (Review option
    D): with ``word`` (the fraction's word, as Why this proposal says it: Confident, Needs
    review), the word follows the bar in ``muted`` while the column has room for it."""

    BAR_HEIGHT = 6
    BAR_MAXIMUM = 72
    BAR_MINIMUM = 24
    # With its word the bar is the design's short one (option D).
    BAR_WITH_WORD = 36

    @staticmethod
    def word_width(metrics: QFontMetrics) -> int:
        return max(
            metrics.horizontalAdvance(label()) for label in (words.CONFIDENT, words.NEEDS_REVIEW)
        )

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        word: Callable[[float], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._word = word

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        text = surface.text
        fraction = percent_of(text) if text else None
        warning = getattr(index.model(), "confidence_warning", None)
        if (
            fraction is None
            and text
            and warning is not None
            and warning(index.row())
            and surface.widget is not None
        ):
            surface.text = ""
            surface.widget.style().drawControl(
                QStyle.ControlElement.CE_ItemViewItem, surface, painter, surface.widget
            )
            painter.save()
            box = option.rect.adjusted(6, 0, -4, 0)
            color = option.palette.color(QPalette.ColorRole.Text)
            paint_state_glyph(
                painter, "warning", QRectF(box.left(), box.center().y() - 6, 12, 12), color
            )
            strong = QFont(option.font)
            strong.setWeight(QFont.Weight.DemiBold)
            painter.setFont(strong)
            painter.setPen(color)
            painter.drawText(
                box.adjusted(17, 0, 0, 0),
                Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(strong).elidedText(
                    text, Qt.TextElideMode.ElideRight, max(0, box.width() - 17)
                ),
            )
            painter.restore()
            return
        if fraction is None:
            super().paint(painter, option, index)
            return
        surface.text = ""
        widget = surface.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, surface, painter, widget)
        tokens = option_tokens(option, widget)
        if not tokens:
            return
        track, fill = confidence_bar_colours(tokens)
        rect = option.rect.adjusted(8, 0, -8, 0)
        number_width = min(option.fontMetrics.horizontalAdvance("100%"), rect.width())
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setFont(option.font)
        painter.setPen(
            option.palette.color(
                QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
            )
        )
        number_box = QRectF(rect.left(), rect.top(), number_width, rect.height())
        painter.drawText(
            number_box, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), text
        )
        room = rect.right() - number_box.right() - 8
        word = self._word(fraction) if self._word is not None else ""
        word_width = option.fontMetrics.horizontalAdvance(word) if word else 0
        if word and room < self.BAR_MINIMUM + 8 + word_width:
            word = ""  # too narrow for the word: the bar alone
        bar_room = room - (8 + word_width if word else 0)
        if word:
            bar_room = min(bar_room, self.BAR_WITH_WORD)
        if word:
            muted = tokens.get("muted")
            if muted and not selected:
                painter.setPen(QColor(muted))
            word_box = QRectF(rect.right() - word_width, rect.top(), word_width, rect.height())
            painter.drawText(
                word_box, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), word
            )
        if bar_room >= self.BAR_MINIMUM:
            width = min(float(self.BAR_MAXIMUM), bar_room)
            top = rect.top() + (rect.height() - self.BAR_HEIGHT) / 2
            bar = QRectF(number_box.right() + 8, top, width, self.BAR_HEIGHT)
            radius = self.BAR_HEIGHT / 2
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(bar, radius, radius)
            if fraction > 0:
                painter.setBrush(fill)
                filled = QRectF(
                    bar.left(),
                    bar.top(),
                    max(float(self.BAR_HEIGHT), width * fraction),
                    bar.height(),
                )
                painter.drawRoundedRect(filled, radius, radius)
        painter.restore()

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        hint = super().sizeHint(option, index)
        extra = self.BAR_MAXIMUM + 8
        if self._word is not None:
            extra = self.BAR_WITH_WORD + 16 + self.word_width(option.fontMetrics)
        return QSize(hint.width() + extra, hint.height())


# 0.8.58 (Review option D): the Integrity column's badge for each kind of cell text.
_INTEGRITY_OK_PREFIX = "No material anomaly"


def integrity_badge(text: str) -> tuple[str, str]:
    """The Integrity cell's badge: (state key, word). "OK" for no anomaly, "Damaged" for a
    damaged source, else the anomaly's first words ("Truncated -12%")."""

    from beatneat.domain.source_damage import DAMAGED_SOURCE_BADGE, OUTDATED_LABEL

    if text.startswith(DAMAGED_SOURCE_BADGE):
        return "failed", words.LIBRARY_DAMAGED()
    if text == OUTDATED_LABEL:
        return "not_started", words.LIBRARY_INTEGRITY_OUTDATED()
    if text.startswith(_INTEGRITY_OK_PREFIX):
        return "applied", "OK"
    return "not_started", text.split(" · ", 1)[0].strip() or text


class ReviewIntegrityDelegate(TextItemDelegate):
    """Review's Integrity column: a short badge (OK, Damaged, the anomaly); the whole text stays
    the cell's (its tooltip, search, sort and tests)."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        surface = QStyleOptionViewItem(option)
        self.initStyleOption(surface, index)
        text = surface.text
        if not text:
            super().paint(painter, option, index)
            return
        surface.text = ""
        widget = surface.widget
        style = widget.style() if widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, surface, painter, widget)
        tokens = option_tokens(option, widget)
        if not tokens:
            return
        key, word = integrity_badge(text)
        box = QRectF(option.rect).adjusted(6, 2, -6, -2)
        paint_state_badge(painter, box, STATE_BY_KEY[key], tokens, option.font, word=word)


class _SelectedReviewCellDelegate(TextItemDelegate):
    """Reuse repeated selected badges and meters within a Review viewport paint.

    Text, size and state determine the badge in this column. The widget, style and font are
    shared during the paint. Render into a pixmap on the second occurrence, then reuse it for
    the remaining cells. Unique values paint directly and the cache is small and per paint.
    Clipped cells and scaled viewports follow the original painter.
    """

    _CACHE_LIMIT = 32
    _CELL_PIXEL_LIMIT = 32768

    def __init__(self, table: QAbstractItemView, original: TextItemDelegate) -> None:
        super().__init__(table)
        self._original = original
        self._cells: dict[tuple[str | None, int, int, int], QPixmap | None] = {}
        self._paint_bounds = QRect()
        table.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(event, QPaintEvent) and isinstance(watched, QWidget):
            self._cells.clear()
            self._paint_bounds = (
                event.rect().intersected(watched.rect())
                if watched.devicePixelRatioF() == 1.0
                else QRect()
            )
        return super().eventFilter(watched, event)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        rect = option.rect
        model = index.model()
        if (
            not option.state & QStyle.StateFlag.State_Selected
            or not isinstance(model, TextTableModel)
            # A clipped antialiased shape can round a channel differently from a fully
            # drawn tile. Keep the original draw at viewport and dirty-region edges.
            or not self._paint_bounds.contains(rect)
            or not 0 < rect.width() * rect.height() <= self._CELL_PIXEL_LIMIT
        ):
            self._original.paint(painter, option, index)
            return
        key = (
            model.text_for_paint(index.row(), index.column()),
            option.state.value,
            rect.width(),
            rect.height(),
        )
        if key not in self._cells:
            if len(self._cells) < self._CACHE_LIMIT:
                self._cells[key] = None
            self._original.paint(painter, option, index)
            return
        tile = self._cells[key]
        if tile is None:
            device = painter.device()
            tile = QPixmap(rect.size())
            if (
                device is None
                or tile.isNull()
                or (tile.logicalDpiX(), tile.logicalDpiY())
                != (device.logicalDpiX(), device.logicalDpiY())
            ):
                self._original.paint(painter, option, index)
                return
            tile.fill(Qt.GlobalColor.transparent)
            local = QStyleOptionViewItem(option)
            local.rect = QRect(0, 0, rect.width(), rect.height())
            canvas = QPainter(tile)
            try:
                canvas.setRenderHints(painter.renderHints())
                self._original.paint(canvas, local, index)
            finally:
                canvas.end()
            self._cells[key] = tile
        painter.drawPixmap(rect.topLeft(), tile)


def install_review_row_painting(
    table: QAbstractItemView,
    *,
    confidence_column: int,
    state_column: int,
    confidence_word: Callable[[float], str] | None = None,
    integrity_column: int | None = None,
) -> None:
    """3B: Review's State column as a StateBadge and its Confidence column with the bar (0.8.58:
    and ``confidence_word``'s word after it; the Integrity column as a short badge)."""

    table.setItemDelegateForColumn(
        state_column, _SelectedReviewCellDelegate(table, ReviewStateBadgeDelegate(table))
    )
    if integrity_column is not None:
        table.setItemDelegateForColumn(
            integrity_column, _SelectedReviewCellDelegate(table, ReviewIntegrityDelegate(table))
        )
    table.setItemDelegateForColumn(
        confidence_column,
        _SelectedReviewCellDelegate(table, ConfidenceBarDelegate(table, word=confidence_word)),
    )


class _SplitFaceLink(QObject):
    """V-17: a split button is one control: while its face is disabled, its menu half wears the
    secondary look (``faceEnabled = false``) instead of staying primary beside it."""

    def __init__(self, face: QWidget, menu_button: QWidget) -> None:
        super().__init__(face)
        self._menu_button = menu_button
        face.installEventFilter(self)
        self._sync(face)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.EnabledChange and isinstance(watched, QWidget):
            self._sync(watched)
        return False

    def _sync(self, face: QWidget) -> None:
        enabled = face.isEnabled()
        if self._menu_button.property("faceEnabled") == enabled:
            return
        self._menu_button.setProperty("faceEnabled", enabled)
        style = self._menu_button.style()
        style.unpolish(self._menu_button)
        style.polish(self._menu_button)
        self._menu_button.update()


def link_split_button(face: QWidget, menu_button: QWidget) -> None:
    """Keep a split button's menu half in its face's variant (V-17)."""

    _SplitFaceLink(face, menu_button)


class WriterLeaseChip(QToolButton):
    """The top bar's writer-lease chip; while read-only it shows a padlock in its text colour."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lock = False

    def set_lock(self, lock: bool) -> None:
        self._lock = lock
        self.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if lock
            else Qt.ToolButtonStyle.ToolButtonTextOnly
        )
        self._refresh_lock()

    def has_lock(self) -> bool:
        return self._lock

    def _refresh_lock(self) -> None:
        if self._lock:
            self.ensurePolished()
            self.setIcon(lock_icon(self.palette().color(QPalette.ColorRole.ButtonText)))
            self.setIconSize(QSize(14, 14))
        else:
            self.setIcon(QIcon())

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # A theme switch re-polishes the chip: the padlock takes the new text colour.
        if self._lock and event.type() in {QEvent.Type.PaletteChange, QEvent.Type.StyleChange}:
            self.setIcon(lock_icon(self.palette().color(QPalette.ColorRole.ButtonText)))


class TopBar(QFrame):
    """Permanent navigation, brand, theme, and Help controls.

    0.8.4: the design system's top bar: on the left the app icon (28 px), the name, the version
    chip and the writer-lease chip, at the design system's top-bar height; on the right the theme
    switch, the Assistant button (the Assistant side panel) and the Help button, which toggles the
    Help side panel (it replaced Legend; the Legend's content is Help's "What each state badge
    means").

    0.8.61: Back and Forward come first, before the app's
    name (``ui/history_buttons.py``): the platform's arrows, disabled until there is a place to
    go back or forward to (``set_history``). They, the keys (Alt+Left and Alt+Right; Cmd+[ and
    Cmd+] on macOS) and the mouse's back and forward buttons walk the places visited
    (``ui/navigation_controller.py``).
    """

    # The design system's size-topbar and the app icon's size in it.
    HEIGHT = 56
    ICON_SIZE = 28

    theme_requested = Signal(str)
    help_requested = Signal()
    # The Assistant side panel (ui/assistant_panel.py): its button sits just before Help.
    assistant_requested = Signal()
    take_over_writing_requested = Signal()
    stop_takeover_requested = Signal()
    # 0.8.59: hand writing to a read-only automation server (ui/writer_handover.py).
    hand_writing_requested = Signal()
    # 0.9.7: Give writing back (after Take over writing; ui/writer_lease_controller.py).
    give_back_requested = Signal()
    # 0.8.61: the Back and Forward buttons.
    back_requested = Signal()
    forward_requested = Signal()

    def __init__(self, *, theme: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("topBar")
        self.setAccessibleName("Application controls")
        self.setFixedHeight(self.HEIGHT)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(12)

        # 0.8.61: Back and Forward, first in the bar and in the Tab order.
        history = QHBoxLayout()
        history.setContentsMargins(0, 0, 0, 0)
        history.setSpacing(4)
        self.back_button = HistoryButton(forward=False)
        self.back_button.clicked.connect(self.back_requested)
        history.addWidget(self.back_button)
        self.forward_button = HistoryButton(forward=True)
        self.forward_button.clicked.connect(self.forward_requested)
        history.addWidget(self.forward_button)
        layout.addLayout(history)

        # The smallest drawing's outline would look heavy at this size.
        icon_path = Path(__file__).resolve().parents[1] / "assets" / "beatneat-icon-medium.svg"
        icon = QLabel()
        icon.setObjectName("topBarIcon")
        icon.setPixmap(QIcon(str(icon_path)).pixmap(self.ICON_SIZE, self.ICON_SIZE))
        icon.setAccessibleName("BeatNeat application icon")
        layout.addWidget(icon)

        wordmark = Wordmark()
        wordmark.setObjectName("topBarWordmark")
        layout.addWidget(wordmark)
        version = QLabel(f"v{__version__}")
        version.setObjectName("versionChip")
        version.setProperty("tone", "neutral")
        version.setAccessibleName(f"Version {__version__}")
        layout.addWidget(version)
        # 0.7.80: shown while this window may not write (the database writer lease); while
        # read-only its menu offers "Take over writing…" (ui/writer_takeover.py).
        self.writer_chip = WriterLeaseChip()
        self.writer_chip.setObjectName("writerLeaseChip")
        # The chip draws its own padlock (or no icon): decorate_action_buttons leaves it alone.
        self.writer_chip.setProperty("actionIcon", NO_ACTION_ICON)
        self.writer_chip.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # A chip shows its words (decorate_action_buttons gives every tool button an icon).
        self.writer_chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.writer_menu = QMenu(self.writer_chip)
        self.writer_menu.setObjectName("writerLeaseMenu")
        self.take_over_writing_action = QAction(words.SETTINGS_ACTION_TAKE_OVER(), self.writer_menu)
        self.take_over_writing_action.setObjectName("takeOverWritingAction")
        self.take_over_writing_action.setToolTip(msg.WRITER_CONTROLS_TAKE())
        self.take_over_writing_action.triggered.connect(self.take_over_writing_requested)
        self.stop_takeover_action = QAction(msg.WRITER_CONTROLS_STOP(), self.writer_menu)
        self.stop_takeover_action.setObjectName("stopTakeoverAction")
        self.stop_takeover_action.setToolTip(msg.WRITER_CONTROLS_STOP_HINT())
        self.stop_takeover_action.triggered.connect(self.stop_takeover_requested)
        # 0.8.59: while this window writes beside a read-only automation server.
        self.hand_writing_action = QAction(
            access_labels.WRITER_ACCESS_HAND_LABEL(), self.writer_menu
        )
        self.hand_writing_action.setObjectName("handWritingToServerAction")
        self.hand_writing_action.setToolTip(msg.WRITER_CONTROLS_HAND())
        self.hand_writing_action.triggered.connect(self.hand_writing_requested)
        # 0.9.7: after Take over writing: start the background server again and let it write.
        self.give_back_action = QAction(access_labels.WRITER_ACCESS_GIVE(), self.writer_menu)
        self.give_back_action.setObjectName("giveWritingBackAction")
        self.give_back_action.setToolTip(msg.WRITER_CONTROLS_GIVE())
        self.give_back_action.triggered.connect(self.give_back_requested)
        self.check_server_action = QAction(words.WRITER_CHECK_SERVER(), self.writer_menu)
        self.check_server_action.setObjectName("checkWriterServerAction")
        self.check_server_action.setToolTip(words.WRITER_CHECK_HINT())
        self.writer_menu.addAction(self.check_server_action)
        self.writer_menu.addAction(self.take_over_writing_action)
        self.writer_menu.addAction(self.stop_takeover_action)
        self.writer_menu.addAction(self.hand_writing_action)
        self.writer_menu.addAction(self.give_back_action)
        self.writer_chip.hide()
        layout.addWidget(self.writer_chip)
        layout.addStretch(1)

        self.theme_switch = QComboBox()
        self.theme_switch.setObjectName("topBarThemeSwitch")
        self.theme_switch.setAccessibleName("Application theme")
        for label, value in THEME_SWITCH_CHOICES:
            self.theme_switch.addItem(label, value)
        selected = self.theme_switch.findData(theme)
        self.theme_switch.setCurrentIndex(
            selected if selected >= 0 else self.theme_switch.findData("system")
        )
        self.theme_switch.currentIndexChanged.connect(self._emit_theme)
        layout.addWidget(self.theme_switch)

        self.assistant_button = QPushButton(words.STEP_ASSISTANT())
        self.assistant_button.setObjectName("assistantButton")
        # A speech bubble with a spark (ui/action_icons.py).
        self.assistant_button.setProperty("actionIcon", "assistant")
        self.assistant_button.setCheckable(True)
        self.assistant_button.setAccessibleName(words.STEP_ASSISTANT())
        self.assistant_button.setAccessibleDescription(words.NAV_ASSISTANT_DESCRIPTION())
        self.assistant_button.setToolTip(words.NAV_ASSISTANT_TIP())
        self.assistant_button.clicked.connect(self.assistant_requested)
        layout.addWidget(self.assistant_button)

        self.help_button = QPushButton(words.HELP_NAME())
        self.help_button.setObjectName("helpButton")
        # A question mark in a circle (ui/action_icons.py).
        self.help_button.setProperty("actionIcon", "help")
        self.help_button.setCheckable(True)
        self.help_button.setAccessibleName(words.HELP_NAME())
        self.help_button.setAccessibleDescription(words.NAV_HELP_DESCRIPTION())
        self.help_button.setToolTip(words.NAV_HELP_TIP())
        self.help_button.clicked.connect(self.help_requested)
        layout.addWidget(self.help_button)

    def set_history(self, back: str | None, forward: str | None) -> None:
        """Where Back and Forward go ("Library", "Settings > Covers"); None disables one."""

        self.back_button.set_target(back)
        self.forward_button.set_target(forward)

    def set_writer_state(
        self,
        text: str | None,
        *,
        tone: str = "neutral",
        detail: str = "",
        can_take_over: bool = False,
        can_check: bool = False,
        taking_over: bool = False,
        lock: bool = False,
        can_hand_over: bool = False,
        can_give_back: bool = False,
    ) -> None:
        """Show why this window may not write (0.7.80); ``None`` hides the chip.

        ``can_take_over`` offers "Take over writing…" in the chip's menu; ``taking_over`` offers
        "Stop waiting for the server" instead. ``can_hand_over`` (0.8.59) offers "Hand writing to
        the server…" (this window writes beside a read-only automation server); ``can_give_back``
        (0.9.7) offers "Give writing back" (this window took writing over; the server is
        stopped). A chip with none has no menu. ``lock`` shows the padlock glyph before the
        words (the neutral read-only chip).
        """

        chip = self.writer_chip
        self.take_over_writing_action.setVisible(can_take_over and not taking_over)
        self.stop_takeover_action.setVisible(taking_over)
        self.hand_writing_action.setVisible(can_hand_over and not taking_over)
        self.check_server_action.setVisible(can_check and not taking_over)
        self.give_back_action.setVisible(can_give_back and not taking_over)
        if can_check or can_take_over or taking_over or can_hand_over or can_give_back:
            chip.setMenu(self.writer_menu)
        else:
            chip.setMenu(None)  # type: ignore[arg-type]  # the stubs omit Qt's nullptr
        if not text:
            chip.hide()
            return
        chip.setText(text)
        chip.setProperty("tone", tone)
        chip.set_lock(lock)
        chip.setToolTip(detail)
        chip.setAccessibleName(f"Database writes: {text}")
        chip.setAccessibleDescription(detail or text)
        style = chip.style()
        if style is not None:
            style.unpolish(chip)
            style.polish(chip)
        chip.show()

    def _emit_theme(self, _index: int) -> None:
        theme = self.theme_switch.currentData()
        if isinstance(theme, str):
            self.theme_requested.emit(theme)


class LegendView(QWidget):
    """The Legend generated exclusively from STATE_VOCABULARY (0.8.4: shown in Help)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("legendView")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        intro = QLabel(
            "Every state shows its word and a glyph; the colour adds meaning but never replaces "
            "the word. A solid badge is settled, an outlined one is pending. No state is amber: "
            "amber marks only the controls and summaries that change files."
        )
        intro.setObjectName("legendIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, state in enumerate(STATE_VOCABULARY):
            grid.addWidget(
                StateBadge(state.key),
                row,
                0,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
            meaning = QLabel(state.meaning)
            meaning.setObjectName("legendStateMeaning")
            meaning.setWordWrap(True)
            grid.addWidget(meaning, row, 1)
        layout.addLayout(grid)
        # The Albums view's cover states (one badge per album).
        cover_title = QLabel("ALBUM COVERS")
        cover_title.setObjectName("legendSectionTitle")
        layout.addWidget(cover_title)
        cover_grid = QGridLayout()
        cover_grid.setHorizontalSpacing(16)
        cover_grid.setVerticalSpacing(8)
        cover_grid.setColumnStretch(1, 1)
        for row, state in enumerate(COVER_STATE_VOCABULARY):
            cover_grid.addWidget(
                StateBadge(state.key),
                row,
                0,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
            meaning = QLabel(state.meaning)
            meaning.setObjectName("legendCoverStateMeaning")
            meaning.setWordWrap(True)
            cover_grid.addWidget(meaning, row, 1)
        layout.addLayout(cover_grid)
        cover_note = QLabel(
            "An album shows one badge: Applied (a cover written in this session), Approved (a "
            "cover chosen in Review, not written yet), then No cover, Check cover, Mixed covers, "
            "Small cover, Some missing, and Ready (a proposal waits in Review)."
        )
        cover_note.setObjectName("legendColorMeanings")
        cover_note.setWordWrap(True)
        layout.addWidget(cover_note)
        # 0.8.36: rows are never coloured; Review's confidence is a bar.
        confidence_title = QLabel("REVIEW CONFIDENCE")
        confidence_title.setObjectName("legendSectionTitle")
        layout.addWidget(confidence_title)
        confidence_note = QLabel(
            "Review's Confidence column shows each proposal's score and a slim bar: the longer "
            "the bar, the surer the match. Rows are never coloured; the State column's badge says "
            "where each file stands, and a proposal without a score shows no bar."
        )
        confidence_note.setObjectName("legendConfidenceMeaning")
        confidence_note.setWordWrap(True)
        layout.addWidget(confidence_note)
        color_note = QLabel(
            "Grey: everything at rest · Indigo: the next action, the current place, the "
            "selection and keyboard focus · Green: written and verified · Red: stopped, errors "
            "and moves to the Recycle Bin · Amber: a control or summary that changes files, and "
            "nothing else"
        )
        color_note.setObjectName("legendColorMeanings")
        color_note.setWordWrap(True)
        layout.addWidget(color_note)


class EmptyState(QFrame):
    """EmptyState (design system v6, 0.8.36): what an empty list or table
    says, centred in it, with the next action.

    One sentence in ``text-2`` (``muted`` fails AA on a table's ``sunk`` ground in Daylight) at
    ``body`` size, wrapped near 48 characters, and an optional quiet button naming the next step
    ("Clear filters"). Neutral always: an empty list is never an error, so never red.
    ``action_requested`` fires when the button is pressed.

    0.8.59: an optional plain title above the sentence ("Nothing kept as is yet"), in ``text``
    at ``body`` size and weight 600; hidden while it is empty, so a one-sentence state looks as
    before.
    """

    action_requested = Signal()
    MAXIMUM_WIDTH = 420
    MINIMUM_TEXT_WIDTH = 300

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("emptyState")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        self.setMaximumWidth(self.MAXIMUM_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(8)
        self.title = QLabel()
        self.title.setObjectName("emptyStateTitle")
        self.title.setWordWrap(True)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.hide()
        layout.addWidget(self.title)
        self.text = QLabel()
        self.text.setObjectName("emptyStateText")
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        # A short sentence on one line; a long one wraps near 48 characters (at most 420 px).
        self.text.setMinimumWidth(self.MINIMUM_TEXT_WIDTH)
        layout.addWidget(self.text)
        self.action = QPushButton()
        self.action.setObjectName("emptyStateAction")
        self.action.setProperty("kind", "quiet")
        self.action.setProperty("actionIcon", NO_ACTION_ICON)
        self.action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action.clicked.connect(self.action_requested)
        self.action.hide()
        layout.addWidget(self.action, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_message(self, text: str, action_text: str = "", *, title: str = "") -> None:
        """Show ``text`` and, when ``action_text`` is given, the next-step button; ``title``
        (0.8.59) names the empty list above the sentence."""

        if self.title.text() != title:
            self.title.setText(title)
        self.title.setVisible(bool(title))
        if self.text.text() != text:
            self.text.setText(text)
        name = f"{title}. {text}" if title else text
        if self.accessibleName() != name:
            self.setAccessibleName(name)
        self.action.setText(action_text)
        self.action.setAccessibleName(action_text)
        self.action.setVisible(bool(action_text))

    def message(self) -> str:
        return self.text.text()

    def heading(self) -> str:
        """The title shown above the sentence (0.8.59; empty: none)."""

        return self.title.text()


class EnvironmentCard(QFrame):
    """Rail summary of local prerequisites with a persistent setup entry point."""

    setup_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("environmentCard")
        self.setAccessibleName("Environment readiness")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(4)
        title = QLabel("ENVIRONMENT")
        title.setObjectName("environmentTitle")
        layout.addWidget(title)
        self.fpcalc_status = QLabel()
        self.fpcalc_status.setObjectName("environmentFpcalcStatus")
        self.key_status = QLabel()
        self.key_status.setObjectName("environmentKeyStatus")
        self.online_status = QLabel()
        self.online_status.setObjectName("environmentOnlineStatus")
        for label in (self.fpcalc_status, self.key_status, self.online_status):
            label.setWordWrap(True)
            layout.addWidget(label)
        # 0.8.4 (part D): the guided first-run setup replaced the checklist (ui/first_run.py).
        setup = QPushButton("Open setup guide")
        setup.setObjectName("setupChecklistButton")
        setup.setToolTip(
            "Choose music folders, identification and Plex step by step. Setup never changes "
            "your music files."
        )
        setup.clicked.connect(self.setup_requested)
        layout.addWidget(setup)

    def update_status(
        self, *, fpcalc: bool, key_reference: bool, online: bool, built_in: bool = False
    ) -> None:
        self.fpcalc_status.setText(f"fpcalc · {'Ready' if fpcalc else 'Blocked'}")
        key_state = "Referenced" if key_reference else "Built in" if built_in else "Not configured"
        self.key_status.setText(f"AcoustID application API key · {key_state}")
        self.online_status.setText(f"Online lookup · {'Enabled' if online else 'Off'}")
        self.fpcalc_status.setProperty("tone", "ok" if fpcalc else "danger")
        self.key_status.setProperty("tone", "ok" if key_reference or built_in else "neutral")
        self.online_status.setProperty("tone", "ok" if online else "neutral")
        for label in (self.fpcalc_status, self.key_status, self.online_status):
            label.style().unpolish(label)
            label.style().polish(label)
