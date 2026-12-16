"""The two columns of a Settings form: names and descriptions, then the controls (0.8.58).

Every form of a group puts its names column at one width (``column_width``). By default it is
as wide as the group's widest name or description line, plus ``FIT_GAP`` (``fitted_share``), within
the upper share bound and what leaves the controls their minimum width; the controls column takes
the rest. Once the user drags a ``ColumnDivider`` its share of that width is remembered (interface
state, not a setting: ``db/ui_state_repository.SettingsColumnsStateRepository``) and every group
follows it; Reset column widths goes back to the fitted default.

A control is never wider than it needs to be (``cap_control``): a choice box or a number box fits
its content within a cap, a text box takes a readable width, a button its own, and the rest of the
controls column stays empty, so a short choice box does not stretch across a 2560-pixel screen.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QMouseEvent, QRegion
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLineEdit,
    QListWidget,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QRadioButton,
    QTextEdit,
    QWidget,
)

from beatneat.db.ui_state_repository import (
    SETTINGS_COLUMNS_MAX_SHARE as MAX_SHARE,
)
from beatneat.db.ui_state_repository import (
    SETTINGS_COLUMNS_MIN_SHARE as MIN_SHARE,
)
from beatneat.db.ui_state_repository import (
    valid_settings_columns_share as valid_share,
)
from beatneat.ui.layout_items import form_row_widget

# 0.8.59: the room the default names column keeps after its widest line, in pixels (the divider
# then sits in the form's gap just to its right).
FIT_GAP: Final = 8
# The narrowest controls column, in average characters (a choice box shrunk to its words).
CONTROL_MINIMUM_CHARACTERS: Final = 16
# Caps, in average characters of the control's font (the control's frame and arrow on top).
COMBO_CAP_CHARACTERS: Final = 48
COMBO_FLOOR_CHARACTERS: Final = 12
SPIN_CAP_CHARACTERS: Final = 22
SPIN_FLOOR_CHARACTERS: Final = 10
LINE_CAP_CHARACTERS: Final = 52
TEXT_CAP_CHARACTERS: Final = 72
ROW_CAP_CHARACTERS: Final = 72
PROGRESS_CAP_CHARACTERS: Final = 40
_FRAME: Final = 48
# The divider's width (its line is drawn in its middle by the style sheet: settings_styles.py).
DIVIDER_WIDTH: Final = 10
# One keyboard step of the divider, and a Shift step, in pixels.
STEP_PIXELS: Final = 16
LARGE_STEP_PIXELS: Final = 64
RESET_TEXT: Final = "Reset column widths"
DIVIDER_TOOLTIP: Final = (
    "Drag to give the names and descriptions more or less of the width. Left and Right move it "
    "when it has the focus; double-click, Home or Reset column widths puts it back just to the "
    "right of the widest description."
)


def clamp_share(share: float) -> float:
    return min(MAX_SHARE, max(MIN_SHARE, share))


def fitted_share(usable: int, natural: int) -> float:
    """The default share (0.8.59): the names column ``natural`` pixels wide (its widest name or
    description line) plus ``FIT_GAP``, out of ``usable``. Only the upper bound applies (the
    owner: "just slightly wider than the widest description, if the screen width allows it"),
    so a group of short descriptions on a wide screen is not widened to ``MIN_SHARE``; the
    lower bound is for a dragged divider."""

    if usable <= 0:
        return MIN_SHARE
    return min(MAX_SHARE, (natural + FIT_GAP) / usable)


def column_width(usable: int, share: float, *, minimum: int, control_minimum: int) -> int:
    """The names column's width: ``share`` of ``usable`` (the width of both columns, without the
    gap between them), within ``minimum`` and what leaves the controls ``control_minimum``."""

    width = round(usable * share)
    highest = usable - control_minimum
    if highest < minimum:
        return max(1, minimum)
    return min(highest, max(minimum, width))


def control_minimum(widget: QWidget) -> int:
    return widget.fontMetrics().averageCharWidth() * CONTROL_MINIMUM_CHARACTERS + _FRAME


def _characters(widget: QWidget, count: int) -> int:
    return widget.fontMetrics().averageCharWidth() * count + _FRAME


def _fit(widget: QWidget, floor: int, cap: int) -> int:
    return min(cap, max(floor, widget.sizeHint().width()))


def control_cap(widget: QWidget) -> int | None:
    """The widest ``widget`` gets in the controls column, or None (no cap: wrapping text, a check
    box, a row of its own kind)."""

    if isinstance(widget, QComboBox):
        cap = _characters(widget, COMBO_CAP_CHARACTERS)
        if widget.isEditable():
            return cap
        return _fit(widget, _characters(widget, COMBO_FLOOR_CHARACTERS), cap)
    if isinstance(widget, QAbstractSpinBox):
        return _fit(
            widget,
            _characters(widget, SPIN_FLOOR_CHARACTERS),
            _characters(widget, SPIN_CAP_CHARACTERS),
        )
    if isinstance(widget, QLineEdit):
        return _characters(widget, LINE_CAP_CHARACTERS)
    if isinstance(widget, QPlainTextEdit | QTextEdit | QListWidget):
        return _characters(widget, TEXT_CAP_CHARACTERS)
    if isinstance(widget, QProgressBar):
        return _characters(widget, PROGRESS_CAP_CHARACTERS)
    if isinstance(widget, QAbstractButton) and not isinstance(widget, QCheckBox | QRadioButton):
        return max(widget.minimumSizeHint().width(), widget.sizeHint().width())
    if widget.layout() is not None and not widget.hasHeightForWidth():
        # A row of a box and its buttons: a readable width, never under what its parts need; its
        # box grows within it (capping the box alone would spread the row's parts across the
        # width). A row whose height follows its width (wrapping words) keeps the column's
        # width: a form measures a row's height at the column's width, not at a cap.
        return max(widget.minimumSizeHint().width(), _characters(widget, ROW_CAP_CHARACTERS))
    return None


def cap_control(widget: QWidget) -> None:
    """Give ``widget`` its maximum width in the controls column (``control_cap``)."""

    cap = control_cap(widget)
    if cap is not None:
        widget.setMaximumWidth(max(cap, widget.minimumWidth()))


class ColumnDivider(QWidget):
    """The handle between a Settings form's names column and its controls column.

    It sits in the gap between the two columns, its line hidden beside a row whose control runs
    under it (a long note, a row wrapped under its name). Dragging it, or Left and Right when it
    has the focus, changes the names column's width in every form; a double-click, Home or the
    menu's Reset column widths puts it back to the default, just right of the widest description.
    """

    dragged = Signal(int)
    stepped = Signal(int)
    reset_requested = Signal()
    released = Signal()

    def __init__(self, form_widget: QWidget) -> None:
        super().__init__(form_widget)
        self.setObjectName("settingsColumnDivider")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.setAccessibleName("Column divider")
        self.setAccessibleDescription(DIVIDER_TOOLTIP)
        self.setToolTip(DIVIDER_TOOLTIP)
        self.setProperty("dragging", False)
        self._form = form_widget
        self._press: tuple[float, int] | None = None
        self.column = 0
        # The form's rows move after its layout runs: placed again on the next turn.
        self._replace = QTimer(self)
        self._replace.setSingleShot(True)
        self._replace.setInterval(0)
        self._replace.timeout.connect(self._place_again)
        form_widget.installEventFilter(self)

    def place(self, column: int, *, shown: bool) -> None:
        """Sit at the right of a names column ``column`` pixels wide (in the form's contents)."""

        self.column = column
        form = self._form.layout()
        if not shown or column <= 0 or not isinstance(form, QFormLayout):
            self.hide()
            return
        gap = max(form.horizontalSpacing(), 0)
        left = self._form.contentsRect().left() + form.contentsMargins().left() + column
        self.setGeometry(left + (gap - DIVIDER_WIDTH) // 2, 0, DIVIDER_WIDTH, self._form.height())
        self._mask_crossing_rows(form)
        self.show()
        self.raise_()

    def _mask_crossing_rows(self, form: QFormLayout) -> None:
        """Leave out the rows whose control or note runs under the divider."""

        region = QRegion(self.rect())
        names = (
            form_row_widget(form, row, QFormLayout.ItemRole.LabelRole)
            for row in range(form.rowCount())
        )
        if all(name is None or name.isHidden() for name in names):
            # Only rows across both columns: no line, not even above and below them.
            self.setMask(QRegion(-1, -1, 1, 1))
            return
        for row in range(form.rowCount()):
            for role in (QFormLayout.ItemRole.FieldRole, QFormLayout.ItemRole.SpanningRole):
                widget = form_row_widget(form, row, role)
                if widget is None or widget.isHidden():
                    continue
                area = widget.geometry()
                if area.left() < self.geometry().right() and area.right() > self.x():
                    band = QRect(0, area.top() - 4, self.width(), area.height() + 8)
                    region = region.subtracted(QRegion(band))
        self.setMask(region)

    def _place_again(self) -> None:
        if self.isVisibleTo(self._form):
            self.place(self.column, shown=True)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._form and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.LayoutRequest,
        ):
            self._replace.start()
        return False

    def _set_dragging(self, dragging: bool) -> None:
        self.setProperty("dragging", dragging)
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = (event.globalPosition().x(), self.column)
            self._set_dragging(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press is not None:
            start, column = self._press
            self.dragged.emit(round(column + event.globalPosition().x() - start))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._press is not None and event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            self._set_dragging(False)
            self.released.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        large = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        step = LARGE_STEP_PIXELS if large else STEP_PIXELS
        if event.key() == Qt.Key.Key_Left:
            self.stepped.emit(-step)
        elif event.key() == Qt.Key.Key_Right:
            self.stepped.emit(step)
        elif event.key() == Qt.Key.Key_Home:
            self.reset_requested.emit()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        menu.setObjectName("settingsColumnDividerMenu")
        reset = menu.addAction(RESET_TEXT)
        reset.triggered.connect(self.reset_requested.emit)
        menu.exec(event.globalPos() if event.reason() == event.Reason.Mouse else self._menu_at())
        menu.deleteLater()

    def _menu_at(self) -> QPoint:
        return self.mapToGlobal(QPoint(self.width(), min(self.height(), 24)))


__all__ = [
    "FIT_GAP",
    "MAX_SHARE",
    "MIN_SHARE",
    "RESET_TEXT",
    "ColumnDivider",
    "cap_control",
    "clamp_share",
    "column_width",
    "control_cap",
    "control_minimum",
    "fitted_share",
    "valid_share",
]
