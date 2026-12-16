"""The Genre Explorer's major and relative-minor key wheel."""

from __future__ import annotations

import html
import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from beatneat.application.genre_history.key_wheel import wheel_marks
from beatneat.application.genre_history.models import KeyWheel, KeyWheelCell, KeyWheelKey
from beatneat.ui.genres_extras import FactGridFigure, heat
from beatneat.ui.genres_time_charts import GenreChart, Pick, PickKey, TableModel, Target
from beatneat.ui.genres_time_style import fill_patterned, theme_of, tokens_of
from beatneat.ui.toast import announce


@dataclass(frozen=True, slots=True, kw_only=True)
class KeyWheelFigure(FactGridFigure):
    wheel: KeyWheel

    @property
    def empty(self) -> bool:
        return not self.wheel.tracks


class KeyWheelChart(GenreChart):
    title = "Key and tempo wheel"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._wheel: KeyWheel | None = None
        self._figure: KeyWheelFigure | None = None
        self._numbers = False
        self._cells: dict[tuple[str, str], KeyWheelCell] = {}
        self._picks: dict[tuple[str, str], Pick] = {}
        self._centre = QPointF()
        self._rings = (0.0, 0.0, 1.0)
        self._paths: list[QPainterPath] = []
        self._largest = 1
        self._details = QWidget(self)
        self._details.setObjectName("genreKeyWheelDetails")
        layout = QVBoxLayout(self._details)
        layout.setContentsMargins(8, 0, 0, 0)
        layout.setSpacing(8)
        self._summary = QLabel()
        self._summary.setObjectName("genreKeyWheelSummary")
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)
        self._heading = QLabel()
        self._heading.setObjectName("genreKeyWheelHeading")
        self._heading.setTextFormat(Qt.TextFormat.PlainText)
        self._heading.setWordWrap(True)
        layout.addWidget(self._heading)
        self._matches = QLabel()
        self._matches.setObjectName("genreKeyWheelMatches")
        self._matches.setWordWrap(True)
        self._matches.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._matches)
        layout.addStretch(1)
        self._details.hide()

    @property
    def figure(self) -> KeyWheelFigure | None:
        return self._figure

    def set_figure(self, figure: KeyWheelFigure | None) -> None:
        self._figure = figure
        wheel = figure.wheel if isinstance(figure, KeyWheelFigure) else None
        self._wheel = wheel
        self._cells = {(cell.key, cell.band): cell for cell in wheel.cells} if wheel else {}
        self._largest = max((cell.tracks for cell in self._cells.values()), default=1)
        self._picks.clear()
        if wheel is not None:
            names = {key.key: key.name for key in wheel.keys}
            bands = dict(wheel.bands)
            for cell in wheel.cells:
                label = f"{names[cell.key]}, {bands[cell.band]}"
                marks = wheel_marks(cell.marks)
                facets = [{**mark.facet().document(), "label": label} for mark in marks]
                drill = None
                if facets:
                    drill = {
                        "kind": "library",
                        "facet": facets[0],
                        "facets": facets,
                        "label": label,
                        "level": "tracks",
                    }
                self._picks[cell.key, cell.band] = Pick(
                    ("fact", "key", cell.key, "tempo", cell.band),
                    label,
                    cell.tracks,
                    drill,
                    marks=marks,
                    detail=f"Wheel number {cell.key}",
                )
        self._figure_changed()
        self._update_details()

    def set_numbers(self, enabled: bool) -> None:
        self._numbers = enabled
        self._update_details()
        self._resized()
        self.update()

    def set_selected_keys(self, keys: frozenset[PickKey]) -> None:
        super().set_selected_keys(keys)
        self._update_details()

    def has_figure(self) -> bool:
        return bool(self._cells)

    def empty_text(self) -> str:
        return "No tracks have both a supported key and tempo in this selection."

    def preferred_height(self) -> int:
        ideal = round(min(515.0, max(320.0, self.width() * 0.55)))
        return max(316, min(ideal, self._available)) if self._available else ideal

    def _display_name(self, key: KeyWheelKey, *, short: bool = False) -> str:
        if self._numbers:
            return key.key
        if not short:
            return key.name
        return key.name.removesuffix(" major").replace(" minor", "m")

    def _update_details(self) -> None:
        wheel = self._wheel
        self._details.setVisible(wheel is not None)
        if wheel is None:
            return
        summary = f"{wheel.tracks:,} tracks with key and tempo"
        summary += "\nSlower tempo bands are closer in."
        self._summary.setText(summary)
        self._summary.setAccessibleName(summary)
        picked = [
            (key, band) for (key, band), pick in self._picks.items() if pick.key in self._selected
        ]
        self._heading.setVisible(len(picked) == 1)
        if len(picked) != 1:
            text = "Select one key and tempo band to see compatible keys."
        else:
            picked_key, band = picked[0]
            keys = {key.key: key for key in wheel.keys}
            key = keys[picked_key]
            heading = f"Mixes well with {self._display_name(key)} ({band})"
            self._heading.setText(heading)
            self._heading.setAccessibleName(heading)
            lines = []
            for match in key.matches:
                cell = self._cells.get((match.key, band))
                label = self._display_name(keys[match.key])
                count = cell.tracks if cell else 0
                tracks = "track" if count == 1 else "tracks"
                reason = match.reason.replace("One step ", "Next key ", 1)
                lines.append(f"{label} · {count:,} {tracks} · {reason}")
            text = "\n".join(lines)
        self._matches.setText(text)
        self._matches.setAccessibleName(text)

    def _centre_at(self, row: int, radius: float) -> QPointF:
        angle = (row % 12) * math.tau / 12 - math.pi / 2
        return QPointF(
            self._centre.x() + radius * math.cos(angle),
            self._centre.y() + radius * math.sin(angle),
        )

    def _outline(self, row: int, low: float, high: float) -> QPainterPath:
        def box(radius: float) -> QRectF:
            return QRectF(
                self._centre.x() - radius,
                self._centre.y() - radius,
                radius * 2,
                radius * 2,
            )

        path = QPainterPath()
        start = 105 - (row % 12) * 30
        path.arcMoveTo(box(high), start)
        path.arcTo(box(high), start, -30)
        path.arcTo(box(low), start - 30, 30)
        path.closeSubpath()
        return path

    def _relayout(self) -> None:
        self._targets = []
        self._paths = []
        wheel = self._wheel
        if wheel is None or self.width() <= 0:
            return
        side_width = min(400, max(216, round(self.width() * 0.50)))
        chart_width = max(120, self.width() - side_width)
        self._details.setGeometry(chart_width, 0, side_width, self.height())
        line = self._line()
        self._centre = QPointF(chart_width / 2, self.height() / 2)
        outer = max(70.0, min(chart_width / 2 - line * 2.25, self.height() / 2 - line * 1.65))
        inner = outer * 0.24
        metrics = QFontMetricsF(self._small_font())
        widest = max(
            metrics.horizontalAdvance(self._display_name(key, short=True)) for key in wheel.keys
        )
        # The diagonal bounds the radial reach even at the oblique positions.
        gap = math.hypot(widest + 2, metrics.height()) + 4
        band_width = (outer - inner - gap) / 8
        major = inner + band_width * 4 + gap
        self._rings = (inner, major, band_width)
        for row, key in enumerate(wheel.keys):
            start = inner if key.side == "A" else major
            for column, (band, _label) in enumerate(wheel.bands):
                low = start + band_width * column
                high = low + band_width
                centre = self._centre_at(row, (low + high) / 2)
                rect = QRectF(centre.x() - 12, centre.y() - 12, 24, 24)
                self._targets.append(
                    Target(
                        self._picks.get((key.key, band)),
                        rect,
                        row=row,
                        column=column,
                        centre=centre,
                    )
                )
                self._paths.append(self._outline(row, low, high))

    def _label_box(self, row: int, key: KeyWheelKey) -> QRectF:
        inner, major, width = self._rings
        metrics = QFontMetricsF(self._small_font())
        radius = (
            (inner + width * 4 + major) / 2
            if key.side == "A"
            else major + width * 4 + self._line() * 0.68
        )
        centre = self._centre_at(row, radius)
        height = metrics.height()
        advance = metrics.horizontalAdvance(self._display_name(key, short=True)) + 2
        return QRectF(centre.x() - advance / 2, centre.y() - height / 2, advance, height)

    def _target_at(self, position: QPointF) -> int | None:
        if not self._targets:
            return None
        delta = position - self._centre
        radius = math.hypot(delta.x(), delta.y())
        inner, major, width = self._rings
        side = 0 if radius < major else 12
        start = inner if side == 0 else major
        if not start <= radius < start + 4 * width:
            return None
        angle = (math.atan2(delta.y(), delta.x()) + math.pi / 2 + math.pi / 12) % math.tau
        row = side + min(11, int(angle / math.tau * 12))
        band = min(3, int((radius - start) / width))
        return row * 4 + band

    def _related(self) -> frozenset[tuple[str, str]]:
        wheel = self._wheel
        if wheel is None:
            return frozenset()
        picked = [
            (key, band) for (key, band), pick in self._picks.items() if pick.key in self._selected
        ]
        if len(picked) != 1:
            return frozenset()
        name, band = picked[0]
        key = next(key for key in wheel.keys if key.key == name)
        return frozenset((match.key, band) for match in key.matches)

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        wheel = self._wheel
        figure = self._figure
        if wheel is None or figure is None:
            return
        surface = QColor(tokens["surface"])
        ink = QColor(tokens["text"])
        colours = self.colours(figure.families)
        related = self._related()
        dimmed = self._dimmed()
        for index, (target, path) in enumerate(zip(self._targets, self._paths, strict=True)):
            key_id = wheel.keys[target.row].key
            band = wheel.bands[target.column][0]
            cell = self._cells.get((key_id, band))
            selected = self._is_selected(target)
            neighbour = (key_id, band) in related
            painter.setOpacity(0.48 if dimmed and not (selected or neighbour) else 1.0)
            colour = heat(tokens, cell.tracks / self._largest) if cell else QColor(tokens["raised"])
            if index == self._hover:
                colour = colour.lighter(115) if surface.lightnessF() < 0.5 else colour.darker(108)
            painter.fillPath(path, colour)
            painter.strokePath(path, QPen(surface, 1.4))
            if cell and cell.families:
                family = cell.families[0].key
                chip = QPainterPath()
                size = min(12.0, max(4.0, self._rings[2] * 0.68))
                chip.addEllipse(target.centre, size * 0.6, size * 0.38)
                fill_patterned(
                    painter,
                    chip,
                    colours.family(family),
                    colours.pattern(family),
                    theme_of(self),
                    self._scale(),
                )
            painter.setOpacity(1.0)
            if selected or neighbour:
                pen = QPen(ink, 2)
                if neighbour:
                    pen.setStyle(Qt.PenStyle.DashLine)
                painter.strokePath(path, pen)
        inner = self._rings[0]
        painter.setFont(self._small_font())
        painter.setPen(QColor(tokens["text2"]))
        for row, key in enumerate(wheel.keys):
            painter.drawText(
                self._label_box(row, key),
                int(Qt.AlignmentFlag.AlignCenter),
                self._display_name(key, short=True),
            )
        for row, label in enumerate(("Major out", "Minor in")):
            painter.drawText(
                QRectF(
                    self._centre.x() - inner,
                    self._centre.y() + (row - 1) * self._line(),
                    2 * inner,
                    self._line(),
                ),
                int(Qt.AlignmentFlag.AlignCenter),
                label,
            )
        painter.setFont(self.font())

    def _focus_words(self) -> str:
        wheel = self._wheel
        if wheel is None or not 0 <= self._focus < len(self._targets):
            return ""
        target = self._targets[self._focus]
        key = wheel.keys[target.row]
        _, tempo = wheel.bands[target.column]
        count = target.pick.tracks if target.pick is not None else 0
        noun = "track" if count == 1 else "tracks"
        return f"{key.name} ({key.key}), {tempo}, {count:,} {noun}."

    def _show_focus_tip(self) -> None:
        super()._show_focus_tip()
        words = self._focus_words()
        if words and self.isVisible():
            self._announce()
            announce(self, words)

    def describe(self) -> str:
        if self._wheel is None:
            return self.empty_text()
        return (
            f"{self._wheel.tracks:,} tracks across major keys outside and relative minors inside. "
            "Arrow keys move among keys and tempo bands. Space selects a cell. "
            f"{self._focus_words()}"
        )

    def tooltip_html(self, index: int) -> str:
        wheel = self._wheel
        if wheel is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        key = wheel.keys[target.row]
        band, label = wheel.bands[target.column]
        cell = self._cells.get((key.key, band))
        lines = [
            f"<b>{cell.tracks if cell else 0:,} tracks</b>",
            html.escape(f"{key.name} ({key.key}), {label}"),
        ]
        if cell:
            lines.extend(
                html.escape(f"{item.share:.0%} {item.label}") for item in cell.families[:4]
            )
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        figure = self._figure
        if figure is None:
            return []
        colours = self.colours(figure.families)
        tokens = tokens_of(self)
        return [
            ("Fewer tracks", heat(tokens, 0.2), False),
            ("More tracks", heat(tokens, 1), False),
            ("Dashed outline · Mixes well with it", QColor(tokens["text"]), True),
            *((label, colours.family(key), False) for key, label in self._shown_families().items()),
        ]

    def legend_patterns(self) -> dict[str, str]:
        figure = self._figure
        if figure is None:
            return {}
        colours = self.colours(figure.families)
        return {
            "Dashed outline · Mixes well with it": "dashed",
            **{label: colours.pattern(key) for key, label in self._shown_families().items()},
        }

    def _shown_families(self) -> dict[str, str]:
        return {
            cell.families[0].key: cell.families[0].label
            for cell in self._cells.values()
            if cell.families
        }

    def table_model(self) -> TableModel:
        wheel = self._wheel
        if wheel is None:
            return TableModel((), (), ())
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for index, key in enumerate(wheel.keys):
            values: list[tuple[str, float | str]] = [(self._display_name(key), float(index))]
            targets: list[Pick | None] = [None]
            for band, _label in wheel.bands:
                pick = self._picks.get((key.key, band))
                count = pick.tracks if pick else 0
                values.append((f"{count:,}", float(count)))
                targets.append(pick)
            rows.append(tuple(values))
            picks.append(tuple(targets))
        headings = (
            "Wheel number" if self._numbers else "Key",
            *(label for _band, label in wheel.bands),
        )
        return TableModel(headings, tuple(rows), tuple(picks))
