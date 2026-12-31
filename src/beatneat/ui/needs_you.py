"""The Needs you button in each workspace's title row, and the list it opens (0.8.62).

Home's Needs you button is redundant there (Home's
Configuration and health card lists every need), and the other pages show it in their title bar
instead of the banners that used to stack at their top.

* **Where.** Every workspace but Home has the button in its title row, the row with the page's
  title: Library, Review, Duplicates, Tools and each tool's page, Activity and its journal,
  Analytics, Settings and Documentation. ``NeedsYouHub.scan`` finds a page's titles by their
  object names (``TITLE_LABELS``) when the page is built (with the window, or on first open) or
  first shown, and places one button after the row's stretch (or after the words that take the
  row's spare room), next in the Tab order after what comes before it, so a page built later has
  the same Tab order as one built with the window. A title alone in a column gets a row of its
  own with the button at its end.
* **What it says.** "3 need you" counts what needs the user, as Home's card counts it: the same
  rows, the checks that need you and the notices (``ui/shell_wiring`` hands them over). The most
  serious level is its icon, outline and fill, from the design system's status colours, never
  colour alone: a cross on solid red when something failed, "!" on a red outline when something
  needs you, and "i" on the accent outline ("1 notice") when only notices for your information
  wait. "· 2 new" counts the warnings and failures shown since the list was last opened. With
  nothing to say, the button hides (as the top bar's writer chip does). In a title row too
  narrow for its words it keeps its icon and the count ("3"), and in one fuller still (Library
  at Large text and 1366 px) its icon alone; its tooltip and screen-reader name keep the whole
  sentence.
* **The list.** A click, Enter or Space opens the list under the button: the notices first,
  each with its actions, Show details and Dismiss (``ui/shell_banners`` in ``show_in_list``),
  then the checks Configuration and health lists as needs, each with its button. The focus goes
  to the most serious one. Esc, a click outside, the button again, an action, a check's button
  or another page closes it; **Open Home** shows Home's card. Dismissing a notice keeps the list
  open for the next one.
* **A new failure**. ``failures_appeared`` carries each
  failure that reaches the list while the window runs: a failed notice when it is announced
  (new, or shown again because it happened again), a notice that became a failure, and a check
  that started failing since the checks were first read (``set_rows(checks_read=...)``: the
  first rows that carry the checks are what was there at start, never new). The failure
  message in the window's corner follows it (``ui/needs_you_messages.py``); warnings and
  notices only change the button. ``open_panel(item=...)`` opens the list at one item.
* Nothing here changes files, so nothing is amber. A notice's own actions keep their words.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPalette, QResizeEvent, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.focus_order import place_in_tab_order
from beatneat.ui.home_configuration_panel import NeedRow
from beatneat.ui.home_dashboard import StatusRow, ordered_needs
from beatneat.ui.home_health_icons import HealthIcon, icon_pixmap
from beatneat.ui.layout_items import layout_entries, layout_widgets, nested_layouts
from beatneat.ui.shell_banners import Banner, BannerArea
from beatneat.ui.wrapping_row import WrappingRowLayout

NeedsLevel = Literal["none", "notice", "attention", "failed"]

# The object names of the titles whose rows get the button (each page's title row).
TITLE_LABELS: Final[tuple[str, ...]] = (
    "libraryTitle",
    "reviewTitle",
    "duplicatesTitle",
    "toolsTitle",
    "toolRunTitle",
    "activityTitle",
    "historyTitle",
    "analyticsTitle",
    "settingsTitle",
    "documentationTitle",
)
# The page stacks inside a workspace whose pages have titles of their own (each tool's page,
# Activity's journal): the hub follows them, so a page shown later gets its button too.
FOLLOWED_STACKS: Final[tuple[str, ...]] = ("toolsPages", "activityPages")
# The titles a page can hold several of (Tools: one per tool page it has built).
_REPEATED_TITLES: Final = frozenset({"toolRunTitle"})
# Each workspace page's titles and page stacks, by the page's object name: a search for a name
# walks the whole page (about 0.6 ms in Settings, which has thousands of widgets), so a known
# page is searched only for its own. Any other root (a tool's page) is searched for every name.
PAGE_PARTS: Final[dict[str, tuple[tuple[str, ...], tuple[str, ...]]]] = {
    "homeWorkspace": ((), ()),
    "libraryPage": (("libraryTitle",), ()),
    "reviewPage": (("reviewTitle",), ()),
    "duplicatesPage": (("duplicatesTitle",), ()),
    "toolsPage": (("toolsTitle", "toolRunTitle"), ("toolsPages",)),
    "activityPage": (("activityTitle", "historyTitle"), ("activityPages",)),
    "researchRoutePlaceholder": ((), ()),
    "analyticsWorkspace": (("analyticsTitle",), ()),
    "settingsPage": (("settingsTitle",), ()),
    "documentationPage": (("documentationTitle",), ()),
}
# The icon each level shows (``ui/home_health_icons``).
LEVEL_ICONS: Final[dict[str, str]] = {
    "failed": "cross",
    "attention": "alert",
    "notice": "state_info",
}
# The list's width at most, and its distance from the workspace's edges.
LIST_WIDTH: Final = 560
LIST_MIN_WIDTH: Final = 300
LIST_MIN_HEIGHT: Final = 160
_EDGE: Final = 16
# The banner tones that count as new until the list is opened.
_SERIOUS_TONES: Final = frozenset({"warning", "danger"})
# How many needs the button's tooltip names.
_TOOLTIP_LINES: Final = 6
_ATTACHED = "needsYouAttached"
_SCANNED = "needsYouScanned"
_FOLLOWED = "needsYouFollowed"
# The keys of the items in the list: a notice by its banner key, a check by its label and
# destination (the list's own key for its row).
_BANNER_ITEM: Final = "banner:"
_CHECK_ITEM: Final = "check:"
_CHECK_SEPARATOR: Final = "\x1f"


def banner_item(key: str) -> str:
    """The list's key for the notice whose banner key is ``key``."""

    return f"{_BANNER_ITEM}{key}"


