"""The Genre explorer's Mood and tempo view: the map, its key and the card of the selected box.

Above the map, a box finds one style and rings its centre, and a key names the four shades. Beside
the map, or below it in a narrow window, the card gives the selected box's tracks, artists and
years, its families as rows to choose from, and its moods. Grid, the older table of moods by tempo
band, has the view to itself.
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPaintEvent,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.genre_history.mood_map import (
    STYLES_LISTED,
    MoodMapFigure,
    MoodMapSelection,
)
from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.documentation_rendering import FlowLayout
from beatneat.ui.genres_mood_map import (
    SHADES,
    MoodTempoChart,
    box_facts,
    box_mix,
    box_words,
    centre_words,
    family_picks,
    mood_shares,
    percent,
    selection_pick,
    short_name,
)
from beatneat.ui.genres_rows import RowFacts, RowList
from beatneat.ui.genres_time_charts import Pick
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.widget_paint import widget_painter

# The card's width beside the map, the least room the map keeps beside it, and the families the
# card lists before it adds up the rest.
_SIDE: Final = 284
_MAP: Final = 460
_FAMILIES: Final = 5
# A filled card's height below the map, in lines of text.
_CARD_LINES: Final = 14


class DensityKey(QWidget):
    """The four shades of the map, from fewer tracks to more."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresMoodKey")
        self.setAccessibleName(msg.GMOOD_DENSITY())
        if viewing_draft():
            self.setToolTip(self.accessibleName())
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.9))
        return font

    def sizeHint(self) -> QSize:
        metrics = QFontMetricsF(self._font())
        words = metrics.horizontalAdvance(msg.GMOOD_FEWER()) + metrics.horizontalAdvance(
            msg.GMOOD_MORE()
        )
        return QSize(round(words + len(SHADES) * 17 + 14), round(max(24.0, metrics.height() + 4)))

    def _labels(self, metrics: QFontMetricsF) -> tuple[str, str]:
        fewer, more = msg.GMOOD_FEWER(), msg.GMOOD_MORE()
        if viewing_draft():
            room = max(0.0, self.width() - len(SHADES) * 17 - 14)
            first, last = (
                metrics.horizontalAdvance(fewer),
                metrics.horizontalAdvance(more),
            )
            if first + last > room:
                divide = min(first, max(room / 2, room - last))
                fewer = metrics.elidedText(fewer, Qt.TextElideMode.ElideRight, divide)
                more = metrics.elidedText(more, Qt.TextElideMode.ElideRight, room - divide)
        return fewer, more

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setFont(self._font())
            metrics = QFontMetricsF(painter.font())
            fewer, more = self._labels(metrics)
            middle = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            ink = QColor(tokens["text2"])
            x = 1.0
            painter.setPen(ink)
            painter.drawText(QRectF(x, 0, self.width(), self.height()), middle, fewer)
            x += metrics.horizontalAdvance(fewer) + 6
            painter.setPen(Qt.PenStyle.NoPen)
            for shade in SHADES:
                painter.setBrush(QColor(tokens[shade]))
                painter.drawRoundedRect(QRectF(x, self.height() / 2 - 6, 14, 12), 2, 2)
                x += 17
            painter.setPen(ink)
            painter.drawText(QRectF(x + 3, 0, self.width(), self.height()), middle, more)


