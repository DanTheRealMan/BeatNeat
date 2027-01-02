"""Aligned facts for the selected copy and the copy it is compared with."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QWidget

from beatneat.ui import messages_duplicates as words
from beatneat.ui import review_messages as msg
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.duplicates_presenter import CopyView

if TYPE_CHECKING:
    from beatneat.ui.duplicates_workspace import CopyCard


def _label(parent: QWidget, caption: bool = False) -> QLabel:
    label = QLabel(parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("typeStyle", "caption" if caption else "body")
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setWordWrap(True)
    return label


def _facts(copy: CopyView) -> list[str]:
    unknown = msg.DUP_PROOF_UNMEASURED()
    quality = copy.quality_short or copy.quality
    return [
        quality,
        copy.tags_short or copy.tags,
        copy.plex,
        copy.cover,
        copy.sound or unknown,
        copy.size or unknown,
    ]


class ComparisonGrid(QFrame):
    """Keep the headings and values in the same columns at every width."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("copyComparisonGrid")
        self.left: CopyView | None = None
        self.right: CopyView | None = None
        self.labels = [
            msg.DUP_CARD_QUALITY(),
            msg.DUP_CARD_TAGS(),
            "Plex",
            msg.DUP_CARD_COVER(),
            words.DUP_GRID_SOUND(),
            msg.DUP_CARD_SIZE(),
        ]
        self.cells = QGridLayout(self)
        self.cells.setContentsMargins(12, 8, 12, 6)
        self.cells.setHorizontalSpacing(12)
        self.cells.setVerticalSpacing(0)
        self.captions = []
        self.columns: list[list[QLabel]] = [[], []]
        for i, name in enumerate(self.labels, 1):
            caption = _label(self, True)
            caption.setText(name)
            self.captions.append(caption)
            self.cells.addWidget(caption, i, 0)
            for column, values in enumerate(self.columns, 1):
                value = _label(self)
                value.setObjectName("duplicateComparisonValue")
                values.append(value)
                self.cells.addWidget(value, i, column)
        self.common = _label(self, True)
        self.common.setMinimumHeight(32)
        self.cells.addWidget(self.common, 7, 0, 1, 3)
        self.cells.setColumnStretch(2, 1)
        self.shown: list[CopyCard] = []

    def values(self, name: str) -> list[str]:
        index = self.labels.index(name)
        return [column[index].text() for column in self.columns if not column[index].isHidden()]

    def display(self, left: CopyCard | None, right: CopyCard) -> None:
        for card in self.shown:
            self.cells.removeWidget(card)
            card.hide()
        self.shown = [left, right] if left else [right]
        self.left = left.copy if left else None
        self.right = right.copy
        wide = bool(left)
        self.setProperty("single", not wide)
        self.style().unpolish(self)
        self.style().polish(self)
        self.cells.setColumnStretch(1, int(wide))
        side = max(55, max(c.fontMetrics().horizontalAdvance(c.text()) for c in self.captions))
        self.cells.setColumnMinimumWidth(0, side)
        if left:
            self.cells.addWidget(left, 0, 1)
        self.cells.addWidget(right, 0, 2 if wide else 0, 1, 1 if wide else 3)
        for card in self.shown:
            card.fit_header(wide)
            card.show()
        for i, caption in enumerate(self.captions):
            caption.setMinimumHeight((43 if i == 0 else 35) if wide else 22)
            caption.setVisible(wide or i not in (0, 4))
            self.columns[0][i].setVisible(wide)
            self.columns[1][i].setVisible(wide or i not in (0, 4))
        self.common.setVisible(wide)
        self.refresh()
        self.updateGeometry()

    def refresh(self) -> None:
        if not self.shown:
            return
        facts = [_facts(c.copy) for c in self.shown]
        for c, values in zip(self.shown, facts, strict=True):
            values[3] = c.cover_words.partition(" · ")[0]
        left, right = self.left, self.right
        if right is None:
            return
        common = []
        if left:
            for a, b in (
                (left.length, right.length),
                (left.rate, right.rate),
                (left.errors, right.errors),
            ):
                if a and a != "—" and a == b:
                    common.append(a)
            if left.length != right.length:
                for values, c in zip(facts, self.shown, strict=True):
                    values[0] += " · " + c.copy.length
            if left.rate != right.rate:
                for values, c in zip(facts, self.shown, strict=True):
                    values[0] += " · " + (c.copy.rate or msg.DUP_PROOF_UNMEASURED())
            if left.errors != right.errors:
                for values, c in zip(facts, self.shown, strict=True):
                    values[4] += " · " + (c.copy.errors or msg.DUP_PROOF_UNMEASURED())
            self.common.setText(words.DUP_GRID_COMMON() + "   " + " · ".join(common))
            self.common.setVisible(bool(common))
        for column, (card, values) in enumerate(
            zip(self.shown, facts, strict=True), 2 - len(self.shown)
        ):
            for i, value in enumerate(values):
                label = self.columns[column][i]
                label.setText(value)
                label.setAccessibleName(f"{self.labels[i]}: {value}")
                note = (
                    card.copy.duration_difference,
                    "",
                    card.copy.plex_difference,
                    msg.DUP_CARD_COMPILATION() if card.copy.compilation and card.cover_area else "",
                    card.copy.decoded,
                    "",
                )[i]
                detail = card.cover_words if i == 3 else value
                label.setToolTip("\n".join(filter(None, (detail, note))))
                label.setAccessibleDescription(note)
                best = False
                if left:
                    scores = [
                        (
                            c.copy.quality_score,
                            c.copy.tags_score,
                            c.copy.plex_score,
                            c.cover_area,
                            c.copy.sound_score,
                            c.copy.size_score,
                        )[i]
                        for c in self.shown
                    ]
                    value_score, other = scores[column], scores[1 - column]
                    if isinstance(value_score, int) and isinstance(other, int):
                        best = value_score > other
                    elif isinstance(value_score, tuple) and isinstance(other, tuple):
                        best = value_score > other and all(
                            a >= b for a, b in zip(value_score, other, strict=True)
                        )
                if label.property("better") != best:
                    label.setProperty("better", best)
                    label.style().unpolish(label)
                    label.style().polish(label)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self.shown:
            return
        tokens = theme_tokens(self)
        with QPainter(self) as painter:
            if self.left:
                painter.setPen(QColor(tokens["line"]))
                for caption in self.captions:
                    painter.drawLine(1, caption.y(), self.width() - 2, caption.y())
                x = self.columns[1][0].x() - 6
                end = self.captions[-1].geometry().bottom()
                painter.drawLine(x, 1, x, end)
                painter.drawLine(1, end, self.width() - 2, end)
            for i, card in enumerate(self.shown, 2 - len(self.shown)):
                c = card.copy
                if not c.lossless and not c.bitrate:
                    continue
                cell = self.columns[i][0] if self.left else card.format_label
                start = cell.mapTo(self, cell.rect().bottomLeft())
                width = cell.width() * (1 if c.lossless else min(1, c.bitrate / 320))
                painter.fillRect(start.x(), start.y() - 4, int(width), 4, QColor(tokens["accent"]))
