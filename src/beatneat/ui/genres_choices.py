"""A shared choice of the Genre explorer's view bar that says when, and why, it does not apply
(0.8.64).

Count, Year, Families or Styles and the year range are shared by every view, but not every view
can follow each of them (the Network always shows styles, Flow has its own Artists or Albums
switch). The section hides choices the current view never uses. :class:`SharedChoice` holds a
choice's caption and control. A temporarily unavailable choice stays visible (muted words, a dashed
border), its reason is its tooltip and accessible description, and a click on it emits
``blocked(reason)`` so the view can say why in its note.

A disabled widget gets no clicks (a disabled button even swallows them), so
:class:`DisabledClicks` watches the control and its parts and reports a press on any disabled
one.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QHelpEvent, QMouseEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolTip, QWidget

from beatneat.ui import review_messages as msg


class DisabledClicks(QObject):
    """Calls ``clicked(global point)`` when a left press lands on a disabled part of the watched
    widgets (and shows nothing else: the press goes no further)."""

    def __init__(self, clicked: Callable[[QPoint], None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._clicked = clicked

    def watch(self, root: QWidget) -> None:
        """Watch ``root`` and every widget inside it (again after parts were added)."""

        for widget in (root, *root.findChildren(QWidget)):
            if not widget.property("genresDisabledClicks"):
                widget.installEventFilter(self)
                widget.setProperty("genresDisabledClicks", True)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and isinstance(watched, QWidget)
            and not watched.isEnabled()
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._clicked(event.globalPosition().toPoint())
            return True
        return super().eventFilter(watched, event)


class SharedChoice(QWidget):
    """A caption and its control (see the module)."""

    # The reason, when a click lands on the control while it does not apply.
    blocked = Signal(str)

    def __init__(
        self, name: str, caption: str, control: QWidget, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("genresSharedChoice")
        self.setProperty("choice", name)
        self.name = name
        self.control = control
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.caption = QLabel(caption)
        self.caption.setObjectName("genresTimeControlLabel")
        self.caption.setVisible(bool(caption))
        self.caption.setBuddy(control)
        layout.addWidget(self.caption)
        layout.addWidget(control)
        self._tooltip = control.toolTip()
        self._reason = ""
        self._clicks = DisabledClicks(self._pressed, self)

    def set_tooltip(self, text: str) -> None:
        """The control's own tooltip while it applies."""

        self._tooltip = text
        if not self._reason:
            self.control.setToolTip(text)
            self.caption.setToolTip(text)

    @property
    def applies(self) -> bool:
        return not self._reason

    @property
    def reason(self) -> str:
        return self._reason

    def set_applies(self, applies: bool, reason: str = "") -> None:
        """Enable the control, or disable it and say why (``reason``, a short sentence)."""

        self._reason = "" if applies else reason or msg.GCARDS_UNUSED()
        self.control.setEnabled(applies)
        self.caption.setEnabled(applies)
        tip = self._tooltip if applies else self._reason
        self.control.setToolTip(tip)
        self.caption.setToolTip(tip)
        self.setToolTip("" if applies else self._reason)
        self.control.setAccessibleDescription("" if applies else self._reason)
        for part in self.control.findChildren(QWidget):
            part.setToolTip(tip)
        self._clicks.watch(self)

    def _pressed(self, point: QPoint) -> None:
        if self._reason:
            QToolTip.showText(point, self._reason, self)
            self.blocked.emit(self._reason)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # A press beside the disabled control (on the holder or its caption).
        if self._reason and event.button() == Qt.MouseButton.LeftButton:
            self._pressed(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and self._reason and isinstance(event, QHelpEvent):
            QToolTip.showText(event.globalPos(), self._reason, self)
            return True
        return super().event(event)


__all__ = ["DisabledClicks", "SharedChoice"]
