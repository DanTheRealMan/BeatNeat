"""The genre families' colours, label inks and patterns, shared by every Genre explorer view.

The design system v7 palette has ten families plus
Other, told apart by colour **and** pattern. The order is fixed (the data layer's
``GenreFamily.order``: Rock, Metal, Pop, Electronic, Hip hop, Soul & R&B, Jazz & blues, Folk &
country, Classical, Latin & world): stacking bottom to top, legends, tables, the sankey's nodes. A
filter that hides a family never re-orders or repaints the others; styles wear their family's
colour and pattern. Rock, Pop and Electronic keep ``chart_1``, ``chart_2`` and ``chart_3``.

Validated with the data-visualisation palette checks, neighbour by neighbour: Midnight worst
colour-blind 7.4 (Classical and Latin & world: the checker and the dashes carry it) and normal 21.0;
Daylight 8.2 and 22.2. Ten colours cannot pass every pair, so every family also has its own
pattern, and every view names families in words (labels, legend, table). No amber, no state colour.

* :func:`family_entry` is the one mapping a view needs: a slot's fill, its label ink (text on the
  fill; at least 4.5:1) and its pattern. Text **beside** a mark stays in the text tokens.
* Patterns are drawn over the fill in the label ink (dark at 42 %, white at 50 %), from tiles
  scaled with the chart and the device pixel ratio (:func:`pattern_brush`); Rock is plain. Other is
  a pale fill (``muted`` at 28 % over ``surface``) with ``/`` diagonals in ``muted``.
* Patterns go on area marks at least 10 px each way, grid bubbles of radius 7 px or more, legend
  swatches (12 x 12, radius 2) and table chips; never on lines, dots under 8 px or text.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QTransform

from beatneat.ui.theme import THEME_TOKENS

# The coloured families; any family past the tenth (and Other, No genre) wears Other's look.
FAMILY_SLOTS: Final = 10
OTHER_SLOT: Final = -1
# The data layer's family ids, in slot order (``GenreFamily.order``).
FAMILY_KEYS: Final = (
    "rock",
    "metal",
    "pop",
    "electronic",
    "hiphop",
    "soul",
    "jazz",
    "folk",
    "classical",
    "world",
)
FAMILY_NAMES: Final = (
    "Rock",
    "Metal",
    "Pop",
    "Electronic",
    "Hip hop",
    "Soul & R&B",
    "Jazz & blues",
    "Folk & country",
    "Classical",
    "Latin & world",
)
# The design system v7 tokens (``genre-*``), by theme, in slot order.
GENRE_TOKENS: Final = (
    "genre_rock",
    "genre_metal",
    "genre_pop",
    "genre_electronic",
    "genre_hiphop",
    "genre_soul",
    "genre_jazz",
    "genre_folk",
    "genre_classical",
    "genre_latin",
)
_FILLS: Final[dict[str, tuple[str, ...]]] = {
    "midnight": (
        "#6F7FF0",
        "#8B8328",
        "#D8609C",
        "#7FA02E",
        "#4C8BC5",
        "#C05B6B",
        "#1CA3B9",
        "#935EBE",
        "#048E81",
        "#B263B7",
    ),
    "light": (
        "#4555D8",
        "#847A1B",
        "#C83E86",
        "#6A8F1A",
        "#26679E",
        "#BC516E",
        "#1790A3",
        "#7D43A8",
        "#35A395",
        "#B156B7",
    ),
}
_DARK: Final = "#0A0C11"
_WHITE: Final = "#FFFFFF"
_INKS: Final[dict[str, tuple[str, ...]]] = {
    "midnight": (_DARK, _DARK, _DARK, _DARK, _DARK, _DARK, _DARK, _WHITE, _DARK, _DARK),
    "light": (_WHITE, _DARK, _WHITE, _DARK, _WHITE, _WHITE, _DARK, _WHITE, _DARK, _DARK),
}
_OTHER_INK: Final[dict[str, str]] = {"midnight": _DARK, "light": _WHITE}
FAMILY_PATTERNS: Final = (
    "plain",
    "cross_hatch",
    "dots",
    "horizontal",
    "vertical",
    "back_diagonal",
    "zigzag",
    "grid",
    "checker",
    "dashes",
)
OTHER_PATTERN: Final = "other_diagonal"
PATTERN_NAMES: Final = (*FAMILY_PATTERNS, OTHER_PATTERN)
# A pattern's ink opacity: dark ink and white ink.
DARK_INK_ALPHA: Final = 0.42
WHITE_INK_ALPHA: Final = 0.50
OTHER_FILL_ALPHA: Final = 0.28
# Below these a mark keeps its colour only (its pattern shows in the hover card and legend).
MIN_PATTERN_SIDE: Final = 10.0
MIN_PATTERN_RADIUS: Final = 7.0
# Each pattern's tile (width, height) at 100 % and Medium text.
_TILES: Final[dict[str, tuple[float, float]]] = {
    "cross_hatch": (8, 8),
    "dots": (6, 6),
    "horizontal": (6, 6),
    "vertical": (6, 6),
    "back_diagonal": (8, 8),
    "zigzag": (8, 6),
    "grid": (7, 7),
    "checker": (6, 6),
    "dashes": (8, 6),
    "other_diagonal": (6, 6),
}


@dataclass(frozen=True, slots=True)
class FamilyLook:
    """One slot's look in one theme: its fill, its label ink and its pattern."""

    fill: str
    ink: str
    pattern: str