class MoodTempoView(QWidget):
    """The map (``chart``) with its key, the style to mark and the selected box's card."""

    # The card moved beside the map or below it.
    arranged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self._room = 0
        self.chart = MoodTempoChart()
        self.head = QWidget()
        self.head.setObjectName("genresMoodHead")
        head = self._head_layout = QHBoxLayout(self.head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        self.style_box = QLineEdit()
        self.style_box.setObjectName("genresMoodStyle")
        self.style_box.setPlaceholderText(msg.GMOOD_MARK())
        self.style_box.setAccessibleName(msg.GMOOD_MARK_NAME())
        self.style_box.setToolTip(msg.GMOOD_MARK_HINT())
        enable_search_clear(self.style_box)
        self.style_box.setFixedWidth(190)
        completer = QCompleter([], self.style_box)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setMaxVisibleItems(12)
        self.style_box.setCompleter(completer)
        completer.activated.connect(lambda text: self.mark_style(str(text)))
        self.style_box.returnPressed.connect(lambda: self.mark_style(self.style_box.text()))
        self.style_box.textChanged.connect(self._style_typed)
        self.style_note = self._words("genresMoodNote")
        self.key = DensityKey()
        head.addWidget(self.style_box)
        head.addWidget(self.style_note, 1)
        head.addWidget(self.key, 0, Qt.AlignmentFlag.AlignRight)
        self.map = QWidget()
        self.map.setObjectName("genresMoodMap")
        column = QVBoxLayout(self.map)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(self.head)
        column.addWidget(self.chart)

        self.side = QWidget()
        self.side.setObjectName("genresMoodSide")
        self._cards = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.side)
        self._cards.setContentsMargins(0, 0, 0, 0)
        self._cards.setSpacing(12)
        (_box_card, first), (self._mood_card, second) = self._card(), self._card()
        self.title = self._words("genresMoodTitle", first)
        self.title.setText(msg.GMOOD_SELECTED())
        self.heading = self._words("genresMoodHeading", first)
        self.count = self._words("genresMoodCount", first)
        self.hint = self._words("genresMoodHint", first)
        self.families_caption = self._words("genresMoodNote", first)
        self.families_caption.setText(msg.GMOOD_FAMILIES())
        self.families = RowList(self._choose_family, "genresMoodFamilies")
        first.addWidget(self.families)
        first.addStretch(1)
        self.moods_caption = self._words("genresMoodNote", second)
        self.moods_caption.setText(msg.GMOOD_MOODS())
        self.moods = QWidget()
        self.moods.setObjectName("genresMoodChips")
        self._chips = FlowLayout(self.moods, spacing=6, fit_width=True)
        self._chip_labels: list[QLabel] = []
        second.addWidget(self.moods)
        self.mood_note = self._words("genresMoodNote", second)
        self.mood_note.setText(msg.GMOOD_READING())
        second.addStretch(1)
        self._columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._columns.setSpacing(20)
        self._columns.addWidget(self.map, 1, Qt.AlignmentFlag.AlignTop)
        self._columns.addWidget(self.side, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(self._columns)
        if viewing_draft():
            # Let resizeEvent stack the cards before their initial side-by-side widths
            # become the window's minimum width.
            self.setMinimumWidth(280)
        self._style_names: dict[str, str] = {}
        self._style_asked = False
        self.chart.shown_changed.connect(self._refresh)
        self._refresh()

    def _card(self) -> tuple[QWidget, QVBoxLayout]:
        card = QWidget()
        card.setObjectName("genresMoodCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._cards.addWidget(card, 1, Qt.AlignmentFlag.AlignTop)
        return card, layout

    @staticmethod
    def _words(name: str, layout: QVBoxLayout | None = None) -> QLabel:
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if layout is not None:
            layout.addWidget(label)
        return label

    # -- what the section asks --------------------------------------------------------------------
    def set_figure(self, figure: Any) -> None:
        self.chart.set_figure(figure)
        if isinstance(figure, MoodMapFigure):
            names = {item.label.casefold(): item.genre or "" for item in figure._styles}
            if names != self._style_names:
                self._style_names = names
                completer = self.style_box.completer()
                model = None if completer is None else completer.model()
                setter = getattr(model, "setStringList", None)
                if callable(setter):
                    setter([item.label for item in figure._styles])
        self._fit_height()

    def show_table(self, shown: bool) -> None:
        self.map.setVisible(not shown)
        self.side.setVisible(not shown and self.chart.map_figure is not None)

    def set_available_height(self, height: int) -> None:
        self._room = height
        self._fit_height()

    def minimumSizeHint(self) -> QSize:
        # Side by side the parts ask for more than a narrow window has: it could then never
        # become narrow enough to put the card below.
        return QSize(280, super().minimumSizeHint().height())

    def box_styles(self, key: tuple[str, ...]) -> list[tuple[str, int, QColor]]:
        """The most common styles of the selected box, or of the one family of it that ``key``
        chose, for the Selection panel."""

        box = self.chart.shown_box()
        if box is None:
            return []
        colours = self.chart.colours(self.chart._family_order)
        family = key[2] if len(key) > 2 else None
        return [
            (label, tracks, colours.family(member))
            for member, label, tracks in box.styles
            if family in (None, member)
        ][:STYLES_LISTED]

    def box_line(self) -> str:
        """The box's families and moods for the Selection panel, while their card is below."""

        box = self.chart.shown_box()
        if box is None or not box.tracks or self.beside():
            return ""
        return box_mix(box)

    # -- the style --------------------------------------------------------------------------------
    def mark_style(self, text: str) -> None:
        """Ring the style named ``text`` ("" takes the ring away)."""

        wanted = " ".join(text.split()).casefold()
        if not wanted and self.style_box.text():
            self.style_box.clear()  # (comes back here with nothing typed)
            return
        found = self._style_names.get(wanted)
        if found is None and wanted:
            found = next((key for name, key in self._style_names.items() if wanted in name), None)
        self._style_asked = bool(wanted)
        self.chart.set_style(found)
        centre = self.chart.style_centre()
        if centre is not None and self.style_box.text() != centre.label:
            self.style_box.setText(centre.label)
        self._refresh_style()

    def _style_typed(self, text: str) -> None:
        if not text.strip():
            self.mark_style("")

    def _refresh_style(self) -> None:
        missing = self._style_asked and self.chart.style_centre() is None
        self.style_note.setText(msg.GMOOD_MISSING_STYLE() if missing else "")
        if viewing_draft():
            self.style_note.setVisible(missing)
            self._fit_height()

    # -- the card ---------------------------------------------------------------------------------
    def _refresh(self) -> None:
        chart = self.chart
        shown = chart.map_figure is not None
        self.head.setVisible(shown)
        self.side.setVisible(shown and not self.map.isHidden())
        if not shown:
            return
        self._refresh_style()
        box, centre = chart.shown_box(), chart.shown_centre()
        words = {self.title: msg.GMOOD_SELECTED()}
        if box is not None:
            tracks = msg.GMOOD_TRACKS(n=box.tracks)
            words[self.heading] = box_words(box.box)
            words[self.count] = (
                f"{tracks} · {box_facts(box)}" if box.tracks else msg.GMOOD_NO_TRACKS()
            )
        elif centre is not None:
            tracks = msg.GMOOD_TRACKS(n=centre.tracks)
            words[self.title] = msg.GMOOD_CENTRE()
            words[self.heading] = short_name(centre.label)
            words[self.count] = f"{tracks} · {centre_words(centre)}"
            words[self.hint] = msg.GMOOD_HINT()
        else:
            words[self.hint] = msg.GMOOD_HINT()
        for label in (self.title, self.hint, self.heading, self.count):
            text = words.get(label, "")
            label.setText(text)
            label.setAccessibleName(text)
            label.setVisible(bool(text))
        filled = box is not None and bool(box.tracks)
        if filled and box is not None:
            self.families.set_rows(self._family_rows(box))
            self._set_moods(box)
        self.families_caption.setVisible(filled)
        self.families.setVisible(filled)
        # (Its whole card: the words beside it in a narrow window then have the full width.)
        self._mood_card.setVisible(filled)
        self._fit_height()

    def _family_rows(self, box: MoodMapSelection) -> list[RowFacts]:
        """The largest families, each with its share and a bar against the largest; the rest
        added up. A row chooses that family's tracks in the box, again the whole box."""

        colours = self.chart.colours(self.chart._family_order)
        selected = self.chart.selected_keys()
        most = max((share for _family, _label, share in box.families), default=1.0) or 1.0
        picks = family_picks(box)
        shown = len(picks) if len(picks) <= _FAMILIES + 1 else _FAMILIES
        rows = []
        for (family, label, share), pick in list(zip(box.families, picks, strict=True))[:shown]:
            chosen = pick.key in selected
            tracks = msg.GMOOD_TRACKS(n=pick.tracks)
            rows.append(
                RowFacts(
                    label,
                    "",
                    percent(share),
                    msg.GMOOD_FAMILY_ROW(name=label, share=percent(share), tracks=tracks),
                    share=share / most,
                    chosen=selection_pick(box) if chosen else pick,
                    colour=colours.family(family),
                    pattern=colours.pattern(family),
                    selected=chosen,
                )
            )
        rest = box.families[shown:]
        if rest:
            others = percent(sum(part for _family, _label, part in rest))
            name = msg.GMOOD_OTHERS(n=len(rest))
            rows.append(RowFacts(name, "", others, msg.GMOOD_FAMILY_REST(name=name, share=others)))
        return rows

    def _choose_family(self, pick: Pick) -> None:
        self.chart.picked.emit(pick, False)

    def _set_moods(self, box: MoodMapSelection) -> None:
        shares = mood_shares(box)
        while len(self._chip_labels) < len(shares):
            chip = QLabel()
            chip.setObjectName("genresMoodChip")
            chip.setTextFormat(Qt.TextFormat.PlainText)
            self._chip_labels.append(chip)
            self._chips.addWidget(chip)
        for chip, (label, share) in zip(self._chip_labels, shares, strict=False):
            chip.setText(f"{label} {percent(share)}")
            if viewing_draft():
                chip.setToolTip(chip.text())
                chip.setWordWrap(True)
            chip.show()
        for chip in self._chip_labels[len(shares) :]:
            chip.hide()

    # -- the arrangement --------------------------------------------------------------------------
    def beside(self) -> bool:
        return self._columns.direction() == QBoxLayout.Direction.LeftToRight

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """The card beside the map where the map keeps enough room, else below it."""

        scale = max(1.0, QFontMetricsF(self.font()).height() / 16)
        side = round(_SIDE * scale)
        beside = self.width() >= side + 20 + _MAP * scale
        across, down = (
            QBoxLayout.Direction.LeftToRight,
            QBoxLayout.Direction.TopToBottom,
        )
        moved = beside != self.beside()
        if moved:
            self._columns.setDirection(across if beside else down)
        if viewing_draft():
            room = self.width() - (side + 20 if beside else 0)
            self.key.setMaximumWidth(room)
            field = max(
                190,
                self.style_box.fontMetrics().horizontalAdvance(msg.GMOOD_MARK()) + 36,
            )
            self.style_box.setFixedWidth(min(room, field))
            # Reserve room for the style-missing message even before it appears.
            stacked = field + self.key.sizeHint().width() + 150 * scale > room
            self._head_layout.setDirection(down if stacked else across)
            self._head_layout.setAlignment(
                self.key,
                Qt.AlignmentFlag.AlignLeft if stacked else Qt.AlignmentFlag.AlignRight,
            )
        both = not beside and self.width() >= 2 * 220 * scale + 20
        if self._cards.direction() != (across if both else down):
            self._cards.setDirection(across if both else down)
        self.side.setMinimumWidth(side if beside else 0)
        self.side.setMaximumWidth(side if beside else 16_777_215)
        self._fit_height()
        if moved:
            self.arranged.emit()

    def _fit_height(self) -> None:
        """The map fills the height the panel offers, less a filled card's height when the card
        is below it, and stays tall enough to read."""

        if self.chart.map_figure is None:
            self.chart.set_available_height(self._room)
            return
        room = self._room - self.head.sizeHint().height() - 4
        if not self.beside():
            # The same room whatever the card holds, so the map never jumps at a selection.
            room -= round(_CARD_LINES * QFontMetricsF(self.font()).height())
        self.chart.set_available_height(max(0, room))


__all__ = ["DensityKey", "MoodTempoView"]
