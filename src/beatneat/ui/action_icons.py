"""Small authored vector icons for BeatNeat actions and workflow stages.

``decorate_action_buttons`` gives each command button and menu action the icon its name, text or
accessible name suggests (``_KEYWORDS``). A widget can choose its icon key with the
``actionIcon`` property, or keep its own icon with ``actionIcon = "none"`` (the writer chip's
padlock). Actions inside a line edit (its leading search magnifier, Qt's clear button) keep their
own icons.

0.8.36 (part RD): **an icon takes its control's text colour**: ``text-2`` on
an ordinary button, ``on-accent`` on a primary one, ``on-write`` on a write, ``danger`` on a
removal, ``text`` in a menu (``write-text`` for a menu action that writes, ``on-accent`` on the
highlighted item, ``muted`` when disabled). Icons are drawn in one colour, cached per (key, size,
colours), and drawn again when the control's colours change (a theme switch, a new ``kind``).
**No icon where none fits**: a name that matches no keyword gets no icon (the plus-in-a-circle
fallback is gone).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from weakref import WeakSet

import shiboken6
from PySide6.QtCore import (
    QDynamicPropertyChangeEvent,
    QEvent,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QLabel,
    QLineEdit,
    QMenu,
    QStyle,
    QStyleOptionMenuItem,
    QToolButton,
    QWidget,
)

# The property that names a widget's (or an action's) icon key once it is drawn, and its size.
ICON_KEY_PROPERTY = "actionIconKey"
ICON_SIZE_PROPERTY = "actionIconSize"
# A menu action that changes files: drawn in ``write-text`` (the Button's split-button rule);
# the value ``"remove"`` marks a move to the Recycle Bin, drawn in ``danger``.
WRITE_ACTION_PROPERTY = "writeAction"
REMOVE_ACTION = "remove"

_ICON_CACHE: dict[tuple[str, int, int, int, int], QIcon] = {}


def _theme_tokens() -> dict[str, str]:
    """The tokens of the theme in use (the window's theme keys), Midnight when unknown."""

    from beatneat.ui.theme import THEME_TOKENS
    from beatneat.ui.theme_restyle import key_style

    style = key_style()
    theme = style.keys[0] if style is not None and style.keys[0] in THEME_TOKENS else ""
    if not theme:
        application = QApplication.instance()
        window = application.activeWindow() if isinstance(application, QApplication) else None
        if window is not None:
            text = window.palette().color(QPalette.ColorRole.WindowText)
            theme = "midnight" if text.lightnessF() >= 0.5 else "light"
    return THEME_TOKENS.get(theme or "midnight", THEME_TOKENS["midnight"])


def _icon_pixmap(key: str, size: int, colour: QColor) -> QPixmap:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2.0)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(
        QPen(colour, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    )
    _draw_icon(painter, key, float(size))
    painter.end()
    return pixmap


def icon_key(name: str) -> str | None:
    """The drawn key for ``name`` (a key, or words matched against the keywords), or None when
    no icon fits it."""

    key = name if name in _DRAWN_KEYS else _canonical_key(name)
    return key if key in _DRAWN_KEYS else None


def action_icon(
    name: str,
    *,
    size: int = 20,
    color: QColor | None = None,
    disabled: QColor | None = None,
    active: QColor | None = None,
) -> QIcon:
    """A one-colour icon from the app's compact vocabulary, or a null icon when none fits.

    ``color`` is the control's text colour (the theme's ``text-2`` when not given); ``disabled``
    and ``active`` add the disabled and highlighted forms (a disabled control's ``muted``, a menu's
    highlighted ``on-accent``).
    """

    key = icon_key(name)
    if key is None:
        return QIcon()
    if color is None:
        color = QColor(_theme_tokens()["text2"])
    cache_key = (
        key,
        size,
        color.rgba(),
        disabled.rgba() if disabled is not None else 0,
        active.rgba() if active is not None else 0,
    )
    icon = _ICON_CACHE.get(cache_key)
    if icon is None:
        icon = QIcon(_icon_pixmap(key, size, color))
        if disabled is not None:
            icon.addPixmap(_icon_pixmap(key, size, disabled), QIcon.Mode.Disabled)
        if active is not None:
            icon.addPixmap(_icon_pixmap(key, size, active), QIcon.Mode.Active)
        _ICON_CACHE[cache_key] = icon
    return icon


def lock_icon(color: QColor, *, size: int = 14) -> QIcon:
    """A padlock drawn in ``color``: the read-only chip's glyph. The caller passes the chip's own
    text colour, so the lock follows the theme."""

    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2.0)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 14.0
    painter.setPen(QPen(color, 1.5 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    shackle = QPainterPath()
    shackle.moveTo(4.5 * scale, 6.5 * scale)
    shackle.lineTo(4.5 * scale, 4.75 * scale)
    shackle.arcTo(QRectF(4.5 * scale, 2.0 * scale, 5.0 * scale, 5.5 * scale), 180, -180)
    shackle.lineTo(9.5 * scale, 6.5 * scale)
    painter.drawPath(shackle)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawRoundedRect(QRectF(3.0 * scale, 6.25 * scale, 8.0 * scale, 6.0 * scale), 1.2, 1.2)
    painter.end()
    return QIcon(pixmap)


# -- the icon follows its control's colours (2A) ---------------------------------------------


def _widget_text_colour(widget: QWidget) -> QColor:
    """The text role of a control in its polished palette."""

    widget.ensurePolished()
    palette = widget.palette()
    if isinstance(widget, QLineEdit):
        role = QPalette.ColorRole.PlaceholderText
    elif isinstance(widget, QLabel):
        role = QPalette.ColorRole.WindowText
    else:
        role = QPalette.ColorRole.ButtonText
    return palette.color(QPalette.ColorGroup.Active, role)


def tint_action_icon(widget: QWidget, *, disabled: QColor | None = None) -> None:
    """Draw ``widget``'s icon (its ``actionIconKey``) again in its current text colour."""

    key = widget.property(ICON_KEY_PROPERTY)
    if not isinstance(key, str) or not key:
        return
    size_value = widget.property(ICON_SIZE_PROPERTY)
    size = int(size_value) if isinstance(size_value, int) and size_value > 0 else 18
    colour = _widget_text_colour(widget)
    if disabled is None:
        disabled = QColor(_theme_tokens()["muted"])
    icon = action_icon(key, size=size, color=colour, disabled=disabled)
    if isinstance(widget, QAbstractButton):
        if widget.icon().cacheKey() != icon.cacheKey():
            widget.setIcon(icon)
            widget.setIconSize(QSize(size, size))
    elif isinstance(widget, QLabel):
        pixmap = icon.pixmap(QSize(size, size))
        if widget.pixmap().cacheKey() != pixmap.cacheKey():
            widget.setPixmap(pixmap)
    elif isinstance(widget, QLineEdit):
        for action in widget.actions():
            if (
                action.property(ICON_KEY_PROPERTY) == key
                and action.icon().cacheKey() != icon.cacheKey()
            ):
                action.setIcon(icon)


class _IconTint(QObject):
    """Retint each changed control once, after Qt settles its style and palette."""

    _EVENTS = frozenset({QEvent.Type.StyleChange, QEvent.Type.PaletteChange})
    _ACTION_PROPERTIES = frozenset({b"kind", b"writeAction", b"dangerAction"})

    def __init__(self) -> None:
        super().__init__()
        self._pending: dict[int, QWidget] = {}
        self._action_changes: WeakSet[QWidget] = WeakSet()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._retint)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        event_type = event.type()
        if event_type is QEvent.Type.DynamicPropertyChange:
            if (
                isinstance(watched, QWidget)
                and isinstance(event, QDynamicPropertyChangeEvent)
                and bytes(event.propertyName().data()) in self._ACTION_PROPERTIES
            ):
                self._action_changes.add(watched)
        elif event_type in self._EVENTS and isinstance(watched, QWidget):
            # A button can be repolished explicitly immediately after changing its action.
            # Keep its icon in sync through both the old and new palette notifications.
            if self._action_changes and watched in self._action_changes:
                tint_action_icon(watched)
            self._pending[id(watched)] = watched
            if not self._timer.isActive():
                self._timer.start(0)
        return False

    @Slot()
    def _retint(self) -> None:
        pending, self._pending = self._pending, {}
        disabled = QColor(_theme_tokens()["muted"])
        for widget in pending.values():
            if shiboken6.isValid(widget):
                self._action_changes.discard(widget)
                tint_action_icon(widget, disabled=disabled)


_TINT: list[_IconTint] = []


def _tint_filter() -> _IconTint:
    if not _TINT:
        tint = _IconTint()
        application = QApplication.instance()
        if application is not None:
            tint.setParent(application)
        _TINT.append(tint)
    return _TINT[0]


# 0.8.37 (part UX): the controls given an icon while the window is built (``deferred_tints``).
_DEFERRED: list[list[QWidget]] = []


@contextmanager
def deferred_tints() -> Iterator[list[QWidget]]:
    """Leave the tinting of the icons given inside the block until :func:`tint_deferred`.

    0.8.37 (part UX): the window's build gave each of its iconed controls a tint at once (a
    polish under the platform style for its palette) and the filter that tints it again, and the
    window's style sheet, applied next, repolished every one of them through that filter: about
    a thousand calls into Python, each up to a millisecond while another thread ran Python. The
    window builds inside this block and tints each control once, after its style sheet.
    """

    pending: list[QWidget] = []
    _DEFERRED.append(pending)
    try:
        yield pending
    finally:
        _DEFERRED.remove(pending)


def tint_deferred(pending: list[QWidget]) -> int:
    """Tint the controls recorded by :func:`deferred_tints` and keep them tinted from now on (the
    filter); returns how many."""

    seen: set[int] = set()
    tint = _tint_filter()
    disabled = QColor(_theme_tokens()["muted"])
    for widget in pending:
        if id(widget) in seen or not shiboken6.isValid(widget):
            continue
        seen.add(id(widget))
        # Its initial polish and icon assignment reach no event filter.
        tint_action_icon(widget, disabled=disabled)
        widget.installEventFilter(tint)
    pending.clear()
    return len(seen)


def set_action_icon(widget: QWidget, name: str, *, size: int = 18) -> None:
    """Give a button, label or line edit the icon ``name``, in the widget's text colour, kept in
    it when its colours change. A name no icon fits clears the icon (2A: no icon where none
    fits). For a line edit the icon is its leading action's (a search box's magnifier)."""

    key = icon_key(name)
    if key is None:
        widget.setProperty(ICON_KEY_PROPERTY, None)
        if isinstance(widget, QAbstractButton):
            widget.setIcon(QIcon())
        elif isinstance(widget, QLabel):
            widget.setPixmap(QPixmap())
        return
    first = widget.property(ICON_SIZE_PROPERTY) is None
    widget.setProperty(ICON_KEY_PROPERTY, key)
    widget.setProperty(ICON_SIZE_PROPERTY, size)
    if _DEFERRED:
        _DEFERRED[-1].append(widget)  # tinted once the window's style sheet is in place
        return
    if first:
        widget.installEventFilter(_tint_filter())
    tint_action_icon(widget)


def add_line_edit_icon(line_edit: QLineEdit, name: str) -> QAction:
    """A line edit's leading icon (a search box's magnifier) in its placeholder colour."""

    key = icon_key(name) or name
    action = line_edit.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
    action.setProperty(ICON_KEY_PROPERTY, key)
    set_action_icon(line_edit, key, size=16)
    for button in line_edit.findChildren(QToolButton):
        if button.defaultAction() is action:
            # Qt draws the icon as a button without a name. Children with this name are parts of
            # a drawing to its accessibility tree: a screen reader does not come across it.
            button.setObjectName("qt_rubberband")
    return action


class _FocusRing(QWidget):
    """Qt draws the button that clears a line edit without a sign of the focus."""

    def __init__(self, button: QToolButton) -> None:
        super().__init__(button.parentWidget())
        self._button = button
        self.setObjectName("qt_rubberband")  # see add_line_edit_icon
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        button.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._button:
            if event.type() in (QEvent.Type.FocusIn, QEvent.Type.Move, QEvent.Type.Resize):
                self.setGeometry(self._button.geometry())
                self.raise_()
            if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
                self.setVisible(event.type() == QEvent.Type.FocusIn)
        return False

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(_theme_tokens()["focus"]), 2))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        painter.end()


