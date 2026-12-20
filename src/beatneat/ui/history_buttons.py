"""The top bar's Back and Forward buttons (0.8.61).

Two tool buttons at the left of the top bar, before the app's name: the platform's own back and
forward arrows (the icon theme's, else the style's standard pixmaps), drawn in the button's text
colour, and the muted colour while disabled, so they read in Midnight and Daylight (the design
system's rule for icons: they take their control's text colour). Both start disabled: Back
needs a place to go back to, Forward a place Back left. Each tooltip names where it goes
("Back to Library", with its key), and so do the accessible description and name.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPalette, QPixmap, QShowEvent
from PySide6.QtWidgets import QStyle, QToolButton, QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.navigation_history import BACK_SHORTCUT, FORWARD_SHORTCUT

# The design system's minimum target is 24 x 24 px; the buttons are a little larger.
BUTTON_SIZE = 32
ICON_SIZE = 16


def shortcut_text(sequence: str) -> str:
    """A key sequence as the platform writes it ("Alt+Left"; "⌘[" on macOS)."""

    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.NativeText)


def platform_arrow(widget: QWidget, *, forward: bool) -> QIcon:
    """The platform's back (or forward) arrow: its icon theme's, else the style's standard."""

    themed = QIcon.fromTheme(QIcon.ThemeIcon.GoNext if forward else QIcon.ThemeIcon.GoPrevious)
    if not themed.isNull():
        return themed
    pixmap = (
        QStyle.StandardPixmap.SP_ArrowForward if forward else QStyle.StandardPixmap.SP_ArrowBack
    )
    return widget.style().standardIcon(pixmap, None, widget)


def _inked(icon: QIcon, size: int, ratio: float, colour: QColor) -> QPixmap:
    """``icon`` at ``size`` with every drawn pixel in ``colour`` (its shape kept)."""

    source = icon.pixmap(QSize(size, size), ratio)
    if source.isNull():
        return source
    image = source.toImage()
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), colour)
    painter.end()
    inked = QPixmap.fromImage(image)
    inked.setDevicePixelRatio(source.devicePixelRatio())
    return inked


class HistoryButton(QToolButton):
    """Back or Forward: a tool button with the platform's arrow, in the theme's colours."""

    def __init__(self, *, forward: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._forward = forward
        self._ink: tuple[str, str] | None = None
        self.setObjectName("workspaceForwardButton" if forward else "workspaceBackButton")
        self.setProperty("historyButton", True)
        # The arrow is the platform's: decorate_action_buttons leaves it alone.
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        # A click leaves the focus where it was (Tab still reaches the button).
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.setAccessibleName(words.NAV_FORWARD() if forward else words.NAV_BACK())
        self.set_target(None)

    @property
    def shortcut_text(self) -> str:
        return shortcut_text(FORWARD_SHORTCUT if self._forward else BACK_SHORTCUT)

    def set_target(self, label: str | None) -> None:
        """Where the button goes (``label``: "Library", "Settings > Covers"), or None: the
        button is disabled and says what it waits for."""

        keys = self.shortcut_text
        if label:
            target = words.NAV_FORWARD_TO if self._forward else words.NAV_BACK_TO
            description = target(place=label)
            tip = f"{description} ({keys})"
        elif self._forward:
            description = words.NAV_NO_FORWARD()
            tip = words.NAV_FORWARD_TIP(keys=keys)
        else:
            description = words.NAV_NO_BACK()
            tip = words.NAV_BACK_TIP(keys=keys)
        self.setEnabled(bool(label))
        self.setToolTip(tip)
        self.setAccessibleDescription(description)

    def _retint(self) -> None:
        self.ensurePolished()
        text = self.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.ButtonText)
        muted = QColor(theme_tokens(self)["muted"])
        ink = (text.name(QColor.NameFormat.HexArgb), muted.name(QColor.NameFormat.HexArgb))
        if ink == self._ink and not self.icon().isNull():
            return
        self._ink = ink
        source = platform_arrow(self, forward=self._forward)
        ratio = max(self.devicePixelRatioF(), 1.0)
        icon = QIcon()
        normal = _inked(source, ICON_SIZE, ratio, text)
        icon.addPixmap(normal, QIcon.Mode.Normal)
        icon.addPixmap(normal, QIcon.Mode.Active)
        icon.addPixmap(_inked(source, ICON_SIZE, ratio, muted), QIcon.Mode.Disabled)
        self.setIcon(icon)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # A theme switch re-polishes the button: the arrow takes the new colours.
        if event.type() in {QEvent.Type.PaletteChange, QEvent.Type.StyleChange}:
            self._ink = None
            self._retint()

    def showEvent(self, event: QShowEvent) -> None:
        self._retint()
        super().showEvent(event)


__all__ = ["BUTTON_SIZE", "HistoryButton", "platform_arrow", "shortcut_text"]
