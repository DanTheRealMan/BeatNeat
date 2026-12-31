"""The decade sankey: how the library's genre families flow from decade to decade.

One column per decade; each family is a bar as tall as the artists (or albums) whose main family
it was in that decade, in the family's colour. A ribbon joins two decades' bars for the artists
whose main family was the first in one decade and the second in the next: a ribbon that stays
level is artists who kept their family, a ribbon that crosses is artists who moved. Ribbons fade
from the first family's colour to the second's. Families too small to read in a decade are
folded into "Other families" and the thinnest ribbons are left out of the picture (the table
lists every one); the families keep the fixed family order in every decade.

Hover a bar or ribbon for its numbers and top artists; click it to select its tracks.
"""

from __future__ import annotations

import html
from collections import defaultdict
from collections.abc import Callable, Hashable
from typing import Final

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetricsF,
    QHelpEvent,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
)
from PySide6.QtWidgets import QToolTip, QWidget

from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.genre_palette import OTHER_SLOT, family_slots
from beatneat.ui.genre_relations.base import (
    LayoutKey,
    LayoutWork,
    RelationView,
    mark_from_path,
    mark_from_rect,
)
from beatneat.ui.genre_relations.models import (
    RelationSelection,
    SankeyData,
    counted,
    decade_name,
    unit_name,
)
from beatneat.ui.genre_relations.sankey_layout import (
    OTHER_FAMILIES,
    PlanFlow,
    PlanNode,
    Ribbon,
    SankeyGeometry,
    SankeyPlan,
    flow_key,
    node_key,
    place_sankey,
    plan_sankey,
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

VIEW: Final = "sankey"


def ribbon_path(ribbon: Ribbon) -> QPainterPath:
    x0, y0, x1, y1, thickness = ribbon.x0, ribbon.y0, ribbon.x1, ribbon.y1, ribbon.thickness
    middle = (x0 + x1) / 2
    path = QPainterPath(QPointF(x0, y0))
    path.cubicTo(QPointF(middle, y0), QPointF(middle, y1), QPointF(x1, y1))
    path.lineTo(QPointF(x1, y1 + thickness))
    path.cubicTo(
        QPointF(middle, y1 + thickness),
        QPointF(middle, y0 + thickness),
        QPointF(x0, y0 + thickness),
    )
    path.closeSubpath()
    return path


type RibbonSpec = tuple[tuple[float, float, float, float, float], int, int]


def render_ribbons(width: int, height: int, ratio: float, specs: list[RibbonSpec]) -> QImage:
    """The ribbons as one image (any thread: painting a QImage is thread-safe). Each spec is a
    ribbon's ends and thickness in pixels and its two colours as ARGB."""

    image = QImage(
        max(1, round(width * ratio)),
        max(1, round(height * ratio)),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    for (x0, y0, x1, y1, thickness), start, end in specs:
        gradient = QLinearGradient(x0, 0, x1, 0)
        gradient.setColorAt(0.0, QColor.fromRgba(start))
        gradient.setColorAt(1.0, QColor.fromRgba(end))
        painter.setBrush(QBrush(gradient))
        painter.drawPath(ribbon_path(Ribbon("", x0, y0, x1, y1, thickness)))
    painter.end()
    return image


class GenreSankeyView(RelationView):
    """See the module. ``set_data`` takes a ``SankeyData`` (artists or albums)."""

    VIEW = VIEW
    TITLE = words.GRELATIONS_TITLE_SANKEY
    EMPTY_TEXT = words.GRELATIONS_EMPTY_FLOW

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data: SankeyData | None = None
        self._geometry: SankeyGeometry | None = None
        self._paths: dict[str, QPainterPath] = {}
        self._slots: dict[str, int] = {}
        self._flows_of: dict[str, list[str]] = {}
        self._node_by_key: dict[str, PlanNode] = {}
        self._flow_by_key: dict[str, PlanFlow] = {}
        self._incoming: dict[str, list[PlanFlow]] = {}
        self._outgoing: dict[str, list[PlanFlow]] = {}
        self._changes_only = False

    # ---- data -----------------------------------------------------------------------------------
    def set_data(self, data: SankeyData | None) -> None:
        if data is not None and data is self._data and self._plan is not None:
            return
        self._reset_figure()
        self._data = data
        self._request_layout()

    def data(self) -> SankeyData | None:
        return self._data

    def set_changes_only(self, changes_only: bool) -> None:
        """Draw only the ribbons of members who changed family (the level ones are hidden)."""

        if changes_only != self._changes_only:
            self._changes_only = changes_only
            if changes_only:
                self._invalidate_picks(
                    frozenset(key for key, flow in self._flow_by_key.items() if flow.stayed)
                )
            self._rebuild()

    def changes_only(self) -> bool:
        return self._changes_only

    def _drawn(self, flow: PlanFlow) -> bool:
        return not (self._changes_only and flow.stayed)

    def sankey_plan(self) -> SankeyPlan | None:
        return self._plan if isinstance(self._plan, SankeyPlan) else None

    def geometry_now(self) -> SankeyGeometry | None:
        return self._geometry

    def _layout_job(self) -> tuple[LayoutKey, LayoutWork] | None:
        data = self._data
        if data is None or not data.nodes:
            return None
        key: LayoutKey = (VIEW, data.version, data.unit, len(data.nodes), len(data.flows))
        return key, lambda: plan_sankey(data)

    def _on_plan(self, plan: object) -> None:
        if not isinstance(plan, SankeyPlan):
            return
        self._slots = family_slots(plan.families, plan.neutral)
        self._node_by_key = dict(plan.nodes)
        self._flow_by_key = {flow.key: flow for flow in (*plan.flows, *plan.hidden)}
        self._index_folded_rows(plan)
        flows_of: dict[str, list[str]] = defaultdict(list)
        for flow in plan.flows:
            flows_of[flow.source].append(flow.key)
            flows_of[flow.target].append(flow.key)
        self._flows_of = dict(flows_of)
        incoming: dict[str, list[PlanFlow]] = defaultdict(list)
        outgoing: dict[str, list[PlanFlow]] = defaultdict(list)
        for flow in (*plan.flows, *plan.hidden):
            incoming[flow.target].append(flow)
            outgoing[flow.source].append(flow)
        for flows in (*incoming.values(), *outgoing.values()):
            flows.sort(key=lambda flow: (-flow.count, flow.key))
        self._incoming = dict(incoming)
        self._outgoing = dict(outgoing)

    def _index_folded_rows(self, plan: SankeyPlan) -> None:
        """Keep each original table row selectable alongside the drawing's grouped marks."""

        data = self._data
        if data is None:
            return
        columns = {decade: index for index, decade in enumerate(plan.decades)}
        for node in data.nodes:
            key = node_key(node.decade, node.family)
            if key not in self._node_by_key and node.decade in columns:
                self._node_by_key[key] = PlanNode(
                    key,
                    columns[node.decade],
                    node.decade,
                    node.family,
                    node.count,
                    node.tracks,
                    node.query,
                    node.top_members,
                )
        for flow in data.flows:
            source = node_key(flow.source_decade, flow.source_family)
            target = node_key(flow.target_decade, flow.target_family)
            if source not in self._node_by_key or target not in self._node_by_key:
                continue
            key = flow_key(source, target)
            if key not in self._flow_by_key:
                self._flow_by_key[key] = PlanFlow(
                    key,
                    source,
                    target,
                    flow.count,
                    flow.tracks,
                    flow.query,
                    flow.top_members,
                    stayed=flow.source_family == flow.target_family,
                )

    def _slot(self, family: str) -> int:
        return OTHER_SLOT if family == OTHER_FAMILIES else self._slots.get(family, OTHER_SLOT)

    def _build(self) -> None:
        plan = self.sankey_plan()
        if plan is None:
            return
        metrics = QFontMetricsF(caption_font(self.font()))
        geometry = place_sankey(
            plan,
            float(self.width()),
            float(self.height()),
            line_height=metrics.height(),
            text_width=metrics.horizontalAdvance,
            node_width=STYLE.sankey_node_width,
            gap=STYLE.sankey_node_gap,
        )
        self._geometry = geometry
        self._paths = {}
        for ribbon in geometry.ribbons:
            path = ribbon_path(ribbon)
            self._paths[ribbon.key] = path
            flow = self._flow(ribbon.key)
            if flow is not None and self._drawn(flow):
                self._add_mark(mark_from_path(ribbon.key, path), focusable=False)
        labels = {label.key: label for label in geometry.labels}
        for box in geometry.boxes:
            rect = QRectF(box.x, box.y, box.width, box.height)
            # A short bar is hard to hit: its target is at least 8 px tall and includes its label.
            target = rect.adjusted(
                -3, min(0.0, (rect.height() - 8) / 2), 3, -min(0.0, (rect.height() - 8) / 2)
            )
            label = labels.get(box.key)
            if label is not None:
                target = target.united(QRectF(label.x, label.y, label.width, label.height))
            self._add_mark(mark_from_rect(box.key, target))
        flows = sorted(
            (flow for flow in plan.flows if self._drawn(flow)),
            key=lambda flow: (plan.nodes[flow.source].column, -flow.count, flow.key),
        )
        self._order.extend(flow.key for flow in flows)

    # ---- emphasis, selection and words -----------------------------------------------------------
    def _related(self, key: str) -> set[str]:
        plan = self.sankey_plan()
        if plan is None:
            return {key}
        if key in plan.nodes:
            related = {key, *self._flows_of.get(key, ())}
            for flow_id in self._flows_of.get(key, ()):
                flow = self._flow(flow_id)
                if flow is not None and not self._drawn(flow):
                    continue
                if flow is not None:
                    related.update((flow.source, flow.target))
            return related
        flow = self._flow(key)
        return {key} if flow is None else {key, flow.source, flow.target}

    def _flow(self, key: str) -> PlanFlow | None:
        return self._flow_by_key.get(key)

    def _unit(self) -> str:
        plan = self.sankey_plan()
        return plan.unit if plan is not None else "artists"

    def node_label(self, node: PlanNode) -> str:
        return f"{node.family} in the {node.decade}"

    def flow_label(self, flow: PlanFlow) -> str:
        source, target = self._node_by_key[flow.source], self._node_by_key[flow.target]
        if flow.stayed:
            return f"{source.family}, {source.decade} to {target.decade}"
        return f"{source.family} ({source.decade}) to {target.family} ({target.decade})"

    def _display_flow(self, flow: PlanFlow) -> str:
        source, target = self._node_by_key[flow.source], self._node_by_key[flow.target]
        start, end = decade_name(source.decade), decade_name(target.decade)
        if flow.stayed:
            return words.GRELATIONS_FLOW_STAY(family=source.caption, start=start, end=end)
        return words.GRELATIONS_FLOW_MOVE(
            source=source.caption, start=start, target=target.caption, end=end
        )

    def _share_line(self, flows: list[PlanFlow], total: int, *, by_source: bool) -> str:
        plan = self.sankey_plan()
        if plan is None or not flows or total <= 0:
            return ""
        parts = []
        for flow in flows[:4]:
            node = plan.nodes[flow.source if by_source else flow.target]
            parts.append(f"{node.caption} {round(100 * flow.count / total):d}%")
        more = " …" if len(flows) > 4 else ""
        return ", ".join(parts) + more

    def node_details(self, node: PlanNode) -> tuple[str, ...]:
        """The bar in words: where its members came from and where they went."""

        plan = self.sankey_plan()
        if plan is None:
            return ()
        unit = self._unit()
        lines = [f"{counted(node.count, unit)} · {counted(node.tracks, 'tracks')}"]
        incoming = self._incoming.get(node.key, [])
        if node.column > 0 and node.key in plan.nodes:
            came = sum(flow.count for flow in incoming)
            if incoming:
                lines.append(
                    words.GRELATIONS_FLOW_CAME(
                        names=self._share_line(incoming, node.count, by_source=True)
                    )
                )
            fresh = max(0, node.count - came)
            if fresh:
                lines.append(words.GRELATIONS_FLOW_NEW(members=counted(fresh, unit)))
        outgoing = self._outgoing.get(node.key, [])
        if outgoing:
            lines.append(
                words.GRELATIONS_FLOW_WENT(
                    names=self._share_line(outgoing, node.count, by_source=False)
                )
            )
        if node.folded:
            lines.append(words.GRELATIONS_FAMILIES(names=", ".join(node.folded[:8])))
        if node.top_members:
            lines.append(words.GRELATIONS_FLOW_LARGEST(names=", ".join(node.top_members[:5])))
        return tuple(lines)

    def flow_details(self, flow: PlanFlow) -> tuple[str, ...]:
        """The band in words: where its first decade's members went, and its largest members."""

        plan = self.sankey_plan()
        if plan is None:
            return ()
        source = self._node_by_key[flow.source]
        unit = self._unit()
        siblings = self._outgoing.get(flow.source, [])
        went = sum(other.count for other in siblings)
        lines = [f"{counted(flow.count, unit)} · {counted(flow.tracks, 'tracks')}"]
        if siblings:
            lines.append(
                words.GRELATIONS_FLOW_WHERE(
                    family=source.caption,
                    unit=unit_name(unit),
                    decade=decade_name(source.decade),
                    names=self._share_line(siblings, went, by_source=False),
                )
            )
        if flow.top_members:
            lines.append(words.GRELATIONS_FLOW_BAND(names=", ".join(flow.top_members[:5])))
        return tuple(lines)

    def _selection_for(self, key: str) -> RelationSelection | None:
        plan = self.sankey_plan()
        if plan is None:
            return None
        node = self._node_by_key.get(key)
        if node is not None:
            if node.query is None:
                return None
            return RelationSelection(
                VIEW,
                key,
                "node",
                self.node_label(node),
                node.tracks,
                node.query,
                approximate=True,
                level="tracks",
                details=self.node_details(node),
                display_label=words.GRELATIONS_FLOW_NODE(
                    family=node.caption, decade=decade_name(node.decade)
                ),
            )
        flow = self._flow(key)
        if flow is None or flow.query is None or not self._drawn(flow):
            return None
        return RelationSelection(
            VIEW,
            key,
            "flow",
            self.flow_label(flow),
            flow.tracks,
            flow.query,
            level=plan.level,
            details=self.flow_details(flow),
            display_label=self._display_flow(flow),
        )

    def _tooltip_for(self, key: str) -> str:
        plan = self.sankey_plan()
        if plan is None:
            return ""
        unit = self._unit()
        node = plan.nodes.get(key)
        if node is not None:
            lines = [
                words.GRELATIONS_FLOW_NODE(
                    family=f"<b>{html.escape(node.caption)}</b>",
                    decade=html.escape(decade_name(node.decade)),
                )
            ]
            lines.extend(html.escape(line) for line in self.node_details(node))
            return "<br>".join(lines)
        flow = self._flow(key)
        if flow is None:
            return ""
        source, target = self._node_by_key[flow.source], self._node_by_key[flow.target]
        family = html.escape(source.caption)
        if not flow.stayed:
            family = words.GRELATIONS_FLOW_INTO(source=family, target=html.escape(target.caption))
        head = words.GRELATIONS_FLOW_STAY(
            family=f"<b>{family}</b>",
            start=html.escape(decade_name(source.decade)),
            end=html.escape(decade_name(target.decade)),
        )
        movement = words.GRELATIONS_FLOW_SAME if flow.stayed else words.GRELATIONS_FLOW_CHANGED
        detail = movement(members=counted(flow.count, unit))
        lines = [head, f"{detail} · {counted(flow.tracks, 'tracks')}"]
        if flow.top_members:
            lines.append(
                words.GRELATIONS_FLOW_FIRST(names=html.escape(", ".join(flow.top_members[:5])))
            )
        return "<br>".join(lines)

    def describe(self) -> str:
        plan = self.sankey_plan()
        if plan is None:
            return ""
        unit = self._unit()
        moves = [flow for flow in plan.flows if not flow.stayed]
        text = words.GRELATIONS_FLOW_SPOKEN(
            number=len(plan.decades),
            count=len({node.family for node in plan.nodes.values()}),
            total=len(plan.flows),
        )
        if moves:
            largest = max(moves, key=lambda flow: (flow.count, flow.key))
            text += " " + words.GRELATIONS_FLOW_BIGGEST(
                move=self._display_flow(largest), members=counted(largest.count, unit)
            )
        return text

    def table(self) -> tuple[list[str], list[list[object]], list[str]]:
        """Include folded and thin flows, respecting the same Changes only filter as the chart."""

        data = self._data
        if data is None:
            return [], [], []
        unit_title = "Artists" if data.unit == "artists" else "Albums"
        headers = [
            "Row",
            "From decade",
            "From family",
            "To decade",
            "To family",
            unit_title,
            "Tracks",
            "Top members",
        ]
        rows: list[list[object]] = []
        keys: list[str] = []
        for node in sorted(data.nodes, key=lambda node: (node.decade, -node.count, node.family)):
            rows.append(
                [
                    "Decade total",
                    node.decade,
                    node.family,
                    "",
                    "",
                    node.count,
                    node.tracks,
                    ", ".join(node.top_members[:3]),
                ]
            )
            keys.append(node_key(node.decade, node.family))
        for flow in sorted(
            data.flows, key=lambda flow: (flow.source_decade, -flow.count, flow.source_family)
        ):
            if self._changes_only and flow.source_family == flow.target_family:
                continue
            rows.append(
                [
                    "Stayed" if flow.source_family == flow.target_family else "Moved",
                    flow.source_decade,
                    flow.source_family,
                    flow.target_decade,
                    flow.target_family,
                    flow.count,
                    flow.tracks,
                    ", ".join(flow.top_members[:3]),
                ]
            )
            keys.append(
                flow_key(
                    node_key(flow.source_decade, flow.source_family),
                    node_key(flow.target_decade, flow.target_family),
                )
            )
        return headers, rows, keys

    def note(self) -> str:
        plan = self.sankey_plan()
        if plan is None:
            return ""
        # A cached plan may have been built under another viewer's catalog.
        note = self._data.note if self._data is not None else plan.note
        parts = [note] if note else []
        if self._changes_only:
            parts.append(words.GRELATIONS_FLOW_ONLY(unit=unit_name(plan.unit)))
        if plan.hidden_flows:
            parts.append(
                words.GRELATIONS_FLOW_HIDDEN(
                    n=plan.hidden_flows, members=counted(plan.hidden_members, plan.unit)
                )
            )
        return " ".join(parts)

    def _layer_job(self) -> tuple[Hashable, Callable[[], QImage]] | None:
        """Every drawn ribbon at its resting strength, painted off the GUI thread."""

        plan = self.sankey_plan()
        geometry = self._geometry
        if plan is None or geometry is None or not geometry.ribbons:
            return None
        theme = self.theme()
        specs: list[RibbonSpec] = []
        for ribbon in sorted(geometry.ribbons, key=lambda ribbon: -ribbon.thickness):
            flow = self._flow(ribbon.key)
            if flow is None or not self._drawn(flow):
                continue
            source, target = plan.nodes[flow.source], plan.nodes[flow.target]
            alpha = STYLE.sankey_ribbon_stay_opacity if flow.stayed else STYLE.sankey_ribbon_opacity
            specs.append(
                (
                    (ribbon.x0, ribbon.y0, ribbon.x1, ribbon.y1, ribbon.thickness),
                    family_qcolour(theme, self._slot(source.family), alpha).rgba(),
                    family_qcolour(theme, self._slot(target.family), alpha).rgba(),
                )
            )
        size = (self.width(), self.height())
        ratio = self.devicePixelRatioF()
        key: Hashable = (self._wanted, size, ratio, theme, self._changes_only, geometry.scale)
        return key, lambda: render_ribbons(size[0], size[1], ratio, specs)

    def _heading_bounds(self, geometry: SankeyGeometry, index: int, line: float) -> QRectF:
        """A translated heading has the space halfway to each neighbouring column."""
        headers = geometry.headers
        centre = headers[index][1]
        left = (headers[index - 1][1] + centre) / 2 if index else 0.0
        right = (
            (headers[index + 1][1] + centre) / 2
            if index + 1 < len(headers)
            else float(self.width())
        )
        return QRectF(left + 1, 4, max(0.0, right - left - 2), line + 2)

    def event(self, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ToolTip
            and isinstance(event, QHelpEvent)
            and viewing_draft()
        ):
            geometry = self._geometry
            plan = self.sankey_plan()
            if geometry is not None and plan is not None:
                line = QFontMetricsF(caption_font(self.font())).height()
                for index, (decade, _centre, total) in enumerate(geometry.headers):
                    area = self._heading_bounds(geometry, index, line).adjusted(0, 0, 0, line)
                    if area.contains(QPointF(event.pos())):
                        text = f"{decade_name(decade)} · {counted(total, plan.unit)}"
                        QToolTip.showText(event.globalPos(), text, self, area.toAlignedRect())
                        return True
        return super().event(event)

    # ---- painting -------------------------------------------------------------------------------
    def _paint(self, painter: QPainter, theme: str) -> None:
        plan = self.sankey_plan()
        geometry = self._geometry
        if plan is None or geometry is None:
            return
        emphasis = self.emphasis()
        caption = caption_font(self.font())
        # Decade headings: the decade and its members; a selected band's two decades in bold.
        metrics = QFontMetricsF(caption)
        width = float(self.width())
        chosen_flow = self._flow(self._selected or "")
        bold_decades = set()
        if chosen_flow is not None:
            bold_decades = {
                self._node_by_key[chosen_flow.source].decade,
                self._node_by_key[chosen_flow.target].decade,
            }
        line = metrics.height()
        draft = viewing_draft()
        headings = QFontMetricsF(strong_font(caption))
        for index, (decade, centre, total) in enumerate(geometry.headers):
            rect = QRectF(centre - 70, 4, 140, line + 2)
            align = Qt.AlignmentFlag.AlignHCenter
            title = decade_name(decade)
            members = counted(total, plan.unit)
            if draft:
                rect = self._heading_bounds(geometry, index, line)
                # Some languages put the word for decade first. Keep the distinguishing
                # number on narrow charts. Hover still gives both full lines.
                if (
                    decade.endswith("s")
                    and decade[:-1].isdigit()
                    and headings.horizontalAdvance(title) > rect.width()
                ):
                    title = decade[:-1]
                if metrics.horizontalAdvance(members) > rect.width():
                    members = display_number(total)
                title = headings.elidedText(title, Qt.TextElideMode.ElideRight, rect.width())
                members = metrics.elidedText(members, Qt.TextElideMode.ElideRight, rect.width())
            elif centre - 70 < 0:
                rect.moveLeft(0)
                align = Qt.AlignmentFlag.AlignLeft
            elif centre + 70 > width:
                rect.moveRight(width)
                align = Qt.AlignmentFlag.AlignRight
            strong = decade in bold_decades
            painter.setFont(strong_font(caption))
            painter.setPen(colour(theme, "text" if strong else "text2"))
            painter.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter, title)
            painter.setFont(caption)
            painter.setPen(colour(theme, "muted"))
            painter.drawText(
                rect.translated(0, line),
                align | Qt.AlignmentFlag.AlignVCenter,
                members,
            )
        # Every ribbon comes from the image painted off the GUI thread (faded while a mark is in
        # focus); the focal mark's ribbons are painted again on top, stronger.
        layer = self.layer_image()
        if layer is not None:
            painter.save()
            painter.setOpacity(self.fade() if emphasis is not None else 1.0)
            painter.drawImage(QPointF(0, 0), layer)
            painter.restore()
        painter.setPen(Qt.PenStyle.NoPen)
        if emphasis is not None and self.focal_key() is not None:
            for ribbon in sorted(geometry.ribbons, key=lambda ribbon: -ribbon.thickness):
                flow = self._flow(ribbon.key)
                if flow is None or not self._drawn(flow) or ribbon.key not in emphasis:
                    continue
                source, target = plan.nodes[flow.source], plan.nodes[flow.target]
                alpha = STYLE.sankey_ribbon_hover_opacity
                gradient = QLinearGradient(ribbon.x0, 0, ribbon.x1, 0)
                gradient.setColorAt(0.0, family_qcolour(theme, self._slot(source.family), alpha))
                gradient.setColorAt(1.0, family_qcolour(theme, self._slot(target.family), alpha))
                painter.setBrush(QBrush(gradient))
                painter.drawPath(self._paths[ribbon.key])
        # Bars.
        for box in geometry.boxes:
            node = plan.nodes[box.key]
            faded = self.faded(box.key, emphasis)
            rect = QRectF(box.x, box.y, box.width, box.height)
            # Each family's colour and pattern (Other: grey with a hatch); never colour alone.
            family_fill(
                painter,
                rect,
                theme,
                self._slot(node.family),
                alpha=self.fade() if faded else 1.0,
                radius=STYLE.sankey_node_radius,
            )
        # Labels on pills, in text colours.
        painter.setFont(caption)
        caption_metrics = QFontMetricsF(caption)
        for label in geometry.labels:
            faded = self.faded(label.key, emphasis)
            rect = QRectF(label.x, label.y, label.width, label.height)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour(theme, "surface", STYLE.pill_opacity * (0.5 if faded else 1.0)))
            painter.drawRoundedRect(rect, 4, 4)
            alpha = STYLE.fade_text_opacity if faded else 1.0
            inner = rect.adjusted(5, 0, -5, 0)
            detail = label.detail
            if draft:
                detail = caption_metrics.elidedText(
                    detail, Qt.TextElideMode.ElideRight, inner.width()
                )
            detail_width = caption_metrics.horizontalAdvance(detail)
            name_room = max(
                0.0, inner.width() - detail_width - caption_metrics.horizontalAdvance(" ")
            )
            name = caption_metrics.elidedText(label.text, Qt.TextElideMode.ElideRight, name_room)
            painter.setPen(colour(theme, "text", alpha))
            painter.drawText(
                inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name
            )
            painter.setPen(colour(theme, "muted", alpha))
            painter.drawText(
                inner, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, detail
            )
        # The selection, outlined (never colour alone).
        if self._selected is not None:
            path = self._paths.get(self._selected)
            chosen = geometry.boxes_by_key.get(self._selected)
            if path is not None:
                paint_selection(painter, path, theme)
            elif chosen is not None:
                paint_selection(
                    painter, QRectF(chosen.x, chosen.y, chosen.width, chosen.height), theme
                )


__all__ = ["GenreSankeyView", "ribbon_path"]
