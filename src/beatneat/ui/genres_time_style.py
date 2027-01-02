"""The look of the "Genres over time" section, in one place so a design pick can re-skin it.

Everything the section's views paint or style comes from here: the genre families' colours (the
shared, validated palette of ``ui/genre_palette.py``), the tints that tell a family's subgenres
apart, the depth ramp of the every-genre swarm, the marks' geometry, the type steps and the Qt
style rules of the section's frames (appended to the theme's stylesheet by ``ui/theme.py``).

The design system's chart rules hold (``docs/ui/design-spec.md`` section 7): no amber and no state
colour in a chart; text wears ``text``, ``text2`` and ``muted``, never a series colour (inside a
fill: near-black or white by its luminance); hairline gridlines in ``line``; 2 px lines with round
joins; a 2 px ``surface`` gap between touching fills; a legend for two or more series.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from string import Template
from typing import Final

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPixmap
from PySide6.QtWidgets import QWidget

# ``ui/theme.py`` imports this module for its style rules, so the theme's tokens and the shared
# palette are imported where they are used (a module-level import would be circular).


@dataclass(frozen=True, slots=True)
class Geometry:
    """Mark sizes in device-independent pixels at Medium text (the views scale by the font)."""

    line: float = 2.0
    hairline: float = 1.0
    # The surface-coloured seam between touching fills (streams, stacked areas, ribbon bands).
    seam: float = 1.5
    marker: float = 4.5
    dot: float = 4.0
    swarm_dot: float = 4.5
    min_target: float = 24.0
    end_radius: float = 4.0
    plot_lines: float = 18.0  # a time chart's plot height in text lines
    multiple_lines: float = 5.5  # one small multiple's plot height in text lines
    cover: float = 76.0
    cover_radius: float = 6.0
    lane_min: float = 30.0
    ribbon_height: float = 84.0
    ribbon_bar: float = 14.0
    left_gutter: float = 12.0
    stream_label_min: float = 0.85  # in-stream labels, as a share of the widget's font size
    stream_label_max: float = 2.1
    panel_gap: float = 12.0


GEOMETRY: Final = Geometry()

# A subgenre beside another of its family alternates between the family colour and this tint
# (a mix towards the surface), so neighbouring streams of one family stay apart.
SUBGENRE_TINT: Final = 0.34
# The wash under a lifecycle line (and a small multiple's area), as the design system's areas.
AREA_WASH: Final = 0.16
# Marks not hovered while one is: dimmed to this opacity.
DIM: Final = 0.28
# The every-genre swarm's depth ramp: a family in the strongest step, each level deeper recedes
# towards the surface (one hue, ordinal; a legend and the table name the levels).
DEPTH_TOKENS: Final = ("chart_seq_4", "chart_seq_3", "chart_seq_2", "chart_seq_1")
DEPTH_NAMES: Final = ("Family", "Subgenre", "Style within a subgenre", "Deeper")


def theme_of(widget: QWidget) -> str:
    """``midnight`` or ``light``: the token family of the widget's palette (as the charts and
    Help tell it: light text is Midnight)."""

    text = widget.palette().color(QPalette.ColorRole.WindowText)
    return "midnight" if text.lightnessF() >= 0.5 else "light"


def theme_tokens_for(theme: str) -> dict[str, str]:
    from beatneat.ui.theme import THEME_TOKENS

    return THEME_TOKENS[theme if theme in THEME_TOKENS else "midnight"]


def tokens_of(widget: QWidget) -> dict[str, str]:
    return theme_tokens_for(theme_of(widget))


class FamilyColours:
    """Each family's colour in one theme, from the whole library's family order (colour follows
    the family, never a filter), and the colour of any genre of a family."""

    def __init__(self, families: tuple[str, ...], theme: str) -> None:
        from beatneat.ui.genre_palette import family_entry, family_slots

        self.theme = theme
        self._slots = family_slots(families, neutral=("other", "none"))
        self._entry = family_entry
        self._palette = tuple(family_entry(theme, slot).fill for slot in range(10))
        self._other = family_entry(theme, -1).fill
        self._surface = QColor(theme_tokens_for(theme)["surface"])

    def pattern(self, family: str) -> str:
        """The family's own pattern (Other's ``/`` for a family without a slot)."""

        return self._entry(self.theme, self._slots.get(family, -1)).pattern

    def ink(self, family: str) -> QColor:
        """The label ink of text on the family's fill (at least 4.5:1)."""

        return QColor(self._entry(self.theme, self._slots.get(family, -1)).ink)

    def family(self, family: str) -> QColor:
        slot = self._slots.get(family)
        if slot is None or not 0 <= slot < len(self._palette):
            return QColor(self._other)
        return QColor(self._palette[slot])

    def other(self) -> QColor:
        return QColor(self._other)

    def tinted(self, family: str, tint: bool) -> QColor:
        colour = self.family(family)
        return mix(colour, self._surface, SUBGENRE_TINT) if tint else colour

    def coloured(self, family: str) -> bool:
        slot = self._slots.get(family)
        return slot is not None and slot >= 0


