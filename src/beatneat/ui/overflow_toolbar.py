"""One row of controls that moves the least-used ones into a More menu when narrow (0.8.64).

Duplicates' buttons above the groups list took two rows (three
at 1366 px) when one would do. This row keeps them on one line at every width:

* **Priorities.** Each control has a priority. When the row is too narrow, the lowest go into
  **More** first, whatever their place, and controls added as one group (a label and its button)
  go together. A control added with :data:`KEEP` never moves. ``ActionOverflowBar``
  (``ui/action_overflow.py``) instead keeps right-aligned buttons and moves the last ones.
* **Slots.** As in ``ActionOverflowBar``, each control sits in a slot of its own and overflow hides
  the slot: the control's own hidden flag stays the application's, ``findChild`` finds it and
  ``click()`` works. A control the application hides takes no room.
* **The menu** is rebuilt when it opens, with the controls' current words, tooltips and enabled
  states: a push button is an entry that clicks it, a check box or a checkable chip a checkable
  entry, and a label a line of text.
* The relayout runs after a resize, never inside it (a queued call on this bar's own timer).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import shiboken6
from PySide6.QtCore import QEvent, QObject, QSize, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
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
from beatneat.ui.theme import SPACE

# A control with this priority stays in the row at every width.
KEEP: Final = 1_000


@dataclass(frozen=True, slots=True)
class _Entry:
    slot: QWidget
    widget: QWidget
    priority: int
    group: str
    index: int


class OverflowToolbar(QWidget):
    """Controls on one row; what does not fit goes into More, the least-used first."""

    def __init__(
        self,
        *,
        object_name: str,
        accessible_name: str,
        more_text: str = "More",
        more_accessible_name: str = "",
        more_icon: str = NO_ACTION_ICON,
        parent: QWidget | None = None,
    ) -> None:
        """``more_text``, ``more_accessible_name`` and ``more_icon`` (an ``actionIcon`` key) name
        the overflow button: by default "More", "More <accessible name>" and words only (2A)."""

        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAccessibleName(accessible_name)
        self.setProperty("actionOverflowLayout", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(SPACE[2])
        # The slots' fixed widths must not become this bar's minimum: it shrinks to More.
        self._row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._entries: list[_Entry] = []
        self._overflowed: list[QWidget] = []
        self.external_menu = False
        self._stretches = 0
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(0)
        self._relayout_timer.timeout.connect(self._relayout)
        # A push button with a menu, the size of the buttons beside it (as ActionOverflowBar's).
        self.more_button = QPushButton(more_text, self)
        self.more_button.setObjectName(f"{object_name}MoreButton")
        self.more_button.setProperty("actionIcon", more_icon)
        self.more_button.setAccessibleName(
            more_accessible_name or f"{more_text} {accessible_name.lower()}"
        )
        self.more_button.setToolTip("The controls that do not fit at this window width.")
        self.more_button.setProperty("menuButton", True)
        self.more_menu = QMenu(self.more_button)
        self.more_menu.setObjectName(f"{object_name}MoreMenu")
        self.more_menu.setToolTipsVisible(True)
        self.more_menu.aboutToShow.connect(self._fill_menu)
        install_menu_painting(self.more_menu)
        self.more_button.setMenu(self.more_menu)
        self.more_button.hide()
        self._row.addWidget(self.more_button)

    def add(self, widget: QWidget, priority: int = KEEP, *, group: str = "") -> None:
        """Add ``widget`` at the end of the row (before More)."""

        slot = QWidget(self)
        slot.setObjectName(f"{widget.objectName() or 'control'}Slot")
        slot.setProperty("actionOverflowLayout", True)
        slot.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        slot_layout = QHBoxLayout(slot)
        slot_layout.setContentsMargins(0, 0, 0, 0)
        slot_layout.setSpacing(0)
        slot_layout.addWidget(widget)
        self._row.insertWidget(self._row.count() - 1, slot)
        index = len(self._entries)
        self._entries.append(_Entry(slot, widget, priority, group or f"#{index}", index))
        widget.installEventFilter(self)
        slot.installEventFilter(self)
        # More stays last in the Tab order, as it is last in the row.
        QWidget.setTabOrder(widget, self.more_button)
        self._schedule()

    def add_stretch(self) -> None:
        """The spare width goes here (the controls after it sit at the row's end)."""

        self._row.insertStretch(self._row.count() - 1, 1)
        self._stretches += 1

    @property
    def controls(self) -> tuple[QWidget, ...]:
        """Every control of the row, in its order (shown, hidden or in More)."""

        return tuple(entry.widget for entry in self._live())

    @property
    def overflowed(self) -> tuple[QWidget, ...]:
        """The controls the application shows that are in More, in the row's order."""

        return tuple(self._overflowed)

    def _live(self) -> list[_Entry]:
        return [
            entry
            for entry in self._entries
            if shiboken6.isValid(entry.slot) and shiboken6.isValid(entry.widget)
        ]

    @staticmethod
    def _width(widget: QWidget) -> int:
        hint = widget.sizeHint().expandedTo(widget.minimumSize()).boundedTo(widget.maximumSize())
        return max(0, hint.width())

    def _shown(self) -> list[_Entry]:
        return [entry for entry in self._live() if not entry.widget.isHidden()]

    def _total(self, entries: list[_Entry]) -> int:
        widths = sum(self._width(entry.widget) for entry in entries)
        # A stretch between the controls takes one more spacing.
        gaps = max(0, len(entries) - 1) + (self._stretches if entries else 0)
        return widths + self._row.spacing() * gaps

    def sizeHint(self) -> QSize:
        shown = self._shown()
        height = max(
            [self.more_button.sizeHint().height()]
            + [entry.widget.sizeHint().height() for entry in shown]
        )
        return QSize(self._total(shown), height)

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

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._schedule()

    def _schedule(self) -> None:
        if shiboken6.isValid(self._relayout_timer) and not self._relayout_timer.isActive():
            self._relayout_timer.start()

    def _relayout(self) -> None:
        # A window being torn down deletes the controls before this bar: never touch them.
        self._entries = self._live()
        if not shiboken6.isValid(self) or not shiboken6.isValid(self.more_button):
            return
        for entry in self._entries:
            if entry.widget.isHidden():
                entry.slot.hide()
        kept = self._shown()
        moved: list[_Entry] = []
        budget = self.width()
        if self._total(kept) > budget:
            if not self.external_menu:
                budget -= self.more_button.sizeHint().width() + self._row.spacing()
            # The lowest priority first; of equal ones, the later control first.
            for entry in sorted(kept, key=lambda item: (item.priority, -item.index)):
                if self._total(kept) <= budget or entry.priority >= KEEP:
                    break
                if entry in kept:
                    together = [item for item in kept if item.group == entry.group]
                    for item in together:
                        kept.remove(item)
                    moved.extend(together)
        widths: list[int] = [self._width(entry.widget) for entry in kept]
        natural: int = sum(widths)
        overdraft = self._total(kept) - budget
        if overdraft > 0 and natural > 0:
            # Narrower than the controls that always stay (an extreme width): each gives up a
            # share, so the row never asks its parent for more than it has.
            room = max(0, natural - overdraft)
            widths = [width * room // natural for width in widths]
        for entry, width in zip(kept, widths, strict=True):
            entry.slot.setFixedWidth(width)
            entry.slot.show()
        for entry in moved:
            entry.slot.hide()
        moved.sort(key=lambda item: item.index)
        self._overflowed = [entry.widget for entry in moved]
        self.more_button.setVisible(bool(moved) and not self.external_menu)
        self.updateGeometry()

    def _fill_menu(self) -> None:
        self.more_menu.clear()
        self.add_overflow_actions(self.more_menu)

    def add_overflow_actions(self, menu: QMenu) -> None:
        for widget in self._overflowed:
            if not shiboken6.isValid(widget):
                continue
            if isinstance(widget, QLabel):
                if widget.text():
                    note = menu.addAction(widget.text().replace("&", "&&"))
                    note.setObjectName(f"{widget.objectName()}MenuNote")
                    note.setToolTip(widget.toolTip())
                    note.setEnabled(False)
                continue
            if not isinstance(widget, QAbstractButton):
                continue
            text = widget.text() or widget.accessibleName() or widget.toolTip()
            literal = text.replace("&&", "&")  # a button's text is in mnemonic form
            action = menu.addAction(widget.icon(), literal.replace("&", "&&"))
            action.setObjectName(f"{widget.objectName()}MenuAction")
            action.setToolTip(widget.toolTip())
            action.setEnabled(widget.isEnabled())
            action.setProperty(ICON_KEY_PROPERTY, widget.property(ICON_KEY_PROPERTY))
            if widget.isCheckable():
                action.setCheckable(True)
                action.setChecked(widget.isChecked())
            if widget.property("kind") == "remove":
                mark_write_action(action, remove=True)
            elif widget.property("kind") == "write":
                mark_write_action(action)
            action.triggered.connect(widget.click)
