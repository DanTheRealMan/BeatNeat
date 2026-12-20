"""The theme and Text size switch in turns (0.8.35, part QA).

Qt restyles every widget of the application at once when the application style sheet changes:
1.5-1.6 s on a production-size window of about 7,500 widgets (half of them the pop-up lists of
its 340 combo boxes), 3.3-3.5 s for a Text size. Nothing Qt offers splits that work: the
application style sheet is one object, a widget's own style sheet restyles its whole subtree at
once too (more slowly), and once a widget has a style sheet of its own, a change of the
application sheet restyles that subtree once per level.

So the window keeps **one application style sheet for its whole life** and a switch changes
**keys** instead:

* **The keyed sheet** (``keyed_stylesheet``): first the token sheet (``ui/theme.py``) of the
  theme and Text size the window started with, unchanged; then a copy of the token sheet of each
  other theme without its ``font-size`` declarations, each selector's last part asking for
  ``[mp3Theme="light"]`` (or ``midnight``); then a block per other Text size with only the
  ``font-size`` declarations, asking for ``[mp3Text="large"]`` (and so on). A rule of a copy or a
  block keeps its rule index of the token sheet (a rule it does not need is a spacer no widget
  matches): Qt weighs a rule by its specificity *and* its index, so the rules of a copy outweigh
  each other exactly as in the token sheet, and every keyed rule outweighs its unkeyed twin. A
  widget whose keys are the other theme and size gets exactly the declarations the token sheet of
  that theme and size gives it; one without keys (or with the starting ones) gets the first
  sheet's.
* **The keys** are two properties of each widget, set by the application's style
  (``ThemeKeyStyle``, a proxy of the platform style) when Qt polishes the widget, before the
  style sheet's rules are matched: every widget polished after a switch, wherever it is (a page
  built later, a dialog, a pop-up list, a window without a parent), gets the keys in use. A key
  is checked on the widget itself, so a rule of a theme not shown costs one comparison.
* **A switch** (``WindowRestyler``) changes the keys in use and polishes each widget of the
  window again, a few at a time (``TURN_SECONDS`` per event-loop turn), as Qt's own restyle does:
  polished, then told its style changed. The widgets shown come first, parents before children,
  with the window's painting held until they are done (``HOLD_SECONDS`` at most), so the shown
  change appears at once; the hidden pages, dialogs and pop-up lists follow. A page shown
  meanwhile goes first.

The settled look is the token sheet's: captures of every page in both themes and two Text sizes
match the window started in that theme and size pixel for pixel.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QProxyStyle, QStackedWidget, QStyle, QWidget

from beatneat.ui.theme import (
    TEXT_SIZE_FACTORS,
    THEME_TOKENS,
    resolve_theme,
    stylesheet_for_theme,
)

THEME_PROPERTY = "mp3Theme"
TEXT_PROPERTY = "mp3Text"
# A rule a keyed copy does not need: an object name no widget has, so the copy keeps the token
# sheet's rule indexes and Qt never matches it (its index is never looked up).
_SPACER_RULE = "#mp3ThemeSpacer{}"
# Marks a keyed sheet (``is_keyed_stylesheet``).
KEYED_MARKER = "/* mp3-cleaner: keyed theme sheet (0.8.35) */"

_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_FONT_SIZE = re.compile(r"^\s*font-size\s*:", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _Rule:
    selectors: tuple[str, ...]
    declarations: tuple[str, ...]


def _split_outside(text: str, separator: str) -> list[str]:
    """``text`` split at ``separator`` where it is outside quotes, brackets and parentheses."""

    if not any(mark in text for mark in "\"'[("):
        return text.split(separator)
    parts: list[str] = []
    current: list[str] = []
    quote = ""
    depth = 0
    for char in text:
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "[(":
            depth += 1
        elif char in "])":
            depth = max(0, depth - 1)
        elif char == separator and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return parts


def parse_rules(sheet: str) -> tuple[_Rule, ...]:
    """The rules of a token sheet, in order (comments dropped), selectors with their whitespace
    folded, declarations trimmed."""

    rules: list[_Rule] = []
    for head, body in _RULE.findall(_COMMENT.sub("", sheet)):
        selectors = tuple(
            folded for part in _split_outside(head, ",") if (folded := " ".join(part.split()))
        )
        declarations = tuple(text for part in _split_outside(body, ";") if (text := part.strip()))
        rules.append(_Rule(selectors, declarations))
    return tuple(rules)


def keyed_selector(selector: str, condition: str) -> str:
    """``selector`` with ``condition`` (``[mp3Theme="light"]``) added to its last part, before
    the part's pseudo-states and sub-control (``QPushButton:hover`` ->
    ``QPushButton[mp3Theme="light"]:hover``)."""

    quote = ""
    depth = 0
    start = 0
    for index, char in enumerate(selector):
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth = max(0, depth - 1)
        elif depth == 0 and char in " >+~":
            start = index + 1
    quote = ""
    depth = 0
    for index in range(start, len(selector)):
        char = selector[index]
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth = max(0, depth - 1)
        elif depth == 0 and char == ":":
            return selector[:index] + condition + selector[index:]
    return selector + condition


def _keyed_copy(rules: Sequence[_Rule], condition: str, *, font_sizes: bool) -> str:
    """One keyed copy of ``rules``: their declarations other than ``font-size`` (or, with
    ``font_sizes``, only those), each selector asking for ``condition``; a rule left with none
    keeps its index as a spacer."""

    lines: list[str] = []
    for rule in rules:
        kept = [d for d in rule.declarations if bool(_FONT_SIZE.match(d)) == font_sizes]
        if not kept:
            lines.append(_SPACER_RULE)
            continue
        selectors = ",\n".join(keyed_selector(selector, condition) for selector in rule.selectors)
        lines.append(selectors + " {\n    " + ";\n    ".join(kept) + ";\n}")
    return "\n".join(lines)


class KeyedSheetError(ValueError):
    """The token sheets of the themes and Text sizes do not share one set of rules."""


def theme_condition(theme: str) -> str:
    return f'[{THEME_PROPERTY}="{theme}"]'


def text_condition(font_size: str) -> str:
    return f'[{TEXT_PROPERTY}="{font_size}"]'


@cache
def _keyed_part(base_theme: str, base_size: str) -> str:
    """The keyed copies of every theme but ``base_theme`` and the blocks of every Text size but
    ``base_size`` (the token sheet of the base comes before them, unkeyed)."""

    selectors = [
        rule.selectors for rule in parse_rules(stylesheet_for_theme(base_theme, base_size))
    ]
    parts: list[str] = []
    for theme in THEME_TOKENS:
        if theme == base_theme:
            continue
        rules = parse_rules(stylesheet_for_theme(theme, base_size))
        if [rule.selectors for rule in rules] != selectors:
            raise KeyedSheetError(f"the {theme} sheet's rules differ from the {base_theme} one's")
        parts.append(_keyed_copy(rules, theme_condition(theme), font_sizes=False))
    for font_size in TEXT_SIZE_FACTORS:
        if font_size == base_size:
            continue
        rules = parse_rules(stylesheet_for_theme(base_theme, font_size))
        if [rule.selectors for rule in rules] != selectors:
            raise KeyedSheetError(
                f"the {font_size} sheet's rules differ from the {base_size} one's"
            )
        parts.append(_keyed_copy(rules, text_condition(font_size), font_sizes=True))
    return "\n".join(parts)


def keyed_stylesheet(
    theme: str, font_size: str = "medium", *, windows_dark: bool | None = None
) -> str:
    """The window's application style sheet (see the module): the token sheet of ``theme`` (as
    Windows shows it now) and ``font_size``, then the other themes and Text sizes behind keys."""

    base = resolve_theme(theme, windows_dark=windows_dark)
    plain = stylesheet_for_theme(base, font_size)
    return f"{plain}\n{KEYED_MARKER}\n{_keyed_part(base, font_size)}\n"


def is_keyed_stylesheet(sheet: str) -> bool:
    """Whether ``sheet`` is a keyed sheet (``keyed_stylesheet``)."""

    return KEYED_MARKER in sheet


# -- the keys ----------------------------------------------------------------------------------


class ThemeKeyStyle(QProxyStyle):
    """The application's style: the platform style, plus the keys in use on each widget it
    polishes (before the style sheet's rules are matched; see the module).

    0.8.36 (part RB): it overrides nothing Qt calls. Its ``polish`` in Python ran for every
    widget Qt polished, the first keyed sheet's polish of the whole window at start-up included,
    and each call first took the interpreter lock back from the start-up's background threads:
    the start-up's GUI block grew from 5.6 s (0.8.34) to 8.8 s on the live database, most of it
    waiting there. The keys are given by a ``_KeyMarker`` put between this style and the
    platform style when the keys first leave the base (a switch), so until then no widget's
    polish calls Python at all; a PySide proxy without Python overrides runs at Qt's speed."""

    def __init__(self, base: str) -> None:
        super().__init__(base)
        self.setObjectName("mp3ThemeKeyStyle")
        # The keys the keyed sheet's first part shows (a widget without keys shows it), and the
        # keys in use.
        self.base_keys: tuple[str, str] = ("", "")
        self._keys: tuple[str, str] = ("", "")
        # Until the keys first leave the base, no widget has keys to look at (start-up).
        self._marker: _KeyMarker | None = None

    @property
    def keys(self) -> tuple[str, str]:
        return self._keys

    @keys.setter
    def keys(self, keys: tuple[str, str]) -> None:
        self._keys = keys
        if keys != self.base_keys and self._marker is None:
            self._start_marking()

    @property
    def marking(self) -> bool:
        """Whether the widgets Qt polishes get the keys (since the keys first left the base)."""

        return self._marker is not None

    def set_base(self, theme: str, font_size: str) -> None:
        self.base_keys = (theme, font_size)
        self._keys = (theme, font_size)

    def _start_marking(self) -> None:
        """Put the marker, over a platform style of its own, where the platform style was (Qt
        deletes the one it replaces later). Nothing is polished here: the switch that set the
        keys polishes every widget again, through the marker."""

        marker = _KeyMarker(self.baseStyle().name(), self)
        self.setBaseStyle(marker)
        self._marker = marker


class _KeyMarker(QProxyStyle):
    """Gives each widget it polishes the keys its owner (the ``ThemeKeyStyle``) has in use,
    then polishes it with the platform style (0.8.36: see ``ThemeKeyStyle``)."""

    def __init__(self, platform: str, owner: ThemeKeyStyle) -> None:
        super().__init__(platform)
        self.setObjectName("mp3ThemeKeyMarker")
        self._owner = owner

    def polish(self, target: Any) -> None:
        if isinstance(target, QWidget):
            mark_keys(target, self._owner.keys, self._owner.base_keys)
        super().polish(target)


def mark_keys(widget: QWidget, keys: tuple[str, str], base: tuple[str, str]) -> None:
    """Give ``widget`` the keys ``keys`` (nothing when it has none and they are the base)."""

    for name, value, base_value in (
        (THEME_PROPERTY, keys[0], base[0]),
        (TEXT_PROPERTY, keys[1], base[1]),
    ):
        current = widget.property(name)
        if current is None:
            if value != base_value:
                widget.setProperty(name, value)
        elif current != value:
            widget.setProperty(name, value)


def key_style(application: QApplication | None = None) -> ThemeKeyStyle | None:
    """The application's ``ThemeKeyStyle`` (under its style sheet), or None."""

    application = application or QApplication.instance()  # type: ignore[assignment]
    if not isinstance(application, QApplication):
        return None
    style: QStyle | None = application.style()
    # Under a style sheet, QApplication.style() is Qt's style-sheet style; the proxy is its base,
    # found by its name among the application's children.
    if isinstance(style, ThemeKeyStyle):
        return style
    found = application.findChild(ThemeKeyStyle, "mp3ThemeKeyStyle")
    return found if isinstance(found, ThemeKeyStyle) else None


def install_key_style(application: object, theme: str, font_size: str) -> ThemeKeyStyle | None:
    """Make ``ThemeKeyStyle`` the application's style (before any window is built), with
    ``theme`` (``midnight`` or ``light``) and ``font_size`` as the base keys. None, and nothing
    changed, when ``application`` is not a real QApplication (the start-up tests' stand-ins)."""

    if not isinstance(application, QApplication):
        return None
    style = key_style(application)
    if style is None:
        style = ThemeKeyStyle(application.style().name())
        application.setStyle(style)
        style.setParent(application)
    style.set_base(theme, font_size)
    return style


# -- the restyle in turns ---------------------------------------------------------------------


def _children(widget: QWidget) -> list[QWidget]:
    return [child for child in widget.children() if isinstance(child, QWidget)]


def repolish(widget: QWidget) -> bool:
    """Polish one widget again for the keys in use (its rules matched again), as Qt's own
    restyle of a changed style sheet does; False for a widget never polished yet, which is left
    alone (it is polished, with the keys in use, when it is first shown)."""

    if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Polished):
        return False
    widget.style().polish(widget)
    return True