def fill_patterned(
    painter: QPainter,
    path: QPainterPath,
    colour: QColor,
    pattern: str,
    theme: str = "midnight",
    scale: float = 1.0,
    dpr: float = 1.0,
) -> None:
    """Fill ``path`` with ``colour``, then lay its family's pattern over it in the family's ink
    (``ui/genre_palette``: identity never rests on colour alone). A mark smaller than the
    pattern's minimum keeps its colour only."""

    from beatneat.ui.genre_palette import (
        FAMILY_PATTERNS,
        MIN_PATTERN_SIDE,
        OTHER_PATTERN,
        family_entry,
        other_colour,
        pattern_brush,
    )

    painter.fillPath(path, colour)
    bounds = path.boundingRect()
    if not pattern or min(bounds.width(), bounds.height()) < MIN_PATTERN_SIDE:
        return
    if pattern == OTHER_PATTERN:
        ink = other_colour(theme)
    elif pattern in FAMILY_PATTERNS:
        ink = family_entry(theme, FAMILY_PATTERNS.index(pattern)).ink
    else:
        return
    brush = pattern_brush(pattern, ink, scale, dpr)
    if brush is not None:
        # The texture pass needs no antialiasing (its tiles are smooth): a third of the cost.
        smooth = painter.testRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillPath(path, brush)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, smooth)


def swatch_icon(colour: QColor, pattern: str, theme: str = "midnight", size: int = 14) -> QIcon:
    """A small patterned swatch (12 x 12, radius 2: legends drawn as widgets, table chips)."""

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(1, 1, size - 2, size - 2), 2, 2)
    fill_patterned(painter, path, colour, pattern, theme)
    painter.end()
    return QIcon(pixmap)


def mix(colour: QColor, other: QColor, amount: float) -> QColor:
    """``colour`` moved ``amount`` (0..1) of the way to ``other``."""

    keep = 1.0 - amount
    return QColor.fromRgbF(
        colour.redF() * keep + other.redF() * amount,
        colour.greenF() * keep + other.greenF() * amount,
        colour.blueF() * keep + other.blueF() * amount,
        1.0,
    )


def faded(colour: QColor, alpha: float) -> QColor:
    result = QColor(colour)
    result.setAlphaF(alpha)
    return result


def _luminance(colour: QColor) -> float:
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(colour.redF())
        + 0.7152 * channel(colour.greenF())
        + 0.0722 * channel(colour.blueF())
    )


def label_ink(fill: QColor) -> QColor:
    """Text inside a fill: near-black on a light fill, white on a dark one (as ``charts.ink_on``:
    the Daylight ``text`` and ``accent_ink`` tokens)."""

    light = theme_tokens_for("light")
    return QColor(light["text"] if _luminance(fill) > 0.36 else light["accent_ink"])


def depth_colour(depth: int, tokens: Mapping[str, str]) -> QColor:
    return QColor(tokens[DEPTH_TOKENS[min(max(depth, 0), len(DEPTH_TOKENS) - 1)]])


