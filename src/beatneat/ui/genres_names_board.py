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

from beatneat.messages import display_number
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_time_charts import GenreChart, Pick, TableModel, Target
from beatneat.ui.genres_time_models import PLACEMENTS, NamesFigure, share_text, short_name
from beatneat.ui.genres_time_style import GEOMETRY, FamilyColours, theme_of, tokens_of

# The ramp of the placements, strongest first; the last (not placed) wears chart_other.
PLACEMENT_TOKENS: Final = ("chart_seq_4", "chart_seq_3", "chart_seq_2", "chart_other")
LOOSE_ROWS: Final = 8
_PLACEMENT_LABELS: Final = {
    "exact": msg.GBOARDS_EXACT,
    "folded": msg.GBOARDS_FOLDED,
    "word": msg.GBOARDS_WORD,
    "none": msg.GBOARDS_NONE,
}
_LEFT: Final = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
_RIGHT: Final = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
_WRAP: Final = _LEFT | int(Qt.TextFlag.TextWordWrap)


class NamesBoard(GenreChart):
    """The family map's board (see the module)."""

    title = msg.GBOARDS_TITLE.text

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = msg.GBOARDS_TITLE()
        self._legend: list[tuple[QRectF, str]] = []
        self._captions: list[tuple[QRectF, str]] = []
        self._height = 0.0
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
        return round(self._height or self._line() * 4)

    def _headline_font(self) -> QFont:
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        font.setPointSizeF(self.font().pointSizeF() * 1.15)
        return font

    @staticmethod
    def _headline_text(figure: NamesFigure) -> str:
        return msg.GBOARDS_HEADLINE(
            names=share_text(figure.names[-1] / (figure.total_names or 1)),
            tracks=share_text(figure.tracks[-1] / (figure.total_tracks or 1)),
        )

    @staticmethod
    def _counts(figure: NamesFigure) -> tuple[str, str]:
        return msg.GBOARDS_NAMES(n=figure.total_names), msg.GTIME_N_TRACKS(n=figure.total_tracks)

    def _relayout(self) -> None:
        self._targets = []
        self._height = 0
        self._legend = []
        self._captions = []
        self._bars = []
        self._family_rows = []
        self._loose_rows = []
        figure = self._figure
        if figure is None or figure.empty or self.width() <= 0:
            return
        line = self._line()
        width = float(self.width())
        space = QRectF(0, 0, width, 0)
        height = (
            QFontMetricsF(self._headline_font())
            .boundingRect(space, _WRAP, self._headline_text(figure))
            .height()
        )
        self._headline = QRectF(0, 0, width, max(height + 2, line * 2))
        top = self._headline.bottom() + line * 0.4
        metrics = self._metrics()
        widest = max(metrics.horizontalAdvance(text) for text in self._counts(figure))
        label_width = min(width * 0.34, widest + 14)
        for totals in (figure.names, figure.tracks):
            whole = sum(totals) or 1
            bar = QRectF(label_width, top, width - label_width, max(line, 22))
            parts: list[tuple[int, QRectF]] = []
            x = bar.left()
            for index, value in enumerate(totals):
                part = bar.width() * value / whole
                parts.append((index, QRectF(x, bar.top(), part, bar.height())))
                x += part
            self._bars.append((bar, parts))
            top = bar.bottom() + line * 1.6 + 4
        # Flow whole legend entries onto new lines before shortening a single entry.
        x = 0.0
        for key, _source in PLACEMENTS:
            label = _PLACEMENT_LABELS[key]()
            size = min(width, metrics.horizontalAdvance(label) + 24)
            if x and x + size > width:
                x = 0.0
                top += line * 1.2
            self._legend.append((QRectF(x, top, size, line), label))
            x += size + 16
        top += line * 1.6
        self._families_top = top
        top += line * 1.4
        row = self._row()
        for index, family in enumerate(figure.families):
            rect = QRectF(0, top + index * row, width, row)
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

        self._height = top + len(self._loose_rows) * row + 12
        if figure.note:
            self._height += (
                QFontMetricsF(self._small_font()).boundingRect(space, _WRAP, figure.note).height()
                + 4
            )

    def _caption_tooltip(self, position: QPointF) -> str:
        return next((text for rect, text in self._captions if rect.contains(position)), "")

    def _caption(self, painter: QPainter, rect: QRectF, text: str, align: int = _LEFT) -> None:
        self._captions.append((rect, text))
        label = QFontMetricsF(painter.font()).elidedText(
            text, Qt.TextElideMode.ElideRight, max(0, rect.width() - 2)
        )
        painter.drawText(rect, align, label)

    def _paint(self, painter: QPainter, tokens: dict[str, str]) -> None:
        figure = self._figure
        if figure is None:
            return
        metrics = self._metrics()
        line = metrics.height()
        width = float(self.width())
        headline = self._headline_text(figure)
        self._captions = [(self._headline, headline)]
        painter.setFont(self._headline_font())
        painter.setPen(QColor(tokens["text"]))
        painter.drawText(self._headline, _WRAP, headline)
        painter.setFont(self.font())
        small = self._small_font()
        for (bar, parts), totals, caption in zip(
            self._bars, (figure.names, figure.tracks), self._counts(figure), strict=True
        ):
            painter.setPen(QColor(tokens["text2"]))
            self._caption(
                painter, QRectF(0, bar.top() - 2, bar.left() - 10, bar.height() + 4), caption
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
            whole = sum(totals) or 1
            for index, value in enumerate(totals):
                text = f"{display_number(value)} · {share_text(value / whole)}"
                rect = parts[index][1]
                self._captions.append((rect, f"{self._legend[index][1]} · {text}"))
                self._caption(painter, QRectF(rect.x(), bar.bottom() + 2, rect.width(), line), text)
            painter.setFont(self.font())
        for index, (box, label) in enumerate(self._legend):
            painter.fillRect(
                QRectF(box.x(), box.center().y() - 5, 12, 10),
                QColor(tokens[PLACEMENT_TOKENS[index]]),
            )
            painter.setPen(QColor(tokens["text2"]))
            self._caption(painter, box.adjusted(18, 0, 0, 0), label)
        # Where the placed names go.
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        painter.setFont(bold)
        painter.setPen(QColor(tokens["text"]))
        self._caption(
            painter, QRectF(0, self._families_top, width, line * 1.3), msg.GBOARDS_PLACED()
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
            bar_width = rect.width() * 0.20
            filled = bar_width * family.names / most
            bar_rect = QRectF(rect.left() + name_width, rect.center().y() - 5, filled, 10)
            path = QPainterPath()
            path.addRoundedRect(bar_rect, 2, 2)
            painter.fillPath(path, colour)
            painter.setPen(QColor(tokens["muted"]))
            details = f"{msg.GBOARDS_STYLES(n=family.styles)} · {msg.GBOARDS_NAMES(n=family.names)}"
            self._caption(painter, rect.adjusted(name_width + bar_width + 10, 0, 0, 0), details)
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect.adjusted(1, 1, -1, -1))
        # The largest names not placed.
        painter.setFont(bold)
        painter.setPen(QColor(tokens["text"]))
        self._caption(painter, QRectF(0, self._loose_top, width, line * 1.3), msg.GBOARDS_LOOSE())
        painter.setFont(small)
        painter.setPen(QColor(tokens["muted"]))
        top = self._loose_top + line * 1.3
        self._caption(painter, QRectF(4, top, width * 0.44 - 4, line * 1.2), msg.GBOARDS_TAG())
        self._caption(
            painter, QRectF(width * 0.45, top, width * 0.15, line * 1.2), msg.GTIME_TRACKS(), _RIGHT
        )
        self._caption(
            painter, QRectF(width * 0.65, top, width * 0.35, line * 1.2), msg.GBOARDS_COUNTED()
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
            self._caption(
                painter,
                QRectF(width * 0.45, rect.top(), width * 0.15, rect.height()),
                display_number(loose.tracks),
                _RIGHT,
            )
            painter.setPen(QColor(tokens["text2"]))
            self._caption(
                painter,
                QRectF(width * 0.65, rect.top(), width * 0.35, rect.height()),
                loose.counts_in,
            )
            if self._is_selected(target):
                self._paint_selected(painter, tokens, rect.adjusted(1, 1, -1, -1))
        if figure.note:
            painter.setFont(small)
            painter.setPen(QColor(tokens["muted"]))
            top = self._loose_top + line * 2.6 + len(self._loose_rows) * self._row() + 6
            painter.drawText(QRectF(0, top, width, self._height - top), _WRAP, figure.note)

    def tooltip_html(self, index: int) -> str:
        figure = self._figure
        if figure is None or not 0 <= index < len(self._targets):
            return ""
        target = self._targets[index]
        if target.row == 0:
            family = figure.families[target.column]
            lines = [
                f"<b>{msg.GTIME_N_TRACKS(n=family.tracks)}</b>",
                html.escape(family.label),
                html.escape(
                    msg.GBOARDS_TAG_DETAILS(
                        styles=msg.GBOARDS_STYLES(n=family.styles),
                        names=msg.GBOARDS_NAMES(n=family.names),
                    )
                ),
            ]
        else:
            loose = figure.loose[target.column]
            lines = [
                f"<b>{msg.GTIME_N_TRACKS(n=loose.tracks)}</b>",
                html.escape(loose.key if short_name(loose.key) == loose.text else loose.text),
                html.escape(msg.GBOARDS_NO_FAMILY(family=loose.counts_in)),
            ]
        if target.pick is not None and target.pick.key in self._selected:
            lines.append(html.escape(msg.GTIME_SELECTED(count=len(self._selected))))
        lines.extend(html.escape(text) for text in self._actions_text(target.pick))
        return "<br>".join(lines)

    def legend_entries(self) -> list[tuple[str, QColor, bool]]:
        # The board draws its own key under its bars.
        return []

    def placement_entries(self) -> list[tuple[str, QColor, bool]]:
        tokens = tokens_of(self)
        return [
            (_PLACEMENT_LABELS[key](), QColor(tokens[PLACEMENT_TOKENS[index]]), False)
            for index, (key, _label) in enumerate(PLACEMENTS)
        ]

    def describe(self) -> str:
        figure = self._figure
        if figure is None or figure.empty:
            return self.empty_text()
        parts = [
            msg.GBOARDS_SUMMARY(
                names=display_number(figure.total_names),
                tracks=msg.GTIME_N_TRACKS(n=figure.total_tracks),
            ),
            *(
                f"{_PLACEMENT_LABELS[key]()}: {msg.GBOARDS_NAMES(n=names)}, "
                f"{msg.GTIME_N_TRACKS(n=tracks)}."
                for (key, _label), names, tracks in zip(
                    PLACEMENTS, figure.names, figure.tracks, strict=True
                )
            ),
        ]
        parts.extend(
            f"{family.label}: {msg.GBOARDS_STYLES(n=family.styles)}, "
            f"{msg.GBOARDS_NAMES(n=family.names)}."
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
                        (msg.GTIME_FAMILY(), "family"),
                        (display_number(family.styles), float(family.styles)),
                        (display_number(family.names), float(family.names)),
                        (display_number(family.tracks), float(family.tracks)),
                    )
                )
            else:
                loose = figure.loose[target.column]
                rows.append(
                    (
                        (loose.text, (loose.key or loose.text).casefold()),
                        (msg.GBOARDS_TABLE_FAMILY(family=loose.counts_in), "zz"),
                        ("", 0.0),
                        ("1", 1.0),
                        (display_number(loose.tracks), float(loose.tracks)),
                    )
                )
            picks.append((target.pick, None, None, None, target.pick))
        return TableModel(
            ("Name", "What it is", "Styles", "Names", "Tracks"), tuple(rows), tuple(picks)
        )


__all__ = ["LOOSE_ROWS", "PLACEMENT_TOKENS", "NamesBoard"]