def _theme(theme: str) -> str:
    return theme if theme in THEME_TOKENS else "midnight"


def family_palette(theme: str) -> tuple[str, ...]:
    """The ten family fills of one theme (``midnight`` or ``light``), in slot order."""

    return _FILLS[_theme(theme)]


def other_colour(theme: str) -> str:
    """Other's colour (``muted``): its pattern's ink, and its fill's base."""

    return THEME_TOKENS[_theme(theme)]["muted"]


def other_fill(theme: str) -> str:
    """Other's pale fill: ``muted`` at 28 % over ``surface``."""

    tokens = THEME_TOKENS[_theme(theme)]
    muted, surface = QColor(tokens["muted"]), QColor(tokens["surface"])
    mixed = QColor.fromRgbF(
        surface.redF() + (muted.redF() - surface.redF()) * OTHER_FILL_ALPHA,
        surface.greenF() + (muted.greenF() - surface.greenF()) * OTHER_FILL_ALPHA,
        surface.blueF() + (muted.blueF() - surface.blueF()) * OTHER_FILL_ALPHA,
    )
    return mixed.name().upper()


def family_colour(theme: str, slot: int) -> str:
    """The fill of one slot (0-9); any other slot is Other's ``muted``."""

    palette = family_palette(theme)
    return palette[slot] if 0 <= slot < len(palette) else other_colour(theme)


def family_pattern(slot: int) -> str:
    """The pattern of one slot (0-9); any other slot (Other) is the ``/`` diagonal."""

    return FAMILY_PATTERNS[slot] if 0 <= slot < len(FAMILY_PATTERNS) else OTHER_PATTERN


def family_entry(theme: str, slot: int) -> FamilyLook:
    """A slot's fill, label ink and pattern in one theme (Other's for any other slot)."""

    name = _theme(theme)
    if 0 <= slot < FAMILY_SLOTS:
        return FamilyLook(_FILLS[name][slot], _INKS[name][slot], FAMILY_PATTERNS[slot])
    return FamilyLook(other_fill(name), _OTHER_INK[name], OTHER_PATTERN)


def genre_tokens(theme: str) -> dict[str, str]:
    """The design system v7 ``genre-*`` tokens of one theme (``genre_other`` = ``muted``)."""

    found = dict(zip(GENRE_TOKENS, family_palette(theme), strict=True))
    found["genre_other"] = other_colour(theme)
    return found


def family_slots(families: Iterable[str], neutral: Iterable[str] = ()) -> dict[str, int]:
    """Each family's slot, in the order given: the first ten 0-9, the rest ``OTHER_SLOT``.

    Pass the families in the data layer's fixed display order (``GenreFamily.order``), never a
    filtered view's order, so a family keeps its colour while the user filters. ``neutral``
    families ("Other", "No genre") always take ``OTHER_SLOT``.
    """

    grey = set(neutral)
    slots: dict[str, int] = {}
    index = 0
    for family in families:
        if family in slots:
            continue
        if family in grey:
            slots[family] = OTHER_SLOT
            continue
        slots[family] = index if index < FAMILY_SLOTS else OTHER_SLOT
        index += 1
    return slots


def family_colours(theme: str, slots: Mapping[str, int]) -> dict[str, str]:
    """Each family's fill in one theme, from :func:`family_slots`."""

    return {family: family_colour(theme, slot) for family, slot in slots.items()}


def family_patterns(slots: Mapping[str, int]) -> dict[str, str]:
    """Each family's pattern, from :func:`family_slots`."""

    return {family: family_pattern(slot) for family, slot in slots.items()}


def pattern_ink(ink: str | QColor, pattern: str = "") -> QColor:
    """A pattern's stroke colour from the label ink: dark at 42 %, white at 50 % (Other's ``/``
    is its ``muted`` at full opacity)."""

    colour = QColor(ink)
    if pattern == OTHER_PATTERN:
        return colour
    colour.setAlphaF(WHITE_INK_ALPHA if colour.lightnessF() > 0.5 else DARK_INK_ALPHA)
    return colour


