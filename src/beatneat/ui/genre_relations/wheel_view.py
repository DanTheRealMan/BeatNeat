"""The genre wheel: families round the rim, subgenres as spokes, links bundled across the middle.

Each family is a coloured arc of the outer ring, its name curved along it. Each of its subgenres
is a spoke pointing inwards: a label that turns with the spoke (never upside down) and a dot sized
by the subgenre's tracks. The thin lines across the circle join subgenres that share tracks (or
artists, or an influence: whatever the data layer's links mean), bundled through their families so
links between the same two families travel together. Hover a spoke: its links and partners stay,
everything else fades. Click a spoke or a family arc to select its tracks.

Spokes never overlap: the view asks the layout for no more spokes than fit one label line each at
the spokes' radius, and folds each family's smallest subgenres into "+N more".
"""

from __future__ import annotations

import html
import math
from collections import defaultdict
from collections.abc import Callable, Hashable
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.genre_relations.base import (
    LayoutKey,
    LayoutWork,
    RelationView,
    faded_colour,
    mark_from_path,
)
from beatneat.ui.genre_relations.models import (
    GenreGraph,
    RelationSelection,
    Subgenre,
    counted,
    default_kinds,
)
from beatneat.ui.genre_relations.style import (
    STYLE,
    caption_font,
    colour,
    family_fill,
    family_qcolour,
    paint_selection,
    strong_font,
)
from beatneat.ui.genre_relations.wheel_layout import (
    BundledLink,
    FamilyArc,
    Spoke,
    WheelPlan,
    capacity_for,
    plan_wheel,
    point_at,
    spoke_key,
)

VIEW: Final = "wheel"
_CAPACITY_STEP: Final = 4

type LinkSpec = tuple[tuple[tuple[float, ...], ...], int, int, float]


