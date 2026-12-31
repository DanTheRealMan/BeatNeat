"""The genre network: subgenres as circles, linked when they share tracks, clustered by family.

Each circle is a subgenre, sized by its tracks and coloured by its family; each line joins two
subgenres the data layer links (shared tracks or artists, or an influence), thicker for stronger
links. The layout is force-directed (``network_layout``), computed off the GUI thread with a
seed taken from the data version and kept per version, so the same library always draws the same
map. Labels are placed largest first where they do not collide; the rest appear on hover.

Focus and context: hover a circle and it, its neighbours and their links stay while everything
else fades; click to select its tracks (the context stays until Esc or a click on empty space).
Drag to pan, scroll to zoom (or + and -, 0 to fit); the search box finds a subgenre by name.
"""

from __future__ import annotations

import html
import math
from collections import defaultdict
from collections.abc import Callable, Hashable
from typing import Final

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.genre_palette import family_slots
from beatneat.ui.genre_relations.base import (
    LayoutKey,
    LayoutWork,
    Mark,
    RelationView,
)
from beatneat.ui.genre_relations.models import (
    GenreGraph,
    RelationSelection,
    Subgenre,
    counted,
    default_kinds,
)
from beatneat.ui.genre_relations.network_layout import (
    MAX_NODES,
    NetworkNode,
    NetworkPlan,
    plan_network,
)
from beatneat.ui.genre_relations.style import (
    MIN_PATTERN_RADIUS,
    STYLE,
    caption_font,
    colour,
    family_fill,
    family_qcolour,
    other_qcolour,
    paint_selection,
    strong_font,
)

VIEW: Final = "network"
MIN_ZOOM: Final = 0.6
MAX_ZOOM: Final = 8.0
_MARGIN: Final = 12.0
_LABEL_CELL: Final = 32.0


def node_key(name: str) -> str:
    return f"node|{name}"


type LineBatch = tuple[int, float, tuple[tuple[float, float, float, float], ...]]