def check_item(row: StatusRow) -> str:
    """The list's key for a check of Configuration and health (one that stands for no notice)."""

    return f"{_CHECK_ITEM}{row.label}{_CHECK_SEPARATOR}{row.destination}"


@dataclass(frozen=True, slots=True)
class FailureItem:
    """A failure that reached the Needs you list (``NeedsYouHub.failures_appeared``)."""

    key: str
    title: str
    # A notice announces itself to screen readers when it shows; a check does not.
    announced: bool = False


def needs_you_text(count: int) -> str:
    """ "1 needs you", "3 need you" (Home's card heading says the same)."""

    return words.ALERTS_NEEDS(n=count)


def _notices_text(count: int) -> str:
    return words.ALERTS_NOTICES(n=count)


@dataclass(frozen=True, slots=True)
class NeedsSummary:
    """What the button says: how many need you, notices, failures and new ones."""

    needs: int = 0
    notices: int = 0
    failed: int = 0
    unseen: int = 0
    titles: tuple[str, ...] = ()

    @property
    def level(self) -> NeedsLevel:
        if self.failed:
            return "failed"
        if self.needs:
            return "attention"
        if self.notices:
            return "notice"
        return "none"

    @property
    def heading(self) -> str:
        """The list's heading: "3 need you", or "1 notice" when only notices wait."""

        if self.needs:
            return needs_you_text(self.needs)
        return _notices_text(self.notices) if self.notices else words.ALERTS_EMPTY()

    @property
    def text(self) -> str:
        """The button's words ("" when it hides)."""

        if self.level == "none":
            return ""
        return self.heading + (f" · {words.ALERTS_NEW(n=self.unseen)}" if self.unseen else "")

    @property
    def short_text(self) -> str:
        """The button's words in a narrow title row: the count beside its icon."""

        if self.level == "none":
            return ""
        return display_number(self.needs or self.notices)

    @property
    def accessible_name(self) -> str:
        if self.level == "none":
            return words.ALERTS_EMPTY()
        if not self.needs:
            return words.ALERTS_NOTICE_NAME(notices=_notices_text(self.notices))
        parts = [words.ALERTS_ITEMS(n=self.needs)]
        if self.failed:
            parts.append(words.ALERTS_FAILED(n=self.failed))
        if self.unseen:
            parts.append(words.ALERTS_NEW(n=self.unseen))
        if self.notices:
            parts.append(_notices_text(self.notices))
        return ", ".join(parts)

    @property
    def tooltip(self) -> str:
        if self.level == "none":
            return words.ALERTS_EMPTY_HINT()
        first = self.heading + (f" ({words.ALERTS_FAILED(n=self.failed)})" if self.failed else "")
        lines = [f"• {title}" for title in self.titles[:_TOOLTIP_LINES]]
        more = len(self.titles) - len(lines)
        if more > 0:
            lines.append(f"• {words.ALERTS_MORE(n=more)}")
        return "\n".join((first, *lines, words.ALERTS_HINT()))


def summarize(rows: tuple[StatusRow, ...], *, unseen: int = 0) -> NeedsSummary:
    """The summary of Home's Configuration and health rows (its checks and its notices)."""

    needs = ordered_needs(rows)
    notices = tuple(row for row in rows if row.banner and row.tone != "attention")
    return NeedsSummary(
        needs=len(needs),
        notices=len(notices),
        failed=sum(row.failing for row in needs),
        unseen=unseen,
        titles=tuple(row.need or row.label for row in needs) + tuple(row.label for row in notices),
    )


