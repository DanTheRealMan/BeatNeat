"""Every visual choice of the relationship views, in one place.

The four views (decade sankey, genre wheel, genre network, taxonomy tree) paint themselves from
this module only: mark sizes, line widths, opacities, the fade of unrelated marks, label pills
and which theme token colours what. A design pick from the owner changes this module, not the
views. Colours come from the design system's tokens (``ui/theme.THEME_TOKENS``) and the shared
family palette (``ui/genre_palette``): text in the text tokens, recessive lines in ``line``,
focus in ``focus``, never amber and never a state colour.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from beatneat.ui.genre_palette import (
    MIN_PATTERN_SIDE,
    family_colour,
    family_entry,
    other_colour,
    pattern_brush,
)
from beatneat.ui.theme import THEME_TOKENS

# A pattern needs room to read; smaller marks are filled with the colour only. The patterns
# themselves are the shared module's (``ui/genre_palette``: one per family, Other's hatch).
MIN_PATTERN_PX: Final = MIN_PATTERN_SIDE
# Circles (network nodes, tree leaves) take a pattern from a radius of 8 px (v7).
MIN_PATTERN_RADIUS: Final = 8.0


@dataclass(frozen=True, slots=True)
class RelationStyle:
    # Fade: how visible the marks unrelated to the hovered mark stay (focus and context), and
    # (design system v7) the unselected marks while something is selected and nothing hovered.
    fade_opacity: float = 0.2
    selection_dim: float = 0.45
    fade_text_opacity: float = 0.4
    # Decade sankey.
    sankey_node_width: float = 10.0
    sankey_node_gap: float = 8.0
    sankey_ribbon_opacity: float = 0.34
    sankey_ribbon_stay_opacity: float = 0.26
    sankey_ribbon_hover_opacity: float = 0.78
    sankey_node_radius: float = 2.0
    # Genre wheel.
    wheel_ring_thickness: float = 12.0
    wheel_ring_gap: float = 6.0
    wheel_dot_min: float = 2.0
    wheel_dot_max: float = 5.5
    wheel_link_width_min: float = 0.6
    wheel_link_width_max: float = 2.4
    wheel_link_opacity: float = 0.30
    wheel_link_hover_opacity: float = 0.9
    wheel_label_room_share: float = 0.30
    # Genre network.
    network_node_min_px: float = 4.0
    network_node_max_px: float = 18.0
    network_edge_width_min: float = 0.5
    network_edge_width_max: float = 3.0
    network_edge_opacity: float = 0.28
    network_edge_hover_opacity: float = 0.75
    network_halo_px: float = 2.0
    # Taxonomy tree.
    tree_row_height_lines: float = 1.45
    tree_dot_min: float = 3.0
    tree_dot_max: float = 9.0
    tree_link_width: float = 1.0
    tree_link_opacity: float = 0.55
    # Shared.
    focus_width: float = 2.0
    selection_width: float = 2.0
    pill_opacity: float = 0.86
    caption_scale: float = 0.88
    title_scale: float = 1.08


STYLE: Final = RelationStyle()


def tokens(theme: str) -> dict[str, str]:
    return THEME_TOKENS[theme if theme in THEME_TOKENS else "midnight"]


def colour(theme: str, token: str, alpha: float = 1.0) -> QColor:
    value = QColor(tokens(theme)[token])
    value.setAlphaF(max(0.0, min(1.0, alpha)))
    return value


def family_qcolour(theme: str, slot: int, alpha: float = 1.0) -> QColor:
    value = QColor(family_colour(theme, slot))
    value.setAlphaF(max(0.0, min(1.0, alpha)))
    return value


def other_qcolour(theme: str, alpha: float = 1.0) -> QColor:
    value = QColor(other_colour(theme))
    value.setAlphaF(max(0.0, min(1.0, alpha)))
    return value


def family_fill(
    painter: QPainter,
    shape: QPainterPath | QRectF,
    theme: str,
    slot: int,
    *,
    alpha: float = 1.0,
    radius: float = 0.0,
    pattern: bool = True,
    min_px: float = MIN_PATTERN_PX,
    scale: float = 1.0,
) -> None:
    """Fill ``shape`` with a family's fill and, when it is large enough, its pattern (design
    system v7, ``ui/genre_palette``): the pattern tile in the family's label ink, scaled with the
    chart and drawn at the screen's pixel ratio. Rock is plain; Other is a pale fill with ``/``
    diagonals. No family depends on colour alone."""

    look = family_entry(theme, slot)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    path = shape if isinstance(shape, QPainterPath) else QPainterPath()
    if isinstance(shape, QRectF):
        if radius:
            path.addRoundedRect(shape, radius, radius)
        else:
            path.addRect(shape)
    painter.setOpacity(painter.opacity() * alpha)
    painter.setBrush(QColor(look.fill))
    painter.drawPath(path)
    bounds = path.boundingRect()
    if pattern and min(bounds.width(), bounds.height()) >= min_px:
        device = painter.device()
        ratio = device.devicePixelRatioF() if device is not None else 1.0
        brush = pattern_brush(look.pattern, look.ink, scale, ratio)
        if brush is not None:
            painter.setBrushOrigin(QPointF(0, 0))
            painter.setBrush(brush)
            painter.drawPath(path)
    painter.restore()


def paint_selection(painter: QPainter, shape: QPainterPath | QRectF, theme: str) -> None:
    """The selection look of genre views (design system v7): a 2 px ``text`` outline with a
    2 px ``surface`` gap inside it, never a hatch (a hatch means a family)."""

    path = shape if isinstance(shape, QPainterPath) else QPainterPath()
    if isinstance(shape, QRectF):
        path.addRoundedRect(shape.adjusted(-2, -2, 2, 2), 3, 3)
    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(colour(theme, "surface"), 6.0))
    painter.drawPath(path)
    painter.setPen(QPen(colour(theme, "text"), STYLE.selection_width))
    painter.drawPath(path)
    painter.restore()


def caption_font(base: QFont, scale: float = STYLE.caption_scale) -> QFont:
    font = QFont(base)
    size = font.pointSizeF()
    if size > 0:
        font.setPointSizeF(max(6.0, size * scale))
    return font


def strong_font(base: QFont, scale: float = 1.0) -> QFont:
    font = QFont(base)
    size = font.pointSizeF()
    if size > 0 and scale != 1.0:
        font.setPointSizeF(size * scale)
    font.setWeight(QFont.Weight.DemiBold)
    return font


__all__ = [
    "MIN_PATTERN_PX",
    "MIN_PATTERN_RADIUS",
    "STYLE",
    "RelationStyle",
    "caption_font",
    "colour",
    "family_fill",
    "family_qcolour",
    "other_qcolour",
    "paint_selection",
    "strong_font",
    "tokens",
]