def depth_name(depth: int) -> str:
    return DEPTH_NAMES[min(max(depth, 0), len(DEPTH_NAMES) - 1)]


_RULES: Final = Template(
    """
    QWidget#genresTimeSection, QStackedWidget#genresTimeViews, QScrollArea#genresTimeScroll,
    QWidget#genresTimeScrollBody {
        background: transparent;
    }
    QFrame#genresTimeCard, QFrame#genresTimeSelectionPanel {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QFrame#genresTimeSelectionPanel QLabel, QFrame#genresTimeSelectionPanel QWidget#genresStyleBars,
    QWidget#genresTimeCardBody QLabel, QWidget#genresSegmented {
        background: transparent;
        border: 0;
    }
    QWidget#genresTimeCardBody QLabel#genresTimeReading {
        background: $surface;
        color: $text;
        font-weight: 600;
    }
    QLabel#genresSelectionSummary {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QWidget#genresSegmented QPushButton {
        color: $text2;
        background: transparent;
        border: 1px solid $line;
        border-radius: 0;
        padding: 3px 10px;
        min-height: $pointer_min;
    }
    QWidget#genresTimeSection QWidget#genresSegmented QPushButton {
        padding: 3px 6px;
        font-size: $font_label;
        font-weight: 600;
    }
    QWidget#genresTimeSection QComboBox#genresTimeBasis,
    QWidget#genresTimeSection QSpinBox,
    QWidget#genresTimeSection QPushButton#genresYearAll {
        font-size: $font_label;
        padding-top: 2px;
        padding-bottom: 2px;
        min-height: $pointer_min;
    }
    QFrame#genresTimeSelectionPanel QPushButton {
        padding-left: 8px;
        padding-right: 8px;
        font-size: $font_label;
    }
    QWidget#genresSegmented QPushButton[position="first"] {
        border-top-left-radius: $control_radius;
        border-bottom-left-radius: $control_radius;
    }
    QWidget#genresSegmented QPushButton[position="last"] {
        border-top-right-radius: $control_radius;
        border-bottom-right-radius: $control_radius;
    }
    QWidget#genresSegmented QPushButton:hover {
        color: $text;
        border-color: $line_strong;
    }
    QWidget#genresSegmented QPushButton:checked {
        color: $text;
        background: $accent_bg;
        border-color: $accent;
        font-weight: 600;
    }
    QWidget#genresSegmented QPushButton:focus {
        border: 2px solid $focus;
    }
    QWidget#genresSegmented QPushButton:disabled {
        color: $muted;
        background: transparent;
        border: 1px dashed $line_strong;
    }
    QWidget#genresSegmented QPushButton:checked:disabled {
        color: $muted;
        background: $sunk;
        border: 1px dashed $line_strong;
        font-weight: 600;
    }
    QWidget#genresSharedChoice, QWidget#genresYearRange, QWidget#genresYearStrip {
        background: transparent;
    }
    QLabel#genresTimeChoiceNote {
        color: $text2;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#genresTimeCard QLabel, QFrame#genresTimeCard QWidget#genresChart,
    QFrame#genresTimeCard QWidget#genresLegend, QFrame#genresTimeCard QWidget#genresTopList,
    QFrame#genresTimeCard QWidget#genresTimeCardBody,
    QFrame#genresTimeCard QWidget#genresPlaysBar, QFrame#genresTimeCard QWidget#genresPlaysWhose,
    QFrame#genresTimeCard QWidget#genresPlaysControls,
    QFrame#genresTimeCard QWidget#genresPlaysLines,
    QFrame#genresTimeCard QWidget#genresPlayedChoices,
    QFrame#genresTimeCard QWidget#genresReleasePanel,
    QFrame#genresTimeCard QWidget#genresReleaseHead,
    QFrame#genresTimeCard QWidget#genresFingerprintBar,
    QFrame#genresTimeCard QWidget#genresFingerprintBoard,
    QFrame#genresTimeCard QWidget#genresFingerprintSide,
    QFrame#genresTimeCard QWidget#genresFingerprintCard,
    QFrame#genresTimeCard QWidget#genresMoodHead, QFrame#genresTimeCard QWidget#genresMoodMap,
    QFrame#genresTimeCard QWidget#genresMoodSide, QFrame#genresTimeCard QWidget#genresMoodCard,
    QFrame#genresTimeCard QWidget#genresMoodChips, QFrame#genresTimeCard QWidget#genresMoodKey,
    QFrame#genresTimeCard QWidget#genreKeyWheelDetails {
        background: transparent;
        border: 0;
    }
    QLabel#genresReleaseTitle {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#genresFingerprintHeading {
        color: $text;
        font-family: $family_text;
        font-size: $font_body;
        font-weight: 600;
    }
    QLabel#genresFingerprintHow, QLabel#genresFingerprintNote,
    QLabel#genresFingerprintExplanation {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QToolButton#genresFingerprintRemove {
        background: transparent;
        border: 1px solid transparent;
        border-radius: 4px;
        color: $muted;
        font-size: $font_heading;
        padding: 0;
    }
    QToolButton#genresFingerprintRemove:hover {
        background: $raised;
        color: $text;
    }
    QToolButton#genresFingerprintRemove:focus {
        border: 2px solid $focus;
        color: $text;
    }
    QFrame#genresMusicAnswers {
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: 6px;
    }
    QScrollArea#genresMusicAnswersScroll, QWidget#genresMusicAnswersBody {
        background: transparent;
        border: 0;
    }
    QLabel#genresMusicHeading {
        background: transparent;
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
        padding-top: 6px;
    }
    QLabel#genresMusicNote {
        background: transparent;
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#genreKeyWheelHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#genreKeyWheelSummary, QLabel#genreKeyWheelCount, QLabel#genreKeyWheelTempoCaption,
    QLabel#genreKeyWheelMatchesCaption, QLabel#genreKeyWheelNote {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#genresMoodTitle {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#genresMoodHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#genresMoodCount, QLabel#genresMoodNote, QLabel#genresMoodHint {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QFrame#genresTimeCard QLabel#genresMoodChip {
        color: $text;
        background: $raised;
        border: 1px solid $line;
        border-radius: 10px;
        padding: 2px 9px;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#genresTimeCardTitle {
        color: $text;
        font-family: $family_display;
        font-size: $font_heading;
        font-weight: 600;
    }
    QLabel#genresTimeCardNote, QLabel#genresTimeHint, QLabel#genresTimeStatus {
        color: $muted;
        font-family: $family_text;
        font-size: $font_caption;
    }
    QLabel#genresTimeControlLabel {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
    }
    QLabel#genresTimeControlLabel:disabled {
        color: $muted;
    }
    QFrame#genresTimeSelectionBar {
        background: $accent_bg;
        border: 1px solid $accent;
        border-radius: $control_radius;
    }
    QFrame#genresTimeSelectionBar QLabel {
        background: transparent;
        color: $text;
    }
    QListWidget#genresLifecyclePicker {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QTableView#genresTimeTable {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#genresTimeErrorBanner {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $panel_radius;
    }
    QFrame#genresTimeErrorBanner QLabel {
        background: transparent;
        color: $text;
    }
    """
)


def genres_time_stylesheet(tokens: Mapping[str, str]) -> str:
    """The section's frames and words for one theme's token dictionary."""

    return _RULES.substitute(tokens).strip() + "\n"


__all__ = [
    "AREA_WASH",
    "DEPTH_NAMES",
    "DEPTH_TOKENS",
    "DIM",
    "GEOMETRY",
    "SUBGENRE_TINT",
    "FamilyColours",
    "Geometry",
    "depth_colour",
    "depth_name",
    "faded",
    "fill_patterned",
    "genres_time_stylesheet",
    "label_ink",
    "mix",
    "swatch_icon",
    "theme_of",
    "theme_tokens_for",
    "tokens_of",
]
