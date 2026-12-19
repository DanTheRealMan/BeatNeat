"""The Genre Explorer's major and relative-minor key wheel.

Beside the wheel, the selected key and tempo band: its tracks and wheel number, a histogram of
every tempo in that key with the band marked, and the keys that mix well with it as rows.
"""

from __future__ import annotations

import html
import math
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from beatneat.application.genre_history.key_wheel import wheel_marks
from beatneat.application.genre_history.models import (
    TEMPO_FIELDS,
    TEMPO_FROM,
    TEMPO_STEP,
    KeyWheel,
    KeyWheelCell,
    KeyWheelKey,
    KeyWheelMatch,
)
from beatneat.db.genre_history_expressions import TEMPO_BANDS
from beatneat.ui.genres_extras import FactGridFigure, heat
from beatneat.ui.genres_rows import RowFacts, RowList
from beatneat.ui.genres_time_charts import GenreChart, Pick, PickKey, TableModel, Target
from beatneat.ui.genres_time_style import fill_patterned, theme_of, tokens_of
from beatneat.ui.toast import announce


@dataclass(frozen=True, slots=True, kw_only=True)
class KeyWheelFigure(FactGridFigure):
    wheel: KeyWheel

    @property
    def empty(self) -> bool:
        return not self.wheel.tracks


def tempo_words(band: str) -> str:
    """A tempo band's beats per minute in words ("120 to 149 BPM")."""

    label = next(label for key, label, _below in TEMPO_BANDS if key == band)
    return label[label.index("(") + 1 : -1]