def notify_restyled(widget: QWidget) -> None:
    """Tell a repolished widget its style changed."""

    QCoreApplication.sendEvent(widget, QEvent(QEvent.Type.StyleChange))
    widget.update()


def restyle(widget: QWidget) -> None:
    """Repolish one widget and tell it its style changed (a widget on its own)."""

    if repolish(widget):
        notify_restyled(widget)


@dataclass(slots=True)
class _Region:
    """Part of the window restyled as Qt restyles a window: every widget polished first, then
    each told its style changed (children before their parents), so a widget that measures
    itself or its neighbours (a badge's glyph, the rail's width) sees their new fonts."""

    root: QWidget
    shown: bool
    walk: list[QWidget]
    polished: list[QWidget]


class WindowRestyler(QObject):
    """Polishes a window's widgets again a turn at a time after the keys changed (see the
    module).

    The shown widgets are the first region (with the hidden widgets among them, but not the
    windows or the pages of a stack it does not show); each of those is a region of its own. A
    region's widgets are polished, depth first, then told their style changed, in reverse.
    """

    # Work per event-loop turn, and the longest the window's painting is held while the shown
    # widgets are restyled (they then show at once rather than a part per frame).
    TURN_SECONDS = 0.02
    HOLD_SECONDS = 0.3

    finished = Signal()

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setObjectName("mp3WindowRestyler")
        self._window = window
        self._regions: deque[_Region] = deque()
        self._windows: deque[_Region] = deque()
        self._done: set[int] = set()
        self._held = False
        self._hold_started = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._turn)
        self.restyled = 0
        self.turns = 0
        self.longest_turn = 0.0

    @property
    def active(self) -> bool:
        return bool(self._regions or self._windows)

    @property
    def showing(self) -> bool:
        """True while shown widgets are left to restyle."""

        return any(region.shown for region in self._regions)

    def start(self) -> None:
        """Restyle every widget of the window, the shown ones first (the first turn now)."""

        self._regions.clear()
        self._windows.clear()
        self._done.clear()
        self.restyled = 0
        self.turns = 0
        self.longest_turn = 0.0
        self._regions.append(_Region(self._window, True, [self._window], []))
        self._hold(True)
        self._turn()

    def prefer(self, root: QWidget | None) -> None:
        """Restyle ``root``'s shown widgets next (a page shown while the restyle runs)."""

        if root is None or not self.active or not shiboken6.isValid(root):
            return
        # Before the region under way, which resumes after it (its widgets polished meanwhile
        # are told their style changed then).
        self._regions.appendleft(_Region(root, True, [root], []))
        if not self._timer.isActive():
            self._timer.start()

    def finish_now(self) -> None:
        """Restyle what is left at once (tests; a window that closes)."""

        self._timer.stop()
        while self.active:
            self._work(deadline=None)
        self._hold(False)
        self._done.clear()
        self.finished.emit()

    def _hold(self, held: bool) -> None:
        if held == self._held or not shiboken6.isValid(self._window):
            return
        self._held = held
        if held:
            self._hold_started = time.perf_counter()
        self._window.setUpdatesEnabled(not held)

    def _turn(self) -> None:
        if not shiboken6.isValid(self._window):
            return
        started = time.perf_counter()
        self._work(deadline=started + self.TURN_SECONDS)
        self.turns += 1
        self.longest_turn = max(self.longest_turn, time.perf_counter() - started)
        if self._held and (
            not self.showing or time.perf_counter() - self._hold_started >= self.HOLD_SECONDS
        ):
            self._hold(False)
        if self.active:
            self._timer.start()
        else:
            self._done.clear()
            self.finished.emit()

    def _work(self, deadline: float | None) -> None:
        while self._regions or self._windows:
            if not self._regions:
                self._regions.append(self._windows.popleft())
            region = self._regions[0]
            if region.walk:
                widget = region.walk.pop()
                if shiboken6.isValid(widget):
                    self._polish(region, widget)
            elif region.polished:
                widget = region.polished.pop()
                if shiboken6.isValid(widget):
                    notify_restyled(widget)
            else:
                self._regions.popleft()
                continue
            if deadline is not None and time.perf_counter() >= deadline:
                return

    def _polish(self, region: _Region, widget: QWidget) -> None:
        # By the Qt object (a child Qt built can get a new Python wrapper each time).
        pointer = shiboken6.getCppPointer(widget)[0]
        if pointer in self._done:
            return
        self._done.add(pointer)
        if repolish(widget):
            region.polished.append(widget)
            self.restyled += 1
        stacked = isinstance(widget, QStackedWidget)
        for child in reversed(_children(widget)):
            # The shown region leaves out the windows (dialogs, pop-up lists, menus) and the pages
            # of a stack it does not show: regions of their own, later. A hidden widget among
            # shown ones (a count chip with no count) stays in it, as the shown widgets around
            # it may measure it.
            if not region.shown or child.isVisible() or not (child.isWindow() or stacked):
                region.walk.append(child)
            elif child.isWindow():
                # Dialogs, pop-up lists and menus last: nothing shows them meanwhile.
                self._windows.append(_Region(child, False, [child], []))
            else:
                self._regions.append(_Region(child, False, [child], []))


def iter_widgets(root: QWidget) -> Iterator[QWidget]:
    """``root`` and every widget below it, parents first."""

    queue: deque[QWidget] = deque([root])
    while queue:
        widget = queue.popleft()
        yield widget
        queue.extend(_children(widget))


__all__ = [
    "KEYED_MARKER",
    "TEXT_PROPERTY",
    "THEME_PROPERTY",
    "KeyedSheetError",
    "ThemeKeyStyle",
    "WindowRestyler",
    "install_key_style",
    "is_keyed_stylesheet",
    "iter_widgets",
    "key_style",
    "keyed_selector",
    "keyed_stylesheet",
    "mark_keys",
    "notify_restyled",
    "parse_rules",
    "repolish",
    "restyle",
    "text_condition",
    "theme_condition",
]
