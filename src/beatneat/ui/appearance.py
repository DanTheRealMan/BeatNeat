"""The desktop's appearance at run time: the theme (Follow Windows included) and its style sheet.

The saved ``theme`` is ``midnight``, ``light`` (shown as Daylight) or ``system`` (Follow Windows,
the default of a new installation). Follow Windows reads Windows' app preference independently
of the scheme we ask Qt to use for native controls. It switches between Midnight and Daylight
when Windows changes it (``colorSchemeChanged``). An unknown scheme shows Midnight.

0.8.34 (part SC): every change of the application style sheet goes through
:func:`set_application_style_sheet` (cleared, then set: each widget polished once), which tells
:func:`style_sheet_notifier`'s listeners before and after (Help's guide lets go of what it built).

0.8.35 (part QA): the window built by ``ui/app.build_main_window`` keeps one keyed application
style sheet for its whole life, and a switch of the theme or the Text size changes the keys and
restyles the window a few widgets per event-loop turn, the shown ones first
(:func:`apply_window_appearance`, ``ui/theme_restyle.py``): the window answers throughout, where
the whole sheet held it 1.5 s (a theme) to 3.5 s (a Text size) on a production-size window. The
notifier still says ``changing`` before and ``changed`` after the keys change.
"""

from __future__ import annotations

import sys
from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from beatneat.ui.theme import resolve_theme, stylesheet_for_theme, text_size_factor
from beatneat.ui.theme_restyle import (
    WindowRestyler,
    install_key_style,
    is_keyed_stylesheet,
    key_style,
    keyed_stylesheet,
)

# The Theme choices (the top bar's switch and Settings), as the saved ``theme`` values.
THEME_SWITCH_CHOICES: tuple[tuple[str, str], ...] = (
    ("Midnight", "midnight"),
    ("Daylight", "light"),
    ("Follow Windows", "system"),
)
# The Text size choices (``font_size``), named by their body size; every style scales with it.
TEXT_SIZE_CHOICES: tuple[tuple[str, str], ...] = (
    ("Small · 9 pt", "small"),
    ("Medium small · 9.5 pt", "medium_small"),
    ("Medium · 10 pt", "medium"),
    ("Medium large · 11 pt", "medium_large"),
    ("Large · 12 pt", "large"),
)
# The Row height choices (``table_row_height_mode``), named by their height at Medium text.
ROW_HEIGHT_CHOICES: tuple[tuple[str, str], ...] = (
    ("Compact · 24 px", "compact"),
    ("Standard · 28 px", "standard"),
    ("Comfortable · 32 px", "comfortable"),
    ("Spacious · 36 px", "spacious"),
)


def windows_prefers_dark() -> bool | None:
    """``True`` while Windows uses dark mode, ``False`` for light mode, ``None`` when unknown."""

    if QGuiApplication.instance() is None:
        return None
    if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
        # A fixed application theme overrides Qt's hint. The user's preference must stay
        # independent, even when they change Windows' mode while a fixed theme is showing.
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as settings:
                value, kind = winreg.QueryValueEx(settings, "AppsUseLightTheme")
        except FileNotFoundError:
            return False  # nobody chose a mode yet: Windows and Qt's native controls are light
        except OSError:
            return None
        return value == 0 if kind == winreg.REG_DWORD and value in (0, 1) else None
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return True
    if scheme == Qt.ColorScheme.Light:
        return False
    return None


def effective_theme(theme: str) -> str:
    """The token theme the saved ``theme`` shows now (``midnight`` or ``light``)."""

    return resolve_theme(theme, windows_dark=windows_prefers_dark() if theme == "system" else None)


def _request_colour_scheme(theme: str, shown: str) -> None:
    """Have native controls follow the app, releasing any override for Follow Windows."""

    hints = QGuiApplication.styleHints()
    if theme == "system":
        hints.unsetColorScheme()
    else:
        hints.setColorScheme(Qt.ColorScheme.Dark if shown == "midnight" else Qt.ColorScheme.Light)


def appearance_stylesheet(theme: str, font_size: str) -> str:
    """The application style sheet for the saved theme and Text size, as Windows is now."""

    return stylesheet_for_theme(effective_theme(theme), font_size)


class StyleSheetNotifier(QObject):
    """Says when the application style sheet is about to change and when it has (0.8.34).

    0.8.35 (part QA): ``in_turns`` says, while ``changing`` is emitted, whether the change
    restyles the window a turn at a time (the keyed sheet's keys) rather than every widget of the
    application at once (a new application sheet)."""

    changing = Signal()
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.in_turns = False


_NOTIFIER: StyleSheetNotifier | None = None


def style_sheet_notifier() -> StyleSheetNotifier:
    """The process's one :class:`StyleSheetNotifier` (connections end with their receivers)."""

    global _NOTIFIER
    if _NOTIFIER is None or not shiboken6.isValid(_NOTIFIER):
        _NOTIFIER = StyleSheetNotifier()
    return _NOTIFIER


def set_application_style_sheet(application: QApplication, style_sheet: str) -> bool:
    """Replace the application style sheet; ``True`` when it changed (0.8.34, part SC).

    Qt replaces a style sheet in place by polishing every widget it styled again, and each one
    walks its children again: a widget is polished once for each of its styled ancestors, so
    the cost grows with the depth of the window (300 labels 20 levels deep: 2.2 s, at 1 level:
    65 ms). Clearing the style sheet first, then setting the new one, makes Qt change the
    application's style instead, which polishes each widget once (the same 300 labels: 0.2 s).
    Nothing is painted between the two calls, and every widget ends styled by the new sheet as
    before. An unchanged sheet is not applied again. The notifier's ``changing`` comes first
    (Help's built guide lets go of its widgets), ``changed`` after.
    """

    current = application.styleSheet()
    if current == style_sheet:
        return False
    notifier = style_sheet_notifier()
    notifier.changing.emit()
    if current and style_sheet:
        application.setStyleSheet("")
    application.setStyleSheet(style_sheet)
    notifier.changed.emit()
    return True


