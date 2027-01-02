"""One accessible removal choice wherever a copy is shown."""

from pathlib import PureWindowsPath

from PySide6.QtCore import QLocale, QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QCheckBox, QLabel, QStyledItemDelegate, QTableWidget, QWidget

from beatneat.ui import messages_duplicates as words
from beatneat.ui import review_messages as msg
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.table_fit import explain_cut_titles


class PlanDelegate(QStyledItemDelegate):
    """Keep the sortable plan value under the cell widget without painting it twice."""

    def displayText(self, value: object, locale: QLocale | QLocale.Language) -> str:
        return ""


class PlanTable(QTableWidget):
    toggle_current = Signal()

    def __init__(self, rows: int, columns: int, parent: QWidget | None = None) -> None:
        super().__init__(rows, columns, parent)
        explain_cut_titles(self.horizontalHeader())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.modifiers():
            if not event.isAutoRepeat():
                self.toggle_current.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class KeepLabel(QLabel):
    """A round tick with no interactive role."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(msg.DUP_WHY_KEEP(), parent)
        self.setIndent(33)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = theme_tokens(self)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QColor(tokens["text"]))
            p.drawText(
                self.rect().adjusted(self.indent(), 0, 0, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self.text(),
            )
            p.setPen(QPen(QColor(tokens["accent"]), 1.4))
            p.translate(16, self.height() // 2)
            p.drawEllipse(QPoint(), 6, 6)
            p.drawPolyline([QPoint(-3, 0), QPoint(-1, 2), QPoint(3, -2)])


class RemoveTick(QCheckBox):
    """Use the theme's danger colour only while the box is ticked."""

    changed = Signal(str, bool)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.path = ""
        self._with_label = False
        self.setMinimumSize(24, 24)
        self.toggled.connect(self._toggled)

    def show_file(self, path: str, checked: bool, label: str = "") -> None:
        self.path = path
        self._with_label = bool(label)
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self.setText(label)
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance(label) + 34 if label else 24)
        self.setAccessibleName(
            (words.DUP_TICK_ON if checked else words.DUP_TICK_OFF)(file=PureWindowsPath(path).name)
        )
        self.setToolTip(path)

    def _toggled(self, checked: bool) -> None:
        self.changed.emit(self.path, checked)

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = theme_tokens(self)
        checked = self.isChecked()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if not self.isEnabled():
                p.setOpacity(0.55)
            if self.hasFocus():
                p.setPen(QPen(QColor(tokens["accent"]), 1))
                p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 4, 4)
            p.translate(16 if self._with_label else 12, self.height() // 2)
            p.setPen(QPen(QColor(tokens["danger" if checked else "line_strong"]), 1))
            if checked:
                p.setBrush(QColor(tokens["danger"]))
            p.drawRoundedRect(QRectF(-9.5, -9.5, 19, 19), 4, 4)
            if checked:
                ink = "#101620" if QColor(tokens["danger"]).lightness() > 149 else "#ffffff"
                p.setPen(QPen(QColor(ink), 1.8))
                p.drawPolyline([QPoint(-4, 0), QPoint(-1, 3), QPoint(5, -3)])
            font = self.font()
            if checked:
                font.setWeight(QFont.Weight.DemiBold)
            p.setFont(font)
            p.setPen(QColor(tokens["danger" if checked else "text"]))
            p.drawText(
                QRectF(17, -self.height() / 2, self.width() - 33, self.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self.text(),
            )