def reach_clear_button(line_edit: QLineEdit, name: str) -> QToolButton | None:
    """Tab goes from ``line_edit`` to the button that clears it, and a screen reader says ``name``.
    The focus is in the field again after it. Returns the button, for a page that sets its own Tab
    order (None: Qt made none)."""

    clear = line_edit.findChild(QAction, "_q_qlineeditclearaction")
    buttons = line_edit.findChildren(QToolButton)
    button = next((one for one in buttons if clear and one.defaultAction() is clear), None)
    if clear is None or button is None:
        return None
    button.setAccessibleName(name)
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    QWidget.setTabOrder(line_edit, button)
    _FocusRing(button)
    clear.triggered.connect(lambda: line_edit.setFocus(Qt.FocusReason.OtherFocusReason))
    return button


# -- menus: the actions' icons, and the actions that write in write-text ---------------------


def _menu_colours() -> tuple[QColor, QColor, QColor, QColor, QColor]:
    """A menu's text, disabled, highlighted, write and removal colours (the theme's
    tokens)."""

    tokens = _theme_tokens()
    return (
        QColor(tokens["text"]),
        QColor(tokens["muted"]),
        QColor(tokens["accent_ink"]),
        QColor(tokens["write_text"]),
        QColor(tokens["danger"]),
    )