def apply_appearance(application: QApplication, theme: str, font_size: str) -> str:
    """Set the application style sheet; returns the token theme it shows."""

    shown = effective_theme(theme)
    sheet = stylesheet_for_theme(shown, font_size)
    _request_colour_scheme(theme, shown)
    set_application_style_sheet(application, sheet)
    return shown


def install_window_appearance(application: QApplication, theme: str, font_size: str) -> None:
    """Before the window is built (0.8.35, part QA): the application's style that gives each
    widget the theme keys in use, with the saved ``theme`` (as Windows shows it now) and
    ``font_size`` as the base."""

    text_size_factor(font_size)  # an unknown Text size fails here, as the sheet would
    shown = effective_theme(theme)
    if isinstance(application, QApplication):
        _request_colour_scheme(theme, shown)
    install_key_style(application, shown, font_size)


def keyed_window_stylesheet(theme: str, font_size: str) -> str:
    """The window's keyed application style sheet for the saved ``theme`` and ``font_size``."""

    return keyed_stylesheet(effective_theme(theme), font_size)


def window_restyler(window: QWidget) -> WindowRestyler:
    """The window's restyler (made on first use; a page shown during a restyle goes first)."""

    found = window.findChild(
        WindowRestyler, "mp3WindowRestyler", Qt.FindChildOption.FindDirectChildrenOnly
    )
    if isinstance(found, WindowRestyler):
        return found
    restyler = WindowRestyler(window)
    stack = getattr(window, "workspace_stack", None)
    if isinstance(stack, QStackedWidget):
        stack.currentChanged.connect(lambda _index: restyler.prefer(stack.currentWidget()))
    return restyler


def apply_window_appearance(window: QWidget, theme: str, font_size: str) -> str:
    """Show the saved ``theme`` at ``font_size`` in ``window``; returns the token theme shown.

    0.8.35 (part QA): with the keyed sheet in use (``build_main_window``), the theme keys change
    and the window is restyled a turn at a time, the shown widgets first (``ui/theme_restyle``).
    Otherwise (a window built without it: tests) the whole application sheet changes, as before.
    Unchanged keys change nothing.
    """

    shown = effective_theme(theme)
    text_size_factor(font_size)
    application = QApplication.instance()
    if not isinstance(application, QApplication):
        return shown
    _request_colour_scheme(theme, shown)
    style = key_style(application)
    if style is None or not is_keyed_stylesheet(application.styleSheet()):
        set_application_style_sheet(application, stylesheet_for_theme(shown, font_size))
        return shown
    keys = (shown, font_size)
    if style.keys == keys:
        return shown
    notifier = style_sheet_notifier()
    notifier.in_turns = True
    try:
        notifier.changing.emit()
    finally:
        notifier.in_turns = False
    style.keys = keys
    window_restyler(window).start()
    notifier.changed.emit()
    return shown


class WindowsThemeFollower(QObject):
    """Switches the style sheet when Windows changes between light and dark mode.

    It acts only while the saved theme is Follow Windows (``system``), and only when the shown
    theme really changes: re-applying an unchanged style sheet re-polishes every widget, which
    takes seconds on a large window.
    """

    theme_changed = Signal(str)

    def __init__(
        self,
        appearance: Callable[[], tuple[str, str]],
        parent: QObject | None = None,
        apply: Callable[[str, str], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self._appearance = appearance
        # 0.8.35 (part QA): how the window applies a theme (its keyed sheet, in turns).
        self._apply = apply
        theme, _font_size = appearance()
        self._shown = effective_theme(theme)
        if QGuiApplication.instance() is not None:
            # Releasing an override can emit synchronously. Let the switch record its
            # new keys before rechecking whether Windows actually needs another switch.
            QGuiApplication.styleHints().colorSchemeChanged.connect(
                self.follow, Qt.ConnectionType.QueuedConnection
            )

    @property
    def shown_theme(self) -> str:
        return self._shown

    def note_applied(self, theme: str) -> None:
        """Record the theme a caller just applied (a saved change of the theme or the size)."""

        self._shown = effective_theme(theme)

    def follow(self, *_scheme: object) -> bool:
        """Apply the theme Windows now asks for; ``True`` when the style sheet changed."""

        theme, font_size = self._appearance()
        if theme != "system":
            return False
        shown = effective_theme(theme)
        if shown == self._shown:
            return False
        if self._apply is not None:
            self._apply(theme, font_size)
        else:
            application = QApplication.instance()
            if not isinstance(application, QApplication):
                return False
            set_application_style_sheet(application, appearance_stylesheet(theme, font_size))
        self._shown = shown
        self.theme_changed.emit(shown)
        return True


__all__ = [
    "ROW_HEIGHT_CHOICES",
    "TEXT_SIZE_CHOICES",
    "THEME_SWITCH_CHOICES",
    "StyleSheetNotifier",
    "WindowsThemeFollower",
    "appearance_stylesheet",
    "apply_appearance",
    "apply_window_appearance",
    "effective_theme",
    "install_window_appearance",
    "keyed_window_stylesheet",
    "set_application_style_sheet",
    "style_sheet_notifier",
    "window_restyler",
    "windows_prefers_dark",
]