def banner_row(banner: Banner) -> StatusRow:
    """A notice as Home's card lists it (``ShellWiring._show_home_status`` builds the same
    row): a warning or failure needs you, anything else is a notice."""

    spec = banner.spec
    needs = spec.tone in _SERIOUS_TONES
    return StatusRow(
        spec.title,
        spec.text,
        words.ALERTS_LABEL() if needs else words.ALERTS_NOTICE(),
        "attention" if needs else "neutral",
        need=spec.title if needs else "",
        failing=spec.tone == "danger",
        banner=spec.key,
    )


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


class NeedsYouButton(QPushButton):
    """The title row's button: its count and level; hidden when nothing needs the user."""

    ICON_SIZE = 16

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._level: NeedsLevel = "none"
        self._full_text = ""
        self._short_text = ""
        self._full_hint = QSize()
        self._icon_hint = QSize()
        # The words from the longest to none, each with the width it needs.
        self._fits: tuple[tuple[str, int], ...] = ()
        self.setObjectName("needsYouButton")
        # The button draws its level's icon itself (decorate_action_buttons leaves it alone).
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setProperty("needsLevel", "none")
        self.setCheckable(True)
        # Its words when the row has room, down to the icon and the count when it has not.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setIconSize(QSize(self.ICON_SIZE, self.ICON_SIZE))
        self.setAccessibleDescription(words.ALERTS_OPEN())
        self.hide()

    @property
    def level(self) -> NeedsLevel:
        return self._level

    @property
    def full_text(self) -> str:
        """The whole sentence ("3 need you · 1 new"), shown when the row has room."""

        return self._full_text

    @property
    def compact(self) -> bool:
        """Whether the row is too narrow for the words (the icon and the count show)."""

        return bool(self._full_text) and self.text() != self._full_text

    def show_summary(self, summary: NeedsSummary) -> None:
        level = summary.level
        self._full_text = summary.text
        self._short_text = summary.short_text
        self.setToolTip(summary.tooltip)
        self.setAccessibleName(summary.accessible_name)
        self._level = level
        if self.property("needsLevel") != level:
            self.setProperty("needsLevel", level)
            _repolish(self)
        self._refresh_icon()
        self._measure()
        self.setVisible(level != "none")

    def _measure(self) -> None:
        """The sizes of the whole sentence, of its first part ("3 need you"), of the count and
        of the icon alone (the Text size and theme decide)."""

        texts = (self._full_text, self._full_text.split(" · ")[0], self._short_text, "")
        hints = []
        for text in texts:
            super().setText(text)
            hints.append(super().sizeHint())
        self._full_hint, self._icon_hint = hints[0], hints[-1]
        self._fits = tuple((t, hint.width()) for t, hint in zip(texts, hints, strict=True))
        self.updateGeometry()
        self._fit_text()

    def _fit_text(self) -> None:
        """As much of the sentence as the row has room for, down to the count and the icon alone
        (a title row full at Large text: its tooltip and screen-reader name keep the
        sentence)."""

        text = self._full_text
        if self._fits and self.isVisible():
            width = self.width()
            text = next((part for part, needed in self._fits if width >= needed), "")
        if self.text() != text:
            super().setText(text)

    def sizeHint(self) -> QSize:
        return self._full_hint if self._full_hint.isValid() else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self._icon_hint if self._icon_hint.isValid() else super().minimumSizeHint()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_text()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._fit_text()

    def _refresh_icon(self) -> None:
        key = LEVEL_ICONS.get(self._level)
        if key is None:
            self.setIcon(QIcon())
            return
        self.ensurePolished()
        color = self.palette().color(QPalette.ColorRole.ButtonText)
        self.setIcon(QIcon(icon_pixmap(key, self.ICON_SIZE, color, self.devicePixelRatioF())))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # A theme switch polishes the button again: the icon takes the new text colour, and
        # another Text size changes what the words need.
        kind = event.type()
        if kind in {QEvent.Type.PaletteChange, QEvent.Type.StyleChange}:
            self._refresh_icon()
        if kind in {QEvent.Type.StyleChange, QEvent.Type.FontChange} and self._full_text:
            self._measure()