def _action_ink(action: QAction, text: QColor, write: QColor, remove: QColor) -> QColor:
    marked = action.property(WRITE_ACTION_PROPERTY)
    if marked == REMOVE_ACTION:
        return remove
    return write if marked else text


def tint_menu(menu: QMenu) -> None:
    """Draw the icons of ``menu``'s actions in the menu's colours (a write in ``write-text``)."""

    text, disabled, active, write, remove = _menu_colours()
    for action in menu.actions():
        key = action.property(ICON_KEY_PROPERTY)
        if not isinstance(key, str) or not key or action.property("actionIcon") == NO_ACTION_ICON:
            continue
        colour = _action_ink(action, text, write, remove)
        icon = action_icon(key, size=18, color=colour, disabled=disabled, active=active)
        if action.icon().cacheKey() != icon.cacheKey():
            action.setIcon(icon)


class _MenuPainting(QObject):
    """A menu's icons follow the theme when it opens; its write actions are drawn in
    ``write-text`` (enabled and not highlighted: a highlighted item stays ``on-accent`` on
    ``accent``). The item is drawn by the style as usual into an image whose ink is then
    coloured, so its layout is exactly the style's."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if not isinstance(watched, QMenu):
            return False
        if kind == QEvent.Type.Show:
            tint_menu(watched)
            return False
        if kind != QEvent.Type.Paint or not isinstance(event, QPaintEvent):
            return False
        writes = [
            action
            for action in watched.actions()
            if action.property(WRITE_ACTION_PROPERTY)
            and action.isVisible()
            and action.isEnabled()
            and action is not watched.activeAction()
        ]
        if not writes:
            return False
        QMenu.paintEvent(watched, event)
        _paint_write_actions(watched, writes)
        return True


def _paint_write_actions(menu: QMenu, actions: list[QAction]) -> None:
    tokens = _theme_tokens()
    background = QColor(tokens["raised"])
    text, _disabled, _active, write, remove = _menu_colours()
    ratio = menu.devicePixelRatioF()
    painter = QPainter(menu)
    try:
        for action in actions:
            rect = menu.actionGeometry(action)
            if rect.isEmpty():
                continue
            option = QStyleOptionMenuItem()
            menu.initStyleOption(option, action)
            option.rect = QRect(0, 0, rect.width(), rect.height())
            image = QImage(
                round(rect.width() * ratio),
                round(rect.height() * ratio),
                QImage.Format.Format_ARGB32_Premultiplied,
            )
            image.setDevicePixelRatio(ratio)
            image.fill(Qt.GlobalColor.transparent)
            item = QPainter(image)
            menu.style().drawControl(QStyle.ControlElement.CE_MenuItem, option, item, menu)
            item.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            item.fillRect(image.rect(), _action_ink(action, text, write, remove))
            item.end()
            painter.fillRect(rect, background)
            painter.drawImage(rect.topLeft(), image)
    finally:
        painter.end()


_MENU_FILTER: list[_MenuPainting] = []


def install_menu_painting(menu: QMenu) -> None:
    """Keep ``menu``'s icons in the theme's menu colours and its write actions in
    ``write-text`` (once per menu)."""

    if menu.property("actionMenuPainting"):
        return
    if not _MENU_FILTER:
        painting = _MenuPainting()
        application = QApplication.instance()
        if application is not None:
            painting.setParent(application)
        _MENU_FILTER.append(painting)
    menu.setProperty("actionMenuPainting", True)
    menu.installEventFilter(_MENU_FILTER[0])


def mark_write_action(action: QAction, *, remove: bool = False) -> QAction:
    """Mark a menu action that changes files: its words and icon show in ``write-text``
    (a move to the Recycle Bin, ``remove``: in ``danger``)."""

    action.setProperty(WRITE_ACTION_PROPERTY, REMOVE_ACTION if remove else True)
    return action


def decorate_action_buttons(root: QWidget) -> None:
    """Give every command button and menu action below *root* its icon (2A: in its own text
    colour; none where no icon fits), and keep every menu's icons and writes in its colours."""

    for button in root.findChildren(QAbstractButton):
        if not isinstance(button, (QToolButton,)) and button.metaObject().className() not in {
            "QPushButton",
            "PipelineStageCard",
        }:
            continue
        if button.property("documentationLink") or button.objectName().startswith("pipelineStage"):
            continue
        if button.property("settingInfo"):
            # 0.7.71: a Settings row's info button keeps its own "i" icon.
            continue
        if isinstance(button.parentWidget(), QLineEdit):
            # A line edit's own buttons show its actions' icons (search magnifier, clear).
            continue
        chosen = button.property("actionIcon")
        if chosen == NO_ACTION_ICON:
            continue
        if button.property(ICON_SIZE_PROPERTY) is not None:
            continue  # already decorated (set_action_icon keeps it in its colours)
        key = (
            chosen
            if isinstance(chosen, str) and chosen
            else _semantic_key(button.objectName(), button.text(), button.accessibleName())
        )
        set_action_icon(button, key, size=18)
    for action in root.findChildren(QAction):
        if action.isSeparator() or action.property("actionIcon") == NO_ACTION_ICON:
            continue
        if not action.text():
            # A text-less action (a menu's own action) shows no icon beside a word.
            continue
        if isinstance(action.parent(), QLineEdit):
            # A line edit's actions carry their own icons: the leading search magnifier and Qt's
            # clear button (0.8.4: they were given the generic fallback).
            continue
        wanted = action.property("actionIcon")
        drawn = icon_key(
            wanted
            if isinstance(wanted, str) and wanted
            else _semantic_key(action.objectName(), action.text(), "")
        )
        action.setProperty(ICON_KEY_PROPERTY, drawn)
        if drawn is None:
            action.setIcon(QIcon())
    for menu in root.findChildren(QMenu):
        install_menu_painting(menu)
        tint_menu(menu)


