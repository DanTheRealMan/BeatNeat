"""The main menu at the left of the window (0.9.13).

From top to bottom: the pages in one box for each group, the box that says a problem in words,
and the button that makes the menu narrow or wide.

* **Two forms.** The wide menu has names and exact numbers. The narrow one keeps the names
  below the pictures and shows numbers as badges. The setting "Main menu" chooses: *Fit the
  window* (a small window gets the narrow form by itself), *Always wide* or *Always narrow*.
  The button makes the same choice; pressed back to what the window gives by itself, it
  returns to *Fit the window*.
* **The width never follows a number.** Room for "312,480" is kept beside every name that can
  count, so the page beside the menu stays where it is.
* **A low window.** First the gaps between the boxes shrink, then the problem box becomes one
  line, then the list scrolls.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPaintEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.menu_layout import MenuChoice, choice_for, narrow_wanted
from beatneat.ui.menu_list import MenuList
from beatneat.ui.menu_notice import MenuNotice, MenuNoticeBox
from beatneat.ui.navigation_map import (
    NAV_BOXES,
    RAIL_MIN_WIDTH,
    NavigationRail,
    Workspace,
    shortcut_hint,
)
from beatneat.ui.widget_paint import widget_painter

# The button's picture: its size, its place and the space before the words (Medium text).
_CHEVRON: Final = 14
_CHEVRON_LEFT: Final = 14
_CHEVRON_GAP: Final = 8


class _MenuButton(QPushButton):
    """ "Collapse menu" at the bottom, its words in line with the pages' names at every size."""

    def __init__(self) -> None:
        super().__init__()
        self.scale = 1.0
        # The narrow menu's button is its picture alone.
        self.narrow = False
        # The outline marks the keyboard's place, so a click with the mouse takes no focus.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def _px(self, value: int) -> int:
        return round(value * self.scale)

    def sizeHint(self) -> QSize:
        words_width = self.fontMetrics().horizontalAdvance(self.text())
        around = 2 * _CHEVRON_LEFT + _CHEVRON + _CHEVRON_GAP
        return QSize(self._px(around) + words_width, super().sizeHint().height())

    def paintEvent(self, event: QPaintEvent) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        option.icon = QIcon()
        colours = theme_tokens(self)
        side = self._px(_CHEVRON)
        top = (self.height() - side) // 2
        with widget_painter(self) as painter:
            self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)
            left = (self.width() - side) // 2 if self.narrow else self._px(_CHEVRON_LEFT)
            self.icon().paint(painter, QRect(left, top, side, side))
            if self.narrow:
                return
            left += side + self._px(_CHEVRON_GAP)
            painter.setFont(self.font())
            painter.setPen(QColor(colours["text" if self.underMouse() else "text2"]))
            painter.drawText(
                QRect(left, 0, self.width() - left, self.height()),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                self.text(),
            )


