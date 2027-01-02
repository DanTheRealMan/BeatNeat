"""Completion messages (0.8.4 part B): what a job did, in a corner of the window.

A message says what happened in the past tense with its count ("Wrote 3 tracks."), a detail line
(what was left out, where to look), View (opens the matching place) and, after a write, an amber
Undo that goes through the same Undo path and confirmation as everywhere else.

* It stays ``MESSAGE_LIFETIME_MS`` (8 s), and the clock pauses while the pointer is over it or the
  keyboard focus is inside it.
* At most ``MAX_MESSAGES`` (3) stack, bottom-right above the activity strip; the newest is at the
  bottom and a fourth retires the oldest.
* Each is announced to assistive technology when it appears, is reachable with Tab and with
  ``FOCUS_SHORTCUT`` (the newest), and Esc dismisses the focused one.
* Errors are never completion messages: they wait as notices in the Needs you list
  (``ui/needs_you.py``). 0.8.62: a **new failure** there also
  shows a short failure message (``ui/needs_you_messages.py``) in this stack: the danger tone
  (``tone="danger"``: a cross on solid red beside the title, the ``danger`` edge on
  ``danger_bg``, the words in the text colours), **Open** (the list at that failure) and Dismiss,
  for a shorter time (its own ``lifetime_ms``). The notice stays in the list, so nothing is lost
  when the message goes. A message that names several failures shows in place of the one before
  (``ToastHost.update_message``), with its clock started again.
* No message slides or fades in: each appears in place, so Windows' animation setting and the
  reduced-motion setting have nothing to stop.

``ToastHost`` floats over its parent (it is not in a layout); the window keeps it above the
activity strip with ``set_bottom_margin``. The guided tour shows an example message there
(``show_sample``): its View and Undo are shown disabled and connected to nothing, it has no clock,
and ``remove_sample`` takes it away. Everything is styled from the theme through object
names and properties (``ui/shell_styles.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Final, Literal

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAccessible,
    QAccessibleAnnouncementEvent,
    QEnterEvent,
    QKeyEvent,
    QPalette,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as msg
from beatneat.ui.history_buttons import HistoryButton
from beatneat.ui.home_health_icons import IconTile

MESSAGE_LIFETIME_MS: Final = 8_000
MAX_MESSAGES: Final = 3
MESSAGE_WIDTH: Final = 380
FOCUS_SHORTCUT: Final = "Ctrl+Shift+M"
_EDGE_MARGIN: Final = 16
_SPACING: Final = 8
# The failure icon's tile beside the title (a cross on solid red, as Needs you shows a failure).
_ICON_TILE: Final = 24
_ICON_SIZE: Final = 14

ToastTone = Literal["neutral", "danger"]


@dataclass(frozen=True, slots=True)
class CompletionMessage:
    """One completion message."""

    title: str
    detail: str = ""
    # Opens the place that shows the result; no View button without it.
    view: Callable[[], None] | None = None
    view_label: str = msg.HOME_VIEW.text
    # The write's Undo (its own confirmation follows); no Undo button without it.
    undo: Callable[[], None] | None = None
    undo_label: str = msg.HOME_UNDO.text
    # 0.8.62: "danger" for a new failure in Needs you (``ui/needs_you_messages.py``).
    tone: ToastTone = "neutral"
    # How long it stays (None: the host's lifetime, eight seconds).
    lifetime_ms: int | None = None
    # Its screen-reader name ("" for the title).
    accessible_name: str = ""
    # What it says was announced already (a notice announces itself): the host stays quiet.
    announced_elsewhere: bool = False
    persistent: bool = False

    @property
    def view_text(self) -> str:
        return msg.HOME_VIEW() if self.view_label == msg.HOME_VIEW.text else self.view_label

    @property
    def undo_text(self) -> str:
        return msg.HOME_UNDO() if self.undo_label == msg.HOME_UNDO.text else self.undo_label


def announce(widget: QWidget, text: str) -> None:
    """Announce once to screen readers. A second Windows alert can ring even for success."""

    announcement = QAccessibleAnnouncementEvent(widget, text)
    announcement.setPoliteness(QAccessible.AnnouncementPoliteness.Polite)
    QAccessible.updateAccessibility(announcement)


class Toast(QFrame):
    """One completion message with its lifetime clock."""

    closed = Signal(object)

    def __init__(
        self,
        message: CompletionMessage,
        *,
        lifetime_ms: int = MESSAGE_LIFETIME_MS,
        parent: QWidget | None = None,
        sample: bool = False,
    ) -> None:
        super().__init__(parent)
        self.message = message
        # An example (the guided tour): View and Undo are shown, disabled and connected to
        # nothing; the message has no clock and cannot be dismissed by itself.
        self.sample = sample
        self.setObjectName("toast")
        self.setProperty("sample", sample)
        self.setProperty("tone", message.tone)
        self.setFixedWidth(MESSAGE_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(message.accessible_name or message.title)
        self.setAccessibleDescription(message.detail)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 12, 12)
        layout.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        # 0.8.62: a failure's icon beside its title (icon and words, never colour alone).
        self.icon: IconTile | None = None
        if message.tone == "danger":
            self.icon = IconTile("cross", side=_ICON_TILE, icon=_ICON_SIZE, parent=self)
            self.icon.setObjectName("toastIcon")
            self.icon.setAccessibleName("Failed")
            top.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.title_label = QLabel(message.title)
        self.title_label.setObjectName("toastTitle")
        self.title_label.setWordWrap(True)
        top.addWidget(self.title_label, 1)
        self.dismiss_button = QPushButton("\N{MULTIPLICATION X}")
        self.dismiss_button.setObjectName("toastDismissButton")
        self.dismiss_button.setAccessibleName("Dismiss message")
        self.dismiss_button.setToolTip("Dismiss this message (Esc).")
        if sample:
            # Inert: connected to nothing (the tour removes the example, and the example never
            # touches a real message).
            self.dismiss_button.setEnabled(False)
            self.dismiss_button.setToolTip("An example: it closes when the tour moves on.")
        else:
            self.dismiss_button.clicked.connect(self.dismiss)
        top.addWidget(self.dismiss_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        # Parented at once (0.8.61): shown without a parent, the detail was a window for a moment.
        self.detail_label = QLabel(message.detail, self)
        self.detail_label.setObjectName("toastDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setVisible(bool(message.detail))
        layout.addWidget(self.detail_label)
        actions = QHBoxLayout()
        actions.setSpacing(4)
        actions.addStretch(1)
        self.view_button: QPushButton | None = None
        self.undo_button: QPushButton | None = None
        if message.view is not None or sample:
            self.view_button = QPushButton(message.view_text)
            self.view_button.setObjectName("toastViewButton")
            self.view_button.setProperty("kind", "quiet")
            self.view_button.setAccessibleName(f"{message.view_text}: {message.title}")
            if sample:
                self.view_button.setEnabled(False)
                self.view_button.setToolTip("An example: View opens the result of a real job.")
            else:
                self.view_button.clicked.connect(self._view)
            actions.addWidget(self.view_button)
        if message.undo is not None or sample:
            self.undo_button = QPushButton(message.undo_text)
            self.undo_button.setObjectName("toastUndoButton")
            # Undo writes files: the write variant (amber), and a confirmation follows.
            self.undo_button.setProperty("kind", "write")
            self.undo_button.setAccessibleName(f"{msg.RECOVERY_UNDO()}: {message.title}")
            if sample:
                # Disabled, so not amber; it is connected to nothing.
                self.undo_button.setEnabled(False)
                self.undo_button.setToolTip("An example: Undo reverses a real change.")
            else:
                self.undo_button.setToolTip("Undo this change. A confirmation follows.")
                self.undo_button.clicked.connect(self._undo)
            actions.addWidget(self.undo_button)
        if self.view_button is not None or self.undo_button is not None:
            layout.addLayout(actions)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 8)
        # The design system's float shadow (0 8px 24px), light enough for both themes.
        shade = self.palette().color(QPalette.ColorRole.Shadow)
        shade.setAlpha(70)
        shadow.setColor(shade)
        self.setGraphicsEffect(shadow)

        self._lifetime_ms = max(0, lifetime_ms)
        self._remaining_ms = self._lifetime_ms
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._hovered = False
        self._focused = False
        self._return_focus: QWidget | None = None
        self._closed = False
        application = QApplication.instance()
        if isinstance(application, QApplication):
            application.focusChanged.connect(self._on_focus_changed)

    # The clock ------------------------------------------------------------------------------

    def start(self) -> None:
        """Start the lifetime clock (paused at once if the pointer or the focus is inside).

        An example message has no clock: the tour removes it."""

        if self.sample or self._closed:
            return
        self._timer.stop()
        self._remaining_ms = self._lifetime_ms
        self._resume()

    def update_message(self, message: CompletionMessage) -> None:
        """Say ``message`` in place (0.8.62: a failure message that names one more failure):
        the same buttons, the new words and names, and the clock started again."""

        if self._closed or self.sample:
            return
        self.message = message
        self.title_label.setText(message.title)
        self.detail_label.setText(message.detail)
        self.detail_label.setVisible(bool(message.detail))
        self.setAccessibleName(message.accessible_name or message.title)
        self.setAccessibleDescription(message.detail)
        if self.view_button is not None:
            self.view_button.setText(message.view_text)
            self.view_button.setAccessibleName(f"{message.view_text}: {message.title}")
        if self.undo_button is not None:
            self.undo_button.setText(message.undo_text)
            self.undo_button.setAccessibleName(f"{msg.RECOVERY_UNDO()}: {message.title}")
        self.start()

    @property
    def paused(self) -> bool:
        return not self._timer.isActive() and not self._closed

    @property
    def remaining_ms(self) -> int:
        if self._timer.isActive():
            return max(0, self._remaining_ms - int(self._elapsed.elapsed()))
        return self._remaining_ms

    def _pause(self) -> None:
        if self._timer.isActive():
            self._remaining_ms = max(0, self._remaining_ms - int(self._elapsed.elapsed()))
            self._timer.stop()

    def _resume(self) -> None:
        if (
            self.message.persistent
            or self._closed
            or self._hovered
            or self._focused
            or self._timer.isActive()
        ):
            return
        self._elapsed.start()
        self._timer.start(max(0, self._remaining_ms))

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovered = True
        self._pause()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self._resume()
        super().leaveEvent(event)

    def _on_focus_changed(self, old: QWidget | None, new: QWidget | None) -> None:
        if self._closed:
            return
        inside = new is not None and (new is self or self.isAncestorOf(new))
        if inside == self._focused:
            return
        self._focused = inside
        if inside:
            if old is not None and old.window() is self.window():
                self._return_focus = old
            self._pause()
        else:
            self._resume()

    # Actions --------------------------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            button = self.focusWidget()
            if isinstance(button, QPushButton) and self.isAncestorOf(button):
                event.accept()
                if not event.isAutoRepeat():
                    button.click()
                return
        if event.key() == Qt.Key.Key_Escape and not self.sample:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)

    def first_control(self) -> QWidget:
        return self.view_button or self.undo_button or self.dismiss_button

    def _view(self) -> None:
        view = self.message.view
        self.dismiss()
        if view is not None:
            view()

    def _undo(self) -> None:
        undo = self.message.undo
        self.dismiss()
        if undo is not None:
            undo()

    def dismiss(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        application = QApplication.instance()
        if isinstance(application, QApplication):
            with suppress(RuntimeError, TypeError):
                application.focusChanged.disconnect(self._on_focus_changed)
        if self._focused:
            self._give_focus_back()
        self._return_focus = None
        self.closed.emit(self)

    def _give_focus_back(self) -> None:
        """To where the person was, else to the page's list. 0.9.12: Qt alone goes on to the next
        control, which is Back at the other end of the window."""

        place = self._return_focus
        with suppress(RuntimeError):  # The originating page may have closed.
            if (
                place is not None
                and place.isVisible()
                and place.isEnabled()
                and not _is_back(place)
            ):
                place.setFocus(Qt.FocusReason.OtherFocusReason)
                return
        if (place := _list_of_page(self)) is not None:
            place.setFocus(Qt.FocusReason.OtherFocusReason)


def _is_back(widget: QWidget) -> bool:
    """Tab goes from the last control round to Back, so a message is often entered from there."""

    return isinstance(widget, HistoryButton)


def _list_of_page(toast: QWidget) -> QWidget | None:
    """The largest list or table that the window shows, or else its first field or button."""

    host = toast.parentWidget()
    window = host.parentWidget() if host is not None else None
    if window is None:
        return None
    pages = [page.currentWidget() for page in window.findChildren(QStackedWidget)]
    page = next((page for page in pages if page is not None and page.isVisible()), window)

    def usable(widget: QWidget) -> bool:
        return (
            widget.isVisible()
            and widget.isEnabled()
            and bool(widget.focusPolicy() & Qt.FocusPolicy.TabFocus)
            and not toast.isAncestorOf(widget)
            and not _is_back(widget)
        )

    lists = [view for view in page.findChildren(QAbstractItemView) if usable(view)]
    if lists:
        return max(lists, key=lambda view: view.width() * view.height())
    return next((control for control in page.findChildren(QWidget) if usable(control)), None)


class ToastHost(QWidget):
    """The stack of completion messages over its parent's bottom-right corner."""

    message_shown = Signal(object)

    def __init__(self, parent: QWidget, *, lifetime_ms: int = MESSAGE_LIFETIME_MS) -> None:
        super().__init__(parent)
        self.setObjectName("toastHost")
        self.setAccessibleName("Completion messages")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._lifetime_ms = lifetime_ms
        self._bottom_margin = 0
        self.docked = False
        self._toasts: list[Toast] = []
        self._sample: Toast | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(_SPACING)
        parent.installEventFilter(self)
        self.hide()

    @property
    def toasts(self) -> tuple[Toast, ...]:
        """The messages shown, oldest first (the newest is at the bottom)."""

        return tuple(self._toasts)

    def show_message(self, message: CompletionMessage) -> Toast:
        """Show one message; a fourth retires the oldest."""

        lifetime = self._lifetime_ms if message.lifetime_ms is None else message.lifetime_ms
        toast = Toast(message, lifetime_ms=lifetime, parent=self)
        toast.closed.connect(self._remove)
        self._toasts.append(toast)
        self._layout.addWidget(toast)
        while len(self._toasts) > MAX_MESSAGES:
            oldest = next((item for item in self._toasts[:-1] if not item.message.persistent), None)
            if oldest is None:
                break
            oldest.dismiss()
        self.show()
        self.raise_()
        self._place()
        toast.start()
        if not message.announced_elsewhere:
            announce(toast, f"{message.title} {message.detail}".strip())
        self.message_shown.emit(toast)
        return toast

    def update_message(self, toast: Toast, message: CompletionMessage) -> None:
        """Say ``message`` in ``toast``'s place (its clock starts again); the stack follows
        its new height."""

        if toast not in self._toasts:
            return
        toast.update_message(message)
        self._place()

    @property
    def sample(self) -> Toast | None:
        """The guided tour's example message, while it shows."""

        return self._sample

    def show_sample(self, title: str, detail: str) -> Toast:
        """Show the guided tour's example message: View and Undo shown, disabled and connected
        to nothing, no clock, not announced as a result. It never writes, undoes or reads a
        journal; ``remove_sample`` takes it away. Real messages keep their own clocks."""

        self.remove_sample()
        toast = Toast(
            CompletionMessage(title, detail),
            lifetime_ms=self._lifetime_ms,
            parent=self,
            sample=True,
        )
        self._sample = toast
        self._layout.addWidget(toast)
        self.show()
        self.raise_()
        self._place()
        return toast

    def remove_sample(self) -> None:
        """Remove the example message (the tour's stop ended or the tour closed)."""

        toast = self._sample
        if toast is None:
            return
        self._sample = None
        toast.dismiss()
        self._layout.removeWidget(toast)
        toast.hide()
        toast.deleteLater()
        if not self._toasts:
            self.hide()
        self._place()

    def focus_newest(self) -> bool:
        """Move the keyboard focus into the newest message; False when there is none."""

        if not self._toasts:
            return False
        toast = (
            next((item for item in self._toasts if not item.isHidden()), self._toasts[-1])
            if self.docked
            else self._toasts[-1]
        )
        toast.first_control().setFocus(Qt.FocusReason.ShortcutFocusReason)
        return True

    def dismiss_all(self) -> None:
        for toast in tuple(self._toasts):
            toast.dismiss()

    def set_bottom_margin(self, margin: int) -> None:
        """Keep the stack this far above the parent's bottom edge (the activity strip)."""

        self._bottom_margin = max(0, margin)
        self._place()

    def _remove(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        self._layout.removeWidget(toast)
        toast.hide()
        toast.deleteLater()
        if not self._toasts and self._sample is None:
            self.hide()
        self._place()

    def _place(self) -> None:
        if self.docked:
            # Keep the layout bounded. A pending failure stays until explicitly read.
            active = next((item for item in self._toasts if item.message.persistent), None)
            if not active and self._toasts:
                active = self._toasts[-1]
            for item in self._toasts:
                item.setVisible(item is active)
            self.updateGeometry()
            return
        parent = self.parentWidget()
        if parent is None or not (self._toasts or self._sample is not None):
            return
        self._layout.activate()
        height = self.sizeHint().height()
        width = MESSAGE_WIDTH
        x = max(0, parent.width() - width - _EDGE_MARGIN)
        y = max(0, parent.height() - self._bottom_margin - height - _EDGE_MARGIN)
        # Keep both Review actions available while a message is on screen.
        for name in ("approveProposalButton", "reviewSkipButton"):
            button = parent.findChild(QPushButton, name)
            if button is None or not button.isVisibleTo(parent):
                continue
            action = QRect(button.mapTo(parent, QPoint()), button.size())
            if action.intersects(QRect(x, y, width, height)):
                y = max(0, action.top() - height - _EDGE_MARGIN)
        self.setGeometry(x, y, width, height)
        self.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() in {
            QEvent.Type.Resize,
            QEvent.Type.LayoutRequest,
        }:
            self._place()
        return False


__all__ = [
    "FOCUS_SHORTCUT",
    "MAX_MESSAGES",
    "MESSAGE_LIFETIME_MS",
    "CompletionMessage",
    "Toast",
    "ToastHost",
    "ToastTone",
    "announce",
]