# ``actionIcon`` value: keep the widget's own icon (decorate_action_buttons leaves it alone).
NO_ACTION_ICON = "none"


def is_fallback_key(*values: str) -> bool:
    """True when these names match no keyword, so no icon fits them (0.8.36: they get none)."""

    return _semantic_key(*values) == "action"


def _canonical_key(name: str) -> str:
    value = re.sub(r"[^a-z0-9]+", " ", name.casefold()).strip()
    for token, key in _KEYWORDS:
        if token in value:
            return key
    return "action"


def _semantic_key(*values: str) -> str:
    return _canonical_key(" ".join(value for value in values if value))


_KEYWORDS: tuple[tuple[str, str], ...] = (
    # 0.7.71: the info button of a Settings row (ui/setting_info.py).
    ("setting info", "info"),
    # 0.8.4: the rail's collapse button and the guided setup.
    ("collapse", "collapse"),
    ("expand", "expand"),
    ("setup guide", "docs"),
    # 0.7.80: the writer chip's "Take over writing…".
    ("take over", "forward"),
    ("approve and apply", "apply"),
    ("analyze album cohort", "cohort"),
    ("cohort", "cohort"),
    ("recheck all original albums", "album_recheck"),
    ("album recheck", "album_recheck"),
    ("recheck filename conflicts", "conflict"),
    ("filename conflict", "conflict"),
    ("keep selected unresolved", "keep"),
    ("undo last bulk apply", "undo_batch"),
    ("undo batch", "undo_batch"),
    ("full auto", "spark"),
    ("delete", "delete"),
    ("recycle", "delete"),
    ("clear backup", "delete"),
    ("scan", "scan"),
    ("fingerprint", "fingerprint"),
    ("identify album art", "artwork"),
    ("cover art", "artwork"),
    ("artwork", "artwork"),
    ("search", "search"),
    ("identify", "identify"),
    ("research", "research"),
    ("audit", "shield"),
    ("approve", "approve"),
    ("apply", "apply"),
    ("rename", "rename"),
    ("undo", "undo"),
    ("restore", "undo"),
    ("history", "history"),
    ("export", "export"),
    ("sync", "sync"),
    ("refresh", "sync"),
    ("rescan", "scan"),
    ("add folder", "folder_add"),
    ("choose", "folder"),
    ("folder", "folder"),
    ("add file", "file_add"),
    ("add", "add"),
    ("remove", "remove"),
    ("cancel", "cancel"),
    ("close", "cancel"),
    ("pause", "pause"),
    ("stop", "stop"),
    ("continue", "play"),
    ("resume", "play"),
    ("play", "play"),
    # 0.8.36 (V-05): "backup" and "background" are not the back arrow (no icon fits them).
    ("backup", "action"),
    ("background", "action"),
    ("previous", "back"),
    ("back", "back"),
    ("next", "forward"),
    ("forward", "forward"),
    ("duplicate", "duplicate"),
    ("plex", "plex"),
    ("settings", "settings"),
    ("documentation", "docs"),
    # 0.8.4: the top-bar Help button: a question mark in a circle.
    ("help", "help"),
    # The Assistant side panel's button: a speech bubble with a spark.
    ("assistant", "assistant"),
    ("filter", "filter"),
    # 0.8.6: Open Analytics (three columns on a baseline).
    ("analytics", "chart"),
    ("test", "check"),
    ("save", "check"),
)


