"""A check box whose words wrap when its row is narrower than its one line (0.8.x unreleased, U).

0.8.26 let Settings beside Help give up width (long choice boxes shrink, long paths wrap), but two
long check boxes in the Library and Plex groups still held their groups wider than the pane, so
those groups scrolled sideways. A ``WrappingCheckBox`` is a ``QCheckBox`` (every caller keeps
``isChecked``, ``toggled``, ``text`` and its object name) that:

* with room for its line, is drawn and sized exactly as a ``QCheckBox`` (the style paints it;
  its height stays its line's in a taller row, as a ``QCheckBox``'s does);
* narrower, wraps its words under the first line beside the box (its height follows its width:
  ``heightForWidth``), the box level with the first line, the whole area clickable;
* can shrink to ``MIN_CHARACTERS`` average characters of text before its row needs more width.

0.8.34 (part SB): its measurements are kept per width until its text, font or style changes.
Layouts ask a check box for its height many times (the workspace stack asks every page, shown or
not, when another page is built or the window's width changes): Settings' check boxes measured
their text again each time, about a second of an Analytics first open on production.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QPaintEvent, QPalette, QResizeEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStyleOptionFocusRect,
    QStylePainter,
    QWidget,
)

# The narrowest the text gets, in average characters, before the row needs more width.
MIN_CHARACTERS: Final = 16
_TEXT_FLAGS: Final = (
    Qt.AlignmentFlag.AlignLeft
    | Qt.AlignmentFlag.AlignTop
    | Qt.TextFlag.TextWordWrap
    | Qt.TextFlag.TextShowMnemonic
)


class WrappingCheckBox(QCheckBox):
    """A ``QCheckBox`` whose text wraps when narrower than its line (see the module)."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        # Its height is exactly what its width needs (never taller, as a QCheckBox, so a row
        # taller than its line leaves it where a QCheckBox sits): the size hint follows the
        # width it has, and a resize that changes it asks the layout again.
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._seen_width = -1
        # 0.8.34 (part SB): the measurements of the current text, font and style.
        self._measured_for: tuple[str, str, int, bool] | None = None
        self._measured: dict[object, object] = {}

    def _measures(self) -> dict[object, object]:
        # 0.8.37 (part UX): the key alone says when to measure again (no ``changeEvent``: a
        # call into Python for every change event of every check box, about 450 while the
        # window was built and styled). A new Text size changes the font's key, the window's
        # first style sheet the style and its polish the polished state (a box measured before
        # its polish, in a Settings group placed later, measured with the platform's metrics);
        # a theme gives every widget the same sizes (one template), so a theme switch keeps
        # the measurements.
        key = (
            self.text(),
            self.font().key(),
            id(self.style()),
            self.testAttribute(Qt.WidgetAttribute.WA_WState_Polished),
        )
        if key != getattr(self, "_measured_for", None):
            self._measured_for = key
            self._measured = {}
        return self._measured

    # -- geometry --------------------------------------------------------------------------

    def _option(self, rect: QRect | None = None) -> QStyleOptionButton:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        if rect is not None:
            option.rect = rect
        return option

    def _line(self) -> QSize:
        """The size of the box on one line: what ``QCheckBox`` asks for."""

        measures = self._measures()
        line = measures.get("line")
        if not isinstance(line, QSize):
            line = measures["line"] = super().sizeHint()
        return QSize(line)

    def _text_left(self, line_height: int) -> int:
        measures = self._measures()
        key = ("left", line_height)
        left = measures.get(key)
        if not isinstance(left, int):
            option = self._option(QRect(0, 0, self._line().width(), line_height))
            contents = self.style().subElementRect(
                QStyle.SubElement.SE_CheckBoxContents, option, self
            )
            left = measures[key] = max(0, contents.left())
        return left

    def _text_height(self, width: int) -> int:
        bounds = self.fontMetrics().boundingRect(
            QRect(0, 0, max(1, width), 100_000), int(_TEXT_FLAGS), self.text()
        )
        return bounds.height()

    def _wrapped(self, width: int) -> bool:
        return bool(self.text()) and width < self._line().width()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        measures = self._measures()
        known = measures.get(width)
        if isinstance(known, int):
            return known
        line = self._line()
        if not self._wrapped(width):
            height = line.height()
        else:
            text_width = width - self._text_left(line.height())
            first = self.fontMetrics().height()
            # As the style places one line (centred in the box's height), then the lines under
            # it.
            top = max(0, (line.height() - first) // 2)
            height = max(line.height(), top + self._text_height(text_width) + top)
        measures[width] = height
        return height

    def sizeHint(self) -> QSize:
        # Its height at the width it has: with room its line's (its policy keeps it from
        # growing, as a QCheckBox in a taller row), wrapped what its lines need.
        line = self._line()
        return QSize(line.width(), self.heightForWidth(self.width()))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.width() != self._seen_width:
            previous = self._seen_width
            self._seen_width = self.width()
            # Only a change in wrapping changes the height of the size hint.
            # A redundant request here lays out every enclosing form again.
            if previous < 0 or self.heightForWidth(previous) != self.heightForWidth(self.width()):
                self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        line = self._line()
        if not self.text():
            return super().minimumSizeHint()
        narrowest = self._text_left(line.height()) + (
            self.fontMetrics().averageCharWidth() * MIN_CHARACTERS
        )
        width = min(line.width(), narrowest)
        return QSize(width, self.heightForWidth(width))

    # -- painting and clicks --------------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self._wrapped(self.width()):
            line = self._line()
            if self.height() <= line.height():
                super().paintEvent(event)  # room for its line: exactly a QCheckBox
                return
            # A form gives a height-for-width field its row's whole height: drawn in its line at
            # the top, where a QCheckBox of its line's height sits in that row.
            line_painter = QStylePainter(self)
            line_painter.drawControl(
                QStyle.ControlElement.CE_CheckBox,
                self._option(QRect(0, 0, self.width(), line.height())),
            )
            return
        painter = QStylePainter(self)
        line = self._line()
        # The box, level with the first line, as the style draws it on one line.
        first_line = QRect(0, 0, self.width(), line.height())
        option = self._option(first_line)
        indicator = self._option(first_line)
        indicator.rect = self.style().subElementRect(
            QStyle.SubElement.SE_CheckBoxIndicator, option, self
        )
        painter.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, indicator)
        left = self._text_left(line.height())
        top = max(0, (line.height() - self.fontMetrics().height()) // 2)
        text_rect = QRect(left, top, max(1, self.width() - left), self.height() - top)
        painter.drawItemText(
            text_rect,
            int(_TEXT_FLAGS),
            self.palette(),
            self.isEnabled(),
            self.text(),
            QPalette.ColorRole.WindowText,
        )
        if self.hasFocus():
            focus = QStyleOptionFocusRect()
            focus.initFrom(self)
            bounds = self.fontMetrics().boundingRect(text_rect, int(_TEXT_FLAGS), self.text())
            focus.rect = bounds.adjusted(-2, -1, 2, 1)
            painter.drawPrimitive(QStyle.PrimitiveElement.PE_FrameFocusRect, focus)

    def hitButton(self, pos: QPoint) -> bool:
        if self._wrapped(self.width()):
            return self.rect().contains(pos)
        return super().hitButton(pos)


__all__ = ["MIN_CHARACTERS", "WrappingCheckBox"]
