"""Names to families: how the Library's genre names become the seven families (0.8.62).

The family map behind every Genre explorer view, and what it does with the long tail
(the design canvas's board N4). Top to bottom:

* two bars, the names and the tracks, split by how the map placed them (an exact match, a
  spelling folded, a word in the name, or not in the map yet), on an ordinal ramp with the
  unplaced part in ``chart_other``; a headline says how much of each is not placed;
* where the placed names go: one row per family with its styles and names, a bar for its names;
* the largest names the map does not place yet, with their tracks and where they count (Other).

A family's row or an unplaced name picks its tracks (the section opens or selects them as for
every chart); the table lists every row of both lists.
"""

from __future__ import annotations

import html
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from beatneat.ui.genres_time_charts import GenreChart, Pick, TableModel, Target
from beatneat.ui.genres_time_models import PLACEMENTS, NamesFigure, share_text
from beatneat.ui.genres_time_style import GEOMETRY, FamilyColours, theme_of, tokens_of

# The ramp of the placements, strongest first; the last (not placed) wears chart_other.
PLACEMENT_TOKENS: Final = ("chart_seq_4", "chart_seq_3", "chart_seq_2", "chart_other")
LOOSE_ROWS: Final = 8


class NamesBoard(GenreChart):
    """The family map's board (see the module)."""

    title = "Names to families"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._figure: NamesFigure | None = None
        self._bars: list[tuple[QRectF, list[tuple[int, QRectF]]]] = []
        self._family_rows: list[QRectF] = []
        self._loose_rows: list[QRectF] = []
        self._headline = QRectF()
        self._families_top = 0.0
        self._loose_top = 0.0

    def set_figure(self, figure: NamesFigure | None) -> None:
        self._figure = figure
        self._figure_changed()

    @property
    def figure(self) -> NamesFigure | None:
        return self._figure

    def has_figure(self) -> bool:
        return self._figure is not None and not self._figure.empty

    def _row(self) -> float:
        return max(GEOMETRY.min_target + 4, self._line() * 1.9)

    def preferred_height(self) -> int:
        figure = self._figure
        line = self._line()
        if figure is None:
            return round(line * 4)
        rows = len(figure.families) + min(LOOSE_ROWS, len(figure.loose))
        return round(line * 2.2 + 2 * (line * 1.6 + 26) + line * 7 + rows * self._row() + 24)

    def _relayout(self) -> None:
        self._targets = []
        self._bars = []
        self._family_rows = []
        self._loose_rows = []
        figure = self._figure
        if figure is None or figure.empty or self.width() <= 0:
            return
        line = self._line()
        width = float(self.width())
        self._headline = QRectF(0, 0, width, line * 2.0)
        top = line * 2.4
        label_width = min(width * 0.22, 180.0)
        for totals in (figure.names, figure.tracks):
            whole = sum(totals) or 1
            bar = QRectF(label_width, top, width - label_width, 22)
            parts: list[tuple[int, QRectF]] = []
            x = bar.left()
            for index, value in enumerate(totals):
                part = bar.width() * value / whole
                parts.append((index, QRectF(x, bar.top(), part, bar.height())))
                x += part
            self._bars.append((bar, parts))
            top += line * 1.6 + 26
        top += line * 1.6  # the placements' legend
        self._families_top = top
        top += line * 1.4
        row = self._row()
        for index, family in enumerate(figure.families):
            rect = QRectF(0, top + index * row, width * 0.55, row)
            self._family_rows.append(rect)
            pick = (
                None
                if not family.tracks
                else Pick(
                    ("family", family.family),
                    family.label,
                    family.tracks,
                    family.drill,
                    marks=() if family.mark is None else (family.mark,),
                )
            )
            self._targets.append(Target(pick, rect, row=0, column=index, centre=rect.center()))
        top += len(figure.families) * row + line * 0.8
        self._loose_top = top
        top += line * 2.6
        for index, loose in enumerate(figure.loose[:LOOSE_ROWS]):
            rect = QRectF(0, top + index * row, width, row)
            self._loose_rows.append(rect)
            pick = (
                None
                if not loose.tracks or (loose.mark is None and loose.drill is None)
                else Pick(
                    ("name", loose.key or loose.text),
                    loose.text,
                    loose.tracks,
                    loose.drill,
                    marks=() if loose.mark is None else (loose.mark,),
                )
            )
            self._targets.append(Target(pick, rect, row=1, column=index, centre=rect.center()))

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        metrics = self._metrics()
        line = metrics.height()
        width = float(self.width())
        names_share = figure.names[-1] / figure.total_names if figure.total_names else 0.0
        tracks_share = figure.tracks[-1] / figure.total_tracks if figure.total_tracks else 0.0
        headline = QFont(self.font())
        headline.setWeight(QFont.Weight.DemiBold)
        headline.setPointSizeF(self.font().pointSizeF() * 1.15)
        painter.setFont(headline)
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(
            self._headline,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            f"{share_text(names_share)} of the names, {share_text(tracks_share)} of the tracks "
            "are not in the family map yet.",
        )
        painter.setFont(self.font())
        # The two bars.
        small = self._small_font()
        for (bar, parts), totals, noun in zip(
            self._bars, (figure.names, figure.tracks), ("names", "tracks"), strict=True
        ):
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(0, bar.top() - 2, bar.left() - 10, bar.height() + 4),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                f"{sum(totals):,} {noun}",
            )
            for index, rect in parts:
                if rect.width() <= 0:
                    continue
                path = QPainterPath()
                path.addRect(rect.adjusted(0, 0, -1, 0))
                colour = QColor(tokens[PLACEMENT_TOKENS[index]])
                painter.fillPath(path, colour)
            painter.setFont(small)
            painter.setPen(QColor(tokens["muted"]))
            x = bar.left()
            whole = sum(totals) or 1
            for index, value in enumerate(totals):
                text = f"{value:,} · {share_text(value / whole)}"
                rect = parts[index][1]
                painter.drawText(
                    QRectF(x, bar.bottom() + 2, max(rect.width(), 10), line),
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
                    QFontMetricsF(small).elidedText(
                        text, Qt.TextElideMode.ElideRight, max(rect.width() - 4, 0)
                    ),
                )
                x += rect.width()
            painter.setFont(self.font())
        # The placements' legend.
        legend_top = self._bars[-1][0].bottom() + line * 1.2
        x = 0.0
        for index, (_key, label) in enumerate(PLACEMENTS):
            painter.fillRect(
                QRectF(x, legend_top + line / 2 - 5, 12, 10),
                QColor(tokens[PLACEMENT_TOKENS[index]]),
            )
            painter.setPen(QColor(tokens["text2"]))
            advance = metrics.horizontalAdvance(label)
            painter.drawText(
                QRectF(x + 18, legend_top, advance + 4, line),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                label,
            )
            x += advance + 40
        # Where the placed names go.
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        painter.setFont(bold)
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(
            QRectF(0, self._families_top, width, line * 1.3),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "Where the placed names go",
        )
        painter.setFont(self.font())
        colours = FamilyColours(figure.family_order, theme_of(self))
        most = max((family.names for family in figure.families), default=1) or 1
        for index, (family, rect) in enumerate(
            zip(figure.families, self._family_rows, strict=True)
        ):
            target = self._targets[index]
            if index == self._hover:
                painter.fillRect(rect, QColor(tokens["raised"]))
            colour = colours.family(family.family)
            painter.fillRect(QRectF(rect.left() + 2, rect.center().y() - 5, 10, 10), colour)
            name_width = rect.width() * 0.32
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(rect.left() + 18, rect.top(), name_width - 18, rect.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(family.label, Qt.TextElideMode.ElideRight, name_width - 20),
            )
            bar_width = rect.width() * 0.36
            filled = bar_width * family.names / most
            bar_rect = QRectF(rect.left() + name_width, rect.center().y() - 5, filled, 10)
            path = QPainterPath()
            path.addRoundedRect(bar_rect, 2, 2)
            painter.fillPath(path, colour)
            painter.setPen(QColor(tokens["muted"]))
            painter.drawText(
                QRectF(
                    rect.left() + name_width + bar_width + 10,
                    rect.top(),
                    rect.width(),
                    rect.height(),
                ),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                f"{family.styles:,} styles · {family.names:,} names",
            )
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect.adjusted(1, 1, -1, -1))
        # The largest names not placed.
        painter.setFont(bold)
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(
            QRectF(0, self._loose_top, width, line * 1.3),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "Largest names not in the family map",
        )
        painter.setFont(small)
        painter.setPen(QColor(tokens["muted"]))
        headings = QRectF(0, self._loose_top + line * 1.3, width, line * 1.2)
        painter.drawText(
            headings.adjusted(4, 0, 0, 0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "Name in your tags",
        )
        painter.drawText(
            QRectF(width * 0.45, headings.top(), width * 0.15, headings.height()),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            "Tracks",
        )
        painter.drawText(
            QRectF(width * 0.65, headings.top(), width * 0.35, headings.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "Counts in",
        )
        painter.setFont(self.font())
        offset = len(figure.families)
        for index, (loose, rect) in enumerate(zip(figure.loose, self._loose_rows, strict=False)):
            target = self._targets[offset + index]
            if offset + index == self._hover:
                painter.fillRect(rect, QColor(tokens["raised"]))
            painter.setPen(QColor(tokens["line"]))
            painter.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.top()))
            painter.setPen(QColor(tokens["text"]))
            painter.drawText(
                rect.adjusted(4, 0, -width * 0.56, 0),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(loose.text, Qt.TextElideMode.ElideRight, width * 0.42),
            )
            painter.drawText(
                QRectF(width * 0.45, rect.top(), width * 0.15, rect.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                f"{loose.tracks:,}",
            )
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(width * 0.65, rect.top(), width * 0.35, rect.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                loose.counts_in,
            )
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect.adjusted(1, 1, -1, -1))
        if figure.note:
            painter.setFont(small)
            painter.setPen(QColor(tokens["muted"]))
            bottom = (
                self._loose_rows[-1].bottom() if self._loose_rows else self._loose_top + line * 3
            )
            painter.drawText(
                QRectF(0, bottom + 6, width, line * 2),
                int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
                figure.note,
            )

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        if target.row == 0:
            family = figure.families[target.column]
            lines = [
                f"<b>{family.tracks:,} tracks</b>",
                html.escape(family.label),
                html.escape(f"{family.styles:,} styles · {family.names:,} names in your tags"),
            ]
        else:
            loose = figure.loose[target.column]
            lines = [
                f"<b>{loose.tracks:,} tracks</b>",
                html.escape(loose.text),
                html.escape(f"Not in the family map yet: counts in {loose.counts_in}"),
            ]
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(f"Selected ({len(self._selected):,} in all)"))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        # The board draws its own key under its bars.
        return []

    def placement_entries(self) -> list[tuple[str, QColor, bool]]:
        tokens = tokens_of(self)
        return [
            (label, QColor(tokens[PLACEMENT_TOKENS[index]]), False)
            for index, (_key, label) in enumerate(PLACEMENTS)
        ]

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        parts = [
            f"{figure.total_names:,} genre names on {figure.total_tracks:,} tracks.",
            *(
                f"{label}: {names:,} names, {tracks:,} tracks."
                for (_key, label), names, tracks in zip(
                    PLACEMENTS, figure.names, figure.tracks, strict=True
                )
            ),
        ]
        parts.extend(
            f"{family.label}: {family.styles:,} styles, {family.names:,} names."
            for family in figure.families
        )
        return " ".join(parts)

    def table_model(self) -> TableModel:
        figure = self._figure
        if figure is None:
            return TableModel((), (), ())
        rows: list[tuple[tuple[str, float | str], ...]] = []
        picks: list[tuple[Pick | None, ...]] = []
        for target in self._targets:
            if target.row == 0:
                family = figure.families[target.column]
                rows.append(
                    (
                        (family.label, family.label.casefold()),
                        ("Family", "family"),
                        (f"{family.styles:,}", float(family.styles)),
                        (f"{family.names:,}", float(family.names)),
                        (f"{family.tracks:,}", float(family.tracks)),
                    )
                )
            else:
                loose = figure.loose[target.column]
                rows.append(
                    (
                        (loose.text, (loose.key or loose.text).casefold()),
                        (f"Not in the map (counts in {loose.counts_in})", "zz"),
                        ("", 0.0),
                        ("1", 1.0),
                        (f"{loose.tracks:,}", float(loose.tracks)),
                    )
                )
            picks.append((target.pick, None, None, None, target.pick))
        return TableModel(
            ("Name", "What it is", "Styles", "Names", "Tracks"), tuple(rows), tuple(picks)
        )


__all__ = ["LOOSE_ROWS", "PLACEMENT_TOKENS", "NamesBoard"]