# Every key _draw_icon draws; any other key draws the generic fallback.
_DRAWN_KEYS: frozenset[str] = frozenset(
    {
        "identify",
        "research",
        "search",
        "scan",
        "fingerprint",
        "approve",
        "apply",
        "check",
        "delete",
        "folder",
        "folder_add",
        "add",
        "file_add",
        "remove",
        "cancel",
        "pause",
        "stop",
        "play",
        "plex",
        "back",
        "undo",
        "forward",
        "sync",
        "history",
        "export",
        "rename",
        "artwork",
        "shield",
        "duplicate",
        "panels",
        "cohort",
        "album_recheck",
        "conflict",
        "keep",
        "undo_batch",
        "docs",
        "filter",
        "chart",
        "settings",
        "spark",
        "info",
        "warning",
        "tip",
        "help",
        "assistant",
        "collapse",
        "caret-up",
        "caret-down",
        "expand",
    }
)


def _draw_icon(p: QPainter, key: str, s: float) -> None:
    # 0.8.36 (2A): one colour, the pen's (the control's text colour); the second strokes
    # that were indigo use it too.
    ink = p.pen().color()

    def q(x: float, y: float) -> QPointF:
        return QPointF(x * s / 20.0, y * s / 20.0)

    def r(x: float, y: float, width: float, height: float) -> QRectF:
        return QRectF(
            x * s / 20.0,
            y * s / 20.0,
            width * s / 20.0,
            height * s / 20.0,
        )

    if key in {"identify", "research", "search"}:
        p.drawEllipse(r(3, 3, 10, 10))
        p.drawLine(q(12, 12), q(17, 17))
        if key == "research":
            p.setPen(QPen(ink, 1.7))
            p.drawLine(q(15, 4), q(15, 8))
            p.drawLine(q(13, 6), q(17, 6))
    elif key == "scan":
        p.drawArc(r(3, 3, 14, 14), 35 * 16, 285 * 16)
        p.drawEllipse(r(8.2, 8.2, 3.6, 3.6))
        p.drawLine(q(10, 10), q(15.5, 6.5))
    elif key == "fingerprint":
        for inset, start, span in ((3, 35, 235), (6, 15, 250), (9, -20, 220)):
            p.drawArc(r(inset, inset, 20 - inset * 2, 20 - inset * 2), start * 16, span * 16)
    elif key in {"approve", "apply", "check"}:
        p.drawEllipse(r(2.5, 2.5, 15, 15))
        p.drawLine(q(6, 10), q(9, 13))
        p.drawLine(q(9, 13), q(15, 6.5))
    elif key == "delete":
        p.drawRoundedRect(r(5, 6, 10, 11), 1.5, 1.5)
        p.drawLine(q(4, 5), q(16, 5))
        p.drawLine(q(8, 2.8), q(12, 2.8))
        p.drawLine(q(8, 8), q(8, 14))
        p.drawLine(q(12, 8), q(12, 14))
    elif key in {"folder", "folder_add"}:
        path = QPainterPath(q(2.5, 6))
        path.lineTo(q(8, 6))
        path.lineTo(q(9.5, 8))
        path.lineTo(q(17.5, 8))
        path.lineTo(q(16, 16))
        path.lineTo(q(3.5, 16))
        path.closeSubpath()
        p.drawPath(path)
        if key == "folder_add":
            p.setPen(QPen(ink, 1.8))
            p.drawLine(q(13.5, 3), q(13.5, 8))
            p.drawLine(q(11, 5.5), q(16, 5.5))
    elif key in {"add", "file_add"}:
        if key == "file_add":
            p.drawRoundedRect(r(4, 2.5, 9, 14.5), 1, 1)
        p.drawLine(q(10, 6), q(10, 14))
        p.drawLine(q(6, 10), q(14, 10))
    elif key == "remove":
        p.drawLine(q(4, 10), q(16, 10))
    elif key == "cancel":
        p.drawLine(q(5, 5), q(15, 15))
        p.drawLine(q(15, 5), q(5, 15))
    elif key == "pause":
        p.drawLine(q(7, 5), q(7, 15))
        p.drawLine(q(13, 5), q(13, 15))
    elif key == "stop":
        p.drawRoundedRect(r(5, 5, 10, 10), 1, 1)
    elif key in {"play", "plex"}:
        path = QPainterPath(q(6, 4))
        path.lineTo(q(16, 10))
        path.lineTo(q(6, 16))
        path.closeSubpath()
        p.drawPath(path)
        if key == "plex":
            p.setPen(QPen(ink, 1.6))
            p.drawEllipse(r(2, 2, 16, 16))
    elif key == "undo":
        path = QPainterPath(q(7, 3))
        path.lineTo(q(3, 7))
        path.lineTo(q(7, 11))
        path.moveTo(q(3, 7))
        path.lineTo(q(12, 7))
        path.cubicTo(q(19, 7), q(19, 17), q(12, 17))
        path.lineTo(q(8, 17))
        p.drawPath(path)
    elif key in {"back", "forward"}:
        reverse = key != "forward"
        x1, x2 = (15, 5) if reverse else (5, 15)
        p.drawLine(q(x1, 10), q(x2, 10))
        p.drawLine(q(x2, 10), q(9 if reverse else 11, 5))
        p.drawLine(q(x2, 10), q(9 if reverse else 11, 15))
    elif key in {"sync", "history"}:
        p.drawArc(r(3, 3, 14, 14), 35 * 16, 260 * 16)
        p.drawLine(q(15, 3), q(17, 7))
        p.drawLine(q(15, 3), q(11, 4))
        if key == "history":
            p.drawLine(q(10, 6), q(10, 10))
            p.drawLine(q(10, 10), q(13, 12))
    elif key == "export":
        p.drawLine(q(10, 3), q(10, 13))
        p.drawLine(q(6, 9), q(10, 13))
        p.drawLine(q(14, 9), q(10, 13))
        p.drawLine(q(4, 16), q(16, 16))
    elif key == "rename":
        p.drawLine(q(4, 15), q(14.5, 4.5))
        p.drawLine(q(6.5, 17), q(17, 6.5))
        p.drawLine(q(4, 15), q(6.5, 17))
        p.setPen(QPen(ink, 1.6))
        p.drawLine(q(3, 18), q(10, 18))
    elif key == "artwork":
        p.drawRoundedRect(r(2.5, 3, 15, 14), 2, 2)
        p.drawEllipse(r(5, 5.5, 3, 3))
        path = QPainterPath(q(4, 15))
        path.lineTo(q(8.5, 10.5))
        path.lineTo(q(11.5, 13))
        path.lineTo(q(14, 9))
        path.lineTo(q(17, 15))
        p.drawPath(path)
    elif key == "shield":
        path = QPainterPath(q(10, 2.5))
        path.lineTo(q(16, 5))
        path.lineTo(q(15, 12))
        path.quadTo(q(13, 16), q(10, 17.5))
        path.quadTo(q(7, 16), q(5, 12))
        path.lineTo(q(4, 5))
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(q(7, 10), q(9, 12))
        p.drawLine(q(9, 12), q(13, 7.5))
    elif key == "duplicate":
        p.drawRoundedRect(r(3, 5, 10, 11), 1, 1)
        p.setPen(QPen(ink, 1.7))
        p.drawRoundedRect(r(7, 2, 10, 11), 1, 1)
    elif key == "panels":
        for x in (2, 12):
            p.drawRoundedRect(r(x, 4, 6, 12), 1, 1)
    elif key == "cohort":
        for x, y in ((5, 6), (15, 6), (10, 15)):
            p.drawEllipse(r(x - 2, y - 2, 4, 4))
        p.setPen(QPen(ink, 1.7))
        p.drawLine(q(6.5, 7.5), q(8.7, 12.8))
        p.drawLine(q(13.5, 7.5), q(11.3, 12.8))
        p.drawLine(q(7, 6), q(13, 6))
    elif key == "album_recheck":
        p.drawEllipse(r(3, 3, 14, 14))
        p.drawEllipse(r(8, 8, 4, 4))
        p.setPen(QPen(ink, 1.7))
        p.drawArc(r(1.5, 1.5, 17, 17), 25 * 16, 115 * 16)
        p.drawLine(q(16.5, 3), q(18, 6.5))
    elif key == "conflict":
        p.drawLine(q(3, 6), q(12, 6))
        p.drawLine(q(3, 14), q(12, 14))
        p.setPen(QPen(ink, 1.7))
        p.drawLine(q(15, 3), q(15, 10))
        p.drawEllipse(r(14.2, 13, 1.6, 1.6))
    elif key == "keep":
        path = QPainterPath(q(5, 3))
        path.lineTo(q(15, 3))
        path.lineTo(q(15, 17))
        path.lineTo(q(10, 13.5))
        path.lineTo(q(5, 17))
        path.closeSubpath()
        p.drawPath(path)
    elif key == "undo_batch":
        p.drawRoundedRect(r(8, 5, 8, 10), 1, 1)
        p.setPen(QPen(ink, 1.7))
        p.drawRoundedRect(r(5, 8, 8, 9), 1, 1)
        p.drawLine(q(9, 3), q(4, 6))
        p.drawLine(q(4, 6), q(9, 9))
    elif key == "docs":
        p.drawRoundedRect(r(3, 3, 6.5, 14), 1, 1)
        p.drawRoundedRect(r(10.5, 3, 6.5, 14), 1, 1)
        p.drawLine(q(10, 5), q(10, 16))
    elif key == "filter":
        path = QPainterPath(q(3, 4))
        path.lineTo(q(17, 4))
        path.lineTo(q(12, 10))
        path.lineTo(q(12, 16))
        path.lineTo(q(8, 14))
        path.lineTo(q(8, 10))
        path.closeSubpath()
        p.drawPath(path)
    elif key == "chart":
        p.drawLine(q(3, 17), q(17, 17))
        for column, top in ((5.5, 11.0), (10.0, 5.0), (14.5, 8.0)):
            p.drawLine(q(column, 14.5), q(column, top))
    elif key == "settings":
        p.drawEllipse(r(6, 6, 8, 8))
        p.drawEllipse(r(8.5, 8.5, 3, 3))
        for a, b in (
            (q(10, 2), q(10, 5)),
            (q(10, 15), q(10, 18)),
            (q(2, 10), q(5, 10)),
            (q(15, 10), q(18, 10)),
        ):
            p.drawLine(a, b)
    elif key == "spark":
        path = QPainterPath(q(10, 2))
        path.lineTo(q(12, 8))
        path.lineTo(q(18, 10))
        path.lineTo(q(12, 12))
        path.lineTo(q(10, 18))
        path.lineTo(q(8, 12))
        path.lineTo(q(2, 10))
        path.lineTo(q(8, 8))
        path.closeSubpath()
        p.drawPath(path)
    elif key == "info":
        # 0.7.71: a setting's informational: an "i" in a circle. 0.8.62: the dot is filled
        # without an outline, so it stays clear of the stem at 16 and 18 px (the callouts).
        p.drawEllipse(r(2.5, 2.5, 15, 15))
        p.drawLine(q(10, 9.2), q(10, 14.5))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(r(8.8, 4.6, 2.4, 2.4))
    elif key == "warning":
        # 0.8.62: a documentation warning: an exclamation mark in a triangle (its dot filled
        # without an outline, like the info glyph's).
        triangle = QPainterPath(q(10, 2.6))
        triangle.lineTo(q(17.4, 16.8))
        triangle.lineTo(q(2.6, 16.8))
        triangle.closeSubpath()
        p.drawPath(triangle)
        p.drawLine(q(10, 8.4), q(10, 10.9))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(r(8.85, 12.65, 2.3, 2.3))
    elif key == "tip":
        # 0.8.62: a documentation tip: a light bulb over its base.
        bulb = QPainterPath(q(7.6, 11.4))
        bulb.cubicTo(q(7.4, 10.4), q(5.4, 9.4), q(5.4, 7.4))
        bulb.arcTo(r(5.4, 2.8, 9.2, 9.2), 180, -180)
        bulb.cubicTo(q(14.6, 9.4), q(12.6, 10.4), q(12.4, 11.4))
        p.drawPath(bulb)
        p.drawLine(q(7.6, 14.2), q(12.4, 14.2))
        p.drawLine(q(8.8, 16.9), q(11.2, 16.9))
    elif key == "help":
        # 0.8.4: Help: a question mark in a circle.
        p.drawEllipse(r(2.5, 2.5, 15, 15))
        hook = QPainterPath(q(7.6, 8.2))
        hook.cubicTo(q(7.6, 5.4), q(12.6, 5.2), q(12.6, 8.0))
        hook.cubicTo(q(12.6, 9.8), q(10, 10.2), q(10, 12.0))
        p.drawPath(hook)
        p.setBrush(ink)
        p.drawEllipse(r(9.1, 13.6, 1.8, 1.8))
    elif key == "assistant":
        # The Assistant: a speech bubble holding a small spark.
        bubble = QPainterPath(q(5.5, 3.5))
        bubble.lineTo(q(14.5, 3.5))
        bubble.quadTo(q(17.5, 3.5), q(17.5, 6.5))
        bubble.lineTo(q(17.5, 10.5))
        bubble.quadTo(q(17.5, 13.5), q(14.5, 13.5))
        bubble.lineTo(q(9.0, 13.5))
        bubble.lineTo(q(5.5, 16.8))
        bubble.lineTo(q(5.5, 13.5))
        bubble.quadTo(q(2.5, 13.5), q(2.5, 10.5))
        bubble.lineTo(q(2.5, 6.5))
        bubble.quadTo(q(2.5, 3.5), q(5.5, 3.5))
        p.drawPath(bubble)
        p.setPen(QPen(ink, 1.5))
        spark = QPainterPath(q(10, 5.6))
        spark.lineTo(q(10.9, 7.6))
        spark.lineTo(q(12.9, 8.5))
        spark.lineTo(q(10.9, 9.4))
        spark.lineTo(q(10, 11.4))
        spark.lineTo(q(9.1, 9.4))
        spark.lineTo(q(7.1, 8.5))
        spark.lineTo(q(9.1, 7.6))
        spark.closeSubpath()
        p.drawPath(spark)
    elif key in {"caret-up", "caret-down"}:
        caret_tip, caret_edge = (7, 12) if key == "caret-up" else (12, 7)
        p.drawLine(q(5, caret_edge), q(10, caret_tip))
        p.drawLine(q(10, caret_tip), q(15, caret_edge))
    elif key in {"collapse", "expand"}:
        # 0.8.4: the rail's collapse button: a double chevron toward the side it moves.
        left = key == "collapse"
        for tip in (5.5, 10.5) if left else (14.5, 9.5):
            back = tip + (4.5 if left else -4.5)
            p.drawLine(q(back, 5), q(tip, 10))
            p.drawLine(q(tip, 10), q(back, 15))