def render_links(width: int, height: int, ratio: float, specs: list[LinkSpec]) -> QImage:
    """The wheel's links as one image (any thread: painting a QImage is thread-safe).

    Each spec is the link's Bezier points in pixels (the start, then three points per segment),
    its two colours as ARGB and its pen width."""

    image = QImage(
        max(1, round(width * ratio)),
        max(1, round(height * ratio)),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for points, start_colour, end_colour, pen_width in specs:
        first = points[0]
        path = QPainterPath(QPointF(first[0], first[1]))
        for segment in points[1:]:
            path.cubicTo(
                QPointF(segment[0], segment[1]),
                QPointF(segment[2], segment[3]),
                QPointF(segment[4], segment[5]),
            )
        last = points[-1]
        gradient = QLinearGradient(QPointF(first[0], first[1]), QPointF(last[4], last[5]))
        gradient.setColorAt(0.0, QColor.fromRgba(start_colour))
        gradient.setColorAt(1.0, QColor.fromRgba(end_colour))
        pen = QPen(QBrush(gradient), pen_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPath(path)
    painter.end()
    return image


def family_key(name: str) -> str:
    return f"family|{name}"


def annular_sector(
    centre: QPointF, inner: float, outer: float, start: float, end: float
) -> QPainterPath:
    """The ring from ``inner`` to ``outer`` between ``start`` and ``end`` (clockwise from 12)."""

    path = QPainterPath()
    outer_rect = QRectF(centre.x() - outer, centre.y() - outer, 2 * outer, 2 * outer)
    inner_rect = QRectF(centre.x() - inner, centre.y() - inner, 2 * inner, 2 * inner)
    # Qt's arcs run counter-clockwise from three o'clock in degrees.
    qt_start = 90 - math.degrees(start)
    sweep = -math.degrees(end - start)
    first = point_at(start, outer)
    path.moveTo(centre.x() + first[0], centre.y() + first[1])
    path.arcTo(outer_rect, qt_start, sweep)
    last = point_at(end, inner)
    path.lineTo(centre.x() + last[0], centre.y() + last[1])
    path.arcTo(inner_rect, qt_start + sweep, -sweep)
    path.closeSubpath()
    return path


def spoke_name(spoke: Spoke) -> str:
    """Only a generated grouping has a localized label."""
    return words.GRELATIONS_MORE(n=len(spoke.members)) if spoke.more else spoke.label


class GenreWheelView(RelationView):
    """See the module. ``set_data`` takes the ``GenreGraph``."""

    VIEW = VIEW
    TITLE = words.GRELATIONS_TITLE_WHEEL
    EMPTY_TEXT = words.GRELATIONS_EMPTY_GENRES

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._graph: GenreGraph | None = None
        self._subgenres: dict[str, Subgenre] = {}
        self._kinds: frozenset[str] | None = None
        self._capacity = 0
        self._centre = QPointF()
        self._r_node = 0.0
        self._r_ring_in = 0.0
        self._r_ring_out = 0.0
        self._label_room = 0.0
        self._link_paths: list[tuple[BundledLink, QPainterPath]] = []
        self._links_of: dict[str, set[str]] = {}
        self._partners: dict[str, set[str]] = {}
        self._spokes: dict[str, Spoke] = {}
        self._arcs: dict[str, FamilyArc] = {}
        self._max_tracks = 1

    # ---- data -----------------------------------------------------------------------------------
    def set_data(self, graph: GenreGraph | None) -> None:
        if graph is not None and graph is self._graph and self._plan is not None:
            return
        self._reset_figure()
        self._graph = graph
        self._subgenres = {spoke_key(s.name): s for s in graph.subgenres} if graph else {}
        self._capacity = self._wanted_capacity()
        self._request_layout()

    def graph(self) -> GenreGraph | None:
        return self._graph

    def wheel_plan(self) -> WheelPlan | None:
        return self._plan if isinstance(self._plan, WheelPlan) else None

    def _radii(self) -> tuple[float, float, float, float, float]:
        """Family-label band, ring outer and inner radius, label room and spoke radius (px)."""

        metrics = QFontMetricsF(caption_font(self.font()))
        side = float(min(self.width(), self.height()))
        band = metrics.height() * 1.5
        outer = max(40.0, side / 2 - 6 - band)
        inner = outer - STYLE.wheel_ring_thickness
        longest = 0.0
        if self._graph is not None:
            names = [s.name for s in self._graph.subgenres[:400]]
            longest = max((metrics.horizontalAdvance(name) for name in names), default=0.0)
        room = min(longest + 14, side / 2 * STYLE.wheel_label_room_share)
        node = max(20.0, inner - STYLE.wheel_ring_gap - room)
        return band, outer, inner, room, node

    def _wanted_capacity(self) -> int:
        graph = self._graph
        if graph is None:
            return 0
        _band, _outer, _inner, _room, node = self._radii()
        metrics = QFontMetricsF(caption_font(self.font()))
        capacity = capacity_for(node, metrics.height(), len(graph.families))
        return max(len(graph.families), capacity - capacity % _CAPACITY_STEP)

    def _layout_job(self) -> tuple[LayoutKey, LayoutWork] | None:
        graph = self._graph
        if graph is None or not graph.subgenres:
            return None
        capacity = self._capacity or self._wanted_capacity()
        kinds = self._kinds if self._kinds is not None else default_kinds(graph)
        key: LayoutKey = (
            VIEW,
            graph.version,
            capacity,
            kinds,
            len(graph.subgenres),
            len(graph.links),
        )
        return key, lambda: plan_wheel(graph, capacity, kinds=kinds)

    def set_link_kinds(self, kinds: frozenset[str] | None) -> None:
        """Which links the wheel draws: shared tracks, related genres (None: the default)."""

        self._kinds = kinds
        self._request_layout()

    def link_kinds(self) -> frozenset[str] | None:
        return self._kinds

    def _size_changed(self) -> None:
        wanted = self._wanted_capacity()
        if self._graph is not None and wanted != self._capacity:
            self._capacity = wanted
            self._request_layout()
        super()._size_changed()

    def _on_plan(self, plan: object) -> None:
        if not isinstance(plan, WheelPlan):
            return
        self._spokes = {spoke.key: spoke for spoke in plan.spokes}
        self._arcs = {family_key(arc.family): arc for arc in plan.families}
        links_of: dict[str, set[str]] = defaultdict(set)
        partners: dict[str, set[str]] = defaultdict(set)
        for link in plan.links:
            links_of[link.source].add(link.key)
            links_of[link.target].add(link.key)
            partners[link.source].add(link.target)
            partners[link.target].add(link.source)
        self._links_of = dict(links_of)
        self._partners = dict(partners)
        self._max_tracks = max((spoke.tracks for spoke in plan.spokes), default=1) or 1

    def _build(self) -> None:
        plan = self.wheel_plan()
        if plan is None:
            return
        _band, outer, inner, room, node = self._radii()
        self._centre = QPointF(self.width() / 2, self.height() / 2)
        self._r_node, self._r_ring_in, self._r_ring_out, self._label_room = node, inner, outer, room
        centre = self._centre
        self._link_paths = []
        for link in plan.links:
            path = QPainterPath()
            first = link.segments[0]
            path.moveTo(centre.x() + first[0] * node, centre.y() + first[1] * node)
            for segment in link.segments:
                path.cubicTo(
                    QPointF(centre.x() + segment[2] * node, centre.y() + segment[3] * node),
                    QPointF(centre.x() + segment[4] * node, centre.y() + segment[5] * node),
                    QPointF(centre.x() + segment[6] * node, centre.y() + segment[7] * node),
                )
            self._link_paths.append((link, path))
        half = plan.slot_angle / 2
        for arc in plan.families:
            key = family_key(arc.family)
            band = QFontMetricsF(caption_font(self.font())).height() * 1.4
            self._add_mark(
                mark_from_path(key, annular_sector(centre, inner, outer + band, arc.start, arc.end))
            )
            for spoke_id in arc.spokes:
                spoke = self._spokes[spoke_id]
                sector = annular_sector(
                    centre, node - 8, inner - 1, spoke.angle - half, spoke.angle + half
                )
                self._add_mark(mark_from_path(spoke.key, sector))

    # ---- emphasis, selection and words -----------------------------------------------------------
    def _related(self, key: str) -> set[str]:
        if key in self._spokes:
            spoke = self._spokes[key]
            return {key, family_key(spoke.family), *self._partners.get(key, ())}
        arc = self._arcs.get(key)
        if arc is None:
            return {key}
        related = {key, *arc.spokes}
        for spoke_id in arc.spokes:
            related.update(self._partners.get(spoke_id, ()))
        return related

    def _focal_spokes(self) -> set[str]:
        focal = self.focal_key()
        if focal is None:
            return set()
        if focal in self._spokes:
            return {focal}
        arc = self._arcs.get(focal)
        return set(arc.spokes) if arc is not None else set()

    def _selection_for(self, key: str) -> RelationSelection | None:
        # An individual table row stays selectable even when its spoke is folded into More.
        subgenre = self._subgenres.get(key)
        if subgenre is not None:
            if subgenre.query is None:
                return None
            return RelationSelection(
                VIEW, key, "subgenre", subgenre.name, subgenre.tracks, subgenre.query
            )
        if self.wheel_plan() is None:
            return None
        spoke = self._spokes.get(key)
        if spoke is not None:
            if spoke.query is None:
                return None
            if spoke.more:
                return RelationSelection(
                    VIEW,
                    key,
                    "more",
                    f"{spoke.family}: {len(spoke.members):,} smaller subgenres",
                    spoke.tracks,
                    spoke.query,
                    approximate=True,
                    display_label=words.GRELATIONS_SMALLER(
                        family=spoke.family, n=len(spoke.members)
                    ),
                )
            return RelationSelection(VIEW, key, "subgenre", spoke.label, spoke.tracks, spoke.query)
        arc = self._arcs.get(key)
        if arc is not None:
            return RelationSelection(VIEW, key, "family", arc.family, arc.tracks, arc.query)
        return None

    def _tooltip_for(self, key: str) -> str:
        spoke = self._spokes.get(key)
        if spoke is not None:
            lines = [
                f"<b>{html.escape(spoke_name(spoke))}</b> · {html.escape(spoke.family)}",
                counted(spoke.tracks, "tracks"),
            ]
            if spoke.more:
                lines.append(
                    html.escape(", ".join(spoke.members[:8]))
                    + (" …" if len(spoke.members) > 8 else "")
                )
            if spoke.top_artists:
                lines.append(
                    words.GRELATIONS_TOP_ARTISTS(
                        names=html.escape(", ".join(spoke.top_artists[:4]))
                    )
                )
            partners = self._partners.get(key, set())
            if partners:
                names = sorted(
                    (spoke_name(self._spokes[p]) for p in partners if p in self._spokes),
                    key=str.casefold,
                )
                lines.append(
                    words.GRELATIONS_LINKED(n=len(names), names=html.escape(", ".join(names[:5])))
                    + (" …" if len(names) > 5 else "")
                )
            return "<br>".join(lines)
        arc = self._arcs.get(key)
        if arc is not None:
            return (
                f"<b>{html.escape(arc.family)}</b><br>{counted(arc.tracks, 'tracks')} · "
                f"{counted(arc.subgenres, 'subgenres')}"
            )
        return ""

    def describe(self) -> str:
        plan = self.wheel_plan()
        if plan is None:
            return ""
        text = words.GRELATIONS_WHEEL_SPOKEN(
            number=len(plan.families), count=len(plan.spokes), total=len(plan.links)
        )
        if plan.folded_subgenres:
            text += " " + words.GRELATIONS_WHEEL_FOLDED(n=plan.folded_subgenres)
        return text

    def note(self) -> str:
        plan = self.wheel_plan()
        if plan is None:
            return ""
        parts = []
        if plan.folded_subgenres:
            parts.append(words.GRELATIONS_WHEEL_GROUPED(n=plan.folded_subgenres))
        if plan.hidden_links:
            parts.append(words.GRELATIONS_WHEEL_HIDDEN(n=plan.hidden_links))
        if not parts:
            return ""
        text = "; ".join(parts) + ". " + words.GRELATIONS_WHEEL_ALL()
        return text[0].upper() + text[1:]

    def table(self) -> tuple[list[str], list[list[object]], list[str]]:
        graph = self._graph
        if graph is None:
            return [], [], []
        links: dict[str, int] = defaultdict(int)
        for link in graph.links:
            links[link.source] += 1
            links[link.target] += 1
        rank = {family: index for index, family in enumerate(graph.family_names())}
        headers = ["Subgenre", "Family", "Tracks", "Linked subgenres", "Top artists"]
        rows: list[list[object]] = []
        keys: list[str] = []
        for subgenre in sorted(
            graph.subgenres, key=lambda s: (rank.get(s.family, 99), -s.tracks, s.name.casefold())
        ):
            rows.append(
                [
                    subgenre.name,
                    subgenre.family,
                    subgenre.tracks,
                    links[subgenre.name],
                    ", ".join(subgenre.top_artists[:3]),
                ]
            )
            keys.append(spoke_key(subgenre.name))
        return headers, rows, keys

    def spoke_label_rects(self) -> dict[str, QPainterPath]:
        """Each spoke label's outline in widget coordinates (for the overlap tests)."""

        plan = self.wheel_plan()
        if plan is None:
            return {}
        metrics = QFontMetricsF(caption_font(self.font()))
        rects: dict[str, QPainterPath] = {}
        for spoke in plan.spokes:
            width = min(metrics.horizontalAdvance(spoke_name(spoke)), self._label_room - 10)
            height = metrics.ascent() + metrics.descent()
            path = QPainterPath()
            start = self._r_node + 8
            corners = [
                (start, -height / 2),
                (start + width, -height / 2),
                (start + width, height / 2),
                (start, height / 2),
            ]
            phi = spoke.angle - math.pi / 2
            cos_phi, sin_phi = math.cos(phi), math.sin(phi)
            points = [
                QPointF(
                    self._centre.x() + x * cos_phi - y * sin_phi,
                    self._centre.y() + x * sin_phi + y * cos_phi,
                )
                for x, y in corners
            ]
            path.moveTo(points[0])
            for point in points[1:]:
                path.lineTo(point)
            path.closeSubpath()
            rects[spoke.key] = path
        return rects

    # ---- painting -------------------------------------------------------------------------------
    def _paint(self, painter: QPainter, theme: str) -> None:
        plan = self.wheel_plan()
        if plan is None:
            return
        emphasis = self.emphasis()
        focal_spokes = self._focal_spokes()
        focal_links: set[str] = set()
        for spoke_id in focal_spokes:
            focal_links.update(self._links_of.get(spoke_id, ()))
        self._paint_links(painter, theme, plan, focal_links, bool(focal_spokes))
        self._paint_ring(painter, theme, plan, emphasis)
        self._paint_spokes(painter, theme, plan, emphasis, focal_spokes)

    def _link_style(self, link: BundledLink, top: float) -> tuple[float, float]:
        share = math.sqrt(link.weight / top)
        alpha = STYLE.wheel_link_opacity * (0.45 + 0.55 * share)
        width = (
            STYLE.wheel_link_width_min
            + (STYLE.wheel_link_width_max - STYLE.wheel_link_width_min) * share
        )
        return alpha, width

    def _layer_job(self) -> tuple[Hashable, Callable[[], QImage]] | None:
        plan = self.wheel_plan()
        if plan is None or not self._link_paths:
            return None
        theme = self.theme()
        top = plan.max_weight or 1.0
        centre, node = self._centre, self._r_node
        cx, cy = centre.x(), centre.y()
        specs: list[LinkSpec] = []
        for link, _path in self._link_paths:
            alpha, width = self._link_style(link, top)
            source, target = self._spokes[link.source], self._spokes[link.target]
            first = link.segments[0]
            points: list[tuple[float, ...]] = [(cx + first[0] * node, cy + first[1] * node)]
            for segment in link.segments:
                points.append(
                    (
                        cx + segment[2] * node,
                        cy + segment[3] * node,
                        cx + segment[4] * node,
                        cy + segment[5] * node,
                        cx + segment[6] * node,
                        cy + segment[7] * node,
                    )
                )
            specs.append(
                (
                    tuple(points),
                    family_qcolour(theme, source.slot, alpha).rgba(),
                    family_qcolour(theme, target.slot, alpha).rgba(),
                    width,
                )
            )
        size = (self.width(), self.height())
        ratio = self.devicePixelRatioF()
        key: Hashable = (self._wanted, size, ratio, theme, cx, cy, node)
        return key, lambda: render_links(size[0], size[1], ratio, specs)

    def _paint_links(
        self,
        painter: QPainter,
        theme: str,
        plan: WheelPlan,
        focal_links: set[str],
        focused: bool,
    ) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        top = plan.max_weight or 1.0
        span = STYLE.wheel_link_width_max - STYLE.wheel_link_width_min
        layer = self.layer_image()
        if layer is not None:
            # Every link, painted off the GUI thread; faded while a spoke is in focus.
            painter.save()
            painter.setOpacity(self.fade() * 0.6 if focused else 1.0)
            painter.drawImage(QPointF(0, 0), layer)
            painter.restore()
        later = [(link, path) for link, path in self._link_paths if link.key in focal_links]
        for link, path in later:
            share = math.sqrt(link.weight / top)
            self._stroke_link(
                painter,
                theme,
                link,
                path,
                STYLE.wheel_link_hover_opacity,
                STYLE.wheel_link_width_min + span * share + 0.6,
            )

    def _stroke_link(
        self,
        painter: QPainter,
        theme: str,
        link: BundledLink,
        path: QPainterPath,
        alpha: float,
        width: float,
    ) -> None:
        source, target = self._spokes[link.source], self._spokes[link.target]
        start = path.pointAtPercent(0.0)
        end = path.pointAtPercent(1.0)
        gradient = QLinearGradient(start, end)
        gradient.setColorAt(0.0, family_qcolour(theme, source.slot, alpha))
        gradient.setColorAt(1.0, family_qcolour(theme, target.slot, alpha))
        pen = QPen(QBrush(gradient), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPath(path)

    def _paint_ring(
        self, painter: QPainter, theme: str, plan: WheelPlan, emphasis: set[str] | None
    ) -> None:
        centre = self._centre
        caption = caption_font(self.font())
        label_font = strong_font(caption)
        metrics = QFontMetricsF(label_font)
        for arc in plan.families:
            key = family_key(arc.family)
            faded = self.faded(key, emphasis)
            family_fill(
                painter,
                annular_sector(centre, self._r_ring_in, self._r_ring_out, arc.start, arc.end),
                theme,
                arc.slot,
                alpha=self.fade() if faded else 1.0,
            )
            text_alpha = STYLE.fade_text_opacity if faded else 1.0
            painter.setPen(colour(theme, "text", text_alpha))
            painter.setFont(label_font)
            self._curved_text(
                painter,
                metrics,
                arc.family,
                (arc.start + arc.end) / 2,
                self._r_ring_out + metrics.descent() + 4,
                arc.end - arc.start,
            )
        if self._selected in self._arcs:
            arc = self._arcs[self._selected]
            paint_selection(
                painter,
                annular_sector(
                    centre, self._r_ring_in - 2, self._r_ring_out + 2, arc.start, arc.end
                ),
                theme,
            )

    def _curved_text(
        self,
        painter: QPainter,
        metrics: QFontMetricsF,
        text: str,
        middle: float,
        radius: float,
        span: float,
    ) -> None:
        """``text`` along the circle of ``radius``, centred on ``middle``, never upside down."""

        room = span * radius - 6
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
        if len(shown) < 3 or shown == "…":
            return
        width = metrics.horizontalAdvance(shown)
        bottom = math.pi / 2 < middle % (2 * math.pi) < 3 * math.pi / 2
        # On the lower half the letters run anticlockwise, so they read left to right.
        direction = -1.0 if bottom else 1.0
        draw_radius = radius + (metrics.ascent() - metrics.descent() if bottom else 0.0)
        angle = middle - direction * (width / 2) / draw_radius
        for character in shown:
            advance = metrics.horizontalAdvance(character)
            centre_angle = angle + direction * (advance / 2) / draw_radius
            x, y = point_at(centre_angle, draw_radius)
            painter.save()
            painter.translate(self._centre.x() + x, self._centre.y() + y)
            painter.rotate(math.degrees(centre_angle) + (180 if bottom else 0))
            painter.drawText(QPointF(-advance / 2, 0), character)
            painter.restore()
            angle += direction * advance / draw_radius

    def _paint_spokes(
        self,
        painter: QPainter,
        theme: str,
        plan: WheelPlan,
        emphasis: set[str] | None,
        focal_spokes: set[str],
    ) -> None:
        centre = self._centre
        caption = caption_font(self.font())
        bold = strong_font(caption)
        metrics = QFontMetricsF(caption)
        bold_metrics = QFontMetricsF(bold)
        dot_span = STYLE.wheel_dot_max - STYLE.wheel_dot_min
        start = self._r_node + 8
        for spoke in plan.spokes:
            faded = self.faded(spoke.key, emphasis)
            focal = spoke.key in focal_spokes
            share = math.sqrt(spoke.tracks / self._max_tracks)
            radius = STYLE.wheel_dot_min + dot_span * share
            x, y = point_at(spoke.angle, self._r_node)
            fill = faded_colour(family_qcolour(theme, spoke.slot), faded, self.fade())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawEllipse(QPointF(centre.x() + x, centre.y() + y), radius, radius)
            font = bold if focal else caption
            font_metrics = bold_metrics if focal else metrics
            label = font_metrics.elidedText(
                spoke_name(spoke), Qt.TextElideMode.ElideRight, self._label_room - 10
            )
            width = font_metrics.horizontalAdvance(label)
            painter.save()
            painter.translate(centre)
            phi = math.degrees(spoke.angle) - 90
            flip = math.pi < spoke.angle % (2 * math.pi) < 2 * math.pi
            painter.rotate(phi + (180 if flip else 0))
            # The spoke: a hairline from the label to the ring.
            line_start = start + width + 4
            line_end = self._r_ring_in - 2
            if line_end > line_start:
                line_colour = family_qcolour(theme, spoke.slot, 0.45 if not faded else 0.08)
                painter.setPen(QPen(line_colour, 1.0))
                if flip:
                    painter.drawLine(QPointF(-line_start, 0), QPointF(-line_end, 0))
                else:
                    painter.drawLine(QPointF(line_start, 0), QPointF(line_end, 0))
            painter.setFont(font)
            token = "text" if (focal or emphasis is None or not faded) else "text2"
            alpha = STYLE.fade_text_opacity if faded else 1.0
            painter.setPen(colour(theme, token if not spoke.more else "muted", alpha))
            baseline = (font_metrics.ascent() - font_metrics.descent()) / 2
            if flip:
                painter.drawText(QPointF(-start - width, baseline), label)
            else:
                painter.drawText(QPointF(start, baseline), label)
            painter.restore()
        if self._selected in self._spokes:
            spoke = self._spokes[self._selected]
            half = plan.slot_angle / 2
            paint_selection(
                painter,
                annular_sector(
                    centre,
                    self._r_node - 8,
                    self._r_ring_in - 1,
                    spoke.angle - half,
                    spoke.angle + half,
                ),
                theme,
            )

    def _paint_focus(self, painter: QPainter, theme: str, key: str) -> None:
        mark = self._marks.get(key)
        if mark is None:
            return
        painter.save()
        painter.setPen(QPen(colour(theme, "focus"), STYLE.focus_width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(mark.path)
        painter.restore()


__all__ = ["GenreWheelView", "annular_sector", "family_key", "spoke_name"]