class MainMenu(QWidget):
    """The pages, the problem box and the button, in one of two forms."""

    # The button was pressed: the choice to save.
    form_chosen = Signal(str)
    notice_clicked = Signal()

    def __init__(self, icon_loader: Callable[[str], QIcon], *, choice: str = "fit_window") -> None:
        super().__init__()
        self.setObjectName("navigationPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._choice = choice
        self._place: QWidget | None = None
        self._fitting = False
        self.wide_width = RAIL_MIN_WIDTH

        column = QVBoxLayout(self)
        # The line at the right edge is the menu's own.
        column.setContentsMargins(0, 0, 1, 0)
        column.setSpacing(0)
        self.list = MenuList([[int(row) for row in box] for box in NAV_BOXES])
        self.list.setObjectName("navigationRail")
        self.list.setAccessibleName(words.NAV_RAIL())
        self.list.setToolTip(shortcut_hint())
        self.list.setMovement(MenuList.Movement.Static)
        # The rows come from the workspace map; Research keeps a hidden one.
        self.rail = NavigationRail(self.list, icon_loader)
        column.addWidget(self.list, 1)
        self.notice = MenuNoticeBox()
        self.notice.clicked.connect(self.notice_clicked)
        self._notice_row = QHBoxLayout()
        self._notice_row.addWidget(self.notice)
        column.addLayout(self._notice_row)
        self.button = _MenuButton()
        self.button.setObjectName("navigationCollapseButton")
        self.button.setToolTip(words.NAV_COLLAPSE_TIP())
        self.button.clicked.connect(self.toggle)
        self._button_row = QHBoxLayout()
        self._button_row.addWidget(self.button)
        column.addLayout(self._button_row)
        self._name_button()
        self.rail.keep_fitted(self._fit)

    # The form ---------------------------------------------------------------------------------

    @property
    def narrow(self) -> bool:
        return self.rail.collapsed

    @property
    def choice(self) -> str:
        return self._choice

    def follow(self, place: QWidget) -> None:
        """Fit the menu to the window that holds ``place``, now and whenever it changes."""

        self._place = place
        place.installEventFilter(self)
        self._fit_form()

    def set_choice(self, choice: str) -> None:
        """The setting "Main menu"."""

        self._choice = choice
        self._fit_form()

    def toggle(self) -> None:
        """The button: the other form, and the choice that keeps it."""

        narrow = not self.narrow
        fitting = narrow_wanted(
            "fit_window", self._window_width(), self.wide_width, narrow_now=self.narrow
        )
        choice: MenuChoice = choice_for(narrow, fitting=fitting)
        self._choice = choice
        self._show_form(narrow)
        self.form_chosen.emit(choice)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._place and event.type() == QEvent.Type.Resize:
            self._fit_form()
        return False

    def _window_width(self) -> int:
        # The window has its size before its parts are laid out for the first time.
        place = self._place
        return 1_000_000 if place is None else place.window().width()

    def _fit_form(self, *, opening: bool = False) -> None:
        # While the window opens there is no form to stay in yet.
        now = None if opening or not self.isVisible() else self.narrow
        self._show_form(
            narrow_wanted(self._choice, self._window_width(), self.wide_width, narrow_now=now)
        )

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit_form(opening=True)

    def _show_form(self, narrow: bool) -> None:
        if narrow == self.narrow:
            return
        self.setUpdatesEnabled(False)
        try:
            self.list.setProperty("collapsed", True if narrow else None)
            self.rail.set_collapsed(narrow)
            self._name_button()
            self.rail.fit_now()
        finally:
            self.setUpdatesEnabled(True)

    def _name_button(self) -> None:
        narrow = self.narrow
        self.button.narrow = narrow
        self.button.setText("" if narrow else words.NAV_COLLAPSE())
        self.button.setAccessibleName(
            words.NAV_EXPAND_NAME() if narrow else words.NAV_COLLAPSE_NAME()
        )
        key = "expand" if narrow else "collapse"
        self.button.setProperty("actionIcon", key)
        self.button.setProperty("narrow", True if narrow else None)
        set_action_icon(self.button, key)
        style = self.button.style()
        style.unpolish(self.button)
        style.polish(self.button)

    # The size ---------------------------------------------------------------------------------

    def _fit(self, _width: int = 0) -> None:
        """Measure again: the words, the Text size or the form changed."""

        if self._fitting:
            return
        self._fitting = True
        try:
            sizes = self.list.sizes
            self.wide_width = self.rail.needed_width(narrow=False)
            self.button.scale = sizes.scale
            self.button.setFixedHeight(sizes.button)
            self._button_row.setContentsMargins(sizes.side, sizes.foot, sizes.side, sizes.foot)
            needed = self.rail.needed_width()
            if not self.narrow:
                self.button.ensurePolished()
                needed = max(needed, self.button.sizeHint().width() + 2 * sizes.side + 1)
                self.wide_width = needed
            self.setFixedWidth(needed)
            self._fit_height()
        finally:
            self._fitting = False
        self._fit_form()

    def _fit_height(self) -> None:
        """Give the problem box its height: whole, or one line in a low window."""

        sizes = self.list.sizes
        shown = bool(self.notice.notice.state) and not self.narrow
        self.notice.setVisible(shown)
        if not shown:
            self._notice_row.setContentsMargins(0, 0, 0, 0)
            return
        self._notice_row.setContentsMargins(sizes.side, sizes.side, sizes.side, 0)
        width = self.width() - 1 - 2 * sizes.side
        foot = sizes.button + 2 * sizes.foot
        room = self.height() - foot - sizes.side - self.list.least_height()
        height = self.notice.fit(self.list.font(), sizes, width, short=False)
        if height > room:
            height = self.notice.fit(self.list.font(), sizes, width, short=True)
        self.notice.setFixedHeight(height)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().height() != event.oldSize().height():
            self._fit_height()

    # What it says -----------------------------------------------------------------------------

    def show_notice(self, notice: MenuNotice) -> None:
        """What Needs you says: a box in the wide menu, a sign on Home in the narrow one."""

        self.rail.set_state(
            Workspace.HOME, notice.state, notice.count, notice.spoken, tip=notice.spoken
        )
        if self.notice.show_notice(notice):
            self._fit_height()

    def show_jobs(self, count: int, share: float | None) -> None:
        """The jobs that run in this window: the ring on Activity."""

        spoken = words.NAV_JOBS(n=count) if count else ""
        self.rail.set_state(
            Workspace.ACTIVITY, "job" if count else "", count, spoken, share=share, tip=spoken
        )


__all__ = ["MainMenu"]