# 0.8.4: the state badges' glyphs, painted as vector shapes in the badge's text colour, so they
# render the same in every font and on every platform (IBM Plex Sans draws a narrow check and has
# no circle, dot, empty-set or cross glyphs). Keyed by the vocabulary's glyph character.
STATE_GLYPH_SHAPES: dict[str, str] = {
    "\u25cb": "circle",
    "\u25cf": "dot",
    "\u2205": "slashed_circle",
    "\u21bb": "cycle",
    "?": "question",
    "\u2192": "arrow",
    "\u2713": "check",
    "!": "exclamation",
    "\u2715": "cross",
    # The Albums view's cover states (design_system.COVER_STATE_VOCABULARY).
    "\u25d0": "half_circle",
    "\u29c9": "copies",
    "\u25f3": "small_square",
}

# 0.8.9 (Activity and Tools): an Activity row's kind glyph, painted the same way (in the glyph's
# text colour, from the theme) so each kind reads without colour and in any font: a pencil for a
# change to files, a check for a Review decision, a circular arrow for a scan or other read, two
# overlapping squares for duplicates, the Plex chevron, a wrench for a tool and a triangle for
# something stopped that needs attention.
ACTIVITY_GLYPH_SHAPES: dict[str, str] = {
    "write": "pencil",
    "decision": "check",
    "read": "cycle",
    "duplicates": "copies",
    "plex": "chevron",
    "tool": "wrench",
    "stopped": "warning",
}
# The stroke of the state badges' glyphs (a share of the glyph's side); the Activity glyphs,
# drawn larger and with more detail, use the action icons' lighter stroke.
STATE_GLYPH_STROKE = 0.13
ACTIVITY_GLYPH_STROKE = 0.09