def _band_fields(band: str) -> range:
    """The fields of the tempo histogram a band covers."""

    low = 0
    for key, _label, below in TEMPO_BANDS:
        high = TEMPO_FIELDS if below is None else int((below - TEMPO_FROM) // TEMPO_STEP)
        if key == band:
            return range(low, high)
        low = high
    return range(0)


class TempoHistogram(QWidget):
    """One key's tracks by tempo, the selected band's bars marked."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genreKeyWheelTempos")
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._counts: tuple[int, ...] = ()
        self._band = range(0)

    def set_tempos(self, counts: tuple[int, ...], band: range, name: str) -> None:
        self._counts = counts
        self._band = band
        total, inside = sum(counts), sum(counts[index] for index in band if index < len(counts))
        words = f"{inside:,} of {total:,} tracks are in the selected band."
        if total:
            peak = max(range(len(counts)), key=counts.__getitem__)
            words = f"{total:,} tracks, most at {self.field_text(peak)}. {words}"
        self.setAccessibleName(name)
        self.setAccessibleDescription(words)
        self.update()

    def counts(self) -> tuple[int, ...]:
        return self._counts

    def in_band(self, index: int) -> bool:
        return index in self._band

    @staticmethod
    def field_text(index: int) -> str:
        """A bar's tempos in words. The first and last bar also hold the tempos beyond them."""

        low = TEMPO_FROM + index * TEMPO_STEP
        if index == 0:
            return f"under {low + TEMPO_STEP} BPM"
        if index == TEMPO_FIELDS - 1:
            return f"{low} BPM or more"
        return f"{low} to {low + TEMPO_STEP - 1} BPM"

    def bar_text(self, index: int) -> str:
        count = self._counts[index]
        tempos = self.field_text(index)
        tracks = "track" if count == 1 else "tracks"
        return f"{tempos[:1].upper()}{tempos[1:]}: {count:,} {tracks}"

    def _small_font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.9))
        return font

    def sizeHint(self) -> QSize:
        line = QFontMetricsF(self._small_font()).height()
        return QSize(240, round(64 + line + 8))

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.sizeHint().height())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        index = int(event.position().x() / max(1.0, self.width() / TEMPO_FIELDS))
        if 0 <= index < len(self._counts):
            QToolTip.showText(event.globalPosition().toPoint(), self.bar_text(index), self)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        QToolTip.hideText()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self._counts:
            return
        tokens = tokens_of(self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setFont(self._small_font())
        metrics = QFontMetricsF(painter.font())
        floor = self.height() - metrics.height() - 7
        step = self.width() / TEMPO_FIELDS
        peak = max(self._counts) or 1
        painter.setPen(Qt.PenStyle.NoPen)
        for index, count in enumerate(self._counts):
            painter.setBrush(
                QColor(tokens["chart_seq_4" if index in self._band else "chart_seq_1"])
            )
            if count:
                tall = max(2.0, (floor - 4) * count / peak)
                bar = QRectF(index * step + 1, floor - tall, max(1.0, step - 2), tall)
                painter.drawRoundedRect(bar, min(2.0, step / 4), 2)
        # The band is marked by more than its shade: a rule under its bars.
        painter.setBrush(QColor(tokens["text"]))
        painter.drawRect(
            QRectF(self._band.start * step + 1, floor + 2, len(self._band) * step - 2, 2)
        )
        painter.setPen(QColor(tokens["muted"]))
        baseline = self.height() - metrics.descent()
        last = TEMPO_FROM + TEMPO_FIELDS * TEMPO_STEP
        middle = str((TEMPO_FROM + last) // 2)
        # The outer bars hold the tempos beyond them too.
        painter.drawText(QPointF(0, baseline), f"Under {TEMPO_FROM + TEMPO_STEP}")
        painter.drawText(
            QPointF((self.width() - metrics.horizontalAdvance(middle)) / 2, baseline), middle
        )
        end = f"{last - TEMPO_STEP}+ BPM"
        painter.drawText(QPointF(self.width() - metrics.horizontalAdvance(end), baseline), end)
        painter.end()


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

        def words(name: str) -> QLabel:
            label = QLabel()
            label.setObjectName(f"genreKeyWheel{name}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
            return label

        self._summary = words("Summary")
        self._hint = words("Hint")
        self._heading = words("Heading")
        self._count = words("Count")
        self._tempo_caption = words("TempoCaption")
        self._tempos = TempoHistogram()
        layout.addWidget(self._tempos)
        self._matches_caption = words("MatchesCaption")
        self._matches = RowList(self._choose_match, "genreKeyWheelMatches")
        layout.addWidget(self._matches)
        self._source_note = words("Note")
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
        # Never shorter than the words beside the wheel.
        layout = self._details.layout()
        words = layout.heightForWidth(self._side_width()) if layout is not None else 0
        ideal = round(max(words, min(515.0, max(320.0, self.width() * 0.55))))
        return max(316, words, min(ideal, self._available)) if self._available else ideal

    def _display_name(self, key: KeyWheelKey, *, short: bool = False) -> str:
        if self._numbers:
            return key.key
        if not short:
            return key.name
        return key.name.removesuffix(" major").replace(" minor", "m")

    def _picked_cell(self) -> tuple[KeyWheelKey, str] | None:
        """The one selected key and tempo band, if exactly one is selected."""

        picked = [place for place, pick in self._picks.items() if pick.key in self._selected]
        if self._wheel is None or len(picked) != 1:
            return None
        name, band = picked[0]
        return next(key for key in self._wheel.keys if key.key == name), band

    def _choose_match(self, place: tuple[str, str]) -> None:
        pick = self._picks.get(place)
        if pick is not None:
            self.picked.emit(pick, False)

    def _update_details(self) -> None:
        wheel = self._wheel
        self._details.setVisible(wheel is not None)
        if wheel is None:
            return
        picked = self._picked_cell()
        shown = {
            self._summary: f"{wheel.tracks:,} tracks with key and tempo. "
            "Slower tempos are closer in.",
            self._hint: "Select one key and tempo band to see its tempos and the keys that mix "
            "well with it.",
        }
        chosen = (
            self._heading,
            self._count,
            self._tempo_caption,
            self._matches_caption,
            self._source_note,
        )
        if picked is not None:
            key, band = picked
            name = self._display_name(key)
            cell = self._cells.get((key.key, band))
            count = cell.tracks if cell else 0
            other = key.name if self._numbers else f"wheel number {key.key}"
            shown = {
                self._heading: f"{name}, {tempo_words(band)}",
                self._count: f"{count:,} {'track' if count == 1 else 'tracks'} · {other}",
                self._tempo_caption: f"Tempo of {name} tracks",
                self._matches_caption: "Mixes well with, at the same tempo",
                self._source_note: "Keys and tempos come from tags, then from measured audio. "
                "Songs without them are left out and counted below.",
            }
            self._tempos.set_tempos(key.tempos, _band_fields(band), shown[self._tempo_caption])
            self._matches.set_rows([self._match_row(wheel, match, band) for match in key.matches])
        for label in (self._summary, self._hint, *chosen):
            text = shown.get(label, "")
            label.setText(text)
            label.setAccessibleName(text)
            label.setVisible(bool(text))
        self._tempos.setVisible(picked is not None)
        self._matches.setVisible(picked is not None)
        self._details_resized()

    def _match_row(self, wheel: KeyWheel, match: KeyWheelMatch, band: str) -> RowFacts:
        key = next(key for key in wheel.keys if key.key == match.key)
        cell = self._cells.get((match.key, band))
        count = cell.tracks if cell else 0
        name = self._display_name(key)
        reason = match.reason.replace("One step ", "Next key ", 1)
        return RowFacts(
            name,
            reason,
            f"{count:,}",
            f"{name}, {reason}, {count:,} {'track' if count == 1 else 'tracks'}",
            chosen=(match.key, band) if count else None,
        )

    def _details_resized(self) -> None:
        """More or fewer words beside the wheel: it keeps room for all of them."""

        wanted = self.preferred_height()
        if wanted != self._preferred and not self._held:
            self._preferred = wanted
            self.updateGeometry()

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

    def _side_width(self) -> int:
        return min(400, max(round(216 * max(1.0, self._scale())), round(self.width() * 0.42)))

    def _relayout(self) -> None:
        self._targets = []
        self._paths = []
        wheel = self._wheel
        if wheel is None or self.width() <= 0:
            return
        side_width = self._side_width()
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
        picked = self._picked_cell()
        if picked is None:
            return frozenset()
        key, band = picked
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
        picked = self._picked_cell()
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
        centre = "Major out\nMinor in"
        if picked is not None:
            name = self._display_name(picked[0])
            centre = f"{name}\n{tempo_words(picked[1])}"
            painter.setPen(QColor(tokens["text"]))
        side = inner * 1.5
        box = QRectF(self._centre.x() - side / 2, self._centre.y() - side / 2, side, side)
        flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
        needed = QFontMetricsF(painter.font()).boundingRect(box, flags, centre)
        if picked is not None and (needed.width() > side or needed.height() > side):
            centre = self._display_name(picked[0], short=True)
        painter.drawText(box, flags, centre)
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


__all__ = ["KeyWheelChart", "KeyWheelFigure", "TempoHistogram", "tempo_words"]
