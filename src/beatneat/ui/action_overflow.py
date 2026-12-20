"""A row of action buttons that moves what does not fit into a More menu (0.8.3).

The Library inventory header held 25 buttons in one ``QHBoxLayout``. Qt shrank every one of
them to about 21 px, so their labels read as fragments at any window width. This row keeps each
button at its natural width, right-aligned, and lists the buttons that do not fit in a **More**
menu, in order.

Each button sits in its own slot widget, and overflow hides the *slot*: a button's own hidden
flag stays what the application set (``openPlexSetupButton`` is shown only while Plex setup is
blocked), ``findChild`` still finds it, and ``click()`` still works. The menu is rebuilt each
time it opens, so its entries carry the buttons' current text, enabled state and tooltip.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QEvent, QObject, QSize, QTimer
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLayout,
    QMenu,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from beatneat.ui.action_icons import (
    ICON_KEY_PROPERTY,
    NO_ACTION_ICON,
    install_menu_painting,
    mark_write_action,
)


class ActionOverflowBar(QWidget):
    """Right-aligned action buttons with a More menu for the ones that do not fit."""

    def __init__(
        self, *, object_name: str, accessible_name: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAccessibleName(accessible_name)
        self.setProperty("actionOverflowLayout", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(8)
        # The slots' fixed widths must not become this bar's minimum: it shrinks to More alone.
        self._row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._row.addStretch(1)
        self._slots: list[tuple[QWidget, QWidget]] = []
        self._overflowed: list[QWidget] = []
        # The queued relayout is this bar's own timer: it is destroyed with the bar, so it never
        # fires into a window that was deleted before the event loop ran it.
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(0)
        self._relayout_timer.timeout.connect(self._relayout)

        # 0.8.21: a push button with a menu, so it has exactly the size of the buttons beside it
        # (their height, padding, font and width rule); a tool button was shorter and wider.
        # ``menuButton`` hides the push button's menu arrow (the theme), as on the tool buttons.
        self.more_button = QPushButton("More", self)
        self.more_button.setObjectName(f"{object_name}MoreButton")
        # 0.8.36 (2A): words only; no icon fits More.
        self.more_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.more_button.setAccessibleName(f"More {accessible_name.lower()}")
        self.more_button.setToolTip("Actions that do not fit at this window width.")
        self.more_button.setProperty("menuButton", True)
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName(f"{object_name}MoreMenu")
        self.more_menu.setToolTipsVisible(True)
        self.more_menu.aboutToShow.connect(self._fill_menu)
        install_menu_painting(self.more_menu)
        self.more_button.setMenu(self.more_menu)
        self.more_button.hide()
        self._row.addWidget(self.more_button)

    # QHBoxLayout-compatible: the inventory header adds its buttons with addWidget().
    def addWidget(self, widget: QWidget) -> None:
        slot = QWidget(self)
        slot.setObjectName(f"{widget.objectName() or 'action'}Slot")
        slot.setProperty("actionOverflowLayout", True)
        slot.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        slot_layout = QHBoxLayout(slot)
        slot_layout.setContentsMargins(0, 0, 0, 0)
        slot_layout.setSpacing(0)
        slot_layout.addWidget(widget)
        self._row.insertWidget(self._row.count() - 1, slot)
        self._slots.append((slot, widget))
        widget.installEventFilter(self)
        slot.installEventFilter(self)
        self._schedule()

    @property
    def overflowed(self) -> tuple[QWidget, ...]:
        """The shown widgets that are listed in the More menu, in order."""

        return tuple(self._overflowed)

    def _live(self) -> list[tuple[QWidget, QWidget]]:
        return [
            (slot, widget)
            for slot, widget in self._slots
            if shiboken6.isValid(slot) and shiboken6.isValid(widget)
        ]

    def sizeHint(self) -> QSize:
        widths = [
            widget.sizeHint().width() for _slot, widget in self._live() if not widget.isHidden()
        ]
        height = max(
            [self.more_button.sizeHint().height()]
            + [widget.sizeHint().height() for _slot, widget in self._live()]
        )
        spacing = self._row.spacing() * max(0, len(widths) - 1)
        return QSize(sum(widths) + spacing, height)

    def minimumSizeHint(self) -> QSize:
        return QSize(self.more_button.sizeHint().width(), self.sizeHint().height())

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in (
            QEvent.Type.ShowToParent,
            QEvent.Type.HideToParent,
            QEvent.Type.LayoutRequest,
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
        ):
            self._schedule()
        return False

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._schedule()

    def _schedule(self) -> None:
        if shiboken6.isValid(self._relayout_timer) and not self._relayout_timer.isActive():
            self._relayout_timer.start()

    def _relayout(self) -> None:
        # A window being torn down deletes the buttons before this bar: forget them, never touch.
        self._slots = self._live()
        if not shiboken6.isValid(self) or not shiboken6.isValid(self.more_button):
            return
        shown = [(slot, widget) for slot, widget in self._slots if not widget.isHidden()]
        for slot, widget in self._slots:
            if widget.isHidden():
                slot.hide()
        spacing = self._row.spacing()
        widths = [widget.sizeHint().width() for _slot, widget in shown]
        total = sum(widths) + spacing * max(0, len(widths) - 1)
        available = self.width()
        overflowed: list[QWidget] = []
        if total <= available:
            for (slot, _widget), width in zip(shown, widths, strict=True):
                slot.setFixedWidth(width)
                slot.show()
            self.more_button.hide()
        else:
            budget = available - self.more_button.sizeHint().width() - spacing
            used = 0
            fits = True
            for (slot, widget), width in zip(shown, widths, strict=True):
                need = width + (spacing if used else 0)
                if fits and used + need <= budget:
                    used += need
                    slot.setFixedWidth(width)
                    slot.show()
                else:
                    fits = False
                    slot.hide()
                    overflowed.append(widget)
            self.more_button.show()
        self._overflowed = overflowed
        self.updateGeometry()

    def _fill_menu(self) -> None:
        self.more_menu.clear()
        for widget in self._overflowed:
            if not shiboken6.isValid(widget) or not isinstance(widget, QAbstractButton):
                continue
            text = widget.text() or widget.accessibleName() or widget.toolTip()
            if widget.property("dangerAction") and self.more_menu.actions():
                self.more_menu.addSeparator()
            literal = text.replace("&&", "&")  # a button text is in mnemonic form
            action = self.more_menu.addAction(widget.icon(), literal.replace("&", "&&"))
            action.setObjectName(f"{widget.objectName()}MenuAction")
            action.setToolTip(widget.toolTip())
            action.setEnabled(widget.isEnabled())
            action.setProperty(ICON_KEY_PROPERTY, widget.property(ICON_KEY_PROPERTY))
            if widget.property("kind") == "remove" or widget.property("dangerAction"):
                mark_write_action(action, remove=True)  # V-01: a removal in danger
            elif widget.property("writeAction") or widget.property("kind") == "write":
                mark_write_action(action)  # V-01: a write shows in write-text
            action.triggered.connect(widget.click)