def paint_state_glyph(
    painter: QPainter,
    shape: str,
    box: QRectF,
    color: QColor,
    *,
    stroke: float = STATE_GLYPH_STROKE,
) -> None:
    """Paint one glyph ``shape`` (a state's or an Activity kind's) into the square ``box`` in
    ``color``, with lines ``stroke`` of the side wide."""

    side = min(box.width(), box.height())
    left = box.left() + (box.width() - side) / 2
    top = box.top() + (box.height() - side) / 2

    def q(x: float, y: float) -> QPointF:
        return QPointF(left + x * side, top + y * side)

    def r(x: float, y: float, width: float, height: float) -> QRectF:
        return QRectF(left + x * side, top + y * side, width * side, height * side)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(
        color,
        max(1.2, side * stroke),
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if shape == "circle":
        painter.drawEllipse(r(0.12, 0.12, 0.76, 0.76))
    elif shape == "dot":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(r(0.18, 0.18, 0.64, 0.64))
    elif shape == "slashed_circle":
        painter.drawEllipse(r(0.16, 0.16, 0.68, 0.68))
        painter.drawLine(q(0.1, 0.9), q(0.9, 0.1))
    elif shape == "cycle":
        painter.drawArc(r(0.14, 0.14, 0.72, 0.72), 70 * 16, 290 * 16)
        painter.drawLine(q(0.62, 0.05), q(0.66, 0.2))
        painter.drawLine(q(0.66, 0.2), q(0.48, 0.24))
    elif shape == "question":
        hook = QPainterPath(q(0.3, 0.32))
        hook.cubicTo(q(0.3, 0.08), q(0.72, 0.06), q(0.72, 0.3))
        hook.cubicTo(q(0.72, 0.46), q(0.5, 0.5), q(0.5, 0.64))
        painter.drawPath(hook)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(r(0.42, 0.78, 0.16, 0.16))
    elif shape == "arrow":
        painter.drawLine(q(0.1, 0.5), q(0.88, 0.5))
        painter.drawLine(q(0.6, 0.22), q(0.88, 0.5))
        painter.drawLine(q(0.88, 0.5), q(0.6, 0.78))
    elif shape == "check":
        painter.drawLine(q(0.12, 0.52), q(0.4, 0.8))
        painter.drawLine(q(0.4, 0.8), q(0.9, 0.2))
    elif shape == "exclamation":
        painter.drawLine(q(0.5, 0.1), q(0.5, 0.6))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(r(0.41, 0.76, 0.18, 0.18))
    elif shape == "cross":
        painter.drawLine(q(0.18, 0.18), q(0.82, 0.82))
        painter.drawLine(q(0.82, 0.18), q(0.18, 0.82))
    elif shape == "pencil":
        # A pencil from its point (bottom left) to its end (top right): the body's outline, the
        # sharpened wood's edge, the band before the end and a filled point.
        outline = QPainterPath(q(0.14, 0.86))
        for x, y in ((0.37, 0.80), (0.88, 0.29), (0.71, 0.12), (0.20, 0.63)):
            outline.lineTo(q(x, y))
        outline.closeSubpath()
        painter.drawPath(outline)
        painter.drawLine(q(0.37, 0.80), q(0.20, 0.63))
        painter.drawLine(q(0.77, 0.40), q(0.60, 0.23))
        point = QPainterPath(q(0.14, 0.86))
        point.lineTo(q(0.25, 0.83))
        point.lineTo(q(0.17, 0.75))
        point.closeSubpath()
        painter.setBrush(color)
        painter.drawPath(point)
    elif shape == "copies":
        # Two overlapping squares: the front one whole, the back one where it shows.
        radius = side * 0.07
        painter.drawRoundedRect(r(0.38, 0.38, 0.5, 0.5), radius, radius)
        back = QPainterPath(q(0.38, 0.62))
        for x, y in ((0.12, 0.62), (0.12, 0.12), (0.62, 0.12), (0.62, 0.38)):
            back.lineTo(q(x, y))
        painter.drawPath(back)
    elif shape == "chevron":
        # The Plex chevron: a filled, slanted arrowhead pointing right.
        chevron = QPainterPath(q(0.2, 0.1))
        for x, y in ((0.5, 0.1), (0.84, 0.5), (0.5, 0.9), (0.2, 0.9), (0.54, 0.5)):
            chevron.lineTo(q(x, y))
        chevron.closeSubpath()
        painter.setBrush(color)
        painter.drawPath(chevron)
    elif shape == "wrench":
        # An open-ended wrench: a ring head open toward the top right, and a heavy handle.
        painter.drawArc(r(0.44, 0.12, 0.42, 0.42), 80 * 16, 290 * 16)
        painter.drawLine(q(0.69, 0.13), q(0.66, 0.31))
        painter.drawLine(q(0.66, 0.31), q(0.85, 0.30))
        handle = QPen(pen)
        handle.setWidthF(max(2.0, side * 0.18))
        painter.setPen(handle)
        painter.drawLine(q(0.5, 0.5), q(0.18, 0.82))
    elif shape == "half_circle":
        # A circle whose left half is filled: some of the album's tracks have a cover.
        painter.drawEllipse(r(0.14, 0.14, 0.72, 0.72))
        half = QPainterPath(q(0.5, 0.14))
        half.arcTo(r(0.14, 0.14, 0.72, 0.72), 90, 180)
        half.closeSubpath()
        painter.setBrush(color)
        painter.drawPath(half)
    elif shape == "small_square":
        # A large square outline with a small filled square in its corner: a small cover.
        radius = side * 0.06
        painter.drawRoundedRect(r(0.1, 0.1, 0.8, 0.8), radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRect(r(0.5, 0.5, 0.26, 0.26))
    elif shape == "warning":
        # A triangle with an exclamation mark: stopped, needs attention.
        triangle = QPainterPath(q(0.5, 0.1))
        triangle.lineTo(q(0.92, 0.86))
        triangle.lineTo(q(0.08, 0.86))
        triangle.closeSubpath()
        painter.drawPath(triangle)
        painter.drawLine(q(0.5, 0.38), q(0.5, 0.58))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(r(0.445, 0.67, 0.11, 0.11))
    painter.restore()


def state_glyph_pixmap(
    shape: str, color: QColor, size: int, *, stroke: float = STATE_GLYPH_STROKE
) -> QPixmap:
    """One glyph on a transparent pixmap (tests and previews)."""

    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2.0)
    painter = QPainter(pixmap)
    paint_state_glyph(painter, shape, QRectF(0, 0, size, size), color, stroke=stroke)
    painter.end()
    return pixmap
