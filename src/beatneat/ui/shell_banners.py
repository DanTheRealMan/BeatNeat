"""The shell's banner area: problems and states that need the user.

0.8.62: the area no longer stacks over the pages. It lives
in the **Needs you** list (``ui/needs_you.py``) that each workspace's title row opens
(``show_in_list``: every notice shows, none folds under "N more", and the list scrolls instead of
the area), and Home lists the same notices in Configuration and health. What follows describes
each banner, which keeps its words, actions, Show details and Dismiss in the list.

A banner says what happened in one plain sentence (a bold title and, when it helps, a detail
line), offers up to two actions and Dismiss, and stays until it is dismissed or its condition
clears. Banners never block the window: they replace the pop-ups that used to open at startup,
from timers and when background work ended (errors and warnings; successes are completion
messages, ``ui/toast.py``).

* **Tones** come from the design system's hues, never amber (amber means "this changes files"):
  ``neutral`` (surface, strong line), ``info`` (accent-soft fill, accent edge: a decision waits for
  the user), ``warning`` (surface with a danger edge, like the Blocked badge's outline: something
  needs the user) and ``danger`` (danger-soft fill, danger edge: something failed).
* Each banner has a painted icon in its tone's colour (``BANNER_ICONS``), so the tone never relies
  on colour alone.
* **Stacking:** newest on top; at most ``MAX_VISIBLE`` (3) show, then a "N more" button shows the
  rest ("Show fewer" folds them again).
* **Keys and dismissal.** Every banner has a key: showing a banner with a key already shown
  updates it in place. Dismiss remembers the banner's ``state`` token, and showing the same key
  with the same token again shows nothing, so a periodic refresh never brings a dismissed banner
  back; a different token (the condition changed: the writer lease was lost again, free space fell
  below the next step) shows it again. ``remove`` (the condition cleared) forgets the dismissal.
* A long detail shows its first paragraph; **Show details** unfolds the rest in place.
* **Narrow** (0.8.17: the area spans the workspace only, beside the rail and a side panel): when
  the words would get less than about ``WORDS_MIN_CHARACTERS`` characters beside the buttons, the
  buttons move to their own row under the words, at their full width; narrower still, one under
  the other. The banners never take more than ``MAX_HEIGHT_SHARE`` of the window's height: beyond
  it (a short window, Large text, a side panel open) they scroll, so a banner is never squeezed
  until its words or buttons overlap.
* A workspace can omit Configuration and health notices without removing their records or
  actions. Omitted notices do not count toward the visible stack or announce themselves.
* New banners in the stack are announced to assistive technology (and ``announced`` carries
  their key, so the Needs you button can count what is new). Esc dismisses the focused banner.
* ``action_started`` carries a banner's key just before one of its actions runs (the Needs you
  list closes first, so a dialog or a page the action opens is not under it).

``BannerArea`` has no timer of its own; ``shutdown`` removes every banner and refuses new ones, so
a closed window keeps nothing. Everything is styled from the theme through the ``shellBanner`` and
``tone`` properties and object names (``ui/shell_styles.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal, get_args

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.action_icons import NO_ACTION_ICON, lock_icon, paint_state_glyph
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.toast import announce
from beatneat.ui.widget_paint import widget_painter

BannerTone = Literal["neutral", "info", "warning", "danger"]
BANNER_TONES: Final[tuple[str, ...]] = get_args(BannerTone)
# The icon each tone shows unless a banner names its own ("lock" for the read-only window).
BANNER_ICONS: Final[dict[str, str]] = {
    "neutral": "dot",
    "info": "info",
    "warning": "warning",
    "danger": "cross",
}
ICON_NAMES: Final = frozenset({*BANNER_ICONS.values(), "lock"})
MAX_VISIBLE: Final = 3
MAX_ACTIONS: Final = 2
# 0.8.62: the Needs you list shows the most serious first (a failure, a warning, a decision
# waiting, the rest), newest first within each.
_LIST_ORDER: Final[dict[str, int]] = {"danger": 0, "warning": 1, "info": 2, "neutral": 3}
# A detail longer than this (or of more than one paragraph) folds its rest under Show details.
_FOLD_CHARACTERS: Final = 260
_EDGE_MARGIN: Final = 16
# The words keep at least about this many characters beside the buttons; narrower, the buttons
# take a row of their own under the words (0.8.17).
WORDS_MIN_CHARACTERS: Final = 34
# The banners' share of the window's height at most; beyond it they scroll (0.8.17).
MAX_HEIGHT_SHARE: Final = 0.45
_MIN_SCROLL_HEIGHT: Final = 96
_SPACING: Final = 6


@dataclass(frozen=True, slots=True)
class BannerAction:
    """One of a banner's (at most two) actions."""

    label: str
    callback: Callable[[], None]
    # The button's object name (tests, the tour and Help find it by name).
    name: str = ""
    tooltip: str = ""
    # The banner goes once the action ran (its condition is handled by the action).
    dismisses: bool = False