class NeedsYouPanel(QFrame):
    """The list the button opens, over the workspace under the button (see the module
    docstring). ``destination_requested`` carries a check's destination (as Home's card)."""

    destination_requested = Signal(str)
    home_requested = Signal()
    close_requested = Signal()

    def __init__(self, area: BannerArea, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("needsYouPanel")
        self.setAccessibleName(words.ALERTS_LABEL())
        self.setProperty("needsLevel", "none")
        self.hide()
        self._area = area
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 12, 12)
        layout.setSpacing(8)
        self._layout = layout
        header = QHBoxLayout()
        header.setSpacing(8)
        self._header_layout = header
        self.icon = HealthIcon("alert", 16, self)
        self.icon.setObjectName("needsYouPanelIcon")
        header.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = QLabel(words.ALERTS_EMPTY(), self)
        self.title.setObjectName("needsYouPanelTitle")
        header.addWidget(self.title, 1)
        self.home_button = QPushButton(words.ALERTS_HOME(), self)
        self.home_button.setObjectName("needsYouOpenHomeButton")
        self.home_button.setProperty("kind", "quiet")
        self.home_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.home_button.setToolTip(words.ALERTS_HOME_HINT())
        self.home_button.clicked.connect(self.home_requested)
        header.addWidget(self.home_button)
        self.close_button = QPushButton(words.ALERTS_CLOSE(), self)
        self.close_button.setObjectName("needsYouCloseButton")
        self.close_button.setProperty("kind", "quiet")
        self.close_button.setProperty("actionIcon", NO_ACTION_ICON)
        self.close_button.setAccessibleName(words.ALERTS_CLOSE_NAME())
        self.close_button.setToolTip(words.ALERTS_CLOSE_HINT())
        self.close_button.clicked.connect(self.close_requested)
        header.addWidget(self.close_button)
        layout.addLayout(header)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("needsYouScroll")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.content.setObjectName("needsYouContent")
        content = QVBoxLayout(self.content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(8)
        self._content_layout = content
        self.notices_heading = QLabel(words.ALERTS_NOTICES_TITLE(), self.content)
        self.notices_heading.setObjectName("needsYouSectionHeading")
        self.notices_heading.setAccessibleName(words.ALERTS_NOTICES_NAME())
        content.addWidget(self.notices_heading)
        # The shell's banner area: its banners keep their actions, Show details and Dismiss.
        area.setParent(self.content)
        content.addWidget(area)
        area.show_in_list()
        self.checks_heading = QLabel(words.ALERTS_CHECKS_TITLE(), self.content)
        self.checks_heading.setObjectName("needsYouSectionHeading")
        self.checks_heading.setAccessibleName(words.ALERTS_CHECKS_NAME())
        content.addWidget(self.checks_heading)
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(6)
        content.addLayout(self._rows_layout)
        content.addStretch(1)
        self.scroll_area.setWidget(self.content)
        layout.addWidget(self.scroll_area, 1)
        self._rows: dict[tuple[str, str], NeedRow] = {}
        self._anchor: QWidget | None = None
        # Esc closes the list from anywhere in it (before a banner's own Esc, which dismisses).
        close = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        close.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        close.activated.connect(self.close_requested)
        # The list follows its content's height (a banner's Show details, a dismissal).
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self.refit)
        self.content.installEventFilter(self)
        self._show_sections()

    # What it lists ------------------------------------------------------------------------------

    def need_rows(self) -> tuple[NeedRow, ...]:
        """The checks listed under Configuration and health, in their order."""

        return tuple(row for row in layout_widgets(self._rows_layout) if isinstance(row, NeedRow))

    def banners(self) -> tuple[Banner, ...]:
        """The notices listed (the shell's banners), the most serious first."""

        return tuple(banner for banner in self._area.listed_banners() if not banner.isHidden())

    def set_needs(self, rows: tuple[StatusRow, ...]) -> None:
        """List Configuration and health's needs that stand for no notice (a notice lists
        itself, with its actions)."""

        titles = {banner.title() for banner in self._area.banners()}
        needs = tuple(
            row for row in ordered_needs(rows) if not row.banner and row.label not in titles
        )
        wanted = {(need.label, need.destination) for need in needs}
        for key in self._rows.keys() - wanted:
            widget = self._rows.pop(key)
            self._rows_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        now = datetime.now(UTC)
        for index, need in enumerate(needs):
            key = (need.label, need.destination)
            row = self._rows.get(key)
            if row is None:
                row = NeedRow(self.content)
                row.activated.connect(self.destination_requested)
                self._rows[key] = row
            if self._rows_layout.indexOf(row) != index:
                self._rows_layout.removeWidget(row)
                self._rows_layout.insertWidget(index, row)
            row.show_need(need, narrow=True, now=now)
            row.show()
        self._show_sections()

    def show_summary(self, summary: NeedsSummary) -> None:
        level = summary.level
        self.title.setText(summary.heading)
        self.setAccessibleName(words.ALERTS_PANEL(heading=summary.heading))
        self.icon.set_key(LEVEL_ICONS.get(level, "alert"))
        if self.property("needsLevel") != level:
            self.setProperty("needsLevel", level)
            for widget in (self, self.icon, self.title):
                _repolish(widget)
        self._show_sections()

    def _show_sections(self) -> None:
        notices = bool(self._area.banners())
        self.notices_heading.setVisible(notices)
        self.checks_heading.setVisible(bool(self._rows))
        if self.isVisible():
            self._fit_timer.start()

    # Where it shows -----------------------------------------------------------------------------

    def place(self, anchor: QWidget | None) -> None:
        """Under ``anchor`` (the button), right-aligned to it and inside the workspace."""

        self._anchor = anchor
        self.refit()

    def refit(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        width = max(LIST_MIN_WIDTH, min(LIST_WIDTH, parent.width() - 2 * _EDGE))
        anchor = self._anchor
        if (
            anchor is not None
            and shiboken6.isValid(anchor)
            and anchor.isVisible()
            and anchor.window() is parent.window()
        ):
            corner = anchor.mapTo(parent.window(), QPoint(anchor.width(), anchor.height()))
            corner = parent.mapFrom(parent.window(), corner)
            right, top = corner.x(), corner.y() + 4
        else:
            right, top = parent.width() - _EDGE, _EDGE
        left = max(_EDGE, min(right - width, parent.width() - _EDGE - width))
        room = max(LIST_MIN_HEIGHT, parent.height() - top - _EDGE)
        geometry = QRect(left, top, width, min(self._wanted_height(width), room))
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.raise_()

    def _wanted_height(self, width: int) -> int:
        margins = self._layout.contentsMargins()
        inner = width - margins.left() - margins.right()
        header_height = self._header_layout.sizeHint().height()
        content = self._content_layout
        if content.hasHeightForWidth():
            body = content.totalHeightForWidth(inner)
        else:
            body = content.totalSizeHint().height()
        return margins.top() + header_height + self._layout.spacing() + body + margins.bottom()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.content and event.type() == QEvent.Type.LayoutRequest:
            self._fit_timer.start()
        return super().eventFilter(watched, event)

    # The focus --------------------------------------------------------------------------------

    def focus_first(self) -> None:
        """The most serious item takes the focus: a failed notice's first action (or the
        notice), a failing check's button, then the first notice or check."""

        banners = self.banners()
        rows = self.need_rows()
        ordered: list[QWidget] = [
            *(banner for banner in banners if banner.tone == "danger"),
            *(row for row in rows if row.fact is not None and row.fact.failing),
            *(banner for banner in banners if banner.tone == "warning"),
            *rows,
            *banners,
        ]
        target: QWidget = ordered[0] if ordered else self.close_button
        if isinstance(target, Banner):
            buttons = target.action_buttons()
            focus: QWidget = buttons[0] if buttons else target
        elif isinstance(target, NeedRow):
            focus = target.focus_target()
        else:
            focus = target
        self.scroll_area.verticalScrollBar().setValue(0)
        self.scroll_area.ensureWidgetVisible(target, 0, 8)
        focus.setFocus(Qt.FocusReason.PopupFocusReason)

    def item_widget(self, item: str) -> QWidget | None:
        """The notice or check the list shows for ``item`` (``banner_item``, ``check_item``)."""

        if item.startswith(_BANNER_ITEM):
            key = item.removeprefix(_BANNER_ITEM)
            return next((banner for banner in self.banners() if banner.key == key), None)
        if item.startswith(_CHECK_ITEM):
            return next(
                (
                    row
                    for row in self.need_rows()
                    if row.fact is not None and check_item(row.fact) == item
                ),
                None,
            )
        return None

    def focus_item(self, item: str) -> bool:
        """0.8.62: the focus goes to ``item`` (a notice's first action, or a check's button),
        scrolled into view; False when the list does not show it."""

        target = self.item_widget(item)
        if target is None:
            return False
        if isinstance(target, Banner):
            buttons = target.action_buttons()
            focus: QWidget = buttons[0] if buttons else target
        elif isinstance(target, NeedRow):
            focus = target.focus_target()
        else:
            focus = target
        self.scroll_area.ensureWidgetVisible(target, 0, 8)
        focus.setFocus(Qt.FocusReason.PopupFocusReason)
        return True

    def focus_chain(self) -> tuple[QWidget, ...]:
        """What Tab walks in the list, in reading order: Open Home and Close, each notice's
        buttons (its actions, Show details, Dismiss), then each check's button."""

        chain: list[QWidget] = [self.home_button, self.close_button]
        for banner in self.banners():
            chain += [*banner.action_buttons(), banner.details_button, banner.dismiss_button]
        chain += [row.focus_target() for row in self.need_rows()]
        return tuple(
            widget
            for widget in chain
            if widget.isVisibleTo(self) and widget.focusPolicy() & Qt.FocusPolicy.TabFocus
        )

    def focusNextPrevChild(self, next: bool) -> bool:
        """Tab and Shift+Tab go round the list (as in a dialog) until Esc closes it."""

        chain = self.focus_chain()
        if not self.isVisible() or not chain:
            return super().focusNextPrevChild(next)
        current = QApplication.focusWidget()
        index = chain.index(current) if current in chain else -1
        target = chain[(index + (1 if next else -1)) % len(chain)]
        target.setFocus(
            Qt.FocusReason.TabFocusReason if next else Qt.FocusReason.BacktabFocusReason
        )
        self.scroll_area.ensureWidgetVisible(target, 0, 8)
        return True


class NeedsYouHub(QObject):
    """The buttons, their list and what they say (see the module docstring)."""

    destination_requested = Signal(str)
    home_requested = Signal()
    changed = Signal()
    # 0.8.62: the failures that just reached the list (a tuple of FailureItem), and the list
    # opening (the failure message goes: the list shows what it named).
    failures_appeared = Signal(object)
    opened = Signal()

    def __init__(self, overlay: QWidget, area: BannerArea, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._overlay = overlay
        self._area = area
        # Home's rows once the shell hands them over; until then the notices alone.
        self._rows: tuple[StatusRow, ...] | None = None
        # The tone of each notice when last seen (a notice that becomes a failure is new), and
        # the failing checks once the checks were first read (None until then).
        self._tones: dict[str, str] = {}
        self._failing_checks: set[str] | None = None
        self._unseen: set[str] = set()
        self._buttons: list[NeedsYouButton] = []
        self._summary = NeedsSummary()
        self._opener: NeedsYouButton | None = None
        self._filtering = False
        self._shut_down = False
        self.panel = NeedsYouPanel(area, overlay)
        self.panel.destination_requested.connect(self._open_destination)
        self.panel.home_requested.connect(self._open_home)
        self.panel.close_requested.connect(lambda: self.close_panel(restore_focus=True))
        area.changed.connect(self._area_changed)
        area.announced.connect(self._announced)
        area.action_started.connect(lambda _key: self.close_panel())

    # Reading it ---------------------------------------------------------------------------------

    @property
    def summary(self) -> NeedsSummary:
        return self._summary

    def buttons(self) -> tuple[NeedsYouButton, ...]:
        """Every title row's button (on built pages)."""

        self._buttons = [button for button in self._buttons if shiboken6.isValid(button)]
        return tuple(self._buttons)

    def button_in(self, page: QWidget) -> NeedsYouButton | None:
        """The button in ``page``'s title row (its first, for a page with sub-pages)."""

        return next((button for button in self.buttons() if page.isAncestorOf(button)), None)

    @property
    def is_open(self) -> bool:
        return self.panel.isVisible()

    def rows(self) -> tuple[StatusRow, ...]:
        """What the buttons count: Home's rows, or the notices before the first rows came."""

        if self._rows is not None:
            return self._rows
        return tuple(banner_row(banner) for banner in self._area.banners())

    # What it says -------------------------------------------------------------------------------

    def failure_items(self) -> dict[str, str]:
        """The failures the list holds now, by their keys, with their titles."""

        found = {
            banner_item(banner.key): banner.title()
            for banner in self._area.banners()
            if banner.tone == "danger"
        }
        if self._rows is not None:
            found |= self._failing_check_titles(self._rows)
        return found

    def _failing_check_titles(self, rows: tuple[StatusRow, ...]) -> dict[str, str]:
        """The failing checks that stand for no notice (a notice is its own item)."""

        titles = {banner.title() for banner in self._area.banners()}
        return {
            check_item(row): row.need or row.label
            for row in ordered_needs(rows)
            if row.failing and not row.banner and row.label not in titles
        }

    def set_rows(self, rows: tuple[StatusRow, ...], *, checks_read: bool = True) -> None:
        """Home's Configuration and health rows: its checks and the notices it lists.

        ``checks_read`` says the rows carry the checks Home read (the shell's first rows come
        before its first read). The first rows that carry them are what was there at start: a
        check failing then is not new; one that starts failing later is."""

        self._rows = rows
        self._unseen &= set(self._area.keys())
        self.panel.set_needs(rows)
        self._refresh()
        failing = self._failing_check_titles(rows)
        known = self._failing_checks
        self._failing_checks = set(failing) if checks_read else None
        if known is not None and checks_read:
            self._report(
                tuple(FailureItem(key, title) for key, title in failing.items() if key not in known)
            )

    def _area_changed(self) -> None:
        self._unseen &= set(self._area.keys())
        self.panel.set_needs(self.rows())
        self._refresh()
        # A notice that became a failure in place (its words changed, not announced again) is
        # new. A new notice is reported when it is announced (``_announced``, right after this
        # change), and one shown again is announced just before it (its tone is noted there).
        banners = self._area.banners()
        escalated = tuple(
            FailureItem(banner_item(banner.key), banner.title())
            for banner in banners
            if banner.tone == "danger" and self._tones.get(banner.key, "danger") != "danger"
        )
        self._tones = {banner.key: banner.tone for banner in banners}
        self._report(escalated)

    def _announced(self, key: str) -> None:
        banner = self._area.banner(key)
        if banner is None:
            return
        if banner.tone in _SERIOUS_TONES and not self.is_open:
            self._unseen.add(key)
            self._refresh()
        self._tones[key] = banner.tone
        if banner.tone == "danger":
            self._report((FailureItem(banner_item(key), banner.title(), announced=True),))

    def _report(self, items: tuple[FailureItem, ...]) -> None:
        if items and not self._shut_down:
            self.failures_appeared.emit(items)

    def _refresh(self) -> None:
        summary = summarize(self.rows(), unseen=len(self._unseen))
        self._summary = summary
        for button in self.buttons():
            button.show_summary(summary)
        self.panel.show_summary(summary)
        if self.is_open and summary.level == "none":
            self.close_panel(restore_focus=False)
        self.changed.emit()

    # The title rows -----------------------------------------------------------------------------

    def follow_stack(self, stack: QStackedWidget) -> None:
        """Scan every page of ``stack`` now (the workspaces, a workspace's own pages), and each
        page it shows later (one added since, such as a tool's page)."""

        if stack.property(_FOLLOWED):
            return
        stack.setProperty(_FOLLOWED, True)
        stack.currentChanged.connect(lambda _index, followed=stack: self._page_shown(followed))
        for index in range(stack.count()):
            page = stack.widget(index)
            if page is not None:
                self.scan(page)

    def _page_shown(self, stack: QStackedWidget) -> None:
        self.close_panel()
        current = stack.currentWidget()
        if current is not None:
            self.scan(current)

    def scan(self, root: QWidget) -> int:
        """Give each title row in ``root`` its button (once per page); returns how many."""

        if self._shut_down or root.property(_SCANNED):
            return 0
        root.setProperty(_SCANNED, True)
        titles, stacks = PAGE_PARTS.get(root.objectName(), (TITLE_LABELS, FOLLOWED_STACKS))
        placed = 0
        for name in titles:
            # A page has one title of each name (found near its top, so the search stops
            # early); Tools holds a title for each tool page it has built.
            labels = (
                root.findChildren(QLabel, name)
                if name in _REPEATED_TITLES
                else [label for label in (root.findChild(QLabel, name),) if label is not None]
            )
            placed += sum(self.attach(label) is not None for label in labels)
        for name in stacks:
            stack = root.findChild(QStackedWidget, name)
            if stack is not None:
                self.follow_stack(stack)
        return placed

    def attach(self, label: QLabel) -> NeedsYouButton | None:
        """Place a button in ``label``'s row; None when it has one or is in no layout."""

        if label.property(_ATTACHED):
            return None
        found = _row_of(label)
        if found is None:
            return None
        row, index = found
        button = NeedsYouButton()
        if isinstance(row, WrappingRowLayout):
            at = _insert_index(row, index)
            row.insertWidget(at, button)
            row.let_shrink(button)
            anchor = _widget_before(row, at)
        elif row.direction() in {
            QBoxLayout.Direction.LeftToRight,
            QBoxLayout.Direction.RightToLeft,
        }:
            at = _insert_index(row, index)
            row.insertWidget(at, button, 0, Qt.AlignmentFlag.AlignVCenter)
            anchor = _widget_before(row, at)
        else:
            # A title alone in a column: a row of its own, the title and the button.
            row.removeWidget(label)
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(12)
            line.addWidget(label, 1)
            line.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
            row.insertLayout(index, line)
            anchor = label
        label.setProperty(_ATTACHED, True)
        if anchor is not None:
            place_in_tab_order(button, anchor, after_inside=True)
        button.clicked.connect(lambda _checked=False, clicked=button: self.toggle(clicked))
        self._buttons.append(button)
        button.show_summary(self._summary)
        return button

    # The list -----------------------------------------------------------------------------------

    def toggle(self, button: NeedsYouButton | None = None) -> None:
        if self.is_open:
            self.close_panel(restore_focus=True)
        else:
            self.open_panel(button)

    def open_panel(self, button: NeedsYouButton | None = None, *, item: str = "") -> None:
        """Open the list under ``button`` (default: the visible button; at the workspace's top
        right on Home) and focus ``item`` (``banner_item``, ``check_item``), else the most
        serious item."""

        if self._shut_down:
            return
        if self._summary.level == "none":
            if button is not None:
                button.setChecked(False)
            return
        opener = button or next(
            (candidate for candidate in self.buttons() if candidate.isVisible()), None
        )
        self._opener = opener
        if self._unseen:
            self._unseen.clear()
            self._refresh()
        panel = self.panel
        panel.place(opener)
        panel.show()
        panel.refit()
        for candidate in self.buttons():
            candidate.setChecked(candidate is opener)
        if not self._filtering:
            app = QApplication.instance()
            if app is not None:
                app.installEventFilter(self)
                self._filtering = True
        if not (item and panel.focus_item(item)):
            panel.focus_first()
        self.opened.emit()

    def close_panel(self, *, restore_focus: bool = False) -> None:
        if self._filtering:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._filtering = False
        was_open = self.panel.isVisible()
        self.panel.hide()
        for button in self.buttons():
            if button.isChecked():
                button.setChecked(False)
        opener = self._opener
        if (
            was_open
            and restore_focus
            and opener is not None
            and shiboken6.isValid(opener)
            and opener.isVisible()
        ):
            opener.setFocus(Qt.FocusReason.PopupFocusReason)

    def set_workspace(self, _index: int) -> None:
        """Another workspace opened: the list closes (Home has no button)."""

        self.close_panel()

    def _open_destination(self, destination: str) -> None:
        self.close_panel()
        self.destination_requested.emit(destination)

    def _open_home(self) -> None:
        self.close_panel()
        self.home_requested.emit()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The application's events while the list is open (never otherwise, so the window
        # pays nothing for it and nothing reaches Python while a window is torn down).
        if self._shut_down or not self._filtering:
            return False
        kind = event.type()
        if kind == QEvent.Type.Resize and watched is self._overlay:
            self.panel.refit()
            return False
        if (
            kind == QEvent.Type.MouseButtonPress
            and self.is_open
            and isinstance(watched, QWidget)
            and watched.window() is self.panel.window()
            and not (watched is self.panel or self.panel.isAncestorOf(watched))
            and not isinstance(watched, NeedsYouButton)
        ):
            self.close_panel()
        return False

    def shutdown(self) -> None:
        """The window is closing: close the list (its application event filter goes with it)
        and place no more buttons."""

        self.close_panel()
        self._shut_down = True


def _row_of(widget: QWidget) -> tuple[QBoxLayout | WrappingRowLayout, int] | None:
    """The box layout that holds ``widget`` and its index there."""

    parent = widget.parentWidget()
    layout = parent.layout() if parent is not None else None
    return None if layout is None else _find_in(layout, widget)


def _find_in(layout: QLayout, widget: QWidget) -> tuple[QBoxLayout | WrappingRowLayout, int] | None:
    index = layout.indexOf(widget)
    if index >= 0:
        return (layout, index) if isinstance(layout, QBoxLayout | WrappingRowLayout) else None
    for nested in nested_layouts(layout):
        if (found := _find_in(nested, widget)) is not None:
            return found
    return None


def _insert_index(row: QBoxLayout | WrappingRowLayout, title: int) -> int:
    """Where the button goes in a title row: after the first stretch after the title, else
    after the last item that takes the row's spare room (the title's words), else at the end."""

    filled = {index for index, _entry in layout_entries(row)}
    for index in range(title + 1, row.count()):
        if index not in filled:  # only room: the stretch
            return index + 1
    if isinstance(row, WrappingRowLayout):
        return row.count()
    stretched = [index for index in range(title, row.count()) if row.stretch(index) > 0]
    return stretched[-1] + 1 if stretched else row.count()


def _widget_before(layout: QLayout, index: int) -> QWidget | None:
    """The last widget before ``index`` (inside a nested layout too), for the Tab order."""

    for position, entry in reversed(layout_entries(layout)):
        if position >= index:
            continue
        if isinstance(entry, QWidget):
            return entry
        if (found := _widget_before(entry, entry.count())) is not None:
            return found
    return None


__all__ = [
    "FOLLOWED_STACKS",
    "LEVEL_ICONS",
    "LIST_WIDTH",
    "TITLE_LABELS",
    "FailureItem",
    "NeedsLevel",
    "NeedsSummary",
    "NeedsYouButton",
    "NeedsYouHub",
    "NeedsYouPanel",
    "banner_item",
    "banner_row",
    "check_item",
    "needs_you_text",
    "summarize",
]