@lru_cache(maxsize=512)
def _tile(pattern: str, rgba: int, scale: float, dpr: float) -> QImage:
    width, height = _TILES[pattern]
    factor = scale * dpr
    image = QImage(
        max(1, round(width * factor)),
        max(1, round(height * factor)),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(image.width() / width, image.height() / height)
    ink = QColor.fromRgba(rgba)

    def pen(stroke: float, cap: Qt.PenCapStyle = Qt.PenCapStyle.SquareCap) -> QPen:
        line = QPen(ink, stroke, Qt.PenStyle.SolidLine, cap)
        line.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return line

    w, h = float(width), float(height)
    if pattern == "cross_hatch":
        painter.setPen(pen(1.25))
        for dx in (-w, 0.0, w):
            painter.drawLine(QPointF(dx, h), QPointF(dx + w, 0))
            painter.drawLine(QPointF(dx, 0), QPointF(dx + w, h))
    elif pattern == "dots":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(QPointF(1.5, 1.5), 1.3, 1.3)
        painter.drawEllipse(QPointF(4.5, 4.5), 1.3, 1.3)
    elif pattern == "horizontal":
        painter.setPen(pen(1.5, Qt.PenCapStyle.FlatCap))
        painter.drawLine(QPointF(0, 3), QPointF(w, 3))
    elif pattern == "vertical":
        painter.setPen(pen(1.5, Qt.PenCapStyle.FlatCap))
        painter.drawLine(QPointF(3, 0), QPointF(3, h))
    elif pattern == "back_diagonal":
        painter.setPen(pen(1.5))
        for dx in (-w, 0.0, w):
            painter.drawLine(QPointF(dx, 0), QPointF(dx + w, h))
    elif pattern == "zigzag":
        painter.setPen(pen(1.25, Qt.PenCapStyle.RoundCap))
        painter.drawPolyline([QPointF(0, 4), QPointF(4, 1.5), QPointF(8, 4)])
    elif pattern == "grid":
        painter.setPen(pen(1.25, Qt.PenCapStyle.FlatCap))
        painter.drawLine(QPointF(0, 3.5), QPointF(w, 3.5))
        painter.drawLine(QPointF(3.5, 0), QPointF(3.5, h))
    elif pattern == "checker":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawRect(QRectF(0, 0, 3, 3))
        painter.drawRect(QRectF(3, 3, 3, 3))
    elif pattern == "dashes":
        painter.setPen(pen(1.5, Qt.PenCapStyle.FlatCap))
        painter.drawLine(QPointF(0.5, 1.5), QPointF(4.5, 1.5))
        painter.drawLine(QPointF(4.5, 4.5), QPointF(8.5, 4.5))
        painter.drawLine(QPointF(-3.5, 4.5), QPointF(0.5, 4.5))
    else:  # other_diagonal
        painter.setPen(pen(2.0))
        for dx in (-w, 0.0, w):
            painter.drawLine(QPointF(dx, h), QPointF(dx + w, 0))
    painter.end()
    return image


def pattern_brush(
    pattern: str, ink: str | QColor, scale: float = 1.0, dpr: float = 1.0
) -> QBrush | None:
    """A texture brush of ``pattern`` in ``ink`` (the label ink; :func:`pattern_ink` applies its
    opacity), scaled with the chart and the screen; None for Rock's plain fill."""

    if pattern not in _TILES:
        return None
    colour = pattern_ink(ink, pattern)
    image = _tile(pattern, colour.rgba(), round(scale, 2), round(dpr, 2))
    brush = QBrush(image)
    if dpr != 1.0:
        brush.setTransform(QTransform.fromScale(1 / dpr, 1 / dpr))
    return brush


__all__ = [
    "DARK_INK_ALPHA",
    "FAMILY_KEYS",
    "FAMILY_NAMES",
    "FAMILY_PATTERNS",
    "FAMILY_SLOTS",
    "GENRE_TOKENS",
    "MIN_PATTERN_RADIUS",
    "MIN_PATTERN_SIDE",
    "OTHER_FILL_ALPHA",
    "OTHER_PATTERN",
    "OTHER_SLOT",
    "PATTERN_NAMES",
    "WHITE_INK_ALPHA",
    "FamilyLook",
    "family_colour",
    "family_colours",
    "family_entry",
    "family_palette",
    "family_pattern",
    "family_patterns",
    "family_slots",
    "genre_tokens",
    "other_colour",
    "other_fill",
    "pattern_brush",
    "pattern_ink",
]