@dataclass(frozen=True, slots=True)
class BannerSpec:
    """What one banner says and offers."""

    key: str
    tone: BannerTone
    title: str
    text: str = ""
    actions: tuple[BannerAction, ...] = ()
    # Dismissal holds while the state token stays the same (see the module docstring).
    state: str = ""
    # The banner's object name; defaults to ``shellBanner``.
    name: str = ""
    # "" uses the tone's icon; otherwise one of ICON_NAMES.
    icon: str = ""
    # A general notice Home carries in Configuration and health.
    health_notice: bool = False

    def __post_init__(self) -> None:
        if self.tone not in BANNER_TONES:
            raise ValueError(f"Unknown banner tone {self.tone!r}.")
        if len(self.actions) > MAX_ACTIONS:
            raise ValueError("A banner offers at most two actions.")
        if self.icon and self.icon not in ICON_NAMES:
            raise ValueError(f"Unknown banner icon {self.icon!r}.")
        if not self.key:
            raise ValueError("A banner needs a key.")


def split_detail(text: str) -> tuple[str, str]:
    """The detail's first paragraph and the rest that Show details unfolds ("" when short)."""

    stripped = text.strip()
    first, separator, rest = stripped.partition("\n\n")
    if separator and rest.strip():
        return first.strip(), rest.strip()
    if len(stripped) <= _FOLD_CHARACTERS:
        return stripped, ""
    cut = stripped.rfind(". ", 0, _FOLD_CHARACTERS)
    if cut < 0:
        return stripped, ""
    return stripped[: cut + 1], stripped[cut + 2 :].strip()


