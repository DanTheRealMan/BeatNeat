"""The taxonomy tree: the library's families, their subgenres and each subgenre's top artists.

Two forms of the same tree (``set_mode``):

* **Tidy** (the default): left to right, the library, then families, subgenres and artists, each
  name with its number of tracks beside it. The rows close up (to a least spacing) so the tree
  fits the view; a taller tree scrolls, with a scroll bar at the right (and the wheel, a drag or
  Page Up and Page Down).
* **Radial**: the library at the centre and the tree round it, as on a genre poster; scroll to
  zoom, drag to pan. Names that would collide are left for the hover.

Each node's circle is sized by its tracks and coloured by its family. A node with children has
a plus or minus sign in its circle: click the circle (or press Right and Left) to open or close
it. Click a name (or press Space) to select its tracks; double-click or Enter shows them. "+N
more" stands for a family's smaller subgenres together.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QScrollBar, QWidget

from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.genre_relations.base import (
    LayoutKey,
    LayoutWork,
    Mark,
    RelationView,
)
from beatneat.ui.genre_relations.models import GenreGraph, RelationSelection, counted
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
from beatneat.ui.genre_relations.tree_layout import (
    ROOT,
    TreeItem,
    TreeMode,
    TreeModel,
    TreePlan,
    build_tree,
    default_collapsed,
    plan_tree,
)

VIEW: Final = "tree"
TOGGLE: Final = "toggle|"
_MARGIN: Final = 14.0
MIN_ZOOM: Final = 0.6
MAX_ZOOM: Final = 6.0
# The tidy tree's least row spacing, in lines of its caption font (its rows close up to it so the
# tree fits; below it, the tree scrolls).
LEAST_ROW_LINES: Final = 1.12


@dataclass(frozen=True, slots=True)
class TreeLayout:
    model: TreeModel
    plan: TreePlan


class TaxonomyTreeView(RelationView):
    """See the module. ``set_data`` takes the ``GenreGraph``."""

    VIEW = VIEW
    TITLE = words.GRELATIONS_TITLE_TREE
    EMPTY_TEXT = words.GRELATIONS_EMPTY_GENRES

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._graph: GenreGraph | None = None
        self._model: TreeModel | None = None
        self._collapsed: frozenset[str] | None = None
        self._mode: TreeMode = "tidy"
        self._zoom = 1.0
        self._pan = QPointF()
        self._points: dict[str, QPointF] = {}
        self._radii: dict[str, float] = {}
        self._label_rects: dict[str, QRectF] = {}
        self._label_angles: dict[str, float] = {}
        self._content_height = 0.0
        self._hidden_labels = 0
        self._auto_zoom = True
        self._label_widths: dict[str, float] = {}
        self._row = 0.0
        # The tidy tree's scroll bar (shown when the tree is taller than the view).
        self.scroll_bar = QScrollBar(Qt.Orientation.Vertical, self)
        self.scroll_bar.setObjectName("genreTreeScroll")
        self.scroll_bar.setAccessibleName(words.GRELATIONS_TREE_SCROLL())
        self.scroll_bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_bar.hide()
        self.scroll_bar.valueChanged.connect(self._scrolled)
        self._syncing = False

    # ---- data and state -------------------------------------------------------------------------
    def set_data(self, graph: GenreGraph | None) -> None:
        if graph is not None and graph is self._graph and self._model is not None:
            return  # the same figure shown again (the view opened again): kept as it is
        self._graph = graph
        self._set_model(None)
        # The last layout went with the last figure: never painted (its names are gone) while
        # the new figure's layout is made; "Arranging the view" shows instead.
        self._plan = None
        self._collapsed = None
        self._selected = None
        self._hover = None
        self._focus_key = None
        self._zoom = 1.0
        self._pan = QPointF()
        self._auto_zoom = True
        self._request_layout()
        plan = self.plan()
        if self._model is None and isinstance(plan, TreeLayout) and not self.arranging():
            # The layout asked for is the one kept (the same figure's): it holds the model the
            # labels are painted from (painting without it failed on every label).
            self._accept(plan)

    def set_mode(self, mode: TreeMode) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self._zoom = 1.0
        self._pan = QPointF()
        self._auto_zoom = True
        self._request_layout()

    def mode(self) -> TreeMode:
        return self._mode

    def tree_layout(self) -> TreeLayout | None:
        return self._plan if isinstance(self._plan, TreeLayout) else None

    def tree_plan(self) -> TreePlan | None:
        layout = self.tree_layout()
        return None if layout is None else layout.plan

    def collapsed(self) -> frozenset[str]:
        return self._collapsed or frozenset()

    def set_collapsed(self, collapsed: frozenset[str]) -> None:
        self._collapsed = collapsed
        self._request_layout()

    def toggle(self, key: str) -> None:
        model = self._model
        if model is None or key not in model.items or not model.items[key].children:
            return
        collapsed = set(self.collapsed())
        if key in collapsed:
            collapsed.discard(key)
        else:
            collapsed.add(key)
        self.set_collapsed(frozenset(collapsed))

    def expand_all(self) -> None:
        self.set_collapsed(frozenset())

    def collapse_all(self) -> None:
        model = self._model
        if model is not None:
            self.set_collapsed(
                frozenset(key for key, item in model.items.items() if item.level == "family")
            )

    def reset_open(self) -> None:
        """Families open, subgenres closed (the first view)."""

        if self._model is not None:
            self.set_collapsed(default_collapsed(self._model))

    def _layout_job(self) -> tuple[LayoutKey, LayoutWork] | None:
        graph = self._graph
        if graph is None or not graph.families:
            return None
        model = self._model
        collapsed = self._collapsed
        mode = self._mode
        key: LayoutKey = (VIEW, graph.version, mode, collapsed, len(graph.subgenres))

        def work() -> TreeLayout:
            built = model if model is not None else build_tree(graph)
            shut = collapsed if collapsed is not None else default_collapsed(built)
            return TreeLayout(built, plan_tree(built, shut, mode))

        return key, work

    def _on_plan(self, plan: object) -> None:
        if isinstance(plan, TreeLayout):
            self._set_model(plan.model)
            if self._collapsed is None:
                self._collapsed = plan.plan.collapsed

    def _set_model(self, model: TreeModel | None) -> None:
        if model is self._model:
            return
        self._model = model
        # A layout's geometry belongs to its model and cannot be used by the next one.
        self._points.clear()
        self._radii.clear()
        self._label_rects.clear()
        self._label_angles.clear()
        self._label_widths.clear()

    # ---- geometry --------------------------------------------------------------------------------
    def _item(self, key: str) -> TreeItem | None:
        model = self._model
        return None if model is None else model.items.get(key)

    def _dot_radius(self, item: TreeItem) -> float:
        model = self._model
        total = model.total if model is not None and model.total else 1
        share = math.sqrt(max(0, item.count) / total)
        radius = STYLE.tree_dot_min + (STYLE.tree_dot_max - STYLE.tree_dot_min) * min(
            1.0, share * 2
        )
        if item.children:
            radius = max(radius, 6.5)
        return radius

    def _label_text(self, item: TreeItem) -> tuple[str, str]:
        detail = display_number(item.count) if item.count else ""
        if item.level == "root" and item.label == "Your library":
            return words.GRELATIONS_TREE_ROOT(), detail
        if item.level == "more":
            return words.GRELATIONS_MORE(n=len(item.folded)), detail
        return item.label, detail

    def _label_width(self, item: TreeItem, metrics: QFontMetricsF, bold: QFontMetricsF) -> float:
        name, detail = self._label_text(item)
        name_metrics = bold if item.level in {"family", "root"} else metrics
        extra = metrics.horizontalAdvance("  " + detail) if detail else 0.0
        return name_metrics.horizontalAdvance(name) + extra

    def _build(self) -> None:
        layout = self.tree_layout()
        if layout is None:
            return
        if layout.plan.mode == "tidy":
            self._build_tidy(layout)
        else:
            self._build_radial(layout)
        # Toggles last, so they win the hit test over a label beneath.
        for key, point in self._points.items():
            item = layout.model.items[key]
            if item.children and key != ROOT:
                radius = max(self._radii[key], 8.0)
                path = QPainterPath()
                path.addEllipse(point, radius, radius)
                self._marks[TOGGLE + key] = Mark(TOGGLE + key, path, path.boundingRect())

    def _build_tidy(self, layout: TreeLayout) -> None:
        """Columns by level; an open node's name sits on its left, a leaf's on its right, so a
        name never lies under the links to its children."""

        plan = layout.plan
        items = layout.model.items
        caption = caption_font(self.font())
        metrics = QFontMetricsF(caption)
        # The rows close up to fit the view (never below a least spacing); a taller tree scrolls.
        rows = max(plan.positions[key][1] for key in plan.visible) + 1
        view_room = max(1.0, self.height() - 2 * _MARGIN)
        natural = metrics.height() * STYLE.tree_row_height_lines
        least = metrics.height() * LEAST_ROW_LINES
        row = max(least, min(natural, view_room / rows))
        self._row = row
        self._content_height = rows * row
        overflow = self._content_height > view_room + 0.5
        bar = self.scroll_bar.sizeHint().width() if overflow else 0
        self._clamp_pan()
        bold = QFontMetricsF(strong_font(caption))
        depth = plan.depth
        left = [0.0] * (depth + 2)
        right = [0.0] * (depth + 2)
        for key in plan.visible:
            item = items[key]
            width = min(260.0, self._label_width(item, metrics, bold)) + 14
            if self._opens_left(key, plan):
                left[item.depth] = max(left[item.depth], width)
            else:
                right[item.depth] = max(right[item.depth], width)
        dot = STYLE.tree_dot_max * 2
        # Each gap holds the names to the right of one column and to the left of the next.
        gaps = [max(right[level], left[level + 1]) + dot + 16 for level in range(depth)]
        lead = left[0] + dot
        tail = right[depth] + dot
        available = self.width() - 2 * _MARGIN - bar
        wanted = lead + sum(gaps) + tail
        # Narrow windows squeeze the gaps (names elide); wide ones spread them a little.
        scale = min(1.6, max(0.3, (available - lead - tail) / max(1.0, sum(gaps))))
        columns = [lead]
        for gap in gaps:
            columns.append(columns[-1] + gap * scale)
        if wanted < available and scale >= 1.6:
            offset = (available - (columns[-1] + tail)) / 2
            columns = [column + offset for column in columns]
        top = _MARGIN + self._pan.y()
        self._points, self._radii, self._label_rects = {}, {}, {}
        for key in plan.visible:
            level, slot = plan.positions[key]
            item = items[key]
            point = QPointF(_MARGIN + columns[int(level)], top + slot * row + row / 2)
            self._points[key] = point
            radius = self._dot_radius(item)
            self._radii[key] = radius
            text = self._label_width(item, metrics, bold) + 6
            if self._opens_left(key, plan):
                # The library's own name has the whole lead before its circle (never elided).
                room = lead - radius - 6 if level == 0 else gaps[int(level) - 1] * scale - dot
                width = min(max(30.0, room), text)
                rect = QRectF(
                    point.x() - radius - 6 - width, point.y() - row / 2 + 1, width, row - 2
                )
            else:
                room = (gaps[int(level)] * scale if level < depth else tail) - dot
                width = min(max(30.0, room), text)
                rect = QRectF(point.x() + radius + 6, point.y() - row / 2 + 1, width, row - 2)
            self._label_rects[key] = rect
            self._add_mark(Mark(key, self._rect_path(rect), rect), focusable=key != ROOT)
        self._hidden_labels = 0
        self._show_scroll_bar(overflow, view_room, bar)

    def _show_scroll_bar(self, shown: bool, room: float, width: int) -> None:
        """The tidy tree's scroll bar at the right edge, as long as the view, following the pan."""

        bar = self.scroll_bar
        if not shown:
            bar.hide()
            return
        self._syncing = True
        try:
            bar.setGeometry(self.width() - width, 0, width, self.height())
            bar.setRange(0, max(0, round(self._content_height - room)))
            bar.setPageStep(max(1, round(room)))
            bar.setSingleStep(max(1, round(self._row)))
            bar.setValue(round(-self._pan.y()))
        finally:
            self._syncing = False
        bar.show()

    def _scrolled(self, value: int) -> None:
        if self._syncing or self._mode != "tidy":
            return
        self._pan = QPointF(0.0, -float(value))
        self._rebuild()

    def scroll_room(self) -> tuple[float, float]:
        """The tidy tree's height and the view's (they differ when it scrolls)."""

        return self._content_height, max(1.0, self.height() - 2 * _MARGIN)

    def _opens_left(self, key: str, plan: TreePlan) -> bool:
        item = self._model.items[key] if self._model is not None else None
        return item is not None and bool(item.children) and key not in plan.collapsed

    def _build_radial(self, layout: TreeLayout) -> None:
        self.scroll_bar.hide()  # the circle zooms and pans instead (Fit shows it whole)
        plan = layout.plan
        items = layout.model.items
        caption = caption_font(self.font())
        metrics = QFontMetricsF(caption)
        # A name round the circle is measured as it is painted (in bold when it is a family's,
        # hovered or selected; its count after two spaces), so it is never cut short.
        bold = QFontMetricsF(strong_font(caption))
        side = min(self.width(), self.height())
        leaf_room = min(170.0, side * 0.2)
        fit_radius = max(40.0, (side / 2 - _MARGIN - leaf_room))
        if self._auto_zoom:
            # Open at the size where every leaf's name has a line of its own (at most 2.5 times
            # the size that fits); Fit (0) shows the whole circle.
            readable = plan.leaves * metrics.height() * 0.95 / (2 * math.pi)
            self._zoom = max(1.0, min(2.5, readable / fit_radius))
            self._auto_zoom = False
        radius = fit_radius * self._zoom
        centre = QPointF(self.width() / 2, self.height() / 2) + self._pan
        depth = max(1, plan.depth)
        self._points, self._radii, self._label_rects, self._label_angles = {}, {}, {}, {}
        self._label_widths = {}
        spacing = 2 * math.pi * radius / max(1, plan.leaves)
        hide_leaves = spacing < metrics.height() * 0.85
        self._hidden_labels = 0
        for key in plan.visible:
            angle, level = plan.positions[key]
            r = radius * level / depth
            point = QPointF(centre.x() + r * math.sin(angle), centre.y() - r * math.cos(angle))
            item = items[key]
            self._points[key] = point
            self._radii[key] = self._dot_radius(item)
            leaf = not item.children or key in plan.collapsed
            name, detail = self._label_text(item)
            if key == ROOT:
                continue
            if leaf:
                self._label_angles[key] = angle
                width = min(
                    leaf_room, bold.horizontalAdvance(f"{name}  {detail}" if detail else name) + 6
                )
                path = self._radial_label_path(
                    point, angle, self._radii[key] + 4, width, metrics.height()
                )
                if hide_leaves and key != self._selected:
                    self._hidden_labels += 1
                    dot = QPainterPath()
                    dot.addEllipse(point, max(self._radii[key], 7.0), max(self._radii[key], 7.0))
                    self._add_mark(Mark(key, dot, dot.boundingRect()))
                    continue
                self._label_rects[key] = path.boundingRect()
                self._label_widths[key] = width
                self._add_mark(Mark(key, path, path.boundingRect()))
            else:
                width = metrics.horizontalAdvance(name) + 12
                rect = QRectF(
                    point.x() - width / 2,
                    point.y() + self._radii[key] + 2,
                    width,
                    metrics.height() + 2,
                )
                clash = any(rect.intersects(other) for other in self._label_rects.values())
                if clash:
                    self._hidden_labels += 1
                    dot = QPainterPath()
                    dot.addEllipse(point, max(self._radii[key], 7.0), max(self._radii[key], 7.0))
                    self._add_mark(Mark(key, dot, dot.boundingRect()))
                    continue
                self._label_rects[key] = rect
                self._add_mark(Mark(key, self._rect_path(rect), rect))

    @staticmethod
    def _rect_path(rect: QRectF) -> QPainterPath:
        path = QPainterPath()
        path.addRect(rect)
        return path

    @staticmethod
    def _radial_label_path(
        point: QPointF, angle: float, offset: float, width: float, height: float
    ) -> QPainterPath:
        phi = angle - math.pi / 2
        cos_phi, sin_phi = math.cos(phi), math.sin(phi)
        corners = [
            (offset, -height / 2),
            (offset + width, -height / 2),
            (offset + width, height / 2),
            (offset, height / 2),
        ]
        path = QPainterPath()
        for index, (x, y) in enumerate(corners):
            mapped = QPointF(
                point.x() + x * cos_phi - y * sin_phi, point.y() + x * sin_phi + y * cos_phi
            )
            if index == 0:
                path.moveTo(mapped)
            else:
                path.lineTo(mapped)
        path.closeSubpath()
        return path

    def label_rects(self) -> dict[str, QRectF]:
        """The names drawn without hovering, in widget coordinates (for the overlap tests)."""

        return dict(self._label_rects)

    def node_point(self, key: str) -> QPointF | None:
        return self._points.get(key)

    # ---- panning, zooming and keys ---------------------------------------------------------------
    def _drag(self, start: QPointF, end: QPointF) -> bool:
        delta = end - start
        if self._mode == "tidy":
            delta = QPointF(0.0, delta.y())
        self._pan += delta
        self._clamp_pan()
        self._rebuild()
        return True

    def _clamp_pan(self) -> None:
        if self._mode != "tidy":
            return
        lowest = min(0.0, self.height() - 2 * _MARGIN - self._content_height)
        self._pan = QPointF(0.0, max(lowest, min(0.0, self._pan.y())))

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120.0
        if not steps:
            super().wheelEvent(event)
            return
        if self._mode == "tidy":
            self._pan += QPointF(0.0, steps * 3 * QFontMetricsF(self.font()).height())
            self._clamp_pan()
            self._rebuild()
        else:
            self.set_zoom(self._zoom * 1.18**steps, event.position())
        event.accept()

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        if self._mode == "tidy":
            return
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        anchor = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        centre = QPointF(self.width() / 2, self.height() / 2) + self._pan
        factor = zoom / self._zoom
        new_centre = anchor + (centre - anchor) * factor
        self._pan = new_centre - QPointF(self.width() / 2, self.height() / 2)
        self._zoom = zoom
        self._rebuild()

    def fit(self) -> None:
        self._zoom = 1.0
        self._pan = QPointF()
        self._rebuild()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        focus = self._focus_key or ""
        item = self._item(focus) if focus else None
        if key == Qt.Key.Key_Right and item is not None and item.children:
            if focus in self.collapsed():
                self.toggle(focus)
            else:
                self.move_focus(1)
        elif key == Qt.Key.Key_Left and item is not None:
            if item.children and focus not in self.collapsed():
                self.toggle(focus)
            elif item.parent and item.parent != ROOT and item.parent in self._order:
                self.move_focus_to(self._order.index(item.parent))
            else:
                self.move_focus(-1)
        elif key in {Qt.Key.Key_Plus, Qt.Key.Key_Equal}:
            self.set_zoom(self._zoom * 1.25)
        elif key == Qt.Key.Key_Minus:
            self.set_zoom(self._zoom / 1.25)
        elif key == Qt.Key.Key_0:
            self.fit()
        elif key in {Qt.Key.Key_PageUp, Qt.Key.Key_PageDown} and self._mode == "tidy":
            step = self.height() - 2 * _MARGIN - self._row
            self._pan += QPointF(0.0, step if key == Qt.Key.Key_PageUp else -step)
            self._clamp_pan()
            self._rebuild()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _reveal(self, key: str) -> None:
        point = self._points.get(key)
        if point is None:
            return
        if not QRectF(self.rect()).adjusted(20, 20, -20, -20).contains(point):
            if self._mode == "tidy":
                self._pan += QPointF(0.0, self.height() / 2 - point.y())
                self._clamp_pan()
            else:
                self._pan += QPointF(self.width() / 2 - point.x(), self.height() / 2 - point.y())
            self._rebuild()

    def _handle_click(self, key: str) -> bool:
        if key.startswith(TOGGLE):
            self.toggle(key[len(TOGGLE) :])
            return True
        return False

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        key = self.mark_at(event.position())
        if key is not None and key.startswith(TOGGLE):
            return
        super().mouseDoubleClickEvent(event)

    # ---- emphasis, selection and words -----------------------------------------------------------
    def _related(self, key: str) -> set[str]:
        key = key[len(TOGGLE) :] if key.startswith(TOGGLE) else key
        model = self._model
        if model is None or key not in model.items:
            return {key}
        related = {key}
        parent = model.items[key].parent
        while parent is not None:
            related.add(parent)
            parent = model.items[parent].parent
        stack = [key]
        while stack:
            current = stack.pop()
            for child in model.items[current].children:
                if child in self._points:
                    related.add(child)
                    stack.append(child)
        return related

    def _selection_for(self, key: str) -> RelationSelection | None:
        if key.startswith(TOGGLE):
            return None
        item = self._item(key)
        if item is None or item.query is None:
            return None
        if item.level == "more":
            label = f"{item.family}: {len(item.folded):,} smaller subgenres"
            return RelationSelection(
                VIEW,
                key,
                "more",
                label,
                item.count,
                item.query,
                approximate=True,
                display_label=words.GRELATIONS_SMALLER(family=item.family, n=len(item.folded)),
            )
        label = item.label
        if item.level == "artist":
            parent = self._item(item.parent or "")
            label = f"{item.label} ({parent.label})" if parent is not None else item.label
        return RelationSelection(
            VIEW,
            key,
            item.level,
            label,
            item.count,
            item.query,
            display_label=self._label_text(item)[0] if item.level == "root" else "",
        )

    def _tooltip_for(self, key: str) -> str:
        toggle = key.startswith(TOGGLE)
        item = self._item(key[len(TOGGLE) :] if toggle else key)
        if item is None:
            return ""
        lines = [f"<b>{html.escape(self._label_text(item)[0])}</b>"]
        if item.level == "artist":
            parent = self._item(item.parent or "")
            if parent is not None:
                lines[0] += f" · {html.escape(parent.label)}"
        elif item.level in {"subgenre", "more"}:
            lines[0] += f" · {html.escape(item.family)}"
        if item.count:
            lines.append(counted(item.count, "tracks"))
        if item.folded:
            lines.append(
                html.escape(", ".join(item.folded[:8])) + (" …" if len(item.folded) > 8 else "")
            )
        if item.children:
            state = (
                words.GRELATIONS_TREE_CLOSE()
                if item.key not in self.collapsed()
                else (
                    words.GRELATIONS_TREE_SHOW_ARTISTS(n=len(item.children))
                    if item.level == "subgenre"
                    else words.GRELATIONS_TREE_SHOW_SUBGENRES(n=len(item.children))
                )
            )
            lines.append(state)
        return "<br>".join(lines)

    def describe(self) -> str:
        plan = self.tree_plan()
        model = self._model
        if plan is None or model is None:
            return ""
        families = sum(1 for item in model.items.values() if item.level == "family")
        mode = (
            words.GRELATIONS_TREE_MODE_TIDY()
            if plan.mode == "tidy"
            else words.GRELATIONS_TREE_MODE_RADIAL()
        )
        return words.GRELATIONS_TREE_SPOKEN(mode=mode, number=families, count=len(plan.visible) - 1)

    def note(self) -> str:
        if self._mode == "radial" and self._hidden_labels:
            return words.GRELATIONS_TREE_HIDDEN(n=self._hidden_labels)
        return ""

    def folded_counts(self) -> dict[str, int]:
        """Folded marks by ID, for localized display with the original table sort values."""
        model = self._model
        if model is None:
            return {}
        return {key: len(item.folded) for key, item in model.items.items() if item.level == "more"}

    def table(self) -> tuple[list[str], list[list[object]], list[str]]:
        model = self._model
        if model is None:
            return [], [], []
        headers = ["Family", "Subgenre", "Artist", "Tracks"]
        rows: list[list[object]] = []
        keys: list[str] = []

        def walk(key: str) -> None:
            item = model.items[key]
            if item.level == "family":
                rows.append([item.label, "", "", item.count])
            elif item.level in {"subgenre", "more"}:
                rows.append([item.family, item.label, "", item.count])
            elif item.level == "artist":
                parent = model.items[item.parent or ROOT]
                rows.append([item.family, parent.label, item.label, item.count])
            if item.level != "root":
                keys.append(key)
            for child in item.children:
                walk(child)

        walk(ROOT)
        return headers, rows, keys

    def select_key(self, key: str | None) -> bool:
        """Select ``key``, opening its ancestors first when it is hidden."""

        if key is not None and key not in self._marks and self._model is not None:
            item = self._model.items.get(key)
            if item is not None:
                opened = set(self.collapsed())
                parent = item.parent
                changed = False
                while parent is not None:
                    if parent in opened:
                        opened.discard(parent)
                        changed = True
                    parent = self._model.items[parent].parent
                if changed:
                    self.set_collapsed(frozenset(opened))
        return super().select_key(key)

    # ---- painting -------------------------------------------------------------------------------
    def _colour_for(self, theme: str, item: TreeItem) -> object:
        return family_qcolour(theme, item.slot) if item.slot >= 0 else other_qcolour(theme)

    def _paint(self, painter: QPainter, theme: str) -> None:
        layout = self.tree_layout()
        if layout is None:
            return
        plan = layout.plan
        items = layout.model.items
        emphasis = self.emphasis()
        visible = QRectF(self.rect()).adjusted(-200, -60, 200, 60)
        # Links: curves from parent to child in the child's family colour, recessive.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for parent, child in plan.links:
            a, b = self._points.get(parent), self._points.get(child)
            item = items.get(child)
            if a is None or b is None or item is None:
                continue
            if not (visible.contains(a) or visible.contains(b)):
                continue
            faded = self.faded(child, emphasis)
            alpha = STYLE.tree_link_opacity * (self.fade() if faded else 1.0)
            base = (
                family_qcolour(theme, item.slot, alpha)
                if item.slot >= 0
                else other_qcolour(theme, alpha)
            )
            painter.setPen(QPen(base, STYLE.tree_link_width))
            path = QPainterPath(a)
            if plan.mode == "tidy":
                middle = (a.x() + b.x()) / 2
                path.cubicTo(QPointF(middle, a.y()), QPointF(middle, b.y()), b)
            else:
                centre = QPointF(self.width() / 2, self.height() / 2) + self._pan
                # Radial links bend through the parent's ring, like a radial tidy tree.
                pa = a - centre
                pb = b - centre
                ra = math.hypot(pa.x(), pa.y())
                rb = math.hypot(pb.x(), pb.y())
                mid = (ra + rb) / 2
                if rb > 0:
                    control_b = centre + pb * (mid / rb)
                    control_a = centre + pb * (ra / rb) if ra > 0 else a
                    path.cubicTo(control_a, control_b, b)
                else:
                    path.lineTo(b)
            painter.drawPath(path)
        # Nodes, with a plus or minus sign on those that open.
        surface = colour(theme, "surface")
        for key in plan.visible:
            point = self._points.get(key)
            radius = self._radii.get(key)
            item = items.get(key)
            if point is None or radius is None or item is None or not visible.contains(point):
                continue
            faded = self.faded(key, emphasis)
            if key == ROOT:
                painter.setPen(QPen(surface, 1.5))
                painter.setBrush(colour(theme, "text2", 0.4 if faded else 1.0))
                painter.drawEllipse(point, radius, radius)
            else:
                circle = QPainterPath()
                circle.addEllipse(point, radius, radius)
                family_fill(
                    painter,
                    circle,
                    theme,
                    item.slot,
                    alpha=self.fade() if faded else 1.0,
                    pattern=not item.children,
                    min_px=2 * MIN_PATTERN_RADIUS,
                )
                painter.setPen(QPen(surface, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(point, radius, radius)
            if item.children and key != ROOT:
                painter.setPen(QPen(colour(theme, "surface"), 1.6))
                arm = max(2.5, radius * 0.5)
                painter.drawLine(
                    QPointF(point.x() - arm, point.y()), QPointF(point.x() + arm, point.y())
                )
                if key in plan.collapsed:
                    painter.drawLine(
                        QPointF(point.x(), point.y() - arm), QPointF(point.x(), point.y() + arm)
                    )
        self._paint_labels(painter, theme, plan, emphasis)
        if self._selected is not None and self._selected in self._marks:
            mark = self._marks[self._selected]
            if plan.mode == "tidy":
                paint_selection(painter, mark.bounds, theme)
            else:
                paint_selection(painter, mark.path, theme)

    def _paint_labels(
        self,
        painter: QPainter,
        theme: str,
        plan: TreePlan,
        emphasis: set[str] | None,
    ) -> None:
        caption = caption_font(self.font())
        bold = strong_font(caption)
        metrics = QFontMetricsF(caption)
        focal = self.focal_key()
        focal = focal[len(TOGGLE) :] if focal is not None and focal.startswith(TOGGLE) else focal
        extra: dict[str, QRectF] = {}
        if emphasis is not None and plan.mode == "radial":
            for key in emphasis:
                if key in self._label_rects or key == ROOT:
                    continue
                item = self._item(key)
                point = self._points.get(key)
                radius = self._radii.get(key)
                if item is None or point is None or radius is None:
                    continue
                width = metrics.horizontalAdvance(self._label_text(item)[0]) + 12
                extra[key] = QRectF(
                    point.x() + radius + 4,
                    point.y() - metrics.height() / 2,
                    width,
                    metrics.height() + 2,
                )
        for key, rect in {**self._label_rects, **extra}.items():
            item = self._item(key)
            if item is None or not QRectF(self.rect()).intersects(rect):
                continue
            faded = self.faded(key, emphasis)
            alpha = STYLE.fade_text_opacity if faded else 1.0
            name, detail = self._label_text(item)
            strong = item.level in {"family", "root"} or key == focal
            font = bold if strong else caption
            font_metrics = QFontMetricsF(font)
            if plan.mode == "radial" and key in self._label_angles and key not in extra:
                self._radial_text(painter, theme, key, name, detail, font, alpha)
                continue
            if plan.mode == "radial" or key in extra:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(
                    colour(theme, "surface", STYLE.pill_opacity * (0.5 if faded else 1.0))
                )
                painter.drawRoundedRect(rect, 4, 4)
                painter.setFont(font)
                painter.setPen(colour(theme, "text", alpha))
                if viewing_draft():
                    name = font_metrics.elidedText(
                        name, Qt.TextElideMode.ElideRight, max(0.0, rect.width() - 4)
                    )
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)
                continue
            painter.setFont(font)
            on_left = plan.mode == "tidy" and self._opens_left(key, plan)
            room = rect.width() - 6
            detail_width = metrics.horizontalAdvance(detail) if detail else 0.0
            gap = metrics.horizontalAdvance("  ") if detail else 0.0
            shown = font_metrics.elidedText(
                name, Qt.TextElideMode.ElideRight, max(10.0, room - detail_width - gap)
            )
            painter.setPen(colour(theme, "text" if item.level != "more" else "text2", alpha))
            name_width = font_metrics.horizontalAdvance(shown)
            used = name_width + (gap + detail_width if detail else 0.0)
            x = rect.right() - 3 - used if on_left else rect.x()
            painter.drawText(
                QRectF(x, rect.y(), name_width + 2, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                shown,
            )
            if detail:
                painter.setFont(caption)
                painter.setPen(colour(theme, "muted", alpha))
                painter.drawText(
                    QRectF(x + name_width + gap, rect.y(), detail_width + 2, rect.height()),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    detail,
                )

    def _radial_text(
        self,
        painter: QPainter,
        theme: str,
        key: str,
        name: str,
        detail: str,
        font: object,
        alpha: float,
    ) -> None:
        from PySide6.QtGui import QFont

        point = self._points.get(key)
        radius = self._radii.get(key)
        if point is None or radius is None:
            return
        angle = self._label_angles[key]
        offset = radius + 4
        qfont = font if isinstance(font, QFont) else self.font()
        metrics = QFontMetricsF(qfont)
        text = f"{name}  {detail}" if detail else name
        room = self._label_widths.get(key, 160.0)
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
        width = metrics.horizontalAdvance(shown)
        painter.save()
        painter.translate(point)
        flip = math.pi < angle % (2 * math.pi) < 2 * math.pi
        painter.rotate(math.degrees(angle) - 90 + (180 if flip else 0))
        painter.setFont(qfont)
        painter.setPen(colour(theme, "text", alpha))
        baseline = (metrics.ascent() - metrics.descent()) / 2
        if flip:
            painter.drawText(QPointF(-offset - width, baseline), shown)
        else:
            painter.drawText(QPointF(offset, baseline), shown)
        painter.restore()


__all__ = ["TOGGLE", "TaxonomyTreeView", "TreeLayout"]