def render_lines(width: int, height: int, ratio: float, batches: list[LineBatch]) -> QImage:
    """The network's lines as one image (any thread: painting a QImage is thread-safe).

    Each batch is a pen (ARGB colour and width) and its lines in pixels."""

    image = QImage(
        max(1, round(width * ratio)),
        max(1, round(height * ratio)),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    for rgba, pen_width, lines in batches:
        painter.setPen(QPen(QColor.fromRgba(rgba), pen_width))
        painter.drawLines([QLineF(*line) for line in lines])
    painter.end()
    return image


class GenreNetworkView(RelationView):
    """See the module. ``set_data`` takes the ``GenreGraph``."""

    VIEW = VIEW
    TITLE = words.GRELATIONS_TITLE_NETWORK
    EMPTY_TEXT = words.GRELATIONS_EMPTY_NETWORK

    def __init__(self, parent: QWidget | None = None, *, max_nodes: int = MAX_NODES) -> None:
        super().__init__(parent)
        self._graph: GenreGraph | None = None
        self._subgenres: dict[str, Subgenre] = {}
        self._max_nodes = max_nodes
        self._zoom = 1.0
        self._pan = QPointF()
        self._nodes: dict[str, NetworkNode] = {}
        self._index: dict[str, int] = {}
        self._neighbours: dict[str, set[str]] = {}
        self._screen: dict[str, tuple[float, float, float]] = {}
        self._labels: dict[str, QRectF] = {}
        self._slots: dict[str, int] = {}
        self._links_of: dict[str, int] = {}
        self._matches: list[str] = []

    # ---- data -----------------------------------------------------------------------------------
    def set_data(self, graph: GenreGraph | None) -> None:
        if graph is not None and graph is self._graph and self._plan is not None:
            return
        self._reset_figure()
        self._graph = graph
        self._subgenres = {node_key(s.name): s for s in graph.subgenres} if graph else {}
        self._nodes.clear()
        self._matches.clear()
        self._zoom = 1.0
        self._pan = QPointF()
        self._request_layout()

    def network_plan(self) -> NetworkPlan | None:
        return self._plan if isinstance(self._plan, NetworkPlan) else None

    def _layout_job(self) -> tuple[LayoutKey, LayoutWork] | None:
        graph = self._graph
        if graph is None or not graph.subgenres:
            return None
        limit = self._max_nodes
        kinds = default_kinds(graph)
        key: LayoutKey = (VIEW, graph.version, limit, kinds, len(graph.subgenres), len(graph.links))
        return key, lambda: plan_network(graph, max_nodes=limit, kinds=kinds)

    def _on_plan(self, plan: object) -> None:
        if not isinstance(plan, NetworkPlan):
            return
        graph = self._graph
        self._slots = family_slots(graph.family_names(), graph.neutral) if graph is not None else {}
        self._nodes = {node_key(node.key): node for node in plan.nodes}
        keys = [node_key(node.key) for node in plan.nodes]
        self._index = {key: index for index, key in enumerate(keys)}
        neighbours: dict[str, set[str]] = defaultdict(set)
        for edge in plan.edges:
            a, b = keys[edge.source], keys[edge.target]
            neighbours[a].add(b)
            neighbours[b].add(a)
        self._neighbours = dict(neighbours)
        self._links_of = {key: len(neighbours.get(key, ())) for key in keys}

    # ---- geometry --------------------------------------------------------------------------------
    def _frame(self) -> tuple[float, float, float]:
        side = max(1.0, min(self.width(), self.height()) - 2 * _MARGIN)
        return (self.width() - side) / 2, (self.height() - side) / 2, side

    def to_screen(self, x: float, y: float) -> QPointF:
        left, top, side = self._frame()
        return QPointF(
            left + x * side * self._zoom + self._pan.x(),
            top + y * side * self._zoom + self._pan.y(),
        )

    def to_unit(self, point: QPointF) -> tuple[float, float]:
        left, top, side = self._frame()
        scale = side * self._zoom
        return (
            (point.x() - left - self._pan.x()) / scale,
            (point.y() - top - self._pan.y()) / scale,
        )

    def zoom(self) -> float:
        return self._zoom

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if anchor is None:
            anchor = QPointF(self.width() / 2, self.height() / 2)
        unit_x, unit_y = self.to_unit(anchor)
        self._zoom = zoom
        left, top, side = self._frame()
        self._pan = QPointF(
            anchor.x() - left - unit_x * side * zoom, anchor.y() - top - unit_y * side * zoom
        )
        self._rebuild()

    def fit(self) -> None:
        self._zoom = 1.0
        self._pan = QPointF()
        self._rebuild()

    def _node_radius(self, node: NetworkNode, largest: int) -> float:
        share = math.sqrt(node.tracks / max(1, largest))
        span = STYLE.network_node_max_px - STYLE.network_node_min_px
        return float((STYLE.network_node_min_px + span * share) * self._zoom**0.35)

    def _build(self) -> None:
        plan = self.network_plan()
        if plan is None:
            return
        largest = max((node.tracks for node in plan.nodes), default=1)
        self._screen = {}
        for key, node in self._nodes.items():
            point = self.to_screen(node.x, node.y)
            self._screen[key] = (point.x(), point.y(), self._node_radius(node, largest))
        self._place_labels()
        for key in sorted(self._nodes, key=lambda k: self._nodes[k].tracks):
            x, y, radius = self._screen[key]
            hit = max(radius, 7.0)
            path = QPainterPath()
            path.addEllipse(QPointF(x, y), hit, hit)
            label = self._labels.get(key)
            if label is not None:
                path.addRect(label)
            self._marks[key] = Mark(key, path, path.boundingRect())
        self._order = sorted(
            self._nodes,
            key=lambda k: (self._nodes[k].family_index, -self._nodes[k].tracks, k),
        )

    def _place_labels(self) -> None:
        """Greedy label placement: larger subgenres first, four places each, no overlaps."""

        metrics = QFontMetricsF(caption_font(self.font()))
        height = metrics.height()
        occupied: dict[tuple[int, int], list[QRectF]] = defaultdict(list)

        def cells(rect: QRectF) -> list[tuple[int, int]]:
            return [
                (gx, gy)
                for gx in range(
                    int(rect.left() // _LABEL_CELL), int(rect.right() // _LABEL_CELL) + 1
                )
                for gy in range(
                    int(rect.top() // _LABEL_CELL), int(rect.bottom() // _LABEL_CELL) + 1
                )
            ]

        def free(rect: QRectF) -> bool:
            return not any(
                rect.intersects(other) for cell in cells(rect) for other in occupied.get(cell, ())
            )

        def take(rect: QRectF) -> None:
            for cell in cells(rect):
                occupied[cell].append(rect)

        bounds = QRectF(self.rect())
        for x, y, radius in self._screen.values():
            take(QRectF(x - radius, y - radius, 2 * radius, 2 * radius))
        self._labels = {}
        order = sorted(self._nodes, key=lambda k: (-self._nodes[k].tracks, k))
        for key in order:
            x, y, radius = self._screen[key]
            if not bounds.contains(QPointF(x, y)):
                continue
            width = metrics.horizontalAdvance(self._nodes[key].label) + 8
            candidates = (
                QRectF(x + radius + 3, y - height / 2, width, height),
                QRectF(x - radius - 3 - width, y - height / 2, width, height),
                QRectF(x - width / 2, y - radius - 2 - height, width, height),
                QRectF(x - width / 2, y + radius + 2, width, height),
            )
            for rect in candidates:
                if bounds.contains(rect) and free(rect):
                    take(rect)
                    self._labels[key] = rect
                    break

    def label_rects(self) -> dict[str, QRectF]:
        """The labels shown without hovering, in widget coordinates (for the overlap tests)."""

        return dict(self._labels)

    def _drag(self, start: QPointF, end: QPointF) -> bool:
        self._pan += end - start
        self._rebuild()
        return True

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120.0
        if steps:
            self.set_zoom(self._zoom * (1.18**steps), event.position())
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in {Qt.Key.Key_Plus, Qt.Key.Key_Equal}:
            self.set_zoom(self._zoom * 1.25)
        elif event.key() == Qt.Key.Key_Minus:
            self.set_zoom(self._zoom / 1.25)
        elif event.key() == Qt.Key.Key_0:
            self.fit()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _reveal(self, key: str) -> None:
        position = self._screen.get(key)
        if position is None:
            return
        x, y, _radius = position
        if not QRectF(self.rect()).adjusted(40, 40, -40, -40).contains(QPointF(x, y)):
            self._pan += QPointF(self.width() / 2 - x, self.height() / 2 - y)
            self._rebuild()

    def search(self, text: str) -> list[str]:
        """Focus the largest subgenre whose name contains ``text``; return every match."""

        needle = text.strip().casefold()
        if not needle:
            self._matches = []
            self.set_hover(None)
            return []
        self._matches = sorted(
            (key for key, node in self._nodes.items() if needle in node.label.casefold()),
            key=lambda key: (
                not self._nodes[key].label.casefold().startswith(needle),
                -self._nodes[key].tracks,
                key,
            ),
        )
        if self._matches:
            self._focus_key = self._matches[0]
            self._hover = self._focus_key
            self._reveal(self._focus_key)
            self.update()
        return list(self._matches)

    def matches(self) -> list[str]:
        return list(self._matches)

    # ---- emphasis, selection and words -----------------------------------------------------------
    def _related(self, key: str) -> set[str]:
        return {key, *self._neighbours.get(key, ())}

    def mark_centre(self, key: str) -> QPointF:
        position = self._screen.get(key)
        return QPointF() if position is None else QPointF(position[0], position[1])

    def _selection_for(self, key: str) -> RelationSelection | None:
        # The table includes subgenres beyond the drawing's node limit.
        subgenre = self._subgenres.get(key)
        if subgenre is None or subgenre.query is None:
            return None
        return RelationSelection(
            VIEW, key, "subgenre", subgenre.name, subgenre.tracks, subgenre.query
        )

    def _tooltip_for(self, key: str) -> str:
        node = self._nodes.get(key)
        if node is None:
            return ""
        partners = sorted(
            (self._nodes[k] for k in self._neighbours.get(key, ())),
            key=lambda other: -other.tracks,
        )
        lines = [
            f"<b>{html.escape(node.label)}</b> · {html.escape(node.family)}",
            counted(node.tracks, "tracks"),
        ]
        if node.subgenre.top_artists:
            lines.append(
                words.GRELATIONS_TOP_ARTISTS(
                    names=html.escape(", ".join(node.subgenre.top_artists[:4]))
                )
            )
        if partners:
            names = ", ".join(other.label for other in partners[:5])
            lines.append(
                words.GRELATIONS_LINKED(n=len(partners), names=html.escape(names))
                + (" …" if len(partners) > 5 else "")
            )
        return "<br>".join(lines)

    def describe(self) -> str:
        plan = self.network_plan()
        if plan is None:
            return ""
        families = len({node.family for node in plan.nodes})
        return words.GRELATIONS_NETWORK_SPOKEN(
            count=len(plan.nodes), number=families, total=len(plan.edges)
        )

    def note(self) -> str:
        plan = self.network_plan()
        if plan is None:
            return ""
        parts = []
        if plan.hidden_nodes:
            parts.append(
                words.GRELATIONS_NETWORK_HIDDEN(count=len(plan.nodes), n=plan.hidden_nodes)
            )
        if plan.hidden_edges:
            parts.append(words.GRELATIONS_NETWORK_WEAK(n=plan.hidden_edges))
        if not parts:
            return ""
        text = "; ".join(parts) + "."
        return text[0].upper() + text[1:]

    def table(self) -> tuple[list[str], list[list[object]], list[str]]:
        graph = self._graph
        if graph is None:
            return [], [], []
        strengths: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for link in graph.links:
            strengths[link.source].append((link.weight, link.target))
            strengths[link.target].append((link.weight, link.source))
        headers = ["Subgenre", "Family", "Tracks", "Links", "Strongest links"]
        rows: list[list[object]] = []
        keys: list[str] = []
        for subgenre in sorted(graph.subgenres, key=lambda s: (-s.tracks, s.name.casefold())):
            partners = sorted(strengths.get(subgenre.name, []), reverse=True)
            rows.append(
                [
                    subgenre.name,
                    subgenre.family,
                    subgenre.tracks,
                    len(partners),
                    ", ".join(name for _weight, name in partners[:3]),
                ]
            )
            keys.append(node_key(subgenre.name))
        return headers, rows, keys

    # ---- painting -------------------------------------------------------------------------------
    def _has_endpoint(self, key: str) -> bool:
        """A link may still name a genre after its node or screen position has gone."""
        return key in self._nodes and key in self._screen

    def _paint(self, painter: QPainter, theme: str) -> None:
        plan = self.network_plan()
        if plan is None:
            return
        emphasis = self.emphasis()
        focal = self.focal_key()
        keys = list(self._index)
        top = plan.max_weight or 1.0
        span = STYLE.network_edge_width_max - STYLE.network_edge_width_min
        visible = QRectF(self.rect()).adjusted(-40, -40, 40, 40)
        self._paint_line_layer(painter, emphasis is not None)
        later = []
        for edge in plan.edges:
            a, b = keys[edge.source], keys[edge.target]
            if focal is not None and focal in (a, b):
                share = math.sqrt(edge.weight / top)
                later.append((a, b, STYLE.network_edge_width_min + span * share))
        for a, b, width in later:
            self._stroke_edge(painter, theme, a, b, STYLE.network_edge_hover_opacity, width + 0.5)
        surface = colour(theme, "surface")
        for key in sorted(self._nodes, key=lambda k: self._nodes[k].tracks):
            position = self._screen.get(key)
            if position is None:
                continue
            node = self._nodes[key]
            x, y, radius = position
            if not visible.contains(QPointF(x, y)):
                continue
            faded = self.faded(key, emphasis)
            circle = QPainterPath()
            circle.addEllipse(QPointF(x, y), radius, radius)
            family_fill(
                painter,
                circle,
                theme,
                self._slot(node),
                alpha=self.fade() if faded else 1.0,
                min_px=2 * MIN_PATTERN_RADIUS,
            )
            painter.setPen(QPen(surface, STYLE.network_halo_px))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(x, y), radius, radius)
        self._paint_labels(painter, theme, emphasis)
        if self._selected in self._screen and self._selected in self._nodes:
            x, y, radius = self._screen[self._selected]
            ring = QPainterPath()
            ring.addEllipse(QPointF(x, y), radius + 2, radius + 2)
            paint_selection(painter, ring, theme)

    def _slot(self, node: NetworkNode) -> int:
        return self._slots.get(node.family, -1)

    def _layer_job(self) -> tuple[Hashable, Callable[[], QImage]] | None:
        """Every line, painted off the GUI thread. Lines inside a family wear its colour, lines
        between families are recessive (``line_strong``); three widths by strength."""

        plan = self.network_plan()
        if plan is None or not plan.edges:
            return None
        theme = self.theme()
        keys = list(self._index)
        top = plan.max_weight or 1.0
        span = STYLE.network_edge_width_max - STYLE.network_edge_width_min
        visible = QRectF(self.rect()).adjusted(-40, -40, 40, 40)
        grouped: dict[tuple[int, int], list[tuple[float, float, float, float]]] = defaultdict(list)
        for edge in plan.edges:
            a, b = keys[edge.source], keys[edge.target]
            if not self._has_endpoint(a) or not self._has_endpoint(b):
                continue
            ax, ay, _ra = self._screen[a]
            bx, by, _rb = self._screen[b]
            if not (visible.contains(QPointF(ax, ay)) or visible.contains(QPointF(bx, by))):
                continue
            share = math.sqrt(edge.weight / top)
            node_a, node_b = self._nodes[a], self._nodes[b]
            slot = self._slot(node_a) if node_a.family == node_b.family else -2
            grouped[(slot, min(2, int(share * 3)))].append((ax, ay, bx, by))
        batches: list[LineBatch] = []
        for (slot, band), lines in sorted(grouped.items()):
            share = (band + 0.5) / 3
            alpha = STYLE.network_edge_opacity * (0.5 + 0.5 * share)
            if slot == -2:
                pen_colour = colour(theme, "line_strong", min(1.0, alpha * 1.4))
            elif slot < 0:
                pen_colour = other_qcolour(theme, alpha)
            else:
                pen_colour = family_qcolour(theme, slot, alpha)
            batches.append(
                (pen_colour.rgba(), STYLE.network_edge_width_min + span * share, tuple(lines))
            )
        size = (self.width(), self.height())
        ratio = self.devicePixelRatioF()
        key: Hashable = (self._wanted, size, ratio, theme, self._zoom, self._pan.x(), self._pan.y())
        return key, lambda: render_lines(size[0], size[1], ratio, batches)

    def _paint_line_layer(self, painter: QPainter, faded: bool) -> None:
        """The newest line image; one painted at another pan or zoom is moved and scaled to fit
        until the new one is ready."""

        image, key = self.latest_layer()
        if image is None or not isinstance(key, tuple) or len(key) != 7:
            return
        if key[0] != self._wanted or key[1] != (self.width(), self.height()):
            return
        zoom, pan_x, pan_y = float(key[4]), float(key[5]), float(key[6])
        left, top, _side = self._frame()
        factor = self._zoom / zoom if zoom else 1.0
        painter.save()
        painter.setOpacity(self.fade() * 0.5 if faded else 1.0)
        painter.translate(left + self._pan.x(), top + self._pan.y())
        painter.scale(factor, factor)
        painter.translate(-(left + pan_x), -(top + pan_y))
        painter.drawImage(QPointF(0, 0), image)
        painter.restore()

    def _stroke_edge(
        self, painter: QPainter, theme: str, a: str, b: str, alpha: float, width: float
    ) -> None:
        if not self._has_endpoint(a) or not self._has_endpoint(b):
            return
        ax, ay, _ra = self._screen[a]
        bx, by, _rb = self._screen[b]
        gradient = QLinearGradient(ax, ay, bx, by)
        gradient.setColorAt(0.0, family_qcolour(theme, self._slot(self._nodes[a]), alpha))
        gradient.setColorAt(1.0, family_qcolour(theme, self._slot(self._nodes[b]), alpha))
        painter.setPen(QPen(QBrush(gradient), width))
        painter.drawLine(QPointF(ax, ay), QPointF(bx, by))

    def _paint_labels(self, painter: QPainter, theme: str, emphasis: set[str] | None) -> None:
        caption = caption_font(self.font())
        bold = strong_font(caption)
        metrics = QFontMetricsF(caption)
        shown = dict(self._labels)
        if emphasis is not None:
            # The focal subgenre and its neighbours are always named, on pills.
            for key in emphasis:
                node = self._nodes.get(key)
                position = self._screen.get(key)
                if key in shown or node is None or position is None:
                    continue
                x, y, radius = position
                width = metrics.horizontalAdvance(node.label) + 8
                shown[key] = QRectF(
                    x + radius + 3, y - metrics.height() / 2, width, metrics.height()
                )
        focal = self.focal_key()
        for key, rect in shown.items():
            node = self._nodes.get(key)
            if node is None or key not in self._screen:
                continue
            faded = self.faded(key, emphasis)
            if emphasis is not None and not faded:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(colour(theme, "surface", STYLE.pill_opacity))
                painter.drawRoundedRect(rect, 4, 4)
            painter.setFont(bold if key == focal else caption)
            token = "text" if not faded else "text2"
            painter.setPen(colour(theme, token, STYLE.fade_text_opacity if faded else 1.0))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, node.label)

    def _paint_focus(self, painter: QPainter, theme: str, key: str) -> None:
        position = self._screen.get(key)
        if position is None or key not in self._nodes:
            return
        x, y, radius = position
        painter.save()
        painter.setPen(QPen(colour(theme, "focus"), STYLE.focus_width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(x, y), radius + 5, radius + 5)
        painter.restore()


__all__ = ["GenreNetworkView", "node_key"]