class BannerIcon(QLabel):
    """The banner's icon, painted in the label's text colour (the tone's, from the theme)."""

    def __init__(self, icon: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shellBannerIcon")
        self._icon = icon
        self.setAccessibleName("")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    @property
    def icon_name(self) -> str:
        return self._icon

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self.update()

    def _side(self) -> int:
        return max(16, QFontMetrics(self.font()).height() + 2)

    def sizeHint(self) -> QSize:
        side = self._side()
        return QSize(side, side)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        side = float(self._side())
        color = self.palette().color(QPalette.ColorRole.WindowText)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            box = QRectF(0.0, 0.0, side, side)
            if self._icon == "lock":
                lock_icon(color, size=int(side)).paint(painter, box.toRect())
            elif self._icon == "info":
                _paint_info(painter, box, color)
            else:
                paint_state_glyph(painter, self._icon, box, color)


def _paint_info(painter: QPainter, box: QRectF, color: QColor) -> None:
    """An "i" in a circle (the design set has no info glyph)."""

    side = box.width()
    pen = QPen(color)
    pen.setWidthF(max(1.2, side * 0.09))
    painter.save()
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    inset = side * 0.08
    painter.drawEllipse(box.adjusted(inset, inset, -inset, -inset))
    painter.drawLine(
        QPointF(box.left() + side / 2, box.top() + side * 0.44),
        QPointF(box.left() + side / 2, box.top() + side * 0.72),
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    dot = side * 0.11
    centre = QPointF(box.left() + side / 2, box.top() + side * 0.30)
    painter.drawEllipse(centre, dot / 1.6, dot / 1.6)
    painter.restore()


class Banner(QFrame):
    """One banner: icon, title and detail, up to two actions, Show details and Dismiss."""

    dismiss_requested = Signal(str)
    # 0.8.62: the banner's key, just before one of its actions runs.
    action_started = Signal(str)

    def __init__(self, spec: BannerSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("shellBanner", True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._spec = spec
        self._action_buttons: list[QPushButton] = []
        self._action_signature: tuple[tuple[str, str, str], ...] | None = None
        layout = QGridLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.setHorizontalSpacing(10)
        layout.setVerticalSpacing(6)
        self._grid = layout
        self._stacked = False
        self._width_timer = deferred_layout_timer(self, self._fit)
        self._column = False
        self.icon = BannerIcon(spec.icon or BANNER_ICONS[spec.tone])
        layout.addWidget(self.icon, 0, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(2)
        self.title_label = QLabel()
        self.title_label.setObjectName("shellBannerTitle")
        self.title_label.setProperty("typeStyle", "bodyStrong")
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        words.addWidget(self.title_label)
        self.text_label = QLabel()
        self.text_label.setObjectName("shellBannerText")
        self.text_label.setWordWrap(True)
        self.text_label.setTextFormat(Qt.TextFormat.PlainText)
        self.text_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.text_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        words.addWidget(self.text_label)
        self.more_label = QLabel()
        self.more_label.setObjectName("shellBannerMoreText")
        self.more_label.setWordWrap(True)
        self.more_label.setTextFormat(Qt.TextFormat.PlainText)
        self.more_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.more_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.more_label.hide()
        words.addWidget(self.more_label)
        layout.addLayout(words, 0, 1)
        layout.setColumnStretch(1, 1)
        # The buttons (the actions, Show details, Dismiss) in one row: beside the words, or under
        # them when the banner is narrow (``_fit``).
        self.buttons = QWidget(self)
        self.buttons.setObjectName("shellBannerButtons")
        buttons = QHBoxLayout(self.buttons)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        self._buttons_layout = buttons
        self._actions_layout = QHBoxLayout()
        self._actions_layout.setContentsMargins(0, 0, 0, 0)
        self._actions_layout.setSpacing(6)
        buttons.addLayout(self._actions_layout)
        layout.addWidget(self.buttons, 0, 2, Qt.AlignmentFlag.AlignTop)
        self.details_button = QPushButton("Show details")
        self.details_button.setObjectName("shellBannerDetailsButton")
        self.details_button.setProperty("kind", "quiet")
        self.details_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(self._show_details)
        buttons.addWidget(self.details_button, 0, Qt.AlignmentFlag.AlignTop)
        self.dismiss_button = QPushButton("Dismiss")
        self.dismiss_button.setObjectName("shellBannerDismissButton")
        self.dismiss_button.setProperty("kind", "quiet")
        self.dismiss_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.dismiss_button.clicked.connect(self.dismiss)
        buttons.addWidget(self.dismiss_button, 0, Qt.AlignmentFlag.AlignTop)
        self._apply(spec)

    # Narrow banners ---------------------------------------------------------------------------

    @property
    def stacked(self) -> bool:
        """Whether the buttons sit under the words (a narrow banner)."""

        return self._stacked

    def _fit(self) -> None:
        """Put the buttons beside the words, or under them when the words would be too narrow
        beside them (the buttons always keep their full width)."""

        margins = self._grid.contentsMargins()
        spacing = self._grid.horizontalSpacing()
        width = self._available_width()
        words = QFontMetrics(self.font()).averageCharWidth() * WORDS_MIN_CHARACTERS
        row = self._row_width()
        needed = (
            margins.left()
            + margins.right()
            + self.icon.sizeHint().width()
            + words
            + row
            + 2 * spacing
        )
        stacked = width < needed
        # Under the words the row has the width beside the icon; narrower than the row, the
        # buttons go one under the other.
        column = stacked and (
            width - margins.left() - margins.right() - self.icon.sizeHint().width() - spacing < row
        )
        if column != self._column:
            self._column = column
            direction = (
                QBoxLayout.Direction.TopToBottom if column else QBoxLayout.Direction.LeftToRight
            )
            self._buttons_layout.setDirection(direction)
            self._actions_layout.setDirection(direction)
            self._relayout()
        if stacked == self._stacked:
            return
        self._stacked = stacked
        self._grid.removeWidget(self.buttons)
        if stacked:
            self._grid.addWidget(
                self.buttons, 1, 1, 1, 2, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
            )
        else:
            self._grid.addWidget(self.buttons, 0, 2, Qt.AlignmentFlag.AlignTop)
        self._relayout()

    def _relayout(self) -> None:
        """The buttons moved or turned: their row's and the banner's sizes are asked again."""

        self._actions_layout.invalidate()
        self._buttons_layout.invalidate()
        self.buttons.updateGeometry()
        self._grid.invalidate()
        self.updateGeometry()

    def _available_width(self) -> int:
        """The banner's width, or the banner area's view when that is narrower (a banner in
        the area's scroll view is never narrower than its own minimum)."""

        width = self.width()
        content = self.parentWidget()
        viewport = None if content is None else content.parentWidget()
        if viewport is not None and viewport.objectName() == "qt_scrollarea_viewport":
            width = min(width, viewport.width())
        return width

    def refit(self) -> None:
        """Place the buttons for the width the banner has now (the area's resize)."""

        self._fit()

    def _row_width(self) -> int:
        """The buttons' width side by side (while they are shown one under the other)."""

        shown = [*self._action_buttons, self.details_button, self.dismiss_button]
        widths = [button.sizeHint().width() for button in shown if not button.isHidden()]
        return sum(widths) + self._buttons_layout.spacing() * max(0, len(widths) - 1)

    @property
    def buttons_in_column(self) -> bool:
        """Whether the buttons are one under the other (a very narrow banner)."""

        return self._column

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._width_timer.start()

    # What it shows ----------------------------------------------------------------------------

    @property
    def spec(self) -> BannerSpec:
        return self._spec

    @property
    def key(self) -> str:
        return self._spec.key

    @property
    def tone(self) -> str:
        return self._spec.tone

    @property
    def state(self) -> str:
        return self._spec.state

    def title(self) -> str:
        return self._spec.title

    def text(self) -> str:
        """The whole detail (also what Show details unfolds)."""

        return self._spec.text

    def action_buttons(self) -> tuple[QPushButton, ...]:
        return tuple(self._action_buttons)

    def update_spec(self, spec: BannerSpec) -> None:
        """Show ``spec`` in place (the same key: new words, tone or actions)."""

        self._apply(spec)

    def _apply(self, spec: BannerSpec) -> None:
        tone_changed = self.property("tone") != spec.tone
        self._spec = spec
        self.setObjectName(spec.name or "shellBanner")
        self.setProperty("tone", spec.tone)
        self.icon.set_icon(spec.icon or BANNER_ICONS[spec.tone])
        self.title_label.setText(spec.title)
        first, rest = split_detail(spec.text)
        self.text_label.setText(first)
        self.text_label.setVisible(bool(first))
        self.more_label.setText(rest)
        self.details_button.setVisible(bool(rest))
        if not rest:
            self.details_button.setChecked(False)
        self.more_label.setVisible(bool(rest) and self.details_button.isChecked())
        self.setAccessibleName(spec.title)
        self.setAccessibleDescription(spec.text)
        self.dismiss_button.setAccessibleName(f"Dismiss: {spec.title}")
        self.dismiss_button.setToolTip(
            "Dismiss this message (Esc). It comes back if things change."
        )
        self._set_actions(spec.actions)
        if tone_changed:
            for widget in (self, self.icon, self.title_label, self.text_label, self.more_label):
                style = widget.style()
                if style is not None:
                    style.unpolish(widget)
                    style.polish(widget)
            self.icon.update()

    def _set_actions(self, actions: tuple[BannerAction, ...]) -> None:
        signature = tuple((action.label, action.name, action.tooltip) for action in actions)
        if signature == self._action_signature:
            return  # the same buttons (a refresh): keep them, and the focus in them
        self._action_signature = signature
        for button in self._action_buttons:
            self._actions_layout.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._action_buttons = []
        for index, action in enumerate(actions):
            button = QPushButton(action.label, self)
            button.setObjectName(action.name or f"shellBannerAction{index}")
            button.setProperty("actionIcon", NO_ACTION_ICON)
            button.setAccessibleName(action.label.rstrip("…"))
            if action.tooltip:
                button.setToolTip(action.tooltip)
            button.clicked.connect(lambda _checked=False, position=index: self._run(position))
            self._actions_layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            self._action_buttons.append(button)
        self._fit()

    def _run(self, position: int) -> None:
        actions = self._spec.actions
        if not 0 <= position < len(actions):
            return
        action = actions[position]
        self.action_started.emit(self._spec.key)
        if action.dismisses:
            self.dismiss()
        action.callback()

    def _show_details(self, shown: bool) -> None:
        self.more_label.setVisible(shown and bool(self.more_label.text()))
        self.details_button.setText("Hide details" if shown else "Show details")

    def dismiss(self) -> None:
        self.dismiss_requested.emit(self._spec.key)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)


class BannerArea(QWidget):
    """The shell's stack of banners, below the top bar and above the workspace."""

    changed = Signal()
    # 0.8.62: a banner's key when it is announced (new, or shown again with a new state), and
    # when one of its actions is about to run.
    announced = Signal(str)
    action_started = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("shellBannerArea")
        self.setAccessibleName("Messages that need your attention")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._banners: list[Banner] = []
        self._dismissed: dict[str, str] = {}
        self._expanded = False
        self._show_area = True
        self._show_health_notices = True
        # 0.8.62: shown in the Needs you list (``show_in_list``).
        self._in_list = False
        self._shut_down = False
        layout = QVBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(_EDGE_MARGIN, 8, _EDGE_MARGIN, 8)
        layout.setSpacing(_SPACING)
        # 0.8.17: the banners scroll beyond MAX_HEIGHT_SHARE of the window's height.
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("shellBannerScroll")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._content = QWidget()
        self._content.setObjectName("shellBannerStack")
        self._stack = QVBoxLayout(self._content)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._stack.setSpacing(_SPACING)
        self.scroll_area.setWidget(self._content)
        self.scroll_area.viewport().setAutoFillBackground(False)
        self._content.setAutoFillBackground(False)
        layout.addWidget(self.scroll_area)
        self._content.installEventFilter(self)
        # A banner's height changed (its words, Show details, its buttons moved): fit once the
        # layouts settled. The area's own timer: it goes with the area and stops at shutdown.
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._fit_height)
        more_row = QHBoxLayout()
        more_row.setContentsMargins(0, 0, 0, 0)
        self.more_button = QPushButton()
        self.more_button.setObjectName("shellBannerMoreButton")
        self.more_button.setProperty("kind", "quiet")
        self.more_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.more_button.clicked.connect(self._toggle_more)
        self.more_button.hide()
        more_row.addWidget(self.more_button)
        more_row.addStretch(1)
        layout.addLayout(more_row)
        self.hide()

    # Reading it -------------------------------------------------------------------------------

    def banners(self) -> tuple[Banner, ...]:
        """Every banner, newest first (including those folded under "N more")."""

        return tuple(self._banners)

    def listed_banners(self) -> tuple[Banner, ...]:
        """The banners in the order they are drawn: newest first, or (in the Needs you list)
        the most serious first and the newest first within each tone."""

        if not self._in_list:
            return tuple(self._banners)
        position = {id(banner): index for index, banner in enumerate(self._banners)}
        return tuple(
            sorted(
                self._banners,
                key=lambda banner: (_LIST_ORDER.get(banner.tone, 9), position[id(banner)]),
            )
        )

    def shown_banners(self) -> tuple[Banner, ...]:
        """The banners on screen now (at most three unless "N more" is unfolded)."""

        return tuple(banner for banner in self._banners if not banner.isHidden())

    def banner(self, key: str) -> Banner | None:
        return next((banner for banner in self._banners if banner.key == key), None)

    def keys(self) -> tuple[str, ...]:
        return tuple(banner.key for banner in self._banners)

    def is_dismissed(self, key: str) -> bool:
        return key in self._dismissed

    @property
    def folded_count(self) -> int:
        """How many banners "N more" holds now (0 when unfolded, in the list, or three or
        fewer)."""

        if self._expanded or self._in_list:
            return 0
        return max(0, len(self._eligible_banners()) - MAX_VISIBLE)

    @property
    def in_list(self) -> bool:
        """Whether the area is shown in the Needs you list (``show_in_list``)."""

        return self._in_list

    # Changing it ------------------------------------------------------------------------------

    def set_presentation(self, *, visible: bool, health_notices: bool) -> None:
        """Choose what the workspace shows separately from the stored notices."""

        if self._shut_down or (visible, health_notices) == (
            self._show_area,
            self._show_health_notices,
        ):
            return
        self._show_area = visible
        self._show_health_notices = health_notices
        self._arrange(notify=False)

    def show_in_list(self) -> None:
        """0.8.62: the area lives in the Needs you list (``ui/needs_you.py``). Every notice shows
        (the general ones Home carries too), none folds under "N more", the list's margins are
        its own and the list scrolls, so the area never caps its height."""

        if self._shut_down or self._in_list:
            return
        self._in_list = True
        self._show_area = True
        self._show_health_notices = True
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._arrange(notify=False)

    def show_banner(self, spec: BannerSpec) -> Banner | None:
        """Show ``spec`` (new on top, or updated in place); None while dismissed or shut down."""

        if self._shut_down:
            return None
        dismissed = self._dismissed.get(spec.key)
        if dismissed is not None:
            if dismissed == spec.state:
                return None
            del self._dismissed[spec.key]
        banner = self.banner(spec.key)
        if banner is not None:
            moved = banner.state != spec.state
            banner.update_spec(spec)
            if moved:
                self._banners.remove(banner)
                self._banners.insert(0, banner)
                self._stack.removeWidget(banner)
                self._stack.insertWidget(0, banner)
                self._announce_banner(banner)
            self._arrange()
            return banner
        banner = Banner(spec, self)
        banner.dismiss_requested.connect(self.dismiss)
        banner.action_started.connect(self.action_started)
        self._banners.insert(0, banner)
        self._stack.insertWidget(0, banner)
        self._arrange()
        self._announce_banner(banner)
        return banner

    def _announce_banner(self, banner: Banner) -> None:
        spec = banner.spec
        if self._show_health_notices or not spec.health_notice:
            announce(banner, f"{spec.title} {spec.text}".strip())
        self.announced.emit(spec.key)

    def dismiss(self, key: str) -> None:
        """The user dismissed it: hidden until its state token changes."""

        banner = self.banner(key)
        if banner is None:
            return
        self._dismissed[key] = banner.state
        self._drop(banner)

    def remove(self, key: str, *, forget: bool = True) -> None:
        """Its condition cleared: remove it, and (``forget``) forget a dismissal of it."""

        if forget:
            self._dismissed.pop(key, None)
        banner = self.banner(key)
        if banner is not None:
            self._drop(banner)

    def forget(self, key: str) -> None:
        """Forget a dismissal, so the next ``show_banner`` of the key shows it."""

        self._dismissed.pop(key, None)

    def clear(self) -> None:
        for banner in tuple(self._banners):
            self._drop(banner, arrange=False)
        self._arrange()

    def shutdown(self) -> None:
        """The window is closing: remove every banner and show no new one."""

        self._shut_down = True
        self.clear()
        self._fit_timer.stop()

    # Height (0.8.17) ---------------------------------------------------------------------------

    @property
    def fit_timer(self) -> QTimer:
        return self._fit_timer

    def _height_cap(self) -> int | None:
        if self._in_list:
            return None  # the Needs you list scrolls (0.8.62)
        top = self.window()
        if top is self or top is None:
            return None
        return max(_MIN_SCROLL_HEIGHT, int(top.height() * MAX_HEIGHT_SHARE))

    def _fit_height(self) -> None:
        """The banners' height for the area's width, at most the window's share."""

        if self._shut_down:
            return
        for banner in self._banners:
            banner.refit()
        width = self.scroll_area.viewport().width()
        if width <= 0:
            width = self.width() - 2 * _EDGE_MARGIN
        if self._stack.hasHeightForWidth() and width > 0:
            needed = self._stack.totalHeightForWidth(width)
        else:
            needed = self._content.sizeHint().height()
        cap = self._height_cap()
        height = needed if cap is None else min(needed, cap)
        if self.scroll_area.height() != height or self.scroll_area.minimumHeight() != height:
            self.scroll_area.setFixedHeight(max(0, height))

    @property
    def scrolls(self) -> bool:
        """Whether the banners are taller than the area shows (they scroll)."""

        return self.scroll_area.verticalScrollBar().maximum() > 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._content and event.type() == QEvent.Type.LayoutRequest:
            self._fit_timer.start()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_timer.start()

    # Layout -----------------------------------------------------------------------------------

    def _drop(self, banner: Banner, *, arrange: bool = True) -> None:
        if banner in self._banners:
            self._banners.remove(banner)
        self._stack.removeWidget(banner)
        banner.hide()
        banner.deleteLater()
        if arrange:
            self._arrange()

    def _toggle_more(self) -> None:
        self._expanded = not self._expanded
        self._arrange()

    def _eligible_banners(self) -> list[Banner]:
        if self._show_health_notices:
            return self._banners
        return [banner for banner in self._banners if not banner.spec.health_notice]

    def _arrange(self, *, notify: bool = True) -> None:
        eligible = self._eligible_banners()
        if len(self._banners) <= MAX_VISIBLE:
            self._expanded = False
        if self._in_list:
            for index, banner in enumerate(self.listed_banners()):
                if self._stack.indexOf(banner) != index:
                    self._stack.removeWidget(banner)
                    self._stack.insertWidget(index, banner)
        shown = set(eligible if self._expanded or self._in_list else eligible[:MAX_VISIBLE])
        for banner in self._banners:
            banner.setVisible(banner in shown)
        folded = 0 if self._in_list else len(eligible) - MAX_VISIBLE
        if folded > 0:
            self.more_button.setText("Show fewer" if self._expanded else f"{folded:,} more")
            self.more_button.setAccessibleName(
                "Show fewer messages" if self._expanded else f"Show {folded:,} more messages"
            )
            self.more_button.show()
        else:
            self.more_button.hide()
        self.setVisible(self._show_area and bool(eligible))
        self._fit_height()
        self._fit_timer.start()
        if notify:
            self.changed.emit()


__all__ = [
    "BANNER_ICONS",
    "BANNER_TONES",
    "MAX_ACTIONS",
    "MAX_HEIGHT_SHARE",
    "MAX_VISIBLE",
    "Banner",
    "BannerAction",
    "BannerArea",
    "BannerIcon",
    "BannerSpec",
    "BannerTone",
    "split_detail",
]
